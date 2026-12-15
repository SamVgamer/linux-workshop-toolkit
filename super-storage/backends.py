"""Read-only backend observations and conservative boot topology."""

from collections import defaultdict
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from inventory import BlockDevice, discover


BOOT_MOUNTS = frozenset(("/", "/boot", "/boot/efi", "/efi", "/usr"))


@dataclass(frozen=True)
class Array:
    device: str
    level: str | None
    state: str | None
    expected: int | None
    degraded: int | None
    members: tuple[str, ...]


@dataclass(frozen=True)
class Pool:
    name: str
    guid: str
    size: int
    allocated: int
    free: int
    health: str


@dataclass(frozen=True)
class Snapshot:
    devices: tuple[BlockDevice, ...]
    boot_devices: frozenset[str]
    boot_observed: bool
    arrays: tuple[Array, ...]
    pools: tuple[Pool, ...]
    messages: tuple[str, ...]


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
        arrays[device.major_minor] = Array(
            device.path, sysfs_value(md / "level"), sysfs_value(md / "array_state"),
            number(sysfs_value(md / "raid_disks")), number(sysfs_value(md / "degraded")), members)
    return tuple(arrays.values())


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


def imported_pools():
    # This command only enumerates already imported pools.
    result = subprocess.run(
        ["/usr/sbin/zpool", "list", "-Hp", "-o", "name,guid,size,allocated,free,health"],
        env={"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"},
        capture_output=True, text=True, timeout=8,
    )
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, result.args)
    return parse_pools(result.stdout)


def scan():
    devices = stable_links(discover())
    devices = tuple(replace(device, disk_sequence=disk_sequence(device)) if device.kind == "disk"
                    else device for device in devices)
    protected, root_observed = boot_protection(devices)
    messages = []
    if not root_observed:
        messages.append("Root backing devices could not be identified from this inventory.")
    try:
        pools = imported_pools()
    except FileNotFoundError:
        pools = ()
        messages.append("OpenZFS utilities are unavailable.")
    except (ValueError, OSError, subprocess.SubprocessError):
        pools = ()
        messages.append("OpenZFS pool inventory is unavailable for this user or system.")
    return Snapshot(devices, protected, root_observed, md_arrays(devices), pools, tuple(messages))


def disk_sequence(device):
    return number(sysfs_value(Path("/sys/dev/block") / device.major_minor / "diskseq"))


def probe_signatures(device):
    """List known signatures on the same block device without changing it."""
    path = Path(device.path)
    node = path.lstat()
    if (path.parent != Path("/dev") or not stat.S_ISBLK(node.st_mode)
            or f"{os.major(node.st_rdev)}:{os.minor(node.st_rdev)}" != device.major_minor
            or disk_sequence(device) != device.disk_sequence):
        raise ValueError("Block device changed before the signature check.")
    result = subprocess.run(
        ["/usr/sbin/wipefs", "--no-act", "--json", "--output", "TYPE", "--", str(path)],
        env={"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"},
        check=True, capture_output=True, text=True, timeout=5,
    )
    if disk_sequence(device) != device.disk_sequence:
        raise ValueError("Block device changed during the signature check.")
    signatures = json.loads(result.stdout)["signatures"]
    if not isinstance(signatures, list):
        raise ValueError("Unexpected signature report.")
    return tuple(row["type"] for row in signatures)


def raid1_preflight(selected, *, load=scan, probe=probe_signatures):
    """Check a RAID1 selection against live inventory. Never authorise a write."""
    selected = tuple(selected)
    if len(selected) < 2 or len({disk.major_minor for disk in selected}) != len(selected):
        raise ValueError("Select at least two distinct drives.")
    fresh = {disk.major_minor: (disk, reason) for disk, reason in raid_candidates(load())}
    findings = []
    for planned in selected:
        current, reason = fresh.get(planned.major_minor, (None, None))
        if current is None:
            reason = "Drive is missing or its device number changed."
        elif reason is None:
            original = (planned.path, planned.size_bytes, planned.wwn, planned.serial,
                        planned.stable_paths, planned.disk_sequence)
            now = (current.path, current.size_bytes, current.wwn, current.serial,
                   current.stable_paths, current.disk_sequence)
            if planned.disk_sequence is None or original != now:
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
        except (OSError, subprocess.CalledProcessError):
            checks.append((planned.path, False, "Could not read signatures with current permissions or tools."))
        except subprocess.TimeoutExpired:
            checks.append((planned.path, False, "Signature check timed out."))
        except (KeyError, TypeError, ValueError):
            checks.append((planned.path, False, "Drive changed or its signature report could not be verified."))
        else:
            checks.append((planned.path, not signatures,
                           f"Existing signatures: {', '.join(dict.fromkeys(signatures))}." if signatures
                           else "Identity verified. No known signatures found."))
    return tuple(checks)
