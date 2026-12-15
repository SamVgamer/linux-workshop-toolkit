"""Read-only backend observations and conservative boot topology."""

from collections import defaultdict
import ctypes as C
from dataclasses import dataclass, replace
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from inventory import BlockDevice, discover


BOOT_MOUNTS = frozenset(("/", "/boot", "/boot/efi", "/efi", "/usr"))
CREATE_LEVELS = {"RAID0 · stripe": "raid0", "RAID1 · mirror": "raid1",
                 "RAID5 · single parity": "raid5", "RAID6 · dual parity": "raid6",
                 "RAID10 · two near copies": "raid10"}
PARITY_LEVELS = frozenset(("raid5", "raid6"))
PARITY_HELPER_VERSION = "0.5.1~alpha"
ZFS_LEVELS = {"Single disk": None, "Stripe": None, "Mirror": "mirror",
              "RAIDZ1": "raidz1", "RAIDZ2": "raidz2", "RAIDZ3": "raidz3"}
ZPOOL = Path("/usr/sbin/zpool")
CREATE_HELPER = Path("/usr/lib/super-storage/create-array")
MD_UUID_ALIAS = re.compile(r"/dev/disk/by-id/md-uuid-[a-fA-F0-9:]{32,40}")


FILESYSTEMS = frozenset(("ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "vfat", "exfat", "ntfs", "iso9660", "udf"))
UDISKS = "org.freedesktop.UDisks2"
BLOCK = UDISKS + ".Block"
FILESYSTEM = UDISKS + ".Filesystem"


def raid_member_identity(device):
    return [device.path, device.major_minor, device.size_bytes, device.wwn,
            device.serial, list(device.stable_paths), device.disk_sequence]


def valid_array_name(name):
    return isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,23}", name) is not None


def creation_available():
    try:
        return CREATE_HELPER.is_file() and all(path.lstat().st_uid == 0 and not path.lstat().st_mode & 0o022
                   and not path.is_symlink() for path in (CREATE_HELPER, *CREATE_HELPER.parents))
    except OSError:
        return False


def helper_at_least(minimum):
    if not creation_available():
        return False
    result = subprocess.run(["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Status}\t${Version}",
                             "super-storage-raid-helper"], capture_output=True, text=True)
    state, _, version = result.stdout.strip().partition("\t")
    return state == "installed" and subprocess.run(
        ["/usr/bin/dpkg", "--compare-versions", version, "ge", minimum], capture_output=True,
    ).returncode == 0


def replacement_available():
    return helper_at_least("0.3.2~alpha")


def submit_array_plan(plan):
    if not creation_available():
        raise ValueError("Install the Super Storage RAID helper first.")
    result = subprocess.run(["/usr/bin/pkexec", "--disable-internal-agent", str(CREATE_HELPER)],
                            input=json.dumps(plan), text=True, capture_output=True)
    if result.returncode in (126, 127):
        raise PermissionError("Administrator authorization was cancelled or unavailable.")
    if result.returncode:
        raise OSError(result.stderr.strip() or "Array operation failed. Refresh the array list before retrying.")


def create_array(selected, layout, name, confirmation):
    if not valid_array_name(name) or confirmation != f"CREATE {name}" or layout not in CREATE_LEVELS:
        raise ValueError("Array name, layout or confirmation is invalid.")
    if CREATE_LEVELS[layout] in PARITY_LEVELS and not helper_at_least(PARITY_HELPER_VERSION):
        raise ValueError("Update the RAID helper in Storage Manager to create RAID5 or RAID6.")
    submit_array_plan({"schema": 1, "layout": layout, "name": name, "confirmation": confirmation,
                       "members": [raid_member_identity(device) for device in selected]})
    return f"Created /dev/md/{name}. Refresh the array list to review its state."


def valid_pool_name(name):
    return (isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,254}", name) is not None
            and not re.match(r"^(?:mirror|raidz|draid|spare|log|cache|special|dedup|replacing|c[0-9])",
                             name, re.IGNORECASE))


def zfs_creation_available():
    return ZPOOL.is_file() and helper_at_least("0.5.0~alpha")


def create_zfs_pool(selected, layout, name, confirmation):
    if (not valid_pool_name(name) or confirmation != f"CREATE POOL {name}"
            or layout not in ZFS_LEVELS):
        raise ValueError("Pool name, layout or confirmation is invalid.")
    if not zfs_creation_available():
        raise ValueError("Install OpenZFS tools and update the storage helper in Storage Manager.")
    submit_array_plan({"schema": 5, "layout": layout, "name": name, "confirmation": confirmation,
                       "members": [raid_member_identity(device) for device in selected]})
    return f"Created ZFS pool {name}."


@dataclass(frozen=True)
class FilesystemUsage:
    mount: str
    used: int
    available: int
    reserved: int


