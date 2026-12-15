"""Native Super Storage dashboard."""

import os
from pathlib import Path
import subprocess
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from backends import (
    CREATE_LEVELS, PARITY_HELPER_VERSION, PARITY_LEVELS, ZFS_LEVELS, create_array, create_filesystem, create_zfs_pool, creation_available, dashboard_scan,
    delete_array,
    deletion_blocker, deletion_members, device_view_roots,
    boot_mount_path, filesystem_action, filesystem_creation_blocker, filesystem_helper_version, helper_at_least, mount_blocker, raid_candidates,
    raid_layouts, raid_preflight, repair_blocker, repair_candidates, replace_raid_member,
    replacement_available, valid_array_name, valid_filesystem_label, valid_pool_name, volumes, walk,
    zfs_candidates, zfs_creation_available, zfs_layouts, zfs_preflight,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "support"))
from suite_layout import STORAGE_ICON_NAME, size_window, version_footer


APP_ID = STORAGE_ICON_NAME
CAPACITY_SEGMENTS = (("Usable", "#249d83"), ("Protection", "#5086de"), ("Unused", "#858c98"))
POOL_CAPACITY_SEGMENTS = (("Allocated", "#5086de"), ("Free", "#249d83"))
MEMBER_SEGMENTS = (("Available drives", "#249d83"), ("Unavailable drives", "#c87741"))
FILESYSTEM_SEGMENTS = (("Used", "#5086de"), ("Available", "#249d83"), ("Reserved", "#858c98"))


