"""Native read-only Super Storage dashboard."""

import os
from pathlib import Path
import subprocess
import sys
import threading

from backends import device_view_roots, scan

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "support"))
from suite_layout import STORAGE_ICON_NAME, size_window, version_footer


APP_ID = STORAGE_ICON_NAME


def window_for(application, Gtk, Gdk, GLib, *, load=scan):
    window = Gtk.ApplicationWindow(application=application, title="Super Storage")
    size_window(window, Gdk, (1080, 780))
    icons = Gtk.IconTheme.get_for_display(window.get_display())
    icons.add_search_path(str(Path(GLib.get_user_data_dir()) / "Linux-ToolKit/storage/icons"))
    window.set_icon_name(APP_ID if icons.has_icon(APP_ID) else "drive-harddisk-symbolic")
    header = Gtk.HeaderBar()
    window.set_titlebar(header)
    refresh = Gtk.Button(label="Refresh")
    header.pack_end(refresh)
    frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    window.set_child(frame)
    summary = Gtk.Label(xalign=0, wrap=True, margin_top=12, margin_bottom=8, margin_start=16, margin_end=16)
    summary.add_css_class("heading")
    frame.append(summary)
    stack = Gtk.Stack(vexpand=True)
    switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER, margin_bottom=6)
    frame.append(switcher)
    frame.append(stack)
    status = Gtk.Label(xalign=0, wrap=True, margin_start=16, margin_end=16, margin_top=6)
    status.add_css_class("dim-label")
    frame.append(status)
    frame.append(Gtk.Separator())
    frame.append(version_footer(Gtk, Path(__file__).resolve().parent))

    lists = {}
    show_all = Gtk.CheckButton(label="Show all block devices", margin_start=16)
    latest = None
    for key, title in (("devices", "Devices"), ("arrays", "mdraid"), ("pools", "OpenZFS")):
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, margin_top=6, margin_bottom=12,
                           margin_start=16, margin_end=16, css_classes=["boxed-list"])
        page = Gtk.ScrolledWindow(child=rows, vexpand=True)
        if key == "devices":
            devices_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            devices_page.append(show_all)
            devices_page.append(page)
            page = devices_page
        stack.add_titled(page, key, title)
        lists[key] = rows

    def row(key, title, detail="", indent=0):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, margin_top=8,
                          margin_bottom=8, margin_start=12 + min(indent, 12) * 18, margin_end=12)
        heading = Gtk.Label(label=title, xalign=0, wrap=True, selectable=True, css_classes=["heading"])
        content.append(heading)
        if detail:
            content.append(Gtk.Label(label=detail, xalign=0, wrap=True, selectable=True,
                                     css_classes=["dim-label"]))
        lists[key].append(content)

    def capacity(size):
        return GLib.format_size(size) if size is not None else "Unknown size"

    def display_device(device, protected, *, show_children, depth=0):
        info = [device.kind, capacity(device.size_bytes)]
        if device.major_minor in protected:
            info.append("Boot or root filesystem backing")
        if device.mounts:
            info.extend(("Mounted", *device.mounts))
        if device.read_only:
            info.append("Kernel read-only")
        info.extend(value for value in (device.filesystem, device.label, device.transport) if value)
        identities = [f"{label} {value}" for label, value in (
            ("Serial", device.serial), ("WWN", device.wwn), ("UUID", device.uuid),
            ("PARTUUID", device.partition_uuid)) if value]
        lines = [" · ".join(info)]
        if identities:
            lines.append(" · ".join(identities))
        lines.extend(device.stable_paths)
        title = f"{device.path}  {device.model}" if device.model else device.path
        row("devices", title, "\n".join(lines), depth)
        if show_children:
            for child in device.children:
                display_device(child, protected, show_children=True, depth=depth + 1)

    def refresh_devices(_button=None):
        if latest is None:
            return
        rows = lists["devices"]
        while (child := rows.get_first_child()) is not None:
            rows.remove(child)
        full_inventory = show_all.get_active()
        roots = device_view_roots(latest.devices, show_all=full_inventory)
        for device in roots:
            display_device(device, latest.boot_devices, show_children=full_inventory)
        if not roots:
            row("devices", "No block devices reported" if full_inventory else "No drives reported")

    def display(snapshot, error):
        nonlocal latest
        refresh.set_sensitive(True)
        if error:
            status.set_text(f"Inventory refresh failed. Displayed data may be out of date. {error}")
            return False
        latest = snapshot
        refresh_devices()
        for key in ("arrays", "pools"):
            rows = lists[key]
            while (child := rows.get_first_child()) is not None:
                rows.remove(child)
        disks = device_view_roots(snapshot.devices)
        measured = sum(device.size_bytes for device in disks if device.size_bytes is not None)
        raw = capacity(measured) + (" measured" if any(device.size_bytes is None for device in disks) else "")
        disk_label = "disk" if len(disks) == 1 else "disks"
        summary.set_text(f"{len(disks)} {disk_label} · {raw} raw · {len(snapshot.arrays)} mdraid arrays · {len(snapshot.pools)} imported ZFS pools")
        for array in snapshot.arrays:
            missing = f"{array.degraded} degraded" if array.degraded is not None else "Degradation unknown"
            members = f"{array.expected} expected devices" if array.expected is not None else "Expected device count unknown"
            details = [array.level or "Unknown RAID level", array.state or "Unknown state", members, missing]
            row("arrays", array.device, " · ".join(details) + ("\n" + ", ".join(array.members) if array.members else ""))
        if not snapshot.arrays:
            row("arrays", "No kernel mdraid arrays detected")
        for pool in snapshot.pools:
            row("pools", pool.name,
                f"{pool.health} · GUID {pool.guid}\n{capacity(pool.size)} pool capacity · "
                f"{capacity(pool.allocated)} allocated · {capacity(pool.free)} free")
        if not snapshot.pools:
            row("pools", "No imported pools reported")
        status.set_text(" ".join(snapshot.messages))
        return False

    def rescan(_button):
        refresh.set_sensitive(False)
        status.set_text("Reading storage inventory…")

        def worker():
            try:
                result = load()
            except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
                GLib.idle_add(display, None, str(error))
            else:
                GLib.idle_add(display, result, None)

        threading.Thread(target=worker, name="super-storage-inventory", daemon=True).start()

    refresh.connect("clicked", rescan)
    show_all.connect("toggled", refresh_devices)
    rescan(refresh)
    return window


def main():
    if os.geteuid() == 0:
        print("Run Super Storage as your normal user.", file=sys.stderr)
        return 1
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk

    app = Gtk.Application(application_id=APP_ID)

    def activate(application):
        window = application.get_active_window() or window_for(application, Gtk, Gdk, GLib)
        window.present()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
