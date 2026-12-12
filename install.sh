#!/usr/bin/env bash
set -euo pipefail
umask 077
die() { printf "Installer: %s\n" "$*" >&2; exit 1; }
[[ $EUID -ne 0 ]] || die "Run bash install.sh as your normal user. Sudo will be requested for apt only."
command -v apt-get >/dev/null || die "This installer supports Ubuntu and compatible apt-based systems."
src=$(dirname "$(realpath -e -- "${BASH_SOURCE[0]}")")
root="${XDG_DATA_HOME:-$HOME/.local/share}/linux-workshop-toolkit"
cfg="${XDG_CONFIG_HOME:-$HOME/.config}/linux-workshop-toolkit"
state="${XDG_STATE_HOME:-$HOME/.local/state}/linux-workshop-toolkit"
bin="$HOME/.local/bin"
[[ $root == /* && $cfg == /* && $state == /* ]] || die "XDG directories must be absolute paths."
[[ ! -L $root ]] || die "Toolkit installation directory must not be a symlink."
[[ ! -e $root || ( -f $root/.lwt-install && $(cat "$root/.lwt-install") == "Linux Workshop Toolkit" ) ]] || die "Installation directory exists but is not marked as a toolkit installation: $root"
for directory in tools config support assets source .venv; do
    [[ ! -L $root/$directory ]] || die "Refusing symbolic-link installation subdirectory: $root/$directory"
done
[[ $src != "$root" ]] || die "Run the installer from an extracted repository or separate git checkout."
for file in VERSION config/organize.yaml tools/Tools tools/SuperCopy tools/SuperSort tools/SuperCompress tools/SuperRecovery tools/Sort tools/Rescue tools/Recover tools/Mount tools/DriveHealth tools/BatteryHealth tools/SystemInfo tools/MemoryInfo tools/DisplayInfo tools/USBInfo tools/SensorInfo tools/Clone tools/DataTransfer tools/Verify tools/Unmount tools/DriveTest tools/StressTest tools/CPUStressTest tools/GPUStressTest tools/CPUBenchmark tools/GPUBenchmark tools/StorageBenchmark tools/MemoryBenchmark tools/MemoryTest tools/KeyboardTest tools/ScreenTest tools/AudioTest tools/ToolsUpdate tools/ToolsRepair tools/ToolsVersion support/drive_health.py support/battery_health.py support/hardware_info.py support/file_transfer.py support/disk_clone.py support/image_unmount.py support/load_tests.py support/drive_test.py support/interactive_tests.py support/audio_test.py support/sensor_info.py support/benchmark_tests.py support/storage_benchmark.py support/memory_benchmark.py support/image_recover.py support/launcher.py support/integrated_views.py support/gui_bridge.py support/workflow_view.py support/desktop_entry.py support/super_copy.py support/super_transfer.py support/super_sort.py support/sort_rules.py support/suite_layout.py support/archive_backend.py support/archive_files.py support/archive_jobs.py support/desktop_context.py support/desktop_integration.py support/desktop_settings.py support/super_archive.py support/super_compress.py support/super_recovery.py support/super_recovery_imaging.py support/super_recovery_mount.py support/super_recovery_ui.py assets/lwt_nautilus.py assets/io.github.samvgamer.SuperCompress.svg assets/io.github.samvgamer.SuperRecovery.svg assets/io.github.samvgamer.SuperCopy.svg assets/io.github.samvgamer.SuperSort.svg assets/gui-bin/zenity assets/gui-bin/sudo assets/gui-bin/askpass assets/io.github.samvgamer.WorkshopToolkit.svg uninstall.sh; do
    [[ -f $src/$file ]] || die "Repository file missing: $file"
done
printf "\nLinux Workshop Toolkit %s - user installation\n\n" "$(cat "$src/VERSION")"
commands=() conflicts=()
for script in "$src/tools/"*; do
    [[ -f $script ]] || continue
    name=${script##*/}
    [[ $name =~ ^[A-Z][A-Za-z0-9]*$ ]] || continue
    if [[ $name != Tools ]] && ! grep -Eq "^# (Description|Alias): " "$script"; then continue; fi
    bash -n "$script" || die "Invalid script syntax: $name"
    commands+=("$name")
    target="$bin/$name"
    if [[ -e $target || -L $target ]]; then
        if [[ -L $target && $(readlink -- "$target") == "$root/tools/$name" ]]; then continue; fi
        [[ ! -d $target || -L $target ]] || die "A directory blocks command installation: $target"
        conflicts+=("$name")
    fi
done
backup=""
if (( ${#conflicts[@]} )); then
    printf "Existing commands will be backed up before replacement:\n"
    printf "  %s\n" "${conflicts[@]}"
    read -r -p "Type REPLACE to allow this, or press Enter to cancel: " answer || exit 0
    [[ $answer == REPLACE ]] || { echo "Cancelled. No changes made."; exit 0; }
fi
printf "\nInstalling Ubuntu dependencies (sudo required)...\n"
sudo apt-get update
sudo apt-get install -y gddrescue zenity udisks2 util-linux coreutils python3 python3-venv nano smartmontools git python3-gi gir1.2-gtk-4.0 pciutils dmidecode usbutils rsync stress-ng memtester pulseaudio-utils python3-gi-cairo vkmark vulkan-tools glmark2-x11 mesa-utils sysbench fio testdisk gcc libc6-dev gir1.2-vte-3.91 libarchive13t64 python3-nautilus
/usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Vte", "3.91"); from gi.repository import Gtk, Vte' || die "GTK 4 or VTE Python bindings are unavailable."
python3 -c "import sys; assert sys.version_info >= (3, 11), 'Python 3.11 or newer is required'" || die "Use Ubuntu 24.04 or newer."
[[ ! -L $root/assets/gui-bin ]] || die "Refusing symbolic-link GUI assets directory."
mkdir -p -- "$root/tools" "$root/config" "$root/support" "$root/assets/gui-bin" "$cfg" "$bin" "$state"
printf "Linux Workshop Toolkit\n" > "$root/.lwt-install"
printf "\nInstalling Organize in a private Python environment...\n"
python3 -m venv "$root/.venv"
"$root/.venv/bin/python" -m pip install "organize-tool==3.4.0"
"$root/.venv/bin/organize" --version

# Validate the bundled configuration before publishing commands.
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
mkdir "$temp/source" "$temp/output"
RECOVERY_SOURCE="$temp/source" RECOVERY_OUTPUT="$temp/output" \
    "$root/.venv/bin/organize" check "$src/config/organize.yaml"
install -m 644 -- "$src/config/organize.yaml" "$root/config/organize.yaml"
if [[ ! -e $cfg/organize.yaml && ! -L $cfg/organize.yaml ]]; then
    install -m 600 -- "$src/config/organize.yaml" "$cfg/organize.yaml"
else
    printf "Existing toolkit Organize configuration retained: %s\n" "$cfg/organize.yaml"
fi
for name in "${commands[@]}"; do
    install -m 755 -- "$src/tools/$name" "$root/tools/$name"
done
for module in "$src/support/"*.py; do
    [[ -f $module ]] || continue
    /usr/bin/python3 -c 'import ast, pathlib, sys; ast.parse(pathlib.Path(sys.argv[1]).read_text())' "$module" || die "Invalid Python module: $module"
    install -m 644 -- "$module" "$root/support/${module##*/}"
done
for icon in WorkshopToolkit SuperCopy SuperSort SuperCompress SuperRecovery; do install -m 644 -- "$src/assets/io.github.samvgamer.$icon.svg" "$root/assets/io.github.samvgamer.$icon.svg"; done
install -m 644 -- "$src/assets/lwt_nautilus.py" "$root/assets/lwt_nautilus.py"
for helper in zenity sudo askpass; do install -m 755 -- "$src/assets/gui-bin/$helper" "$root/assets/gui-bin/$helper"; done
install -m 644 -- "$src/VERSION" "$root/VERSION"
install -m 755 -- "$src/uninstall.sh" "$root/uninstall.sh"

if (( ${#conflicts[@]} )); then
    mkdir -p -- "$state/command-backups"
    backup=$(mktemp -d -- "$state/command-backups/$(date +%Y%m%d-%H%M%S)-XXXXXX")
    for name in "${conflicts[@]}"; do
        cp -a -- "$bin/$name" "$backup/$name" || die "Could not back up $name."
    done
    printf "Previous commands backed up to: %s\n" "$backup"
fi
for name in "${commands[@]}"; do
    target="$bin/$name"
    if [[ -L $target && $(readlink -- "$target") == "$root/tools/$name" ]]; then continue; fi
    # Replace only a command explicitly backed up above; do not remove a new collision.
    if [[ -e $target || -L $target ]]; then
        [[ -n $backup && ( -e $backup/$name || -L $backup/$name ) ]] || die "Unexpected command collision: $target"
        rm -- "$target"
    fi
    ln -s -- "$root/tools/$name" "$target"
done
# Preserve a local copy of the installer and its payload for ToolsRepair.
if [[ $(realpath -e -- "$src") != "$(realpath -m -- "$root/source")" ]]; then
    cache=$(mktemp -d -- "$root/.source-new-XXXXXX")
    mkdir -p -- "$cache/tools" "$cache/config" "$cache/support" "$cache/assets/gui-bin"
    install -m 644 -- "$src/VERSION" "$cache/VERSION"
    for icon in WorkshopToolkit SuperCopy SuperSort SuperCompress SuperRecovery; do install -m 644 -- "$src/assets/io.github.samvgamer.$icon.svg" "$cache/assets/io.github.samvgamer.$icon.svg"; done
    install -m 644 -- "$src/assets/lwt_nautilus.py" "$cache/assets/lwt_nautilus.py"
    for helper in zenity sudo askpass; do install -m 755 -- "$src/assets/gui-bin/$helper" "$cache/assets/gui-bin/$helper"; done
    install -m 755 -- "$src/install.sh" "$cache/install.sh"
    install -m 755 -- "$src/uninstall.sh" "$cache/uninstall.sh"
    install -m 644 -- "$src/config/organize.yaml" "$cache/config/organize.yaml"
    for name in "${commands[@]}"; do install -m 755 -- "$src/tools/$name" "$cache/tools/$name"; done
    for module in "$src/support/"*.py; do [[ ! -f $module ]] || install -m 644 -- "$module" "$cache/support/${module##*/}"; done
    previous=""
    if [[ -d $root/source ]]; then
        previous=$(mktemp -d -- "$root/.source-old-XXXXXX")
        mv -- "$root/source" "$previous/source"
    fi
    if ! mv -- "$cache" "$root/source"; then
        [[ -z $previous ]] || mv -- "$previous/source" "$root/source"
        die "Could not cache repair package."
    fi
    [[ -z $previous ]] || rm -rf -- "$previous"
fi
/usr/bin/python3 "$root/support/desktop_entry.py" install "$root" || printf "Application menu entry could not be registered; Tools --gui is still available.\n" >&2
/usr/bin/python3 "$root/support/desktop_integration.py" install "$root" || printf "Nautilus menus could not be registered.\n" >&2
printf "\nInstalled tools:\n"
"$bin/Tools" --list
printf "\nToolkit configuration: %s\n" "$cfg/organize.yaml"
printf "Uninstall: bash %q\n" "$root/uninstall.sh"
case ":$PATH:" in
    *":$bin:"*) printf "\nReady. Open Linux Workshop Toolkit, Super Copy, Super Sort, Super Compress or Super Recovery from your application menu, or type Tools, SuperCopy, SuperSort, SuperCompress or SuperRecovery. Use Tools --cli for the terminal menu.\n" ;;
    *) printf "\nTo enable commands in this terminal, run:\nexport PATH=\"\$HOME/.local/bin:\$PATH\"\nUbuntu normally adds this directory at your next login.\n" ;;
esac
