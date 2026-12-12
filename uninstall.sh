#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo "Run as your normal user, not with sudo." >&2; exit 1; }
root="${XDG_DATA_HOME:-$HOME/.local/share}/linux-workshop-toolkit"
cfg="${XDG_CONFIG_HOME:-$HOME/.config}/linux-workshop-toolkit"
state="${XDG_STATE_HOME:-$HOME/.local/state}/linux-workshop-toolkit"
bin="$HOME/.local/bin"
if [[ $root != /* || -L $root || ! -f $root/.lwt-install ]] || [[ $(cat "$root/.lwt-install") != "Linux Workshop Toolkit" ]]; then
    echo "No recognised toolkit installation found; nothing removed."
    exit 0
fi
printf "Remove toolkit programs from %s?\n" "$root"
printf "Your configuration, backups, recovery images and system dependencies will be retained.\n"
read -r -p "Type UNINSTALL to continue: " answer || exit 0
[[ $answer == UNINSTALL ]] || exit 0
for link in "$bin/"*; do
    [[ -L $link ]] || continue
    name=${link##*/}
    [[ $(readlink -- "$link") == "$root/tools/$name" ]] || continue
    rm -- "$link"
done
if [[ -f $root/support/desktop_entry.py ]]; then
    /usr/bin/python3 "$root/support/desktop_entry.py" remove "$root" || printf "Could not remove desktop entry; review the message above.\n" >&2
fi
if [[ -f $root/support/desktop_integration.py ]]; then
    /usr/bin/python3 "$root/support/desktop_integration.py" remove "$root" || printf "Could not remove Nautilus integration.\n" >&2
fi
rm -rf -- "$root"
printf "\nToolkit removed. Configuration retained at %s.\n" "$cfg"
printf "Any backed-up commands are in %s/command-backups; restore manually if desired.\n" "$state"