@dataclass(frozen=True)
class Array:
    device: str
    level: str | None
    state: str | None
    expected: int | None
    degraded: int | None
    members: tuple[str, ...]
    size: int | None = None
    sync_action: str | None = None
    sync_progress: tuple[int, int] | None = None
    device_number: str | None = None
    disk_sequence: int | None = None
    uuid_alias: str | None = None
    filesystems: tuple[FilesystemUsage, ...] = ()
    spares: tuple[str, ...] = ()
    sync_speed_kib: int | None = None
    has_mounted_filesystem: bool | None = None
    detected_filesystems: tuple[str, ...] = ()

    @property
    def sync_eta_seconds(self):
        if not self.sync_progress or not self.sync_speed_kib:
            return None
        done, total = self.sync_progress
        if done >= total:
            return None
        # mdraid measures progress in 512-byte sectors and speed in KiB/s.
        sectors_per_second = 2 * self.sync_speed_kib
        return (total - done + sectors_per_second - 1) // sectors_per_second


@dataclass(frozen=True)
class PoolMember:
    name: str
    depth: int
    state: str = ""
    counters: tuple[int, ...] = ()


@dataclass(frozen=True)
class PoolStatus:
    scan: str
    errors: str
    members: tuple[PoolMember, ...]


@dataclass(frozen=True)
class Pool:
    name: str
    guid: str
    size: int
    allocated: int
    free: int
    health: str
    status: PoolStatus | None = None


@dataclass(frozen=True)
class Snapshot:
    devices: tuple[BlockDevice, ...]
    boot_devices: frozenset[str]
    boot_observed: bool
    arrays: tuple[Array, ...]
    pools: tuple[Pool, ...]
    messages: tuple[str, ...]
    pool_message: str | None = None


@dataclass(frozen=True)
class RaidLayout:
    name: str
    capacity_bytes: int
    failures_tolerated: int
    protection_bytes: int
    unused_bytes: int


def raid_candidates(snapshot):
    """Identify drives for capacity planning using observed inventory only."""
    disks = device_view_roots(snapshot.devices)
    identities = defaultdict(set)
    for device in disks:
        for identity in (device.wwn, *device.stable_paths):
            if identity:
                identities[identity].add(device.major_minor)
    members = {member for array in snapshot.arrays for member in array.members}

    for device in disks:
        stable_ids = tuple(value for value in (device.wwn, *device.stable_paths) if value)
        if not snapshot.boot_observed:
            reason = "Boot storage could not be identified"
        elif device.major_minor in snapshot.boot_devices:
            reason = "Boot or root filesystem backing"
        elif device.mounts:
            reason = "Mounted or in use"
        elif Path(device.kernel_name or device.path).name in members:
            reason = "Existing mdraid member"
        elif device.partition_table or device.children or device.filesystem or device.uuid:
            reason = "Existing partitions, filesystem or storage metadata"
        elif device.read_only is not False or not device.size_bytes:
            reason = "Writable status or capacity unavailable, or drive is read-only"
        elif not stable_ids or any(len(identities[value]) > 1 for value in stable_ids):
            reason = "Stable drive identity missing or ambiguous"
        else:
            reason = None
        yield device, reason


def zfs_disk_alias(device):
    aliases = [entry for entry in device.stable_paths
               if Path(entry).parent == Path("/dev/disk/by-id")]
    if not aliases:
        return None
    return min(aliases, key=lambda path: (not Path(path).name.startswith("wwn-"), path))


def zfs_candidates(snapshot):
    for device, reason in raid_candidates(snapshot):
        if not reason and not zfs_disk_alias(device):
            reason = "No stable /dev/disk/by-id link for OpenZFS."
        yield device, reason


def repair_identity(array):
    return [array.device, array.device_number, array.disk_sequence, array.uuid_alias]


def repair_blocker(snapshot, array):
    if array.level != "raid1" or array.degraded != 1 or array.expected != 2 or len(array.members) != 1:
        return "Replacement requires a two-member RAID1 with exactly one attached member."
    if not snapshot.boot_observed or array.device_number in snapshot.boot_devices:
        return "The boot array or its backing storage cannot be changed."
    if (array.state not in {"active", "active-idle", "clean", "read-auto"}
            or array.sync_action != "idle"):
        return "The array must be active and idle before adding a replacement."
    if (not array.device_number or not array.disk_sequence or not array.uuid_alias
            or not MD_UUID_ALIAS.fullmatch(array.uuid_alias)):
        return "A stable array identity could not be verified."
    return None


def repair_candidates(snapshot, array):
    sizes = [device.size_bytes for device in walk(snapshot.devices)
             if Path(device.kernel_name or device.path).name in array.members and device.size_bytes]
    if sizes:
        for disk, reason in raid_candidates(snapshot):
            if reason is None and disk.size_bytes >= max(sizes) and disk.disk_sequence:
                yield disk


def replace_raid_member(array, disk, confirmation):
    if confirmation != f"REPLACE {disk.path}":
        raise ValueError("Replacement confirmation does not match the selected drive.")
    submit_array_plan({"schema": 2, "array": repair_identity(array), "replacement": raid_member_identity(disk),
                       "confirmation": confirmation})
    return f"Added {disk.path} to {array.device}. mdraid will report when a rebuild starts."


