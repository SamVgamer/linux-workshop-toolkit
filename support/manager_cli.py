"""Command line entry points for Linux Toolkit Manager."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from manager_catalog import APPLICATIONS, CHANNELS, DEFAULT_APPS
from manager_core import Manager, write_atomic
from manager_raid_helper import helper_status


def confirm(word):
    try:
        return input(f"Type {word} to confirm, or press Enter to cancel: ") == word
    except EOFError:
        return False


def report(plan):
    for key, version in plan.items():
        print(f"{APPLICATIONS[key].name}: {version}")
    if not plan:
        print("No application changes are available.")


def show(manager):
    state = manager.state()
    current = state["apps"].get(manager.manager_key, {}).get("version")
    if current:
        print(f"{APPLICATIONS[manager.manager_key].name} {current}")
    for key, app in manager.applications.items():
        installed = state["apps"].get(key)
        if installed:
            status = f'{installed["version"]} ({CHANNELS[installed["channel"]][2]})'
        else:
            status = "Available to install" if app.available else "Unavailable"
        print(f"{key:16} {status}")
    if manager.stream == "storage":
        status, version = helper_status()
        print(f"{'raid-helper':16} {version if status == 'installed' else 'Not installed'}")


def auto_check(manager):
    if os.environ.get("LWT_NO_UPDATE_CHECK") == "1":
        return
    attempt = manager.root / "update-attempt"
    success = manager.root / "update-success"
    try:
        now = time.time()
        if ((success.exists() and 0 <= now - success.stat().st_mtime < 604800)
                or (attempt.exists() and 0 <= now - attempt.stat().st_mtime < 86400)):
            return
        write_atomic(attempt, b"1\n")
        report(manager.change(None, apply=False))
        write_atomic(success, b"1\n")
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Update check unavailable. Try again in Toolkit Manager.")


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage", action="store_true", help="manage only the Storage stream")
    actions = parser.add_subparsers(dest="action", required=True)
    bootstrap = actions.add_parser("bootstrap")
    bootstrap.add_argument("source", type=Path)
    bootstrap.add_argument("--apps", nargs="+", choices=(*DEFAULT_APPS, "super-storage"))
    bootstrap.add_argument("--manager-only", action="store_true")
    actions.add_parser("list")
    actions.add_parser("version")
    actions.add_parser("refresh-shortcuts")
    helper = actions.add_parser("raid-helper", help="install or update the system RAID helper")
    helper.add_argument("--yes", action="store_true")
    for action in ("install", "update", "remove", "repair", "rollback", "check"):
        command = actions.add_parser(action)
        command.add_argument("app", choices=APPLICATIONS)
        if action in ("install", "update", "check"):
            command.add_argument("--channel", choices=CHANNELS)
        if action != "check":
            command.add_argument("--yes", action="store_true")
    for action in ("update-all", "check-all", "uninstall-all", "legacy-update", "legacy-repair"):
        command = actions.add_parser(action)
        if action in ("update-all", "legacy-update"):
            command.add_argument("--channel", choices=CHANNELS)
        if action == "legacy-update":
            mode = command.add_mutually_exclusive_group()
            mode.add_argument("--auto-check", action="store_true")
            mode.add_argument("--reinstall", action="store_true")
        if action != "check-all":
            command.add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)
    manager = Manager(stream="storage" if args.storage else "general")
    action = args.action

    def approve(plan):
        report(plan)
        return bool(plan) and (args.yes or confirm("UPDATE"))

    def approve_all(plan, tools):
        report(plan)
        for name in tools:
            print(f"{name} will be checked for updates.")
        return bool(plan or tools) and (args.yes or confirm("UPDATE"))

    try:
        if action == "bootstrap":
            if args.manager_only and args.apps:
                parser.error("Choose --manager-only or --apps.")
            manager.bootstrap(args.source, [] if args.manager_only else args.apps)
            print(f"Linux Toolkit Manager is installed at {manager.root}.")
        elif action in ("version", "list"):
            show(manager)
        elif action == "refresh-shortcuts":
            manager.reconcile(refresh_desktop=True)
            if not manager.warnings:
                print("Toolkit shortcuts refreshed.")
        elif action == "raid-helper":
            if args.yes or confirm("INSTALL"):
                print(manager.manage_raid_helper())
        elif action in ("check", "check-all"):
            report(manager.change({args.app: args.channel} if action == "check" else None, apply=False))
        elif action == "legacy-update" and args.auto_check:
            auto_check(manager)
        elif action in ("install", "update"):
            manager.change({args.app: args.channel}, confirm=approve)
        elif action == "update-all":
            message = manager.update_all(default=args.channel, confirm=approve_all)
            if message:
                print(message)
        elif action == "legacy-update" and not args.reinstall:
            manager.change(None, default=args.channel, confirm=approve)
        elif action in ("repair", "legacy-repair", "legacy-update", "rollback"):
            if args.yes or confirm("ROLLBACK" if action == "rollback" else "REPAIR"):
                manager.restore([args.app] if hasattr(args, "app") else None, rollback=action == "rollback")
        elif action in ("remove", "uninstall-all"):
            if args.yes or confirm("UNINSTALL"):
                manager.remove(getattr(args, "app", None))
        for warning in manager.warnings if action != "update-all" else ():
            print(warning, file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Toolkit Manager: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
