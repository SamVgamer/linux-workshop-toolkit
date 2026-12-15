#!/bin/bash
# Dedicated CI VM only. Every member is backed by a new disposable file.
set -euo pipefail
[[ ${LWT_DISPOSABLE_STORAGE_VM:-0} == 1 && $(id -u) != 0 ]]
fixture=$(mktemp -d)
array=""
loops=()
release_devices() {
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
    PYTHONPATH=super-storage python3 - "$array" "$level" "$@" <<'PY'
from pathlib import Path
import sys
import time
from backends import scan

array, level, missing, *members = sys.argv[1:]
expected = {Path(member).name for member in members}
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    snapshot = scan()
    observed = next((row for row in snapshot.arrays if Path(row.device).resolve() == Path(array).resolve()), None)
    if observed is not None and observed.level == level and observed.degraded == int(missing):
        assert observed.expected == 2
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
for level in raid0 raid1 raid10; do
    name="lwt-${fixture##*.}-$level"
    array="/dev/md/$name"
    for index in 1 2; do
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
    fi
    release_devices
done
