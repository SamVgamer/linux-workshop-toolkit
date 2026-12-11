"""Hardware test regression checks. No real load, audio capture or disk commands."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave
import struct

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import load_tests as load
import interactive_tests as interactive
import drive_test as drive
import audio_test as audio


class LoadTests(unittest.TestCase):
    def test_memory_budget(self):
        for available, expected in [(512, 0), (1024, 0), (1280, 256),
                                    (2048, 1024), (4096, 2048), (64000, 4096)]:
            self.assertEqual(load.memory_budget(available), expected)

    def test_memory_outcomes(self):
        valid = "got 128MB (134217728 bytes), trying mlock ...locked.\nDone.\n"
        self.assertEqual(load.memory_result(0, valid, None, 128)[0], "PASS")
        self.assertEqual(load.memory_result(2, valid, None, 128)[0], "FAIL")
        self.assertEqual(load.memory_result(4, valid, None, 128)[0], "FAIL")
        for code, text, reason in [(1, valid, None), (0, valid, "Cancelled"),
                                   (0, "Done.", None),
                                   (0, valid.replace("locked.", "unlocked."), None),
                                   (0, valid.replace("134217728", "100"), None),
                                   (0, valid.replace("Done.", ""), None)]:
            self.assertEqual(load.memory_result(code, text, reason, 128)[0], "INCOMPLETE")

    def test_memory_progress_stage(self):
        self.assertEqual(load.reported_memory_stage("want 512MB\n"), "Preparing / allocating memory")
        self.assertEqual(load.reported_memory_stage("Loop 1/1:\n"), "Running memory patterns")
        self.assertEqual(load.reported_memory_stage(
            "Loop 1/1:\n  Stuck Address: ok\n  Random Value: ok\n  Compare XOR: "),
            "Compare XOR")
        self.assertEqual(load.reported_memory_stage("FAILURE: at offset 0x1", "Bit Flip"), "Bit Flip")

    def test_log_tail_is_bounded_and_removes_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.log"
            path.write_bytes(b"old" + b"x" * 20000 + b"\n  Stuck Address: \x08ok\n")
            output = load.memory_log_tail(path)
            self.assertLessEqual(len(output), 16384)
            self.assertNotIn("\x08", output)
            self.assertNotIn("old", output)
            self.assertEqual(load.reported_memory_stage(output), "Stuck Address")

    def test_memory_monitor_completes_without_cancelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.log"
            with patch.object(load, "graphical", return_value=False):
                code, reason = load.run_memory_monitored(
                    [sys.executable, "-c", "print('  Random Value: ok')"], path, 128)
            self.assertEqual(code, 0)
            self.assertIsNone(reason)
            self.assertIn("Random Value", path.read_text())

    def test_memory_monitor_cancel_signals_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.log"
            path.write_text("  Solid Bits: ")
            with patch.object(load.subprocess, "Popen") as constructor, \
                 patch.object(load.time, "monotonic", return_value=10) as clock:
                process = constructor.return_value
                process.poll.return_value = None
                monitor = load.MemoryMonitor(process, path)
                monitor.request_cancel()
                self.assertTrue(monitor.tick())
                process.send_signal.assert_called_once_with(load.signal.SIGINT)
                clock.return_value = 16
                self.assertTrue(monitor.tick())
                self.assertEqual(process.send_signal.call_args.args, (load.signal.SIGTERM,))
                clock.return_value = 17
                monitor.tick()
                self.assertEqual(process.send_signal.call_count, 2)
                process.poll.return_value = 130
                self.assertFalse(monitor.tick())
                self.assertEqual(monitor.reason, "Cancelled by technician.")

    def test_memory_monitor_gui_failure_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.log"
            with patch.object(load, "graphical", return_value=True), \
                 patch.object(load, "memory_progress_window", side_effect=RuntimeError("No display")):
                code, reason = load.run_memory_monitored(
                    [sys.executable, "-c", "print('Done.')"], path, 128)
            self.assertEqual(code, 0)
            self.assertIsNone(reason)
            self.assertIn("Done.", path.read_text())

    def test_temperature_sensor_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, (name, temp) in enumerate([("k10temp", 85000), ("nvme", 95000),
                                              ("amdgpu", 100000), ("coretemp", 45000)]):
                folder = root / f"hwmon{i}"
                folder.mkdir()
                (folder / "name").write_text(name)
                (folder / "temp1_input").write_text(str(temp))
            self.assertEqual(sorted(load.cpu_temperatures(root, root / "thermal")), [45, 85])


class InteractiveTests(unittest.TestCase):
    def test_keyboard_state(self):
        state = interactive.KeyState()
        state.press(38)
        state.press(38)
        state.press(56)
        self.assertEqual(state.seen, {38, 56})
        state.release(38)
        self.assertEqual(state.pressed, {56})
        state.clear_pressed()
        self.assertEqual(state.seen, {38, 56})
        self.assertEqual(state.pressed, set())
        state.reset()
        self.assertFalse(state.seen)

    def test_layout_codes_and_colours(self):
        all_codes = [code for row in interactive.KEY_ROWS for code, _, _ in row]
        self.assertEqual(len(all_codes), len(set(all_codes)))
        self.assertEqual(interactive.KEY_LABELS[30], "A")
        self.assertEqual(interactive.KEY_LABELS[54], "R Shift")
        self.assertEqual(len(interactive.COLORS), 6)


class DriveTests(unittest.TestCase):
    def test_smart_status(self):
        for code in (0, 8, 16, 64, 128):
            self.assertFalse(drive.bad_command(code))
        for code in (1, 2, 4, 5, 255, -1):
            self.assertTrue(drive.bad_command(code))

    def test_identity_change_prevents_command(self):
        disk = {"path": "/dev/sda", "identity": (1, 2)}
        with patch.object(drive, "identity", return_value=(1, 3)), \
             patch.object(drive.subprocess, "run") as run:
            with self.assertRaises(RuntimeError):
                drive.smart(disk, ["-t", "short"])
            run.assert_not_called()

    def test_safe_command(self):
        disk = {"path": "/dev/sda", "identity": (1, 2)}
        with patch.object(drive, "identity", return_value=(1, 2)), \
             patch.object(drive.subprocess, "run", return_value=subprocess.CompletedProcess(
                 [], 0, "Test started", "")) as run:
            self.assertEqual(drive.smart(disk, ["-t", "short"], "sat"), (0, "Test started"))
            self.assertEqual(run.call_args.args[0],
                             ["sudo", "-n", "--", "smartctl", "-d", "sat", "-t", "short", "/dev/sda"])


class AudioTests(unittest.TestCase):
    def test_stereo_tones(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.wav"
            for channel in ("left", "right", "both"):
                audio.write_tone(path, channel, seconds=.1)
                with wave.open(str(path), "rb") as wav:
                    self.assertEqual(wav.getnchannels(), 2)
                    self.assertEqual(wav.getframerate(), 48000)
                    self.assertEqual(wav.getsampwidth(), 2)
                    data = list(struct.iter_unpack("<hh", wav.readframes(wav.getnframes())))
                left = max(abs(a) for a, _ in data)
                right = max(abs(b) for _, b in data)
                self.assertEqual(left == 0, channel == "right")
                self.assertEqual(right == 0, channel == "left")
                self.assertLessEqual(max(left, right), 32767 * .08)


if __name__ == "__main__":
    unittest.main(verbosity=2)
