"""Owned replay inputs, destination admission and exact captured-coverage judgment.

Native body/terminal semantics remain in the harness and mh_order_stream parser.
This module never launches a game or changes a recorded payload.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import mh_order_stream


class Refusal(ValueError):
    """The requested replay cannot produce the required evidence."""


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def workdir(root=None):
    if root is None:
        import tmp_runs

        root = tmp_runs.current_output("replay")
    p = Path(root)
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def child_dir(root, name):
    from _tmp_fs import relative_path

    p = relative_path(Path(workdir(root)), name)
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def session_json(directory):
    if not directory:
        return None
    path = Path(directory) / "session.json"
    try:
        with path.open(encoding="utf-8") as stream:
            value = json.load(stream)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise Refusal(f"cannot read session metadata {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise Refusal(f"session metadata is not an object: {path}")
    return value


def pairs(text):
    out = {}
    for item in (text or "").split(";"):
        if not item.strip():
            continue
        key, sep, value = item.partition("=")
        key, value = key.strip().lower(), value.strip()
        if (
            not sep
            or not re.fullmatch(r"[a-z_][a-z_0-9]*", key)
            or not value
            or "\n" in value
            or "\r" in value
        ):
            raise Refusal(f"invalid replay key=value pair: {item!r}")
        out[key] = value
    return out


def net_plan(session, body_mode, recovered, caller):
    """Recovered gameplay < recorded body quantum < explicit caller; one key each."""
    values = pairs(recovered)
    if body_mode == 3:
        if not isinstance(session, dict):
            raise Refusal("multiplayer replay needs object session metadata")
        quantum = session.get("sim_step_ms")
        if type(quantum) is not int or not 5 <= quantum <= 200:
            raise Refusal("multiplayer replay needs integer recorded sim_step_ms in 5..200")
        values.update(sp_sim_step_ms=str(quantum), sim_step_ms=str(quantum))
    values.update(pairs(caller))
    for key in ("sp_sim_step_ms", "sim_step_ms"):
        if key in values and (
            not re.fullmatch(r"\d+", values[key]) or not 5 <= int(values[key]) <= 200
        ):
            raise Refusal(f"replay {key} must be an integer in 5..200")
    return ";".join(f"{key}={value}" for key, value in values.items())


@dataclass(frozen=True)
class ClockTrack:
    raw: bytes

    @property
    def steps(self):
        return len(self.raw) // 8

    def bits(self, index):
        return "%016X" % struct.unpack_from("<Q", self.raw, index * 8)[0]


def clocks(path, *, steps=None):
    raw = Path(path).read_bytes()
    if not raw or len(raw) % 8:
        raise Refusal("empty or truncated clock track")
    if steps is not None and not 1 <= steps <= len(raw) // 8:
        raise Refusal("requested clock interval is outside recording")
    previous = None
    selected = memoryview(raw) if steps is None else memoryview(raw)[: steps * 8]
    for i, (value,) in enumerate(struct.iter_unpack("<d", selected), 1):
        if not math.isfinite(value) or value < 0:
            raise Refusal(f"invalid clock at replay step {i}: {value}")
        if previous is not None and value <= previous:
            raise Refusal(f"non-increasing clock at replay step {i}")
        previous = value
    return ClockTrack(raw)


STEP = re.compile(r"([1-9]\d*) ([0-9A-Fa-f]{16}) ([0-9A-Fa-f]{16}) ([0-9A-Fa-f]{16})")


def replay_rows(text):
    rows = {}
    for line in text.splitlines():
        if not line[:1].isdigit():
            continue
        match = STEP.fullmatch(line)
        if not match:
            raise Refusal("malformed replay step row: " + line[:120])
        step = int(match[1])
        if step in rows:
            raise Refusal(f"duplicate replay step {step}")
        rows[step] = tuple(x.upper() for x in match.groups()[1:])
    if list(rows) != sorted(rows):
        raise Refusal("out-of-order replay step rows")
    return rows


def assess(
    text,
    clock_path,
    checkpoints,
    expected,
    source_steps,
    *,
    child_returncode=0,
    full_scope=True,
    admission=None,
):
    """All source clocks/checkpoints and final returned body, never an intersection."""
    track = clocks(clock_path, steps=expected)
    if not 1 <= expected <= track.steps or source_steps < expected:
        raise Refusal("requested interval is outside the recording")
    if any(not 1 <= int(step) <= source_steps for step in checkpoints):
        raise Refusal("recorded checkpoint is outside the captured clock extent")
    rows = replay_rows(text)
    missing = [step for step in range(1, expected + 1) if step not in rows]
    unexpected = [step for step in rows if not 1 <= step <= expected]
    clock_bad = next(
        (
            step
            for step, row in rows.items()
            if 1 <= step <= expected and row[0] != track.bits(step - 1)
        ),
        None,
    )
    wanted = {int(k): value for k, value in checkpoints.items() if 1 <= int(k) <= expected}
    missing_checkpoints = [step for step in wanted if step not in rows]
    state_bad = next(
        (step for step in sorted(wanted) if step in rows and rows[step][2] != wanted[step][2]), None
    )
    reference_bad = next(
        (
            {"step": step, "column": ("clock", "combined", "state")[column]}
            for step in sorted(wanted)
            if step in rows
            for column, value in enumerate(wanted[step])
            if value is not None and rows[step][column] != value
        ),
        None,
    )
    phase_error = mh_order_stream.receipt_refusal(text, expected)
    terminal = None
    terminal_error = None
    try:
        terminal = mh_order_stream.terminal_body_receipt(
            text, expected, final_clock_bits=track.bits(expected - 1)
        )
    except mh_order_stream.Error as exc:
        terminal_error = str(exc)
    reasons = [] if not text or text.endswith("\n") else ["unterminated native log tail"]
    if clock_bad is not None:
        reasons.append(f"actual clock mismatch at step {clock_bad}")
    if reference_bad is not None:
        reasons.append(
            f"recorded {reference_bad['column']} mismatch at step {reference_bad['step']}"
        )
    if missing:
        reasons.append(f"missing replay steps (first {missing[0]}, count {len(missing)})")
    if unexpected:
        reasons.append(f"unexpected replay steps (first {unexpected[0]})")
    if missing_checkpoints:
        reasons.append(f"missing recorded checkpoints (first {missing_checkpoints[0]})")
    if not wanted:
        reasons.append("no recorded hash checkpoint in requested interval")
    if phase_error:
        reasons.append(phase_error)
    if terminal_error:
        reasons.append(terminal_error)
    admission_error = admission_receipt_refusal(admission)
    if admission_error:
        reasons.append(admission_error)
    if child_returncode:
        reasons.append(f"UI child exited {child_returncode}")
    scope = "FULL" if full_scope and expected == source_steps else "PREFIX"
    verdict = "INCOMPLETE" if reasons else "IDENTICAL" if scope == "FULL" else "PREFIX_IDENTICAL"
    if clock_bad is not None or reference_bad is not None:
        verdict = "DIVERGED"
    return {
        "schema": "replay-result-v1",
        "scope": scope,
        "verdict": verdict,
        "source_steps": source_steps,
        "expected_steps": expected,
        "replayed_steps": len(rows),
        "clock_compared": sum(1 for step in rows if 1 <= step <= expected),
        "first_clock_mismatch": clock_bad,
        "first_state_mismatch": state_bad,
        "first_reference_mismatch": reference_bad,
        "expected_checkpoints": sorted(wanted),
        "compared_checkpoints": sorted(set(wanted) & set(rows)),
        "missing_steps": missing,
        "unexpected_steps": unexpected,
        "missing_checkpoints": missing_checkpoints,
        "phase_error": phase_error,
        "terminal_body": terminal,
        "terminal_error": terminal_error,
        "child_returncode": child_returncode,
        "reasons": reasons,
        "admission": admission,
    }


def full_result_refusal(result, want_steps, checkpoints):
    """Independent consumer guard, including endpoint after the final sparse checkpoint."""
    if not isinstance(result, dict) or result.get("schema") != "replay-result-v1":
        return "missing structured replay result"
    if result.get("scope") != "FULL" or result.get("verdict") != "IDENTICAL":
        return "replay did not certify FULL captured coverage"
    if any(
        result.get(key) != want_steps
        for key in ("source_steps", "expected_steps", "replayed_steps", "clock_compared")
    ):
        return "replay step/clock coverage is short"
    expected = sorted(checkpoints)
    if (
        result.get("expected_checkpoints") != expected
        or result.get("compared_checkpoints") != expected
    ):
        return "replay did not compare the exact recorded checkpoint set"
    if (
        result.get("child_returncode") != 0
        or not isinstance(result.get("terminal_body"), dict)
        or result.get("reasons")
    ):
        return "replay child/terminal result is incomplete"
    if (
        result.get("phase_error")
        or result.get("terminal_error")
        or result.get("first_clock_mismatch") is not None
        or result.get("first_state_mismatch") is not None
    ):
        return "replay contains a phase/clock/state/terminal failure"
    terminal = result["terminal_body"]
    if any(
        terminal.get(key) != want_steps
        for key in ("expected", "entered", "completed", "HASH", "ENTRY", "clocks")
    ):
        return "replay final body receipt is short"
    if (
        terminal.get("v") != 1
        or terminal.get("reason") != "stop_step"
        or terminal.get("boundary") != "present"
        or not re.fullmatch(r"[0-9A-F]{16}", str(terminal.get("hash_clock", "")))
    ):
        return "malformed replay final body receipt"
    return admission_receipt_refusal(result.get("admission"))


def admission_receipt_refusal(value):
    if not isinstance(value, dict) or value.get("schema") != "replay-admission-receipt-v1":
        return "missing actual deployed-input admission receipt"
    files = value.get("files")
    required = SHIPPING + ("mh.focus.exe", "mh_harness.dll")
    if not isinstance(files, dict) or not set(required).issubset(files):
        return "deployed executable/package admission is incomplete"
    for name in required:
        entry = files[name]
        if (
            not isinstance(entry, dict)
            or not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", "")))
            or not isinstance(entry.get("identity"), dict)
            or entry["identity"].get("kind") != "file"
            or entry["identity"].get("nlink") != 1
        ):
            return "malformed deployed module identity: " + name
    if value.get("runtime_checked") is not True:
        return "missing actual native module census"
    lane, absent, auxiliary = (
        value.get("lane"),
        value.get("absent"),
        value.get("auxiliary_modules", []),
    )
    if (
        not isinstance(lane, str)
        or not Path(lane).is_absolute()
        or not isinstance(absent, list)
        or any(not isinstance(name, str) for name in absent)
        or not isinstance(auxiliary, list)
        or any(not isinstance(path, str) or not Path(path).is_absolute() for path in auxiliary)
    ):
        return "malformed native module census receipt"
    try:
        validate_module_paths(
            lane,
            value.get("runtime_modules"),
            admitted=files,
            forbidden=absent,
            auxiliary=auxiliary,
        )
    except Refusal as exc:
        return str(exc)
    return None


def load_admission(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refusal("unreadable admission manifest: " + str(exc)) from exc
    if not isinstance(value, dict) or value.get("schema") != "replay-admission-v1":
        raise Refusal("unsupported replay admission manifest")
    if not isinstance(value.get("identity"), dict) or not isinstance(value.get("effective"), dict):
        raise Refusal("admission identity/effective settings must be objects")
    for key in ("lane", "receipt"):
        if not isinstance(value.get(key), str) or not Path(value[key]).is_absolute():
            raise Refusal("admission %s must be an absolute path" % key)
    for key in ("absent", "forbidden_roots", "capture", "auxiliary_modules"):
        values = value.get(key, [] if key in ("capture", "auxiliary_modules") else None)
        if not isinstance(values, list) or any(
            not isinstance(item, str) or not item for item in values
        ):
            raise Refusal("admission %s must be a list of paths" % key)
    if not isinstance(value.get("files"), dict) or not value["files"]:
        raise Refusal("admission requires expected destination file hashes")
    for name, sha in value["files"].items():
        if (
            not isinstance(name, str)
            or not isinstance(sha, str)
            or not re.fullmatch(r"[0-9a-f]{64}", sha)
        ):
            raise Refusal("malformed admission path/hash")
    for section, items in value["effective"].items():
        if not isinstance(section, str) or not isinstance(items, dict):
            raise Refusal("malformed admission effective section")
        for key, setting in items.items():
            if not isinstance(key, str) or not isinstance(setting, (str, int)):
                raise Refusal("malformed admission effective setting")
    return value


def admission_lane(host_dir, manifest, *, forbidden_roots=()):
    lane = Path(host_dir).absolute()
    if os.path.normcase(str(lane)) != os.path.normcase(manifest["lane"]):
        raise Refusal("admission selected another actual lane")
    for root in tuple(manifest["forbidden_roots"]) + tuple(forbidden_roots):
        if lane.resolve().is_relative_to(Path(root).resolve()):
            raise Refusal("admission refuses canonical/forbidden game root")
    return lane


def projected_budget(total_steps, completed_steps, elapsed_s, *, margin=1.5, fixed_s=30):
    """Finite projection from one short run; startup remains charged conservatively."""
    if (
        type(total_steps) is not int
        or type(completed_steps) is not int
        or not 0 < completed_steps <= total_steps
    ):
        raise Refusal("invalid calibration coverage")
    if not all(math.isfinite(value) and value > 0 for value in (elapsed_s, margin, fixed_s)):
        raise Refusal("invalid calibration timing")
    return math.ceil(elapsed_s * total_steps / completed_steps * margin + fixed_s)


SHIPPING = ("mh.dll", "mh_net.dll", "mh_net_udp.dll", "msvfw32.dll")


def package_files(dll, harness=None, config=1):
    base = Path(dll).resolve().parent
    sources = {name: base / name for name in SHIPPING}
    sources["mh.dll"] = Path(dll).resolve()
    sources["mh_harness.dll"] = Path(harness).resolve() if harness else base / "mh_harness.dll"
    if config == 2:
        sources["libmh.dll"] = base / "libmh.dll"
    for name, path in sources.items():
        if not path.is_file():
            raise Refusal(f"replay package requires explicit {name}: {path}")
    return sources


def admission_manifest(lane, sources, *, ident, effective, receipt, forbidden_roots):
    """Freeze independently selected source bytes; gate later checks destination objects."""
    return {
        "schema": "replay-admission-v1",
        "lane": str(Path(lane).absolute()),
        "identity": ident,
        "files": {name: digest(path) for name, path in sources.items()},
        "absent": ["libmh.dll"] if "libmh.dll" not in sources else [],
        "effective": effective,
        "receipt": str(Path(receipt).absolute()),
        "forbidden_roots": [str(Path(p).absolute()) for p in forbidden_roots],
        # The x86 forwarded codec can be reported using either redirected system spelling.
        "auxiliary_modules": [
            str(Path(os.environ["WINDIR"]) / directory / "msvfw32.dll")
            for directory in ("System32", "SysWOW64")
        ]
        if os.name == "nt" and os.environ.get("WINDIR")
        else [],
    }


def validate_module_paths(lane, paths, *, admitted, forbidden, auxiliary=()):
    """Pure census policy; native query and pinned-object checks stay separate."""
    if (
        not isinstance(paths, list)
        or not paths
        or any(not isinstance(path, str) or not Path(path).is_absolute() for path in paths)
    ):
        raise Refusal("native module inventory is missing or malformed")
    lane = Path(lane)
    forbidden = {name.lower() for name in forbidden}
    auxiliary = {os.path.normcase(str(Path(path).resolve())) for path in auxiliary}
    by_name = {}
    for path in paths:
        name = Path(path).name.lower()
        if name in forbidden:
            raise Refusal("forbidden live module: " + path)
        if name in admitted:
            expected = os.path.normcase(str((lane / name).resolve()))
            actual = os.path.normcase(str(Path(path).resolve()))
            if actual != expected:
                if actual in auxiliary:
                    continue
                raise Refusal("native module loaded from another directory: " + path)
            if name in by_name:
                raise Refusal("duplicate admitted destination: " + name)
            by_name[name] = path
    # Both transport implementations ship, but module_bind selects exactly one at boot.
    transports = {"mh_net.dll", "mh_net_udp.dll"}
    required = set(SHIPPING + ("mh.focus.exe", "mh_harness.dll")) - transports
    missing = required.difference(by_name)
    if missing:
        raise Refusal("native module inventory lacks: " + ", ".join(sorted(missing)))
    if len(transports.intersection(by_name)) != 1:
        raise Refusal("native module inventory must contain exactly one pinned TCP/UDP transport")
    return by_name


class Admission:
    """Opt-in actual-lane guard. Hold until the owned native process has exited."""

    def __init__(
        self, host_dir, manifest_path, *, read_identity, ini_effective, forbidden_roots=()
    ):
        self.stack = ExitStack()
        self.receipt = None
        try:
            manifest = load_admission(manifest_path)
            self.manifest = manifest
            lane = admission_lane(host_dir, manifest, forbidden_roots=forbidden_roots)
            if read_identity(str(lane)) != manifest["identity"]:
                raise Refusal("actual lane identity changed")
            from _tmp_fs import LockedFile, relative_path

            files = {}
            for name, expected in manifest["files"].items():
                path = relative_path(lane, name)
                held = self.stack.enter_context(LockedFile(path))
                info = held.info()
                if info["kind"] != "file" or info["nlink"] != 1 or held.digest() != expected:
                    raise Refusal(f"actual deployed identity/digest mismatch: {name}")
                files[name] = {"sha256": expected, "identity": info}
            for name in manifest.get("capture", []):
                if name in files:
                    continue
                held = self.stack.enter_context(LockedFile(relative_path(lane, name)))
                info = held.info()
                if info["kind"] != "file" or info["nlink"] != 1:
                    raise Refusal(f"actual prepared input is not private: {name}")
                files[name] = {"sha256": held.digest(), "identity": info}
            for name in manifest["absent"]:
                if os.path.lexists(relative_path(lane, name)):
                    raise Refusal(f"replay requires absent deployed file: {name}")
            text = (lane / "mh_net.ini").read_text(encoding="utf-8")
            for section, values in manifest["effective"].items():
                for key, expected in values.items():
                    if ini_effective(text, section, key) != str(expected):
                        raise Refusal(f"actual effective [{section}] {key} differs from admission")
            self.receipt = {
                "schema": "replay-admission-receipt-v1",
                "lane": str(lane),
                "identity": manifest["identity"],
                "files": files,
                "absent": manifest["absent"],
                "effective": manifest["effective"],
                "manifest_sha256": digest(manifest_path),
            }
            write_json(manifest["receipt"], self.receipt)
        except BaseException:
            self.stack.close()
            raise

    def verify_modules(self, paths):
        from _tmp_fs import LockedFile, metadata_matches

        # Persist a truthful failed census too; a previous successful query cannot survive it.
        self.receipt.update(runtime_checked=False, runtime_modules=paths)
        write_json(self.manifest["receipt"], self.receipt)

        by_name = validate_module_paths(
            self.receipt["lane"],
            paths,
            admitted=self.receipt["files"],
            forbidden=self.manifest["absent"],
            auxiliary=self.manifest.get("auxiliary_modules", []),
        )
        for name, path in by_name.items():
            with LockedFile(Path(path)) as observed:
                if not metadata_matches(self.receipt["files"][name]["identity"], observed.info()):
                    raise Refusal("loaded module destination identity changed: " + path)
        self.receipt.update(
            runtime_checked=True,
            runtime_modules=paths,
            auxiliary_modules=self.manifest.get("auxiliary_modules", []),
        )
        write_json(self.manifest["receipt"], self.receipt)

    def close(self):
        self.stack.close()


def runtime_refusal(net_text, harness_text, config, world):
    if "[modules] mh_harness: BOUND" not in net_text:
        return "no successful required harness bind receipt"
    if "mh replay harness armed:" not in harness_text:
        return "no armed harness receipt"
    if config == 1:
        absent = [line for line in net_text.splitlines() if "[modules] libmh:" in line]
        if not any(
            "NOT BOUND" in line and "LoadLibrary" in line and re.search(r"error\s*126\b", line)
            for line in absent
        ):
            return "config1 lacks the expected failed libmh LoadLibrary/error126 receipt"
        for line in net_text.splitlines():
            if "[modules] libmh:" in line and (
                "ABI MISMATCH" in line or ("BOUND" in line and "NOT BOUND" not in line)
            ):
                return "config1 admitted or found incompatible libmh"
        if "configuration (1)" not in harness_text:
            return "replay did not run configuration1"
    if world and not re.search(
        r"\[world_in\] (?:libmh_import_world|mh::desync::import_scene)\(\d+ bytes\) rc=0(?:\s|$)",
        harness_text,
    ):
        return "no successful recorded-scene import receipt"
    return None