class CapacityBar(Gtk.Picture):
    def __init__(self, parts, segments=CAPACITY_SEGMENTS, *, format_amount=GLib.format_size, description=None):
        super().__init__(height_request=12, hexpand=True, content_fit=Gtk.ContentFit.FILL)
        self.parts = parts
        if description is None:
            description = " · ".join(f"{label} {format_amount(size)}"
                                     for size, (label, _) in zip(parts, segments))
        self.set_tooltip_text(description)
        self.set_alternative_text(description)

        width = 1024
        total = sum(self.parts)
        pixels = bytearray()
        end = 0
        for size, (_, color) in zip(parts, segments):
            end += size
            boundary = round(end * width / total)
            rgba = bytes.fromhex(color[1:]) + b"\xff"
            pixels.extend(rgba * (boundary - len(pixels) // 4))
        texture = Gdk.MemoryTexture.new(width, 1, Gdk.MemoryFormat.R8G8B8A8,
                                        GLib.Bytes.new(bytes(pixels)), width * 4)
        self.set_paintable(texture)


def estimated_time(seconds):
    if seconds < 60:
        return "<1 min"
    hours, minutes = divmod((seconds + 59) // 60, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def agreed(entry):
    return entry.get_text().strip().casefold() == "i agree"


def window_for(application, Gtk, Gdk, GLib, *, load=dashboard_scan, review=raid_preflight,
               create=create_array, can_create=creation_available,
               repair=replace_raid_member, can_repair=replacement_available):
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
    stack = Gtk.Stack(vexpand=True)
    switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER, margin_top=12, margin_bottom=6)
    frame.append(switcher)
    frame.append(stack)
    status = Gtk.Label(xalign=0, wrap=True, margin_start=16, margin_end=16, margin_top=6)
    status.add_css_class("dim-label")
    frame.append(status)
    frame.append(Gtk.Separator())
    frame.append(version_footer(Gtk, Path(__file__).resolve().parent))

    lists = {key: Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
             for key in ("arrays", "pools", "volumes", "devices")}

    def scroll(content):
        # Let short lists and notices keep their natural height.
        page = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        page.set_child(content)
        return page

    def page_body():
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       margin_top=8, margin_bottom=12, margin_start=16, margin_end=16)

    dashboard = page_body()
    summary = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
    dashboard.append(summary)
    for key, title in (("arrays", "RAID arrays"), ("pools", "ZFS pools")):
        dashboard.append(Gtk.Label(label=title, xalign=0, css_classes=["title-4"]))
        dashboard.append(lists[key])
    stack.add_titled(scroll(dashboard), "dashboard", "Dashboard")

    creation = Gtk.Stack(vexpand=True)
    creation_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    creation_page.append(Gtk.StackSwitcher(stack=creation, halign=Gtk.Align.CENTER, margin_top=4))
    creation_page.append(creation)
    planner_body = page_body()
    creation.add_titled(scroll(planner_body), "raid", "RAID")
    zfs_planner = page_body()
    creation.add_titled(scroll(zfs_planner), "zfs", "ZFS")
    stack.add_titled(creation_page, "creation", "Array Creation")

    volume_page = page_body()
    volume_page.append(lists["volumes"])
    stack.add_titled(scroll(volume_page), "volumes", "Volume Management")

    shares_page = page_body()
    shares_page.append(Gtk.Label(label="Shared folder management is planned for a future release.",
                                 xalign=0, wrap=True, css_classes=["dim-label"]))
    stack.add_titled(scroll(shares_page), "shares", "Shared Folders")

    devices_page = page_body()
    show_all = Gtk.CheckButton(label="Show all block devices")
    devices_page.append(show_all)
    devices_page.append(lists["devices"])
    stack.add_titled(scroll(devices_page), "devices", "Devices")

    latest = None
    creating = False
    live_scan = False
    full_scan = False
    displayed_arrays = None
    creation_notice = ""
    window.connect("close-request", lambda _window: creating)

    def row(key, title, detail="", indent=0, *, extra="", warning=""):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, margin_top=8,
                          margin_bottom=8, margin_start=12 + min(indent, 12) * 18, margin_end=12)
        heading = Gtk.Label(label=title, xalign=0, wrap=True, selectable=True, css_classes=["heading"])
        content.append(heading)
        if warning:
            content.append(Gtk.Label(label=warning, xalign=0, wrap=True,
                                     css_classes=["heading", "warning"]))
        if detail:
            content.append(Gtk.Label(label=detail, xalign=0, wrap=True, selectable=True,
                                     css_classes=["dim-label"]))
        if extra:
            details = Gtk.Expander(label="Device details")
            details.set_child(Gtk.Label(label=extra, xalign=0, wrap=True, selectable=True))
            content.append(details)
        lists[key].append(content)
        return content

    def capacity(size):
        return GLib.format_size(size) if size is not None else "Unknown size"

    def choose_replacement(array, candidates):
        if creating:
            return
        dialog = Gtk.Dialog(title=f"Replace member of {array.device}", transient_for=window, modal=True)
        dialog.set_default_size(470, -1)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        accept = dialog.add_button("Add replacement", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        accept.add_css_class("destructive-action")
        content = dialog.get_content_area()
        content.set_spacing(8)
        for edge in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{edge}")(12)
        content.append(Gtk.Label(label="Existing data on the selected replacement can be overwritten.",
                                 xalign=0, wrap=True))
        select = Gtk.DropDown.new_from_strings([
            f"{disk.path} · {disk.model or 'Drive'} · {capacity(disk.size_bytes)}" for disk in candidates
        ])
        select.set_selected(Gtk.INVALID_LIST_POSITION)
        content.append(select)
        phrase = Gtk.Entry(placeholder_text="Type I AGREE to confirm", sensitive=False)
        content.append(phrase)
        accept.set_sensitive(False)

        def check_phrase(_entry):
            accept.set_sensitive(select.get_selected() < len(candidates) and agreed(phrase))

        def selection_changed(_select, _property):
            phrase.set_text("")
            phrase.set_sensitive(select.get_selected() < len(candidates))
            check_phrase(phrase)

        select.connect("notify::selected", selection_changed)
        phrase.connect("changed", check_phrase)

        def respond(_dialog, response):
            nonlocal creating
            index = select.get_selected()
            confirmed = response == Gtk.ResponseType.ACCEPT and accept.get_sensitive() and not creating
            dialog.destroy()
            if not confirmed:
                return
            disk = candidates[index]
            confirmation = f"REPLACE {disk.path}"
            creating = True
            refresh.set_sensitive(False)
            stack.set_sensitive(False)
            status.set_text(f"Adding {disk.path} to {array.device}…")

            def finish(message, success):
                nonlocal creating, creation_notice
                creating = False
                stack.set_sensitive(True)
                if success:
                    creation_notice = message
                    rescan(refresh)
                else:
                    status.set_text(message)
                    refresh.set_sensitive(True)
                return False

            def worker():
                try:
                    message = repair(array, disk, confirmation)
                except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
                    GLib.idle_add(finish, str(error), False)
                else:
                    GLib.idle_add(finish, message, True)

            threading.Thread(target=worker, name="super-storage-replace-member", daemon=True).start()

        dialog.connect("response", respond)
        dialog.present()

    def array_metric(content, label, bar=None):
        content.append(Gtk.Label(label=label, xalign=0, wrap=True, margin_top=5))
        if bar is None:
            bar = CapacityBar((1,), (("", "#626873"),), description=label)
        content.append(bar)

    def display_array_usage(content, array, members):
        member_bar = None
        if array.expected and array.degraded is not None and 0 <= array.degraded <= array.expected:
            member_bar = CapacityBar((array.expected - array.degraded, array.degraded),
                                     MEMBER_SEGMENTS, format_amount=str)
        attached = f" · {len(array.members)} attached" if array.members else ""
        array_metric(content, f"Drive health · {members}{attached}", member_bar)

        action = {"recover": "Rebuilding", "resync": "Resynchronizing", "check": "Checking",
                  "repair": "Repairing", "reshape": "Reshaping"}.get(array.sync_action)
        progress = None
        if action:
            if array.sync_progress:
                done, total = array.sync_progress
                progress = Gtk.ProgressBar(fraction=done / total, hexpand=True)
                remaining = array.sync_eta_seconds
                eta = "ETA unavailable" if remaining is None else f"ETA {estimated_time(remaining)}"
                rebuild = f"{action} · {done / total:.1%}"
                if done < total:
                    rebuild += f" · {eta}"
            else:
                rebuild = f"{action} · Waiting for kernel progress"
        elif array.sync_action == "frozen":
            rebuild = "Rebuild or sync paused by mdraid"
        elif array.degraded and array.spares:
            rebuild = "Rebuild pending · Spare attached"
        elif array.degraded and array.expected and len(array.members) > array.expected - array.degraded:
            rebuild = "Rebuild inactive · Extra member attached"
        elif array.degraded:
            rebuild = "Rebuild inactive · Member unavailable"
        elif array.sync_action == "idle" or array.level == "raid0":
            rebuild = "Rebuild idle"
        else:
            rebuild = "Rebuild status unavailable"
        array_metric(content, rebuild, progress)

        if not array.filesystems:
            if array.has_mounted_filesystem is False:
                detected = ", ".join(array.detected_filesystems)
                message = f"Filesystem · {detected} · Unmounted" if detected else "Filesystem · None detected"
            else:
                message = "Filesystem usage · Could not read mounted usage statistics"
            content.append(Gtk.Label(label=message, xalign=0, wrap=True, margin_top=5, css_classes=["dim-label"]))
        for volume in array.filesystems:
            bar = CapacityBar((volume.used, volume.available, volume.reserved), FILESYSTEM_SEGMENTS)
            label = f"{volume.mount} · {capacity(volume.used)} used · {capacity(volume.available)} available"
            if volume.reserved:
                label += f" · {capacity(volume.reserved)} reserved"
            array_metric(content, label, bar)

    def display_pool(pool):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12,
                          margin_start=12, margin_end=12)
        header = Gtk.Box(spacing=12)
        header.append(Gtk.Label(label=pool.name, xalign=0, wrap=True, selectable=True, hexpand=True,
                                css_classes=["heading"]))
        header.append(Gtk.Label(label=pool.health, xalign=1, selectable=True,
                                css_classes=["heading", "error" if pool.health != "ONLINE" else "success"]))
        content.append(header)
        parts = (pool.allocated, pool.free)
        if sum(parts):
            content.append(CapacityBar(parts, POOL_CAPACITY_SEGMENTS))
        content.append(Gtk.Label(
            label=f"{capacity(pool.size)} pool capacity · {capacity(pool.allocated)} allocated · {capacity(pool.free)} free",
            xalign=0, wrap=True, selectable=True, css_classes=["dim-label"]))
        details = Gtk.Expander(label="Pool details")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6)
        details.set_child(body)
        content.append(details)

        def detail(text, *, indent=0, heading=False):
            body.append(Gtk.Label(label=text, xalign=0, wrap=True, selectable=True,
                                  margin_start=min(indent, 12) * 18,
                                  css_classes=["heading" if heading else "dim-label"]))

        detail(f"GUID {pool.guid}")
        if pool.status:
            if pool.status.scan:
                detail(pool.status.scan)
            if pool.status.errors:
                detail(pool.status.errors)
            detail("Members", heading=True)
            for member in pool.status.members:
                if not member.state:
                    detail(member.name, heading=True)
                    continue
                metrics = (f" · {member.counters[0]} read · {member.counters[1]} write · "
                           f"{member.counters[2]} checksum errors" if member.counters else "")
                detail(f"{member.name} · {member.state}{metrics}", indent=member.depth)
        else:
            detail("Member status is unavailable.")
        lists["pools"].append(content)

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

    def refresh_planner(snapshot, planner_body, *, zfs=False):
        noun = "pool" if zfs else "array"
        (levels, layouts_for, candidates, check_drives, create_storage, helper_ready, valid_name) = (
            (ZFS_LEVELS, zfs_layouts, zfs_candidates, zfs_preflight,
             create_zfs_pool, zfs_creation_available, valid_pool_name) if zfs
            else (CREATE_LEVELS, raid_layouts, raid_candidates, review, create, can_create, valid_array_name)
        )
        while (child := planner_body.get_first_child()) is not None:
            planner_body.remove(child)
        selected = Gtk.Label(xalign=1, css_classes=["dim-label"])
        drive_header = Gtk.Box(spacing=8)
        drive_header.append(Gtk.Label(label="Drives", xalign=0, hexpand=True, css_classes=["heading"]))
        drive_header.append(selected)
        planner_body.append(drive_header)
        available = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        unavailable = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        estimates = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["boxed-list"])
        planner_body.append(available)
        options = []

        def comparison_row(target, title, detail, value, *, check=None, bar=None):
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                              margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
            outer = Gtk.Box(spacing=12)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
            text.append(check if check is not None else Gtk.Label(
                label=title, xalign=0, wrap=True, css_classes=["heading"]))
            if detail:
                text.append(Gtk.Label(label=detail, xalign=0, wrap=True, css_classes=["dim-label"]))
            outer.append(text)
            outer.append(Gtk.Label(label=value, xalign=1, valign=Gtk.Align.CENTER,
                                   css_classes=["numeric", "heading"]))
            content.append(outer)
            if bar is not None:
                content.append(bar)
            target.append(content)

        hint = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        preflight = Gtk.Button(label="Run preflight", halign=Gtk.Align.START, sensitive=False)
        create_button = Gtk.Button(label=f"Create {noun}…", halign=Gtk.Align.START, visible=False, sensitive=False)
        create_hint = Gtk.Label(xalign=0, wrap=True, visible=False, css_classes=["dim-label"])
        helper_link = Gtk.LinkButton(
            uri="https://github.com/SamVgamer/linux-workshop-toolkit/blob/storage-alpha/super-storage/README.md#install-the-raid-helper",
            label="RAID helper installation", halign=Gtk.Align.START, visible=False,
        )
        report = Gtk.Label(xalign=0, wrap=True, selectable=True, visible=False)
        legend = Gtk.Label(xalign=0, wrap=True, use_markup=True, label="    ".join(
            f'<span foreground="{color}">■</span> {label}' for label, color in CAPACITY_SEGMENTS))

        layouts = ()

        def creation_status(layout, *, ready=False, checking=False):
            supported = layout in levels
            needs_parity_helper = not zfs and levels.get(layout) in PARITY_LEVELS
            available_tools = supported and (helper_at_least(PARITY_HELPER_VERSION) if needs_parity_helper
                                             else helper_ready())
            create_button.set_visible(supported)
            create_button.set_sensitive(available_tools and ready)
            helper_link.set_visible(supported and not available_tools)
            create_hint.set_visible(supported and (not available_tools or not (ready or checking)))
            missing = ("Install OpenZFS tools and update the RAID helper in Storage Manager." if zfs
                       else "The RAID helper package is required for array creation.")
            if needs_parity_helper:
                missing = "Update the RAID helper in Storage Manager to create RAID5 or RAID6."
            create_hint.set_text(missing if not available_tools
                                 else f"Complete a successful preflight to enable {noun} creation.")

        def layout_selected(_list, row):
            layout = layouts[row.get_index()].name if row is not None else None
            preflight.set_sensitive(row is not None)
            preflight.set_label(f"Run {layout.split()[0]} preflight" if layout else "Run preflight")
            report.set_visible(False)
            creation_status(layout)

        def update(_button=None):
            nonlocal layouts
            old_row = estimates.get_selected_row()
            previous = layouts[old_row.get_index()].name if old_row is not None else None
            sizes = [disk.size_bytes for check, disk in options if check.get_active()]
            selected.set_text(f"{len(sizes)} selected")
            layouts = layouts_for(sizes)
            report.set_visible(False)
            estimates.set_visible(bool(layouts))
            legend.set_visible(bool(layouts))
            hint.set_visible(not layouts)
            while (child := estimates.get_first_child()) is not None:
                estimates.remove(child)
            for layout in layouts:
                failures = layout.failures_tolerated
                protection = "No redundancy"
                if failures == 1:
                    protection = "Survives any single drive failure"
                elif failures > 1:
                    protection = f"Survives any {failures} drive failures"
                comparison_row(estimates, layout.name, protection, capacity(layout.capacity_bytes),
                               bar=CapacityBar((layout.capacity_bytes, layout.protection_bytes, layout.unused_bytes)))
            for index, layout in enumerate(layouts):
                if layout.name == previous:
                    estimates.select_row(estimates.get_row_at_index(index))
                    break

        def check_selection(_button):
            row = estimates.get_selected_row()
            if row is None or not refresh.get_sensitive():
                return
            layout = layouts[row.get_index()].name
            planned = tuple(disk for check, disk in options if check.get_active())
            preflight.set_sensitive(False)
            creation_status(layout, checking=True)
            available.set_sensitive(False)
            estimates.set_sensitive(False)
            refresh.set_sensitive(False)
            report.set_text("Checking drive identities and signatures…")
            report.set_visible(True)

            def finish(message, ready):
                report.set_text(message)
                preflight.set_sensitive(True)
                available.set_sensitive(True)
                estimates.set_sensitive(True)
                refresh.set_sensitive(True)
                creation_status(layout, ready=ready)
                return False

            def worker():
                ready = False
                try:
                    checks = check_drives(planned, layout)
                    ready = bool(checks) and all(ok for _, ok, _ in checks)
                    summary = "read-only preflight complete" if ready else "preflight blocked"
                    message = "\n".join([f"{layout.split()[0]} {summary}",
                                         *(f"{path} · {detail}" for path, _, detail in checks)])
                except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
                    message = f"Preflight could not complete. {error}"
                GLib.idle_add(finish, message, ready)

            threading.Thread(target=worker, name="super-storage-raid-preflight", daemon=True).start()

        def confirm_creation(_button):
            if not create_button.get_sensitive() or creating or not refresh.get_sensitive():
                return
            layout = layouts[estimates.get_selected_row().get_index()].name
            planned = tuple(disk for check, disk in options if check.get_active())
            title = "Create ZFS pool" if zfs else f"Create {layout.split()[0]} array"
            dialog = Gtk.Dialog(title=title, transient_for=window, modal=True)
            dialog.set_default_size(500, -1)
            dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
            accept = dialog.add_button(f"Create {noun}", Gtk.ResponseType.ACCEPT)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
            accept.add_css_class("destructive-action")
            accept.set_sensitive(False)
            content = dialog.get_content_area()
            content.set_spacing(8)
            for edge in ("top", "bottom", "start", "end"):
                getattr(content, f"set_margin_{edge}")(12)
            drives = "\n".join(f"{disk.path} · {disk.model or 'Drive'} · {capacity(disk.size_bytes)}"
                               for disk in planned)
            content.append(Gtk.Label(label=f"Creating {layout} can overwrite data on these drives.\n\n{drives}",
                                     wrap=True, xalign=0))
            name = Gtk.Entry(placeholder_text="Pool name" if zfs else "Array name", max_length=255 if zfs else 24)
            phrase = Gtk.Entry(placeholder_text="Type I AGREE to confirm")
            content.append(name)
            content.append(phrase)

            def check_phrase(_entry):
                accept.set_sensitive(valid_name(name.get_text()) and agreed(phrase))

            name.connect("changed", check_phrase)
            phrase.connect("changed", check_phrase)

            def respond(_dialog, response):
                nonlocal creating
                storage_name = name.get_text()
                confirmation = f"CREATE POOL {storage_name}" if zfs else f"CREATE {storage_name}"
                confirmed = response == Gtk.ResponseType.ACCEPT and accept.get_sensitive()
                dialog.destroy()
                if not confirmed:
                    return
                creating = True
                creation_status(layout, checking=True)
                available.set_sensitive(False)
                estimates.set_sensitive(False)
                preflight.set_sensitive(False)
                refresh.set_sensitive(False)
                report.set_text(f"Creating ZFS pool {storage_name}…" if zfs
                                else f"Creating {layout.split()[0]} array…")
                report.set_visible(True)

                def finish(message, success):
                    nonlocal creating, creation_notice
                    creating = False
                    if success:
                        creation_notice = message
                        if zfs:
                            stack.set_visible_child_name("dashboard")
                        rescan(refresh)
                    else:
                        report.set_text(message)
                        creation_status(layout)
                        available.set_sensitive(True)
                        estimates.set_sensitive(True)
                        preflight.set_sensitive(True)
                        refresh.set_sensitive(True)
                    return False

                def worker():
                    try:
                        message = create_storage(planned, layout, storage_name, confirmation)
                    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
                        GLib.idle_add(finish, str(error), False)
                    else:
                        GLib.idle_add(finish, message, True)

                threading.Thread(target=worker, name="super-storage-create-array", daemon=True).start()

            dialog.connect("response", respond)
            dialog.present()

        excluded_count = 0
        for device, reason in candidates(snapshot):
            name = f"{device.model} ({device.path})" if device.model else device.path
            if reason:
                excluded_count += 1
                comparison_row(unavailable, name, reason, capacity(device.size_bytes))
            else:
                check = Gtk.CheckButton(label=device.model or device.path)
                check.set_tooltip_text(name)
                check.connect("toggled", update)
                options.append((check, device))
                comparison_row(available, "", device.path if device.model else "", capacity(device.size_bytes),
                               check=check)
        available.set_visible(bool(options))
        if excluded_count:
            excluded = Gtk.Expander(label=f"Excluded drives ({excluded_count})")
            excluded.set_child(unavailable)
            planner_body.append(excluded)
        planner_body.append(Gtk.Label(label="Layout estimates", xalign=0, margin_top=8, css_classes=["heading"]))
        selection_hint = "Select drives to compare ZFS layouts." if zfs else "Select at least two drives to compare layouts."
        hint.set_text(selection_hint if options else "No drives available for planning.")
        planner_body.append(hint)
        planner_body.append(estimates)
        planner_body.append(legend)
        if len(options) >= (1 if zfs else 2):
            planner_body.append(preflight)
            planner_body.append(report)
            planner_body.append(create_button)
            planner_body.append(create_hint)
            planner_body.append(helper_link)
            preflight.connect("clicked", check_selection)
            create_button.connect("clicked", confirm_creation)
            estimates.connect("row-selected", layout_selected)
        planner_body.append(Gtk.Label(
            label=("Estimates exclude ZFS overhead. Created pools have no mounted root dataset. " if zfs else
                   "Read-only estimates use the smallest selected drive and exclude metadata and filesystem overhead. ")
                  + "Select a layout to run preflight. The system may ask you to authenticate for read-only access.",
            wrap=True, xalign=0, css_classes=["dim-label"]))
        update()

    def display_arrays(snapshot):
        nonlocal displayed_arrays
        displayed_arrays = snapshot
        rows = lists["arrays"]
        while (child := rows.get_first_child()) is not None:
            rows.remove(child)
        for array in snapshot.arrays:
            warning = ""
            if array.degraded:
                member_label = "member" if array.degraded == 1 else "members"
                warning = f"Degraded · {array.degraded} {member_label} unavailable"
            state = {"read-auto": "Auto-read-only", "readonly": "Read-only"}.get(
                array.state, array.state or "Unknown state")
            if array.expected is None:
                members = "Expected drive count unknown"
            elif array.degraded is None or array.degraded > array.expected:
                members = f"{array.expected} drives expected · Availability unknown"
            else:
                members = f"{array.expected - array.degraded} of {array.expected} drives available"
            details = [array.level.upper() if array.level else "Unknown RAID level", state]
            devices = "\nAttached drives · " + ", ".join(f"/dev/{name}" for name in array.members) if array.members else ""
            if array.size is not None:
                details.append(f"{capacity(array.size)} array capacity")
            card = row("arrays", array.device, " · ".join(details) + devices, warning=warning)
            display_array_usage(card, array, members)
            if array.level == "raid1" and array.degraded:
                reason = repair_blocker(snapshot, array)
                candidates = tuple(repair_candidates(snapshot, array)) if not reason else ()
                if not reason and not candidates:
                    reason = "No eligible replacement at least as large as the attached member."
                if not reason and not can_repair():
                    reason = "Update the RAID helper in Storage Manager to enable replacement."
                button = Gtk.Button(label="Replace missing member…", halign=Gtk.Align.START, sensitive=not reason)
                button.connect("clicked", lambda _, target=array, options=candidates: choose_replacement(target, options))
                card.append(button)
                if reason:
                    card.append(Gtk.Label(label=reason, xalign=0, wrap=True, css_classes=["dim-label"]))
            reason = deletion_blocker(snapshot, array)
            if not reason and not helper_at_least("0.4.3~alpha"):
                reason = "Update the RAID helper in Storage Manager to delete arrays."
            button = Gtk.Button(label="Delete array…", halign=Gtk.Align.START, sensitive=not reason)
            if reason:
                button.set_tooltip_text(reason)
            button.connect("clicked", lambda _, current=snapshot, target=array: confirm_delete(current, target))
            card.append(button)
        if not snapshot.arrays:
            card = row("arrays", "No RAID arrays detected")
            plan = Gtk.Button(label="Open RAID planner", halign=Gtk.Align.START)

            def open_planner(_button):
                creation.set_visible_child_name("raid")
                stack.set_visible_child_name("creation")

            plan.connect("clicked", open_planner)
            card.append(plan)

    def update_summary(snapshot, array_count):
        disks = device_view_roots(snapshot.devices)
        measured = sum(device.size_bytes for device in disks if device.size_bytes is not None)
        raw = capacity(measured) + (" measured" if any(device.size_bytes is None for device in disks) else "")
        disk_label = "disk" if len(disks) == 1 else "disks"
        array_label = "RAID array" if array_count == 1 else "RAID arrays"
        pool_label = "ZFS pool" if len(snapshot.pools) == 1 else "ZFS pools"
        pool_count = "ZFS inventory unavailable" if snapshot.pool_message else f"{len(snapshot.pools)} {pool_label}"
        summary.set_text(f"{len(disks)} {disk_label} · {raw} raw · {array_count} {array_label} · {pool_count}")

    def run_volume_action(operation, label):
        nonlocal creating
        if creating or not refresh.get_sensitive():
            return
        creating = True
        refresh.set_sensitive(False)
        stack.set_sensitive(False)
        status.set_text(label)

        def finish(message, error):
            nonlocal creating, creation_notice
            creating = False
            stack.set_sensitive(True)
            creation_notice = error or message
            rescan(refresh)
            return False

        run_in_background(operation, finish)

    def confirm_delete(snapshot, array):
        if creating or not refresh.get_sensitive():
            return
        try:
            members = deletion_members(snapshot, array)
        except ValueError as error:
            status.set_text(str(error))
            return
        dialog = Gtk.Dialog(title=f"Delete RAID array {array.device}", transient_for=window, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        accept = dialog.add_button("Delete array", Gtk.ResponseType.ACCEPT)
        accept.add_css_class("destructive-action")
        accept.set_sensitive(False)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        body = dialog.get_content_area()
        body.set_spacing(8)
        for edge in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{edge}")(12)
        devices = ", ".join(member[0] for member in members)
        body.append(Gtk.Label(
            label=(f"Deleting {array.device} removes RAID metadata from {devices} and makes the array's data inaccessible. "
                   "Any boot mount created by Super Storage for this array will also be removed."),
            xalign=0, wrap=True))
        phrase = Gtk.Entry(placeholder_text="Type I AGREE to confirm")
        body.append(phrase)
        phrase.connect("changed", lambda entry: accept.set_sensitive(agreed(entry)))

        def reply(_dialog, response):
            confirmed = response == Gtk.ResponseType.ACCEPT and accept.get_sensitive()
            dialog.destroy()
            if confirmed:
                run_volume_action(lambda: delete_array(snapshot, array), "Deleting RAID array…")

        dialog.connect("response", reply)
        dialog.present()

    def confirm_format(array):
        dialog = Gtk.Dialog(title="Create ext4 filesystem", transient_for=window, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        accept = dialog.add_button("Create filesystem", Gtk.ResponseType.ACCEPT)
        accept.add_css_class("destructive-action")
        accept.set_sensitive(False)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        body = dialog.get_content_area()
        body.set_spacing(8)
        for edge in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{edge}")(12)
        body.append(Gtk.Label(label=f"Formatting {array.device} overwrites data on the array.",
                              xalign=0, wrap=True))
        label = Gtk.Entry(placeholder_text="Filesystem label", max_length=16)
        body.append(label)
        phrase = Gtk.Entry(placeholder_text="Type I AGREE to confirm")
        body.append(phrase)

        def changed(_entry):
            accept.set_sensitive(valid_filesystem_label(label.get_text()) and agreed(phrase))

        def reply(_dialog, response):
            name = label.get_text()
            confirmation = f"FORMAT {array.device}"
            confirmed = response == Gtk.ResponseType.ACCEPT and accept.get_sensitive()
            dialog.destroy()
            if confirmed:
                run_volume_action(lambda: create_filesystem(array, name, confirmation), "Creating ext4 filesystem…")

        label.connect("changed", changed)
        phrase.connect("changed", changed)
        dialog.connect("response", reply)
        dialog.present()

    def configure_boot(volume, target):
        dialog = Gtk.MessageDialog(transient_for=window, modal=True, text="Mount at boot",
                                   secondary_text=f"Use {target} on startup. If the array is missing, boot can continue.")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Remove boot mount", Gtk.ResponseType.REJECT)
        dialog.add_button("Enable boot mount", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def reply(_dialog, response):
            dialog.destroy()
            if response in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.REJECT):
                run_volume_action(lambda: filesystem_action(volume, boot_mount=response == Gtk.ResponseType.ACCEPT),
                                  "Updating boot mount…")

        dialog.connect("response", reply)
        dialog.present()

    def display_volumes(snapshot, observed):
        rows = lists["volumes"]
        while (child := rows.get_first_child()) is not None:
            rows.remove(child)
        for volume in observed:
            device = volume.device
            location = ", ".join(device.mounts) if device.mounts else "Unmounted"
            card = row("volumes", device.label or device.path,
                       f"{device.filesystem} · {device.path} · {capacity(device.size_bytes)} · {location}")
            for usage in volume.usage:
                array_metric(card, f"{usage.mount} · {capacity(usage.used)} used · "
                             f"{capacity(usage.available)} available",
                             CapacityBar((usage.used, usage.available, usage.reserved), FILESYSTEM_SEGMENTS))
            if device.mounts and not volume.usage:
                card.append(Gtk.Label(label="Usage statistics are unavailable.", xalign=0, css_classes=["dim-label"]))
            if volume.protected:
                card.append(Gtk.Label(label="Boot storage is protected.", xalign=0, css_classes=["dim-label"]))
                continue
            actions = Gtk.Box(spacing=6)
            card.append(actions)
            unmount = bool(device.mounts)
            verb = "Unmount" if unmount else "Mount"
            reason = mount_blocker(volume, unmount=unmount)
            button = Gtk.Button(label=verb, sensitive=not reason)
            if reason:
                button.set_tooltip_text(reason)
            button.connect("clicked", lambda _, item=volume, detach=unmount, action=verb: run_volume_action(
                lambda: filesystem_action(item, unmount=detach), f"{action}ing filesystem…"))
            actions.append(button)
            target = boot_mount_path(device)
            if target and device.disk_sequence:
                boot = Gtk.Button(label="Mount at boot…")
                boot.connect("clicked", lambda _, item=volume, path=target: configure_boot(item, path))
                actions.append(boot)

        raw = {device.major_minor for device in walk(snapshot.devices)
               if not (device.filesystem or device.uuid or device.partition_table or device.children)}
        helper_versions = {}
        for array in snapshot.arrays:
            if array.device_number not in raw or array.device_number in snapshot.boot_devices:
                continue
            card = row("volumes", array.device, f"{capacity(array.size)} · No filesystem detected")
            reason = filesystem_creation_blocker(snapshot, array)
            if not reason:
                minimum = filesystem_helper_version(array)
                if minimum not in helper_versions:
                    helper_versions[minimum] = helper_at_least(minimum)
                if not helper_versions[minimum]:
                    reason = "Update the RAID helper in Storage Manager to create ext4 filesystems."
            button = Gtk.Button(label="Create ext4 filesystem…", halign=Gtk.Align.START, sensitive=not reason)
            button.connect("clicked", lambda _, item=array: confirm_format(item))
            card.append(button)
            if reason:
                card.append(Gtk.Label(label=reason, xalign=0, wrap=True, css_classes=["dim-label"]))
        if rows.get_first_child() is None:
            row("volumes", "No supported filesystems or unformatted RAID arrays detected")

    def load_volumes():
        snapshot = load()
        return snapshot, volumes(snapshot, measure=True)

    def display(result, error):
        nonlocal latest, creation_notice, full_scan
        full_scan = False
        refresh.set_sensitive(True)
        if error:
            status.set_text(f"Inventory refresh failed. Displayed data may be out of date. {error}")
            return False
        snapshot, observed = result
        latest = snapshot
        refresh_devices()
        display_volumes(snapshot, observed)
        rows = lists["pools"]
        while (child := rows.get_first_child()) is not None:
            rows.remove(child)
        update_summary(snapshot, len(snapshot.arrays))
        display_arrays(snapshot)
        refresh_planner(snapshot, planner_body)
        refresh_planner(snapshot, zfs_planner, zfs=True)
        for pool in snapshot.pools:
            display_pool(pool)
        if not snapshot.pools:
            row("pools", snapshot.pool_message or "No imported pools reported")
        status.set_text(" ".join(filter(None, (creation_notice, *snapshot.messages))))
        creation_notice = ""
        return False

    def show_live_arrays(snapshot, error, full_snapshot):
        nonlocal live_scan
        live_scan = False
        if not window.get_mapped() or latest is not full_snapshot or full_scan or not refresh.get_sensitive():
            return False
        if stack.get_visible_child_name() != "dashboard":
            return False
        if error:
            status.set_text(f"RAID refresh failed. Displayed data may be out of date. {error}")
            return False
        previous = displayed_arrays
        if (snapshot.arrays, snapshot.devices, snapshot.boot_devices, snapshot.boot_observed) != (
                previous.arrays, previous.devices, previous.boot_devices, previous.boot_observed):
            display_arrays(snapshot)
            update_summary(latest, len(snapshot.arrays))
        if status.get_text().startswith("RAID refresh failed."):
            status.set_text(" ".join(latest.messages))
        return False

    def run_in_background(loader, callback):
        def worker():
            try:
                result = loader()
            except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
                GLib.idle_add(callback, None, str(error))
            else:
                GLib.idle_add(callback, result, None)

        threading.Thread(target=worker, name="super-storage-inventory", daemon=True).start()

    def rescan(_button):
        nonlocal full_scan
        full_scan = True
        refresh.set_sensitive(False)
        status.set_text("Reading storage inventory…")
        run_in_background(load_volumes, display)

    def refresh_live_arrays():
        nonlocal live_scan
        if (window.get_mapped() and latest is not None and stack.get_visible_child_name() == "dashboard"
                and refresh.get_sensitive() and not live_scan):
            live_scan = True
            loader = (lambda: dashboard_scan(include_pools=False)) if load is dashboard_scan else load
            full_snapshot = latest
            run_in_background(loader, lambda snapshot, error: show_live_arrays(snapshot, error, full_snapshot))
        return GLib.SOURCE_CONTINUE

    timer = None

    def start_live_refresh(_window):
        nonlocal timer
        timer = GLib.timeout_add_seconds(3, refresh_live_arrays)

    def stop_live_refresh(_window):
        nonlocal timer
        if timer is not None:
            GLib.source_remove(timer)
            timer = None

    window.connect("map", start_live_refresh)
    window.connect("unmap", stop_live_refresh)
    refresh.connect("clicked", rescan)
    show_all.connect("toggled", refresh_devices)
    rescan(refresh)
    return window


def main():
    if os.geteuid() == 0:
        print("Run Super Storage as your normal user.", file=sys.stderr)
        return 1
    app = Gtk.Application(application_id=APP_ID)

    def activate(application):
        window = application.get_active_window() or window_for(application, Gtk, Gdk, GLib)
        window.present()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
