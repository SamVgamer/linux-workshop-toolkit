#!/bin/bash
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo "Run the Toolkit installer as your normal user." >&2; exit 1; }
root=$(dirname "$(realpath -e -- "${BASH_SOURCE[0]}")")
exec /usr/bin/python3 "$root/support/manager_cli.py" bootstrap "$root" "$@"
