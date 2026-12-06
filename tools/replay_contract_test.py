"""Focused FULL-only replay consumers. Invoke separately; not default --selftest.

No game, rig, build, network or production file is needed. Windows-only cases
exercise the real private-file admission handles, not a mocked filesystem.
"""

import json
import os
import shutil
import struct
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import check_report_replay
import mh_order_stream
import replay_contract as contract
import replay_match_segment as replay
import ui_test


@contextmanager
def ini_settings(**values):
    previous = {key: getattr(ui_test, key) for key in values}
    try:
        for key, value in values.items():
            setattr(ui_test, key, value)
        yield
    finally:
        for key, value in previous.items():
            setattr(ui_test, key, value)


def terminal(n, clock, **overrides):
    fields = dict(
        v=1,
        reason="stop_step",
        expected=n,
        entered=n,
        completed=n,
        HASH=n,
        ENTRY=n,
        clocks=n,
        hash_clock=clock,
        boundary="present",
    )
    fields.update(overrides)
    return "; REPLAY TERMINAL " + " ".join(f"{key}={value}" for key, value in fields.items()) + "\n"


def phase(n):
    return f"; order replay v2: HASH={n} ENTRY={n} missed=0 ai_off=0 suppress_enqueue=0\n"


class ReplayCoverage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="replay_contract_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = self.root / "clock.bin"
        self.clock.write_bytes(struct.pack("<6d", *[step * 0.02 for step in range(1, 7)]))
        self.track = contract.clocks(self.clock)
        self.checkpoints = {step: (None, None, f"{step:016X}") for step in (1, 4)}

    def rows(self, n=6, *, omit=(), wrong_clock=None):
        return "".join(
            f"{step} {self.track.bits(step - 1) if step != wrong_clock else '0000000000000000'} 0000000000000001 {step:016X}\n"
            for step in range(1, n + 1)
            if step not in omit
        )

    def text(self, n=6, **kw):
        return self.rows(n, **kw) + phase(n) + terminal(n, self.track.bits(n - 1))

    def assess(self, text, expected=6, **kw):
        names = contract.SHIPPING + ("mh.focus.exe", "mh_harness.dll")
        lane = self.root / "lane"
        admission = {
            "schema": "replay-admission-receipt-v1",
            "runtime_checked": True,
            "lane": str(lane),
            "absent": ["libmh.dll"],
            "runtime_modules": [str(lane / name) for name in names if name != "mh_net.dll"],
            "files": {
                name: {"sha256": "0" * 64, "identity": {"kind": "file", "nlink": 1}}
                for name in names
            },
        }
        return contract.assess(
            text, self.clock, self.checkpoints, expected, 6, admission=admission, **kw
        )

    def test_full_extends_beyond_last_sparse_checkpoint(self):
        result = self.assess(self.text())
        self.assertEqual(result["verdict"], "IDENTICAL")
        self.assertEqual(result["clock_compared"], 6)
        self.assertEqual(result["compared_checkpoints"], [1, 4])
        self.assertTrue(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_matching_checkpoints_do_not_cover_short_tail(self):
        result = self.assess(self.text(4))
        self.assertEqual(result["verdict"], "INCOMPLETE")
        self.assertEqual(result["missing_steps"], [5, 6])
        self.assertFalse(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_explicit_calibration_is_not_full(self):
        result = self.assess(self.text(4), expected=4)
        self.assertEqual(result["verdict"], "PREFIX_IDENTICAL")
        self.assertFalse(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_keyframe_tail_never_becomes_full(self):
        result = self.assess(self.text(), full_scope=False)
        self.assertEqual(result["scope"], "PREFIX")
        self.assertFalse(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_missing_internal_step_is_not_empty(self):
        result = self.assess(self.text(omit=(3,)))
        self.assertEqual(result["missing_steps"], [3])
        self.assertEqual(result["verdict"], "INCOMPLETE")

    def test_every_actual_clock_is_compared(self):
        result = self.assess(self.text(wrong_clock=5))
        self.assertEqual(result["first_clock_mismatch"], 5)
        self.assertEqual(result["verdict"], "DIVERGED")

    def test_state_mismatch_preserves_first_checkpoint(self):
        text = self.text().replace("0000000000000004\n", "FFFFFFFFFFFFFFFF\n", 1)
        result = self.assess(text)
        self.assertEqual(result["first_state_mismatch"], 4)
        self.assertEqual(result["verdict"], "DIVERGED")

    def test_duplicate_and_malformed_actual_rows_refuse(self):
        for suffix in (self.rows(1), "6 BAD\n"):
            with self.subTest(suffix=suffix), self.assertRaises(contract.Refusal):
                self.assess(self.text() + suffix)

    def test_phase_summary_is_not_final_body(self):
        result = self.assess(self.rows() + phase(6))
        self.assertEqual(result["verdict"], "INCOMPLETE")
        self.assertIsNone(result["terminal_body"])

    def test_terminal_failures_cannot_certify_full(self):
        for extra in (
            "",
            terminal(6, self.track.bits(5), completed=5),
            terminal(6, "0000000000000000"),
            terminal(6, self.track.bits(5)).rstrip("\n"),
            terminal(6, self.track.bits(5)) * 2,
            terminal(6, self.track.bits(5), reason="gameover"),
        ):
            with self.subTest(extra=extra):
                result = self.assess(self.rows() + phase(6) + extra)
                self.assertEqual(result["verdict"], "INCOMPLETE")
                self.assertFalse(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_consumer_rejects_missing_admission(self):
        result = self.assess(self.text())
        result.pop("admission")
        self.assertFalse(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_consumer_rejects_missing_runtime_census(self):
        result = self.assess(self.text())
        result["admission"].pop("runtime_checked")
        self.assertFalse(check_report_replay.verdict(result, 6, [1, 4])[0])

    def test_child_failure_outranks_successful_receipt(self):
        result = self.assess(self.text(), child_returncode=1)
        self.assertEqual(result["verdict"], "INCOMPLETE")
        self.assertFalse(check_report_replay.verdict(result, 6, [1, 4], returncode=1)[0])

    def test_assessor_cannot_succeed_without_runtime_admission(self):
        result = contract.assess(self.text(), self.clock, self.checkpoints, 6, 6)
        self.assertEqual(result["verdict"], "INCOMPLETE")
        self.assertIn("missing actual deployed-input admission receipt", result["reasons"])

    def test_original_checkpoint_beyond_source_clock_refuses(self):
        with self.assertRaises(contract.Refusal):
            contract.assess(self.text(), self.clock, {7: (None, None, "0" * 16)}, 6, 6)

    def test_all_available_reference_columns_are_compared(self):
        reference = {4: (self.track.bits(3), "FFFFFFFFFFFFFFFF", "0000000000000004")}
        result = contract.assess(self.text(), self.clock, reference, 6, 6)
        self.assertEqual(result["verdict"], "DIVERGED")
        self.assertEqual(result["first_reference_mismatch"], {"step": 4, "column": "combined"})

    def test_unterminated_trailing_failure_is_not_ignored(self):
        result = self.assess(self.text() + "; order replay v2 FAILED:")
        self.assertEqual(result["verdict"], "INCOMPLETE")

    def test_invalid_clocks_refuse_before_native(self):
        for values in (
            [0.02, float("nan")],
            [0.02, float("inf")],
            [-0.02],
            [0.02, 0.01],
            [0.02, 0.02],
        ):
            self.clock.write_bytes(struct.pack("<%dd" % len(values), *values))
            with self.subTest(values=values), self.assertRaises(contract.Refusal):
                contract.clocks(self.clock)
        for raw in (b"", b"\0" * 7):
            self.clock.write_bytes(raw)
            with self.assertRaises(contract.Refusal):
                contract.clocks(self.clock)

    def test_clock_reset_outside_selected_segment_is_not_rejected(self):
        self.clock.write_bytes(struct.pack("<3d", 0.02, 0.04, 0.02))
        self.assertEqual(contract.clocks(self.clock, steps=2).steps, 3)
        with self.assertRaises(contract.Refusal):
            contract.clocks(self.clock)

    def test_source_checkpoint_duplicates_and_junk_refuse(self):
        for text in ("1 0000000000000001\n1 0000000000000001\n", "256 BAD\n"):
            with self.subTest(text=text), self.assertRaises(contract.Refusal):
                replay.parse_hash_file(text)


class ReplayPlanning(unittest.TestCase):
    def test_current_session_kind_overrides_process_launch_role(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "recording"
            source.mkdir()
            samples = [
                mh_order_stream.Sample(1, phase, ())
                for phase in (mh_order_stream.HASH, mh_order_stream.ENTRY)
            ]
            (source / replay.SHIP["orders"]).write_bytes(mh_order_stream.encode(samples))
            (source / replay.SHIP["clock"]).write_bytes(struct.pack("<d", 0.02))
            (source / replay.SHIP["seed"]).write_bytes(b"seed")
            for mode, role, body in (
                ("client", "solo", 3),
                ("host", "solo", 3),
                ("campaign", "host", 1),
                ("tutorial", "host", 2),
                ("skirmish", "host", 2),
                ("solo", "host", 2),
            ):
                (source / "session.json").write_text(
                    json.dumps({"mode": mode, "role": role, "lockstep_step_ms": 154})
                )
                rec = replay.resolve_shipped(str(source), workdir=str(root / mode))
                with self.subTest(mode=mode):
                    self.assertEqual(replay.auto_session_mode(rec), body)
            with self.assertRaises(contract.Refusal):
                replay.auto_session_mode({"session_kind": "tactical", "role": "solo"})

    def test_quantum_through_actual_ini_composer(self):
        for quantum in (10, 20):
            extra = contract.net_plan({"sim_step_ms": quantum}, 3, "sp_sim_step_ms=20", "")
            with (
                self.subTest(quantum=quantum),
                ini_settings(
                    EXTRA_NET=extra,
                    HARNESS_EXTRA="replay_session_mode=3;replay_terminal=1",
                    HEADLESS=True,
                ),
            ):
                text = ui_test.make_ini(
                    "walk.txt", 400000, harness_steps=6, ident={"lane": 77, "port": 6377}
                )
                self.assertEqual(ui_test.ini_effective(text, "net", "sim_step_ms"), str(quantum))
                self.assertEqual(ui_test.ini_effective(text, "net", "sp_sim_step_ms"), str(quantum))
                self.assertEqual(ui_test.ini_effective(text, "harness", "replay_terminal"), "1")

    def test_explicit_overrides_casefold_and_last_value_win(self):
        extra = contract.net_plan(
            {"sim_step_ms": 20},
            3,
            "sp_sim_step_ms=20;turret_clip_fix=0",
            "SIM_STEP_MS=10;sim_step_ms=20;SP_SIM_STEP_MS=10",
        )
        with ini_settings(EXTRA_NET=extra, HEADLESS=True):
            text = ui_test.make_ini("walk.txt", 1000, ident={"lane": 77})
        self.assertEqual(ui_test.ini_effective(text, "net", "sim_step_ms"), "20")
        self.assertEqual(ui_test.ini_effective(text, "net", "sp_sim_step_ms"), "10")
        self.assertEqual(ui_test.ini_effective(text, "net", "turret_clip_fix"), "0")

    def test_invalid_quantum_and_pairs_refuse(self):
        for value in (None, True, "20", 4, 201, 20.0):
            with self.subTest(value=value), self.assertRaises(contract.Refusal):
                contract.net_plan({"sim_step_ms": value}, 3, "", "")
        for extra in (
            "sim_step_ms=10.5",
            "sp_sim_step_ms=0",
            "missingequals",
            "sim_step_ms=20\nx=1",
        ):
            with self.subTest(extra=extra), self.assertRaises(contract.Refusal):
                contract.net_plan({"sim_step_ms": 20}, 3, "", extra)

    def test_disjoint_workspace_inputs_and_malformed_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            pairs = [
                mh_order_stream.Sample(1, phase, ())
                for phase in (mh_order_stream.HASH, mh_order_stream.ENTRY)
            ]
            (source / replay.SHIP["orders"]).write_bytes(mh_order_stream.encode(pairs))
            (source / replay.SHIP["clock"]).write_bytes(struct.pack("<d", 0.02))
            (source / replay.SHIP["seed"]).write_bytes(b"seed")
            roots = [root / "owner_a", root / "owner_b"]
            resolved = [replay.resolve_shipped(str(source), workdir=str(owner)) for owner in roots]
            self.assertNotEqual(resolved[0]["files"]["clock"], resolved[1]["files"]["clock"])
            (Path(resolved[0]["files"]["clock"])).write_bytes(b"changed")
            self.assertEqual(
                Path(resolved[1]["files"]["clock"]).read_bytes(), struct.pack("<d", 0.02)
            )
            for text in ("[]", "true", "{broken"):
                (source / "session.json").write_text(text)
                with self.subTest(text=text), self.assertRaises(contract.Refusal):
                    contract.session_json(source)

    def test_package_selects_named_modules_not_arbitrary_siblings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in contract.SHIPPING + ("mh_harness.dll", "libmh.dll", "unknown.dll"):
                (root / name).write_bytes(name.encode())
            selected = contract.package_files(root / "mh.dll", config=1)
            self.assertEqual(set(selected), set(contract.SHIPPING) | {"mh_harness.dll"})
            explicit = root / "private_harness.bin"
            explicit.write_bytes(b"instrument")
            self.assertEqual(
                contract.package_files(root / "mh.dll", explicit)["mh_harness.dll"], explicit
            )
            renamed = root / "chosen_core.bin"
            renamed.write_bytes(b"different selected core")
            self.assertEqual(contract.package_files(renamed)["mh.dll"], renamed)
            (root / "msvfw32.dll").unlink()
            with self.assertRaises(contract.Refusal):
                contract.package_files(root / "mh.dll")

    def test_finite_short_calibration_projection(self):
        self.assertEqual(contract.projected_budget(8000, 2000, 8, margin=1.5, fixed_s=10), 58)
        for elapsed in (0, float("nan"), float("inf")):
            with self.assertRaises(contract.Refusal):
                contract.projected_budget(8000, 2000, elapsed)


@unittest.skipUnless(os.name == "nt", "real Windows immutable-file admission")
class ReplayAdmission(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="replay_admit_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lane = self.root / "lane"
        self.lane.mkdir()
        self.sources = self.root / "sources"
        self.sources.mkdir()
        self.ident = {"lane": 77, "port": 6377, "headless": True}
        (self.lane / "lane.json").write_text(json.dumps(self.ident))
        (self.lane / "mh_net.ini").write_text(
            "[harness]\nenable=1\nreplay_terminal=1\n[net]\nsim_step_ms=20\n"
        )
        self.source_map = {}
        names = contract.SHIPPING + (
            "mh.focus.exe",
            "mh_harness.dll",
            "save/carrier.sav",
            "mh_orders.bin",
            "mh_clock.bin",
            "mh_harness_seed.bin",
            "mh_world_in.bin",
            "replay_walk.txt",
        )
        for name in names:
            source = self.sources / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(("original:" + name).encode())
            target = self.lane / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            self.source_map[name] = source
        self.receipt = self.root / "receipt.json"
        self.manifest_path = self.root / "admission.json"
        self.manifest = contract.admission_manifest(
            self.lane,
            self.source_map,
            ident=self.ident,
            effective={"harness": {"replay_terminal": "1"}, "net": {"sim_step_ms": "20"}},
            receipt=self.receipt,
            forbidden_roots=[self.root / "canonical"],
        )
        self.manifest["capture"] = ["mh_net.ini", "lane.json"]
        contract.write_json(self.manifest_path, self.manifest)

    def admit(self):
        return contract.Admission(
            self.lane,
            self.manifest_path,
            read_identity=ui_test.make_lane.read_identity,
            ini_effective=ui_test.ini_effective,
        )

    def test_real_receipt_requires_complete_runtime_module_paths(self):
        guard = self.admit()
        paths = [
            str(self.lane / name)
            for name in contract.SHIPPING + ("mh.focus.exe", "mh_harness.dll")
            if name != "mh_net.dll"
        ]
        try:
            guard.verify_modules(paths)
            self.assertTrue(json.loads(self.receipt.read_text())["runtime_checked"])
            guard.verify_modules(
                [
                    str(self.lane / "mh_net.dll") if Path(path).name == "mh_net_udp.dll" else path
                    for path in paths
                ]
            )
            for directory in ("System32", "SysWOW64"):
                codec = str(Path(os.environ["WINDIR"]) / directory / "msvfw32.dll")
                guard.verify_modules(paths + [codec])
                with self.subTest(directory=directory), self.assertRaises(contract.Refusal):
                    guard.verify_modules(
                        [path for path in paths if Path(path).name != "msvfw32.dll"] + [codec]
                    )
            bad = [
                [],
                paths + [str(self.root / "elsewhere" / "libmh.dll")],
                [str(self.root / "elsewhere" / "mh.dll")] + paths[1:],
                [str(self.lane / "mh.dll")],
                [path for path in paths if Path(path).name != "mh_net_udp.dll"],
                paths + [str(self.lane / "mh_net.dll")],
                paths + [str(self.root / "elsewhere" / "mh_net.dll")],
            ]
            for observed in bad:
                with self.subTest(observed=observed), self.assertRaises(contract.Refusal):
                    guard.verify_modules(observed)
                self.assertFalse(json.loads(self.receipt.read_text())["runtime_checked"])
        finally:
            guard.close()

    def test_actual_deployment_receipt_and_pins(self):
        guard = self.admit()
        try:
            receipt = json.loads(self.receipt.read_text())
            self.assertEqual(
                receipt["files"]["mh.focus.exe"]["sha256"],
                contract.digest(self.source_map["mh.focus.exe"]),
            )
            with self.assertRaises(OSError):
                (self.lane / "mh.dll").write_bytes(b"mutation")
        finally:
            guard.close()
        (self.lane / "mh.dll").write_bytes(b"after rundown")

    def test_wrong_actual_binary_harness_shim_save_and_inputs(self):
        for name in self.source_map:
            target = self.lane / name
            original = target.read_bytes()
            target.write_bytes(b"wrong")
            with self.subTest(name=name), self.assertRaises(contract.Refusal):
                self.admit()
            self.assertEqual(target.read_bytes(), b"wrong")
            target.write_bytes(original)

    def test_libmh_file_and_incompatible_admission_refuse(self):
        (self.lane / "libmh.dll").write_bytes(b"stale spine")
        with self.assertRaises(contract.Refusal):
            self.admit()
        for line in ("[modules] libmh: BOUND", "[modules] libmh: ABI MISMATCH"):
            why = contract.runtime_refusal(
                "[modules] mh_harness: BOUND\n" + line,
                "mh replay harness armed:\nconfiguration (1)",
                1,
                False,
            )
            self.assertIsNotNone(why)
        self.assertIsNone(
            contract.runtime_refusal(
                "[modules] mh_harness: BOUND\n[modules] libmh: NOT BOUND -- LoadLibrary failed error 126",
                "mh replay harness armed:\nconfiguration (1)",
                1,
                False,
            )
        )

    def test_canonical_wrong_lane_and_effective_quantum_refuse(self):
        with self.assertRaises(contract.Refusal):
            contract.admission_lane(self.lane, self.manifest, forbidden_roots=(self.root,))
        with self.assertRaises(contract.Refusal):
            contract.admission_lane(self.root / "different", self.manifest)
        (self.lane / "mh_net.ini").write_text(
            "[harness]\nreplay_terminal=1\n[net]\nsim_step_ms=10\n"
        )
        with self.assertRaises(contract.Refusal):
            self.admit()

    def test_malformed_manifest_refuses(self):
        for value in ([], {}, dict(self.manifest, files=[]), dict(self.manifest, effective=[])):
            contract.write_json(self.manifest_path, value)
            with self.subTest(value=value), self.assertRaises(contract.Refusal):
                self.admit()


class ModuleCensusPolicy(unittest.TestCase):
    def test_required_paths_unknown_os_modules_and_forbidden_spine(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lane = root / "lane"
            names = set(contract.SHIPPING + ("mh.focus.exe", "mh_harness.dll"))
            loaded = names - {"mh_net.dll"}
            paths = [str(lane / name) for name in sorted(loaded)]
            good = paths + [str(root / "Windows" / "kernel32.dll")]
            guarded = contract.validate_module_paths(
                lane, good, admitted=names, forbidden=["libmh.dll"]
            )
            self.assertEqual(set(guarded), loaded)
            system_proxy = str(root / "Windows" / "SysWOW64" / "msvfw32.dll")
            self.assertEqual(
                set(
                    contract.validate_module_paths(
                        lane,
                        paths + [system_proxy],
                        admitted=names,
                        forbidden=["libmh.dll"],
                        auxiliary=[system_proxy],
                    )
                ),
                loaded,
            )
            with self.assertRaises(contract.Refusal):
                contract.validate_module_paths(
                    lane, paths + [system_proxy], admitted=names, forbidden=["libmh.dll"]
                )
            bad = [
                [],
                None,
                "not an array",
                paths[:-1],
                paths + [str(lane / "mh_net.dll")],
                [path for path in paths if Path(path).name != "mh_net_udp.dll"],
                paths + [str(root / "other" / "libmh.dll")],
                [str(root / "other" / Path(paths[0]).name)] + paths[1:],
                paths + [paths[0]],
                paths + [123],
                ["relative.dll"] + paths[1:],
            ]
            for observed in bad:
                with self.subTest(observed=observed), self.assertRaises(contract.Refusal):
                    contract.validate_module_paths(
                        lane, observed, admitted=names, forbidden=["libmh.dll"]
                    )


class HarnessNativeStop(unittest.TestCase):
    def native_state(self, *, alive=False, code=0, steps=5000, handles=None):
        return ini_settings(
            _RUN_PID={"run": 42},
            _EXIT_HANDLE={42: 7} if handles is None else handles,
            ADMISSION_MANIFEST="",
            _process_still_running=lambda *args, **kwargs: alive,
            peer_exit_code=lambda pid: code,
            peer_harness_steps=lambda *args: (steps, True),
        )

    def test_last_hash_does_not_complete_a_still_running_body(self):
        with self.native_state(alive=True):
            self.assertIsNone(ui_test.harness_native_exit_status("run", 5000))
        with self.native_state():
            self.assertEqual(
                ui_test.harness_native_exit_status("run", 5000),
                "HARNESS-DONE(5000 steps; native exit0)",
            )

    def test_abnormal_short_extra_and_unobservable_exit_cannot_pass(self):
        for code in (1, 259, 0xC0000005, None):
            with self.subTest(code=code), self.native_state(code=code):
                self.assertFalse(
                    ui_test.harness_native_exit_status("run", 5000).startswith("HARNESS-DONE")
                )
        for steps in (4999, 5001):
            with self.subTest(steps=steps), self.native_state(steps=steps):
                self.assertIn("INCOMPLETE", ui_test.harness_native_exit_status("run", 5000))
        with self.native_state(handles={}):
            self.assertIn("UNAVAILABLE", ui_test.harness_native_exit_status("run", 5000))

    def test_unproven_admission_cannot_pass_after_native_exit(self):
        def refused(run):
            raise ui_test.AdmissionRefusal("no live census")

        with self.native_state(), ini_settings(strict_admission_ready=refused):
            self.assertEqual(
                ui_test.harness_native_exit_status("run", 5000), "HARNESS-ADMISSION-REFUSED"
            )

    def test_cleanup_releases_pins_without_terminating_an_exited_process(self):
        closed = []

        class Job:
            def process_terminate(self, pid):
                raise AssertionError("native exit cause would be overwritten")

            def wait_gone(self, pid, timeout):
                return True

        class Admission:
            def close(self):
                closed.append(True)

        with (
            self.native_state(),
            ini_settings(_LOCAL_PIDS=[42], _ADMISSION_PINS={42: Admission()}, win_job=Job()),
        ):
            ui_test.local_kill()
            self.assertEqual(ui_test._LOCAL_PIDS, [])
            self.assertEqual(ui_test._ADMISSION_PINS, {})
        self.assertEqual(closed, [True])


if __name__ == "__main__":
    unittest.main()
