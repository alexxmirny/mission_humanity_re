#!/usr/bin/env python3
"""replay_match_segment.py -- mp:SES7b: replay ONE recorded match offline, in a fresh process, and
compare its per-step hashes with the recording's own.

WHAT IT REPLAYS. A match folder from a bug report (or a rig lane) that holds the mp:SES7 match
segment: mh_match_orders.bin + mh_match_clock.bin + mh_match_seed.bin (the replay path's three
inputs on the MATCH's own step axis) and mh_match_harness.log (the recorded per-step hashes, on the
PROCESS axis, with `step_base` on its `; [match] segment OPEN` line). A pre-SES7 report has no
segment; its PROCESS folder (mh_orders.bin / mh_clock.bin / mh_harness_seed.bin / mh_harness.log)
is replayable only when the process's FIRST sim step was this match's first step -- i.e. no earlier
match in that process ran a single step -- because the process seed is dumped at process step 1.
The tool checks that off the session.json files and refuses otherwise, by name.

A FIELD REPORT (mh.dll alone, no harness) carries mh.dll's own recording instead: mh_rec_orders.bin.gz +
mh_rec_clock.bin.gz (desync/order_capture.h), mh_rec_seed.bin.gz (the step-1 seed, the harness's blob
format) and mh_rec_hash.txt (the `state` hash every N match steps, desync/replay_record.h). Those are
unpacked into the run's owned workspace and replayed the same way; the verdict is judged at the
recorded checkpoints, and a divergence names the first bad checkpoint and the last good one. A complete
harness segment wins over it; `--shipped` forces the shipped recording.

SEGMENTS (hotfix rc9.4). A session that loaded a save, crossed a campaign planet transition, returned from a
tactical mission or started a new campaign has one seed per state replacement: mh_rec_seed_<n>.bin.gz, and
mh_rec_segments.txt names each segment's first step on the session axis (desync/replay_record.h).
`--shipped --segment N` replays segment N alone: its seed, the orders/clock streams cut at its first step
and renumbered from 1, judged at the recorded checkpoints inside it (the segment's first step carries
one). The SCENE comes from a save, not the lobby: the map, the terrain and every unhashed table are
whatever the game loads, and the seed then overwrites the hashed state. A save_load segment loads the
very save it recorded (`--save NAME|PATH`, else the recorded name from the committed saves / the
polygon), and its content hash must equal the recorded one; any other kind needs `--carrier-save` (a save
on the same planet), and the verdict then also tests whether the unhashed state matters.

HOW. A per-tree solo lane (the ui_test `solo=` machinery), the three inputs copied beside mh.exe as
mh_orders.bin / mh_clock.bin / mh_harness_seed.bin, and a generated walk: host a network game on
the recorded MAP (session.json `map`, picked by row in "Available maps"), seat the RECORDED ROSTER,
Start -- sp_det.txt's walk with the map row added.

THE ROSTER (tooling:TL-REPLAY-ROSTER). The walk seats every occupied lobby slot of the recording, read
from the SEED's `players` region (the recording's own Players[] -- session.json `roster` lists only the
humans and its slot numbers have disagreed with the seed, so it is a cross-check, never the source):
controller_flags +0x06 bit 2 = a network human, 0x0b = a computer, 0 = nothing. Slot 0 is the replay
host. Every other occupied slot gets a lobby AI row at its OWN index (rows 1.. at y=115+17*i), each
gated on `occ`: a recorded AI is the real thing, a recorded human is a placeholder the seed overwrites
(its flags are the recording's, so the replay treats it as network-controlled; the shape the 2-peer
oracle always had at slot 1). A computer's race is set with `pokerace`; colour has no lobby hook and
the seed carries it. WHY: the AI's private (unhashed) state is built at session start from the LOBBY
roster; one AI at slot 1 left a 3-human + AI-at-3 recording with player 3 not an established AI and a
divergence at match step 2. A present malformed seed is refused; a missing seed retains the legacy walk.
The harness then runs the replay
contract (the LIB-REF one, tools/fixture_replay.py REPLAY_FLAGS, plus the seed inject):

    seed_step=1 seed_mode=1      the match's step-1 state over every hash region, pre-body
    order_mode=2                 the recorded queue drives dispatch
    replay_dispatch_inject=1     exact MHOR v2 HASH before hash; exact ENTRY after AI
                                 and before the conditional count gate, including empty
    replay_suppress_enqueue=0    every enqueue runs for real (the suppression lost same-pass orders)
    replay_drop_net_issue=1      (mp:D37b) llm_strat_order_dispatch drops network-controlled
                                 players' orders: the recording holds their lockstep copies
    replay_session_mode=3        (mp:D37b, a lockstep recording) the sim BODY runs in the recorded
                                 SESSION_MODE; the frame around it stays single-process
    replay_seat=<slot>           (mp:D37b) PlayerSide = the recording's session.json slot (--seat)
    replay_ai_off=0              the AI runs
    synth_move=0                 no workload: the recording is the only order source
    clock track                  mh_clock.bin pins TOTAL_GAME_TIME per step (the recorded deltas)
    stop_step=N exit_on_stop=1   N = the last recorded step, on the match axis

THE CONFIGURATION FOLLOWS THE RECORDING. The recorder's mh_harness.log says `configuration (1)`
(mh.dll + mh_net.dll + mh_harness.dll, no libmh.dll -- what a player runs) or `(2)` (libmh.dll's
spine present -- the rig). The replay lane gets the same module set: libmh.dll is removed from the
lane for a (1) recording (ui_test refreshes only the satellites a lane already has, so the removal
sticks). `--config 1|2` overrides.

THE VERDICT compares the `state` column (never `combined`: it folds in the wall-clock/pacing regions
state_excluded() drops -- fixture_replay.py's ruling) and the clock column at every step both logs
carry. IDENTICAL, or the FIRST diverging step plus the non-excluded regions that differ there when
both logs carry `R` lines (the rig does; a player's region_hash_step=0 log does not, and then the
first step is all the tool can name). Exit 0 = IDENTICAL over >= --min-steps common steps.

BYTE-EXACT, IN ADDITION (mp:D42). When BOTH the recording and the replay lane carry a state
recording (`[desync] state_record=1` in `mh_net.ini` on each side -> `mh_match_state.bin` in the
match folder), `tools/state_record.py`'s `first_diff` judges them byte-exactly and the result prints
next to the hash verdict above -- extra evidence, never a second vote: it does not change `ok` / the
exit code, and it is skipped silently (no state recording on one or both sides is the common case).

Usage:
    python tools/replay_match_segment.py <match_or_process_dir> [--config auto|1|2] [--steps N]
    python tools/replay_match_segment.py <dir> --compare <replay_run_dir>    # no run, compare only
    python tools/replay_match_segment.py <client dir> --seat 1 --against <host dir>   # D37b oracle
        [--net-extra "pioneer_refill_fix=0"] [--map-file X.mpm] [--extra k=v]
    python tools/replay_match_segment.py <session dir> --shipped --segment N [--save NAME|PATH]
        [--carrier-save NAME|PATH]                                               # rc9.4 segment N
    python tools/replay_match_segment.py --selftest                          # offline, no rig
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))

import _rundir  # noqa: E402 -- the run-dir name contract (SES8 + SES1)
import mh_order_stream as order_stream
import replay_contract
import tmp_runs
from replay_contract import Refusal

SEG = {
    "orders": "mh_match_orders.bin",
    "clock": "mh_match_clock.bin",
    "seed": "mh_match_seed.bin",
    "log": "mh_match_harness.log",
}
PROC = {
    "orders": "mh_orders.bin",
    "clock": "mh_clock.bin",
    "seed": "mh_harness_seed.bin",
    "log": "mh_harness.log",
}
# The SHIPPED recording (mh.dll alone, no harness -- what a field report carries): the order recording
# (desync/order_capture.h, gzipped at the session close), the step-1 seed and the hash checkpoints
# (desync/replay_record.h). Each .bin may be raw or .gz.
SHIP = {
    "orders": "mh_rec_orders.bin",
    "clock": "mh_rec_clock.bin",
    "seed": "mh_rec_seed.bin",
    "hash": "mh_rec_hash.txt",
    "segments": "mh_rec_segments.txt",
}
LANE_NAME = {"orders": "mh_orders.bin", "clock": "mh_clock.bin", "seed": "mh_harness_seed.bin"}

REPLAY_FLAGS = {
    "seed_step": 1,
    "seed_mode": 1,
    "order_mode": 2,
    # MHOR v2 replaces both input phases; every real enqueue runs.
    "replay_suppress_enqueue": 0,
    "replay_dispatch_inject": 1,
    # mp:D37b: a lockstep recording STAGED every order issued for a network-controlled player; the
    # released copy is in the recording. The single-process replay (SESSION_MODE 2) would enqueue it
    # at once, a step early and twice -- so those issue calls are dropped (harness issue_detour).
    "replay_drop_net_issue": 1,
    "replay_ai_off": 0,
    "synth_move": 0,
    "fixed_step": 0,
    "region_hash_step": 0,
    "exit_on_stop": 1,
    "match_segment": 0,  # the replay's own session must not write a second segment beside it
}

# rows of "Available maps" (mp_host_el2.txt, from a `dump`): widget [1] origin (14,54), row i at
# y = 98 + 14*i, listed in the game's (FindFirstFile, case-folded) order of Maps\*.mpm.
MAP_ROW_X, MAP_ROW_Y0, MAP_ROW_DY = 80, 98, 14

STEP_RE = re.compile(r"^(\d+) ([0-9A-Fa-f]{16}) ([0-9A-Fa-f]{16}) ([0-9A-Fa-f]{16})")
OPEN_RE = re.compile(r"; \[match\] segment OPEN (\S+) at process step (\d+).*?step_base=(\d+)")
CONFIG_RE = re.compile(r"; \[harness\] configuration \((\d)\)")
ARM_RE = re.compile(r"; ==== mh replay harness armed: (.*?) ====")


# ---- reading a recording ------------------------------------------------------------------------


def _read_text(path):
    with open(path, "r", encoding="latin-1") as fh:
        return fh.read()


def parse_stream(text, base=0):
    """({match_step: (clock, combined, state)}, {match_step: [region hashes]}) from a harness log."""
    steps, regs = {}, {}
    for ln in text.splitlines():
        if ln.startswith("R "):
            p = ln.split()
            if len(p) > 2 and p[1].isdigit():
                regs[int(p[1]) - base] = [x.upper() for x in p[2:]]
            continue
        m = STEP_RE.match(ln)
        if m:
            step = int(m.group(1)) - base
            if step in steps:
                raise Refusal("duplicate reference step %d" % step)
            steps[step] = tuple(x.upper() for x in m.groups()[1:])
    return steps, regs


HASH_HDR_RE = re.compile(r"every (\d+) steps.*?hash_kind=(\d).*?configuration \((\d)\)")


def parse_hash_file(text):
    """mh_rec_hash.txt (desync/replay_record.h) -> (meta, {match_step: (None, None, STATE)}).

    The checkpoints carry only the state hash: the clock slot is None and compare() skips it."""
    meta, steps = {}, {}
    for ln in text.splitlines():
        if ln.startswith(";"):
            m = HASH_HDR_RE.search(ln)
            if m:
                meta = dict(every=int(m.group(1)), kind=int(m.group(2)), config=int(m.group(3)))
            continue
        p = ln.split()
        if not p:
            continue
        if (
            len(p) != 2
            or not p[0].isdigit()
            or int(p[0]) < 1
            or not re.fullmatch(r"[0-9A-Fa-f]{16}", p[1])
        ):
            raise Refusal("malformed recorded checkpoint: " + ln[:120])
        step = int(p[0])
        if step in steps:
            raise Refusal("duplicate recorded checkpoint %d" % step)
        steps[step] = (None, None, p[1].upper())
    return meta, steps


SEG_LINE_RE = re.compile(r"^segment (\d+) (.*)$")
SEG_KV_RE = re.compile(r'(\w+)=("[^"]*"|\S+)')


def parse_segments(text):
    """mh_rec_segments.txt (desync/replay_record.h) -> ({n: dict(step, kind, ...)}, [sanity lines]).

    Values stay strings except `step` / `prev_step` (int); quoted values are unquoted."""
    segs, sanity = {}, []
    for ln in text.splitlines():
        if ln.startswith("sanity "):
            sanity.append(ln)
            continue
        m = SEG_LINE_RE.match(ln)
        if not m:
            continue
        d = {}
        for k, v in SEG_KV_RE.findall(m.group(2)):
            d[k] = v[1:-1] if v.startswith('"') else v
        for k in ("step", "prev_step"):
            if k in d and d[k].isdigit():
                d[k] = int(d[k])
        segs[int(m.group(1))] = d
    return segs, sanity


def fnv1a64_file(path):
    """The FNV-1a 64 of a file, as replay_record.cpp's file_fnv64 computes it (16 hex, upper)."""
    h = 0xCBF29CE484222325
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 16)
            if not chunk:
                break
            for c in chunk:
                h = ((h ^ c) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return "%016X" % h


def cut_streams(orders_src, clock_src, start, outdir):
    """Cut complete phase pairs and the clock on the existing session step axis."""
    with open(clock_src, "rb") as fh:
        clock_raw = fh.read()
    if len(clock_raw) % 8:
        raise Refusal("truncated clock track")
    with open(orders_src, "rb") as fh:
        raw = fh.read()
    try:
        order_stream.decode(raw, first_step=1, steps=len(clock_raw) // 8)
        cut = order_stream.cut(raw, start)
    except order_stream.Error as e:
        raise Refusal(str(e)) from e
    os.makedirs(outdir, exist_ok=True)
    clock = os.path.join(outdir, SEG["clock"])
    with open(clock, "wb") as fh:
        fh.write(clock_raw[(start - 1) * 8 :])
    orders = os.path.join(outdir, SEG["orders"])
    with open(orders, "wb") as fh:
        fh.write(cut)
    kept = sum(len(s.records) for s in order_stream.decode(cut) if s.phase == order_stream.ENTRY)
    return orders, clock, kept


def slice_segment(rec, n, outdir):
    """rc9.4: re-point a shipped recording at its segment `n`. -> the new rec dict: seed = segment n's
    seed (unpacked), orders/clock cut at its first step, the checkpoints of [start, next start) renumbered
    so the segment's first step is 1, `segment` = its parsed line. Raises Refusal by name."""
    import gzip

    segs = rec.get("segments") or {}
    if n not in segs:
        raise Refusal(
            "no segment %d in %s (segments: %s)"
            % (
                n,
                SHIP["segments"],
                ", ".join(str(k) for k in sorted(segs)) or "none -- a pre-rc9.4 recording",
            )
        )
    seg = segs[n]
    start = seg.get("step")
    if not isinstance(start, int) or start < 1:
        raise Refusal("segment %d has no first step" % n)
    leaf = seg.get("seed", "")
    src = _ship_file(rec["dir"], leaf) if leaf.endswith(".bin") else None
    if not src:
        raise Refusal("segment %d has no seed file (seed=%s)" % (n, leaf or "?"))
    os.makedirs(outdir, exist_ok=True)
    seed = os.path.join(outdir, SEG["seed"])
    if src.endswith(".gz"):
        with gzip.open(src, "rb") as fi, open(seed, "wb") as fo:
            shutil.copyfileobj(fi, fo)
    else:
        shutil.copyfile(src, seed)
    orders, clock, kept = cut_streams(rec["files"]["orders"], rec["files"]["clock"], start, outdir)
    world = None
    sleaf = seg.get("scene", "")
    ssrc = _ship_file(rec["dir"], sleaf) if sleaf.endswith(".bin") else None
    if (
        ssrc
    ):  # the scene dump (desync/replay_record.h SCENE_NAME): the whole bound world at this boundary
        world = os.path.join(outdir, "mh_world_in.bin")
        if ssrc.endswith(".gz"):
            with gzip.open(ssrc, "rb") as fi, open(world, "wb") as fo:
                shutil.copyfileobj(fi, fo)
        else:
            shutil.copyfile(ssrc, world)
    nxt = min(
        [s["step"] for k, s in segs.items() if k > n and isinstance(s.get("step"), int)] or [0]
    )
    ref = {
        s - (start - 1): v
        for s, v in rec["ref_steps"].items()
        if s >= start and (not nxt or s < nxt)
    }
    print(
        "  segment %d: %s at session step %d%s, seed %s; %d order record(s) kept, %d checkpoint(s) in it"
        % (
            n,
            seg.get("kind"),
            start,
            (" (next segment at %d)" % nxt) if nxt else " (the last)",
            leaf,
            kept,
            len(ref),
        )
    )
    return dict(
        rec,
        files=dict(rec["files"], seed=seed, orders=orders, clock=clock),
        base=start - 1,
        ref_steps=ref,
        world_blob=world,
        segment=seg,
        segment_n=n,
        segment_len=(nxt - start) if nxt else 0,
    )


def find_save(spec, recorded_name=None):
    """A save to load in the replay lane: an existing PATH, else a NAME (no extension) from the committed
    scenario saves or the polygon's save dir (ui_test.resolve_save). -> path or None."""
    if spec and os.path.isfile(spec):
        return spec
    name = spec or recorded_name
    if not name:
        return None
    import machine_config as machine
    import ui_test

    p = ui_test.resolve_save(name, os.path.join(machine.POLYGON, "save"))
    return p if os.path.isfile(p) else None


_SAVES = os.path.join(REPO, "tools", "uiscripts", "saves")
DEFAULT_VEHICLE_SAVE = os.path.join(_SAVES, "5-kofu-c.sav")
# The stock campaign save to LOAD for a scene replay, by the segment's planet. The scene overwrites every
# bound region and the heap nav graph, but NOT the AI's private heap state (built when the planet session
# begins): a vehicle on the SAME planet starts the AI from the same private state, one on another planet
# leaves it the vehicle's. MEASURED (2026-10-16): a new campaign on Nortus replays IDENTICAL over
# nortus-pre-c and DIVERGES at step 64 (the first AI order) over 5-kofu-c / 2-almost; a planet-7 session
# replays IDENTICAL over 5-kofu-c for 2800 steps (its AI never reaches a decision the private state
# changes). So: same-planet vehicle when the repo has one, else the default; --carrier-save overrides.
VEHICLE_BY_PLANET = {
    1: os.path.join(_SAVES, "nortus-pre-c.sav"),
    2: os.path.join(_SAVES, "2-almost.sav"),
    5: os.path.join(_SAVES, "5-kofu-c.sav"),
    18: os.path.join(_SAVES, "ayy30.sav"),
    6: os.path.join(_SAVES, "6-taalor-6-c.sav"),
}


def pick_vehicle(seg):
    """The stock vehicle save for a segment (see VEHICLE_BY_PLANET)."""
    try:
        planet = int(seg.get("planet_after"))
    except (TypeError, ValueError):
        planet = None
    path = VEHICLE_BY_PLANET.get(planet)
    return path if path and os.path.isfile(path) else DEFAULT_VEHICLE_SAVE


RAW_FIXUPS = False  # --raw-fixups: import the trailer as recorded


def _block_names():
    """[(rid name, len, region name)] from mh_world_snapshot.gen.h -- the world blob's block order."""
    path = os.path.join(REPO, "src", "mh_dll", "mh", "addr", "mh_world_snapshot.gen.h")
    with open(path, encoding="utf-8") as fh:
        t = fh.read()
    return [(a, int(b), c) for a, b, c in re.findall(r'\{(RID_\w+), (\d+)u, "([^"]*)"\}', t)]


def _pointer_free_fixup_regions():
    """Read the authoritative scalar-array policy shared by capture and import."""
    path = os.path.join(REPO, "src", "mh_dll", "libmh", "state", "world_fixup.h")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    start = text.index("POINTER_FREE_REGIONS[] = {")
    end = text.index("\n};", start)
    return frozenset(re.findall(r"mh::state::(RID_\w+)", text[start:end]))


def _scene_region_ids():
    path = os.path.join(REPO, "src", "mh_dll", "mh", "addr", "mh_regions.gen.h")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return {
        name: int(number)
        for name, number in re.findall(r"^\s*(RID_\w+)\s*=\s*(\d+)\s*,", text, re.M)
    }


def _scene_schema(blocks, ids):
    """Compute the native world schema over the supplied generated descriptors."""
    h = 2166136261

    def add(data):
        nonlocal h
        for byte in data:
            h = ((h ^ byte) * 16777619) & 0xFFFFFFFF

    import struct

    add(struct.pack("<II", 2, len(blocks)))
    for rid, minimum, name in blocks:
        add(struct.pack("<II", ids[rid], minimum))
        add(name.encode("ascii"))
    return h


def clean_scene_fixups(blob, blocks=None):
    """Return (blob, dropped, kept), removing only proven scalar-holder fixups.

    Validate recognized scene framing and the original trailer before rewriting.
    Unknown pointer-bearing entries and all world/nav/extension bytes survive.
    """
    import struct
    import mp_analyze

    if len(blob) < 8 or blob[:8] != b"MHWRLD\x00\x01":
        return blob, 0, 0
    if len(blob) < 96:
        raise Refusal("truncated scene header")
    fmt, schema, count, payload_len = struct.unpack_from("<IIII", blob, 8)
    if fmt != 2:
        raise Refusal("unsupported scene format")
    nav_off, nav_len, fix_len = struct.unpack_from("<III", blob, 84)
    if not nav_off or nav_off != 96 + payload_len or nav_off + nav_len > len(blob):
        raise Refusal("invalid scene navigation framing")
    blocks = blocks if blocks is not None else _block_names()
    ids = _scene_region_ids()
    try:
        expected_schema = _scene_schema(blocks, ids)
        legacy_blocks = [
            (rid, 96 if rid == "RID_ORDER_TASKS" and minimum == 128 else minimum, name)
            for rid, minimum, name in blocks
        ]
        legacy_schema = _scene_schema(legacy_blocks, ids)
    except (KeyError, UnicodeEncodeError, struct.error) as exc:
        raise Refusal("invalid scene block descriptors") from exc
    if count != len(blocks) or schema not in (expected_schema, legacy_schema):
        raise Refusal("unrecognized scene schema")
    if schema != expected_schema:
        blocks = legacy_blocks

    lengths = []
    cursor = 96
    native = {"RID_STORAGE_POLICY", "RID_ORDER_TASKS", "RID_ORDER_CAMPAIGN"}
    for rid_name, minimum, name in blocks:
        if cursor + 8 > nav_off:
            raise Refusal("truncated scene block header")
        rid, length = struct.unpack_from("<II", blob, cursor)
        end = cursor + 8 + length
        if rid != ids[rid_name] or end > nav_off:
            raise Refusal("invalid scene block identity or extent: %s" % name)
        if rid_name in native:
            try:
                mp_analyze.seed_region_layout(
                    memoryview(blob)[cursor + 8 : end],
                    entries=[{"name": name, "region": rid_name[4:], "offset": 0, "size": minimum}],
                )
            except ValueError as exc:
                raise Refusal("scene %s framing: %s" % (name, exc)) from exc
            if rid_name == "RID_ORDER_TASKS":
                task_schema = struct.unpack_from("<I", blob, cursor + 12)[0]
                if (minimum, task_schema) not in ((96, 1), (128, 2)):
                    raise Refusal("scene order-task schema disagrees with world schema")
        elif length != minimum:
            raise Refusal("invalid scene block extent: %s" % name)
        lengths.append(length)
        cursor = end
    if cursor != nav_off:
        raise Refusal("scene block payload has trailing bytes")
    if not fix_len:
        return blob, 0, 0
    t = nav_off + nav_len
    if fix_len < 32 or t + fix_len > len(blob):
        raise Refusal("truncated scene fixup trailer")
    magic, ver, nmod, nent, checksum = struct.unpack_from("<IHHII", blob, t)
    if (
        magic != 0x5846484D
        or ver != 1
        or nmod > 64
        or nent > 65536
        or 32 + nmod * 40 + nent * 16 != fix_len
    ):
        raise Refusal("invalid scene fixup framing")
    view = memoryview(blob)
    mods = view[t + 32 : t + 32 + nmod * 40]
    ents = view[t + 32 + nmod * 40 : t + fix_len]

    def fnv(chunks):
        value = 2166136261
        for chunk in chunks:
            for byte in chunk:
                value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
        return value

    if fnv((mods, ents)) != checksum:
        raise Refusal("invalid scene fixup checksum")
    index_by_rid = {ids[rid]: i for i, (rid, _, _) in enumerate(blocks)}
    pointer_free = _pointer_free_fixup_regions()
    dropped_offsets = []
    for pos in range(0, len(ents), 16):
        block, kind, module, offset, arg, arg2 = struct.unpack_from("<HBBIII", ents, pos)
        if block >= len(blocks) or offset + 4 > lengths[block] or kind not in (1, 2, 3):
            raise Refusal("invalid scene fixup entry")
        if blocks[block][0] in native:
            raise Refusal("fixup references a native-only holder")
        if kind == 1:
            pointee = index_by_rid.get(arg)
            if pointee is None or blocks[pointee][0] in native or arg2 + 4 > lengths[pointee]:
                raise Refusal("invalid scene fixup region target")
        if kind == 2:
            if module >= nmod:
                raise Refusal("scene fixup references an absent module")
            size = struct.unpack_from("<I", mods, module * 40 + 32)[0]
            if arg >= size:
                raise Refusal("scene fixup module offset is out of bounds")
        if blocks[block][0] in pointer_free:
            dropped_offsets.append(pos)
    dropped = len(dropped_offsets)
    kept = nent - dropped
    if not dropped:
        return blob, 0, kept
    keep = bytearray()
    start = 0
    for pos in dropped_offsets:
        keep.extend(ents[start:pos])
        start = pos + 16
    keep.extend(ents[start:])
    header = bytearray(view[t : t + 32])
    struct.pack_into("<II", header, 8, kept, fnv((mods, keep)))
    new_fix_len = 32 + len(mods) + len(keep)
    out = b"".join(
        (
            view[:92],
            struct.pack("<I", new_fix_len),
            view[96:t],
            header,
            mods,
            keep,
            view[t + fix_len :],
        )
    )
    return out, dropped, kept


def scene_build_mismatch(blob_path, lane):
    """A scene dump carries the identity (PE timestamp + image size) of the recording build's own
    modules in its fixup trailer; libmh refuses the import (rc -23, 'mixed-build pair') when the lane's
    copy of one of them is a different build, because the dump's rebased pointers only fit that image.
    -> a message naming the first mismatching module, or None. Unreadable/absent trailer -> None
    (libmh then judges it)."""
    import struct

    try:
        with open(blob_path, "rb") as fh:
            b = fh.read()
    except OSError:
        return None
    i = b.rfind(b"MHFX")
    if i < 0 or i + 32 > len(b):
        return None
    _magic, _ver, mc, _ec = struct.unpack_from("<IHHI", b, i)
    for k in range(min(mc, 16)):
        o = i + 32 + k * 40
        if o + 40 > len(b):
            return None
        name = b[o : o + 28].split(b"\x00")[0].decode("ascii", "replace")
        tds, soi, flags = struct.unpack_from("<III", b, o + 28)
        if not flags & 1:  # FIXUP_MOD_OURS
            continue
        f = os.path.join(lane, name)
        try:
            with open(f, "rb") as fh:
                hd = fh.read(4096)
            pe = struct.unpack_from("<I", hd, 0x3C)[0]
            ts = struct.unpack_from("<I", hd, pe + 8)[0]
            sz = struct.unpack_from("<I", hd, pe + 24 + 56)[0]
        except (OSError, struct.error):
            continue
        if (ts, sz) != (tds, soi):
            return (
                "the scene dump was recorded by a different build: its %s is stamp %08X / size %X, "
                "this replay's is %08X / %X. A dump replays only with the build that recorded it "
                "(libmh refuses the import: fixup trailer rc -23); use that build's replay tool."
                % (name, tds, soi, ts, sz)
            )
    return None


def segment_scene(rec, save_spec=None, carrier_spec=None, force=False):
    """rc9.4: the save the replay lane loads for a segment replay. -> (path, note). A save_load segment
    replays on the save it recorded, and the content hash must match; any other kind needs a carrier."""
    seg = rec["segment"]
    kind = seg.get("kind")
    if rec.get("world_blob") and not carrier_spec and not (kind == "save_load" and save_spec):
        # SELF-CONTAINED REPORT: the recording carries its own scene (the whole bound world, imported over
        # whatever scene the lane loads), so ANY stock campaign save is only the vehicle that gets the game
        # into a session -- the carrier's map, units and tables are all overwritten.
        path = pick_vehicle(seg)
        if not os.path.isfile(path):
            raise Refusal("the stock vehicle save %s is missing" % path)
        return path, (
            "the recording's own SCENE DUMP (mh_rec_scene, %d bytes) imported over the stock vehicle save %s"
            % (os.path.getsize(rec["world_blob"]), os.path.basename(path))
        )
    if kind == "save_load" and not carrier_spec:
        want = seg.get("file_fnv")
        path = find_save(save_spec, seg.get("source"))
        if not path:
            raise Refusal(
                "segment %s loaded save %r (%s bytes, FNV %s): pass it with --save NAME|PATH"
                % (rec["segment_n"], seg.get("source"), seg.get("file_bytes"), want)
            )
        got = fnv1a64_file(path)
        if want and got != want.upper() and not force:
            raise Refusal(
                "save %s has content hash %s, the recording loaded %s -- not the same file (--force-save "
                "replays it anyway)" % (path, got, want)
            )
        return path, "the recorded save (content hash %s %s)" % (
            got,
            "matches" if got == (want or "").upper() else "FORCED",
        )
    if not carrier_spec:
        raise Refusal(
            "segment %s is a %s boundary: there is no save that IS its scene -- pass --carrier-save NAME|PATH "
            "(a save on planet %s; the seed overwrites the hashed state, the rest is the carrier's)"
            % (rec["segment_n"], kind, seg.get("planet_after"))
        )
    path = find_save(carrier_spec)
    if not path:
        raise Refusal("--carrier-save %s: no such save" % carrier_spec)
    return path, "CARRIER %s (the unhashed state is the carrier's, not the recording's)" % path


def load_walk_script():
    """rc9.4: the segment replay's walk -- main menu -> Load game (the deployed save is the newest, i.e.
    the preselected row) -> in game; the harness injects the segment seed at its step 1."""
    return (
        "# GENERATED by tools/replay_match_segment.py (rc9.4 --segment): load the scene save, then the\n"
        "# harness injects the segment seed at step 1 and replays the cut orders/clock.\n"
        "settled value:108\nclickv 108\npresent Load game\nsettled Load game\nclickl Load game\n"
        "absent Load game\ngamemode 2\n"
        "log REPLAY in-game (segment), the harness owns the run from here\nend\n"
    )


def _ship_file(path, name):
    """The shipped recording `name` in `path`: the raw file, else its .gz, else None."""
    for cand in (name, name + ".gz"):
        f = os.path.join(path, cand)
        if os.path.isfile(f):
            return f
    return None


def stage_shipped(path, outdir):
    """Unpack a shipped recording's three replay inputs into `outdir` under the segment names.
    -> {orders, clock, seed} paths. Raises Refusal naming what is missing."""
    import gzip

    found = {k: _ship_file(path, SHIP[k]) for k in ("orders", "clock", "seed")}
    missing = [SHIP[k] + "[.gz]" for k, v in found.items() if not v]
    if missing:
        raise Refusal("shipped recording incomplete, missing %s" % ", ".join(missing))
    os.makedirs(outdir, exist_ok=True)
    out = {}
    for k, src in found.items():
        dst = os.path.join(outdir, SEG[k])
        if src.endswith(".gz"):
            with gzip.open(src, "rb") as fi, open(dst, "wb") as fo:
                shutil.copyfileobj(fi, fo)
        else:
            shutil.copyfile(src, dst)
        out[k] = dst
    return out


def _segments_config(path):
    """The `configuration (N)` the recorder wrote into mh_rec_segments.txt's header line, or None."""
    head = (_read_text(path) if path else "").splitlines()[:1]
    m = re.search(r"configuration \((\d)\)", head[0] if head else "")
    return int(m.group(1)) if m else None


def resolve_shipped(path, sj=None, workdir=None):
    """A session folder holding mh.dll's own recording (mh_rec_*) -> a resolve() dict whose reference
    stream is the hash checkpoints (mh_rec_hash.txt), not a harness log."""
    sj = sj if sj is not None else _session_json(path)
    hp = _ship_file(path, SHIP["hash"])
    meta, steps = parse_hash_file(_read_text(hp)) if hp else ({}, {})
    sp = _ship_file(path, SHIP["segments"])
    segs, sanity = parse_segments(_read_text(sp)) if sp else ({}, [])
    files = stage_shipped(path, replay_contract.child_dir(workdir, "shipped"))
    return dict(
        kind="shipped",
        dir=path,
        snap_dir=path,
        files=files,
        base=0,
        map=(sj or {}).get("map"),
        slot=(sj or {}).get("slot"),
        lockstep=bool((sj or {}).get("lockstep_step_ms")),
        role=(sj or {}).get("role"),
        session_kind=(sj or {}).get("mode"),
        config=meta.get("config") or _segments_config(sp),
        arm={},
        ref="",
        ref_steps=steps,
        hash_every=meta.get("every"),
        hash_kind=meta.get("kind") or 1,
        segments=segs,
        sanity=sanity,
    )


def arm_flags(text):
    """The recorder's `; ==== mh replay harness armed: k=v ... ====` banner as a dict (last one)."""
    got = {}
    for m in ARM_RE.finditer(text):
        got = dict(kv.split("=", 1) for kv in m.group(1).split() if "=" in kv)
    return got


def config_of(text):
    m = CONFIG_RE.findall(text)
    return int(m[-1]) if m else None


def hash_kind_of(*texts):
    """tooling:TL-HARN-INCHASH: the hash kind a recording's per-step hashes carry -- the first of
    `texts` that states one (mp_analyze.hash_kind_of_text: last kind-bearing line), else 1 (a log that
    states none predates the item, when only the FNV walk existed)."""
    import mp_analyze

    for t in texts:
        k = mp_analyze.hash_kind_of_text(t)
        if k is not None:
            return k
    return 1


def kind_refusal(judged_kind, replay_log_text, judged_label="the recording"):
    """The named refusal when the replay hashed with another kind than the stream it is judged
    against, else None. A replay run on a DLL that predates the knob reads as kind 1."""
    import mp_analyze

    return mp_analyze.kind_mismatch(
        judged_kind, mp_analyze.hash_kind_of_text(replay_log_text), judged_label, "the replay"
    )


def _session_json(d):
    return replay_contract.session_json(d)


def sessions_of_process(logs_dir, proc_leaf):
    """[(leaf, session.json)] of the session folders whose process_dir names `proc_leaf`, by time.

    By TIME, not by raw name: SES8 (`YYYY-MM-DDTHH-MM-SSZ_...`) and SES1 (`YYYYMMDDTHHMMSSZ_...`)
    names do not sort together as strings (tools/_rundir.py sort_key)."""
    out = []
    for d in sorted(glob.glob(os.path.join(logs_dir, "*")), key=_rundir.sort_key):
        j = _session_json(d)
        if j and j.get("process_dir") == proc_leaf:
            out.append((os.path.basename(d), j))
    return out


def is_shipped_only(path):
    """True for a folder that holds mh.dll's own recording and no harness stream."""
    path = os.path.abspath(path)
    has_ship = all(_ship_file(path, SHIP[k]) for k in ("orders", "clock", "seed"))
    has_harness = any(
        os.path.isfile(os.path.join(path, n))
        for n in (
            SEG["orders"],
            PROC["orders"],
        )  # a harness ORDER stream; a bare log is only a hash trail
    )
    return has_ship and not has_harness


def locate_recording(path, session=None, workdir=None):
    """A field report (the folder the launcher built, or its .zip) or a session folder -> (the session
    folder to replay, a note). A zip is unpacked in this run's owned workspace. A report holds its
    sessions at logs/<session>/; the one replayed is --session, else the newest that carries a recording
    (every session is listed so a different one can be named)."""
    import zipfile

    p = os.path.abspath(path.rstrip("\\/"))
    note = ""
    if os.path.isfile(p) and p.lower().endswith(".zip"):
        dst = replay_contract.child_dir(workdir, "unzip")
        with zipfile.ZipFile(p) as z:
            z.extractall(dst)
        note = "  unpacked %s -> %s" % (p, dst)
        p = dst
    if not os.path.isdir(p):
        return path, note  # resolve() names it
    if _ship_file(p, SHIP["seed"]) or os.path.isfile(os.path.join(p, SEG["orders"])):
        return p, note
    logs = os.path.join(p, "logs")
    if not os.path.isdir(logs):
        return p, note
    cands = sorted(
        d
        for d in os.listdir(logs)
        if os.path.isdir(os.path.join(logs, d)) and _ship_file(os.path.join(logs, d), SHIP["seed"])
    )
    if session:
        cands = [d for d in cands if session in d]
    if not cands:
        return p, note
    pick = cands[-1]
    if len(cands) > 1:
        note += (
            "\n  report holds %d recorded sessions (%s); replaying %s -- --session picks another"
            % (
                len(cands),
                ", ".join(cands),
                pick,
            )
        )
    return os.path.join(logs, pick), note


def resolve(path, shipped=False, workdir=None):
    """The recording in `path` -> dict(kind, files{orders,clock,seed,log}, base, map, config, ...).

    Precedence: a complete harness segment, then mh.dll's shipped recording (mh_rec_*; `shipped=True`
    forces it), then a process recording. Raises Refusal with the reason when nothing replays."""
    path = os.path.abspath(path.rstrip("\\/"))
    if not os.path.isdir(path):
        raise Refusal("no such folder: %s" % path)
    logs_dir = os.path.dirname(path)
    sj = _session_json(path)
    has_ship = all(_ship_file(path, SHIP[k]) for k in ("orders", "clock", "seed"))
    if shipped:
        return resolve_shipped(path, sj, workdir)
    if os.path.isfile(os.path.join(path, SEG["log"])) or os.path.isfile(
        os.path.join(path, SEG["orders"])
    ):
        files = {k: os.path.join(path, v) for k, v in SEG.items()}
        missing = [
            SEG[k] for k in ("orders", "clock", "seed", "log") if not os.path.isfile(files[k])
        ]
        if missing and has_ship:
            return resolve_shipped(path, sj, workdir)
        if missing:
            raise Refusal(
                "segment incomplete, missing %s -- the recorder ran without order_mode=1 "
                "(no orders/clock) or with seed_mode!=0 (no seed): nothing to replay from"
                % ", ".join(missing)
            )
        log = _read_text(files["log"])
        m = OPEN_RE.search(log)
        if not m:
            raise Refusal(
                "%s has no `; [match] segment OPEN` line -- step_base unknown" % SEG["log"]
            )
        base = int(m.group(3))
        proc_leaf = (sj or {}).get("process_dir")
        proc_log = os.path.join(logs_dir, proc_leaf, PROC["log"]) if proc_leaf else None
        arm = _read_text(proc_log) if proc_log and os.path.isfile(proc_log) else ""
        return dict(
            kind="segment",
            dir=path,
            snap_dir=path,
            files=files,
            base=base,
            map=(sj or {}).get("map"),
            slot=(sj or {}).get("slot"),
            lockstep=bool((sj or {}).get("lockstep_step_ms")),
            role=(sj or {}).get("role"),
            session_kind=(sj or {}).get("mode"),
            config=config_of(arm),
            arm=arm_flags(arm),
            ref=log,
            # TL-HARN-INCHASH: the segment's OPEN line states the kind itself (no token = kind 1);
            # the process log's fingerprint line is the fallback.
            hash_kind=hash_kind_of(log, arm),
        )
    if has_ship:
        return resolve_shipped(path, sj, workdir)
    # a session folder without a segment (pre-SES7) -> its process folder
    if sj and sj.get("process_dir") and not os.path.isfile(os.path.join(path, PROC["orders"])):
        return resolve(os.path.join(logs_dir, sj["process_dir"]), workdir=workdir)
    files = {k: os.path.join(path, v) for k, v in PROC.items()}
    missing = [PROC[k] for k in ("orders", "clock", "seed", "log") if not os.path.isfile(files[k])]
    if missing:
        raise Refusal(
            "no match segment and no process recording here (missing %s)" % ", ".join(missing)
        )
    ref = _read_text(files["log"])
    arm = arm_flags(ref)
    if arm.get("seed_step") != "1" or arm.get("seed_mode") != "0":
        raise Refusal(
            "the process seed was not dumped at process step 1 (armed seed_step=%s seed_mode=%s)"
            % (arm.get("seed_step"), arm.get("seed_mode"))
        )
    played = [
        (leaf, j)
        for leaf, j in sessions_of_process(logs_dir, os.path.basename(path))
        if (j.get("final_clock_ms") or 0) > 0
    ]
    if len(played) != 1:
        raise Refusal(
            "a process recording replays only when exactly ONE match of that process ran sim steps "
            "(its seed is process step 1); found %d: %s -- use that match's mp:SES7 segment"
            % (len(played), ", ".join(leaf for leaf, _ in played) or "none")
        )
    return dict(
        kind="process",
        dir=path,
        snap_dir=os.path.join(logs_dir, played[0][0]),
        files=files,
        base=0,
        map=played[0][1].get("map"),
        slot=played[0][1].get("slot"),
        lockstep=bool(played[0][1].get("lockstep_step_ms")),
        role=played[0][1].get("role"),
        session_kind=played[0][1].get("mode"),
        config=config_of(ref),
        arm=arm,
        ref=ref,
        session=played[0][0],
        hash_kind=hash_kind_of(ref),
    )


def snap_steps(snap_dir):
    """{step: path} of the desync watch's snapshots in a match folder (mh_desync_snap_<step>.bin)."""
    out = {}
    for p in glob.glob(os.path.join(snap_dir or "", "mh_desync_snap_*.bin")):
        m = re.search(r"mh_desync_snap_(\d+)\.bin$", p)
        if m:
            out[int(m.group(1))] = p
    return out


def match_state_path(dir_):
    """The mh_match_state*.bin state recording (mp:D40/D42) in `dir_`, or None. Globs rather than
    the fixed name because a match folder that already holds one gets `mh_match_state_<n>.bin`
    (docs/state-record.md); the first (lexically) match is the one this match folder wrote.

    mp:D46: mh.dll gzips the file after the match and deletes the raw one, so the folder may hold
    `mh_match_state.bin.gz` instead (state_record.load reads both). A recording is named by its raw
    stem: when BOTH forms exist (a kill between the .gz rename and the raw delete) the raw file is
    returned, and a `.gz.tmp` (an unfinished compress) matches neither glob."""
    if not dir_:
        return None
    stems = set()
    for p in glob.glob(os.path.join(dir_, "mh_match_state*.bin")):
        stems.add(p)
    for p in glob.glob(os.path.join(dir_, "mh_match_state*.bin.gz")):
        stems.add(p[: -len(".gz")])
    cands = sorted(stems)
    if not cands:
        return None
    return cands[0] if os.path.exists(cands[0]) else cands[0] + ".gz"


def snap_cadence(steps):
    """(every, max) that makes the replay dump at every recorded snapshot step (their gcd)."""
    import math

    if not steps:
        return 0, 0
    g = 0
    for s in steps:
        g = math.gcd(g, s)
    return g, max(steps) // g


def diff_snaps(a_path, b_path):
    """[region names whose VERDICT streams differ] between two MHSN snapshots of one step."""
    import mp_desync_snap_diff as sd

    a, b = sd.read_snap(a_path), sd.read_snap(b_path)
    if a["step"] != b["step"] or a["fp"] != b["fp"]:
        raise Refusal(
            "snapshot pair %s / %s is not comparable (step or manifest)" % (a_path, b_path)
        )
    names = [r["name"] if isinstance(r, dict) else str(r) for r in sd.load_manifest()]
    return [
        names[i] if i < len(names) else "col%d" % i
        for i, (x, y) in enumerate(zip(a["regions"], b["regions"]))
        if x != y
    ]


def clock_steps(path):
    size = os.path.getsize(path)
    if size % 8:
        raise Refusal("truncated clock track")
    return size // 8


def order_records(path):
    try:
        return sum(len(s.records) for s in order_stream.load(path) if s.phase == order_stream.ENTRY)
    except order_stream.Error as e:
        raise Refusal(str(e)) from e


# ---- comparing ----------------------------------------------------------------------------------


def excluded_columns():
    """Positional indexes of the state_excluded() regions, plus the column names."""
    import fixture_replay
    import mp_analyze

    names = list(mp_analyze.REGION_NAMES)
    ex = fixture_replay.excluded_names()
    return names, {i for i, n in enumerate(names) if n in ex}


def compare(ref_steps, ref_regs, rep_steps, rep_regs, names=None, excluded=frozenset()):
    """-> dict(common, first, what, regions). `first` is None when every common step agrees."""
    common = sorted(set(ref_steps) & set(rep_steps))
    first, what, last_ok = None, None, None
    for s in common:
        a, b = ref_steps[s], rep_steps[s]
        # a shipped recording's checkpoints (mh_rec_hash.txt) carry no clock: None is not compared
        clock_bad = a[0] is not None and b[0] is not None and a[0] != b[0]
        if a[2] != b[2] or clock_bad:
            first = s
            what = "state" if a[2] != b[2] else "clock"
            break
        last_ok = s
    regions = []
    if first is not None and first in ref_regs and first in rep_regs:
        for i, (x, y) in enumerate(zip(ref_regs[first], rep_regs[first])):
            if x != y and i not in excluded:
                regions.append(names[i] if names and i < len(names) else "col%d" % i)
    return dict(common=len(common), first=first, what=what, regions=regions, last_ok=last_ok)


def judge_state_recording(rec_path, rep_path):
    """mp:D42: judge two state recordings BYTE-EXACTLY via state_record.first_diff, alongside (never
    in place of) the hash verdict above -- a separate, additional oracle, not a replacement for it.
    -> (ok, [lines to print]); ok is True/False/None (None = not judged: a path is missing, or the
    files did not decode/compare -- the caller's exit code stays governed by the hash verdict only).
    """
    if not rec_path or not rep_path:
        return None, []
    import state_record

    lines = ["  state recording (byte-exact, mp:D42): %s vs %s" % (rec_path, rep_path)]
    try:
        res = state_record.first_diff(state_record.load(rec_path), state_record.load(rep_path))
    except (ValueError, OSError) as e:
        lines.append("  state recording judge: ERROR -- %s" % e)
        return None, lines
    if res["identical"]:
        lines.append(
            "  state recording: IDENTICAL over its own steps %d..%d (this file's own step axis -- "
            "see mh_net.log's STATE RECORD step axis line for the offset to the match-step axis above)"
            % (res["first_step"], res["last_step"])
        )
        return True, lines
    lines.append("  state recording: FIRST DIFF at its own step %d" % res["step"])
    for d in res["diffs"]:
        loc = ""
        if d.get("field"):
            rec_str = "record %d, " % d["record"] if d.get("record") is not None else ""
            loc = "  (%sfield=%s)" % (rec_str, d["field"])
        elif d.get("note"):
            loc = "  (%s)" % d["note"]
        lines.append("    %-20s offset 0x%x len %d%s" % (d["region"], d["offset"], d["len"], loc))
    return False, lines


# ---- running ------------------------------------------------------------------------------------


def map_row(maps_dir, map_name):
    """Row index of `map_name` in "Available maps" (case-insensitive), or None."""
    if not map_name:
        return 0, None
    files = sorted(
        (f for f in os.listdir(maps_dir) if f.lower().endswith(".mpm")), key=lambda f: f.upper()
    )
    for i, f in enumerate(files):
        if f.lower() == map_name.lower():
            return i, os.path.splitext(map_name)[0].lower()
    return None, None


SLOT_ROW_Y0, SLOT_ROW_DY = (
    115,
    17,
)  # lobby slot i's state spinner: click 70 y (row 1 = 132, row 2 = 149)
PLAYER_DESC = 0x34  # llm_strat_player_desc stride; Players[8] = the `players` hash region
FLAG_NET, FLAG_COMPUTER = 0x04, 0x0B


def seed_players(seed_path):
    """Players[] decoded using actual seed framing, including the native canonical tail.

    Missing files retain the legacy caller behavior. A present malformed seed is a refusal,
    never an implicit one-computer roster. Old native-free seeds retain their stock geometry.
    """
    from mp_analyze import seed_region_layout

    try:
        with open(seed_path, "rb") as fh:
            blob = fh.read()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Refusal("%s: cannot read recorded roster: %s" % (seed_path, exc)) from exc
    try:
        regions = seed_region_layout(blob, allow_legacy=True)
        _name, _addr, off, size = next(r for r in regions if r[0] == "players")
        if size != 8 * PLAYER_DESC:
            raise ValueError("players descriptor is not eight native player records")
    except (ValueError, KeyError, StopIteration) as exc:
        raise Refusal("%s: cannot decode recorded roster: %s" % (seed_path, exc)) from exc
    out = []
    for i in range(8):
        rec = blob[off + i * PLAYER_DESC : off + (i + 1) * PLAYER_DESC]
        out.append(
            dict(
                slot=i,
                flags=rec[6],
                race=rec[0],
                color=rec[1],
                team=rec[
                    7
                ],  # the team byte (+7); no lobby hook seats it yet -- the seed carries it
                name=rec[0x10:0x30].split(b"\0")[0].decode("latin-1"),
            )
        )
    return out


def roster_of(players):
    """The lobby plan of a recording's Players[]: [dict(slot, kind 'host'|'human'|'ai', race, name)] for
    the occupied slots, by slot. Slot 0 is the replay host whatever it was."""
    plan = []
    for p in players or ():
        f = p["flags"]
        if not f:
            continue
        if p["slot"] == 0:
            kind = "host"
        elif f & FLAG_NET:
            kind = "human"
        elif f == FLAG_COMPUTER:
            kind = "ai"
        else:
            continue
        plan.append(
            dict(slot=p["slot"], kind=kind, race=p["race"], name=p["name"], team=p.get("team"))
        )
    return plan


def session_humans(sj):
    """{slot} of the humans session.json's `roster` ("0:HFef,1:HRizzen") names, or None."""
    ros = (sj or {}).get("roster")
    if not ros:
        return None
    return {int(m.group(1)) for m in re.finditer(r"(\d+):H", ros)}


def roster_note(plan, sj):
    """A line when session.json names a human slot the seed does not hold, else None. (session.json
    lists only the humans, and a client's lists only itself: a subset of the seed's is the normal case.)"""
    hs = session_humans(sj)
    seeded = {p["slot"] for p in plan if p["kind"] in ("host", "human")}
    if hs is None or hs <= seeded:  # a client's roster names only itself; a host's omits the AIs
        return None
    return "session.json roster humans %s != seed humans %s -- the seed is used" % (
        sorted(hs),
        sorted(seeded),
    )


def walk_script(row, label, plan=None):
    """sp_det.txt's walk with the map row picked (split click, then the right panel's label) and the
    recorded roster seated (`plan` from roster_of; None = one computer in slot 1, the legacy walk)."""
    y = MAP_ROW_Y0 + MAP_ROW_DY * row
    pick = (
        "cursor %d %d\ncursor %d %d\npress %d %d\nrelease %d %d\npresent %s\n"
        % ((MAP_ROW_X, y) * 4 + (label,))
        if label
        else ""
    )
    seat, pokes = "click 70 132\npresent Computer\n", ""
    others = [p for p in plan or () if p["slot"] >= 1]
    if others:
        seat = ""
        for n, p in enumerate(others, start=1):
            seat += "# slot %d: %s %r\nclick 70 %d\npresent Computer\nocc %d\n" % (
                p["slot"],
                "COMPUTER" if p["kind"] == "ai" else "human (placeholder)",
                p["name"],
                SLOT_ROW_Y0 + SLOT_ROW_DY * p["slot"],
                n + 1,
            )
            if p["kind"] == "ai":
                pokes += "pokerace %d %d\nrace %d %d\n" % ((p["slot"], p["race"]) * 2)
    return (
        "# GENERATED by tools/replay_match_segment.py (mp:SES7b): host alone on the recorded map,\n"
        "# seat the recorded roster (TL-REPLAY-ROSTER), Start; the harness injects the seed.\n"
        "settled value:110\nclickv 110\npresent Player name\nsettled Ok\nclickl Ok\n"
        "settled Create\nclickl Create\npresent Game name\nsettled Ok\nclickl Ok\n"
        "present Available maps\nsettled Ok\n" + pick + "settled Ok\nclickl Ok\n"
        "present Network players\nsettled Start\n" + seat + pokes + "enabled Start\n"
        "clickl Start\nabsent Network players\ngamemode 2\n"
        "log REPLAY in-game, the harness owns the run from here\nend\n"
    )


def provision_lane(config, workdir, dll):
    import lane_alloc
    import make_lane

    slot = lane_alloc.tree_slot()
    if slot is None:
        raise Refusal("no free per-tree replay lane")
    lane = os.path.join(workdir, "lane")
    if os.path.lexists(lane):
        raise Refusal("replay lane destination already exists; use a fresh owned workspace")
    make_lane.main(
        [
            "--dst",
            lane,
            "--lane",
            str(slot),
            "--port",
            str(6300 + slot),
            "--headless",
            "--stock-exe",
            "--dll",
            dll,
            "--module-dir",
            os.path.dirname(dll),
        ]
        + (["--omit-satellite", "libmh.dll"] if config == 1 else [])
    )
    tmp_runs.register(lane)
    return lane


def lane_add_map(lane, map_file):
    """Put `map_file` into the lane's Maps\\ WITHOUT touching the shared install: a lane whose Maps is
    still the shared link gets its own directory first (every shared map linked in individually,
    make_lane's link_or_copy), then the extra map is copied in. For a map a player downloaded (X2),
    which the install does not ship -- the rc4 Nortus match's nortus.mpm."""
    import make_lane

    maps = os.path.join(lane, "Maps")
    if os.path.islink(maps) or (os.path.isdir(maps) and _is_junction(maps)):
        shared = os.path.realpath(maps)
        _unlink_dir_link(maps)
        os.makedirs(maps)
        for f in sorted(os.listdir(shared)):
            if os.path.isfile(os.path.join(shared, f)):
                make_lane.link_or_copy(os.path.join(shared, f), os.path.join(maps, f), False)
    os.makedirs(maps, exist_ok=True)
    shutil.copyfile(map_file, os.path.join(maps, os.path.basename(map_file)))


def _is_junction(p):
    fn = getattr(os.path, "isjunction", None)
    if fn is not None:
        return fn(p)
    try:
        return bool(os.lstat(p).st_file_attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except (OSError, AttributeError):
        return False


def _unlink_dir_link(p):
    try:
        os.unlink(p)
    except OSError:
        os.rmdir(p)  # a junction is removed as an (empty-looking) directory, never recursively


def replay_flags(rec, steps, seat=-1, extra=None, session_mode=-1):
    """The harness knobs of one replay run (REPLAY_FLAGS + the per-recording ones)."""
    flags = dict(REPLAY_FLAGS)
    if session_mode is not None and session_mode >= 0:
        flags["replay_session_mode"] = session_mode
    flags["pin_fpu"] = rec.get("arm", {}).get("pin_fpu", "1")
    # TL-HARN-INCHASH: the replay hashes with the kind of the stream it will be judged against, so an
    # rc4/rc5 recording (kind 1) is replayed in kind 1 whatever the harness default is.
    flags["hash_kind"] = rec.get("hash_kind") or 1
    flags["stop_step"] = steps
    if seat is not None and seat >= 0:
        flags["replay_seat"] = seat
    every, nmax = snap_cadence([k for k in snap_steps(rec.get("snap_dir")) if k <= steps])
    if every:
        flags["verdict_snap_every"] = every
        flags["verdict_snap_max"] = nmax
    for kv in extra or ():
        k, _, v = kv.partition("=")
        flags[k.strip()] = v.strip()
    refusal = order_stream.flag_refusal(flags)
    if refusal:
        raise Refusal(refusal)
    return flags


def auto_session_mode(rec):
    """Select the current session's native body, not the process launch role."""
    current = rec.get("session_kind")
    if current is not None:
        modes = {"host": 3, "client": 3, "campaign": 1, "tutorial": 2, "skirmish": 2, "solo": 2}
        if not isinstance(current, str) or current not in modes:
            raise Refusal("unsupported recorded strategic session kind: %r" % current)
        return modes[current]
    # Older records lack the current-session discriminator.
    if rec.get("role") == "solo":
        return 2
    return 3 if rec.get("lockstep") else -1


INI_KEY_RE = re.compile(
    r'MH_INI_KEY\(\s*"(\w+)"\s*,\s*"(\w+)"\s*,\s*(T_\w+)\s*,\s*"([^"]*)"\s*,\s*(C_\w+)\s*,\s*"[^"]*"\s*,\s*(S_\w+)\s*,\s*"[^"]*"\s*,\s*([^)]*)\)'
)
INI_KEYS_DEF = os.path.join(REPO, "src", "mh_dll", "mh", "config", "ini_keys.def")


def gameplay_rows(def_path=None, section="net"):
    """[(key, default_text, hostsync)] of numeric gameplay rows in one INI section.

    None selects all sections for recognizing recorded summary keys. Preserve the
    section when emitting settings: caps.raise changes executable path-ID writers.
    """
    out = []
    with open(def_path or INI_KEYS_DEF, encoding="utf-8") as fh:
        for line in fh:
            m = INI_KEY_RE.search(line)
            if (
                not m
                or (section is not None and m.group(1) != section)
                or m.group(3) not in ("T_BOOL", "T_INT", "T_FLOAT")
            ):
                continue
            host = "F_HOSTSYNC" in m.group(7)
            if host or m.group(6) == "S_GAMEPLAY":
                out.append((m.group(2), m.group(4), host))
    return out


def host_sync_keys(def_path=None):
    """PT-SET1: [(key, default_text)] of the host-synced gameplay rows (ini_keys.def F_HOSTSYNC)."""
    return [(k, d) for k, d, h in gameplay_rows(def_path) if h]


def _pairs(text):
    """'k=v;k=v' -> ordered [(k, v)] (junk without '=' skipped)."""
    out = []
    for kv in (text or "").split(";"):
        if "=" in kv:
            k, v = (x.strip() for x in kv.split("=", 1))
            if k:
                out.append((k, v))
    return out


# An OLD recorder cut session.json `gameplay` at 191 chars (char[192]); a string that long lost its tail.
SUMMARY_CAP = 191
LOG_GP_RE = re.compile(
    r"; gameplay: (?:LOCAL|PUBLISHED|ADOPTED(?: from host)?) (\S+?)(?: -- .*?)?(?: \[(\d+) key\(s\))?\s*$"
)


def report_root(session_dir):
    """The field report folder above a session folder (the one holding config/), or None."""
    d = os.path.abspath(session_dir or "")
    for _ in range(4):
        if os.path.isfile(os.path.join(d, "config", "mh_net.ini")):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return None


def parse_ini_text(text):
    """Minimal ini -> {section(lower): {key(lower): value}} (';'/'#' comment lines)."""
    out, sec = {}, None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line[0] in ";#":
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1].strip().lower()
            out.setdefault(sec, {})
        elif "=" in line and sec is not None:
            k, v = line.split("=", 1)
            out[sec][k.strip().lower()] = v.split(";", 1)[0].strip()
    return out


def scene_video_resolution(blob, blocks=None):
    """The exact captured presentation dimensions, never world/map dimensions."""
    if len(blob) < 96 or blob[:8] != b"MHWRLD\x00\x01":
        return None
    import mp_analyze
    import struct

    nav_off = struct.unpack_from("<I", blob, 84)[0]
    if not 96 <= nav_off <= len(blob):
        raise Refusal("scene video geometry has invalid world payload framing")
    offset = 96
    dimensions = {}
    for rid, minimum, name in blocks if blocks is not None else _block_names():
        if offset + 8 > nav_off:
            raise Refusal("scene video geometry has a truncated world-block header")
        _numeric_rid, length = struct.unpack_from("<II", blob, offset)
        start, end = offset + 8, offset + 8 + length
        if end > nav_off:
            raise Refusal("scene video geometry block %s exceeds its payload" % name)
        if rid in ("RID_STORAGE_POLICY", "RID_ORDER_TASKS", "RID_ORDER_CAMPAIGN"):
            try:
                mp_analyze.seed_region_layout(
                    blob[start:end],
                    entries=[{"name": name, "region": rid[4:], "offset": 0, "size": minimum}],
                )
            except ValueError as exc:
                raise Refusal("scene video geometry %s framing: %s" % (name, exc)) from exc
        elif length != minimum:
            raise Refusal("scene video geometry block %s has an unexpected size" % name)
        if rid in ("RID_WINDOWWIDTH", "RID_WINDOWHEIGHT"):
            if length != 4:
                raise Refusal("scene presentation dimension is not a four-byte scalar")
            dimensions[rid] = struct.unpack_from("<I", blob, start)[0]
        offset = end
    if offset != nav_off:
        raise Refusal("scene video geometry world blocks do not consume the payload")
    if not dimensions:
        return None
    if len(dimensions) != 2:
        raise Refusal("scene has only one presentation dimension")
    width, height = dimensions["RID_WINDOWWIDTH"], dimensions["RID_WINDOWHEIGHT"]
    resolution = "%dx%d" % (width, height)
    if not re.fullmatch(r"\d{3,5}x\d{3,5}", resolution):
        raise Refusal("scene has invalid presentation dimensions: " + resolution)
    return resolution


def process_video_resolution(session_dir):
    """The unique observed gameplay frame size in this recording's process log."""
    process_dir = session_dir
    sj = _session_json(session_dir)
    leaf = (sj or {}).get("process_dir")
    if leaf:
        process_dir = os.path.join(os.path.dirname(os.path.abspath(session_dir)), leaf)
    path = os.path.join(process_dir, "mh_video.log")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except FileNotFoundError:
        return None
    sizes = set(
        re.findall(
            r"; \[ui\] view epoch [^\r\n]*?\bframe (\d{3,5}x\d{3,5}),[^\r\n]*?\bgame mode 2\b",
            text,
        )
    )
    if len(sizes) > 1:
        raise Refusal(
            "recording process has multiple observed gameplay frame sizes (%s) in %s; "
            "cannot assign one geometry to this scene from the process log"
            % (", ".join(sorted(sizes)), path)
        )
    return next(iter(sizes)) if sizes else None


def carrier_of(session_dir):
    """TL-REPORT-REPLAY-FIDELITY: what a report carries about the machine's config, for an OLD recording whose
    session.json `gameplay` is truncated or absent. Includes net/caps INI values, video fallback,
    gameplay-log pairs and explicit boot receipts for local restart-only gameplay fixes.
    A line cut short by the old 400-char buffer loses its last pair."""
    res = {"net": {}, "caps": {}, "boot": {}, "video": None, "log": []}
    root = report_root(session_dir)
    if root:
        try:
            with open(
                os.path.join(root, "config", "mh_net.ini"), encoding="utf-8", errors="replace"
            ) as fh:
                ini = parse_ini_text(fh.read())
            res["net"] = dict(ini.get("net", {}))
            res["caps"] = dict(ini.get("caps", {}))
            res["video"] = (ini.get("video") or {}).get("resolution")
        except OSError:
            pass
    lg = os.path.join(session_dir or "", "mh_net.log")
    if os.path.isfile(lg):
        best = []
        with open(lg, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if "; gameplay: " not in line:
                    continue
                m = LOG_GP_RE.search(line.rstrip("\n"))
                if not m:
                    continue
                toks = m.group(1).split(";")
                cnt = re.search(r"\[(\d+) key\(s\)", line)
                if cnt and len(toks) < int(cnt.group(1)):
                    toks = toks[:-1]  # the old 400-char buffer cut the last token mid-pair
                pr = _pairs(";".join(toks))
                if len(pr) >= len(best):
                    best = pr
        res["log"] = best
    session = _session_json(session_dir) or {}
    process = session.get("process_dir")
    boot_log = (
        os.path.join(os.path.dirname(os.path.abspath(session_dir)), process, "mh_net.log")
        if process
        else lg
    )
    if os.path.isfile(boot_log):
        with open(boot_log, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                match = re.search(
                    r"progress recheck splice: installed, (ON|OFF) \(\[net\] project_gate_fix=([01])\b",
                    line,
                )
                if match and (match.group(1) == "ON") == (match.group(2) == "1"):
                    res["boot"]["project_gate_fix"] = match.group(2)
    return res


def recorded_lobby_speed(sj):
    value = (sj or {}).get("lobby_speed_pct", 0)
    if type(value) is not int or value not in (0, 100, 125, 150, 175, 200):
        raise Refusal("invalid recorded lobby_speed_pct")
    return value


def gameplay_net_extra(sj, user_extra="", keys=None, carrier=None, rows=None, section="net"):
    """Recorded numeric gameplay pairs for the requested INI section.

    PRECEDENCE: explicit caller pairs > session summary > gameplay log >
    explicit boot receipt > captured INI > registry default. Non-host-synced
    rows without captured evidence are not invented. The caller emits caps pairs
    into [caps], never --net-extra. Explicit extra-INI fragments still win.
    Returns (extra, warning, source).
    Keys the registry no longer knows are dropped with a note."""
    if keys is None:
        rows = gameplay_rows(section=section) if rows is None else rows
        keys = [(k, d) for k, d, h in rows if h]
    elif rows is None:
        rows = [(k, d, True) for k, d in keys]
    known = {k for k, _, _ in rows}
    known_summary = {k for k, _, _ in gameplay_rows(section=None)}
    local_rows = [(k, d) for k, d, h in rows if not h]
    taken = {k for k, _ in _pairs(user_extra)}
    carrier = carrier or {}
    cnet = {k.lower(): v for k, v in (carrier.get(section) or {}).items()}
    notes = []
    vals, origin = {}, {}
    raw = (sj or {}).get("gameplay")
    rec_pairs = _pairs(raw) if isinstance(raw, str) and raw.strip() else []
    if rec_pairs and len(raw) == SUMMARY_CAP:
        rec_pairs = rec_pairs[:-1]  # the old recorder's tail is cut mid-pair
        notes.append(
            "session.json `gameplay` is %d chars (an old recorder's cap): its last pair was dropped"
            % len(raw)
        )
    for k, v in rec_pairs:
        if k in known:
            vals[k], origin[k] = v, "recording"
        elif k not in known_summary:
            notes.append("recorded key %r is not a gameplay row any more -- dropped" % k)
    for k, v in carrier.get("log") or ():
        if k in known and k not in vals:
            vals[k], origin[k] = v, "mh_net.log"
    if section == "net":
        for k, v in (carrier.get("boot") or {}).items():
            if k in known and k not in vals:
                vals[k], origin[k] = v, "boot receipt"
    for k, d in keys + local_rows:
        if k not in vals and k in cnet:
            vals[k], origin[k] = cnet[k], "mh_net.ini"
    for k, d in keys:
        if k not in vals:
            vals[k], origin[k] = d, "registry default"
    if not rec_pairs and not carrier.get("log"):
        notes.append(
            "session.json has no `gameplay` field (a recording from before PT-SET1, or an empty one) -- "
            "replaying from the report's ini / registry defaults; a desync may be the settings, not the sim"
        )
    used = sorted({o for o in origin.values() if o != "recording"})
    if rec_pairs:
        src = "recording (%s)" % ((sj or {}).get("gameplay_src") or "?")
        if used:
            src += " + " + ", ".join(used)
    else:
        src = " + ".join(used) if used else "registry defaults"
        if src == "registry default":
            src = "registry defaults"
    order = [k for k, _ in keys] + [k for k, _ in local_rows if k in vals]
    pairs = ["%s=%s" % (k, vals[k]) for k in order if k not in taken]
    return ";".join(pairs), "; ".join(notes) if notes else None, src


def video_fragment(resolution, outdir):
    """An ini fragment file carrying the report's [video] resolution ("WxH"), or None."""
    if not resolution or not re.fullmatch(r"\d{3,5}x\d{3,5}", resolution.strip()):
        return None
    path = os.path.join(outdir, "report_video.ini")
    with open(path, "w", encoding="ascii", newline=chr(10)) as fh:
        fh.write("[video]" + chr(10) + "resolution=%s" % resolution.strip() + chr(10))
    return path


def slice_from_step(rec, step, outdir):
    """tooling:PT-FIX1 (--from-keyframe): stage the replay inputs for a replay that STARTS at match step
    `step` instead of step 1, into `outdir`. -> dict(files=<rec files with orders/clock/seed swapped>, base).

    THE SEED. mh_match_state.bin holds the same region set, in the same manifest order, as the step-1
    seed blob (mh_match_seed.bin -- verified here by size), sampled at the same point (the step's
    PRE-BODY boundary). state_at(step) laid out flat IS therefore a seed for `step`: the harness injects
    it at replay step 1, so replay step k runs recorded step `step`+k-1. A keyframe step costs no delta
    walk; any other step is rebuilt from the previous keyframe.
    THE ORDERS are complete MHOR v2 HASH/ENTRY pairs; both phases at steps >= `step`
    are kept and rebased by -(step-1). THE CLOCK drops the same (step-1) entries.
    `base` = the recording's step_base + (step-1), so parse_stream() puts recorded step `step` at 1.

    NOT IN THE SEED: whatever the hash manifest does not cover (the AI's private state, per-module
    statics). The replay's verdict says whether that matters -- identical hashes from replay step 1."""
    import struct

    import state_record

    st_path = match_state_path(rec.get("snap_dir"))
    if not st_path:
        raise Refusal(
            "--from-keyframe needs the recording's mh_match_state.bin[.gz] (state_record=1)"
        )
    sr = state_record.load(st_path)
    if sr.stop_reason:
        print("  note: state recording stops at step %s (%s)" % (sr.last_step, sr.stop_reason))
    seed_len = os.path.getsize(rec["files"]["seed"])
    if sr.total_len != seed_len:
        raise Refusal(
            "the state recording's region set (%d bytes) is not the seed's (%d bytes) -- cannot "
            "build a seed from it" % (sr.total_len, seed_len)
        )
    try:
        st = state_record.state_at(sr, step)
    except ValueError as e:
        raise Refusal(str(e))
    os.makedirs(outdir, exist_ok=True)
    seed = os.path.join(outdir, SEG["seed"])
    with open(seed, "wb") as fh:
        for r in sr.regions:
            fh.write(st[r.name])
    off = step - 1
    orders, clock, kept = cut_streams(rec["files"]["orders"], rec["files"]["clock"], step, outdir)
    print(
        "  from step %d: seed = state_at(%d) (%d bytes), clock -%d step(s), %d order record(s) kept"
        % (step, step, seed_len, off, kept)
    )
    files = dict(rec["files"], seed=seed, clock=clock, orders=orders)
    return dict(files=files, base=rec["base"] + off)


def run_replay(
    rec,
    config,
    steps,
    timeout,
    seat=-1,
    extra=None,
    net_extra="",
    map_file=None,
    session_mode=-1,
    extra_ini=(),
    dll="",
    harness_dll="",
    workdir=None,
):
    import make_lane
    import ui_test

    workdir = replay_contract.workdir(workdir)
    try:
        samples = order_stream.load(
            rec["files"]["orders"], first_step=1, steps=clock_steps(rec["files"]["clock"])
        )
        if len(samples) < steps * 2:
            raise Refusal("requested replay steps have missing HASH/ENTRY samples")
    except order_stream.Error as exc:
        raise Refusal(str(exc)) from exc
    replay_contract.clocks(rec["files"]["clock"], steps=steps)
    selected_dll = os.path.abspath(dll or ui_test.g_dll())
    package = replay_contract.package_files(selected_dll, harness_dll or None, config)
    bundle = replay_contract.child_dir(workdir, "package")
    for name, source in package.items():
        shutil.copyfile(source, os.path.join(bundle, name))
    selected_dll = os.path.join(bundle, "mh.dll")
    lane = provision_lane(config, workdir, selected_dll)
    for name, source in package.items():
        shutil.copyfile(source, os.path.join(lane, name))
    staged = dict(package)
    for key, name in LANE_NAME.items():
        shutil.copyfile(rec["files"][key], os.path.join(lane, name))
        staged[name] = rec["files"][key]
    wb = None
    if rec.get("world_blob"):
        with open(rec["world_blob"], "rb") as stream:
            wb = stream.read()
        if not RAW_FIXUPS:
            wb, dropped, kept = clean_scene_fixups(wb)
            print("  scene fixups: dropped=%d kept=%d; payload unchanged" % (dropped, kept))
        scene_input = os.path.join(workdir, "scene_input.bin")
        with open(scene_input, "wb") as stream:
            stream.write(wb)
        shutil.copyfile(scene_input, os.path.join(lane, "mh_world_in.bin"))
        staged["mh_world_in.bin"] = scene_input
        extra = list(extra or []) + ["world_in=1"]
        why = scene_build_mismatch(scene_input, lane)
        if why:
            raise Refusal(why)
    if map_file:
        lane_add_map(lane, map_file)
        staged["Maps/" + os.path.basename(map_file)] = map_file
    scene = rec.get("scene_save")
    if scene:
        import time

        save_dir = os.path.join(lane, "save")
        os.makedirs(save_dir, exist_ok=True)
        save_name = os.path.basename(scene)
        save_dst = os.path.join(save_dir, save_name)
        shutil.copyfile(scene, save_dst)
        now = time.time() + 60
        os.utime(save_dst, (now, now))
        staged["save/" + save_name] = scene
        row, label = 0, None
    else:
        row, label = map_row(os.path.join(lane, "Maps"), rec.get("map"))
    if row is None:
        raise Refusal("recorded map is not in this private lane; use --map-file")
    script = os.path.join(workdir, "replay_walk.txt")
    players = None if rec.get("legacy_roster") or scene else seed_players(rec["files"]["seed"])
    plan = roster_of(players) if players else None
    with open(script, "w", encoding="ascii", newline="\n") as stream:
        stream.write(load_walk_script() if scene else walk_script(row, label, plan))
    staged[os.path.basename(script)] = script
    flags = replay_flags(rec, steps, seat, extra, session_mode)
    for key, value in (("replay_terminal", 1), ("gameover_stop", 0)):
        if key in flags and str(flags[key]) != str(value):
            raise Refusal("strict replay requires %s=%d" % (key, value))
        flags[key] = value
    if int(flags["stop_step"]) != steps:
        raise Refusal("strict replay stop_step must equal the selected recorded interval")
    sess_dir = rec.get("snap_dir") or rec["dir"]
    session = _session_json(sess_dir) or {}
    flags["replay_lobby_speed_pct"] = recorded_lobby_speed(session)
    body_mode = int(flags.get("replay_session_mode", -1))
    if body_mode < 0:
        raise Refusal("strict replay requires explicit or recorded body session mode")
    ident = make_lane.read_identity(lane)
    argv = [
        sys.executable,
        os.path.join(REPO, "tools", "ui_test.py"),
        script,
        "--harness",
        "--require-harness-binding",
        "--require-replay-terminal",
        "--replay-terminal-clock",
        replay_contract.clocks(rec["files"]["clock"], steps=steps).bits(steps - 1),
        "--steps",
        str(steps),
        "--harness-extra",
        ";".join("%s=%s" % kv for kv in flags.items()),
        "--host-dir",
        lane,
        "--port",
        str(ident["port"]),
        "--timeout",
        str(timeout),
        "--timeout-frames",
        str(max(400000, steps * 4)),
        "--stall-timeout",
        "120",
        "--headless",
        "--dll",
        selected_dll,
    ]
    carrier = carrier_of(sess_dir)
    captured_video = scene_video_resolution(wb) if wb is not None else None
    carrier["video"] = captured_video or process_video_resolution(sess_dir) or carrier["video"]
    gp_extra, gp_note, gp_src = gameplay_net_extra(session, net_extra, carrier=carrier)
    if gp_note:
        print("  WARNING: " + gp_note)
    print("  gameplay: " + gp_src)
    caps_extra, caps_note, _ = gameplay_net_extra(session, carrier=carrier, section="caps")
    if caps_note and caps_note != gp_note:
        print("  WARNING: " + caps_note)
    fragments = []
    if caps_extra:
        caps_path = os.path.join(workdir, "report_caps.ini")
        with open(caps_path, "w", encoding="ascii", newline="\n") as stream:
            stream.write(
                "[caps]\n" + "\n".join("%s=%s" % pair for pair in _pairs(caps_extra)) + "\n"
            )
        fragments.append(caps_path)
    effective_net = replay_contract.net_plan(session, body_mode, gp_extra, net_extra)
    if effective_net:
        argv += ["--net-extra", effective_net]
    video = video_fragment(carrier.get("video"), workdir)
    if video:
        fragments.append(video)
    fragments.extend(extra_ini)
    for fragment in fragments:
        argv += ["--extra-ini", fragment]
    effective = {
        "net": replay_contract.pairs(effective_net),
        "harness": {k: str(v) for k, v in flags.items()},
    }
    effective["net"]["port"] = str(ident["port"])
    effective["harness"]["enable"] = "1"
    for fragment in fragments:
        text = _read_text(fragment)
        ui_test._refuse_net_fragment(text, fragment, "--extra-ini")
        for section, values in parse_ini_text(text).items():
            if section != "harness":
                effective.setdefault(section, {}).update(values)
    stock_exe = os.path.join(make_lane.machine.POLYGON, "mh.exe")
    with open(stock_exe, "rb") as stream:
        if hashlib.md5(stream.read()).hexdigest() != "b3b389e8eb228638de8dbbc5c228118b":
            raise Refusal("replay requires the canonical English retail executable")
    staged["mh.focus.exe"] = stock_exe
    receipt_path = os.path.join(workdir, "admission_receipt.json")
    manifest = replay_contract.admission_manifest(
        lane,
        staged,
        ident=ident,
        effective=effective,
        receipt=receipt_path,
        forbidden_roots=[make_lane.machine.POLYGON],
    )
    manifest["capture"] = ["setup.dat", "mh_net.ini", make_lane.IDENTITY]
    admission_path = os.path.join(workdir, "admission.json")
    replay_contract.write_json(admission_path, manifest)
    argv += ["--admission", admission_path]
    child_output = os.path.join(workdir, "ui_test.stdout.txt")
    replay_contract.write_json(
        os.path.join(workdir, "invocation.json"), {"argv": argv, "lane": lane}
    )
    print("  UI output: " + child_output, flush=True)
    started = time.monotonic()
    with open(child_output, "x", encoding="utf-8") as output:
        child = subprocess.run(
            argv, cwd=REPO, env=tmp_runs.child_env(), stdout=output, stderr=subprocess.STDOUT
        )
    elapsed = time.monotonic() - started
    logs = os.path.join(lane, "logs")
    archived = os.path.join(workdir, "logs")
    if os.path.isdir(logs):
        shutil.copytree(logs, archived)
        tmp_runs.register(archived, role="evidence")
    candidates = sorted(
        path
        for path in glob.glob(os.path.join(archived, "*"))
        if os.path.isfile(os.path.join(path, "mh_harness.log"))
    )
    if len(candidates) != 1:
        raise Refusal("expected exactly one private replay process log")
    run = candidates[0]
    refusal = ui_test.harness_bind_refusal(run)
    if refusal:
        raise Refusal(refusal)
    if not os.path.isfile(receipt_path):
        raise Refusal("missing actual pre-spawn admission receipt")
    with open(receipt_path, encoding="utf-8") as stream:
        receipt = json.load(stream)
    if receipt.get("manifest_sha256") != replay_contract.digest(admission_path):
        raise Refusal("pre-spawn admission receipt is for another request")
    if child.returncode:
        statuses = [
            line.strip()
            for line in _read_text(child_output).splitlines()
            if line.startswith("[host] harness")
        ]
        status = statuses[-1] if statuses else "no completion status"
        raise Refusal(
            "UI replay exited %d: %s; details: %s" % (child.returncode, status, child_output)
        )
    why = replay_contract.runtime_refusal(
        _read_text(os.path.join(run, "mh_net.log")),
        _read_text(os.path.join(run, "mh_harness.log")),
        config,
        wb is not None,
    )
    if why:
        raise Refusal(why)
    replay_contract.write_json(
        os.path.join(run, "replay_launch.json"),
        {
            "child_returncode": child.returncode,
            "child_elapsed_s": elapsed,
            "admission": receipt,
        },
    )
    return run


def _session_of_run(run):
    """The replay's session folder (its snapshots land wherever MH_RunDir pointed at the time)."""
    logs = os.path.dirname(run)
    for leaf, _ in sessions_of_process(logs, os.path.basename(run)):
        return os.path.join(logs, leaf)
    return None


def _main(argv, workdir, result_sink):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dir", nargs="?", help="a match (session) folder, or a process folder")
    ap.add_argument("--config", default="auto", choices=("auto", "1", "2"))
    ap.add_argument(
        "--steps",
        type=int,
        default=0,
        help="explicit PREFIX length; default covers every captured step",
    )
    ap.add_argument("--compare", help="compare against an existing replay run folder; do not run")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument(
        "--seat",
        default="auto",
        help="the local player slot (PlayerSide) the replay plays as: auto = the recording's "
        "session.json `slot`, -1 = leave the lobby walk's seat (slot 0), N = slot N",
    )
    ap.add_argument(
        "--session-mode",
        default="auto",
        help="native strategic body: auto reads current session.json mode before legacy process "
        "role/link metadata; 1=campaign, 2=skirmish/tutorial, 3=multiplayer. "
        "An unsupported or unidentified body requires an explicit supported selector.",
    )
    ap.add_argument(
        "--extra", action="append", default=[], help="an extra [harness] key=value (repeatable)"
    )
    ap.add_argument("--net-extra", default="", help='extra [net] lines, "k=v;k=v" (ui_test)')
    ap.add_argument(
        "--extra-ini",
        action="append",
        default=[],
        help="an mh_net.ini fragment merged into the replay lane (ui_test --extra-ini; repeatable), "
        "e.g. tools/uiscripts/ini/dirty_probe.ini",
    )
    ap.add_argument(
        "--map-file", help="an .mpm the install does not ship, added to the lane's Maps"
    )
    ap.add_argument(
        "--against",
        help="judge the replay against ANOTHER recording's per-step stream (a folder resolve() "
        "accepts, e.g. the other peer's match folder) instead of its own",
    )
    ap.add_argument(
        "--legacy-roster",
        action="store_true",
        help="the pre-TL-REPLAY-ROSTER walk (one computer in slot 1 whatever the recording seated) "
        "-- the negative arm of the roster seating",
    )
    ap.add_argument(
        "--from-keyframe",
        type=int,
        default=0,
        metavar="N",
        help="start the replay AT match step N: the seed is the state recording's state at N "
        "(mh_match_state.bin), orders/clock are sliced + renumbered from N (replay step k = recorded "
        "step N+k-1). --steps then counts from N. Saves replaying a long match from step 1",
    )
    ap.add_argument(
        "--shipped",
        action="store_true",
        help="replay mh.dll's own recording (mh_rec_orders/clock/seed + the mh_rec_hash.txt "
        "checkpoints -- what a field report carries) even when a harness segment is present",
    )
    ap.add_argument(
        "--segment",
        type=int,
        default=-1,
        metavar="N",
        help="rc9.4: replay segment N of a shipped recording (mh_rec_segments.txt): its seed, the "
        "orders/clock cut at its first step, judged at the checkpoints inside it. Implies --shipped",
    )
    ap.add_argument(
        "--save",
        help="the save a save_load segment loaded (NAME or PATH; default: the recorded name); its "
        "content hash must equal the recorded one",
    )
    ap.add_argument(
        "--carrier-save",
        help="a save that stands in for the scene of a non-save segment (planet transition, tactical "
        "return, new game) -- or of a save_load one whose save is lost",
    )
    ap.add_argument("--force-save", action="store_true", help="replay on a save whose hash differs")
    ap.add_argument(
        "--session",
        help="a field report or zip holding several sessions: the session folder (or a substring of "
        "its name) to replay; default the newest one that carries a recording",
    )
    ap.add_argument(
        "--dll",
        default="",
        metavar="PATH",
        help="replay with THIS mh.dll and the satellites beside it instead of the Release build: a field "
        "report's scene dump imports only into the build that recorded it (point at the report's own package)",
    )
    ap.add_argument("--harness-dll", default="", help="explicit compatible diagnostic harness")
    ap.add_argument("--result", default="", help="structured replay result destination")
    ap.add_argument(
        "--raw-fixups",
        action="store_true",
        help="import the scene dump's fixup trailer AS RECORDED (the negative arm). "
        "Default: remove fixups only in shared pointer-free scalar holders. "
        "Raw old scenes containing "
        "pointer-free-array fixups are refused by the importer.",
    )
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    result_sink["_out"] = a.result
    explicit_segment = a.segment >= 0
    if a.steps < 0 or a.timeout < 1:
        ap.error("--steps must be nonnegative and --timeout positive")
    global RAW_FIXUPS
    RAW_FIXUPS = a.raw_fixups
    if a.selftest:
        return selftest()
    if not a.dir:
        ap.error("a recording folder is required")
    try:
        source_work = replay_contract.child_dir(workdir, "source")
        a.dir, a_note = locate_recording(a.dir, a.session, workdir=source_work)
        if a_note:
            print(a_note)
        if not a.shipped and a.segment < 0 and is_shipped_only(a.dir):
            a.shipped = (
                True  # a field report's session folder: mh.dll's own recording is all there is
            )
        if a.shipped and a.segment < 0 and _ship_file(a.dir, SHIP["segments"]):
            a.segment = 0  # a report replays from its start with no further argument
        rec = resolve(a.dir, shipped=a.shipped or a.segment >= 0, workdir=source_work)
        original_source_steps = clock_steps(rec["files"]["clock"])
        if any(not 1 <= step <= original_source_steps for step in rec.get("ref_steps", {})):
            raise Refusal("recorded checkpoint is outside the original captured clock extent")
        if a.segment >= 0:
            rec = slice_segment(
                rec, a.segment, replay_contract.child_dir(workdir, "segment_%d" % a.segment)
            )
            scene, note = segment_scene(rec, a.save, a.carrier_save, a.force_save)
            rec = dict(rec, scene_save=scene, scene_note=note)
            for ln in rec.get("sanity") or ():
                print("  recorded " + ln)
    except Refusal as e:
        print("replay_match_segment: REFUSED -- %s" % e)
        return 2
    if a.from_keyframe > 1:
        try:
            sl = slice_from_step(
                rec,
                a.from_keyframe,
                replay_contract.child_dir(workdir, "from_%d" % a.from_keyframe),
            )
        except Refusal as e:
            print("replay_match_segment: REFUSED -- %s" % e)
            return 2
        rec = dict(rec, files=sl["files"], base=sl["base"], first_step=a.from_keyframe)
    if rec["kind"] == "shipped":
        ref_steps, ref_regs = dict(rec["ref_steps"]), {}
    else:
        ref_steps, ref_regs = parse_stream(rec["ref"], rec["base"])
    ref_steps = {s: v for s, v in ref_steps.items() if s >= 1}
    n_clock = clock_steps(rec["files"]["clock"])
    try:
        order_stream.load(rec["files"]["orders"], first_step=1, steps=n_clock)
    except order_stream.Error as exc:
        raise Refusal(str(exc)) from exc
    source_steps = min(n_clock, rec.get("segment_len") or n_clock)
    if not explicit_segment and rec.get("segment_len") and not a.steps and a.from_keyframe <= 1:
        raise Refusal(
            "full recording crosses replacement segments; select --segment explicitly for a diagnostic prefix"
        )
    if a.steps > source_steps:
        raise Refusal("requested prefix exceeds the captured interval")
    if rec["kind"] != "shipped" and set(ref_steps) != set(range(1, source_steps + 1)):
        raise Refusal("recording does not contain its complete expected per-step reference")
    last = source_steps
    if a.steps:
        last = min(last, a.steps)
    config = (rec["config"] or 1) if a.config == "auto" else int(a.config)
    if rec.get("world_blob"):
        # A scene dump imports in the configuration it was recorded in: configuration (1) -- mh.dll alone, libmh
        # absent, how players run -- through mh.dll's own copy of the import (desync/scene_dump.cpp), and
        # configuration (2) through libmh.dll. Replaying a configuration-(1) recording in (2) would displace
        # every mh.dll gameplay byte patch inside the promoted sim (no libmh twin: G364), so it is not done.
        if a.config == "auto":
            config = rec["config"] or 1
        print(
            "  scene dump: replaying in configuration (%d)%s"
            % (
                config,
                " -- the recording's own"
                if config == (rec["config"] or 1)
                else " (recorded in (%s): --config overrides)" % (rec["config"] or "?"),
            )
        )
    try:
        seat = (
            (rec.get("slot") if rec.get("slot") is not None else -1)
            if a.seat == "auto"
            else int(a.seat)
        )
        smode = auto_session_mode(rec) if a.session_mode == "auto" else int(a.session_mode)
    except (ValueError, TypeError) as exc:
        raise Refusal("invalid seat/session-mode selector") from exc
    if type(seat) is not int or not -1 <= seat <= 7:
        raise Refusal("recorded/selected seat must be an integer in -1..7")
    if type(smode) is not int or not -1 <= smode <= 3:
        raise Refusal("recorded/selected session mode must be in -1..3")
    print(
        "recording: %s (%s), base=%d, %d hashed step(s), %d clock step(s), %d order record(s), "
        "map=%r, recorded in configuration (%s)"
        % (
            rec["dir"],
            rec["kind"],
            rec["base"],
            len(ref_steps),
            n_clock,
            order_records(rec["files"]["orders"]),
            rec.get("map"),
            rec["config"] or "?",
        )
    )
    if last < 1:
        print("replay_match_segment: REFUSED -- no recorded step to replay")
        return 2
    # TL-HARN-INCHASH: the stream the replay is JUDGED against decides the kind it runs with -- the
    # recording's own, or --against's. Resolved before the run for that reason.
    other = None
    if a.against:
        try:
            other = resolve(a.against, workdir=replay_contract.child_dir(workdir, "against"))
        except Refusal as e:
            print("replay_match_segment: REFUSED -- --against: %s" % e)
            return 2
    judged = other or rec
    import mp_analyze

    print(
        "  hash kind: %s, from %s's own log -- the replay runs with it"
        % (mp_analyze.kind_label(judged["hash_kind"]), "--against" if other else "the recording")
    )
    try:
        run = a.compare or run_replay(
            dict(rec, hash_kind=judged["hash_kind"], legacy_roster=a.legacy_roster),
            config,
            last,
            a.timeout,
            seat=seat,
            extra=a.extra,
            net_extra=a.net_extra,
            map_file=a.map_file,
            session_mode=smode,
            extra_ini=a.extra_ini,
            dll=a.dll,
            harness_dll=a.harness_dll,
            workdir=replay_contract.child_dir(workdir, "launch"),
        )
    except Refusal as e:
        print("replay_match_segment: REFUSED -- %s" % e)
        return 2
    rep_text = _read_text(os.path.join(run, "mh_harness.log"))
    bad = kind_refusal(judged["hash_kind"], rep_text, "--against" if other else "the recording")
    if bad:
        print("replay_match_segment: REFUSED -- %s" % bad)
        return 2
    rep_steps, rep_regs = parse_stream(rep_text)
    if other:
        if other["kind"] == "shipped":
            ref_steps, ref_regs = dict(other["ref_steps"]), {}
        else:
            ref_steps, ref_regs = parse_stream(other["ref"], other["base"])
        ref_steps = {s: v for s, v in ref_steps.items() if s >= 1}
        rec = dict(rec, snap_dir=other.get("snap_dir"))
        print("  judged AGAINST %s (%d hashed step(s))" % (other["dir"], len(ref_steps)))
    ref_steps = {s: v for s, v in ref_steps.items() if s <= last}
    names, excluded = excluded_columns()
    res = compare(ref_steps, ref_regs, rep_steps, rep_regs, names, excluded)
    launch_path = os.path.join(run, "replay_launch.json")
    if not os.path.isfile(launch_path):
        raise Refusal("replay lacks its actual deployment/child completion receipt")
    with open(launch_path, encoding="utf-8") as stream:
        launch = json.load(stream)
    result = replay_contract.assess(
        rep_text,
        rec["files"]["clock"],
        ref_steps,
        last,
        original_source_steps,
        child_returncode=launch["child_returncode"],
        admission=launch["admission"],
        full_scope=not (
            a.steps or a.against or a.from_keyframe > 1 or a.segment > 0 or rec.get("segment_len")
        ),
    )
    result["run"] = run
    result["child_elapsed_s"] = launch["child_elapsed_s"]
    result["recording_inputs"] = {
        key: {"path": path, "sha256": replay_contract.digest(path)}
        for key, path in rec["files"].items()
        if key in LANE_NAME
    }
    result_sink.update(result)
    ok = result["verdict"] in ("IDENTICAL", "PREFIX_IDENTICAL")
    text = result["verdict"] + ": " + "; ".join(result["reasons"])
    print("  replay run: %s (seat %s, body session mode %s)" % (run, seat, smode))
    print(
        "  %s (recorded steps 1..%d, replayed %d; hash %s)"
        % (text, last, len(rep_steps), mp_analyze.kind_label(judged["hash_kind"]))
    )
    # the recording's desync snapshots (a desynced lockstep match writes them) vs the replay's own
    # dumps at the same match steps: the region names a region-less (player) log cannot give
    rec_snaps, rep_snaps = snap_steps(rec.get("snap_dir")), snap_steps(run)
    rep_snaps.update(snap_steps(_session_of_run(run)))
    ex_names = {names[i] for i in excluded}
    for k in sorted(set(rec_snaps) & set(rep_snaps)):
        d = diff_snaps(rec_snaps[k], rep_snaps[k])
        judged = [r for r in d if r not in ex_names]
        print(
            "  snapshot step %d: %s (+%d state_excluded region(s) differ, not judged)"
            % (
                k,
                ("differs in " + ", ".join(judged)) if judged else "every judged region IDENTICAL",
                len(d) - len(judged),
            )
        )
        if judged:
            print(
                "    bytes: python tools/mp_desync_snap_diff.py %s %s"
                % (rec_snaps[k], rep_snaps[k])
            )
    # mp:D42: when BOTH sides carry a state recording (mh_net.ini `[desync] state_record=1` on the
    # recorder AND the replay lane), judge them byte-exactly too -- purely additional evidence next
    # to the hash verdict above; it never changes `ok` / the exit code.
    rec_state = match_state_path(rec.get("snap_dir"))
    rep_state = match_state_path(run) or match_state_path(_session_of_run(run))
    _, state_lines = judge_state_recording(rec_state, rep_state)
    for ln in state_lines:
        print(ln)
    return 0 if ok else 1


# ---- selftest -----------------------------------------------------------------------------------


def _line(step, clock, state, regs=None):
    s = "%d %s %s %s\n" % (step, clock, "C0FFEE00C0FFEE00", state)
    if regs is not None:
        s += "R %d %s\n" % (step, " ".join(regs))
    return s


def _refused(fn):
    try:
        fn()
    except Refusal:
        return True
    return False


def selftest():
    fails = []

    def check(label, cond):
        print("  %-66s %s" % (label, "ok" if cond else "FAIL"))
        if not cond:
            fails.append(label)

    names = ["a", "b", "c"]
    ok_regs = ["1" * 16, "2" * 16, "3" * 16]
    clk = lambda s: "%016X" % (0x3F80000000000000 + s)  # noqa: E731
    st = lambda s: "%016X" % (0xABC0000 + s)  # noqa: E731
    ref = "".join(_line(100 + s, clk(s), st(s), ok_regs) for s in range(1, 61))
    rep = "".join(_line(s, clk(s), st(s), ok_regs) for s in range(1, 61))
    r1, rr1 = parse_stream(ref, 100)
    r2, rr2 = parse_stream(rep)
    res = compare(r1, rr1, r2, rr2, names, {2})
    check(
        "identical streams retain the rebased common extent",
        res["common"] == 60 and res["first"] is None,
    )
    bad = list(ok_regs)
    bad[1] = "F" * 16
    rep2 = "".join(
        _line(s, clk(s), st(s) if s < 40 else "DEADBEEF00000000", bad if s >= 40 else ok_regs)
        for s in range(1, 61)
    )
    r3, rr3 = parse_stream(rep2)
    res = compare(r1, rr1, r3, rr3, names, {2})
    check(
        "a state mismatch names the first step and the region",
        res["first"] == 40 and res["regions"] == ["b"],
    )
    ex = list(ok_regs)
    ex[2] = "E" * 16
    rep3 = "".join(_line(s, clk(s), st(s), ex) for s in range(1, 61))
    r4, rr4 = parse_stream(rep3)
    check(
        "an excluded-region-only difference is not a divergence",
        compare(r1, rr1, r4, rr4, names, {2})["first"] is None,
    )
    rep4 = "".join(_line(s, clk(s) if s != 7 else clk(99), st(s)) for s in range(1, 61))
    r5, rr5 = parse_stream(rep4)
    res = compare(r1, rr1, r5, rr5, names, {2})
    check("a clock mismatch is a divergence", res["first"] == 7 and res["what"] == "clock")
    short = "".join(_line(s, clk(s), st(s)) for s in range(1, 11))
    r6, rr6 = parse_stream(short)
    check(
        "diagnostic comparison reports its actual common extent",
        compare(r1, rr1, r6, rr6)["common"] == 10,
    )

    # the shipped recording's checkpoints (mh_rec_hash.txt): state only, sparse, first bad named
    hdr = (
        "; mh_rec_hash v1: <match step> <state hash> every 20 steps, hash_kind=1 (the harness "
        "`state` column), configuration (1)\n"
    )
    htxt = hdr + "".join("%d %s\n" % (s, st(s)) for s in (1, 20, 40, 60)) + "; end at step 60\n"
    meta, hs = parse_hash_file(htxt)
    check(
        "mh_rec_hash.txt parses: header + 4 checkpoints, no clock",
        meta == dict(every=20, kind=1, config=1)
        and sorted(hs) == [1, 20, 40, 60]
        and hs[20] == (None, None, st(20)),
    )
    res = compare(hs, {}, r2, rr2)
    check(
        "sparse checkpoints compare only their recorded state",
        res["common"] == 4 and res["first"] is None,
    )
    res = compare(hs, {}, r3, rr3)
    check(
        "a diverging replay names the first bad checkpoint and the last good one",
        res["first"] == 40 and res["last_ok"] == 20,
    )

    # resolve(): a segment, an incomplete segment, and the two process-recording shapes
    tmp = tempfile.mkdtemp(prefix="replay_seg_selftest_")
    try:
        logs = os.path.join(tmp, "logs")
        proc = os.path.join(logs, "20260101T000000Z_menu_solo")
        s1 = os.path.join(logs, "20260101T000100Z_aaaa_0_solo")
        s2 = os.path.join(logs, "20260101T000200Z_bbbb_0_solo")
        for d in (proc, s1, s2):
            os.makedirs(d)

        def put(d, name, data=b""):
            with open(os.path.join(d, name), "wb") as fh:
                fh.write(data if isinstance(data, bytes) else data.encode("latin-1"))

        armed = (
            "; [harness] configuration (1): spine ABSENT, registry=mh.dll\n"
            "; ==== mh replay harness armed: seed_step=1 seed_mode=0 stop_step=0 fixed_step=0 "
            "pin_fpu=1 region_hash_step=0 order_mode=1 replay_ai_off=0 suppress_enqueue=0 ====\n"
        )
        put(proc, "mh_harness.log", armed + ref)
        for n in ("mh_orders.bin", "mh_clock.bin", "mh_harness_seed.bin"):
            put(proc, n, b"\0" * 16)
        put(
            s1,
            "session.json",
            json.dumps(
                {"process_dir": os.path.basename(proc), "map": "x.mpm", "final_clock_ms": 5000}
            ),
        )
        put(
            s2,
            "session.json",
            json.dumps(
                {"process_dir": os.path.basename(proc), "map": "x.mpm", "final_clock_ms": 9000}
            ),
        )
        put(
            s2,
            "mh_match_harness.log",
            "; [match] segment OPEN %s at process step 101: match step k = process step 100+k (step_base=100).\n"
            % os.path.basename(s2)
            + ref,
        )
        for k in ("orders", "clock", "seed"):
            put(s2, SEG[k], b"\0" * 16)
        r = resolve(s2)
        check(
            "a segment resolves with its step_base, map and the process's configuration",
            r["kind"] == "segment"
            and r["base"] == 100
            and r["map"] == "x.mpm"
            and r["config"] == 1,
        )
        # SES8: a raw name sort puts `20260917T...` AFTER `2026-09-29T...` (`-` < `0`).
        mixed = os.path.join(tmp, "mixed")
        leaves = ("20260917T000005Z_dddddddd_0_solo", "2026-09-29T00-00-05Z_cccccccc_m_host")
        for leaf in reversed(leaves):
            os.makedirs(os.path.join(mixed, leaf))
            put(os.path.join(mixed, leaf), "session.json", json.dumps({"process_dir": "P"}))
        check(
            "sessions_of_process orders SES1 before SES8 by time, not by raw name",
            [n for n, _ in sessions_of_process(mixed, "P")] == list(leaves),
        )
        os.remove(os.path.join(s2, SEG["seed"]))
        try:
            resolve(s2)
            check("a segment without its seed is REFUSED", False)
        except Refusal:
            check("a segment without its seed is REFUSED", True)
        try:
            resolve(s1)
            check("a pre-SES7 match that is not the process's only played one is REFUSED", False)
        except Refusal as e:
            check(
                "a pre-SES7 match that is not the process's only played one is REFUSED",
                "exactly ONE" in str(e),
            )
        put(
            s2,
            "session.json",
            json.dumps(
                {"process_dir": os.path.basename(proc), "map": "x.mpm", "final_clock_ms": 0}
            ),
        )
        for n in SEG.values():
            p = os.path.join(s2, n)
            if os.path.isfile(p):
                os.remove(p)
        r = resolve(s1)
        check(
            "the process's ONLY played match replays from the process files",
            r["kind"] == "process" and r["base"] == 0 and r["session"] == os.path.basename(s1),
        )
        put(proc, "mh_harness.log", armed.replace("seed_mode=0", "seed_mode=2") + ref)
        try:
            resolve(s1)
            check("a process recording whose seed was never dumped is REFUSED", False)
        except Refusal:
            check("a process recording whose seed was never dumped is REFUSED", True)
        # the walk picks the right row
        maps = os.path.join(tmp, "Maps")
        os.makedirs(maps)
        for f in ("Blue Monday.mpm", "BlueMonday.mpm", "Cold War.mpm", "Last Question.mpm"):
            put(maps, f)
        row, label = map_row(maps, "last question.mpm")
        check(
            "map row: case-folded file order (Last Question = row 3 here)",
            row == 3 and label == "last question",
        )
        check(
            "the walk splits the row click and gates on the map label",
            "press 80 140" in walk_script(row, label)
            and "present last question" in walk_script(row, label),
        )
        check(
            "an unknown map is None (refused by the runner)",
            map_row(maps, "nowhere.mpm")[0] is None,
        )
        # TL-REPLAY-ROSTER: a fixture seed + session.json, 3 humans (slots 0-2) + a computer in slot 3
        # (the 936e0006 shape) -> the walk seats every slot as recorded.
        regs = json.load(open(os.path.join(REPO, "tools", "data", "hash_manifest.json")))["regions"]
        blob = bytearray(sum(r["size"] for r in regs))
        base = 0
        for r in regs:
            if r["name"] == "players":
                break
            base += r["size"]
        import struct

        from mp_analyze import (
            ORDER_CAMPAIGN_MAGIC,
            ORDER_CAMPAIGN_SCHEMA,
            ORDER_TASKS_MAGIC,
            ORDER_TASKS_SCHEMA,
            STORAGE_POLICY_MAGIC,
            STORAGE_POLICY_SCHEMA,
        )

        native_offset = 0
        for row in regs:
            owner = row.get("region")
            if owner == "STORAGE_POLICY":
                struct.pack_into(
                    "<8I",
                    blob,
                    native_offset,
                    STORAGE_POLICY_MAGIC,
                    STORAGE_POLICY_SCHEMA,
                    0,
                    0,
                    0,
                    0,
                    0,
                    row["size"],
                )
            elif owner == "ORDER_TASKS":
                struct.pack_into(
                    "<10I",
                    blob,
                    native_offset,
                    ORDER_TASKS_MAGIC,
                    ORDER_TASKS_SCHEMA,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    row["size"],
                )
            elif owner == "ORDER_CAMPAIGN":
                struct.pack_into(
                    "<2I", blob, native_offset, ORDER_CAMPAIGN_MAGIC, ORDER_CAMPAIGN_SCHEMA
                )
            native_offset += row["size"]
        for slot, (flags, race, name) in enumerate(
            [(7, 1, "Fef"), (7, 1, "Rizzen"), (7, 1, "Carol"), (0x0B, 2, "Computer")]
        ):
            o = base + slot * PLAYER_DESC
            blob[o], blob[o + 6] = race, flags
            blob[o + 0x10 : o + 0x10 + len(name)] = name.encode()
        put(tmp, "fixture_seed.bin", bytes(blob))
        fx_sj = {"roster": "0:HFef,1:HRizzen,2:HCarol", "slot": 0}
        plan = roster_of(seed_players(os.path.join(tmp, "fixture_seed.bin")))
        check(
            "roster: 3 humans + a computer in slot 3 read off the seed's Players[]",
            [(p["slot"], p["kind"]) for p in plan]
            == [(0, "host"), (1, "human"), (2, "human"), (3, "ai")]
            and plan[3]["race"] == 2,
        )
        w = walk_script(0, None, plan)
        clicks = re.findall(r"^click 70 (\d+)$", w, re.M)
        check(
            "the walk seats slots 1, 2, 3 at their own rows, gated on occ 2, 3, 4",
            clicks == ["132", "149", "166"]
            and re.findall(r"^occ (\d+)$", w, re.M) == ["2", "3", "4"],
        )
        check(
            "...sets only the computer's race (slot 3 = Alien) and checks it",
            w.count("pokerace") == 1 and "pokerace 3 2\nrace 3 2\n" in w,
        )
        check(
            "...and session.json's human slots agree (no note); a disagreeing one is named",
            roster_note(plan, fx_sj) is None
            and "!=" in (roster_note(plan, {"roster": "0:HFef,5:HGhost"}) or ""),
        )
        check(
            "no readable seed / a lone host -> the legacy one-computer walk, unchanged",
            seed_players(os.path.join(tmp, "nowhere.bin")) is None
            and walk_script(0, None) == walk_script(0, None, roster_of([]))
            and walk_script(0, None, [dict(slot=0, kind="host", race=1, name="x")])
            == walk_script(0, None)
            and "click 70 132\npresent Computer\nenabled Start" in walk_script(0, None),
        )
        # mp:D37b: the replay contract. Every enqueue live + the dispatch-entry inject + the net-player
        # issue drop, NOT the LIB-REF suppression (which lost same-pass orders: the rc4 field
        # recordings left their own stream at 5857 / 6357); the seat and body session mode follow
        # the recording's session.json.
        f = replay_flags({"arm": {}}, 100, seat=1, session_mode=3)
        check(
            "D37b contract: suppress 0, dispatch inject 1, net issue drop 1, seat + body mode passed",
            f["replay_suppress_enqueue"] == 0
            and f["replay_dispatch_inject"] == 1
            and f["replay_drop_net_issue"] == 1
            and f["replay_seat"] == 1
            and f["replay_session_mode"] == 3
            and f["stop_step"] == 100,
        )
        check(
            "suppression override is refused, not faithful",
            _refused(lambda: replay_flags({"arm": {}}, 100, extra=["replay_suppress_enqueue=1"])),
        )
        check(
            "AI-off override is refused",
            _refused(lambda: replay_flags({"arm": {}}, 100, extra=["replay_ai_off=1"])),
        )
        check(
            "top-step-only override is refused",
            _refused(lambda: replay_flags({"arm": {}}, 100, extra=["replay_dispatch_inject=0"])),
        )
        put(
            s2,
            "session.json",
            json.dumps(
                {
                    "process_dir": os.path.basename(proc),
                    "map": "x.mpm",
                    "final_clock_ms": 9000,
                    "slot": 1,
                    "lockstep_step_ms": 100,
                }
            ),
        )
        put(
            s2,
            SEG["log"],
            "; [match] segment OPEN %s at process step 1: (step_base=0).\n" % os.path.basename(s2)
            + ref,
        )
        for k in ("orders", "clock", "seed"):
            put(s2, SEG[k], b"\0" * 16)
        r = resolve(s2)
        check(
            "a lockstep segment carries its seat (slot) and lockstep flag",
            r["slot"] == 1 and r["lockstep"] is True,
        )
        # TL-HARN-INCHASH: the kind follows the recording. A pre-item segment (no token) is kind 1
        # and replays with hash_kind=1; a kind-2 segment states it on its OPEN line and replays in 2.
        check(
            "a pre-item segment is kind 1 and its replay is pinned to hash_kind=1",
            r["hash_kind"] == 1 and replay_flags(r, 10)["hash_kind"] == 1,
        )
        put(
            s2,
            SEG["log"],
            "; [match] segment OPEN %s at process step 1: (step_base=0). x hash_kind=2\n"
            % os.path.basename(s2)
            + ref,
        )
        r2 = resolve(s2)
        check(
            "a kind-2 segment (OPEN line token) replays with hash_kind=2",
            r2["hash_kind"] == 2 and replay_flags(r2, 10)["hash_kind"] == 2,
        )
        fp2 = "; HASH FINGERPRINT 0123456789ABCDEF split=ok input_epoch=1 build=x hash_kind=2\n"
        check(
            "a kind-1 recording judged against a kind-2 replay is REFUSED by name, not DIVERGED",
            "hash kind mismatch: the recording is kind 1 (FNV VERDICT walk), the replay is kind 2"
            in (kind_refusal(1, fp2 + rep) or ""),
        )
        check(
            "...and a replay of the recording's own kind is not refused",
            kind_refusal(2, fp2 + rep) is None and kind_refusal(1, rep) is None,
        )
        check(
            "a process recording's kind comes off its fingerprint line (the last one wins)",
            hash_kind_of(fp2 + ref) == 2
            and hash_kind_of(fp2 + fp2.replace(" hash_kind=2", "") + ref) == 1
            and hash_kind_of(ref) == 1,
        )
        # the lane gets a downloaded map WITHOUT the shared install being touched
        lane = os.path.join(tmp, "lane")
        os.makedirs(os.path.join(lane, "Maps"))
        extra_map = os.path.join(tmp, "nortus.mpm")
        put(tmp, "nortus.mpm", b"MAP")
        lane_add_map(lane, extra_map)
        check(
            "--map-file lands in the lane's own Maps",
            map_row(os.path.join(lane, "Maps"), "nortus.mpm")[0] == 0,
        )

        # mp:D42: match_state_path() discovery + judge_state_recording() byte-exact judge, over
        # synthetic mh_match_state.bin files built with state_record's own (public) load()/
        # first_diff() -- not a second copy of that format's logic.
        import state_record

        check(
            "match_state_path -> None for a folder with no state recording",
            match_state_path(logs) is None,
        )
        st_a, st_b = os.path.join(tmp, "state_a"), os.path.join(tmp, "state_b")
        os.makedirs(st_a)
        os.makedirs(st_b)
        sr_defs = [("x", 4), ("y", 4)]
        sr_data, _ = state_record._build_match(
            sr_defs, {1: b"\x01\x02\x03\x04\x05\x06\x07\x08"}, keyframe_every=1
        )
        with open(os.path.join(st_a, "mh_match_state.bin"), "wb") as fh:
            fh.write(sr_data)
        with open(os.path.join(st_b, "mh_match_state.bin"), "wb") as fh:
            fh.write(sr_data)  # byte-identical copy
        check(
            "match_state_path finds mh_match_state.bin in a match folder",
            match_state_path(st_a) == os.path.join(st_a, "mh_match_state.bin"),
        )
        ok_j, lines_j = judge_state_recording(match_state_path(st_a), match_state_path(st_b))
        check(
            "judge_state_recording: byte-identical files -> IDENTICAL",
            ok_j is True and any("IDENTICAL" in ln for ln in lines_j),
        )
        sr_data_poked, _ = state_record._build_match(
            sr_defs,
            {1: b"\x01\x02\x03\x04\x05\x06\x07\xff"},
            keyframe_every=1,  # last byte (y+3) poked
        )
        with open(os.path.join(st_b, "mh_match_state.bin"), "wb") as fh:
            fh.write(sr_data_poked)
        ok_j2, lines_j2 = judge_state_recording(match_state_path(st_a), match_state_path(st_b))
        joined2 = "\n".join(lines_j2)
        check(
            "judge_state_recording: a poked byte is named (region y, offset 0x3), ok=False",
            ok_j2 is False and "FIRST DIFF" in joined2 and "offset 0x3 len 1" in joined2,
        )
        check(
            "judge_state_recording: a missing side -> not judged (None), no exception",
            judge_state_recording(None, match_state_path(st_b))[0] is None
            and judge_state_recording(match_state_path(st_a), None)[0] is None,
        )

        # mp:D46: the compressed form mh.dll leaves after a match. A side holding only
        # mh_match_state.bin.gz is found, judged against a raw side, and a .gz.tmp is invisible.
        import gzip

        st_c = os.path.join(tmp, "state_c")
        os.makedirs(st_c)
        with open(os.path.join(st_c, "mh_match_state.bin.gz"), "wb") as fh:
            fh.write(gzip.compress(sr_data, 6))
        with open(os.path.join(st_c, "mh_match_state.bin.gz.tmp"), "wb") as fh:
            fh.write(b"unfinished")
        check(
            "match_state_path finds a lone mh_match_state.bin.gz (and ignores .gz.tmp)",
            match_state_path(st_c) == os.path.join(st_c, "mh_match_state.bin.gz"),
        )
        with open(os.path.join(st_b, "mh_match_state.bin"), "wb") as fh:
            fh.write(sr_data)  # st_b is byte-identical to st_a again
        ok_j3, lines_j3 = judge_state_recording(match_state_path(st_c), match_state_path(st_b))
        check(
            "judge_state_recording: a gzip side vs a raw side, same bytes -> IDENTICAL",
            ok_j3 is True and any("IDENTICAL" in ln for ln in lines_j3),
        )
        ok_j4, lines_j4 = judge_state_recording(match_state_path(st_c), match_state_path(st_a))
        check(
            "judge_state_recording: gzip vs gzip-free raw is symmetric",
            ok_j4 is True,
        )
        with open(os.path.join(st_c, "mh_match_state.bin"), "wb") as fh:
            fh.write(sr_data)  # both forms present: a kill after the rename, before the delete
        check(
            "match_state_path: both forms present -> the raw file",
            match_state_path(st_c) == os.path.join(st_c, "mh_match_state.bin"),
        )
        st_d = os.path.join(tmp, "state_d")
        os.makedirs(st_d)
        for nm in ("mh_match_state_2.bin.gz", "mh_match_state_3.bin"):
            with open(os.path.join(st_d, nm), "wb") as fh:
                fh.write(sr_data)
        check(
            "match_state_path: the lexically first stem wins across both forms (_2.bin.gz before _3.bin)",
            match_state_path(st_d) == os.path.join(st_d, "mh_match_state_2.bin.gz"),
        )
        # tooling:PT-FIX1 --from-keyframe: slice a 6-step synthetic match (4-byte regions x,y) at step 4.
        import struct

        sl_dir = os.path.join(tmp, "slice_src")
        os.makedirs(sl_dir)
        sl_states = {s: bytes([s] * 4 + [100 + s] * 4) for s in range(1, 7)}
        sl_data, _ = state_record._build_match(sr_defs, sl_states, keyframe_every=3)
        put(sl_dir, "mh_match_state.bin", sl_data)
        put(sl_dir, "mh_harness_seed.bin", sl_states[1])
        put(sl_dir, "mh_match_clock.bin", struct.pack("<6d", 1, 2, 3, 4, 5, 6))
        recs = order_stream.encode(
            order_stream.Sample(
                stp,
                phase,
                tuple(bytes([stp]) * 68 for _ in range(2 if stp == 4 else int(stp in (1, 3, 6)))),
            )
            for stp in range(1, 7)
            for phase in (order_stream.HASH, order_stream.ENTRY)
        )
        put(sl_dir, "mh_match_orders.bin", recs)
        sl_rec = dict(
            snap_dir=sl_dir,
            base=10,
            files=dict(
                seed=os.path.join(sl_dir, "mh_harness_seed.bin"),
                clock=os.path.join(sl_dir, "mh_match_clock.bin"),
                orders=os.path.join(sl_dir, "mh_match_orders.bin"),
            ),
        )
        got = slice_from_step(sl_rec, 4, os.path.join(tmp, "slice_out"))
        with open(got["files"]["seed"], "rb") as fh:
            sl_seed = fh.read()
        with open(got["files"]["clock"], "rb") as fh:
            sl_clock = struct.unpack("<3d", fh.read())
        with open(got["files"]["orders"], "rb") as fh:
            sl_ord = fh.read()
        sl_steps = [
            s.step
            for s in order_stream.decode(sl_ord)
            if s.phase == order_stream.ENTRY
            for _ in s.records
        ]
        check(
            "from-keyframe: the seed is the state recording's state at the start step",
            sl_seed == sl_states[4],
        )
        check(
            "from-keyframe: the clock track starts at the start step (step 4 -> first double)",
            sl_clock == (4.0, 5.0, 6.0) and sl_ord[:4] == b"MHOR",
        )
        check(
            "from-keyframe: orders before the start step are dropped, the rest renumbered from 1",
            sl_steps == [1, 1, 3] and got["base"] == 13,
        )
        check(
            "from-keyframe: a start step the state recording does not hold is REFUSED",
            _refused(lambda: slice_from_step(sl_rec, 9, os.path.join(tmp, "slice_bad"))),
        )
        # a SHIPPED recording (mh.dll alone): gzipped inputs + checkpoints; preferred over an
        # incomplete harness segment (the rig's non-recording peer writes mh_match_harness.log only)
        import gzip

        sh = os.path.join(logs, "20260101T000500Z_ffff_1_join")
        os.makedirs(sh)
        put(sh, "session.json", json.dumps({"map": "y.mpm", "slot": 1, "lockstep_step_ms": 20}))
        put(sh, "mh_match_harness.log", "; [match] segment OPEN x at process step 3: step_base=2\n")
        for name, data in (
            (
                "mh_rec_orders.bin.gz",
                order_stream.encode(
                    order_stream.Sample(s, p, ())
                    for s in range(1, 4)
                    for p in (order_stream.HASH, order_stream.ENTRY)
                ),
            ),
            ("mh_rec_clock.bin.gz", b"\0" * 24),
            ("mh_rec_seed.bin.gz", b"S" * 32),
        ):
            with gzip.open(os.path.join(sh, name), "wb") as fh:
                fh.write(data)
        put(sh, "mh_rec_hash.txt", htxt)
        got = resolve(sh)
        with open(got["files"]["seed"], "rb") as fh:
            seed_ok = fh.read() == b"S" * 32
        check(
            "resolve: a shipped recording (gz) beats an incomplete segment; inputs unpacked",
            got["kind"] == "shipped"
            and seed_ok
            and clock_steps(got["files"]["clock"]) == 3
            and got["config"] == 1
            and sorted(got["ref_steps"]) == [1, 20, 40, 60]
            and got["slot"] == 1,
        )
        # rc9.4 segments: a save_load segment at step 30 with its own seed; the cut + the renumbering
        import struct

        put(sh, "mh_rec_seed_1.bin", b"T" * 32)
        recs = order_stream.encode(
            order_stream.Sample(
                stp, phase, (bytes([stp]) * 68,) if stp in (5, 29, 30, 31, 45) else ()
            )
            for stp in range(1, 51)
            for phase in (order_stream.HASH, order_stream.ENTRY)
        )
        with gzip.open(os.path.join(sh, "mh_rec_orders.bin.gz"), "wb") as fh:
            fh.write(recs)
        with gzip.open(os.path.join(sh, "mh_rec_clock.bin.gz"), "wb") as fh:
            fh.write(struct.pack("<50d", *range(1, 51)))
        put(
            sh,
            "mh_rec_hash.txt",
            hdr + "".join("%d %s\n" % (s, st(s)) for s in (1, 20, 30, 40)),
        )
        put(
            sh,
            "mh_rec_segments.txt",
            "; mh_rec_segments v1: x\nsegment 0 step=1 kind=session_start clock_after=0.000 planet_after=3 "
            "seed=mh_rec_seed.bin\nsegment 1 step=30 kind=save_load prev_step=29 clock_before=9.000 "
            'clock_after=4.000 planet_before=3 planet_after=5 planet=-1 hash_before=AAAA hash_after=BBBB '
            'source="2-almost" file="save\\2-almost.sav" file_bytes=3 file_fnv=E71FA2190541574B '
            "seed=mh_rec_seed_1.bin\nsanity NEW seg=1 step=30 boundary=save_load: buildings p0 i10\n",
        )
        got = resolve(sh, shipped=True)
        check(
            "segments: parsed (0 and 1, step/kind/source/fnv) + the sanity line",
            sorted(got["segments"]) == [0, 1]
            and got["segments"][1]["step"] == 30
            and got["segments"][1]["source"] == "2-almost"
            and got["segments"][1]["file_fnv"] == "E71FA2190541574B"
            and len(got["sanity"]) == 1,
        )
        sg = slice_segment(got, 1, os.path.join(tmp, "seg_out"))
        with open(sg["files"]["seed"], "rb") as fh:
            seg_seed = fh.read()
        with open(sg["files"]["clock"], "rb") as fh:
            seg_clock = struct.unpack("<21d", fh.read())
        seg_steps = [
            s.step
            for s in order_stream.load(sg["files"]["orders"])
            if s.phase == order_stream.ENTRY
            for _ in s.records
        ]
        check(
            "segment 1: its own seed, clock from step 30, orders >= 30 renumbered from 1",
            seg_seed == b"T" * 32
            and seg_clock[0] == 30.0
            and seg_steps == [1, 2, 16]
            and sg["base"] == 29,
        )
        check(
            "segment 1: checkpoints 30 and 40 become replay steps 1 and 11",
            sorted(sg["ref_steps"]) == [1, 11] and sg["ref_steps"][11][2] == st(40),
        )
        check(
            "a segment the table does not hold is REFUSED",
            _refused(lambda: slice_segment(got, 7, tmp)),
        )
        abc = os.path.join(tmp, "abc.sav")
        put(tmp, "abc.sav", b"abc")
        check(
            "fnv1a64_file matches mh.dll's file_fnv64 ('abc')",
            fnv1a64_file(abc) == "E71FA2190541574B",
        )
        check(
            "the scene of a save_load segment is the recorded save when the hash matches",
            segment_scene(sg, abc)[0] == abc,
        )
        put(tmp, "abd.sav", b"abd")
        check(
            "...and a different save is REFUSED by its hash",
            _refused(lambda: segment_scene(sg, os.path.join(tmp, "abd.sav"))),
        )
        sg2 = dict(sg, segment=dict(sg["segment"], kind="planet_transition"))
        check(
            "a planet_transition segment needs --carrier-save",
            _refused(lambda: segment_scene(sg2)) and segment_scene(sg2, None, abc)[0] == abc,
        )
        check(
            "the segment walk loads the save from the main menu",
            "clickl Load game" in load_walk_script() and "gamemode 2" in load_walk_script(),
        )
        # the scene dump (desync/replay_record.h SCENE_NAME): the segment line names it, slice_segment unpacks it,
        # and a recording that carries it needs NO save (the stock vehicle stands in, config forced to 2 by main)
        put(
            sh,
            "mh_rec_segments.txt",
            "; mh_rec_segments v1: x\nsegment 0 step=1 kind=session_start clock_after=0.000 planet_after=3 "
            "seed=mh_rec_seed.bin scene=mh_rec_scene.bin\nsegment 1 step=30 kind=planet_transition prev_step=29 "
            "planet_before=3 planet_after=5 planet=5 source=\"planet 5\" file=\"\" "
            "seed=mh_rec_seed_1.bin scene=mh_rec_scene_1.bin\n",
        )
        with gzip.open(os.path.join(sh, "mh_rec_scene.bin.gz"), "wb") as fh:
            fh.write(b"W0" * 16)
        put(sh, "mh_rec_scene_1.bin", b"W1" * 16)  # a raw (uncompressed) scene is accepted too
        got = resolve(sh, shipped=True)
        sc0 = slice_segment(got, 0, os.path.join(tmp, "scene_seg0"))
        sc1 = slice_segment(got, 1, os.path.join(tmp, "scene_seg1"))
        with open(sc0["world_blob"], "rb") as fh:
            w0 = fh.read()
        with open(sc1["world_blob"], "rb") as fh:
            w1 = fh.read()
        check(
            "scene: slice_segment unpacks each segment's own scene (gz and raw)",
            w0 == b"W0" * 16 and w1 == b"W1" * 16 and sc0["segment"]["scene"] == "mh_rec_scene.bin",
        )
        vp, vnote = segment_scene(sc1)
        check(
            "scene: a planet_transition segment WITH a scene needs no carrier (the stock vehicle + the dump)",
            vp == DEFAULT_VEHICLE_SAVE and "SCENE DUMP" in vnote,
        )
        check(
            "scene: the vehicle follows the segment's planet (Nortus -> nortus-pre-c), unknown planets use the default",
            pick_vehicle({"planet_after": "1"}).endswith("nortus-pre-c.sav")
            and pick_vehicle({"planet_after": "7"}) == DEFAULT_VEHICLE_SAVE
            and pick_vehicle({}) == DEFAULT_VEHICLE_SAVE,
        )
        check(
            "scene: ...and a segment without one still demands --carrier-save",
            _refused(lambda: segment_scene(dict(sc1, world_blob=None))),
        )
        check(
            "scene: an explicit --carrier-save still wins over the vehicle",
            segment_scene(sc1, None, abc)[0] == abc,
        )
        # report layout: a report folder (logs/<session>/) and its zip are located with no extra argument
        import zipfile

        rep = os.path.join(tmp, "report_x")
        sess = os.path.join(rep, "logs", "20261016T120000Z_aaaa_planet7_campaign")
        os.makedirs(sess)
        for f in os.listdir(sh):
            if f.startswith("mh_rec_") or f == "session.json":
                shutil.copyfile(os.path.join(sh, f), os.path.join(sess, f))
        os.makedirs(os.path.join(rep, "logs", "20261016T110000Z_bbbb_menu_solo"))
        found, note = locate_recording(rep)
        check(
            "locate: a report folder resolves to its recorded session (the menu-only one has none)",
            os.path.normcase(found) == os.path.normcase(sess) and not note,
        )
        zp = os.path.join(tmp, "report_x.zip")
        with zipfile.ZipFile(zp, "w") as z:
            for root, _, files in os.walk(rep):
                for f in files:
                    full = os.path.join(root, f)
                    z.write(full, os.path.relpath(full, rep))
        zfound, znote = locate_recording(zp)
        check(
            "locate: a report .zip is unpacked and resolves the same way",
            os.path.isfile(os.path.join(zfound, "mh_rec_seed.bin.gz")) and "unpacked" in znote,
        )
        check(
            "locate: a session folder is returned as it is; is_shipped_only sees a field report",
            locate_recording(sess)[0] == os.path.abspath(sess) and is_shipped_only(sess),
        )
        os.remove(os.path.join(sh, "mh_rec_seed.bin.gz"))
        check(
            "resolve: a shipped recording without its seed is REFUSED, by name",
            _refused(lambda: resolve(sh, shipped=True)),
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # tooling:TL-REPLAY-BM: session mode from session.json; hash-point queue counts from a state file
    check(
        "auto session mode: role=solo -> 2 even with lockstep_step_ms",
        auto_session_mode({"role": "solo", "lockstep": True}) == 2,
    )
    check(
        "auto session mode: hosted lockstep -> 3",
        auto_session_mode({"role": "host", "lockstep": True}) == 3,
    )
    check("auto session mode: neither signal -> -1 (leave)", auto_session_mode({}) == -1)
    # PT-SET1: the recording's gameplay settings reach the replay lane
    gk = [
        ("turret_reload_realtime_fix", "1"),
        ("turret_fire_rate_mult", "2.0"),
        ("turret_clip_fix", "0"),
    ]
    ex, warn, src = gameplay_net_extra(
        {
            "gameplay": "turret_reload_realtime_fix=0;turret_fire_rate_mult=3;turret_clip_fix=1",
            "gameplay_src": "adopted",
        },
        "",
        gk,
    )
    check(
        "gameplay: a recorded set is passed through verbatim",
        ex == "turret_reload_realtime_fix=0;turret_fire_rate_mult=3;turret_clip_fix=1"
        and warn is None
        and "adopted" in src,
    )
    ex, warn, _ = gameplay_net_extra(
        {"gameplay": "turret_fire_rate_mult=3;gone_key=1"}, "turret_clip_fix=1", gk
    )
    check(
        "gameplay: a missing key = registry default, an unknown key dropped + noted, the caller's --net-extra wins",
        ex == "turret_reload_realtime_fix=1;turret_fire_rate_mult=3"
        and warn
        and "gone_key" in warn,
    )
    for sj in ({}, None, {"gameplay": ""}, {"gameplay": 5}):
        ex, warn, src = gameplay_net_extra(sj, "", gk)
        check(
            "gameplay: no usable field %r -> registry defaults + a warning" % (sj,),
            ex == "turret_reload_realtime_fix=1;turret_fire_rate_mult=2.0;turret_clip_fix=0"
            and warn
            and "no `gameplay` field" in warn
            and src == "registry defaults",
        )
    live = host_sync_keys()
    # TL-REPORT-REPLAY-FIDELITY: the registry (ini_keys.def) is the key list -- every F_HOSTSYNC row,
    # the dev move_* rows included, and no key list lives in this tool
    defn = open(INI_KEYS_DEF, encoding="utf-8").read()
    check(
        "gameplay: host_sync_keys == every F_HOSTSYNC bool/int/float [net] row of ini_keys.def",
        len(live)
        == len(re.findall(r'MH_INI_KEY\("net", "\w+", T_(?:BOOL|INT|FLOAT)[^\n]*F_HOSTSYNC', defn))
        and {"move_reverse_now", "move_turn_rate", "projectile_facing_fix"} <= {k for k, _ in live},
    )
    check(
        "gameplay: the gameplay-tab F_LOCAL row project_gate_fix is a replay row (ini-sourced)",
        ("project_gate_fix", "0", False) in gameplay_rows(),
    )
    recorded_policy = {"gameplay": "raise=1;turret_clip_fix=1"}
    policy_carrier = {
        "caps": {"raise": "0"},
        "net": {"project_gate_fix": "0"},
        "boot": {"project_gate_fix": "1"},
    }
    caps_policy, _, _ = gameplay_net_extra(recorded_policy, carrier=policy_carrier, section="caps")
    net_policy, _, _ = gameplay_net_extra(recorded_policy, carrier=policy_carrier)
    check(
        "gameplay: recorded raised policy overrides stale INI and stays in caps, not net",
        dict(_pairs(caps_policy)) == {"raise": "1"}
        and "raise" not in dict(_pairs(net_policy))
        and dict(_pairs(net_policy))["turret_clip_fix"] == "1",
    )
    check(
        "gameplay: explicit restart-only boot receipt beats stale captured local INI",
        dict(_pairs(net_policy))["project_gate_fix"] == "1",
    )
    # an OLD report: session.json cut at 191 chars, the key tail only in the carrier ini / mh_net.log
    tmp2 = tempfile.mkdtemp(prefix="gp_carrier_")
    try:
        sess2 = os.path.join(tmp2, "logs", "s1")
        os.makedirs(sess2)
        os.makedirs(os.path.join(tmp2, "config"))
        with open(os.path.join(tmp2, "config", "mh_net.ini"), "w") as fh:
            fh.write(
                "[net]\nproject_gate_fix=1\nmove_reverse_now=1\nmove_turn_rate=0\n[video]\nresolution=1280x960\n"
            )
        with open(os.path.join(sess2, "mh_net.log"), "w") as fh:
            fh.write(
                "[1] ; gameplay: LOCAL turret_clip_fix=1;route_c -- session closed [5 key(s), 5 hook(s)]\n"
            )
        car = carrier_of(sess2)
        check(
            "carrier: ini [net] + [video] + the log line (cut pair dropped) are read",
            car["net"].get("project_gate_fix") == "1"
            and car["video"] == "1280x960"
            and car["log"] == [("turret_clip_fix", "1")],
        )
        sj_old = {"gameplay": ("turret_reload_realtime_fix=1;" * 8)[:191], "gameplay_src": "local"}
        tk = [
            ("turret_reload_realtime_fix", "1"),
            ("move_reverse_now", "-1"),
            ("move_turn_rate", "-1"),
        ]
        rw = [(k, d, True) for k, d in tk] + [("project_gate_fix", "0", False)]
        ex, warn, src = gameplay_net_extra(sj_old, "", tk, car, rw)
        check(
            "gameplay: an old cut string -> keys from the report ini (move_reverse_now=1, move_turn_rate=0, project_gate_fix=1)",
            "move_reverse_now=1" in ex
            and "move_turn_rate=0" in ex
            and "project_gate_fix=1" in ex
            and ex.count("turret_reload_realtime_fix") == 1
            and warn
            and "cap" in warn,
        )
        ex, _, _ = gameplay_net_extra({}, "move_reverse_now=0", tk, car, rw)
        check(
            "gameplay recovery does not duplicate an explicit caller override",
            "move_reverse_now" not in ex,
        )
        vf = video_fragment(car["video"], tmp2)
        check(
            "video: the report's resolution becomes a [video] fragment; junk is ignored",
            vf
            and open(vf).read() == "[video]\nresolution=1280x960\n"
            and video_fragment("big", tmp2) is None
            and video_fragment(None, tmp2) is None,
        )
        check(
            "vehicle: planet 6 has a committed carrier save", os.path.isfile(VEHICLE_BY_PLANET[6])
        )
        process_dir = os.path.join(tmp2, "logs", "recording_process")
        os.makedirs(process_dir)
        with open(os.path.join(sess2, "session.json"), "w", encoding="utf-8") as fh:
            json.dump({"process_dir": "recording_process"}, fh)
        video_log = os.path.join(process_dir, "mh_video.log")
        with open(video_log, "w", encoding="utf-8") as fh:
            fh.write(
                "; [ui] view epoch 1 frame 640x480, game mode 3\n"
                "; [ui] view epoch 2 frame 1920x1440, game mode 2\n"
                "; [ui] view epoch 3 frame 640x480, game mode 3\n"
            )
        unrelated = os.path.join(tmp2, "logs", "newer_unrelated_process")
        os.makedirs(unrelated)
        with open(os.path.join(unrelated, "mh_video.log"), "w", encoding="utf-8") as fh:
            fh.write("; [ui] view epoch 1 frame 800x600, game mode 2\n")
        observed = carrier_of(sess2)
        observed["video"] = process_video_resolution(sess2)
        recorded_fragment = video_fragment(observed["video"], tmp2)
        check(
            "video: linked process gameplay geometry wins over menu, exit, INI and newer sibling",
            observed["video"] == "1920x1440"
            and open(recorded_fragment).read() == "[video]\nresolution=1920x1440\n",
        )
        with open(video_log, "a", encoding="utf-8") as fh:
            fh.write("; [ui] view epoch 4 frame 1600x1200, game mode 2\n")
        try:
            process_video_resolution(sess2)
            ambiguous_video_refused = False
        except Refusal:
            ambiguous_video_refused = True
        check(
            "video: multiple actual gameplay sizes refuse rather than guess",
            ambiguous_video_refused,
        )
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)
    check(
        "gameplay: the live schema yields the four turret rows",
        [k for k, _ in live][:4]
        == [
            "turret_reload_realtime_fix",
            "turret_fire_rate_mult",
            "turret_clip_fix",
            "turret_fire_poll_fix",
        ],
    )
    check(
        "MHOR v2 payload framing, explicit empties and segment cuts", order_stream.selftest() == 0
    )
    blocks3 = [
        ("RID_WINDOWWIDTH", 8, "a"),
        ("RID_WINDOWHEIGHT", 8, "b"),
        ("RID_PLAYERSIDE", 8, "c"),
    ]
    ids = _scene_region_ids()

    def mk_blob(
        entries, nav=b"NAV!", own_module=False, policy=None, payloads=None, descriptors=None
    ):
        descriptors = descriptors if descriptors is not None else blocks3
        hdr = bytearray(96)
        hdr[:8] = b"MHWRLD\x00\x01"
        if payloads is None:
            payloads = [bytes(8), bytes(8), policy if policy is not None else bytes(8)]
        body = b"".join(
            struct.pack("<II", ids[rid], len(p)) + p
            for (rid, _, _), p in zip(descriptors, payloads)
        )
        nav_off = 96 + len(body)
        mods = b"mh.dll\0".ljust(28, b"\0") + struct.pack("<III", 1, 0x10000, int(own_module))
        # REGION points into a carried, non-native block; REBASE has an in-image RVA.
        ents = b"".join(
            struct.pack("<HBBIII", b, k, 0, off, ids[descriptors[0][0]] if k == 1 else 0, 0)
            for b, k, off in entries
        )
        h = 2166136261
        for c in mods + ents:
            h = ((h ^ c) * 16777619) & 0xFFFFFFFF
        trailer = (
            struct.pack("<IHHIIIIII", 0x5846484D, 1, 1, len(entries), h, 0, 0, 0, 0) + mods + ents
        )
        struct.pack_into(
            "<IIII", hdr, 8, 2, _scene_schema(descriptors, ids), len(descriptors), len(body)
        )
        struct.pack_into("<III", hdr, 84, nav_off, len(nav), len(trailer))
        return bytes(hdr) + body + nav + trailer

    blob3 = mk_blob([(0, 3, 0), (0, 3, 4), (1, 3, 0), (2, 2, 4)])
    out3, dropped3, kept3 = clean_scene_fixups(blob3, blocks=blocks3)
    check("clean_scene_fixups: unknown SAVE/HASH pointers survive", (dropped3, kept3) == (0, 4))
    t3 = struct.unpack_from("<III", out3, 84)
    tr = out3[t3[0] + t3[1] :]
    chk = 2166136261
    for c in tr[32:]:
        chk = ((chk ^ c) * 16777619) & 0xFFFFFFFF
    check(
        "clean_scene_fixups: count, header length and FNV checksum remain consistent",
        struct.unpack_from("<I", tr, 8)[0] == 4
        and t3[2] == len(tr) == 32 + 40 + 4 * 16
        and struct.unpack_from("<I", tr, 12)[0] == chk,
    )
    overflow_tail = b"MHOV" + bytes(range(1, 60))
    for entries in ([(1, 1, 0)], [(0, 3, 0), (1, 1, 0)]):
        original = mk_blob(entries) + overflow_tail
        cleaned, dropped, kept = clean_scene_fixups(original, blocks=blocks3)
        nav_off, nav_len, fix_len = struct.unpack_from("<III", cleaned, 84)
        fix_off = nav_off + nav_len
        fix = cleaned[fix_off : fix_off + fix_len]
        checksum = 2166136261
        for value in fix[32:]:
            checksum = ((checksum ^ value) * 16777619) & 0xFFFFFFFF
        check(
            "clean_scene_fixups: raised records survive unchanged after trailer validation",
            dropped == 0
            and kept == len(entries)
            and cleaned[96:fix_off] == original[96:fix_off]
            and cleaned[fix_off + fix_len :] == overflow_tail
            and struct.unpack_from("<I", fix, 12)[0] == checksum,
        )
    try:
        clean_scene_fixups(blob3, blocks=blocks3[:2])
        schema_refused = False
    except Refusal:
        schema_refused = True
    check(
        "clean_scene_fixups: non-scene bytes untouched and wrong schema refused",
        clean_scene_fixups(b"not a scene", blocks=blocks3) == (b"not a scene", 0, 0)
        and schema_refused,
    )
    from mp_analyze import STORAGE_POLICY_MAGIC, STORAGE_POLICY_SCHEMA

    policy = struct.pack(
        "<8I", STORAGE_POLICY_MAGIC, STORAGE_POLICY_SCHEMA, 8, 500, 500, 128, 128, 128032
    ) + bytes(128000)
    policy_blocks = blocks3[:2] + [("RID_STORAGE_POLICY", 32, "c")]
    # Native blocks cannot be fixup holders. Both real pointers are in ordinary blocks.
    policy_blob = mk_blob(
        [(0, 1, 0), (1, 2, 4)], own_module=True, policy=policy, descriptors=policy_blocks
    )
    check(
        "clean_scene_fixups: native policy extent retains valid pointers byte-for-byte",
        clean_scene_fixups(policy_blob, blocks=policy_blocks) == (policy_blob, 0, 2),
    )
    bad_policy = bytearray(policy)
    struct.pack_into("<I", bad_policy, 28, 32)
    try:
        clean_scene_fixups(
            mk_blob([], policy=bad_policy, descriptors=policy_blocks), blocks=policy_blocks
        )
        malformed_policy_refused = False
    except Refusal:
        malformed_policy_refused = True
    check("clean_scene_fixups: malformed native policy framing refuses", malformed_policy_refused)
    tasks = bytearray(17376)
    struct.pack_into("<10I", tasks, 0, 0x31524F51, 1, 2, 5, 8, 8, 9, 4, 7, len(tasks))
    struct.pack_into("<I", tasks, 72, 3)
    fx = bytearray(2856)
    struct.pack_into("<I", fx, 2832, 0x79000008)
    anim = bytearray(12)
    struct.pack_into("<I", anim, 8, 0x79000008)
    scalar_blocks = [
        ("RID_STRAT_FX_ANIMS", len(fx), "fx"),
        ("RID_ANIM", len(anim), "anim"),
        ("RID_ORDER_TASKS", 96, "tasks"),
        ("RID_WINDOWWIDTH", 4, "frame_width"),
        ("RID_WINDOWHEIGHT", 4, "frame_height"),
    ]
    frame_payloads = [struct.pack("<I", 1920), struct.pack("<I", 1440)]
    scalar_payloads = [fx, anim, tasks] + frame_payloads
    scalar_blob = mk_blob(
        [
            (0, 1, 2832),
            (0, 2, 2832),
            (0, 3, 2832),
            (1, 1, 8),
            (1, 2, 8),
            (1, 3, 8),
            (3, 1, 0),
            (4, 2, 0),
        ],
        own_module=True,
        payloads=scalar_payloads,
        descriptors=scalar_blocks,
    )
    scalar_clean, dropped, kept = clean_scene_fixups(scalar_blob, blocks=scalar_blocks)
    scalar_nav = struct.unpack_from("<I", scalar_blob, 84)[0]
    clean_nav = struct.unpack_from("<I", scalar_clean, 84)[0]
    check(
        "clean_scene_fixups: FX/Anim kinds removed with dynamic QORD; genuine pointers kept",
        (dropped, kept) == (6, 2) and scalar_blob[96:scalar_nav] == scalar_clean[96:clean_nav],
    )
    captured_size = scene_video_resolution(scalar_clean, scalar_blocks)
    with tempfile.TemporaryDirectory(prefix="scene_video_") as video_tmp:
        fragment = video_fragment(captured_size, video_tmp)
        check(
            "scene video: dynamic QORD/scalar cleanup preserves exact captured frame dimensions",
            captured_size == "1920x1440"
            and open(fragment).read() == "[video]\nresolution=1920x1440\n",
        )
    malformed_tasks = bytearray(tasks)
    struct.pack_into("<I", malformed_tasks, 36, 96)
    try:
        clean_scene_fixups(
            mk_blob(
                [], payloads=[fx, anim, malformed_tasks] + frame_payloads, descriptors=scalar_blocks
            ),
            blocks=scalar_blocks,
        )
        malformed_tasks_refused = False
    except Refusal:
        malformed_tasks_refused = True
    check("clean_scene_fixups: malformed dynamic QORD framing refuses", malformed_tasks_refused)
    print("replay_match_segment selftest: %s" % ("PASS" if not fails else "FAIL (%d)" % len(fails)))
    return 1 if fails else 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--help" in argv or "-h" in argv:
        return _main(argv, None, {})
    with tmp_runs.Run("replay-match", adjudicator=True) as owner:
        root = str(owner.path / "scratch")
        result = {"schema": "replay-result-v1", "verdict": "INCOMPLETE", "reasons": []}
        try:
            code = _main(argv, root, result)
        except Refusal as exc:
            print("replay_match_segment: REFUSED -- " + str(exc))
            code = 2
            result.update(verdict="REFUSED", reasons=[str(exc)])
        if "--selftest" not in argv:
            destination = result.pop("_out", "") or os.path.join(root, "result.json")
            if code == 2 and result["verdict"] == "INCOMPLETE":
                result.update(verdict="REFUSED", reasons=["request refused; see runner output"])
            replay_contract.write_json(destination, result)
            owner.register(destination, role="evidence")
            print("  structured result: " + destination)
        owner.finish("PASS" if code == 0 else result["verdict"])
        return code


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:] or "--compare" in sys.argv[1:]:
        raise SystemExit(main())
    import hostlock

    raise SystemExit(hostlock.run_rig_tool(main, "replay_match_segment"))
