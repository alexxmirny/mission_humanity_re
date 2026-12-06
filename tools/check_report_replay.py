#!/usr/bin/env python3
"""check_report_replay.py -- tooling:TL-REPORT-REPLAY-FIDELITY: a player report replays faithfully FROM THE REPORT ONLY.

The row rep_fidelity records a campaign session the way a player's mh.dll does (order + clock record, step-1 seed, scene dump, state
checkpoints every 256 steps). This checker takes that recording and replays it with tools/replay_match_segment.py over SEVERAL DIFFERENT
CARRIER SAVES -- the save the replay lane loads only to get the game into a session; the scene dump is meant to overwrite all of it -- and
requires every field checkpoint hash to be identical on every carrier. A carrier-dependent replay is RED: the report would then only
replay over the one save its recorder happened to have loaded.

  check_report_replay.py [--carriers NAME,NAME,...] [--dll PATH] <run-dir>
  check_report_replay.py --selftest

<run-dir> is the process (menu) run directory of the row; the recorded session is the first sibling folder at/after it that holds
mh_rec_seed. `--carriers` names saves under tools/uiscripts/saves/ ("" = the replay tool's default vehicle, the recording's own planet).
The first carrier is the row's own save (6-taalor-6-c), the others are other maps / planets.
"""

import argparse
import json
import os
import subprocess
import sys

import replay_contract
import tmp_runs
from replay_match_segment import parse_hash_file

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SAVES = os.path.join(HERE, "uiscripts", "saves")
DEFAULT_CARRIERS = ["", "5-kofu-c", "7-abigan-5", "ayy30"]


def session_dir(run_dir):
    run_dir = os.path.normpath(run_dir)
    logs = os.path.dirname(run_dir)
    names = sorted(n for n in os.listdir(logs) if os.path.isdir(os.path.join(logs, n)))
    for n in [n for n in names if n >= os.path.basename(run_dir)]:
        d = os.path.join(logs, n)
        if any(
            os.path.isfile(os.path.join(d, f)) for f in ("mh_rec_seed.bin", "mh_rec_seed.bin.gz")
        ):
            return d
    return None


def verdict(result, want_steps, checkpoint_steps, returncode=0):
    """Structured FULL consumer: stdout cannot manufacture successful coverage."""
    if returncode:
        return False, "replay child exited %d" % returncode
    why = replay_contract.full_result_refusal(result, want_steps, checkpoint_steps)
    return why is None, why or "FULL: every captured clock, checkpoint and final body agrees"


def run(run_dir, carriers, dll="", harness_dll=""):
    import replay_match_segment as replay

    sess = session_dir(run_dir)
    if not sess:
        print("check_report_replay: FAIL -- no recorded session")
        return 1
    with tmp_runs.Run("check-report-replay", adjudicator=True) as owner:
        root = str(owner.path / "scratch")
        rec = replay.resolve(
            sess, shipped=True, workdir=replay_contract.child_dir(root, "reference")
        )
        want_steps = replay.clock_steps(rec["files"]["clock"])
        checkpoint_steps = sorted(rec["ref_steps"])
        if len(checkpoint_steps) < 2:
            raise replay_contract.Refusal(
                "carrier comparison requires at least two original checkpoints"
            )
        bad = 0
        for index, carrier in enumerate(carriers):
            work = replay_contract.child_dir(root, "carrier_%d" % index)
            result_path = os.path.join(work, "result.json")
            argv = [
                sys.executable,
                os.path.join(HERE, "replay_match_segment.py"),
                sess,
                "--shipped",
                "--raw-fixups",
                "--result",
                result_path,
            ]
            if carrier:
                path = os.path.join(SAVES, carrier + ".sav")
                if not os.path.isfile(path):
                    print("  %s FAIL -- missing carrier save" % carrier)
                    bad += 1
                    continue
                argv += ["--carrier-save", path]
            if dll:
                argv += ["--dll", dll]
            if harness_dll:
                argv += ["--harness-dll", harness_dll]
            output_path = os.path.join(work, "stdout.txt")
            with open(output_path, "x", encoding="utf-8") as output:
                process = subprocess.run(
                    argv, cwd=REPO, env=owner.child_env(), stdout=output, stderr=subprocess.STDOUT
                )
            result = None
            try:
                with open(result_path, encoding="utf-8") as stream:
                    result = json.load(stream)
            except (OSError, ValueError):
                pass
            ok, why = verdict(result, want_steps, checkpoint_steps, process.returncode)
            print("  %s %s -- %s" % (carrier or "(default)", "ok" if ok else "FAIL", why))
            bad += int(not ok)
        owner.register(root, role="evidence")
        owner.finish("PASS" if not bad else "FAIL")
    print("check_report_replay: %s" % ("PASS" if not bad else "FAIL"))
    return int(bool(bad))


