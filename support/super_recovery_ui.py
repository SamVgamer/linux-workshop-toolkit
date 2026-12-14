"""Standalone GTK4 interface for reviewing and running Super Recovery jobs."""

import os
from pathlib import Path
import sys
import threading

import desktop_settings as desktop
import sort_rules
from suite_layout import size_window, version_footer
from super_copy import duration_text, size_text
import super_recovery as recovery
from super_recovery_imaging import Imaging, default_output_directory, imaging_progress
from super_recovery_mount import Attachment
from super_transfer import readable

ROOT = Path(__file__).resolve().parents[1]
APP_ID = "io.github.samvgamer.SuperRecovery"
METHODS = ("standard", "deep")
ORGANIZATION = ("copy", "sort")


def export_progress(snapshot):
    verified = size_text(snapshot["verified"])
    detail = f"{snapshot['phase']} · {snapshot['done']:,} files · {verified} verified"
    if snapshot["phase"] == "Scanning" or not snapshot["total"]:
        return None, detail

    # The existing transfer ETA measures copy and verification work together.
    total_work = 2 * snapshot["total"]
    work = (snapshot["processed"] + snapshot["verified"]
            + snapshot["verify_inflight"] + snapshot["skipped_bytes"])
    done = min(total_work, work)
    remaining = total_work - done
    fraction = done / total_work
    metrics = [f"{100 * done // total_work}% complete"]
    eta = snapshot["eta"]
    if eta is not None and eta > 0 and remaining:
        metrics.extend((f"{size_text(remaining / eta)}/s processing",
                        f"About {duration_text(eta)} left"))
    elif remaining and not snapshot["cancelled"]:
        metrics.append("Estimating time left…")
    return fraction, detail + "\n" + " · ".join(metrics)