def deletion_blocker(snapshot, array):
    if not snapshot.boot_observed or array.device_number in snapshot.boot_devices:
        return "Boot storage is protected."
    if (not array.device_number or not array.disk_sequence or not array.uuid_alias
            or not MD_UUID_ALIAS.fullmatch(array.uuid_alias) or not re.fullmatch(r"/dev/md[0-9]+", array.device)):
        return "A stable array identity is unavailable."
    if (array.degraded != 0 or not array.expected or len(array.members) != array.expected
            or array.state not in {"active", "active-idle", "clean", "read-auto", "readonly"}
            or (array.sync_action != "idle" and (array.level != "raid0" or array.sync_action is not None))):
        return "Deletion requires an idle array with all expected members attached."
    roots = [device for device in walk(snapshot.devices) if device.major_minor == array.device_number]
    if not roots or any(device.mounts for device in walk(roots)):
        return "Unmount all filesystems on the array before deleting it."
    if any(child.kind != "part" for root in roots for child in walk(root.children)):
        return "Deactivate storage layered on the array before deleting it."
    return None


def deletion_members(snapshot, array):
    by_number = {device.major_minor: device for device in walk(snapshot.devices)
                 if Path(device.kernel_name or device.path).name in array.members}
    identities = []
    for member in array.members:
        matches = [device for device in by_number.values()
                   if Path(device.kernel_name or device.path).name == member]
        if len(matches) != 1 or not re.fullmatch(r"[a-zA-Z0-9_+-]+", member):
            raise ValueError("A member drive has an ambiguous kernel identity.")
        device = matches[0]
        sequence = disk_sequence(device)
        if (not sequence or device.read_only is not False or device.major_minor in snapshot.boot_devices
                or device.mounts or device.path != f"/dev/{member}"):
            raise ValueError(f"{device.path} is protected, read-only or cannot be identified.")
        identities.append([device.path, device.major_minor, sequence])
    return identities


def delete_array(snapshot, array):
    if not helper_at_least("0.4.3~alpha"):
        raise ValueError("Update the RAID helper in Storage Manager to delete arrays.")
    reason = deletion_blocker(snapshot, array)
    if reason:
        raise ValueError(reason)
    plan = {"schema": 4, "array": repair_identity(array), "members": deletion_members(snapshot, array),
            "confirmation": f"DELETE {array.device}", "remove_boot_mount": True}
    submit_array_plan(plan)
    return f"Deleted {array.device} and cleared its RAID member metadata."


def filesystem_creation_blocker(snapshot, array):
    if not snapshot.boot_observed or array.device_number in snapshot.boot_devices:
        return "Boot storage is protected."
    if (not array.device_number or not array.disk_sequence or not array.uuid_alias
            or not MD_UUID_ALIAS.fullmatch(array.uuid_alias) or not re.fullmatch(r"/dev/md[0-9]+", array.device)):
        return "A stable array identity is unavailable."
    if (array.level not in CREATE_LEVELS.values() or not array.expected or array.degraded != 0
            or len(array.members) != array.expected
            or array.state not in {"active", "active-idle", "clean"}
            or (array.sync_action != "idle" and (array.level != "raid0" or array.sync_action is not None))):
        return "The array must be healthy, writable and idle."
    roots = [device for device in walk(snapshot.devices) if device.major_minor == array.device_number]
    if not roots or any(device.children or device.mounts or device.filesystem or device.uuid
                        or device.partition_table or device.read_only is not False for device in roots):
        return "The array has existing storage, is mounted or is read-only."
    return None


def valid_filesystem_label(label):
    return isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,15}", label) is not None


def filesystem_helper_version(array):
    return PARITY_HELPER_VERSION if array.level in PARITY_LEVELS else "0.4.0~alpha"


def create_filesystem(array, label, confirmation):
    if not valid_filesystem_label(label) or confirmation != f"FORMAT {array.device}":
        raise ValueError("The ext4 label or confirmation is invalid.")
    if not helper_at_least(filesystem_helper_version(array)):
        raise ValueError("Update the RAID helper in Storage Manager to create filesystems.")
    submit_array_plan({"schema": 3, "array": repair_identity(array), "label": label, "confirmation": confirmation})
    return f"Created ext4 filesystem {label} on {array.device}."


