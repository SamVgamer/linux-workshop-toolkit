"""Synthetic backend fixtures and an isolated Storage package lifecycle."""

from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "super-storage"), str(ROOT / "support")]
from backends import boot_protection, md_arrays, parse_pools, scan
from inventory import block_device
from manager_core import Manager


def node(path, kind, major_minor, **data):
    return dict(path=path, type=kind, **{"maj:min": major_minor}, **data)


class DiscoveryTests(unittest.TestCase):
    def test_boot_protection_marks_all_multiple_parent_backing_disks(self):
        root = node("/dev/md0", "raid1", "9:0", mountpoints=["/"])
        a = block_device(node("/dev/sda", "disk", "8:0", children=[
            node("/dev/sda1", "part", "8:1", children=[root])]))
        b = block_device(node("/dev/sdb", "disk", "8:16", children=[
            node("/dev/sdb1", "part", "8:17", children=[root])]))
        usb = block_device(node("/dev/sdc", "disk", "8:32", mountpoints=["/mnt/usb"]))
        self.assertEqual(boot_protection((a, b, usb)),
                         (frozenset({"8:0", "8:1", "8:16", "8:17", "9:0"}), True))
        self.assertEqual(boot_protection((usb,)), (frozenset(), False))

    def test_mdraid_is_deduplicated_and_reports_degradation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            node_path = root / "9:0"
            md = node_path / "md"
            md.mkdir(parents=True)
            for key, value in (("level", "raid1"), ("array_state", "active"),
                               ("raid_disks", "2"), ("degraded", "1")):
                (md / key).write_text(value)
            (node_path / "slaves" / "loop0").mkdir(parents=True)
            array = block_device(node("/dev/md0", "raid1", "9:0"))
            (actual,) = md_arrays([array, array], root)
            self.assertEqual((actual.level, actual.expected, actual.degraded), ("raid1", 2, 1))
            self.assertEqual(actual.members, ("loop0",))

    def test_zfs_counters_are_exact_and_missing_backend_is_explicit(self):
        (pool,) = parse_pools("archive\t18446744073709551615\t1000\t321\t679\tONLINE\n")
        self.assertEqual((pool.guid, pool.allocated, pool.free), ("18446744073709551615", 321, 679))
        with self.assertRaises(ValueError):
            parse_pools("archive\t1\t1G\t321\t679\tONLINE")
        with patch("backends.discover", return_value=()), patch("backends.imported_pools", side_effect=FileNotFoundError):
            snapshot = scan()
        self.assertFalse(snapshot.boot_observed)
        self.assertTrue(any("unavailable" in message for message in snapshot.messages))


class StorageLifecycleTests(unittest.TestCase):
    def test_install_update_rollback_and_remove_storage_without_touching_general(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "HOME": directory, "XDG_DATA_HOME": directory + "/data",
            "XDG_CONFIG_HOME": directory + "/config", "XDG_STATE_HOME": directory + "/state",
        }):
            general = Manager(provision=Mock(), prepare=Mock())
            stable_checkout = os.environ.get("LWT_GENERAL_SOURCE")
            if stable_checkout:
                subprocess.run(
                    [sys.executable, "-c",
                     "from pathlib import Path; from manager_core import Manager; "
                     "import sys; Manager(provision=lambda *args: None).bootstrap(Path(sys.argv[1]), ['super-copy'])",
                     stable_checkout],
                    env={**os.environ, "PYTHONPATH": str(Path(stable_checkout) / "support")},
                    check=True, cwd=stable_checkout,
                )
            else:
                general.bootstrap(ROOT, ["super-copy"])
            state = general.state()
            active = general.current.readlink()
            general_entry = general.data / "applications/io.github.samvgamer.ToolkitManager.desktop"
            storage = Manager(stream="storage", provision=Mock(), prepare=Mock())
            storage.bootstrap(ROOT)
            self.assertEqual(set(storage.state()["apps"]), {"storage-manager", "super-storage"})
            result = subprocess.check_output([str(storage.bin / "ToolkitStorageManager"), "list"], text=True)
            self.assertIn("0.1.0-alpha", result)
            self.assertNotIn("super-copy", result)
            self.assertEqual((storage.root / "current/apps/super-storage/VERSION").read_text().strip(), "0.1.0-alpha")
            storage_entry = storage.data / "applications/io.github.samvgamer.SuperStorage.desktop"
            installed = storage_entry.read_bytes()
            subprocess.run([str(general.bin / "ToolkitManager"), "refresh-shortcuts"],
                           capture_output=True, check=True)
            self.assertEqual(storage_entry.read_bytes(), installed)
            self.assertTrue((storage.bin / "SuperStorage").is_file())
            registered = general_entry.stat().st_ino

            candidate = Path(directory) / "checkout"
            candidate.mkdir()
            for name in ("support", "tools", "manager-bin", "super-storage"):
                shutil.copytree(ROOT / name, candidate / name, ignore=shutil.ignore_patterns("__pycache__"))
            (candidate / "super-storage/VERSION").write_text("0.1.1-alpha\n")

            @contextmanager
            def fetch(channel, *, timeout):
                if channel != "storage-development":
                    raise ValueError("No published release.")
                yield candidate, "a" * 40
            storage.fetch = fetch
            storage.change(None)
            self.assertEqual(storage.state()["apps"]["super-storage"]["version"], "0.1.1-alpha")
            storage.restore(["super-storage"], rollback=True)
            self.assertEqual(storage.state()["apps"]["super-storage"]["version"], "0.1.0-alpha")
            with self.assertRaisesRegex(ValueError, "unavailable on Stable"):
                storage.change({"super-storage": "stable"})
            with self.assertRaisesRegex(ValueError, "different Toolkit stream"):
                general.change({"super-storage": "storage-development"})
            saved = Path(directory) / "protected-output"
            saved.write_text("retain")
            storage.remove()
            self.assertFalse((storage.bin / "SuperStorage").is_symlink())
            self.assertEqual(saved.read_text(), "retain")
            self.assertEqual(general.state(), state)
            self.assertEqual(general.current.readlink(), active)
            self.assertEqual(general_entry.stat().st_ino, registered)


if __name__ == "__main__":
    unittest.main(verbosity=2)
