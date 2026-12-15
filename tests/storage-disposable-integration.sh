#!/bin/bash
# Dedicated CI VM only. Every member is backed by a new disposable file.
set -euo pipefail
[[ ${LWT_DISPOSABLE_STORAGE_VM:-0} == 1 && $(id -u) != 0 ]]
fixture=$(mktemp -d)
array=""
mountpoint=""
loops=()
release_devices() {
    if [[ -n "$mountpoint" ]]; then sudo umount "$mountpoint" || true; fi
    mountpoint=""
    if [[ -n "$array" && -b "$array" ]]; then sudo mdadm --stop "$array" || true; fi
    for loop in "${loops[@]}"; do sudo losetup -d "$loop" || true; done
    loops=()
    array=""
}
cleanup() {
    release_devices
    rm -rf -- "$fixture"
}
verify_discovery() {
    PYTHONPATH=super-storage python3 - "$array" "$level" "$member_count" "$@" <<'PY'
from pathlib import Path
import sys
import time
from backends import scan

array, level, member_count, missing, *members = sys.argv[1:]
expected = {Path(member).name for member in members}
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    snapshot = scan()
    observed = next((row for row in snapshot.arrays if Path(row.device).resolve() == Path(array).resolve()), None)
    if observed is not None and observed.level == level and observed.degraded == int(missing):
        assert observed.expected == int(member_count)
        assert set(observed.members) == expected
        break
    time.sleep(.25)
else:
    raise SystemExit(f"Disposable {level} with {missing} unavailable members was not discovered.")
PY
}
trap cleanup EXIT
dd if=/dev/urandom of="$fixture/payload" bs=4096 count=1 status=none
expected="$(sha256sum "$fixture/payload" | cut -d' ' -f1)"
for level in raid0 raid1 raid5 raid6 raid10; do
    case "$level" in
        raid5) member_count=3 ;;
        raid6) member_count=4 ;;
        *) member_count=2 ;;
    esac
    name="lwt-${fixture##*.}-$level"
    array="/dev/md/$name"
    for ((index=1; index<=member_count; index++)); do
        image="$fixture/$level-$index.img"
        truncate -s 128M "$image"
        loops+=("$(sudo losetup --find --show "$image")")
    done
    [[ ! -e $array && "${loops[0]}" != "${loops[1]}" ]]
    sudo udevadm settle
    sudo /usr/bin/python3 -I - "$fixture" "$name" "$level" "${loops[@]}" <<'PY'
from dataclasses import replace
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

fixture, name, level, *paths = sys.argv[1:]
helper = runpy.run_path("/usr/lib/super-storage/create-array")
from backends import CREATE_LEVELS, Snapshot, disk_sequence, raid_member_identity, scan

for index, raw in enumerate(paths, 1):
    member = Path(raw)
    assert member.parent == Path("/dev") and member.name.startswith("loop")
    backing = Path("/sys/block") / member.name / "loop/backing_file"
    assert backing.read_text().strip() == str(Path(fixture) / f"{level}-{index}.img")

def fixture_scan():
    current = scan()
    devices = {device.path: device for device in current.devices}
    # Loop devices stand in for whole disks only inside this dedicated test VM.
    members = tuple(replace(devices[path], kind="disk", wwn=f"fixture-{path}",
                            disk_sequence=disk_sequence(devices[path])) for path in paths)
    return Snapshot(members, frozenset(), True, current.arrays, (), ())

members = fixture_scan().devices
created_links = []
try:
    for member in members:
        assert member.disk_sequence is not None
        link = Path("/dev/disk/by-diskseq") / str(member.disk_sequence)
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.is_symlink():
            link.symlink_to(member.path)
            created_links.append(link)
        assert link.resolve(strict=True) == Path(member.path)
    layout = next(label for label, value in CREATE_LEVELS.items() if value == level)
    plan = dict(schema=1, name=name, layout=layout, confirmation=f"CREATE {name}",
                members=[raid_member_identity(member) for member in members])
    with patch.dict(helper["create"].__globals__, {"scan": fixture_scan}):
        helper["create"](plan)
