"""Synthetic power_supply fixtures; no physical battery, sudo or GTK needed."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
from battery_health import health_percent, rating, read_batteries


class BatteryHealthTests(unittest.TestCase):
    def test_threshold_boundaries(self):
        for full, expected in ((100, "Good"), (75, "Good"), (74, "OK"),
                               (60, "OK"), (59, "Bad"), (0, "Bad")):
            with self.subTest(full=full):
                self.assertEqual(rating(health_percent(full, 100)), expected)
        self.assertEqual(health_percent(7499, 10000), 74)
        self.assertEqual(rating(health_percent(5999, 10000)), "Bad")
        self.assertEqual(health_percent(105, 100), 100)

    def test_invalid_capacity(self):
        for full, design in ((None, 100), (50, None), (-1, 100), (50, 0), (50, -1)):
            self.assertIsNone(health_percent(full, design))
        self.assertEqual(rating(None), "Unknown")

    def test_batteries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def make(name, **values):
                folder = root / name
                folder.mkdir()
                for key, value in values.items():
                    (folder / key).write_text(str(value))

            make("BAT0", type="Battery", present=1, energy_full=42000000,
                 energy_full_design=55000000, cycle_count=150, capacity=15)
            make("BAT1", type="Battery", charge_full=3000,
                 charge_full_design=5000, cycle_count=0)
            make("BAT2", type="Battery", energy_full=900,
                 charge_full_design=1000, cycle_count=-1, capacity=100)
            make("BAT3", type="Battery", present=0)
            make("BAT4", type="Battery", energy_full="invalid",
                 energy_full_design=1000, charge_full=590,
                 charge_full_design=1000)
            make("mouse", type="Battery", scope="Device", capacity=100)
            make("AC", type="Mains", online=1)
            results = read_batteries(root)
            self.assertEqual(results, [
                {"name": "BAT0", "health": 76, "cycles": 150, "rating": "Good"},
                {"name": "BAT1", "health": 60, "cycles": 0, "rating": "OK"},
                {"name": "BAT2", "health": None, "cycles": None, "rating": "Unknown"},
                {"name": "BAT4", "health": 59, "cycles": None, "rating": "Bad"},
            ])

    def test_no_batteries(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(read_batteries(Path(directory)), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
