#!/bin/bash
set -euo pipefail

source_dir=$(dirname "$(realpath -- "${BASH_SOURCE[0]}")")
exec /usr/bin/python3 "$source_dir/../support/manager_raid_helper.py" "$@"
