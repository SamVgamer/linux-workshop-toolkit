#!/bin/bash
set -euo pipefail
if [[ ${1:-} != UNINSTALL || $# != 1 ]]; then
    echo "Use Linux Toolkit Manager to remove individual applications."
    echo "To remove the modular suite, run: bash uninstall.sh UNINSTALL"
    exit 2
fi
exec "${HOME}/.local/bin/ToolkitManager" uninstall-all --yes