def raid_layouts(sizes):
    """Estimate standard mdraid layouts using equal member sizes."""
    sizes = tuple(sizes)
    if len(sizes) < 2 or any(type(size) is not int or size <= 0 for size in sizes):
        return ()
    count = len(sizes)
    smallest = min(sizes)
    layouts = [("RAID1 · mirror", smallest, count - 1)]
    if count >= 3:
        layouts.append(("RAID5 · single parity", smallest * (count - 1), 1))
    if count >= 4:
        layouts.append(("RAID6 · dual parity", smallest * (count - 2), 2))
    member_bytes = smallest * count
    unused_bytes = sum(sizes) - member_bytes
    layouts.append(("RAID10 · two near copies", member_bytes // 2, 1))
    layouts.append(("RAID0 · stripe", member_bytes, 0))
    return tuple(RaidLayout(name, usable, failures, member_bytes - usable, unused_bytes)
                 for name, usable, failures in layouts)


def zfs_layouts(sizes):
    sizes = tuple(sizes)
    if not sizes or any(type(size) is not int or size <= 0 for size in sizes):
        return ()
    raw = sum(sizes)
    count = len(sizes)
    if count == 1:
        return (RaidLayout("Single disk", raw, 0, 0, 0),)
    smallest = min(sizes)
    equal_size = count * smallest
    unused = raw - equal_size
    layouts = [RaidLayout("Mirror", smallest, count - 1, equal_size - smallest, unused)]
    layouts.extend(RaidLayout(f"RAIDZ{parity}", (count - parity) * smallest, parity, parity * smallest, unused)
                   for parity in range(1, min(count, 4)))
    layouts.append(RaidLayout("Stripe", raw, 0, 0, 0))
    return tuple(layouts)


def walk(devices):
    for device in devices:
        yield device
        yield from walk(device.children)


def device_view_roots(devices, *, show_all=False):
    if show_all:
        return devices
    disks = {}
    for device in devices:
        if device.kind == "disk" and not re.fullmatch(
            r"(?:ram|zram)[0-9]+", Path(device.kernel_name or device.path).name
        ):
            disks.setdefault(device.major_minor, device)
    return tuple(disks.values())


def boot_protection(devices):
    parents = defaultdict(set)
    protected = set()
    root_observed = False
    for device in walk(devices):
        if BOOT_MOUNTS.intersection(device.mounts):
            protected.add(device.major_minor)
        root_observed |= "/" in device.mounts
        for child in device.children:
            parents[child.major_minor].add(device.major_minor)
    pending = list(protected)
    while pending:
        parent_ids = parents[pending.pop()] - protected
        protected.update(parent_ids)
        pending.extend(parent_ids)
    return frozenset(protected), root_observed


def stable_links(devices, by_id=Path("/dev/disk/by-id")):
    by_path = defaultdict(list)
    try:
        for entry in sorted(by_id.iterdir()):
            if entry.is_symlink():
                by_path[str(entry.resolve())].append(str(entry))
    except OSError:
        pass
    return tuple(_attach_links(device, by_path) for device in devices)


def _attach_links(device, by_path):
    return replace(device, stable_paths=tuple(by_path[device.path]),
                   children=tuple(_attach_links(child, by_path) for child in device.children))


def sysfs_value(path):
    try:
        return path.read_text().strip() or None
    except OSError:
        return None


def number(value):
    return int(value) if value and re.fullmatch(r"[0-9]+", value) else None


def md_arrays(devices, sys_root=Path("/sys/dev/block")):
    arrays = {}
    for device in walk(devices):
        if device.major_minor in arrays:
            continue
        if not re.fullmatch(r"[0-9]+:[0-9]+", device.major_minor):
            continue
        node = sys_root / device.major_minor
        md = node / "md"
        if not md.is_dir():
            continue
        try:
            members = tuple(sorted(entry.name for entry in (node / "slaves").iterdir()))
        except OSError:
            members = ()
        level = sysfs_value(md / "level")
        expected = number(sysfs_value(md / "raid_disks"))
        degraded = number(sysfs_value(md / "degraded"))
        if level == "raid0" and degraded is None and expected and len(members) == expected:
            # RAID0 normally lacks a degraded counter. Confirm all members first.
            degraded = 0
        sync_action = sysfs_value(md / "sync_action")
        fraction = re.fullmatch(r"(\d+)\s*/\s*(\d+)", sysfs_value(md / "sync_completed") or "")
        progress = tuple(map(int, fraction.groups())) if fraction else None
        if progress and (not progress[1] or progress[0] > progress[1]):
            progress = None
        sync_speed = number(sysfs_value(md / "sync_speed")) if progress else None
        if progress and sysfs_value(md / "sync_action") != sync_action:
            progress, sync_speed = None, None
        uuid_alias = next((link for link in device.stable_paths if MD_UUID_ALIAS.fullmatch(link)), None)
        spares = tuple(name for name in members
                       if "spare" in (sysfs_value(md / f"dev-{name}" / "state") or "").split(","))
        array_volumes = tuple(walk((device,)))
        arrays[device.major_minor] = Array(
            device.path, level, sysfs_value(md / "array_state"), expected, degraded, members,
            size=device.size_bytes, sync_action=sync_action, sync_progress=progress,
            device_number=device.major_minor, disk_sequence=number(sysfs_value(node / "diskseq")),
            uuid_alias=uuid_alias, spares=spares, sync_speed_kib=sync_speed,
            has_mounted_filesystem=any(mount.startswith("/") for volume in array_volumes
                                       for mount in volume.mounts),
            detected_filesystems=tuple(dict.fromkeys(
                f"{volume.filesystem} ({volume.label})" if volume.label else volume.filesystem
                for volume in array_volumes if volume.filesystem in FILESYSTEMS)))
    return tuple(arrays.values())


def md_filesystem_usage(array, devices):
    root = next((disk for disk in walk(devices) if disk.major_minor == array.device_number), None)
    if root is None:
        return ()
    return filesystem_usage(walk((root,)))


def filesystem_usage(devices):
    volumes = {}
    for device in devices:
        for mount in device.mounts:
            if not mount.startswith("/") or device.major_minor in volumes:
                continue
            try:
                fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
                try:
                    number = os.fstat(fd).st_dev
                    if f"{os.major(number)}:{os.minor(number)}" != device.major_minor:
                        continue
                    stats = os.fstatvfs(fd)
                finally:
                    os.close(fd)
            except OSError:
                continue
            if 0 <= stats.f_bavail <= stats.f_bfree <= stats.f_blocks and stats.f_blocks > 0 and stats.f_frsize > 0:
                volumes[device.major_minor] = FilesystemUsage(
                    mount, (stats.f_blocks - stats.f_bfree) * stats.f_frsize,
                    stats.f_bavail * stats.f_frsize, (stats.f_bfree - stats.f_bavail) * stats.f_frsize)
    return tuple(volumes.values())


def dashboard_scan(*, include_pools=True):
    snapshot = scan(include_pools=include_pools)
    return replace(snapshot, arrays=tuple(replace(array, filesystems=md_filesystem_usage(array, snapshot.devices))
                                         for array in snapshot.arrays))


def parse_pools(output):
    pools = []
    if output.strip() == "no pools available":
        return ()
    for row in output.splitlines():
        name, guid, size, allocated, free, health = row.split("\t")
        if not name or not re.fullmatch(r"[0-9]+", guid) or not health:
            raise ValueError("Invalid OpenZFS pool inventory.")
        counters = size, allocated, free
        if any(number(value) is None for value in counters):
            raise ValueError("Invalid OpenZFS capacity.")
        pools.append(Pool(name, guid, int(size), int(allocated), int(free), health))
    return tuple(pools)


POOL_MEMBER = re.compile(
    r"(.+?)\s+(ONLINE|DEGRADED|FAULTED|OFFLINE|UNAVAIL|REMOVED|AVAIL|INUSE|SUSPENDED)"
    r"(?:\s+(\d+)\s+(\d+)\s+(\d+))?(?:\s+.*)?$"
)
POOL_SECTIONS = {"logs", "cache", "spares", "special", "dedup"}


def parse_pool_status(output):
    reports = {}
    for section in re.split(r"(?m)^\s*pool:\s*", output)[1:]:
        name, _, body = section.partition("\n")
        scan_lines = []
        errors = ""
        members = []
        headings = False
        reading_scan = False
        levels = []
        role_depth = 0
        for line in body.splitlines():
            item = line.strip()
            if item.startswith("scan:"):
                scan_lines.append(item.partition(":")[2].strip())
                reading_scan = True
                continue
            if item == "config:":
                headings = True
                reading_scan = False
                continue
            if item.startswith("errors:"):
                errors = item.partition(":")[2].strip()
                break
            if reading_scan and item:
                scan_lines.append(item)
            if not headings or not item or item.split()[:2] == ["NAME", "STATE"]:
                continue
            raw = line.removeprefix("\t").expandtabs()
            indent = len(raw) - len(raw.lstrip())
            if item in POOL_SECTIONS:
                members.append(PoolMember(item.capitalize(), 0))
                levels = [indent]
                role_depth = 1
                continue
            match = POOL_MEMBER.fullmatch(item)
            if match is None:
                continue
            label, state, *counts = match.groups()
            if not levels:
                levels = [indent]
            if label == name.strip() and not members:
                continue
            while levels and indent < levels[-1]:
                levels.pop()
            if not levels or indent > levels[-1]:
                levels.append(indent)
            members.append(PoolMember(label, max(0, len(levels) - 2) + role_depth, state,
                                      tuple(map(int, counts)) if counts[0] is not None else ()))
        if members:
            reports[name.strip()] = PoolStatus(" ".join(scan_lines), errors, tuple(members))
    return reports


def query_zpool(*arguments):
    result = subprocess.run(
        [str(ZPOOL), *arguments],
        env={"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"},
        capture_output=True, text=True, timeout=8,
    )
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, result.args, stderr=result.stderr)
    return result.stdout


def imported_pools():
    # Enumerate only imported pools. Capacity remains useful if status is unavailable.
    pools = parse_pools(query_zpool("list", "-Hp", "-o", "name,guid,size,allocated,free,health"))
    if not pools:
        return pools
    try:
        status = parse_pool_status(query_zpool("status", "-Pp"))
    except (OSError, ValueError, subprocess.SubprocessError):
        status = {}
    return tuple(replace(pool, status=status.get(pool.name)) for pool in pools)


def scan(*, include_pools=True):
    devices = stable_links(discover())
    devices = tuple(replace(device, disk_sequence=disk_sequence(device)) if device.kind == "disk"
                    else device for device in devices)
    protected, root_observed = boot_protection(devices)
    messages = []
    if not root_observed:
        messages.append("Root backing devices could not be identified from this inventory.")
    pool_message = None
    pools = ()
    try:
        if include_pools:
            pools = imported_pools()
    except FileNotFoundError:
        pools = ()
        pool_message = "OpenZFS tools are unavailable. Install them from Storage Manager to inspect imported pools."
    except (ValueError, OSError, subprocess.SubprocessError):
        pools = ()
        pool_message = "OpenZFS pool inventory unavailable. Check that the ZFS kernel module is active."
    return Snapshot(devices, protected, root_observed, md_arrays(devices), pools, tuple(messages), pool_message)


def disk_sequence(device):
    node = Path("/sys/dev/block") / device.major_minor
    sequence = number(sysfs_value(node / "diskseq"))
    if sequence is None and device.kind == "part":
        sequence = number(sysfs_value(node.resolve().parent / "diskseq"))
    return sequence


def open_udisks_readonly(device):
    from gi.repository import Gio, GLib

    service = "org.freedesktop.UDisks2"
    block = service + ".Block"
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        (objects,) = bus.call_sync(
            service, "/org/freedesktop/UDisks2", "org.freedesktop.DBus.ObjectManager",
            "GetManagedObjects", None, None, Gio.DBusCallFlags.NONE, 5_000, None,
        ).unpack()
        number = os.makedev(*map(int, device.major_minor.split(":")))
        matches = [path for path, interfaces in objects.items()
                   if (properties := interfaces.get(block, {})).get("DeviceNumber") == number
                   and os.fsdecode(bytes(properties.get("Device", ())).rstrip(b"\0")) == device.path]
        if len(matches) != 1 or disk_sequence(device) != device.disk_sequence:
            raise ValueError("UDisks could not identify the same block device.")
        result, descriptors = bus.call_with_unix_fd_list_sync(
            service, matches[0], block, "OpenDevice",
            GLib.Variant("(sa{sv})", ("r", {"flags": GLib.Variant("i", os.O_EXCL | os.O_CLOEXEC)})),
            GLib.VariantType.new("(h)"), Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            120_000, None, None,
        )
        return descriptors.get(result.unpack()[0])
    except GLib.Error as error:
        name = Gio.DBusError.get_remote_error(error) or ""
        if name.startswith(service + ".Error.NotAuthorized"):
            raise PermissionError("Read-only authorization was cancelled, denied or unavailable.") from error
        raise OSError("UDisks could not open the drive for read-only inspection.") from error


@dataclass(frozen=True)
class Volume:
    device: BlockDevice
    protected: bool
    usage: tuple[FilesystemUsage, ...] = ()


def volumes(snapshot, *, measure=False):
    devices = {}
    pending = list(snapshot.devices)
    while pending:
        device = pending.pop()
        pending.extend(device.children)
        if device.kind in {"loop", "rom"} or re.fullmatch(
                r"/dev/(?:zram|ram)[0-9]+", device.kernel_name or device.path):
            continue
        if device.filesystem in FILESYSTEMS:
            devices.setdefault(device.major_minor, device)
    return tuple(
        Volume(replace(device, disk_sequence=disk_sequence(device)),
               not snapshot.boot_observed or device.major_minor in snapshot.boot_devices,
               filesystem_usage((device,)) if measure else ())
        for device in sorted(devices.values(), key=lambda item: item.path))


def volume_identity(device):
    return (device.path, device.major_minor, device.disk_sequence, device.filesystem, device.uuid)


def mount_blocker(volume, *, unmount):
    device = volume.device
    if volume.protected:
        return "Boot storage is protected."
    if not device.uuid or not device.disk_sequence:
        return "A stable filesystem identity is unavailable."
    if unmount and len(device.mounts) != 1:
        return "Unmount requires exactly one visible mount."
    if not unmount and device.mounts:
        return "This filesystem is already mounted."
    return None


def boot_mount_path(device):
    if (device.filesystem != "ext4" or not re.fullmatch(r"/dev/md[0-9]+", device.path)
            or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", device.uuid or "")):
        return None
    return Path("/srv") / f"super-storage-{device.uuid}"


def filesystem_action(volume, *, unmount=False, boot_mount=None):
    from gi.repository import Gio, GLib

    observed = volumes(scan(include_pools=False))
    selected = next((item for item in observed if volume_identity(item.device) == volume_identity(volume.device)), None)
    if selected is None or selected.device.mounts != volume.device.mounts:
        raise ValueError("The filesystem or its mount state changed. Refresh and select it again.")
    device = selected.device
    if boot_mount is None:
        reason = mount_blocker(selected, unmount=unmount)
        if reason:
            raise ValueError(reason)
    elif selected.protected or not device.disk_sequence or boot_mount_path(device) is None:
        raise ValueError("A verified non-boot ext4 array is required.")
    if sum(item.device.uuid == device.uuid for item in observed) != 1:
        raise ValueError("Multiple devices have the same filesystem UUID.")
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    try:
        (objects,) = bus.call_sync(
            UDISKS, "/org/freedesktop/UDisks2", "org.freedesktop.DBus.ObjectManager",
            "GetManagedObjects", None, None, Gio.DBusCallFlags.NONE, 5_000, None,
        ).unpack()
        number = os.makedev(*map(int, device.major_minor.split(":")))
        matches = [path for path, interfaces in objects.items() if FILESYSTEM in interfaces
                   and (block := interfaces.get(BLOCK, {})).get("DeviceNumber") == number
                   and block.get("IdUUID") == device.uuid and block.get("IdType") == device.filesystem
                   and os.fsdecode(bytes(block.get("Device", ())).rstrip(b"\0")) == device.path]
        if len(matches) != 1 or disk_sequence(device) != device.disk_sequence:
            raise ValueError("UDisks could not verify the same filesystem.")
        if boot_mount is not None:
            return configure_boot_mount(bus, matches[0], objects[matches[0]][BLOCK], device, boot_mount)
        options = {} if unmount or device.read_only is False else {"options": GLib.Variant("s", "ro")}
        result = bus.call_sync(UDISKS, matches[0], FILESYSTEM, "Unmount" if unmount else "Mount",
                               GLib.Variant("(a{sv})", (options,)), None,
                               Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, 120_000, None)
        return f"Unmounted {device.path}." if unmount else f"Mounted at {result.unpack()[0]}."
    except GLib.Error as error:
        raise OSError(str(error)) from error


def configure_boot_mount(bus, object_path, block, device, enable):
    from gi.repository import Gio, GLib

    target = boot_mount_path(device)
    options = "defaults,nosuid,nodev,nofail,x-systemd.device-timeout=10s,x-super-storage"
    spec = f"UUID={device.uuid}"
    def decode(value):
        return os.fsdecode(bytes(value).rstrip(b"\0"))

    entries = [details for kind, details in block.get("Configuration", ()) if kind == "fstab"]
    own = [entry for entry in entries if decode(entry.get("fsname", ())) == spec
           and decode(entry.get("dir", ())) == str(target)
           and "x-super-storage" in decode(entry.get("opts", ())).split(",")]
    if len(own) > 1:
        raise ValueError("Multiple Super Storage entries exist for this filesystem.")
    if not enable and not own:
        raise ValueError("Super Storage has no boot mount to remove for this filesystem.")
    if enable and own:
        return f"Boot mount already configured at {target}."
    if enable:
        if entries:
            raise ValueError("This filesystem already has a mount configuration.")
        if device.mounts and device.mounts != (str(target),):
            raise ValueError("Unmount this filesystem before setting a boot mount.")
        parent = target.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022:
            raise ValueError("The boot mount parent directory is unsafe.")
        if os.path.lexists(target):
            info = target.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or any(target.iterdir()):
                raise ValueError("The boot mount directory must be empty and root-owned.")
        # Also detect orphaned entries whose source is currently disconnected.
        result = subprocess.run(["/usr/bin/findmnt", "--fstab", "--mountpoint", str(target)],
                                capture_output=True, text=True, timeout=10)
        if result.returncode != 1 or result.stderr:
            raise ValueError("The boot mount path is already configured or could not be checked.")
        details = {"fsname": spec, "dir": str(target), "type": "ext4", "opts": options, "freq": 0, "passno": 2}
    else:
        details = {key: (decode(own[0][key]) if key in ("fsname", "dir", "type", "opts") else own[0][key])
                   for key in ("fsname", "dir", "type", "opts", "freq", "passno")}
    variants = {key: (GLib.Variant("i", value) if isinstance(value, int)
                      else GLib.Variant("ay", os.fsencode(value) + b"\0")) for key, value in details.items()}
    bus.call_sync(UDISKS, object_path, BLOCK, "AddConfigurationItem" if enable else "RemoveConfigurationItem",
                  GLib.Variant("((sa{sv})a{sv})", (("fstab", variants), {})), None,
                  Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, 120_000, None)
    return f"Boot mount configured at {target}." if enable else f"Boot mount removed for {device.path}."


def read_signatures(fd):
    """Probe the open descriptor directly, without reopening its device path."""
    library = C.CDLL("libblkid.so.1", use_errno=True)
    functions = (
        ("blkid_new_probe", [], C.c_void_p),
        ("blkid_free_probe", [C.c_void_p], None),
        ("blkid_probe_set_device", [C.c_void_p, C.c_int, C.c_int64, C.c_int64], C.c_int),
        ("blkid_probe_enable_superblocks", [C.c_void_p, C.c_int], C.c_int),
        ("blkid_probe_enable_partitions", [C.c_void_p, C.c_int], C.c_int),
        ("blkid_do_safeprobe", [C.c_void_p], C.c_int),
        ("blkid_probe_lookup_value", [C.c_void_p, C.c_char_p, C.POINTER(C.c_char_p),
                                       C.POINTER(C.c_size_t)], C.c_int),
    )
    for name, arguments, result in functions:
        function = getattr(library, name)
        function.argtypes, function.restype = arguments, result
    probe = library.blkid_new_probe()
    if not probe:
        raise OSError("Could not allocate the signature probe.")
    try:
        if (library.blkid_probe_set_device(probe, fd, 0, 0)
                or library.blkid_probe_enable_superblocks(probe, 1)
                or library.blkid_probe_enable_partitions(probe, 1)):
            raise OSError("Could not initialise the signature probe.")
        result = library.blkid_do_safeprobe(probe)
        if result == 1:
            return ()
        if result == -2:
            return ("ambiguous storage signatures",)
        if result != 0:
            raise OSError("The signature probe could not read the drive.")
        signatures = []
        for key in (b"TYPE", b"PTTYPE"):
            value, length = C.c_char_p(), C.c_size_t()
            if library.blkid_probe_lookup_value(probe, key, C.byref(value), C.byref(length)) == 0:
                signatures.append(C.string_at(value, length.value).rstrip(b"\0").decode("ascii", "replace"))
        return tuple(signatures) or ("unidentified storage signature",)
    finally:
        library.blkid_free_probe(probe)


def probe_signatures(device, *, authorize=open_udisks_readonly, inspect=read_signatures):
    path = Path(device.path)

    def same_device(node):
        return (stat.S_ISBLK(node.st_mode)
                and f"{os.major(node.st_rdev)}:{os.minor(node.st_rdev)}" == device.major_minor
                and device.disk_sequence is not None and disk_sequence(device) == device.disk_sequence)

    if path.parent != Path("/dev") or not same_device(path.lstat()):
        raise ValueError("Block device changed before the signature check.")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    except PermissionError:
        fd = authorize(device)
    try:
        if not same_device(os.fstat(fd)) or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY:
            raise ValueError("Read-only drive identity could not be verified.")
        signatures = inspect(fd)
        if not same_device(os.fstat(fd)):
            raise ValueError("Block device changed during the signature check.")
        return signatures
    finally:
        os.close(fd)


def raid_preflight(selected, layout, *, load=scan, probe=probe_signatures):
    """Check the selected layout and drives against live inventory."""
    selected = tuple(selected)
    if len(selected) < 2 or len({disk.major_minor for disk in selected}) != len(selected):
        raise ValueError("Select at least two distinct drives.")
    if layout not in {item.name for item in raid_layouts(disk.size_bytes for disk in selected)}:
        raise ValueError("The selected RAID layout needs a different set of drives.")
    return drive_preflight(selected, load=load, probe=probe, candidates=raid_candidates)


def zfs_preflight(selected, layout, *, load=scan, probe=probe_signatures):
    selected = tuple(selected)
    if len({disk.major_minor for disk in selected}) != len(selected):
        raise ValueError("Select distinct drives.")
    if layout not in {item.name for item in zfs_layouts(disk.size_bytes for disk in selected)}:
        raise ValueError("The selected ZFS layout needs a different set of drives.")
    return drive_preflight(selected, load=load, probe=probe, candidates=zfs_candidates)


def drive_preflight(selected, *, load, probe, candidates):
    fresh = {disk.major_minor: (disk, reason) for disk, reason in candidates(load())}
    findings = []
    for planned in selected:
        current, reason = fresh.get(planned.major_minor, (None, None))
        if current is None:
            reason = "Drive is missing or its device number changed."
        elif reason is None:
            if planned.disk_sequence is None or raid_member_identity(planned) != raid_member_identity(current):
                reason = "Drive identity changed or could not be verified. Refresh and reselect."
        findings.append((planned, current, reason))

    if any(reason for _, _, reason in findings):
        return tuple((planned.path, False, reason or "Signature check skipped because the selection changed or is in use.")
                     for planned, _, reason in findings)

    checks = []
    for planned, current, _ in findings:
        try:
            signatures = probe(current)
            if any(not isinstance(item, str) or not item for item in signatures):
                raise ValueError("Invalid signature type.")
        except PermissionError:
            checks.append((planned.path, False, "Read-only authorization was cancelled, denied or unavailable."))
        except OSError as error:
            detail = ("Drive is busy and could not be opened exclusively." if error.errno == errno.EBUSY
                      else error.strerror or str(error))
            checks.append((planned.path, False, f"Signature check unavailable. {detail}"))
        except subprocess.TimeoutExpired:
            checks.append((planned.path, False, "Signature check timed out."))
        except (KeyError, TypeError, ValueError):
            checks.append((planned.path, False, "Drive changed or its signature report could not be verified."))
        else:
            checks.append((planned.path, not signatures,
                           f"Existing signatures: {', '.join(dict.fromkeys(signatures))}." if signatures
                           else "Identity verified. No known signatures found."))
    return tuple(checks)