def create_window(app, Gtk, Gdk, Gio, GLib):
    window = Gtk.ApplicationWindow(application=app, title="Super Recovery")
    size_window(window, Gdk, (700, 700))
    header = Gtk.HeaderBar()
    window.set_titlebar(header)
    settings = Gtk.MenuButton(icon_name="emblem-system-symbolic", tooltip_text="Settings")
    settings.update_property([Gtk.AccessibleProperty.LABEL], ["Settings"])
    preferences = Gtk.Popover()
    preferences.set_child(Gtk.CheckButton(
        label="Desktop notifications", active=desktop.preferences("super-recovery")["notifications"],
        margin_start=12, margin_end=12, margin_top=8, margin_bottom=8))
    notify = preferences.get_child()
    settings.set_popover(preferences)
    header.pack_end(settings)
    layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    window.set_child(layout)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
    for edge in ("top", "bottom", "start", "end"):
        getattr(body, "set_margin_" + edge)(16)
    layout.append(Gtk.ScrolledWindow(child=body, vexpand=True))
    state = {"job": None, "dialog": None, "chooser": None, "folder": None, "imaging": None,
             "latest_imaging": None, "latest_job": None, "log_dialog": None, "log_view": None,
             "log_kind": None, "log_request": None, "backend_log": "", "partition_dialog": None}

    def label(container, title):
        widget = Gtk.Label(label=title, xalign=0, wrap=True)
        container.append(widget)
        return widget

    def button(container, name, action):
        widget = Gtk.Button(label=name)
        widget.connect("clicked", action)
        container.append(widget)
        return widget

    def chooser(title, action, entry):
        picker = Gtk.FileChooserNative.new(title, window, action, "Select", "Cancel")
        if action == Gtk.FileChooserAction.SELECT_FOLDER:
            current = Path(entry.get_text())
            if current == default_output_directory():
                try:
                    current.mkdir(mode=0o700, exist_ok=True)
                except OSError:
                    current = Path.home()
            if current.is_absolute() and current.is_dir():
                picker.set_current_folder(Gio.File.new_for_path(str(current)))
        state["chooser"] = picker

        def response(widget, answer):
            if answer == Gtk.ResponseType.ACCEPT:
                picked = widget.get_file()
                if picked and picked.get_path():
                    entry.set_text(picked.get_path())
            state["chooser"] = None
            widget.destroy()

        picker.connect("response", response)
        picker.show()

    setup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
    body.append(setup)
    label(setup, "Source image and output")

    def path_field(title, action):
        row = Gtk.Box(spacing=8)
        entry = Gtk.Entry(hexpand=True, placeholder_text=title)
        entry.update_property([Gtk.AccessibleProperty.LABEL], [title])
        row.append(entry)
        button(row, "Browse…", lambda _: chooser(title, action, entry))
        setup.append(row)
        return entry

    def launch_rescue(_):
        if state["imaging"] is not None or state["job"] is not None:
            return
        try:
            state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
            if not state_dir.is_absolute():
                raise ValueError("The state directory must be an absolute path.")
            imaging = Imaging(ROOT, state_dir / "linux-workshop-toolkit" / "super-recovery")
        except (OSError, ValueError) as error:
            status.set_text(readable(str(error)))
            return
        state["imaging"] = imaging
        state["latest_imaging"] = imaging
        setup.set_sensitive(False)
        start.set_sensitive(False)
        cancel_image.set_sensitive(True)
        cancel_image.set_visible(True)
        view_log.set_visible(True)
        view_recovery_log.set_visible(False)
        open_result.set_visible(False)
        progress.set_fraction(0)
        progress.set_visible(True)
        status.set_text("Choose the source drive in Rescue.")
        GLib.timeout_add(250, imaging_tick)

    image_drive = button(setup, "Image a physical drive…", launch_rescue)
    image = path_field("Raw disk image", Gtk.FileChooserAction.OPEN)
    mapfile = path_field("ddrescue mapfile (optional)", Gtk.FileChooserAction.OPEN)
    label(setup, "Recovery output folder")
    output = path_field("Recovery output folder", Gtk.FileChooserAction.SELECT_FOLDER)
    output.set_text(str(default_output_directory()))
    label(setup, "Recovery profile")
    profile_row = Gtk.Box(spacing=8)
    setup.append(profile_row)
    saved = recovery.profiles()
    names = ["Custom", *saved]
    profile_picker = Gtk.DropDown.new_from_strings(names)
    profile_picker.set_hexpand(True)
    profile_row.append(profile_picker)
    method = Gtk.DropDown.new_from_strings(["Standard — restore the filesystem", "Deep — carve files with PhotoRec"])
    setup.append(method)
    organization = Gtk.DropDown.new_from_strings(["Verified copy", "Verified sort with a Super Sort profile"])
    setup.append(organization)
    try:
        rules = [rule.name for rule in [sort_rules.DEFAULT, *sort_rules.load_profiles()]]
    except (OSError, ValueError):
        rules = [sort_rules.DEFAULT.name]
    rule_picker = Gtk.DropDown.new_from_strings(rules)
    setup.append(rule_picker)
    recursive = Gtk.CheckButton(label="Sort files in subfolders", active=True)
    setup.append(recursive)
    resource_row = Gtk.Box(spacing=10)
    setup.append(resource_row)
    label(resource_row, "Export workers")
    workers = Gtk.SpinButton.new_with_range(1, 32, 1)
    workers.set_value(4)
    resource_row.append(workers)
    label(setup, "Recovery images, mapfiles, raw files and logs are kept.")

    def current_profile():
        return recovery.Profile(METHODS[method.get_selected()], ORGANIZATION[organization.get_selected()],
                                rules[rule_picker.get_selected()], recursive.get_active(), workers.get_value_as_int())

    def show_rule_controls(*_):
        sorted_output = organization.get_selected() == 1
        rule_picker.set_visible(sorted_output)
        recursive.set_visible(sorted_output)

    def load_profile(*_):
        index = profile_picker.get_selected()
        if index == 0 or index >= len(names):
            return
        values = saved[names[index]]
        if values.organization == "sort" and values.sort_profile not in rules:
            status.set_text("That recovery profile refers to a Super Sort profile that is unavailable.")
            return
        method.set_selected(METHODS.index(values.method))
        organization.set_selected(ORGANIZATION.index(values.organization))
        if values.sort_profile in rules:
            rule_picker.set_selected(rules.index(values.sort_profile))
        recursive.set_active(values.recursive)
        workers.set_value(values.workers)
        status.set_text("")

    def save_as(_):
        dialog = Gtk.Dialog(title="Save recovery profile", modal=True, transient_for=window)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        entry = Gtk.Entry(placeholder_text="Profile name")
        index = profile_picker.get_selected()
        if 0 < index < len(names):
            entry.set_text(names[index])
        dialog.get_content_area().append(entry)
        state["dialog"] = dialog

        def save(widget, answer):
            if answer == Gtk.ResponseType.ACCEPT:
                try:
                    values = current_profile()
                    name = recovery.save_profile(entry.get_text(), values)
                    saved[name] = values
                    if name not in names:
                        names.append(name)
                        profile_picker.get_model().append(name)
                    profile_picker.set_selected(names.index(name))
                    status.set_text("Recovery profile saved.")
                except (OSError, ValueError) as error:
                    status.set_text(readable(str(error)))
            state["dialog"] = None
            widget.destroy()

        dialog.connect("response", save)
        dialog.present()

    button(profile_row, "Save profile…", save_as)
    profile_picker.connect("notify::selected", load_profile)
    organization.connect("notify::selected", show_rule_controls)
    show_rule_controls()

    def dismiss_partition_dialog():
        dialog = state["partition_dialog"]
        if dialog is not None:
            state["partition_dialog"] = None
            dialog.destroy()

    def choose_partition(job):
        dialog = Gtk.Dialog(title="Choose a partition to recover", transient_for=window,
                            modal=True, destroy_with_parent=True)
        size_window(dialog, Gdk, (550, 320))
        back = dialog.add_button("Cancel recovery", Gtk.ResponseType.CANCEL)
        accept = dialog.add_button("Recover this partition", Gtk.ResponseType.ACCEPT)
        accept.set_sensitive(False)
        content = dialog.get_content_area()
        content.set_spacing(10)
        for edge in ("top", "bottom", "start", "end"):
            getattr(content, "set_margin_" + edge)(12)
        label(content, "Select a partition. Super Recovery reads it through a read-only mount.")
        partitions = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, activate_on_single_click=False)
        partitions.add_css_class("boxed-list")
        for _, description in job.volumes:
            row = Gtk.Label(label=readable(description), xalign=0, wrap=True,
                            margin_start=12, margin_end=12, margin_top=10, margin_bottom=10)
            partitions.append(row)
        content.append(Gtk.ScrolledWindow(child=partitions, vexpand=True))
        state["partition_dialog"] = dialog

        def respond(_widget, response):
            row = partitions.get_selected_row()
            if response == Gtk.ResponseType.ACCEPT:
                if row is None:
                    return
                job.choose(row.get_index())
                dismiss_partition_dialog()
            else:
                stop(None)

        def closed(_widget):
            stop(None)
            return True

        partitions.connect("row-selected", lambda _list, row: accept.set_sensitive(row is not None))
        dialog.connect("response", respond)
        dialog.connect("close-request", closed)
        dialog.set_focus(back)
        dialog.present()
        partitions.unselect_all()

    progress = Gtk.ProgressBar(visible=False)
    body.append(progress)
    status = label(body, "")
    def imaging_details(imaging):
        try:
            return imaging.tail()
        except OSError as error:
            return readable(str(error))

    def write_log(details):
        view = state["log_view"]
        if view is None:
            return
        buffer = view.get_buffer()
        if details != buffer.get_text(*buffer.get_bounds(), False):
            buffer.set_text(details)
            view.scroll_to_iter(buffer.get_end_iter(), 0, False, 0, 0)

    def refresh_recovery_log():
        if state["log_kind"] != "recovery":
            return False
        job = state["latest_job"]
        if state["log_request"] is None:
            request = object()
            state["log_request"] = request

            def deliver(details):
                if state["log_request"] is request:
                    state["log_request"] = None
                    if state["latest_job"] is job:
                        state["backend_log"] = details
                return False

            def read():
                GLib.idle_add(deliver, job.backend_logs())

            # Reading from an external or stalled disk must not block GTK.
            threading.Thread(target=read, name="lwt-recovery-log", daemon=True).start()
        write_log(readable("\n\n".join(filter(None, (job.log_text(), state["backend_log"])))))
        return True

    def show_log(kind):
        if state["log_dialog"] is not None:
            state["log_dialog"].present()
            return
        title = "Imaging log" if kind == "imaging" else "Recovery log"
        dialog = Gtk.Dialog(title=title, transient_for=window,
                            modal=kind == "imaging", destroy_with_parent=True)
        size_window(dialog, Gdk, (700, 440))
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                            wrap_mode=Gtk.WrapMode.WORD_CHAR)
        dialog.get_content_area().append(Gtk.ScrolledWindow(child=view, vexpand=True, hexpand=True))
        state.update(log_dialog=dialog, log_view=view, log_kind=kind, backend_log="")
        if kind == "imaging":
            write_log(imaging_details(state["latest_imaging"]))
        else:
            refresh_recovery_log()

        def close_log(widget, *_):
            state.update(log_dialog=None, log_view=None, log_kind=None)
            widget.destroy()
            return True

        dialog.connect("close-request", close_log)
        dialog.connect("response", close_log)
        dialog.present()
        if kind == "recovery":
            GLib.timeout_add_seconds(1, lambda: refresh_recovery_log()
                                     if state["log_dialog"] is dialog else False)

    def imaging_tick():
        imaging = state["imaging"]
        code = imaging.poll()
        details = imaging_details(imaging)
        if state["log_kind"] == "imaging":
            write_log(details)
        if code is None:
            counters, percent = imaging_progress(details)
            if percent is None:
                progress.pulse()
            else:
                progress.set_fraction(percent / 100)
            if not imaging.interrupted:
                if percent is not None:
                    status.set_text(readable(f"{percent:.2f}% · {counters}" if counters else f"{percent:.2f}% rescued"))
                elif counters:
                    status.set_text(readable(counters))
                elif "\nImage: " in details:
                    status.set_text("Creating the disk image. Authenticate if prompted.")
                elif "select the destination folder" in details:
                    status.set_text("Choose a folder to save the disk image and mapfile, then name the image.")
            return True

        state["imaging"] = None
        setup.set_sensitive(True)
        start.set_sensitive(True)
        cancel_image.set_visible(False)
        progress.set_visible(False)
        if imaging.interrupted:
            message = "Imaging stopped. Keep any partial image and mapfile together."
        elif "terminal is required" in details.casefold():
            message = "Could not authenticate for imaging. See the imaging log."
        elif code:
            message = f"Rescue exited with status {code}. See the imaging log."
        elif "Mapfile reports all blocks rescued." in details:
            files = imaging.completed_files()
            if files is None:
                message = "Imaging completed. Select the image and mapfile above."
            else:
                image.set_text(str(files[0]))
                mapfile.set_text(str(files[1]))
                message = "Imaging completed. The image and mapfile are ready to review."
        elif "Review the mapfile" in details:
            message = "Rescue finished with unreadable or unfinished blocks. Review the mapfile."
        else:
            message = "Rescue closed. See the imaging log for details."
        status.set_text(message)
        return False

    def cancel_imaging(_):
        imaging = state["imaging"]
        if imaging is None:
            return
        try:
            imaging.cancel()
            cancel_image.set_sensitive(False)
            status.set_text("Waiting for Rescue to stop and release the image and mapfile.")
        except OSError as error:
            status.set_text(readable(str(error)))

    def save_notifications(widget):
        try:
            desktop.write_json(desktop.config_path("super-recovery-desktop"),
                               {"notifications": widget.get_active()})
        except (OSError, ValueError) as error:
            status.set_text(readable(str(error)))

    notify.connect("toggled", save_notifications)
    actions = Gtk.Box(spacing=8, margin_top=4, margin_bottom=12, margin_start=16, margin_end=16)
    layout.append(actions)

    def open_folder(_):
        try:
            job = state["job"]
            folder = job.folder if job is not None else state["folder"]
            if folder is None:
                return
            uri = folder.as_uri()
            Gio.AppInfo.launch_default_for_uri(uri, window.get_display().get_app_launch_context())
        except (GLib.Error, OSError) as error:
            status.set_text(readable(str(error)))

    def stop(_):
        state["job"].stop()
        cancel.set_sensitive(False)
        dismiss_partition_dialog()

    def tick():
        job = state["job"]
        stage = job.stage
        detail = ""
        if isinstance(job.controller, recovery.Transfer) and stage == "Exporting recovered files":
            fraction, detail = export_progress(job.controller.snapshot())
            if fraction is None:
                progress.pulse()
            else:
                progress.set_fraction(fraction)
        elif isinstance(job.controller, recovery.Recovery) and stage == "Carving with PhotoRec":
            progress.pulse()
            detail = f"{job.controller.status} · {duration_text(job.controller.elapsed)} elapsed"
        else:
            progress.pulse()
        if (stage == "Choose a filesystem" and not job.finished.is_set()
                and not job.selected.is_set() and not job.cancelled.is_set()
                and state["partition_dialog"] is None):
            choose_partition(job)
        if not job.finished.is_set():
            waiting = ""
            if job.cancelled.is_set():
                waiting = "Cancellation requested. Waiting for the active operation to return."
            elif stage != "Choose a filesystem" and job.quiet_seconds() >= 30:
                waiting = f"No new progress reported for {duration_text(job.quiet_seconds())}. See the recovery log."
            status.set_text(readable("\n".join(filter(None, (stage, detail, waiting, job.message)))))
            open_result.set_visible(job.folder is not None)
            return True

        progress.set_visible(False)
        cancel.set_visible(False)
        dismiss_partition_dialog()
        setup.set_sensitive(True)
        start.set_sensitive(True)
        state.update(job=None, folder=job.folder)
        open_result.set_visible(job.folder is not None)
        try:
            preferences = desktop.preferences("super-recovery")
            event = desktop.classify(stage)
            if preferences["notifications"] and preferences.get(event) and app.get_is_registered():
                notice = Gio.Notification.new("Super Recovery")
                notice.set_body(stage)
                app.send_notification("result", notice)
        except (GLib.Error, OSError, ValueError):
            pass
        result = job.result or {}
        summary = f"{result.get('done', 0):,} files exported · {result.get('verified', 0):,} bytes verified"
        excluded = result.get("excluded", 0)
        if excluded:
            summary += f" · {excluded:,} entries excluded"
        unmatched = result.get("unmatched", 0)
        if unmatched:
            summary += f" · {unmatched:,} unmatched files retained at the source"
        status.set_text(readable("\n".join(filter(None, (stage, job.message,
                                                          summary if result else None,
                                                          str(job.folder) if job.folder else None)))))
        return False

    def review(_):
        try:
            if not image.get_text() or not output.get_text():
                raise ValueError("Select a raw disk image and a recovery output folder.")
            destination = Path(output.get_text())
            if destination == default_output_directory():
                destination.mkdir(mode=0o700, exist_ok=True)
            plan = recovery.review(image.get_text(), destination, mapfile.get_text(), current_profile())
        except (OSError, ValueError) as error:
            status.set_text(readable(str(error)))
            return

        method_text = ("Attach the image read-only and recover the original file structure."
                       if plan.profile.method == "standard" else
                       "Scan the raw image with PhotoRec. File carving generally cannot restore names or folders.")
        organization_text = (f"Sort with {plan.rules.name} and verify the exported copies."
                             if plan.rules else "Copy and verify the recovered files.")
        map_text = ("Mapfile covers the entire image." if plan.mapfile else
                    "No mapfile supplied. Confirm this is the image you intend to recover.")
        text = (f"{method_text}\n{organization_text}\n\n"
                f"Image: {plan.image}\nImage size: {GLib.format_size(plan.expected[2])}\n"
                f"Output: {plan.output.path}\n"
                f"Available: {GLib.format_size(plan.free)}\n{map_text}")
        dialog = Gtk.MessageDialog(transient_for=window, modal=True, text="Review recovery",
                                   secondary_text=readable(text))
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Start recovery", Gtk.ResponseType.ACCEPT)
        state["dialog"] = dialog

        def confirmed(widget, answer):
            state["dialog"] = None
            widget.destroy()
            if answer != Gtk.ResponseType.ACCEPT:
                return
            job = recovery.Job(plan, lambda path, fd: Attachment(Gio, GLib, path, fd))
            state.update(job=job, latest_job=job, backend_log="")
            view_recovery_log.set_visible(True)
            view_log.set_visible(False)
            setup.set_sensitive(False)
            start.set_sensitive(False)
            open_result.set_visible(False)
            cancel.set_sensitive(True)
            cancel.set_visible(True)
            progress.set_fraction(0)
            progress.set_visible(True)
            job.thread.start()
            GLib.timeout_add(150, tick)

        dialog.connect("response", confirmed)
        dialog.present()

    start = button(actions, "Review recovery", review)
    start.add_css_class("suggested-action")
    cancel = button(actions, "Cancel recovery", stop)
    cancel.set_visible(False)
    cancel_image = button(actions, "Cancel imaging", cancel_imaging)
    cancel_image.set_visible(False)
    view_log = button(actions, "View imaging log…", lambda _: show_log("imaging"))
    view_log.set_visible(False)
    view_recovery_log = button(actions, "View recovery log…", lambda _: show_log("recovery"))
    view_recovery_log.set_visible(False)
    open_result = button(actions, "Open job folder", open_folder)
    open_result.set_visible(False)

    def close(_):
        if state["imaging"] is not None:
            status.set_text("Finish imaging or use Cancel imaging before closing Super Recovery.")
            return True
        if state["job"] is not None:
            stop(None)
            return True
        if state["chooser"] is not None:
            state["chooser"].destroy()
        return False

    release = version_footer(Gtk, ROOT)
    layout.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
    layout.append(release)
    window.connect("close-request", close)
    return window, {
        "image": image, "mapfile": mapfile, "output": output, "method": method,
        "review": start, "status": status, "state": state, "open_result": open_result,
        "settings": settings, "notifications": notify, "image_drive": image_drive,
        "view_log": view_log, "view_recovery_log": view_recovery_log,
        "cancel_image": cancel_image, "progress": progress, "version": release,
    }


def main():
    if os.geteuid() == 0:
        print("Run Super Recovery as your normal user.", file=sys.stderr)
        return 1
    os.umask(0o077)
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk

    app = Gtk.Application(application_id=APP_ID)

    def activate(application):
        window = application.get_active_window()
        if window is None:
            window, _ = create_window(application, Gtk, Gdk, Gio, GLib)
        window.present()

    app.connect("activate", activate)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
