"""Native read-only Super Storage dashboard."""

import os
from pathlib import Path
import subprocess
import sys
import threading

from backends import device_view_roots, raid_candidates, raid_layouts, scan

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
    planner = Gtk.Expander(label="Plan a RAID layout",
                           margin_start=16, margin_end=16, margin_top=6, margin_bottom=12)
    planner_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8)
    planner.set_child(planner_body)
    latest = None
    for key, title in (("devices", "Devices"), ("arrays", "mdraid"), ("pools", "OpenZFS")):
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, margin_top=6, margin_bottom=12,
                           margin_start=16, margin_end=16, css_classes=["boxed-list"])
        page = Gtk.ScrolledWindow(vexpand=True)
        if key == "arrays":
            arrays_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            arrays_page.append(rows)
            arrays_page.append(planner)
            page.set_child(arrays_page)
        else:
            page.set_child(rows)
        if key == "devices":
            devices_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            devices_page.append(show_all)
            devices_page.append(page)
            page = devices_page
        stack.add_titled(page, key, title)
        lists[key] = rows

    def row(key, title, detail="", indent=0, *, extra=""):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, margin_top=8,
                          margin_bottom=8, margin_start=12 + min(indent, 12) * 18, margin_end=12)
        heading = Gtk.Label(label=title, xalign=0, wrap=True, selectable=True, css_classes=["heading"])
        content.append(heading)
        if detail:
            content.append(Gtk.Label(label=detail, xalign=0, wrap=True, selectable=True,
                                     css_classes=["dim-label"]))
        if extra:
            details = Gtk.Expander(label="Device details")
            details.set_child(Gtk.Label(label=extra, xalign=0, wrap=True, selectable=True))
            content.append(details)
        lists[key].append(content)

    def capacity(size):
        return GLib.format_size(size) if size is not None else "Unknown size"

    def display_device(device, protected, *, show_children, depth=0):
        info = [capacity(device.size_bytes)]
        if device.major_minor in protected:
            info.append("Boot or root filesystem backing")
        if device.mounts:
            info.append("In use")
        if device.read_only:
            info.append("Kernel read-only")
        if device.transport:
            info.append(device.transport.upper())
        identities = [f"{label} {value}" for label, value in (
            ("Serial", device.serial), ("WWN", device.wwn), ("UUID", device.uuid),
            ("PARTUUID", device.partition_uuid)) if value]
        metadata = (device.kind, device.filesystem, device.label, *device.mounts)
        lines = [device.path if device.model else "", " · ".join(value for value in metadata if value),
                 *identities, *device.stable_paths]
        row("devices", device.model or device.path, " · ".join(info), depth,
            extra="\n".join(filter(None, lines)))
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

    def refresh_planner(snapshot):
        while (child := planner_body.get_first_child()) is not None:
            planner_body.remove(child)
        planner_body.append(Gtk.Label(
            label="Estimates use the smallest selected drive and exclude metadata and filesystem overhead. "
                  "Planning does not write to drives or verify that they are empty.",
            wrap=True, xalign=0, css_classes=["dim-label"]))
        options = []
        result = Gtk.Label(xalign=0, wrap=True, selectable=True)

        def update(_button=None):
            layouts = raid_layouts(size for check, size in options if check.get_active())
            result.set_text("\n".join(
                f"{layout.name} · {capacity(layout.capacity_bytes)} · " + (
                    f"Survives any {layout.failures_tolerated} drive "
                    + ("failure" if layout.failures_tolerated == 1 else "failures")
                    if layout.failures_tolerated else "No redundancy")
                for layout in layouts
            ) if layouts else "Select at least two drives to compare layouts.")

        for device, reason in raid_candidates(snapshot):
            name = f"{device.model} ({device.path})" if device.model else device.path
            label = f"{name} · {capacity(device.size_bytes)}"
            if reason:
                planner_body.append(Gtk.Label(label=f"{label} · {reason}", wrap=True, xalign=0))
            else:
                check = Gtk.CheckButton(label=label)
                check.connect("toggled", update)
                options.append((check, device.size_bytes))
                planner_body.append(check)
        planner_body.append(result)
        if options:
            update()
        else:
            result.set_text("No drives available in this inventory for layout planning.")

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
        refresh_planner(snapshot)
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
