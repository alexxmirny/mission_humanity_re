#!/usr/bin/env python3
"""Strict MHOR v2 framing. Native 68-byte order payloads remain opaque and unchanged.

LE header: magic/version/native_record_bytes. Each sample: step/phase/count,
then count native records. Every recorded step has one HASH then one ENTRY,
including empty queues. No count-only or clock-derived reconstruction is possible.
"""

from __future__ import annotations

import gzip
import re
import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"MHOR"
VERSION = 2
RECORD_BYTES = 68
MAX_QUEUE = 4096
HASH, ENTRY = 1, 2
HEADER = struct.Struct("<4sII")
SAMPLE_HEADER = struct.Struct("<III")
UINT32_MAX = (1 << 32) - 1
FAITHFUL_FLAGS = {
    "order_mode": 2,
    "replay_dispatch_inject": 1,
    "replay_suppress_enqueue": 0,
    "replay_ai_off": 0,
}
CONTRACT = {
    "version": VERSION,
    "native_record_bytes": RECORD_BYTES,
    "phases": ["HASH", "ENTRY"],
}
RECEIPT = re.compile(
    r"order replay v2: HASH=(\d+) ENTRY=(\d+) missed=(\d+) ai_off=0 suppress_enqueue=0"
)


class Error(ValueError):
    """Malformed, incomplete or unsupported order recording; recapture is required."""


@dataclass(frozen=True)
class Sample:
    step: int
    phase: int
    records: tuple[bytes, ...]