finally:
    for link in created_links:
        link.unlink(missing_ok=True)
PY
    sudo udevadm settle
    if [[ "$level" == raid5 || "$level" == raid6 ]]; then
        sudo mdadm --wait "$array" || true
    fi
    verify_discovery 0 "${loops[@]}"
    array_uuid="$(sudo mdadm --detail --export "$array" | sed -n 's/^MD_UUID=//p')"
    [[ -n $array_uuid ]]
    sudo dd if="$fixture/payload" of="$array" bs=4096 count=1 conv=fsync status=none
    sudo mdadm --wait "$array" || true
    sudo mdadm --stop "$array"
    sudo udevadm settle
    sudo mdadm --assemble --readonly "$array" --uuid="$array_uuid" "${loops[@]}"
    sudo udevadm settle
    [[ "$(sudo blockdev --getro "$array")" == 1 ]]
    actual="$(sudo dd if="$array" bs=4096 count=1 status=none | sha256sum | cut -d' ' -f1)"
    [[ "$actual" == "$expected" ]]
    printf 'Read-only reassembly of disposable %s preserved its payload checksum.\n' "$level"
    if [[ "$level" == raid5 || "$level" == raid6 ]]; then
        # Leave only the two required members available to this assembly.
        missing=$((member_count - 2))
        sudo mdadm --stop "$array"
        sudo udevadm settle
        sudo mdadm --assemble --readonly --run "$array" --uuid="$array_uuid" "${loops[@]:0:2}"
        sudo udevadm settle
        verify_discovery "$missing" "${loops[@]:0:2}"
        actual="$(sudo dd if="$array" bs=4096 count=1 status=none | sha256sum | cut -d' ' -f1)"
        [[ "$actual" == "$expected" ]]
        printf 'Degraded %s with %s unavailable members preserved its payload checksum.\n' "$level" "$missing"
        sudo mdadm --stop "$array"
        sudo udevadm settle
        sudo mdadm --assemble --readonly "$array" --uuid="$array_uuid" "${loops[@]}"
        sudo udevadm settle
        verify_discovery 0 "${loops[@]}"
    fi
    if [[ "$level" == raid1 ]]; then
        sudo mdadm --stop "$array"
        sudo losetup -d "${loops[1]}"
        loops=("${loops[0]}")
        sudo udevadm settle
        sudo mdadm --assemble --readonly --run "$array" --uuid="$array_uuid" "${loops[@]}"
        sudo udevadm settle
        [[ "$(sudo blockdev --getro "$array")" == 1 ]]
        verify_discovery 1 "${loops[@]}"
        actual="$(sudo dd if="$array" bs=4096 count=1 status=none | sha256sum | cut -d' ' -f1)"
        [[ "$actual" == "$expected" ]]
        printf '%s\n' "Degraded RAID1 reported one unavailable member and preserved its payload checksum."
        image="$fixture/raid1-replacement.img"
        truncate -s 128M "$image"
        loops+=("$(sudo losetup --find --show "$image")")
        sudo mdadm --readwrite "$array"
        sudo udevadm settle
        sudo /usr/bin/python3 -I - "$array" "$image" "${loops[@]}" <<'PY'
from dataclasses import replace
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

array_path, image, survivor, replacement = sys.argv[1:]
helper = runpy.run_path("/usr/lib/super-storage/create-array")
from backends import Snapshot, disk_sequence, raid_member_identity, repair_identity, scan, walk

path = Path(replacement)
assert path.parent == Path("/dev") and path.name.startswith("loop")
assert (Path("/sys/block") / path.name / "loop/backing_file").read_text().strip() == image

