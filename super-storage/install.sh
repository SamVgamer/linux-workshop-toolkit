#!/bin/bash
set -euo pipefail
root=$(dirname "$(dirname "$(realpath -e -- "${BASH_SOURCE[0]}")")")
exec /usr/bin/python3 "$root/support/manager_cli.py" --storage bootstrap "$root" "$@"
