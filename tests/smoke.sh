#!/usr/bin/env bash
# Non-destructive smoke test: temporary sample files only, never physical drives.
set -euo pipefail
root=$(dirname "$(dirname "$(realpath -e -- "${BASH_SOURCE[0]}")")")
for script in "$root/install.sh" "$root/uninstall.sh" "$root/tools/"*; do bash -n "$script"; done
echo "Bash syntax passed."
listing=$(bash "$root/tools/Tools" --list)
for command in Rescue Recover Sort Mount DriveHealth BatteryHealth SystemInfo MemoryInfo DisplayInfo USBInfo SensorInfo Clone DataTransfer Verify Unmount DriveTest CPUStressTest GPUStressTest CPUBenchmark GPUBenchmark StorageBenchmark MemoryBenchmark MemoryTest KeyboardTest ScreenTest AudioTest; do
    grep -q "^$command " <<< "$listing"
done
/usr/bin/python3 "$root/tests/test_drive_health.py"
/usr/bin/python3 "$root/tests/test_battery_health.py"
/usr/bin/python3 "$root/tests/test_update_check.py"
/usr/bin/python3 "$root/tests/test_hardware_info.py"
/usr/bin/python3 "$root/tests/test_tools_menu.py"
/usr/bin/python3 "$root/tests/test_recovery_tools.py"
/usr/bin/python3 "$root/tests/test_hardware_tests.py"
/usr/bin/python3 "$root/tests/test_sensor_info.py"
/usr/bin/python3 "$root/tests/test_benchmark_tests.py"
/usr/bin/python3 "$root/tests/test_storage_benchmark.py"
/usr/bin/python3 "$root/tests/test_memory_recover.py"
/usr/bin/python3 "$root/tests/test_launcher.py"
/usr/bin/python3 "$root/tests/test_super_copy.py"
/usr/bin/python3 "$root/tests/test_super_sort.py"
! grep -q "^SuperSort " <<< "$listing"
[[ $(bash "$root/tools/SuperSort" --version) == "$(cat "$root/VERSION")" ]]
! grep -q "^SuperCopy " <<< "$listing"
[[ $(bash "$root/tools/SuperCopy" --version) == "$(cat "$root/VERSION")" ]]
! grep -q "^StressTest " <<< "$listing"
[[ -f $root/tools/StressTest ]]
for command in ToolkitManager ToolsUpdate ToolsRepair ToolsVersion; do
    [[ -x $root/manager-bin/$command ]]
    ! grep -q "^$command " <<< "$listing"
done
[[ $(bash "$root/tools/Tools" --version) == "$(cat "$root/VERSION")" ]]
printf "0\n" | bash "$root/tools/Tools" --cli >/dev/null
echo "Menu discovery and exit passed."
installed="${XDG_DATA_HOME:-$HOME/.local/share}/Linux-ToolKit/current/apps/workshop/.venv/bin/organize"
if [[ -x $installed ]]; then organize="$installed"; elif command -v organize >/dev/null; then organize=$(command -v organize); else
    echo "Organize not available; run install.sh and repeat the smoke test." >&2; exit 1
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export RECOVERY_SOURCE="$tmp/source" RECOVERY_OUTPUT="$tmp/output"
mkdir -p "$RECOVERY_SOURCE"/{A,B,AppData} "$RECOVERY_OUTPUT"
printf "first document\n" > "$RECOVERY_SOURCE/A/test.pdf"
printf "second document\n" > "$RECOVERY_SOURCE/B/test.pdf"
printf "image\n" > "$RECOVERY_SOURCE/A/photo.jpg"
printf "sheet\n" > "$RECOVERY_SOURCE/A/sheet.xlsx"
printf "excluded\n" > "$RECOVERY_SOURCE/AppData/excluded.pdf"
config="$root/config/organize.yaml"
"$organize" check "$config"
"$organize" sim "$config"
[[ -z $(find "$RECOVERY_OUTPUT" -mindepth 1 -print -quit) ]]
"$organize" run "$config"
[[ -f $RECOVERY_SOURCE/A/test.pdf && -f $RECOVERY_SOURCE/B/test.pdf ]]
[[ -f $RECOVERY_OUTPUT/Pictures/photo.jpg && -f $RECOVERY_OUTPUT/Spreadsheets/sheet.xlsx ]]
[[ ! -e $RECOVERY_OUTPUT/Documents/excluded.pdf ]]
[[ $(find "$RECOVERY_OUTPUT/Documents" -maxdepth 1 -type f -name "*.pdf" | wc -l) -eq 2 ]]
grep -qx "first document" "$RECOVERY_OUTPUT/Documents/"*.pdf
grep -qx "second document" "$RECOVERY_OUTPUT/Documents/"*.pdf
echo "Sort simulation, copying, conflict renaming, exclusions and source preservation passed."
echo "Rescue still requires a separate spare-drive test; no block devices were accessed."
