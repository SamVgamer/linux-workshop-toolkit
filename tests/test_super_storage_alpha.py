"""Synthetic backend fixtures and an isolated Storage package lifecycle."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from itertools import groupby, islice
from pathlib import Path
import os
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "super-storage"), str(ROOT / "support")]
from backends import (
    Array, FilesystemUsage, Snapshot, boot_mount_path, boot_protection, device_view_roots,
    deletion_blocker, filesystem_creation_blocker, imported_pools, mount_blocker, volumes,
    md_arrays, md_filesystem_usage, open_udisks_readonly,
    parse_pool_status, parse_pools,
    probe_signatures, raid_preflight, raid_candidates, raid_layouts, raid_member_identity,
    read_signatures, repair_identity, scan, zfs_layouts, zfs_preflight,
)
from inventory import block_device
from manager_core import Manager, version_key
from manager_raid_helper import build_package, sealed_package


def node(path, kind, major_minor, **data):
    return dict(path=path, type=kind, **{"maj:min": major_minor}, **data)


class DiscoveryTests(unittest.TestCase):
    def test_replacement_blocks_boot_changed_or_undersized_devices(self):
        helper = runpy.run_path(str(ROOT / "super-storage/raid-create"))
        array = Array("/dev/md127", "raid1", "active", 2, 1, ("sda",), sync_action="idle",
                      device_number="9:127", disk_sequence=10,
                      uuid_alias="/dev/disk/by-id/md-uuid-01234567:89abcdef:01234567:89abcdef")
        attached = block_device(node("/dev/sda", "disk", "8:0", size=1000, ro=False, wwn="one"))
        candidate = replace(block_device(node("/dev/sdb", "disk", "8:16", size=1000, ro=False, wwn="two")),
                            disk_sequence=11)
        plan = dict(schema=2, array=repair_identity(array), replacement=raid_member_identity(candidate),
                    confirmation="REPLACE /dev/sdb")
        snapshot = Snapshot((attached, candidate), frozenset(), True, (array,), (), ())
        resolve = helper["resolve_repair"]
        self.assertEqual(resolve(plan, snapshot), (array, candidate))
        with self.assertRaisesRegex(ValueError, "boot"):
            resolve(plan, replace(snapshot, boot_devices=frozenset({"9:127"})))
        with self.assertRaisesRegex(ValueError, "identity changed"):
            resolve(plan, replace(snapshot, arrays=(replace(array, disk_sequence=90),)))
        with self.assertRaisesRegex(ValueError, "idle"):
            resolve(plan, replace(snapshot, arrays=(replace(array, sync_action="recover"),)))
        smaller = replace(candidate, size_bytes=999)
        with self.assertRaisesRegex(ValueError, "replacement"):
            resolve({**plan, "replacement": raid_member_identity(smaller)},
                    replace(snapshot, devices=(attached, smaller)))

    def test_filesystem_usage_is_bound_to_the_mounted_member(self):
        with tempfile.TemporaryDirectory() as mount:
            number = os.stat(mount).st_dev
            major_minor = f"{os.major(number)}:{os.minor(number)}"
            volume = block_device(node("/dev/md127", "raid1", major_minor, mountpoints=[mount]))
            array = Array(volume.path, "raid1", "clean", 2, 0, ("sda", "sdb"), device_number=major_minor)
            (usage,) = md_filesystem_usage(array, (volume,))
            self.assertEqual(usage.mount, mount)
            self.assertGreater(usage.used + usage.available + usage.reserved, 0)
            self.assertEqual(md_filesystem_usage(array, (replace(volume, mounts=()),)), ())
            self.assertEqual(md_filesystem_usage(replace(array, device_number="0:999"),
                                                  (replace(volume, major_minor="0:999"),)), ())

    def test_volume_operations_protect_boot_and_existing_array_data(self):
        os_volume = block_device(node("/dev/vda1", "part", "9:1", fstype="ext4", uuid="boot"))
        raid = block_device(node("/dev/md127", "raid1", "9:127", ro=False))
        array = Array(raid.path, "raid1", "clean", 2, 0, ("sda", "sdb"),
                      sync_action="idle", device_number=raid.major_minor, disk_sequence=9,
                      uuid_alias="/dev/disk/by-id/md-uuid-" + "a" * 32)
        snapshot = Snapshot((os_volume, raid), frozenset((os_volume.major_minor,)), True, (array,), (), ())
        self.assertIsNone(filesystem_creation_blocker(snapshot, array))
        self.assertIsNone(deletion_blocker(snapshot, array))
        mounted = replace(snapshot, devices=(os_volume, replace(raid, mounts=("/mnt/fixture",))))
        self.assertIn("Unmount", deletion_blocker(mounted, array))
        self.assertIn("Boot", deletion_blocker(replace(snapshot, boot_observed=False), array))
        self.assertTrue(deletion_blocker(snapshot, replace(array, degraded=1)))
        for unsafe in (replace(array, degraded=1), replace(array, sync_action="recover"),
                       replace(array, uuid_alias=None)):
            self.assertTrue(filesystem_creation_blocker(snapshot, unsafe))
        self.assertTrue(filesystem_creation_blocker(replace(snapshot, boot_observed=False), array))

        raid = replace(raid, filesystem="ext4", uuid="9c38e4e4-08da-4bb0-af9c-ded2023d93df")
        snapshot = replace(snapshot, devices=(os_volume, raid))
        self.assertIn("existing storage", filesystem_creation_blocker(snapshot, array))
        with patch("backends.disk_sequence", return_value=9):
            ready, protected = volumes(snapshot)
        self.assertIsNone(mount_blocker(ready, unmount=False))
        self.assertTrue(mount_blocker(protected, unmount=False))
        self.assertIn(raid.uuid, str(boot_mount_path(ready.device)))
        self.assertIsNone(boot_mount_path(protected.device))

    def test_array_deletion_refuses_manually_configured_mount(self):
        helper = runpy.run_path(str(ROOT / "super-storage/raid-create"))
        array_boot_mount = helper["array_boot_mount"]
        disk = block_device(node("/dev/md127", "raid1", "9:127", fstype="ext4",
                                 uuid="9c38e4e4-08da-4bb0-af9c-ded2023d93df"))
        array = Array(disk.path, "raid1", "clean", 2, 0, ("sda", "sdb"), device_number=disk.major_minor)
        snapshot = Snapshot((disk,), frozenset(), True, (array,), (), ())
        managed = f"{disk.path} {boot_mount_path(disk)}\n"
        with patch.object(subprocess, "run", return_value=Mock(
                returncode=0, stderr="", stdout=managed + f"{disk.path} /data/manual\n")):
            with self.assertRaisesRegex(ValueError, "manually configured"):
                array_boot_mount(snapshot, array)
        with patch.object(subprocess, "run", return_value=Mock(
                returncode=0, stderr="", stdout=managed + "/dev/unrelated /data/other\n")):
            self.assertEqual(array_boot_mount(snapshot, array).device.uuid, disk.uuid)

    def test_create_helper_rejects_boot_or_replaced_drives_and_whitelists_layouts(self):
        helper = runpy.run_path(str(ROOT / "super-storage/raid-create"))
        members = tuple(replace(block_device(node(f"/dev/sd{letter}", "disk", f"8:{index}",
                                                  size=1000, ro=False, wwn=letter)), disk_sequence=index + 1)
                        for index, letter in enumerate("ab"))
        plan = dict(schema=1, name="example", layout="RAID10 · two near copies",
                    confirmation="CREATE example", members=[raid_member_identity(disk) for disk in members])
        snapshot = Snapshot(members, frozenset(), True, (), (), ())
        resolve = helper["resolve_members"]
        self.assertEqual(resolve(plan, snapshot), members)
        with self.assertRaisesRegex(ValueError, "Boot"):
            resolve(plan, replace(snapshot, boot_devices=frozenset({members[0].major_minor})))
        with self.assertRaisesRegex(ValueError, "changed"):
            resolve(plan, replace(snapshot, devices=(replace(members[0], disk_sequence=100), members[1])))
        with self.assertRaisesRegex(ValueError, "configuration|confirmation"):
            resolve({**plan, "confirmation": "CREATE other"}, snapshot)
        for level in ("raid0", "raid1", "raid5", "raid6", "raid10"):
            args = helper["mdadm_command"]("example", level, ["/dev/disk/by-diskseq/1", "/dev/disk/by-diskseq/2"])
            self.assertIn(f"--level={level}", args)
            self.assertEqual("--layout=n2" in args, level == "raid10")
            self.assertFalse({"--force", "--run", "--assume-clean"}.intersection(args))

    def test_parity_creation_enforces_minimum_drive_counts(self):
        helper = runpy.run_path(str(ROOT / "super-storage/raid-create"))
        disks = tuple(replace(block_device(node(f"/dev/sd{letter}", "disk", f"8:{index * 16}",
                                                size=10**9, ro=False, wwn=letter)), disk_sequence=index)
                      for index, letter in enumerate("abcd", 1))
        for level, label, minimum in (("raid5", "RAID5 · single parity", 3),
                                      ("raid6", "RAID6 · dual parity", 4)):
            for count in (minimum - 1, minimum):
                selected = disks[:count]
                snapshot = Snapshot(selected, frozenset(), True, (), (), ())
                plan = dict(schema=1, name=level, layout=label, confirmation=f"CREATE {level}",
                            members=[raid_member_identity(disk) for disk in selected])
                if count < minimum:
                    with self.assertRaisesRegex(ValueError, "drive count"):
                        helper["resolve_members"](plan, snapshot)
                else:
                    self.assertEqual(helper["resolve_members"](plan, snapshot), selected)

    def test_zfs_pool_plans_require_stable_blank_non_boot_disks(self):
        helper = runpy.run_path(str(ROOT / "super-storage/raid-create"))
        disk = replace(block_device(node("/dev/sda", "disk", "8:0", size=10**9, ro=False)),
                       disk_sequence=1, stable_paths=("/dev/disk/by-id/wwn-fixture",))
        snapshot = Snapshot((disk,), frozenset(), True, (), (), ())
        plan = dict(schema=5, name="workshop", layout="Single disk", confirmation="CREATE POOL workshop",
                    members=[raid_member_identity(disk)])
        self.assertEqual(helper["resolve_members"](plan, snapshot), (disk,))
        with self.assertRaisesRegex(ValueError, "Boot"):
            helper["resolve_members"](plan, replace(snapshot, boot_devices=frozenset({"8:0"})))
        with self.assertRaisesRegex(ValueError, "layout"):
            helper["resolve_members"]({**plan, "layout": "Mirror"}, snapshot)
        with self.assertRaisesRegex(ValueError, "changed"):
            helper["resolve_members"](plan, replace(snapshot, devices=(replace(disk, disk_sequence=2),)))
        inspection = zfs_preflight((disk,), "Single disk", load=lambda: snapshot, probe=lambda _: ("zfs_member",))
        self.assertEqual(inspection, ((disk.path, False, "Existing signatures: zfs_member."),))
        self.assertEqual([row.name for row in zfs_layouts((100, 100, 120, 140))],
                         ["Mirror", "RAIDZ1", "RAIDZ2", "RAIDZ3", "Stripe"])
        args = helper["zpool_create_command"]("workshop", "Mirror", [disk.stable_paths[0]], dry_run=True)
        self.assertEqual(args[1:-1], ["create", "-n", "-m", "none", "-O", "canmount=off", "workshop", "mirror"])

    def test_raid1_preflight_blocks_reused_device_numbers_and_new_mounts(self):
        first, second = (replace(block_device(node(f"/dev/sd{letter}", "disk", f"8:{index}",
                                                    size=1000, ro=False, wwn=letter)), disk_sequence=index + 1)
                         for index, letter in enumerate("ab"))
        probe = Mock()
        for changed, explanation in ((replace(first, disk_sequence=10), "identity changed"),
                                     (replace(first, mounts=("/mnt/data",)), "Mounted"),
                                     (replace(first, disk_sequence=None), "identity changed")):
            with self.subTest(explanation=explanation):
                snap = Snapshot((changed, second), frozenset(), True, (), (), ())
                results = raid_preflight((first, second), "RAID1 · mirror", load=lambda: snap, probe=probe)
                self.assertFalse(any(ok for _, ok, _ in results))
                self.assertIn(explanation, results[0][2])
        probe.assert_not_called()
        with self.assertRaisesRegex(ValueError, "distinct drives"):
            raid_preflight((first, first), "RAID1 · mirror", load=Mock(), probe=probe)
        with self.assertRaisesRegex(ValueError, "different set of drives"):
            raid_preflight((first, second), "RAID6 · dual parity", load=Mock(), probe=probe)

    def test_raid1_preflight_reports_signatures_and_permission_failures(self):
        drives = tuple(replace(block_device(node(f"/dev/sd{letter}", "disk", f"8:{index}",
                                                 size=1000, ro=False, wwn=letter)), disk_sequence=index + 1)
                       for index, letter in enumerate("abc"))
        snap = Snapshot(drives, frozenset(), True, (), (), ())
        probe = Mock(side_effect=[(), ("linux_raid_member",), PermissionError()])
        checks = raid_preflight(drives, "RAID5 · single parity", load=lambda: snap, probe=probe)
        self.assertEqual(tuple(ok for _, ok, _ in checks), (True, False, False))
        self.assertIn("No known signatures", checks[0][2])
        self.assertIn("linux_raid_member", checks[1][2])
        self.assertIn("authorization", checks[2][2])

    def test_signature_probe_uses_only_the_authorised_readonly_descriptor(self):
        device = replace(block_device(node("/dev/sda", "disk", "8:0")), disk_sequence=7)
        metadata = Mock(st_mode=stat.S_IFBLK, st_rdev=os.makedev(8, 0))
        auth = Mock(return_value=51)
        inspect = Mock(return_value=("ext4",))
        with patch("backends.disk_sequence", return_value=7), patch.object(Path, "lstat", return_value=metadata), \
             patch("backends.os.open", side_effect=PermissionError), patch("backends.os.fstat", return_value=metadata), \
             patch("backends.fcntl.fcntl", return_value=os.O_RDONLY), patch("backends.os.close") as close:
            self.assertEqual(probe_signatures(device, authorize=auth, inspect=inspect), ("ext4",))
        auth.assert_called_once_with(device)
        inspect.assert_called_once_with(51)
        close.assert_called_once_with(51)

    @unittest.skipUnless(shutil.which("mkfs.ext4"), "requires mkfs.ext4 for a disposable image")
    def test_libblkid_reads_an_open_file_descriptor_without_modifying_it(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "disposable.img"
            with image.open("wb") as file:
                file.truncate(8 * 1024 * 1024)
            with image.open("rb") as file:
                self.assertEqual(read_signatures(file.fileno()), ())
            subprocess.run(["mkfs.ext4", "-q", "-F", str(image)], check=True)
            with image.open("rb") as file:
                image.unlink()
                self.assertEqual(read_signatures(file.fileno()), ("ext4",))

    def test_raid_planner_excludes_in_use_and_ambiguous_drives(self):
        devices = tuple(block_device(node(f"/dev/sd{index}", "disk", f"8:{index}",
                                          **{"ro": False, "size": 1000, **values}))
                        for index, values in enumerate((
                            {"mountpoints": ["/"], "wwn": "boot"}, {"wwn": "ready"},
                            {"wwn": "mounted", "mountpoints": ["/mnt/data"]}, {"wwn": "member"},
                            {"wwn": "partitioned", "pttype": "gpt"}, {"wwn": "signed", "fstype": "zfs_member"},
                            {"wwn": "shared"}, {"wwn": "shared"}, {}, {"wwn": "locked", "ro": True},
                        )))
        protected, observed = boot_protection(devices)
        array = Array("/dev/md0", "raid1", "active", 2, 0, ("sd3",))
        snapshot = Snapshot(devices, protected, observed, (array,), (), ())
        eligible = [device for device, reason in raid_candidates(snapshot) if reason is None]
        self.assertEqual(eligible, [devices[1]])
        self.assertTrue(all(reason for _, reason in raid_candidates(replace(snapshot, boot_observed=False))))

    def test_raid_estimates_for_unequal_sizes_and_odd_near_layout(self):
        self.assertEqual(raid_layouts((1000,)), ())
        self.assertEqual(raid_layouts((1000, 0)), ())
        layouts = {layout.name.split()[0]: (layout.capacity_bytes, layout.failures_tolerated,
                                            layout.protection_bytes, layout.unused_bytes)
                   for layout in raid_layouts((1000, 1500, 2000))}
        self.assertEqual(layouts, {"RAID1": (1000, 2, 2000, 1500), "RAID5": (2000, 1, 1000, 1500),
                                   "RAID10": (1500, 1, 1500, 1500), "RAID0": (3000, 0, 0, 1500)})
        raid6 = next(layout for layout in raid_layouts((1000, 1000, 1000, 1000))
                     if layout.name.startswith("RAID6"))
        self.assertEqual((raid6.capacity_bytes, raid6.failures_tolerated,
                          raid6.protection_bytes, raid6.unused_bytes), (2000, 2, 2000, 0))

    def test_drives_are_shown_by_default_and_full_topology_is_available(self):
        loop = block_device(node("/dev/loop0", "loop", "7:0", mountpoints=["/snap/core/1"]))
        disk = block_device(node("/dev/nvme0n1", "disk", "259:0", children=[
            node("/dev/nvme0n1p1", "part", "259:1", mountpoints=["/"])]))
        zram = block_device(node("/dev/zram0", "disk", "252:0", mountpoints=["[SWAP]"]))
        devices = (loop, disk, zram)
        self.assertEqual(device_view_roots((*devices, disk)), (disk,))
        self.assertEqual(device_view_roots(devices, show_all=True), devices)
        self.assertEqual(device_view_roots((loop,)), ())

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
                               ("raid_disks", "2"), ("degraded", "1"),
                               ("sync_action", "recover"), ("sync_completed", "200 / 681"), ("sync_speed", "2")):
                (md / key).write_text(value)
            (node_path / "slaves" / "loop0").mkdir(parents=True)
            array = block_device(node("/dev/md0", "raid1", "9:0", children=[
                node("/dev/md0p1", "part", "259:1", mountpoints=["/mnt/test"], fstype="ext4", label="Fixture"),
            ]))
            (actual,) = md_arrays([array, array], root)
            self.assertEqual((actual.level, actual.expected, actual.degraded), ("raid1", 2, 1))
            self.assertEqual(actual.members, ("loop0",))
            self.assertEqual((actual.sync_action, actual.sync_progress), ("recover", (200, 681)))
            self.assertEqual(actual.sync_eta_seconds, 121)
            self.assertTrue(actual.has_mounted_filesystem)
            self.assertEqual(actual.detected_filesystems, ("ext4 (Fixture)",))
            for speed in ("0", "none"):
                (md / "sync_speed").write_text(speed)
                (unmeasured,) = md_arrays([array], root)
                self.assertIsNone(unmeasured.sync_eta_seconds)
            (md / "level").write_text("raid0")
            (md / "degraded").unlink()
            (node_path / "slaves" / "loop1").mkdir()
            (md / "dev-loop1").mkdir()
            (md / "dev-loop1" / "state").write_text("spare,writemostly")
            (pending,) = md_arrays([array], root)
            self.assertEqual(pending.spares, ("loop1",))
            (stripe,) = md_arrays([array], root)
            self.assertEqual(stripe.degraded, 0)

    def test_zfs_counters_are_exact_and_missing_backend_is_explicit(self):
        (pool,) = parse_pools("archive\t18446744073709551615\t1000\t321\t679\tONLINE\n")
        self.assertEqual((pool.guid, pool.allocated, pool.free), ("18446744073709551615", 321, 679))
        with self.assertRaises(ValueError):
            parse_pools("archive\t1\t1G\t321\t679\tONLINE")
        with patch("backends.discover", return_value=()), patch("backends.imported_pools", side_effect=FileNotFoundError):
            snapshot = scan()
        self.assertFalse(snapshot.boot_observed)
        self.assertIn("OpenZFS tools are unavailable", snapshot.pool_message)

    def test_zfs_status_keeps_member_paths_and_health_separate_for_each_pool(self):
        status = """  pool: archive
 state: DEGRADED
  scan: resilver in progress
        18.00% done