def fixture_scan():
    current = scan()
    array = next(row for row in current.arrays if Path(row.device).resolve() == Path(array_path).resolve())
    devices = {disk.path: disk for disk in walk(current.devices)}
    disks = tuple(replace(devices[member], kind="disk", wwn=f"fixture-{member}",
                          disk_sequence=disk_sequence(devices[member]))
                  for member in (survivor, replacement))
    return Snapshot(disks, frozenset(), True, (array,), (), ())

snapshot = fixture_scan()
(array,) = snapshot.arrays
assert array.members == (Path(survivor).name,) and array.degraded == 1
disk = snapshot.devices[1]
assert disk.disk_sequence is not None
link = Path("/dev/disk/by-diskseq") / str(disk.disk_sequence)
link.parent.mkdir(parents=True, exist_ok=True)
created = not link.is_symlink()
if created:
    link.symlink_to(disk.path)
try:
    assert link.resolve(strict=True) == path
    assert Path(array.uuid_alias).resolve(strict=True) == Path(array_path).resolve()
    plan = dict(schema=2, array=repair_identity(array), replacement=raid_member_identity(disk),
                confirmation=f"REPLACE {disk.path}")
    with patch.dict(helper["repair"].__globals__, {"scan": fixture_scan}):
        helper["repair"](plan)
finally:
    if created:
        link.unlink(missing_ok=True)
PY
        sudo mdadm --wait "$array" || true
        verify_discovery 0 "${loops[@]}"
        actual="$(sudo dd if="$array" bs=4096 count=1 status=none | sha256sum | cut -d' ' -f1)"
        [[ "$actual" == "$expected" ]]
        printf '%s\n' "The RAID1 replacement restored both members and preserved the payload checksum."

        sudo /usr/bin/python3 -I - "$array" "$(id -u)" <<'PYTEST'
from pathlib import Path
import runpy
import sys

helper = runpy.run_path("/usr/lib/super-storage/create-array")
from backends import repair_identity, scan

path = Path(sys.argv[1]).resolve(strict=True)
array = next(row for row in scan(include_pools=False).arrays if row.device == str(path))
plan = dict(schema=3, array=repair_identity(array), label="Workshop-test", confirmation=f"FORMAT {path}")
helper["format_filesystem"](plan, int(sys.argv[2]))
try:
    helper["format_filesystem"](plan, int(sys.argv[2]))
except ValueError as error:
    assert "existing storage" in str(error) or "signatures" in str(error), error
else:
    raise AssertionError("Formatting was allowed over an existing ext4 signature.")
PYTEST
        sudo udevadm settle
        sudo systemctl start udisks2
        observed_uuid="$(sudo blkid -s UUID -o value "$array")"
        mountpoint="/srv/super-storage-$observed_uuid"
        sudo /usr/bin/python3 -I - "$PWD/super-storage" "$array" <<'PYTEST'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from backends import filesystem_action, scan, volumes

array = str(Path(sys.argv[2]).resolve())
def get_volume():
    return next(item for item in volumes(scan(include_pools=False)) if item.device.path == array)
volume = get_volume()
assert volume.device.filesystem == "ext4" and volume.device.label == "Workshop-test", volume
assert filesystem_action(volume).startswith("Mounted at ")
assert get_volume().device.mounts
assert filesystem_action(get_volume(), unmount=True).startswith("Unmounted ")
assert not get_volume().device.mounts
assert filesystem_action(get_volume(), boot_mount=True).startswith("Boot mount configured ")
PYTEST
        unit="$(systemd-escape --path --suffix=mount "$mountpoint")"
        sudo systemctl daemon-reload
        start_mount() {
            if ! sudo systemctl start "$unit"; then
                sudo systemctl cat "$unit" || true
                sudo systemctl list-dependencies "$unit" || true
                sudo journalctl -b -n 80 --no-pager || true
                ls -l "/dev/disk/by-uuid/$observed_uuid" || true
                findmnt --fstab --mountpoint "$mountpoint" || true
                return 1
            fi
        }
        start_mount
        cp "$fixture/payload" "$mountpoint/checksum-payload"
        sudo systemctl stop "$unit"
        sudo mdadm --stop "$array"
        sudo udevadm settle
        sudo mdadm --assemble "$array" --uuid="$array_uuid" "${loops[@]}"
        sudo udevadm settle
        start_mount
        actual="$(sudo sha256sum "$mountpoint/checksum-payload" | cut -d' ' -f1)"
        [[ "$actual" == "$expected" ]]
        PYTHONPATH=super-storage python3 - "$array" "$mountpoint" <<'PY'