def selftest():
    fails = []

    def ck(cond, what):
        if not cond:
            fails.append(what)

    terminal = {key: 6 for key in ("expected", "entered", "completed", "HASH", "ENTRY", "clocks")}
    terminal.update(v=1, reason="stop_step", boundary="present", hash_clock="0000000000000000")
    fixture_lane = os.path.abspath("checker_fixture")
    good = {
        "schema": "replay-result-v1",
        "scope": "FULL",
        "verdict": "IDENTICAL",
        "source_steps": 6,
        "expected_steps": 6,
        "replayed_steps": 6,
        "clock_compared": 6,
        "expected_checkpoints": [1, 3, 6],
        "compared_checkpoints": [1, 3, 6],
        "terminal_body": terminal,
        "child_returncode": 0,
        "reasons": [],
        "admission": {
            "schema": "replay-admission-receipt-v1",
            "runtime_checked": True,
            "lane": fixture_lane,
            "absent": ["libmh.dll"],
            "runtime_modules": [
                os.path.join(fixture_lane, name)
                for name in replay_contract.SHIPPING + ("mh.focus.exe", "mh_harness.dll")
                if name != "mh_net.dll"
            ],
            "files": {
                name: {"sha256": "0" * 64, "identity": {"kind": "file", "nlink": 1}}
                for name in replay_contract.SHIPPING + ("mh.focus.exe", "mh_harness.dll")
            },
        },
    }
    ck(verdict(good, 6, [1, 3, 6])[0], "complete structured coverage passes")
    ck(
        not verdict(dict(good, compared_checkpoints=[1, 3]), 6, [1, 3, 6])[0],
        "missing checkpoint fails",
    )
    ck(not verdict(dict(good, verdict="DIVERGED"), 6, [1, 3, 6])[0], "divergence fails")
    ck(not verdict(dict(good, verdict="REFUSED"), 6, [1, 3, 6])[0], "refusal fails")
    ck(not verdict(None, 6, [1, 3, 6])[0], "missing result fails")
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        logs = os.path.join(t, "logs")
        menu = os.path.join(logs, "2026-01-01T00-00-00Z_menu_solo")
        sess = os.path.join(logs, "2026-01-01T00-00-02Z_abc_planet6_campaign")
        later = os.path.join(logs, "2026-01-01T00-01-00Z_menu_solo")
        for d in (menu, sess, later):
            os.makedirs(d)
        ck(session_dir(menu) is None, "no seed -> no session")
        with open(os.path.join(sess, "mh_rec_seed.bin.gz"), "wb") as fh:
            fh.write(b"x")
        with open(os.path.join(sess, "mh_rec_hash.txt"), "w") as fh:
            fh.write("; c\n1 00000000000000AA\n256 00000000000000BB\n; end\n")
        ck(session_dir(menu) == sess, "the session folder after the menu dir is found")
        ck(
            session_dir(later) is None,
            "a later process's menu dir does not borrow an earlier session",
        )
        with open(os.path.join(sess, "mh_rec_hash.txt"), encoding="utf-8") as stream:
            ck(
                len(parse_hash_file(stream.read())[1]) == 2,
                "strict checkpoint parser excludes comments",
            )
    for f in fails:
        print("  FAIL: " + f)
    print("check_report_replay selftest: %s" % ("PASS" if not fails else "%d FAILED" % len(fails)))
    return 1 if fails else 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", nargs="?")
    parser.add_argument("--carriers", default=",".join(DEFAULT_CARRIERS))
    parser.add_argument("--dll", default="")
    parser.add_argument("--harness-dll", default="")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.run_dir:
        parser.error("a recorded process run directory is required")
    try:
        return run(args.run_dir, args.carriers.split(","), args.dll, args.harness_dll)
    except replay_contract.Refusal as exc:
        print("check_report_replay: REFUSED -- " + str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
