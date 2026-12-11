"""Storage benchmarks: guarded paths, fio parsing, cancellation, and tiny real I/O."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import storage_benchmark as bench
import sensor_info as sensors


def target(folder, fstype="ext4"):
    return bench.Target(folder, "fixture", str(folder), fstype, bench.dev_number(folder.stat()), ())


def fixture(phase, size=1048576, runtime=1000, ios=256, mean=1000000):
    return {"fio version": "fio-3.36", "jobs": [{"error": 0, phase.direction: {
        "io_bytes": size, "total_ios": ios, "runtime": runtime,
        "bw_bytes": int(size*1000/runtime), "iops": ios*1000/runtime,
        "short_ios": 0, "drop_ios": 0, "lat_ns": {"mean": mean},
        "clat_ns": {"percentile": {"99.000000": 2000000}},
    }}]}


class StorageTests(unittest.TestCase):
    def test_commands_have_fixed_file_and_bounded_io(self):
        for phase in bench.PHASES:
            for size in bench.PRESETS.values():
                args = bench.fio_command(phase, size)
                self.assertEqual(args[0], "/usr/bin/fio")
                self.assertIn("--filename=payload.bin", args)
                self.assertIn("--allow_file_create=0", args)
                self.assertIn("--size=" + str(size), args)
                self.assertIn("--io_size=" + str(size), args)
                self.assertIn("--direct=1", args)
                self.assertIn("--numjobs=1", args)
                self.assertNotIn("--time_based", args)
                self.assertNotIn("--time_based=1", args)
                if phase.direction == "read":
                    self.assertIn("--readonly", args)
                else:
                    self.assertIn("--end_fsync=1", args)
                if phase.random:
                    self.assertIn("--runtime=15", args)
        self.assertEqual(sum(p.direction == "write" for p in bench.PHASES), 4)
        self.assertEqual(bench.PHASES[0].direction, "write")
        self.assertFalse(bench.PHASES[0].random)
        self.assertRaises(ValueError, bench.fio_command, bench.PHASES[0], 0)

    def test_json_intervals_and_final_validation(self):
        phase = bench.PHASES[0]
        one = fixture(phase)
        two = fixture(phase, 2*1048576, 1500, 512, 1500000)
        text = json.dumps(one) + "\n" + json.dumps(two) + "\n"
        stream = bench.JsonStream()
        objects = []
        for i in range(0, len(text), 13):
            objects.extend(stream.feed(text[i:i+13]))
        self.assertEqual(objects, [one, two])
        self.assertEqual(stream.last, two)
        self.assertFalse(stream.buffer.strip())
        result = bench.result_from(two, phase, 2*1048576)
        self.assertAlmostEqual(result.mbps, 1.398101, places=5)
        self.assertAlmostEqual(result.latency_ms, 1.5)
        self.assertEqual(result.p99_ms, 2)
        self.assertRaises(ValueError, bench.result_from, one, phase, 2*1048576)
        row = bench.read_stats(two, phase)
        values = bench.interval_readings(phase, bench.read_stats(one, phase), row)
        self.assertAlmostEqual(values["storage:write:bw"].value, 2.097152)
        self.assertEqual(values["storage:write:iops"].value, 512)
        self.assertAlmostEqual(values["storage:write:lat"].value, 2.)
        self.assertEqual(bench.interval_readings(phase, row, row), {})
        two["jobs"][0]["error"] = 5
        self.assertRaises(ValueError, bench.result_from, two, phase, 2*1048576)

    def test_random_runtime_is_bounded_and_partial_sequential_rejected(self):
        phase = bench.PHASES[-1]
        result = bench.result_from(fixture(phase), phase, 4*1048576)
        self.assertEqual(result.bytes, 1048576)
        self.assertRaises(ValueError, bench.result_from, fixture(phase), phase, 4096)
        data = fixture(phase)
        data["jobs"][0][phase.direction]["short_ios"] = 1
        self.assertRaises(ValueError, bench.result_from, data, phase, 4*1048576)

    def test_scratch_only_removes_its_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bench, "check_space"):
            folder = Path(tmp)
            existing = folder / bench.FILENAME
            existing.write_text("original")
            with bench.Scratch(target(folder), 1048576) as scratch:
                self.assertTrue((folder / scratch.name / bench.FILENAME).is_file())
                self.assertEqual(os.fstat(scratch.file_fd).st_size, 1048576)
                scratch.verify()
                name = scratch.name
            self.assertIsNone(scratch.cleanup_error)
            self.assertFalse((folder / name).exists())
            self.assertEqual(existing.read_text(), "original")

    def test_replaced_scratch_file_is_not_followed_or_removed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bench, "check_space"):
            folder = Path(tmp)
            original = folder / "valuable"
            original.write_text("leave intact")
            with bench.Scratch(target(folder), 1048576) as scratch:
                replacement = folder / scratch.name / bench.FILENAME
                replacement.unlink()
                replacement.symlink_to(original)
                with self.assertRaises(ValueError):
                    scratch.verify()
            self.assertTrue(replacement.is_symlink())
            self.assertEqual(original.read_text(), "leave intact")
            self.assertIsNotNone(scratch.cleanup_error)

    def test_mount_or_directory_change_stops(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bench, "check_space"):
            parent = Path(tmp)
            folder = parent / "selected"
            folder.mkdir()
            with bench.Scratch(target(folder), 1048576) as scratch:
                folder.rename(parent / "moved")
                folder.mkdir()
                with self.assertRaises(ValueError):
                    scratch.verify()
            self.assertEqual(list((parent / "moved").iterdir()), [])
            self.assertEqual(list(folder.iterdir()), [])

    def test_reserve_and_block_topology(self):
        with patch.object(bench.os, "statvfs") as space:
            space.return_value.f_bavail = 2
            space.return_value.f_frsize = bench.GIB
            bench.check_space(Path("/unused"), bench.GIB)
            with self.assertRaises(ValueError):
                bench.check_space(Path("/unused"), 2*bench.GIB)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            devices = root / "devices"
            disk = devices / "sda"
            partition = disk / "sda1"
            partition.mkdir(parents=True)
            (partition / "partition").write_text("1")
            stacked = devices / "dm-0"
            (stacked / "slaves").mkdir(parents=True)
            (stacked / "slaves/sda1").symlink_to(partition)
            (root / "253:0").symlink_to(stacked)
            self.assertEqual(bench.block_leaves("253:0", root), (disk,))
            loop = devices / "loop0"
            loop.mkdir()
            (root / "7:0").symlink_to(loop)
            with self.assertRaises(ValueError):
                bench.block_leaves("7:0", root)
            with self.assertRaises(ValueError):
                bench.block_leaves("0:0", root)

    def test_temp_sensor_is_mapped_to_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            controller = root / "controller"
            leaf = controller / "nvme0n1"
            leaf.mkdir(parents=True)
            (leaf / "device").symlink_to(controller)
            hwmon = root / "hwmon"
            chip = hwmon / "hwmon0"
            chip.mkdir(parents=True)
            (chip / "device").symlink_to(controller)
            (chip / "name").write_text("nvme")
            (chip / "temp1_input").write_text("50000")
            (chip / "temp1_crit").write_text("80000")
            other = hwmon / "hwmon1"
            other.mkdir()
            (other / "name").write_text("k10temp")
            (other / "temp1_input").write_text("99000")
            values = bench.drive_temperatures((leaf,), hwmon)
            self.assertEqual(len(values), 1)
            reading, cutoff = next(iter(values.values()))
            self.assertEqual(reading.value, 50.)
            self.assertEqual(cutoff, 75.)
            self.assertEqual(bench.drive_temperatures((), hwmon), {})

    def test_cancelled_suite_never_creates_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            run = bench.StorageRun(target(folder), 1048576, folder / "log")
            run.request_cancel()
            run.run()
            self.assertEqual(run.reason, "Cancelled")
            self.assertEqual(list(folder.iterdir()), [])

    @unittest.skipUnless(os.environ.get("LWT_FIO_INTEGRATION") == "1",
                         "Real fio test enabled explicitly in CI")
    def test_actual_fio_suite_on_temporary_file(self):
        self.assertTrue(Path(bench.FIO).is_file())
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            existing = folder / bench.FILENAME
            existing.write_text("unchanged user file")
            run = bench.StorageRun(target(folder), 8*1048576, folder / "log")
            run.run()
            self.assertIsNone(run.reason, (folder / "log").read_text()[-5000:])
            self.assertIsNone(run.cleanup_error)
            self.assertEqual(len(run.results), 8)
            self.assertTrue(all(value.mbps > 0 for value in run.results.values()))
            self.assertGreater(run.bytes_written, 0)
            self.assertLessEqual(run.bytes_written, 32*1048576)
            self.assertEqual(existing.read_text(), "unchanged user file")
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["log", bench.FILENAME])
            self.assertTrue(any(r.group == "storage_bw" for _, rows in run.frames for r in rows.values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