config:

\tNAME                         STATE     READ WRITE CKSUM
\tarchive                      DEGRADED     0     0     0
\t  mirror-0                   DEGRADED     0     0     0
\t    /dev/disk/by-id/test a   ONLINE       0     0     2
\t    127555                   UNAVAIL      0     0     0  was /dev/sdb
\tspares
\t  /dev/disk/by-id/test-spare AVAIL

errors: No known data errors

  pool: work
 state: ONLINE
  scan: none requested
config:
\tNAME                         STATE     READ WRITE CKSUM
\twork                         ONLINE       0     0     0
\t  /dev/disk/by-id/test-other ONLINE       0     0     0
errors: No known data errors
"""
        reports = parse_pool_status(status)
        report = reports["archive"]
        self.assertEqual(report.scan, "resilver in progress 18.00% done")
        self.assertEqual(report.errors, "No known data errors")
        self.assertEqual([(row.name, row.depth, row.state, row.counters) for row in report.members], [
            ("mirror-0", 0, "DEGRADED", (0, 0, 0)),
            ("/dev/disk/by-id/test a", 1, "ONLINE", (0, 0, 2)),
            ("127555", 1, "UNAVAIL", (0, 0, 0)),
            ("Spares", 0, "", ()),
            ("/dev/disk/by-id/test-spare", 1, "AVAIL", ()),
        ])
        self.assertEqual(reports["work"].members[0].name, "/dev/disk/by-id/test-other")
        with patch("backends.query_zpool", side_effect=["archive\t123\t1000\t321\t679\tDEGRADED\n",
                                                         OSError("status unavailable")]):
            (pool,) = imported_pools()
        self.assertEqual(pool.allocated, 321)
        self.assertIsNone(pool.status)


@unittest.skipUnless(os.environ.get("LWT_STORAGE_GTK_TEST"), "requires a GTK display")
class StorageDashboardTests(unittest.TestCase):
    def test_udisks_requests_exclusive_read_only_access_for_matched_device(self):
        from gi.repository import Gio, GLib

        device = replace(block_device(node("/dev/sda", "disk", "8:0")), disk_sequence=7)
        path = "/org/freedesktop/UDisks2/block_devices/sda"
        bus = Mock()
        bus.call_sync.return_value.unpack.return_value = ({
            path: {"org.freedesktop.UDisks2.Block": {
                "Device": list(b"/dev/sda\0"), "DeviceNumber": os.makedev(8, 0),
            }},
        },)
        descriptors = Mock()
        descriptors.get.return_value = 51
        bus.call_with_unix_fd_list_sync.return_value = (GLib.Variant("(h)", (0,)), descriptors)
        with patch.object(Gio, "bus_get_sync", return_value=bus), patch("backends.disk_sequence", return_value=7):
            self.assertEqual(open_udisks_readonly(device), 51)
        arguments = bus.call_with_unix_fd_list_sync.call_args.args
        self.assertEqual(arguments[1:4], (path, "org.freedesktop.UDisks2.Block", "OpenDevice"))
        self.assertEqual(arguments[4].unpack(), ("r", {"flags": os.O_EXCL | os.O_CLOEXEC}))
        self.assertEqual(arguments[6], Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION)
        descriptors.get.assert_called_once_with(0)

    def test_devices_toggle_changes_rendered_rows(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk
        from dashboard import CAPACITY_SEGMENTS, CapacityBar, window_for
        from PIL import ImageGrab

        disk = block_device(node("/dev/nvme0n1", "disk", "259:0", model="Boot NVMe", serial="TEST-SERIAL", children=[
            node("/dev/nvme0n1p1", "part", "259:1", mountpoints=["/boot/efi"]),
            node("/dev/nvme0n1p2", "part", "259:2", mountpoints=["/"]),
        ]))
        loop = block_device(node("/dev/loop0", "loop", "7:0", mountpoints=["/snap/core/1"]))
        candidates = tuple(replace(block_device(node(path, "disk", number, ro=False, size=size, wwn=number)),
                                   stable_paths=(f"/dev/disk/by-id/wwn-{number}",))
                           for path, number, size in (("/dev/sda", "8:0", 10**12),
                                                      ("/dev/sdb", "8:16", 2 * 10**12)))
        devices = (loop, disk, *candidates)
        protected, observed = boot_protection(devices)
        pool = replace(parse_pools("archive\t123\t1000\t321\t679\tONLINE\n")[0],
                       status=parse_pool_status("  pool: archive\n  scan: none requested\nconfig:\n"
                                                "\tarchive ONLINE 0 0 0\n\t  /dev/test ONLINE 0 0 0\n"
                                                "errors: No known data errors\n")["archive"])
        degraded = Array("/dev/md127", "raid1", "read-auto", 2, 1, ("sdc",),
                         sync_action="recover", sync_progress=(240, 480), sync_speed_kib=1,
                         filesystems=(FilesystemUsage("/mnt/test", 400, 500, 100),))
        snapshot = Snapshot(devices, protected, observed, (degraded,), (pool,), ())
        pending = replace(degraded, filesystems=(), has_mounted_filesystem=False,
                          detected_filesystems=("ext4 (Workshop-test)",),
                          sync_action="idle", sync_progress=None,
                          members=("sdc", "sdd"), spares=("sdd",))
        load = Mock(return_value=replace(snapshot, arrays=(pending,)))
        app = Gtk.Application()
        app.register()
        verified = tuple((disk.path, True, "Drive identity verified.") for disk in candidates)
        review = Mock(side_effect=[(("/dev/sda", False, "Drive identity changed."),), verified, verified])
        create = Mock(return_value="Created /dev/md/test_array.")
        can_create = Mock(return_value=False)
        zfs_check = self.enterContext(patch("dashboard.zfs_preflight", return_value=verified[:1]))
        self.enterContext(patch("dashboard.zfs_creation_available", return_value=True))
        window = window_for(app, Gtk, Gdk, GLib, load=load, review=review, create=create, can_create=can_create)
        self.addCleanup(window.destroy)

        def widgets(parent):
            child = parent.get_first_child()
            while child is not None:
                yield child
                yield from widgets(child)
                child = child.get_next_sibling()

        stack = next(widget for widget in widgets(window) if isinstance(widget, Gtk.Stack))
        self.assertEqual(stack.get_visible_child_name(), "dashboard")
        pages = stack.get_pages()
        self.assertEqual([pages.get_item(index).get_title() for index in range(pages.get_n_items())],
                         ["Dashboard", "Array Creation", "Volume Management", "Shared Folders", "Devices"])
        stack.set_visible_child_name("devices")
        toggle = next(widget for widget in widgets(stack.get_visible_child()) if isinstance(widget, Gtk.CheckButton))
        rows = next(widget for widget in widgets(stack.get_visible_child()) if isinstance(widget, Gtk.ListBox))

        def names():
            return [widget.get_text() for widget in widgets(rows)
                    if isinstance(widget, Gtk.Label) and widget.has_css_class("heading")]

        context = GLib.MainContext.default()
        deadline = time.monotonic() + 3
        while not names() and time.monotonic() < deadline:
            if not context.iteration(False):
                time.sleep(0.01)
        self.assertEqual(names(), ["Boot NVMe", "/dev/sda", "/dev/sdb"])
        self.assertTrue(any("Boot or root filesystem backing" in widget.get_text()
                            for widget in widgets(rows) if isinstance(widget, Gtk.Label)))
        details = next(widget for widget in widgets(rows) if isinstance(widget, Gtk.Expander))
        self.assertFalse(details.get_expanded())
        self.assertIn("TEST-SERIAL", details.get_child().get_text())
        toggle.set_active(True)
        self.assertEqual(names(), ["/dev/loop0", "Boot NVMe", "/dev/nvme0n1p1",
                                   "/dev/nvme0n1p2", "/dev/sda", "/dev/sdb"])
        toggle.set_active(False)
        self.assertEqual(names(), ["Boot NVMe", "/dev/sda", "/dev/sdb"])
        stack.set_visible_child_name("dashboard")
        dashboard = stack.get_visible_child()
        array_rows = next(widget for widget in widgets(dashboard) if isinstance(widget, Gtk.ListBox))
        array_labels = [widget.get_text() for widget in widgets(array_rows)
                        if isinstance(widget, Gtk.Label)]
        self.assertIn("Degraded · 1 member unavailable", array_labels)
        self.assertIn("RAID1 · Auto-read-only\nAttached drives · /dev/sdc, /dev/sdd", array_labels)
        self.assertIn("Drive health · 1 of 2 drives available · 2 attached", array_labels)
        self.assertIn("Filesystem · ext4 (Workshop-test) · Unmounted", array_labels)
        self.assertIn("/dev/md127", array_labels)
        md_widgets = list(widgets(array_rows))
        self.assertEqual([widget.get_tooltip_text() for widget in md_widgets if isinstance(widget, CapacityBar)],
                         ["Available drives 1 · Unavailable drives 1", "Rebuild pending · Spare attached"])
        self.assertTrue(any(isinstance(widget, Gtk.Button) and widget.get_label() == "Replace missing member…"
                            and not widget.get_sensitive() for widget in md_widgets))
        stack.set_visible_child_name("creation")
        creation = next(widget for widget in widgets(stack.get_visible_child()) if isinstance(widget, Gtk.Stack))
        modes = creation.get_pages()
        self.assertEqual([modes.get_item(i).get_title() for i in range(modes.get_n_items())], ["RAID", "ZFS"])
        self.assertEqual(creation.get_visible_child_name(), "raid")
        creation.set_visible_child_name("zfs")
        zfs_page = creation.get_visible_child()
        zfs_drive = next(widget for widget in widgets(zfs_page) if isinstance(widget, Gtk.CheckButton))
        zfs_drive.set_active(True)
        single_label = next(widget for widget in widgets(zfs_page)
                            if isinstance(widget, Gtk.Label) and widget.get_text() == "Single disk")
        row = single_label.get_ancestor(Gtk.ListBoxRow)
        row.get_parent().select_row(row)
        zfs_preflight_button = next(widget for widget in widgets(zfs_page)
                                    if isinstance(widget, Gtk.Button) and widget.get_label() == "Run Single preflight")
        zfs_preflight_button.emit("clicked")
        create_pool_button = next(widget for widget in widgets(zfs_page)
                                  if isinstance(widget, Gtk.Button) and widget.get_label() == "Create pool…")
        deadline = time.monotonic() + 3
        while not create_pool_button.get_sensitive() and time.monotonic() < deadline:
            if not context.iteration(False):
                time.sleep(.01)
        zfs_check.assert_called_once_with(candidates[:1], "Single disk")
        self.assertTrue(create_pool_button.get_sensitive())
        create_pool_button.emit("clicked")
        pool_dialog = next(widget for widget in Gtk.Window.list_toplevels()
                           if widget.get_title() == "Create ZFS pool")
        name, phrase = (widget for widget in widgets(pool_dialog) if isinstance(widget, Gtk.Entry))
        accept = pool_dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT)
        name.set_text("workshop")
        self.assertFalse(accept.get_sensitive())
        phrase.set_text("I AGREE")
        self.assertTrue(accept.get_sensitive())
        pool_dialog.response(Gtk.ResponseType.CANCEL)
        creation.set_visible_child_name("raid")
        planner = creation.get_visible_child()
        checks = [widget for widget in widgets(planner) if isinstance(widget, Gtk.CheckButton)]
        self.assertEqual(len(checks), 2)
        excluded = next(widget for widget in widgets(planner) if isinstance(widget, Gtk.Expander))
        self.assertEqual(excluded.get_label(), "Excluded drives (1)")
        self.assertFalse(excluded.get_expanded())
        excluded.set_expanded(True)
        self.assertTrue(any(widget.get_text() == "Boot or root filesystem backing"
                            for widget in widgets(excluded) if isinstance(widget, Gtk.Label)))
        excluded.set_expanded(False)
        for check in checks:
            check.set_active(True)
        result = [widget.get_text() for widget in widgets(planner) if isinstance(widget, Gtk.Label)]
        self.assertIn("2 selected", result)
        self.assertIn("RAID1 · mirror", result)
        self.assertIn("RAID0 · stripe", result)
        self.assertIn("No redundancy", result)
        bars = [widget for widget in widgets(planner) if isinstance(widget, CapacityBar)]
        self.assertEqual([bar.parts for bar in bars],
                         [(10**12, 10**12, 10**12), (10**12, 10**12, 10**12), (2 * 10**12, 0, 10**12)])
        self.assertTrue(all("Unused" in bar.get_tooltip_text() for bar in bars))
        window.set_default_size(1000, 930)
        window.present()
        usable, protection, unused = (tuple(bytes.fromhex(color[1:])) for _, color in CAPACITY_SEGMENTS)

        def rendered_bars():
            screen = ImageGrab.grab().convert("RGB")
            pixels = iter(screen.getdata())
            patterns = set()
            for _ in range(screen.height):
                segments = tuple(color for color, group in groupby(islice(pixels, screen.width))
                                 if color in (usable, protection, unused)
                                 and sum(1 for _ in group) >= 100)
                patterns.add(segments)
            return patterns

        expected_patterns = {(usable, protection, unused), (usable, unused)}
        deadline = time.monotonic() + 5
        patterns = set()
        while time.monotonic() < deadline:
            while context.iteration(False):
                pass
            adjustment = planner.get_vadjustment()
            adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
            patterns = rendered_bars()
            if expected_patterns <= patterns:
                break
            time.sleep(0.05)
        self.assertTrue(expected_patterns <= patterns,
                        f"Expected mirror and stripe pixels in the mapped window, found {patterns}")
        preflight = next(widget for widget in widgets(planner)
                         if isinstance(widget, Gtk.Button) and widget.get_label() == "Run preflight")
        create_button = next(widget for widget in widgets(planner)
                             if isinstance(widget, Gtk.Button) and widget.get_label() == "Create array…")
        helper_link = next(widget for widget in widgets(planner) if isinstance(widget, Gtk.LinkButton))
        self.assertFalse(preflight.get_sensitive())
        self.assertFalse(create_button.get_visible())
        comparison = bars[-1].get_ancestor(Gtk.ListBox)
        comparison.select_row(comparison.get_row_at_index(2))
        self.assertEqual(preflight.get_label(), "Run RAID0 preflight")
        self.assertTrue(preflight.get_sensitive())
        self.assertTrue(create_button.get_visible())
        self.assertFalse(create_button.get_sensitive())
        self.assertTrue(helper_link.get_visible())

        def run_preflight():
            preflight.emit("clicked")
            deadline = time.monotonic() + 3
            while not preflight.get_sensitive() and time.monotonic() < deadline:
                if not context.iteration(False):
                    time.sleep(0.01)
            self.assertTrue(preflight.get_sensitive())

        run_preflight()
        review.assert_called_once_with(candidates, "RAID0 · stripe")
        self.assertTrue(any("RAID0 preflight blocked\n/dev/sda · Drive identity changed." == widget.get_text()
                            for widget in widgets(planner) if isinstance(widget, Gtk.Label)))
        run_preflight()
        self.assertFalse(create_button.get_sensitive())
        self.assertTrue(helper_link.get_visible())
        can_create.return_value = True
        comparison.unselect_all()
        comparison.select_row(comparison.get_row_at_index(2))
        self.assertFalse(create_button.get_sensitive())
        self.assertFalse(helper_link.get_visible())
        run_preflight()
        self.assertTrue(create_button.get_sensitive())
        create_button.emit("clicked")
        dialog = next(widget for widget in Gtk.Window.list_toplevels()
                      if isinstance(widget, Gtk.Dialog) and widget.get_title() == "Create RAID0 array")
        entries = [widget for widget in widgets(dialog) if isinstance(widget, Gtk.Entry)]
        accept = dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT)
        entries[0].set_text("test_array")
        self.assertFalse(accept.get_sensitive())
        entries[1].set_text("CREATE test_array")
        self.assertFalse(accept.get_sensitive())
        entries[1].set_text("i agree")
        self.assertTrue(accept.get_sensitive())
        dialog.response(Gtk.ResponseType.CANCEL)
        create.assert_not_called()
        checks[0].set_active(False)
        self.assertFalse(preflight.get_sensitive())
        self.assertFalse(any(isinstance(widget, CapacityBar) for widget in widgets(planner)))
        self.assertNotIn("RAID0 · stripe", [widget.get_text() for widget in widgets(planner)
                                          if isinstance(widget, Gtk.Label)])
        stack.set_visible_child_name("dashboard")
        load.return_value = snapshot
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            while context.iteration(False):
                pass
            md_widgets = list(widgets(array_rows))
            if any(isinstance(widget, Gtk.ProgressBar) and widget.get_fraction() == 0.5 for widget in md_widgets):
                break
            time.sleep(0.01)
        else:
            self.fail("mdraid did not refresh the rebuild progress automatically")
        self.assertIn("Rebuilding · 50.0% · ETA 2 min",
                      [widget.get_text() for widget in md_widgets if isinstance(widget, Gtk.Label)])
        self.assertTrue(any(isinstance(widget, CapacityBar) and widget.parts == (400, 500, 100)
                            for widget in md_widgets))
        self.assertEqual([widget.get_active() for widget in checks], [False, True])
        self.assertIn(preflight, list(widgets(planner)))
        stack.set_visible_child_name("volumes")
        self.assertIn("No supported filesystems or unformatted RAID arrays detected",
                      [widget.get_text() for widget in widgets(stack.get_visible_child())
                       if isinstance(widget, Gtk.Label)])
        stack.set_visible_child_name("dashboard")
        pool_details = next(widget for widget in widgets(stack.get_visible_child())
                            if isinstance(widget, Gtk.Expander))
        pool_details.set_expanded(True)
        pool_page = list(widgets(stack.get_visible_child()))
        self.assertIn("archive", [widget.get_text() for widget in pool_page if isinstance(widget, Gtk.Label)])
        self.assertTrue(any(widget.get_text().startswith("/dev/test · ONLINE")
                            for widget in pool_page if isinstance(widget, Gtk.Label)))
        self.assertTrue(any(widget.parts == (321, 679) for widget in pool_page if isinstance(widget, CapacityBar)))

    def test_format_and_replacement_accept_agreement_for_the_selected_device(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk
        from dashboard import window_for

        array_node = block_device(node("/dev/md127", "raid1", "9:127", ro=False))
        array = Array(array_node.path, "raid1", "clean", 2, 1, ("sda",),
                      device_number=array_node.major_minor, sync_action="idle")
        drives = tuple(block_device(node(f"/dev/sd{letter}", "disk", f"8:{index}", size=10**9))
                       for letter, index in (("b", 16), ("c", 32)))
        snapshot = Snapshot((array_node, *drives), frozenset(), True, (array,), (), ())
        format_volume = Mock(return_value="Formatted")
        repair = Mock(return_value="Replaced")
        self.enterContext(patch("dashboard.create_filesystem", format_volume))
        self.enterContext(patch("dashboard.filesystem_creation_blocker", return_value=None))
        self.enterContext(patch("dashboard.helper_at_least", return_value=True))
        self.enterContext(patch("dashboard.repair_blocker", return_value=None))
        self.enterContext(patch("dashboard.repair_candidates", return_value=drives))
        app = Gtk.Application(application_id="io.github.samvgamer.SuperStorageConfirmationTest")
        app.register()
        window = window_for(app, Gtk, Gdk, GLib, load=lambda: snapshot, repair=repair, can_repair=lambda: True)
        self.addCleanup(window.destroy)

        def widgets(parent):
            child = parent.get_first_child()
            while child is not None:
                yield child
                yield from widgets(child)
                child = child.get_next_sibling()

        def wait_until(condition):
            context = GLib.MainContext.default()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                while context.iteration(False):
                    pass
                if condition():
                    return
                time.sleep(0.01)
            self.fail("The dashboard did not finish the requested operation.")

        def buttons(parent, label):
            return [widget for widget in widgets(parent)
                    if isinstance(widget, Gtk.Button) and widget.get_label() == label]

        def open_dialog(page, label, title):
            stack.set_visible_child_name(page)
            wait_until(lambda: buttons(stack.get_visible_child(), label))
            buttons(stack.get_visible_child(), label)[0].emit("clicked")
            return next(dialog for dialog in Gtk.Window.list_toplevels() if dialog.get_title() == title)

        stack = next(widget for widget in widgets(window) if isinstance(widget, Gtk.Stack))
        dialog = open_dialog("volumes", "Create ext4 filesystem…", "Create ext4 filesystem")
        accept = dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT)
        label, phrase = (widget for widget in widgets(dialog) if isinstance(widget, Gtk.Entry))
        phrase.set_text("I AGREE")
        self.assertFalse(accept.get_sensitive())
        label.set_text("Test")
        self.assertTrue(accept.get_sensitive())
        dialog.response(Gtk.ResponseType.ACCEPT)
        refresh = buttons(window, "Refresh")[0]
        wait_until(lambda: refresh.get_sensitive() and format_volume.called)
        format_volume.assert_called_once_with(array, "Test", "FORMAT /dev/md127")

        dialog = open_dialog("dashboard", "Replace missing member…", "Replace member of /dev/md127")
        accept = dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT)
        select = next(widget for widget in widgets(dialog) if isinstance(widget, Gtk.DropDown))
        phrase = next(widget for widget in widgets(dialog) if isinstance(widget, Gtk.Entry))
        self.assertFalse(phrase.get_sensitive())
        select.set_selected(0)
        phrase.set_text("I AGREE")
        self.assertTrue(accept.get_sensitive())
        select.set_selected(1)
        self.assertEqual(phrase.get_text(), "")
        self.assertFalse(accept.get_sensitive())
        phrase.set_text("I AGREE")
        dialog.response(Gtk.ResponseType.ACCEPT)
        wait_until(lambda: refresh.get_sensitive() and repair.called)
        repair.assert_called_once_with(array, drives[1], "REPLACE /dev/sdc")


class StorageLifecycleTests(unittest.TestCase):
    def test_helper_updates_independently_and_refuses_downgrades(self):
        manager = Manager(stream="storage", provision=Mock())
        manager.locked = nullcontext
        version = (ROOT / "super-storage/VERSION").read_text().strip()
        manager.state = Mock(return_value={
            "apps": {"storage-manager": {"channel": "storage-development", "version": version}}, "history": {},
        })
        @contextmanager
        def fetch(channel):
            self.assertEqual(channel, "storage-development")
            yield ROOT, "fixture"
        manager.fetch = fetch
        expected = version.replace("-", "~")
        with patch("manager_core.helper_status", side_effect=[("installed", "0.2.7~alpha"), ("installed", expected)]), \
             patch("manager_core.install_package") as install:
            self.assertEqual(manager.manage_raid_helper(), f"RAID helper {expected} installed.")
            install.assert_called_once()
        with patch("manager_core.helper_status", return_value=("installed", "99.0.0")), \
             patch("manager_core.install_package") as install:
            self.assertIn("is newer than", manager.manage_raid_helper())
            install.assert_not_called()

    def test_update_all_checks_only_installed_system_tools_and_reports_partial_failure(self):
        manager = Manager(stream="storage", graphical=True)
        manager.locked = nullcontext
        manager.state = Mock(return_value={"apps": {"storage-manager": {}}, "history": {}})
        manager._manage_raid_helper = Mock(side_effect=OSError("fixture package error"))
        manager._change = Mock(side_effect=lambda _request, **options: (
            options["confirm"]({}) and {}))
        approve = Mock(return_value=True)
        with patch("manager_core.helper_status", return_value=("installed", "0.2.8~alpha")), \
             patch("manager_core.package_installed", return_value=True), \
             patch("manager_core.subprocess.run", return_value=Mock(returncode=0)) as run:
            with self.assertRaisesRegex(OSError, "RAID helper update failed"):
                manager.update_all(confirm=approve)
            approve.assert_called_once_with({}, ("RAID helper", "OpenZFS tools"))
            self.assertEqual([call.args[0] for call in run.call_args_list], [
                ["/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/apt-get", "update"],
                ["/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/apt-get", "install",
                 "-y", "--only-upgrade", "--no-remove", "zfsutils-linux"],
            ])
            manager._manage_raid_helper.reset_mock()
            run.reset_mock()
            approve.return_value = False
            self.assertEqual(manager.update_all(confirm=approve), "")
            manager._manage_raid_helper.assert_not_called()
            run.assert_not_called()

        with patch("manager_core.helper_status", return_value=("", "")), \
             patch("manager_core.package_installed", return_value=False), \
             patch("manager_core.subprocess.run") as run:
            self.assertEqual(manager.update_all(), "Applications are up to date.")
            manager._manage_raid_helper.assert_not_called()
            run.assert_not_called()

    def test_package_archive_cannot_be_changed_during_install_handoff(self):
        version = (ROOT / "super-storage/VERSION").read_text().strip()
        with tempfile.TemporaryDirectory() as output:
            archive = build_package(ROOT, version, Path(output))
            with sealed_package(archive) as descriptor:
                self.assertEqual(subprocess.check_output(
                    ["/usr/bin/dpkg-deb", "--field", descriptor, "Package", "Version"], text=True).splitlines(),
                    ["Package: super-storage-raid-helper", f"Version: {version.replace('-', '~')}"])
                with self.assertRaises(PermissionError):
                    with open(descriptor, "r+b") as stream:
                        stream.write(b"tampered")
                        stream.flush()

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
            version = (ROOT / "super-storage/VERSION").read_text().strip()
            self.assertIn(version, result)
            self.assertNotIn("super-copy", result)
            self.assertEqual((storage.root / "current/apps/super-storage/VERSION").read_text().strip(), version)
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
            major, minor, patch_level, _ = version_key(version)
            next_version = f"{major}.{minor}.{patch_level + 1}-alpha"
            (candidate / "super-storage/VERSION").write_text(next_version + "\n")

            @contextmanager
            def fetch(channel, *, timeout):
                if channel != "storage-development":
                    raise ValueError("No published release.")
                yield candidate, "a" * 40
            storage.fetch = fetch
            storage.change(None)
            self.assertEqual(storage.state()["apps"]["super-storage"]["version"], next_version)
            storage.restore(["super-storage"], rollback=True)
            self.assertEqual(storage.state()["apps"]["super-storage"]["version"], version)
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

    @unittest.skipUnless(os.environ.get("LWT_PREVIOUS_STORAGE_SOURCE"), "requires the published Storage 0.1.0 source")
    def test_previous_manager_updates_both_existing_desktop_entries(self):
        previous = Path(os.environ["LWT_PREVIOUS_STORAGE_SOURCE"])
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "HOME": directory, "XDG_DATA_HOME": directory + "/data",
            "XDG_CONFIG_HOME": directory + "/config", "XDG_STATE_HOME": directory + "/state",
        }):
            subprocess.run([sys.executable, "-c", """
