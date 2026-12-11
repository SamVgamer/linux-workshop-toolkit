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
    def test_stress_command_and_load(self):
        for percent in (25, 50, 75, 100):
            args = load.stress_command(12, 60, percent)
            self.assertEqual(args[args.index("--cpu-load") + 1], str(percent))
            self.assertEqual(args[args.index("--cpu") + 1], "12")
            self.assertIn("--verify", args)
        for settings in ((0, 60, 50), (12, 0, 50), (12, 60, 110)):
            with self.assertRaises(ValueError):
                load.stress_command(*settings)

    def test_thermal_cutoff_and_missing_sensor(self):
        self.assertIsNone(load.thermal_stop([35, 89.9]))
        self.assertIn("90", load.thermal_stop([45, 90]))
        self.assertIn("90", load.thermal_stop([91.8]))
        self.assertIn("unavailable", load.thermal_stop([]))

    def test_reported_thermal_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hwmon, thermal = root / "hwmon", root / "thermal"
            hwmon.mkdir()
            thermal.mkdir()

            def sensor(index, name, fields):
                chip = hwmon / f"hwmon{index}"
                chip.mkdir()
                (chip / "name").write_text(name)
                for key, value in fields.items():
                    (chip / key).write_text(str(value))
                return chip

            sensor(0, "nvme", {"temp1_input": 40000, "temp1_crit": 75000})
            amd = sensor(1, "k10temp", {"temp1_input": 45000, "temp1_max": 70000})
            self.assertIsNone(load.reported_cpu_limit(hwmon, thermal)[0])
            intel = sensor(2, "coretemp", {"temp1_input": 45000, "temp1_max": 80000,
                                         "temp1_crit": 100000, "temp1_label": "Package id 0"})
            cutoff, source = load.reported_cpu_limit(hwmon, thermal)
            self.assertEqual(cutoff, 100)
            self.assertIn("TjMax", source)
            self.assertIsNone(load.reported_cpu_limit(hwmon, thermal, critical_only=True)[0])
            (amd / "temp1_crit").write_text("95000")
            self.assertEqual(load.reported_cpu_limit(hwmon, thermal)[0], 95)
            (amd / "temp1_crit").write_text("0")
            zone = thermal / "thermal_zone0"
            zone.mkdir()
            for key, value in {"type": "cpu-thermal", "temp": 45000,
                               "trip_point_0_type": "passive", "trip_point_0_temp": 80000,
                               "trip_point_1_type": "critical", "trip_point_1_temp": 102000}.items():
                (zone / key).write_text(str(value))
            self.assertEqual(load.reported_cpu_limit(hwmon, thermal)[0], 97)
            self.assertEqual(load.reported_cpu_limit(hwmon, thermal, critical_only=True)[0], 97)
            (intel / "temp1_input").unlink()
            (zone / "type").write_text("acpitz")
            self.assertIsNone(load.reported_cpu_limit(hwmon, thermal)[0])

    def test_custom_and_auto_limits(self):
        with patch.object(load, "choose", return_value="Automatic"):
            self.assertEqual(load.choose_thermal_limit(100, "Reported limit"), (100, "Reported limit"))
            self.assertEqual(load.choose_thermal_limit(None, "Unavailable")[0], 90)
        with patch.object(load, "choose", return_value="Custom"), \
             patch.object(load, "graphical", return_value=False), \
             patch.object(load, "dialog", return_value=True), \
             patch("builtins.input", return_value="100"):
            self.assertEqual(load.choose_thermal_limit(None, "Unavailable")[0], 100)
            self.assertEqual(load.choose_thermal_limit(95, "Reported limit")[0], 100)
            with self.assertRaises(ValueError):
                load.choose_thermal_limit(95, "Reported limit", custom_ceiling=97)
        with patch.object(load, "choose", return_value="Custom"), \
             patch.object(load, "graphical", return_value=False), \
             patch.object(load, "dialog", return_value=False), \
             patch("builtins.input", return_value="95"):
            self.assertIsNone(load.choose_thermal_limit(100, "Reported limit"))

    def test_custom_cutoff_separate_from_model_rating(self):
        with patch.object(load, "choose", return_value="Custom"), \
             patch.object(load, "graphical", return_value=False), \
             patch.object(load, "dialog", return_value=True) as confirm, \
             patch("builtins.input", return_value="105"):
            self.assertEqual(load.choose_thermal_limit(100, "AMD published TjMax", reference=100)[0], 105)
            self.assertIn("WARNING", confirm.call_args.args[2])
            self.assertIn("100°C", confirm.call_args.args[2])
        with patch.object(load, "choose", return_value="Custom"), \
             patch.object(load, "graphical", return_value=False), \
             patch("builtins.input", return_value="111"):
            with self.assertRaises(ValueError):
                load.choose_thermal_limit(100, "AMD published TjMax")

    def test_reference_warning_and_result(self):
        self.assertIsNone(load.thermal_notice(94.9, 110, 100))
        self.assertIn("approaching", load.thermal_notice(95, 110, 100))
        self.assertIn("thermal reference reached", load.thermal_notice(100, 110, 100))
        self.assertIsNone(load.thermal_stop([100], 110))
        self.assertIn("cutoff reached", load.thermal_notice(110, 110, 100))
        self.assertEqual(load.stress_result_status(0, None, 100, 100), "PASS — THERMAL WARNING")
        self.assertEqual(load.stress_result_status(0, None, 99.9, 100), "PASS")
        self.assertEqual(load.stress_result_status(0, "Reported CPU temperature reached 110°C.", 110, 100),
                         "INCOMPLETE — THERMAL CUTOFF")
        self.assertEqual(load.stress_result_status(1, None, 100, 100), "FAIL / TOOL ERROR")
        self.assertEqual(load.stress_result_status(0, "Cancelled by technician.", 100, 100), "INCOMPLETE")

    def test_model_specific_cutoff_and_warning(self):
        self.assertIsNone(load.thermal_stop([91.8], 100))
        self.assertIsNone(load.thermal_stop([99.9], 100))
        self.assertIn("100", load.thermal_stop([100], 100))
        self.assertFalse(load.thermal_warning(94.9, 100))
        self.assertTrue(load.thermal_warning(95, 100))
        self.assertFalse(load.thermal_warning(None, 100))
        self.assertFalse(load.thermal_warning(100, 100))

    def test_clock_and_throttling_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, value in enumerate(("2800000", "3200000", "invalid")):
                policy = root / f"policy{i}"
                policy.mkdir()
                (policy / "scaling_cur_freq").write_text(value)
            self.assertEqual(load.cpu_clock_sample(root), 3000)
            self.assertIsNone(load.cpu_clock_sample(root / "missing"))
            cpu = root / "cpu0" / "thermal_throttle"
            cpu.mkdir(parents=True)
            count = cpu / "core_throttle_count"
            count.write_text("10")
            before = load.throttle_counters(root)
            self.assertIn("No new events", load.throttle_observation(before, before))
            count.write_text("11")
            after = load.throttle_counters(root)
            self.assertIn("increased", load.throttle_observation(before, after))
            self.assertIn("Unavailable", load.throttle_observation(before, {}))
            self.assertIn("Unavailable", load.throttle_observation(after, before))
            self.assertIn("Unavailable", load.throttle_observation({}, {}))

    def test_stress_telemetry_averages(self):
        with patch.object(load, "cpu_clock_sample", side_effect=[3000, 2800]), \
             patch.object(load, "throttle_counters", side_effect=[{"core": 5}, {"core": 5}, {"core": 6}]):
            metrics = load.StressTelemetry()
            metrics.begin()
            metrics.sample(0, 80)
            metrics.sample(.25, 90)
            metrics.sample(1, 100)
            average, clock, mean_clock, throttle = metrics.snapshot
            self.assertEqual(average, 90)
            self.assertEqual(clock, 2800)
            self.assertEqual(mean_clock, 2900)
            self.assertIn("increased", throttle)

    def test_custom_limit_worker_does_not_stop_at_90(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cpu.log"
            with patch.object(load, "cpu_temperatures", side_effect=[[50], [95], [100]]), \
                 patch.object(load.subprocess, "Popen") as constructor, \
                 patch.object(load, "stop_group") as stop, \
                 patch.object(load, "cpu_clock_sample", return_value=3000), \
                 patch.object(load, "throttle_counters", return_value={}):
                process = constructor.return_value
                process.poll.return_value = None
                process.wait.return_value = 0
                monitor = load.StressMonitor(["unused"], path, 60, 100, 12, 50,
                                             limit=100, limit_source="Test")
                monitor.run()
                stop.assert_called_once_with(process)
                self.assertIn("100", monitor.reason)
                self.assertEqual(monitor.snapshot[2], 100)
                self.assertEqual(monitor.telemetry.temp_count, 2)

    def test_stress_refuses_hot_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cpu.log"
            with patch.object(load, "cpu_temperatures", return_value=[91]), \
                 patch.object(load.subprocess, "Popen") as constructor:
                monitor = load.StressMonitor(["unused"], path, 60, 25, 12, 40)
                monitor.run()
                constructor.assert_not_called()
                self.assertTrue(monitor.finished.is_set())
                self.assertIn("90", monitor.reason)
                self.assertEqual(monitor.snapshot[2], 91)

    def test_running_stress_thermal_stop(self):
        for final, expected in (([91.8], "90"), ([], "unavailable")):
            with self.subTest(final=final), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "cpu.log"
                with patch.object(load, "cpu_temperatures", side_effect=[[40], final]), \
                     patch.object(load.subprocess, "Popen") as constructor, \
                     patch.object(load, "stop_group") as stop:
                    process = constructor.return_value
                    process.wait.return_value = 0
                    monitor = load.StressMonitor(["unused"], path, 60, 50, 12, 40)
                    monitor.run()
                    stop.assert_called_once_with(process)
                    self.assertTrue(monitor.finished.is_set())
                    self.assertIn(expected, monitor.reason)
                    self.assertEqual(monitor.code, 0)
                    if final:
                        self.assertEqual(monitor.snapshot[2], 91.8)

    def test_stress_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cpu.log"
            with patch.object(load, "cpu_temperatures", return_value=[40]), \
                 patch.object(load.subprocess, "Popen") as constructor, \
                 patch.object(load, "stop_group") as stop:
                monitor = load.StressMonitor(["unused"], path, 60, 25, 12, 40)
                process = constructor.return_value
                process.poll.return_value = None
                process.wait.return_value = -15

                def launch(*args, **kwargs):
                    monitor.request_cancel()
                    return process

                constructor.side_effect = launch
                monitor.run()
                stop.assert_called_once_with(process)
                self.assertTrue(monitor.finished.is_set())
                self.assertIn("Cancelled", monitor.reason)

    def test_stress_gui_fallback_and_early_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cpu.log"
            with patch.object(load, "graphical", return_value=True), \
                 patch.object(load, "stress_progress_window", side_effect=RuntimeError("No display")), \
                 patch.object(load, "cpu_temperatures", return_value=[42]):
                code, reason, elapsed, peak = load.run_stress_monitored(
                    [sys.executable, "-c", "print('test output')"], path, 60, 25, 1, 40)
            self.assertEqual(code, 0)
            self.assertIn("before the requested duration", reason)
            self.assertLess(elapsed, 60)
            self.assertEqual(peak, 42)
            self.assertIn("test output", path.read_text())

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
