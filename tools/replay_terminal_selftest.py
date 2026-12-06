"""FULL-only consumer tests; run explicitly after integration, never from default LIGHT selftests."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import mh_order_stream as orders
import ui_test as ui

CLOCK = "3FF0000000000000"
PHASE = "; order replay v2: HASH=3 ENTRY=3 missed=0 ai_off=0 suppress_enqueue=0\n"
TERMINAL = (
    "; REPLAY TERMINAL v=1 reason=stop_step expected=3 entered=3 completed=3 "
    "HASH=3 ENTRY=3 clocks=3 hash_clock=" + CLOCK + " boundary=present\n"
)
ROWS = "".join("%d %s %s %s\n" % (n, CLOCK, "0" * 16, "0" * 16) for n in (1, 2, 3))


class ReceiptTests(unittest.TestCase):
    def test_valid_receipt_and_original_phase_are_separate(self):
        got = orders.terminal_body_receipt(TERMINAL, 3, final_clock_bits=CLOCK)
        self.assertEqual(got["completed"], 3)
        self.assertIsNotNone(orders.receipt_refusal(TERMINAL, 3))
        with self.assertRaises(orders.Error):
            orders.terminal_body_receipt(PHASE, 3)

    def test_bad_terminal_records_never_pass(self):
        for raw in (
            "",
            TERMINAL[:-1],
            TERMINAL + TERMINAL,
            TERMINAL + TERMINAL.replace("completed=3", "completed=2"),
            TERMINAL.replace("v=1", "v=2"),
            TERMINAL.replace("reason=stop_step", "reason=gameover"),
            TERMINAL.replace("expected=3", "expected=2"),
            TERMINAL.replace("entered=3", "entered=2"),
            TERMINAL.replace("completed=3", "completed=2"),
            TERMINAL.replace("ENTRY=3", "ENTRY=2"),
            TERMINAL.replace("HASH=3", "HASH=4"),
            TERMINAL.replace("clocks=3", "clocks=2"),
            TERMINAL.replace("boundary=present", "boundary=post_ai"),
            TERMINAL.replace(CLOCK, "0000000000000000"),
            "; REPLAY TERMINAL REFUSED reason=clock-mismatch\n",
        ):
            with self.subTest(raw=raw), self.assertRaises(orders.Error):
                orders.terminal_body_receipt(raw, 3, final_clock_bits=CLOCK)

    def test_cursor_waits_for_complete_return_and_rejects_later_duplicate(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mh_harness.log"
            cursor = orders.TerminalCursor(path, 3, final_clock_bits=CLOCK)
            self.assertFalse(cursor.poll())
            path.write_bytes((ROWS + PHASE + TERMINAL[:-7]).encode("ascii"))
            self.assertFalse(cursor.poll())
            self.assertEqual(cursor.last_step, 3)
            with path.open("ab") as out:
                out.write(TERMINAL[-7:].encode("ascii"))
            self.assertTrue(cursor.poll())
            with path.open("ab") as out:
                out.write(TERMINAL.encode("ascii"))
            with self.assertRaises(orders.Error):
                cursor.require_complete()

    def test_final_partial_failure_or_extra_row_refuses(self):
        for tail in ("; order replay v2 FAILED:", "4 " + CLOCK):
            with self.subTest(tail=tail), TemporaryDirectory() as tmp:
                path = Path(tmp) / "mh_harness.log"
                path.write_text(ROWS + PHASE + TERMINAL + tail, encoding="ascii")
                cursor = orders.TerminalCursor(path, 3, final_clock_bits=CLOCK)
                with self.assertRaises(orders.Error):
                    cursor.require_complete()

    def test_log_replacement_cannot_continue_a_previous_identity(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mh_harness.log"
            path.write_text(ROWS + PHASE + TERMINAL, encoding="ascii")
            cursor = orders.TerminalCursor(path, 3, final_clock_bits=CLOCK)
            self.assertTrue(cursor.poll())
            path.rename(Path(tmp) / "original.log")
            path.write_text(ROWS + PHASE + TERMINAL, encoding="ascii")
            with self.assertRaises(orders.Error):
                cursor.poll()

    def test_claimed_counts_cannot_replace_actual_hash_rows(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mh_harness.log"
            path.write_text(PHASE + TERMINAL, encoding="ascii")
            cursor = orders.TerminalCursor(path, 3, final_clock_bits=CLOCK)
            self.assertFalse(cursor.poll())
            with self.assertRaises(orders.Error):
                cursor.require_complete()

    def test_cursor_detects_shortened_axis_and_truncation(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mh_harness.log"
            path.write_text(ROWS, encoding="ascii")
            cursor = orders.TerminalCursor(path, 3)
            self.assertFalse(cursor.poll())
            path.write_bytes(b"")
            with self.assertRaises(orders.Error):
                cursor.poll()
            path.write_text(ROWS.splitlines(keepends=True)[1] + PHASE + TERMINAL, encoding="ascii")
            with self.assertRaises(orders.Error):
                orders.TerminalCursor(path, 3).poll()


class WaiterTests(unittest.TestCase):
    def _args(self):
        return SimpleNamespace(
            steps=3, replay_terminal_clock=CLOCK, launch_timeout=10, stall_timeout=10
        )

    def test_waiter_does_not_release_on_complete_entry_and_checks_exit_after_receipt(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mh_harness.log"
            path.write_bytes((ROWS + PHASE).encode("ascii"))
            ticks, sleeps, ended = [0.0], [], [False]

            def sleep(seconds):
                sleeps.append(seconds)
                ticks[0] += seconds
                with path.open("ab") as out:
                    out.write(TERMINAL.encode("ascii"))
                ended[0] = True

            with (
                patch.dict(ui._RUN_PID, {tmp: 123}, clear=True),
                patch.dict(ui._EXIT_HANDLE, {123: 456}, clear=True),
                patch.object(ui, "harness_bind_refusal", return_value=None),
                patch.object(
                    ui, "_process_still_running", side_effect=lambda *a, **k: not ended[0]
                ),
                patch.object(ui, "peer_exit_code", side_effect=lambda *a: 0 if ended[0] else 259),
                patch.object(ui, "peer_liveness", return_value=(True, [])),
                patch.object(ui.time, "monotonic", side_effect=lambda: ticks[0]),
                patch.object(ui.time, "sleep", side_effect=sleep),
            ):
                status = ui.wait_replay_terminal(self._args(), tmp, 5)
            self.assertTrue(status.startswith("HARNESS-DONE"))
            self.assertEqual(sleeps, [1])

    def test_valid_receipt_waits_for_clean_exit_and_cannot_hide_late_crash(self):
        for final_code in (0, 0xC0000409):
            with self.subTest(final_code=final_code), TemporaryDirectory() as tmp:
                (Path(tmp) / "mh_harness.log").write_text(ROWS + PHASE + TERMINAL, encoding="ascii")
                ticks, sleeps, ended = [0.0], [], [False]

                def sleep(seconds):
                    sleeps.append(seconds)
                    ticks[0] += seconds
                    ended[0] = True

                with (
                    patch.dict(ui._RUN_PID, {tmp: 123}, clear=True),
                    patch.dict(ui._EXIT_HANDLE, {123: 456}, clear=True),
                    patch.object(ui, "harness_bind_refusal", return_value=None),
                    patch.object(
                        ui, "_process_still_running", side_effect=lambda *a, **k: not ended[0]
                    ),
                    patch.object(
                        ui, "peer_exit_code", side_effect=lambda *a: final_code if ended[0] else 259
                    ),
                    patch.object(ui, "peer_liveness", return_value=(True, [])),
                    patch.object(ui.time, "monotonic", side_effect=lambda: ticks[0]),
                    patch.object(ui.time, "sleep", side_effect=sleep),
                ):
                    status = ui.wait_replay_terminal(self._args(), tmp, 5)
                self.assertEqual(sleeps, [1])
                self.assertTrue(
                    status.startswith("HARNESS-DONE" if final_code == 0 else "PROCESS-GONE"), status
                )

    def test_terminal_write_between_poll_and_exit_is_reread_without_hiding_crashes(self):
        for terminal, exit_code, evidence, wanted in (
            (TERMINAL, 0, [], "HARNESS-DONE"),
            (TERMINAL[:-1], 0, [], "HARNESS-TERMINAL-INCOMPLETE"),
            ("", 0, [], "HARNESS-TERMINAL-INCOMPLETE"),
            (TERMINAL, 0xC0000409, [], "PROCESS-GONE"),
            (TERMINAL, 0, ["native fault evidence"], "CRASHED"),
        ):
            with self.subTest(terminal=terminal, exit_code=exit_code), TemporaryDirectory() as tmp:
                path = Path(tmp) / "mh_harness.log"
                path.write_bytes((ROWS + PHASE).encode("ascii"))
                written = False

                def observe_exit(*args, **kwargs):
                    nonlocal written
                    if not written:
                        with path.open("ab") as out:
                            out.write(terminal.encode("ascii"))
                        written = True
                    return False

                with (
                    patch.dict(ui._RUN_PID, {tmp: 123}, clear=True),
                    patch.dict(ui._EXIT_HANDLE, {123: 456}, clear=True),
                    patch.object(ui, "harness_bind_refusal", return_value=None),
                    patch.object(ui, "_process_still_running", side_effect=observe_exit),
                    patch.object(ui, "peer_exit_code", return_value=exit_code),
                    patch.object(ui, "peer_liveness", return_value=(False, evidence)),
                    patch.object(ui.time, "monotonic", return_value=0),
                ):
                    status = ui.wait_replay_terminal(self._args(), tmp, 5)
                self.assertTrue(status.startswith(wanted), status)

    def test_unsupported_strict_cli_route_and_bad_clock_refuse_before_launch(self):
        choices = [
            ["--host", "solo=lane:walk.txt", "--harness", "--replay-terminal-clock", CLOCK],
            ["walk.txt", "--harness", "--replay-terminal-clock", "BAD"],
            ["walk.txt", "--replay-terminal-clock", CLOCK],
        ]
        for options in choices:
            with (
                self.subTest(options=options),
                patch.object(
                    ui.sys, "argv", ["ui_test", "--selftest", "--require-replay-terminal"] + options
                ),
            ):
                with self.assertRaises(SystemExit) as caught:
                    ui.main()
                self.assertEqual(caught.exception.code, 2)

    def test_receipt_cannot_hide_native_crash_or_short_clean_exit(self):
        for body, exit_code, wanted in (
            (ROWS + PHASE + TERMINAL, 0xC0000409, "PROCESS-GONE"),
            (ROWS + PHASE + TERMINAL[:-1], 0, "HARNESS-TERMINAL-INCOMPLETE"),
            (ROWS + PHASE, 0, "HARNESS-TERMINAL-INCOMPLETE"),
        ):
            with self.subTest(exit_code=exit_code, body=body), TemporaryDirectory() as tmp:
                (Path(tmp) / "mh_harness.log").write_bytes(body.encode("ascii"))
                with (
                    patch.dict(ui._RUN_PID, {tmp: 123}, clear=True),
                    patch.dict(ui._EXIT_HANDLE, {123: 456}, clear=True),
                    patch.object(ui, "harness_bind_refusal", return_value=None),
                    patch.object(ui, "_process_still_running", return_value=False),
                    patch.object(ui, "peer_exit_code", return_value=exit_code),
                    patch.object(ui.time, "monotonic", return_value=0),
                ):
                    status = ui.wait_replay_terminal(self._args(), tmp, 5)
                self.assertTrue(status.startswith(wanted), status)


if __name__ == "__main__":
    unittest.main()