from pathlib import Path
import sys
from backends import dashboard_scan

array_path, mount = sys.argv[1:]
array = next(row for row in dashboard_scan().arrays if Path(row.device).resolve() == Path(array_path).resolve())
(usage,) = array.filesystems
assert usage.mount == mount and min(usage.used, usage.available) > 0, usage
print("The mounted disposable mirror reported allocated and available filesystem space.")
PY
        sudo systemctl stop "$unit"
        sudo /usr/bin/python3 -I - "$array" <<'PYTEST'
import errno
from pathlib import Path
import runpy
import subprocess
import sys
from unittest.mock import patch

helper = runpy.run_path("/usr/lib/super-storage/create-array")
from backends import boot_mount_path, deletion_members, repair_identity, scan, volumes

path = str(Path(sys.argv[1]).resolve(strict=True))
snapshot = scan(include_pools=False)
array = next(row for row in snapshot.arrays if row.device == path)
volume = next(volume for volume in volumes(snapshot) if volume.device.path == path)
target = boot_mount_path(volume.device)
plan = dict(schema=4, array=repair_identity(array), members=deletion_members(snapshot, array),
            confirmation=f"DELETE {path}", remove_boot_mount=True)
ioctl = helper["fcntl"].ioctl

def busy_on_stop(fd, command, *args):
    if command == helper["STOP_ARRAY"]:
        raise OSError(errno.EBUSY, "disposable busy fixture")
    return ioctl(fd, command, *args)

with patch.object(helper["fcntl"], "ioctl", busy_on_stop):
    try:
        helper["delete"](plan)
    except OSError as error:
        assert "could not be stopped" in str(error) and "could not be restored" not in str(error), error
    else:
        raise AssertionError("Deletion unexpectedly succeeded while the array was busy.")
subprocess.run(["findmnt", "--fstab", "--mountpoint", str(target)], check=True)
assert next(row for row in scan(include_pools=False).arrays if row.device == path)
PYTEST
    fi
    sudo /usr/bin/python3 -I - "$array" "${loops[@]}" <<'PYTEST'
from pathlib import Path
import runpy
import sys

helper = runpy.run_path("/usr/lib/super-storage/create-array")
from backends import deletion_members, repair_identity, scan

path = str(Path(sys.argv[1]).resolve(strict=True))
snapshot = scan(include_pools=False)
array = next(row for row in snapshot.arrays if row.device == path)
members = deletion_members(snapshot, array)
assert {member[0] for member in members} == set(sys.argv[2:])
plan = dict(schema=4, array=repair_identity(array), members=members, confirmation=f"DELETE {path}",
            remove_boot_mount=True)
helper["delete"](plan)
PYTEST
    if [[ "$level" == raid1 ]]; then
        ! findmnt --fstab --mountpoint "$mountpoint"
        sudo systemctl daemon-reload
        sudo rmdir "$mountpoint"
        mountpoint=""
    fi
    sudo udevadm settle
    for member in "${loops[@]}"; do
        if sudo mdadm --examine "$member"; then
            echo "A disposable RAID member still contains array metadata." >&2
            exit 1
        fi
    done
    if sudo mdadm --assemble "$array" --uuid="$array_uuid" "${loops[@]}"; then
        echo "The deleted array could still be reassembled." >&2
        exit 1
    fi
    printf 'Deleted disposable %s and confirmed it cannot be reassembled.\n' "$level"
    release_devices
done
