"""Recovery utilities: temporary directories, mocked devices and no physical writes."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import disk_clone as clone
import file_transfer as transfer
import image_unmount as unmount


def disk(path="/dev/sda", sequence=1, size=4096, sector=512, readonly=False):
    return {"path": path, "diskseq": sequence, "size": size, "sector": sector,
            "rdev": sequence, "readonly": readonly, "model": "Example",
            "serial": str(sequence), "wwn": ""}


class CloneTests(unittest.TestCase):
    def test_valid_pair(self):
        clone.check_pair(disk(), disk("/dev/sdb", 2, size=8192))

    def test_invalid_pairs(self):
        source = disk()
        for target in (
            source.copy(), disk("/dev/sdb", 1),
            disk("/dev/sdb", 2, size=2048),
            disk("/dev/sdb", 2, sector=4096),
            disk("/dev/sdb", 2, readonly=True),
            dict(disk("/dev/sdb", 2), serial=source["serial"]),
        ):
            with self.subTest(target=target), self.assertRaises(ValueError):
                clone.check_pair(source, target)

    def test_mounted_and_mapped_disks_refused(self):
        base = {"path": "/dev/sda", "type": "disk", "mountpoints": ["/"]}
        with self.assertRaises(ValueError):
            clone.identity(base)
        mapped = {"path": "/dev/sda", "type": "disk", "mountpoints": [],
                  "children": [{"type": "crypt", "path": "/dev/dm-0"}]}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "sda" / "holders").mkdir(parents=True)
            with self.assertRaises(ValueError):
                clone.identity(mapped, root)

    def test_disk_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "sda" / "holders").mkdir(parents=True)
            (root / "sda" / "diskseq").write_text("19\n")
            node = {"path": "/dev/sda", "type": "disk", "mountpoints": [None],
                    "size": 4096, "log-sec": 512, "ro": False, "maj:min": "8:0"}
            self.assertEqual(clone.identity(node, root)["diskseq"], 19)
            (root / "sda" / "holders" / "dm-0").touch()
            with self.assertRaises(ValueError):
                clone.identity(node, root)

    def test_complete_map_requires_exact_domain(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "clone.map"
            header = "# Mapfile\n0x1000 + 1\n"
            for text, expected in [
                ("0x0 0x1000 +\n", True),
                ("0x0 0x800 +\n0x800 0x800 +\n", True),
                ("0x0 0x800 +\n0x800 0x800 -\n", False),
                ("0x0 0x800 +\n", False),
                ("0x200 0xE00 +\n", False),
                ("0x0 0x2000 +\n", False),
            ]:
                path.write_text(header + text)
                self.assertEqual(clone.map_complete(path, 4096), expected, text)

    def test_changed_disk_rejected_before_open(self):
        source, target = disk(), disk("/dev/sdb", 2)
        with patch.object(clone.os, "geteuid", return_value=0), \
             patch.dict(os.environ, {"SUDO_UID": "1000", "SUDO_GID": "1000"}), \
             patch.object(clone, "inspect", return_value=dict(source, diskseq=99)), \
             patch.object(clone.os, "open") as opened:
            with self.assertRaises(ValueError):
                clone.worker([source, target])
            opened.assert_not_called()


class FileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.source.mkdir()
        self.target.mkdir()

    def verify(self):
        report = io.StringIO()
        counts = transfer.verify_tree(self.source, self.target, report)
        return counts, report.getvalue()

    def test_picker_labels_and_cancel(self):
        for title in ("Source", "Destination"):
            with self.subTest(title=title), patch.object(transfer, "graphical", return_value=True), \
                 patch.object(transfer.subprocess, "run", return_value=subprocess.CompletedProcess(
                     ["zenity"], 0, "/tmp/test folder\n")) as run:
                self.assertEqual(transfer.select_folder(title, "Select " + title), "/tmp/test folder")
                self.assertEqual(run.call_args.args[0],
                                 ["zenity", "--file-selection", "--directory", "--title=" + title])
                self.assertNotIn("stderr", run.call_args.kwargs)
        with patch.object(transfer, "graphical", return_value=True), \
             patch.object(transfer.subprocess, "run", return_value=subprocess.CompletedProcess(
                 ["zenity"], 1, "")):
            self.assertIsNone(transfer.select_folder("Source", "Select source"))

    def test_picker_failure_is_not_silent(self):
        with patch.object(transfer, "graphical", return_value=True), \
             patch.object(transfer.subprocess, "run", return_value=subprocess.CompletedProcess(
                 ["zenity"], 255, "")):
            with self.assertRaises(RuntimeError):
                transfer.select_folder("Source", "Select source")

    def test_matching_file_and_link(self):
        for root in (self.source, self.target):
            (root / "nested").mkdir()
            (root / "nested" / "doc.txt").write_text("sample")
            (root / "link").symlink_to("nested/doc.txt")
        counts, text = self.verify()
        self.assertEqual(counts["files"], 1)
        self.assertEqual(counts["links"], 1)
        self.assertEqual(counts["directories"], 1)
        self.assertEqual(counts["errors"] + counts["differences"], 0)
        self.assertIn("MATCH", text)

    def test_hash_size_missing_extra_and_link(self):
        for name, a, b in (("same-size", "abc", "abd"), ("size", "a", "longer")):
            (self.source / name).write_text(a)
            (self.target / name).write_text(b)
        (self.source / "missing").touch()
        (self.target / "extra").touch()
        (self.source / "link").symlink_to("missing")
        (self.target / "link").symlink_to("extra")
        counts, text = self.verify()
        self.assertEqual(counts["differences"], 5)
        for label in ("HASH:", "SIZE:", "MISSING:", "EXTRA:", "LINK:"):
            self.assertIn(label, text)

    def test_read_error_is_not_match(self):
        (self.source / "file").write_text("a")
        (self.target / "file").write_text("a")
        with patch.object(transfer, "sha256_file", side_effect=OSError("read error")):
            counts, text = self.verify()
        self.assertEqual(counts["errors"], 1)
        self.assertIn("read error", text)

    def test_reject_overlap_and_nonempty_target(self):
        (self.source / "child").mkdir()
        for target in (self.source, self.source / "child"):
            with self.assertRaises(ValueError):
                transfer.validate_folders(self.source, target)
        (self.target / ".existing").touch()
        with self.assertRaises(ValueError):
            transfer.validate_folders(self.source, self.target, copy=True)

    def test_reject_nested_mounts(self):
        with patch.object(transfer, "mounted_paths", return_value=[self.source / "nested"]):
            with self.assertRaises(ValueError):
                transfer.validate_folders(self.source, self.target)

    @unittest.skipUnless(shutil.which("rsync"), "rsync unavailable")
    def test_real_copy_to_empty_folder(self):
        (self.source / ".hidden").write_text("hidden")
        (self.source / "folder").mkdir()
        (self.source / "folder" / "file").write_text("hello")
        (self.source / "safe-link").symlink_to("folder/file")
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}), \
             patch.object(transfer, "dialog", side_effect=[True, False]):
            self.assertEqual(transfer.run_transfer(self.source, self.target), 0)
        counts, _ = self.verify()
        self.assertEqual(counts["differences"] + counts["errors"], 0)
        self.assertEqual(counts["files"], 2)
        self.assertEqual(counts["links"], 1)
        self.assertEqual((self.source / "folder" / "file").read_text(), "hello")
        with self.assertRaises(ValueError):
            transfer.validate_folders(self.source, self.target, copy=True)


class UnmountTests(unittest.TestCase):
    def test_only_owned_readonly_loops(self):
        objects = {}
        for i, uid, ro in ((0, 1000, True), (1, 0, True), (2, 1000, False), (3, 2000, True)):
            objects[str(i)] = {
                "org.freedesktop.UDisks2.Loop": {
                    "SetupByUID": uid, "BackingFile": list(b"/home/image.img\0")},
                "org.freedesktop.UDisks2.Block": {
                    "ReadOnly": ro, "Device": list(f"/dev/loop{i}\0".encode()),
                    "DeviceNumber": i},
            }
        self.assertEqual(set(unmount.owned_loops(objects, 1000)), {"/dev/loop0"})
        self.assertEqual(unmount.owned_loops(objects, 0), {})

    def test_detach_order_and_no_force(self):
        identity = {"backing": "/home/image.img", "number": 42}
        with patch.object(unmount, "same_loop", return_value=True), \
             patch.object(unmount, "inspect", side_effect=[
                 ["/dev/loop0p1"], ["/dev/loop0p1"], []]), \
             patch.object(unmount.subprocess, "run") as run:
            unmount.detach("/dev/loop0", identity)
        self.assertEqual(run.call_args_list[0].args[0],
                         ["udisksctl", "unmount", "--block-device", "/dev/loop0p1"])
        self.assertEqual(run.call_args_list[1].args[0],
                         ["udisksctl", "loop-delete", "--block-device", "/dev/loop0"])

    def test_changed_identity_refused(self):
        with patch.object(unmount, "list_loops", return_value={
                "/dev/loop0": {"backing": "different", "number": 3}}):
            with self.assertRaises(RuntimeError):
                unmount.same_loop("/dev/loop0", {"backing": "original", "number": 3})

    def test_busy_unmount_never_deletes(self):
        with patch.object(unmount, "same_loop", return_value=True), \
             patch.object(unmount, "inspect", return_value=["/dev/loop0p1"]), \
             patch.object(unmount.subprocess, "run",
                          side_effect=subprocess.CalledProcessError(1, "udisksctl")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                unmount.detach("/dev/loop0", {})
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
