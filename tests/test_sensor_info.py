"""Synthetic tests for sensor readings, CSV, and CPU selection; no load or device writes."""
import csv
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import load_tests as load
import sensor_info as sensors


class CpuSelectionTests(unittest.TestCase):
    def test_custom_cpu_set(self):
        allowed = (0, 1, 2, 3, 6, 7, 8)
        self.assertEqual(load.parse_cpu_set("0, 2-3,7,2", allowed), (0, 2, 3, 7))
        for raw in ("", "4", "1-7", "3-1", "0; echo x", "-1", "0-999999", "0,"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                load.parse_cpu_set(raw, allowed)

    def test_pinning(self):
        with patch.object(load, "available_cpus", return_value=(0, 2, 4, 6)):
            self.assertEqual(load.stress_command(2, 60, 100, (2, 6))[:4],
                             ["taskset", "--cpu-list", "2,6", "stress-ng"])
            for cpus in ((2,), (2, 2), (2, 3)):
                with self.assertRaises(ValueError):
                    load.stress_command(2, 60, 100, cpus)

    def test_modes(self):
        with patch.object(load, "available_cpus", return_value=(0, 2, 4, 6)), \
             patch.object(load, "physical_cpu_set", return_value=(0, 2)):
            with patch.object(load, "choose", return_value="All logical CPUs"):
                self.assertEqual(load.choose_cpu_set(), ((0, 2, 4, 6), "All logical CPUs"))
            with patch.object(load, "choose", side_effect=["Single logical CPU", 0]):
                self.assertEqual(load.choose_cpu_set(), ((0,), "Single logical CPU"))
            with patch.object(load, "choose", return_value="Physical cores"):
                self.assertEqual(load.choose_cpu_set(), ((0, 2), "Physical cores"))
            with patch.object(load, "choose", return_value="Custom"), \
                 patch.object(load, "graphical", return_value=False), \
                 patch("builtins.input", return_value="2,6"):
                self.assertEqual(load.choose_cpu_set(), ((2, 6), "Custom"))

    def test_physical_topology_and_clock_policy_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for cpu, package, die, core in ((0, 0, 0, 0), (1, 0, 0, 0), (2, 0, 0, 1),
                                           (3, 1, 0, 0), (4, 0, 1, 0)):
                folder = root / f"cpu{cpu}" / "topology"
                folder.mkdir(parents=True)
                for name, value in (("physical_package_id", package), ("die_id", die), ("core_id", core)):
                    (folder / name).write_text(str(value))
            self.assertEqual(load.physical_cpu_set((0, 1, 2, 3, 4), root), (0, 2, 3, 4))
            self.assertIsNone(load.physical_cpu_set((0, 5), root))
            for i, cpus, clock in ((0, "0 1", 3000000), (2, "2 3", 4000000)):
                policy = root / f"policy{i}"
                policy.mkdir()
                (policy / "affected_cpus").write_text(cpus)
                (policy / "scaling_cur_freq").write_text(str(clock))
            self.assertEqual(load.cpu_clock_sample(root, (0, 1)), 3000)
            self.assertEqual(load.cpu_clock_sample(root, (2,)), 4000)
            self.assertIsNone(load.cpu_clock_sample(root, (4,)))

    def test_verified_model_ceiling(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cpuinfo"
            for model in ("AMD Ryzen 5 7640U w/ Radeon 760M Graphics", "AMD Ryzen 7 7840U"):
                path.write_text("model name : " + model + "\n")
                self.assertEqual(load.verified_cpu_model_limit(path)[0], 100)
            for model in ("AMD Ryzen 5 7640HS", "AMD Ryzen 7 7840U2", "Other Processor"):
                path.write_text("model name : " + model + "\n")
                self.assertIsNone(load.verified_cpu_model_limit(path)[0])


class SensorTests(unittest.TestCase):
    def test_hwmon_units_labels_faults_and_no_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chip = root / "hwmon0"
            chip.mkdir()
            fixture = {"name": "cros_ec", "temp1_label": "CPU", "temp1_input": "53500",
                       "fan1_input": "0", "fan2_input": "5015",
                       "temp2_input": "120000", "temp2_fault": "1",
                       "in0_input": "15570", "curr1_input": "823",
                       "power1_label": "PPT", "power1_input": "23080000", "power1_average": "25930000",
                       "freq1_input": "800000000", "pwm1": "123", "temp1_crit": "100000",
                       "fan3_input": "bad", "fan4_input": "1000", "fan4_enable": "0"}
            for name, value in fixture.items():
                (chip / name).write_text(value)
            result = {Path(k.split(":")[-1]).name: r for k, r in sensors.hwmon_readings(root).items()}
            expected = {"temp1_input": 53.5, "fan1_input": 0, "fan2_input": 5015,
                        "temp2_input": None, "in0_input": 15.57, "curr1_input": .823,
                        "power1_input": 23.08, "power1_average": 25.93,
                        "freq1_input": 800, "fan3_input": None, "fan4_input": None}
            self.assertEqual(set(result), set(expected))
            for name, value in expected.items():
                self.assertEqual(result[name].value, value)
            self.assertIn("PPT", result["power1_input"].label)
            self.assertIn("device average", result["power1_average"].label)
            self.assertEqual({p.name: p.read_text() for p in chip.iterdir()}, fixture)

    def test_thermal_zone_and_cpu_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zone = root / "thermal_zone0"
            zone.mkdir()
            (zone / "temp").write_text("44000")
            (zone / "type").write_text("acpitz")
            row = next(iter(sensors.thermal_readings(root).values()))
            self.assertEqual(row.value, 44)
            self.assertIn("acpitz", row.label)
            path = root / "stat"
            path.write_text("cpu 20 0 10 70 0 0 0 0 99 0\ncpu0 10 0 5 35 0 0 0 0\ncpu1 10 0 5 35 0 0 0 0\n")
            before = sensors.cpu_ticks(path)
            path.write_text("cpu 40 0 20 140 0 0 0 0\ncpu0 30 0 10 60 0 0 0 0\ncpu1 10 0 10 80 0 0 0 0\n")
            after = sensors.cpu_ticks(path)
            self.assertEqual(sensors.cpu_usage(before, after), 30)
            self.assertEqual(sensors.cpu_usage(before, after, (0,)), 50)
            self.assertIsNone(sensors.cpu_usage(before, after, (7,)))
            self.assertIsNone(sensors.cpu_usage(before, before))

    def test_rapl_energy_delta_and_wrap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zone = root / "intel-rapl:0"
            zone.mkdir()
            (zone / "name").write_text("package-0")
            (zone / "max_energy_range_uj").write_text("100000000")
            (zone / "energy_uj").write_text("95000000")
            sampler = sensors.Sampler()
            with patch.object(sensors.time, "monotonic", side_effect=[1., 2., 3.]):
                self.assertIsNone(next(iter(sampler.package_power(root).values())).value)
                (zone / "energy_uj").write_text("15000000")
                self.assertEqual(next(iter(sampler.package_power(root).values())).value, 20)
                (zone / "energy_uj").write_text("25000000")
                self.assertEqual(next(iter(sampler.package_power(root).values())).value, 10)

    def test_csv_stats_and_series(self):
        r = sensors.Reading
        frames = (
            (0., {"fan": r("fan", "cros_ec fan", "fan", "RPM", 0),
                  "power": r("power", "=PPT", "power", "W", 20)}),
            (1., {"fan": r("fan", "cros_ec fan", "fan", "RPM", 3000),
                  "power": r("power", "=PPT", "power", "W", None)}),
            (2., {"fan": r("fan", "cros_ec fan", "fan", "RPM", 5000)}),
        )
        self.assertEqual(sensors.stats(frames, "fan"), (0, 8000/3, 5000))
        self.assertEqual(sensors.stats(frames, "missing"), (None, None, None))
        series, count = sensors.series_for(frames, "power")
        self.assertEqual((series[0].label, count), ("=PPT", 1))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.csv"
            sensors.write_csv(path, frames)
            with path.open(newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(rows[0]["value"], "0")
            self.assertEqual(rows[1]["sensor"], "'=PPT")
            self.assertEqual(rows[3]["value"], "")

    def test_bounded_recording(self):
        recorder = sensors.Recorder(max_frames=2, extras=lambda: sensors.summary_readings(60, 2000))
        with patch.object(recorder.sampler, "sample", return_value={}):
            for _ in range(3):
                recorder.capture()
        self.assertEqual(len(recorder.history()), 2)
        self.assertEqual(recorder.history()[0][1]["summary:cpu_temp"].value, 60)


if __name__ == "__main__":
    unittest.main(verbosity=2)
