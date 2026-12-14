#!/bin/bash
# Only run on a dedicated CI VM. Create two disposable backing files and a mirror.
set -euo pipefail
[[ ${LWT_DISPOSABLE_STORAGE_VM:-0} == 1 && $(id -u) != 0 ]]
fixture=$(mktemp -d)
name="lwt-${fixture##*.}"
array="/dev/md/$name"
loops=()
cleanup() {
    if [[ -b "$array" ]]; then sudo mdadm --stop "$array" || true; fi
    for loop in "${loops[@]}"; do sudo losetup -d "$loop" || true; done
    rm -rf -- "$fixture"
}
trap cleanup EXIT
for index in 1 2; do
    image="$fixture/disk-$index.img"
    truncate -s 64M "$image"
    loops+=("$(sudo losetup --find --show "$image")")
done
[[ ! -e $array && "${loops[0]}" != "${loops[1]}" ]]
sudo mdadm --create "$array" --name="$name" --metadata=1.2 --level=1 --raid-devices=2 \
    --assume-clean --run "${loops[@]}"
sudo udevadm settle
PYTHONPATH=super-storage python3 - "$array" "${loops[@]}" <<'PY'
from pathlib import Path
import sys
import time
from backends import scan

array, *members = map(Path, sys.argv[1:])
expected = {member.name for member in members}
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    snapshot = scan()
    observed = next((row for row in snapshot.arrays if Path(row.device).resolve() == array.resolve()), None)
    if observed is not None and observed.level == "raid1" and observed.degraded == 0:
        assert observed.expected == 2
        assert set(observed.members) == expected
        print("Unprivileged discovery verified the disposable RAID1 and both members.")
        break
    time.sleep(.25)
else:
    raise SystemExit("Disposable RAID1 was not reported by unprivileged discovery.")
PY
