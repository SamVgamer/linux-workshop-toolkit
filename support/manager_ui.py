"""GTK4 application management for the Linux Workshop Toolkit suite."""

import os
import subprocess
import sys
import threading
import tempfile
import time

from dataclasses import replace

from manager_catalog import APPLICATIONS, CHANNELS
from manager_core import ENTRY_IDS, Manager, SYMBOLIC_ICONS, package_installed
from manager_raid_helper import helper_status
from suite_layout import size_window


def window_for(application, Gtk, Gdk, GLib, manager, *, check_on_open=False):
    window = Gtk.ApplicationWindow(application=application, title=APPLICATIONS[manager.manager_key].name)
    size_window(window, Gdk, (920, 720))
    window.set_icon_name(SYMBOLIC_ICONS[manager.manager_key])
    header = Gtk.HeaderBar()
    window.set_titlebar(header)
    refresh = Gtk.Button(label="Refresh app menu")
    header.pack_start(refresh)
    check = Gtk.Button(label="Check for updates")
    update_all = Gtk.Button(label="Update All")
    update_all.add_css_class("suggested-action")
    header.pack_end(update_all)
    header.pack_end(check)
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for edge in ("top", "bottom", "start", "end"):
        getattr(outer, f"set_margin_{edge}")(16)
    scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    rows.add_css_class("boxed-list")
    scroll.set_child(rows)
    outer.append(scroll)
    status = Gtk.Label(xalign=0, wrap=True, selectable=True)
    status.add_css_class("dim-label")
    progress = Gtk.Spinner()
    footer = Gtk.Box(spacing=8)
    footer.append(progress)
    footer.append(status)
    outer.append(footer)
    window.set_child(outer)
    status.set_text("\n".join(manager.warnings))
    busy = False
    available = {}
    applications = dict(manager.applications)
    if manager.stream == "general":
        applications["super-storage"] = replace(APPLICATIONS["super-storage"], available=False)
    action_sequence = 0

    def update_message(updates):
        return "Updates are available." if updates else "Installed apps are up to date."

    def finished(message, updates=None):
        nonlocal busy, available
        busy = False
        progress.stop()
        if updates is not None:
            available = updates
        status.set_text(message)
        render()
        return False

    def submit(operation, label, preview=False, success="Done."):
        nonlocal busy, action_sequence
        if busy:
            return
        busy = True
        action_sequence += 1
        progress.start()
        status.set_text(label)
        render()

        def work():
            try:
                result = operation()
                if preview:
                    GLib.idle_add(finished, update_message(result), result)
                else:
                    message = result if isinstance(result, str) else (
                        "\n".join(manager.warnings) if manager.warnings else success)
                    GLib.idle_add(finished, message, {})
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                GLib.idle_add(finished, str(error))
        threading.Thread(target=work, name="lwt-manager-operation", daemon=True).start()

    def confirm(title, description, operation, label):
        dialog = Gtk.MessageDialog(transient_for=window, modal=True, text=title,
                                   message_type=Gtk.MessageType.QUESTION, secondary_text=description)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Continue", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def reply(_dialog, response):
            dialog.destroy()
            if response == Gtk.ResponseType.ACCEPT:
                submit(operation, label)
        dialog.connect("response", reply)
        dialog.present()

    def button(parent, label, action):
        item = Gtk.Button(label=label)
        item.connect("clicked", lambda _button: action())
        parent.append(item)
        return item

    def open_app(key):
        nonlocal action_sequence
        action_sequence += 1
        log = tempfile.TemporaryFile()
        try:
            process = manager.launch(key, stderr=log)
        except (OSError, ValueError) as error:
            log.close()
            status.set_text(str(error))
            return
        status.set_text("")
        deadline = time.monotonic() + 8

        def check_startup():
            code = process.poll()
            if code is None and time.monotonic() < deadline:
                return True
            with log:
                if code is not None and code != 0:
                    log.seek(max(0, log.seek(0, os.SEEK_END) - 2048))
                    detail = log.read().decode("utf-8", errors="replace").strip()
                    status.set_text(f"{APPLICATIONS[key].name} exited with status {code}."
                                    + ("\n" + detail if detail else ""))
            return False

        GLib.timeout_add(200, check_startup)

    def render():
        while rows.get_first_child():
            rows.remove(rows.get_first_child())
        update_all.set_sensitive(not busy)
        check.set_sensitive(not busy)
        refresh.set_sensitive(not busy)
        rows.set_sensitive(not busy)
        try:
            state = manager.state()
        except (OSError, ValueError, KeyError, TypeError) as error:
            status.set_text(str(error))
            return
        for key, app in applications.items():
            installed = state["apps"].get(key)
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            for edge in ("top", "bottom", "start", "end"):
                getattr(row, f"set_margin_{edge}")(12)
            name = Gtk.Label(label=app.name, xalign=0)
            name.add_css_class("heading")
            row.append(name)
            channel_keys = tuple(channel for channel, data in CHANNELS.items() if data[0] == app.stream)
            summary = f'Installed {installed["version"]} · {CHANNELS[installed["channel"]][2]}' if installed else "Available to install"
            if not app.available:
                summary = "Unavailable · " + " / ".join(CHANNELS[channel][2] for channel in channel_keys)
            if key in available:
                summary += f" · {available[key]} available"
            detail = Gtk.Label(label=summary, xalign=0, wrap=True)
            detail.add_css_class("dim-label")
            row.append(detail)
            if app.available:
                controls = Gtk.Box(spacing=6)
                row.append(controls)
                dropdown = Gtk.DropDown.new_from_strings([CHANNELS[channel][2] for channel in channel_keys])
                selected = installed["channel"] if installed else state["default"]
                dropdown.set_selected(channel_keys.index(selected) if selected in channel_keys else 0)
                controls.append(dropdown)

                def change(key=key, app=app, dropdown=dropdown, options=channel_keys, previous=installed):
                    channel = options[dropdown.get_selected()]
                    verb = "Update" if previous else "Install"
                    confirm(f"{verb} {app.name}?", f"Use the {CHANNELS[channel][2]} channel. Package dependencies may require authentication.",
                            lambda: manager.change({key: channel}), f"{verb} {app.name}…")

                label = Gtk.Button(label="Update" if installed else "Install")
                def relabel(*_, label=label, previous=installed, dropdown=dropdown, options=channel_keys):
                    if previous:
                        label.set_label("Update" if previous["channel"] == options[dropdown.get_selected()] else "Switch channel")
                label.connect("clicked", lambda _button, launch=change: launch())
                dropdown.connect("notify::selected", relabel)
                controls.append(label)
                if installed:
                    actions = controls
                    if manager.stream == "storage":
                        if key != manager.manager_key:
                            button(controls, "Open", lambda key=key: open_app(key))
                        more = Gtk.MenuButton(label="More")
                        popover = Gtk.Popover()
                        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=6,
                                          margin_end=6, margin_top=6, margin_bottom=6)
                        popover.set_child(actions)
                        more.set_popover(popover)
                        controls.append(more)
                    button(actions, "Repair", lambda key=key, app=app: confirm(
                        f"Repair {app.name}?", "Restore the installed version from its checked local package.",
                        lambda: manager.restore([key]), "Repairing application…"))
                    undo = button(actions, "Rollback", lambda key=key, app=app: confirm(
                        f"Roll back {app.name}?", "Activate the previous compatible version with its saved channel.",
                        lambda: manager.restore([key], rollback=True), "Rolling back application…"))
                    undo.set_sensitive(bool(state["history"].get(key)))
                    if key != manager.manager_key:
                        if manager.stream != "storage":
                            button(controls, "Open", lambda key=key: open_app(key))
                        button(actions, "Remove", lambda key=key, app=app: confirm(
                            f"Remove {app.name}?", "Settings, logs and recovery files are kept.",
                            lambda: manager.remove(key), "Removing application…"))
            rows.append(row)
        if manager.stream == "storage" and manager.manager_key in state["apps"]:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, margin_top=12,
                          margin_bottom=12, margin_start=12, margin_end=12)
            row.append(Gtk.Label(label="RAID helper", xalign=0, css_classes=["heading"]))
            try:
                package_status, version = helper_status()
            except (OSError, ValueError, subprocess.SubprocessError):
                row.append(Gtk.Label(label="System package status is unavailable.", xalign=0, wrap=True))
                rows.append(row)
                return
            installed = package_status == "installed"
            summary = f"Installed {version.replace('~', '-')} · System package" if installed else "Not installed"
            if version and not installed and package_status != "config-files":
                summary = f"Installation incomplete · {version.replace('~', '-')}"
            row.append(Gtk.Label(label=summary, xalign=0, css_classes=["dim-label"]))
            row.append(Gtk.Label(label="Enables RAID and ZFS creation, RAID member replacement, deletion and ext4 creation.", xalign=0, wrap=True))
            controls = Gtk.Box(spacing=6)
            row.append(controls)
            verb = "Update" if installed else "Install"
            button(controls, verb, lambda: confirm(
                f"{verb} RAID helper?",
                "Use the Storage release channel. System package installation requires administrator authentication.",
                manager.manage_raid_helper, f"{verb} RAID helper…"))
            rows.append(row)
            zfs_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, margin_top=12,
                              margin_bottom=12, margin_start=12, margin_end=12)
            zfs_row.append(Gtk.Label(label="OpenZFS tools", xalign=0, css_classes=["heading"]))
            zfs_installed = package_installed("zfsutils-linux")
            zfs_row.append(Gtk.Label(label="Installed · System package" if zfs_installed else "Not installed",
                                     xalign=0, css_classes=["dim-label"]))
            if not zfs_installed:
                controls = Gtk.Box(spacing=6)
                zfs_row.append(controls)
                button(controls, "Install", lambda: confirm(
                    "Install OpenZFS tools?",
                    "Install the distribution’s zfsutils-linux package. System authentication may be required.",
                    manager.install_openzfs_tools, "Installing OpenZFS tools…"))
            rows.append(zfs_row)

    def check_startup_updates():
        sequence = action_sequence

        def display(updates):
            nonlocal available
            if sequence == action_sequence:
                available = updates
                status.set_text(update_message(updates))
                render()
            return False

        def work():
            try:
                updates = manager.startup_update_check()
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                # An offline startup leaves the window available for manual checks.
                return
            if updates is not None:
                GLib.idle_add(display, updates)

        threading.Thread(target=work, name="lwt-manager-startup-check", daemon=True).start()

    def close_requested(_window):
        nonlocal action_sequence
        if busy:
            return True
        action_sequence += 1
        return False

    refresh.connect("clicked", lambda _button: submit(
        lambda: manager.reconcile(refresh_desktop=True), "Refreshing app menu…",
        success="Toolkit shortcuts refreshed."))
    check.connect("clicked", lambda _button: submit(lambda: manager.change(None, apply=False), "Checking installed applications…", True))
    update_description = "Each application uses its saved release channel. Finish active jobs before updating."
    if manager.stream == "storage":
        update_description += (" Installed RAID helper and OpenZFS packages are included. "
                               "System authentication may be required.")
    update_all.connect("clicked", lambda _button: confirm("Update All?", update_description,
                       manager.update_all, "Updating installed components…"))
    window.connect("close-request", close_requested)
    render()
    if check_on_open:
        check_startup_updates()
    return window


def main():
    if os.getuid() == 0:
        print("Run Linux Toolkit Manager as your normal user.", file=sys.stderr)
        return 1
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk
        if not Gtk.init_check():
            raise RuntimeError("No graphical session is available.")
    except (ImportError, ValueError, RuntimeError) as error:
        print(f"Toolkit Manager: {error} Use ToolkitManager list for terminal access.", file=sys.stderr)
        return 1
    manager = Manager(graphical=True, stream="storage" if "--storage" in sys.argv[1:] else "general")
    app = Gtk.Application(application_id=ENTRY_IDS[manager.manager_key])

    def activate(application):
        window = application.get_active_window()
        if window is None:
            try:
                manager.reconcile()
            except (OSError, ValueError) as error:
                print(f"Toolkit Manager: {error}", file=sys.stderr)
            window = window_for(application, Gtk, Gdk, GLib, manager, check_on_open=True)
        window.present()
    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