def decode(raw: bytes, *, first_step=None, steps=None) -> tuple[Sample, ...]:
    if len(raw) < 8:
        raise Error("truncated MHOR header; recapture the recording")
    magic, version = struct.unpack_from("<4sI", raw)
    if magic != MAGIC:
        raise Error("not an MHOR order recording")
    if version != VERSION:
        raise Error("MHOR v%d is not faithful two-phase v2; recapture, do not restamp" % version)
    if len(raw) < HEADER.size:
        raise Error("truncated MHOR v2 header")
    if HEADER.unpack_from(raw)[2] != RECORD_BYTES:
        raise Error("MHOR v2 native_record_bytes must be 68")
    out = []
    pos = HEADER.size
    expected_step = first_step
    expected_phase = HASH
    while pos < len(raw):
        if len(raw) - pos < SAMPLE_HEADER.size:
            raise Error("partial MHOR sample header at byte %d" % pos)
        step, phase, count = SAMPLE_HEADER.unpack_from(raw, pos)
        pos += SAMPLE_HEADER.size
        if not step or phase != expected_phase:
            raise Error(
                "expected %s sample at step %s, got step %d phase %d"
                % ("HASH" if expected_phase == HASH else "ENTRY", expected_step, step, phase)
            )
        if expected_step is None:
            expected_step = step
        if step != expected_step:
            raise Error(
                "missing/duplicate/out-of-order MHOR step: expected %d, got %d"
                % (expected_step, step)
            )
        # Bound before multiplication, matching the fixed-width C++ scanner's overflow check.
        if count > MAX_QUEUE or count > (len(raw) - pos) // RECORD_BYTES:
            raise Error("MHOR sample count overflows or payload is truncated at step %d" % step)
        end = pos + count * RECORD_BYTES
        records = tuple(raw[i : i + RECORD_BYTES] for i in range(pos, end, RECORD_BYTES))
        out.append(Sample(step, phase, records))
        pos = end
        if phase == HASH:
            expected_phase = ENTRY
        else:
            expected_phase = HASH
            expected_step += 1
    if expected_phase != HASH:
        raise Error("missing ENTRY sample at step %d" % expected_step)
    if steps is not None and len(out) != 2 * steps:
        raise Error(
            "MHOR has %d complete step(s), requested %d; missing is not empty"
            % (len(out) // 2, steps)
        )
    return tuple(out)


def encode(samples) -> bytes:
    body = bytearray(HEADER.pack(MAGIC, VERSION, RECORD_BYTES))
    for sample in samples:
        if not 1 <= sample.step <= UINT32_MAX or sample.phase not in (HASH, ENTRY):
            raise Error("invalid MHOR step/phase")
        if len(sample.records) > MAX_QUEUE:
            raise Error("MHOR sample count overflows")
        body.extend(SAMPLE_HEADER.pack(sample.step, sample.phase, len(sample.records)))
        for record in sample.records:
            if len(record) != RECORD_BYTES:
                raise Error("native order record must be exactly 68 bytes")
            body.extend(record)
    raw = bytes(body)
    decode(raw)
    return raw


def load(path, **kwargs):
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    return decode(raw, **kwargs)


def cut(raw, start, last=None):
    """Keep complete sample pairs on the existing step axis; rebase start to 1."""
    samples = decode(raw)
    if not samples or start < samples[0].step or start > samples[-1].step:
        raise Error("requested MHOR start step is missing")
    if last is None:
        last = samples[-1].step
    if last < start or last > samples[-1].step:
        raise Error("requested MHOR end step is missing")
    return encode(
        Sample(s.step - start + 1, s.phase, s.records) for s in samples if start <= s.step <= last
    )


def flag_refusal(flags):
    for key, expected in FAITHFUL_FLAGS.items():
        if str(flags.get(key)) != str(expected):
            return "faithful MHOR v2 requires %s=%d, got %r" % (key, expected, flags.get(key))
    return None


def contract_refusal(man):
    live, replay = "live_contract" in man, "replay_contract" in man
    if live == replay:
        return "exactly one live_contract or replay_contract is required"
    artifacts = man.get("artifacts", {})
    if live:
        if "orders" in artifacts:
            return "LIVE fixtures must not carry an order stream"
        flags = man["live_contract"].get("flags", {})
        for key, expected in (
            ("order_mode", 0),
            ("replay_suppress_enqueue", 0),
            ("replay_ai_off", 0),
        ):
            if str(flags.get(key)) != str(expected):
                return "live fixture requires %s=%d" % (key, expected)
        return None
    contract = man["replay_contract"]
    if contract.get("order_stream") != CONTRACT:
        return "missing/old MHOR two-phase v2 contract; recapture, do not restamp"
    return flag_refusal(contract.get("flags", {}))


def receipt_refusal(text, steps):
    hits = list(RECEIPT.finditer(text))
    if not hits:
        return "missing faithful MHOR v2 phase summary"
    counts = tuple(map(int, hits[-1].groups()))
    if counts != (steps, steps, 0):
        return "MHOR v2 phase summary HASH=%d ENTRY=%d missed=%d, expected %d/%d/0" % (
            *counts,
            steps,
            steps,
        )
    return None


_TERMINAL_PREFIX = "; REPLAY TERMINAL"
_TERMINAL_LINE = re.compile(
    r"; REPLAY TERMINAL v=(?P<v>\d+) reason=(?P<reason>\w+) "
    r"expected=(?P<expected>\d+) entered=(?P<entered>\d+) completed=(?P<completed>\d+) "
    r"HASH=(?P<HASH>\d+) ENTRY=(?P<ENTRY>\d+) clocks=(?P<clocks>\d+) "
    r"hash_clock=(?P<hash_clock>[0-9A-Fa-f]{16}) boundary=(?P<boundary>\w+)\n"
)
_TERMINAL_STEP = re.compile(rb"(\d+) [0-9A-Fa-f]{16} [0-9A-Fa-f]{16} [0-9A-Fa-f]{16}\r?\n")


def _terminal_line_receipt(line, steps, final_clock_bits=None):
    match = _TERMINAL_LINE.fullmatch(line)
    if not match:
        raise Error("malformed or refused replay terminal receipt")
    result = match.groupdict()
    for key in ("v", "expected", "entered", "completed", "HASH", "ENTRY", "clocks"):
        result[key] = int(result[key])
    if result["v"] != 1:
        raise Error("unsupported replay terminal receipt version")
    if result["reason"] != "stop_step" or result["boundary"] != "present":
        raise Error("replay terminal receipt has the wrong completion boundary")
    if steps <= 0 or any(
        result[key] != steps
        for key in ("expected", "entered", "completed", "HASH", "ENTRY", "clocks")
    ):
        raise Error(
            "replay terminal receipt does not complete exactly %d bodies/phases/clocks" % steps
        )
    result["hash_clock"] = result["hash_clock"].upper()
    if final_clock_bits is not None:
        expected = str(final_clock_bits).upper()
        if not re.fullmatch(r"[0-9A-F]{16}", expected):
            raise Error("expected terminal clock must be exactly16 hexadecimal digits")
        if result["hash_clock"] != expected:
            raise Error("replay terminal receipt has the wrong final recorded clock")
    return result


def terminal_body_receipt(text, steps, *, final_clock_bits=None):
    """Parse one complete body-return receipt; MHOR phase evidence remains a separate check."""
    candidates = [
        line for line in text.splitlines(keepends=True) if line.startswith(_TERMINAL_PREFIX)
    ]
    if not candidates:
        raise Error("missing replay terminal body receipt")
    if len(candidates) != 1:
        raise Error("duplicate replay terminal body receipts")
    # Native sink is binary and emits LF. Accept text callers that preserved CRLF too.
    line = candidates[0].replace("\r\n", "\n")
    return _terminal_line_receipt(line, steps, final_clock_bits)


class TerminalCursor:
    """Incrementally consume one process-owned log; retain incomplete lines across polls.

    The strict UI waiter alone opts in. Ordinary mp_run.steps_done callers are untouched.
    This also checks the actual contiguous numeric hash rows and the existing phase receipt,
    rather than trusting self-reported terminal counts in isolation.
    """

    def __init__(self, path, steps, *, final_clock_bits=None):
        self.path = Path(path)
        self.steps = steps
        self.final_clock_bits = final_clock_bits
        self.offset = 0
        self.pending = b""
        self.identity = None
        self.last_step = 0
        self.phase = False
        self.receipt = None

    def _line(self, raw):
        match = _TERMINAL_STEP.fullmatch(raw)
        if match:
            step = int(match.group(1))
            if step != self.last_step + 1 or step > self.steps:
                raise Error(
                    "replay hash rows are duplicated, short-axis or beyond the requested prefix"
                )
            self.last_step = step
            return
        line = raw.decode("ascii", errors="replace").replace("\r\n", "\n")
        if line.startswith("; order replay v2 FAILED:"):
            raise Error(line.strip())
        if line.startswith("; order replay v2:"):
            refusal = receipt_refusal(line, self.steps)
            if refusal:
                raise Error(refusal)
            if self.phase:
                raise Error("duplicate MHOR v2 phase summaries")
            self.phase = True
        if line.startswith(_TERMINAL_PREFIX):
            if self.receipt is not None:
                raise Error("duplicate replay terminal body receipts")
            self.receipt = _terminal_line_receipt(line, self.steps, self.final_clock_bits)

    def poll(self):
        import os

        try:
            stream = self.path.open("rb")
        except FileNotFoundError:
            if self.identity is not None:
                raise Error("replay harness log disappeared") from None
            return False
        with stream:
            stat = os.fstat(stream.fileno())
            identity = stat.st_dev, stat.st_ino
            if self.identity is not None and identity != self.identity:
                raise Error("replay harness log was replaced")
            if stat.st_size < self.offset:
                raise Error("replay harness log was truncated")
            self.identity = identity
            stream.seek(self.offset)
            while chunk := stream.read(65536):
                self.offset += len(chunk)
                lines = (self.pending + chunk).split(b"\n")
                self.pending = lines.pop()
                for line in lines:
                    self._line(line + b"\n")
                if len(self.pending) > 1024 * 1024:
                    raise Error("replay harness log contains an oversized unterminated line")
        return self.receipt is not None and self.phase and self.last_step == self.steps

    def require_complete(self):
        if not self.poll():
            raise Error("incomplete replay terminal evidence")
        if self.pending:
            raise Error("unterminated native log tail")
        return self.receipt


def phase_counts(samples):
    return {
        phase: {s.step: len(s.records) for s in samples if s.phase == phase}
        for phase in (HASH, ENTRY)
    }


def selftest():
    """Portable byte/semantic behavior vectors, independent of source spelling or wiring."""

    def native(unit, owner, code, arg, time):
        raw = bytearray(RECORD_BYTES)
        struct.pack_into("<dHHHHI", raw, 0, time, unit, owner, 7, code, arg)
        raw[32:40] = b"\x00\xff\x10\x80\x11\x22\x33\x44"
        return bytes(raw)

    a = native(17, 0x81, 0x25, 1234, 1.5)
    b = native(18, 0x21, 0x31, 5678, 2.0)
    # Same count, different bytes: HASH is intentionally NOT an ENTRY prefix (overflow/loss case).
    samples = (
        Sample(7, HASH, (a,)),
        Sample(7, ENTRY, (b,)),
        Sample(8, HASH, ()),
        Sample(8, ENTRY, (a, b)),
        Sample(9, HASH, (a, b)),
        Sample(9, ENTRY, ()),
    )
    wire = (
        b"MHOR\x02\0\0\0\x44\0\0\0"
        + struct.pack("<III", 7, 1, 1)
        + a
        + struct.pack("<III", 7, 2, 1)
        + b
        + struct.pack("<III", 8, 1, 0)
        + struct.pack("<III", 8, 2, 2)
        + a
        + b
        + struct.pack("<III", 9, 1, 2)
        + a
        + b
        + struct.pack("<III", 9, 2, 0)
    )
    failures = []

    def check(label, good):
        if not good:
            failures.append(label)

    def refused(raw, **kwargs):
        try:
            decode(raw, **kwargs)
        except Error:
            return True
        return False

    check("independent LE wire equals encoder", encode(samples) == wire)
    check("payloads and explicit zero survive", decode(wire, first_step=7, steps=3) == samples)
    check(
        "HASH bytes are not inferred from ENTRY count",
        decode(wire)[0].records != decode(wire)[1].records,
    )
    check(
        "segment rebase retains both nonempty/empty phases",
        decode(cut(wire, 8)) == tuple(Sample(s.step - 7, s.phase, s.records) for s in samples[2:]),
    )
    for label, raw in (
        ("old v1", b"MHOR\x01\0\0\0"),
        ("bad magic", b"XXXX" + wire[4:]),
        ("partial header", wire[:11]),
        ("partial payload", wire[:-13]),
        ("missing ENTRY", encode(samples[:2])[: -SAMPLE_HEADER.size - RECORD_BYTES]),
        ("trailing byte", wire + b"x"),
        ("ENTRY first", HEADER.pack(MAGIC, 2, 68) + SAMPLE_HEADER.pack(1, ENTRY, 0)),
        ("wrong width", HEADER.pack(MAGIC, 2, 67)),
        ("huge count", HEADER.pack(MAGIC, 2, 68) + SAMPLE_HEADER.pack(1, HASH, UINT32_MAX)),
        (
            "missing step",
            encode(samples[:2]) + wire[HEADER.size + 4 * SAMPLE_HEADER.size + 4 * RECORD_BYTES :],
        ),
    ):
        check(label, refused(raw))
    check("requested missing step fails, not implicit empty", refused(wire, first_step=7, steps=4))
    check("wrong requested first step fails", refused(wire, first_step=1))
    check(
        "empty header cannot satisfy a requested step", refused(encode(()), first_step=1, steps=1)
    )
    check(
        "old suppression refused",
        flag_refusal(dict(FAITHFUL_FLAGS, replay_suppress_enqueue=1)) is not None,
    )
    check(
        "phase evidence accepted",
        receipt_refusal("order replay v2: HASH=3 ENTRY=3 missed=0 ai_off=0 suppress_enqueue=0", 3)
        is None,
    )
    check(
        "old count SET line is insufficient",
        receipt_refusal("injector: count SET at 3 of 3 arrival step(s), 0 append-without-set", 3)
        is not None,
    )
    check(
        "short phase run refused",
        receipt_refusal("order replay v2: HASH=2 ENTRY=2 missed=0 ai_off=0 suppress_enqueue=0", 3)
        is not None,
    )
    print("[mh_order_stream] %s" % ("PASS" if not failures else "FAIL: " + ", ".join(failures)))
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(selftest())