from contextlib import contextmanager
from pathlib import Path
import sys
from manager_core import Manager

@contextmanager
def fetch(channel, *, timeout):
    assert channel == "storage-development"
    yield Path(sys.argv[1]), "a" * 40

storage = Manager(stream="storage", provision=lambda *args: None)
storage.bootstrap(Path.cwd())
storage.fetch = fetch
storage.change(None)
""", str(ROOT)], env={**os.environ, "PYTHONPATH": str(previous / "support")}, cwd=previous, check=True)
            storage = Manager(stream="storage")
            desktop = storage.data / "applications"
            manager_entry = desktop / "io.github.samvgamer.ToolkitStorageManager.desktop"
            storage_entry = desktop / "io.github.samvgamer.SuperStorage.desktop"
            self.assertIn("Name=Linux Toolkit Manager · Storage\n", manager_entry.read_text())
            self.assertIn("Icon=drive-harddisk-symbolic\n", storage_entry.read_text())
            command = storage.bin / "ToolkitStorageManager"
            subprocess.run([str(command), "refresh-shortcuts"], check=True)
            self.assertIn("Name=Storage Manager\n", manager_entry.read_text())
            icon = storage.root / "icons/io.github.samvgamer.SuperStorage.svg"
            self.assertIn(f"Icon={icon}\n", storage_entry.read_text())
            self.assertIn("<svg ", icon.read_text())
            self.assertEqual(len(list(desktop.glob("*.desktop"))), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
