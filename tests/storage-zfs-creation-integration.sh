#!/bin/bash
# Hosted disposable runner only. Each pool member is a newly allocated file-backed loop.
set -euo pipefail
[[ ${LWT_DISPOSABLE_STORAGE_VM:-0} == 1 && $(id -u) != 0 ]]

fixture=$(mktemp -d)
rule="/run/udev/rules.d/81-lwt-zfs-${fixture##*.}.rules"
pool=""
loops=()
cleanup() {
    if [[ -n "$pool" ]] && sudo zpool list -H -o name "$pool" >/dev/null 2>&1; then
        sudo zpool destroy "$pool" || true
    fi
    for loop in "${loops[@]}"; do sudo losetup -d "$loop" || true; done
    sudo rm -f -- "$rule"
    sudo udevadm control --reload
    rm -rf -- "$fixture"
}
trap cleanup EXIT
sudo install -d /run/udev/rules.d
for configuration in 'Single disk:1' 'Stripe:2' 'Mirror:2' 'RAIDZ1:3' 'RAIDZ2:4' 'RAIDZ3:4'; do
    layout=${configuration%:*}
    count=${configuration##*:}
    pool="lwt_${fixture##*.}_${layout%% *}"
    [[ ! -e "$rule" ]]
    if sudo zpool list -H -o name "$pool" >/dev/null 2>&1; then
        pool=""
        exit 1
    fi
    : > "$fixture/rules"
    for ((index=0; index<count; index++)); do
        image="$fixture/$pool-member-$index.img"
        truncate -s 192M "$image"
        loop="$(sudo losetup --partscan --find --show "$image")"
        loops+=("$loop")
        alias="$pool-$index"
        printf 'SUBSYSTEM=="block", KERNEL=="%s", SYMLINK+="disk/by-id/%s"\n' "${loop##*/}" "$alias" >> "$fixture/rules"
        printf 'SUBSYSTEM=="block", KERNEL=="%s", SYMLINK+="disk/by-id/%s-part1"\n' "${loop##*/}p1" "$alias" >> "$fixture/rules"
    done
    sudo install -m 0644 "$fixture/rules" "$rule"
    sudo udevadm control --reload
    for loop in "${loops[@]}"; do
        sudo udevadm trigger --action=change --settle "/sys/class/block/${loop##*/}"
    done

    sudo /usr/bin/python3 -I - "$fixture" "$pool" "$layout" "${loops[@]}" <<'PYTEST'
from dataclasses import replace
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

helper = runpy.run_path("/usr/lib/super-storage/create-array")
from backends import disk_sequence, raid_member_identity, scan, walk

fixture, name, layout, *paths = sys.argv[1:]
for index, raw in enumerate(paths):
    path = Path(raw)
    assert path.parent == Path("/dev") and path.name.startswith("loop")
    backing = Path("/sys/block") / path.name / "loop/backing_file"
    assert backing.read_text().strip() == str(Path(fixture) / f"{name}-member-{index}.img")
    assert (Path("/dev/disk/by-id") / f"{name}-{index}").resolve(strict=True) == path

def fixture_scan(*, include_pools=True):
    snapshot = scan(include_pools=include_pools)
    devices = {device.path: device for device in walk(snapshot.devices)}
    # Only the CI loop devices stand in for whole physical disks.
    disks = tuple(replace(devices[path], kind="disk", disk_sequence=disk_sequence(devices[path]))
                  for path in paths)
    return replace(snapshot, devices=disks, boot_devices=frozenset(), boot_observed=True)

selected = fixture_scan(include_pools=False).devices
plan = dict(schema=5, layout=layout, name=name, confirmation=f"CREATE POOL {name}",
            members=[raid_member_identity(disk) for disk in selected])
with patch.dict(helper["create_pool"].__globals__, {"scan": fixture_scan}):
    helper["create_pool"](plan)
PYTEST
    [[ $(sudo zpool list -H -o health "$pool") == ONLINE ]]
    [[ $(sudo zfs get -H -o value mounted "$pool") == no ]]
    case "$layout" in
        Mirror) sudo zpool status "$pool" | grep -F 'mirror-0' ;;
        RAIDZ*) sudo zpool status "$pool" | grep -F "${layout,,}-0" ;;
    esac
    sudo zpool destroy "$pool"
    pool=""
    for loop in "${loops[@]}"; do sudo losetup -d "$loop"; done
    loops=()
    sudo rm -f -- "$rule"
    sudo udevadm control --reload
    printf 'Created and inspected disposable %s.\n' "$layout"
done
