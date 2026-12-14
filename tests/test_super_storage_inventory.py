"""Super Storage tests use synthetic lsblk output instead of host disks."""

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "super-storage"))
import inventory


def device(path, kind, number, **attributes):
    return {"path": path, "type": kind, "maj:min": number, **attributes}


class InventoryTests(unittest.TestCase):
    def test_discovery_retains_shared_raid_topology_and_all_mounts(self):
        raid = device("/dev/md0", "raid1", "9:0", size=8000, ro=False,
                      fstype="ext4", label="Archive", uuid="fixture",
                      mountpoints=["/srv/archive", None, "/mnt/archive"])
        members = [
            device("/dev/sda", "disk", "8:0", size=9000, ro=False, children=[raid]),
            device("/dev/sdb", "disk", "8:16", size=9000, ro=False, children=[raid]),
        ]
        response = subprocess.CompletedProcess([], 0, json.dumps({"blockdevices": members}), "")
        with patch.object(inventory.subprocess, "run", return_value=response) as command:
            first, second = inventory.discover()
        self.assertEqual(first.children, second.children)
        self.assertEqual(first.children[0].major_minor, "9:0")
        self.assertEqual(first.children[0].mounts, ("/srv/archive", "/mnt/archive"))
        self.assertEqual(first.children[0].size_bytes, 8000)
        self.assertEqual(command.call_args.args[0][0], "/usr/bin/lsblk")
        self.assertEqual(command.call_args.kwargs["timeout"], 10)

    def test_missing_metadata_is_unknown(self):
        entry = inventory.block_device(device("/dev/loop0", "loop", "7:0"))
        self.assertIsNone(entry.size_bytes)
        self.assertIsNone(entry.read_only)
        self.assertIsNone(entry.filesystem)
        self.assertEqual(entry.mounts, ())

    def test_invalid_payload_does_not_report_empty_storage(self):
        response = subprocess.CompletedProcess([], 0, '{"blockdevices":null}', "")
        with patch.object(inventory.subprocess, "run", return_value=response):
            with self.assertRaisesRegex(ValueError, "Invalid block-device inventory"):
                inventory.discover()


if __name__ == "__main__":
    unittest.main()
