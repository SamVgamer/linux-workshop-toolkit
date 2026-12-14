"""GTK4 archive browser, compressor and extractor."""
import argparse
import os
from pathlib import Path
import sys

import archive_files
import archive_jobs as jobs
import desktop_context as context
import desktop_settings as desktop
import suite_layout
from archive_backend import FORMATS
from super_archive import MAX_PREVIEW_BYTES, archive_name, volume_group
from super_copy import duration_text, size_text
from super_transfer import readable

ROOT = Path(__file__).resolve().parent.parent
APP_ID = "io.github.samvgamer.SuperCompress"
OPERATIONS = ("compress", "extract", "browse", "test")
APP_NAME = desktop.COMPRESS


def create_window(app, Gtk, GLib, Gio, Gdk, Pango, root=ROOT, request=None):
    win = Gtk.ApplicationWindow(application=app, title="Super Compress")
    compact = context.compact_window(request)
    suite_layout.size_window(win, Gdk, suite_layout.CONTEXT_REVIEW_SIZE if compact else (960, 780))
    Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(root/"assets"))
    win.set_icon_name(APP_ID)
    header = Gtk.HeaderBar()
    win.set_titlebar(header)
    sources = []
    state = {"batch": None, "dialog": None, "chooser": None, "close": False,
             "browsed": None, "member_rows": [], "member_page": 0, "selected": set(),
             "files_mount": None}

    def box(vertical=True, spacing=8):
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                       spacing=spacing)

    def margins(widget, size):
        for side in ("top", "bottom", "start", "end"):
            getattr(widget, "set_margin_" + side)(size)

    def label(text, heading=False):
        return Gtk.Label(label=text, xalign=0, wrap=True,
                         css_classes=["heading"] if heading else [])

    def button(text, callback, primary=False):
        widget = Gtk.Button(label=text)
        widget.connect("clicked", callback)
        if primary:
            widget.add_css_class("suggested-action")
        return widget

    outer = box(spacing=0)
    win.set_child(outer)
    setup_scroll = Gtk.ScrolledWindow(vexpand=True)
    setup_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    outer.append(setup_scroll)
    setup = box()
    margins(setup, 14)
    setup_scroll.set_child(setup)
    operation = Gtk.DropDown.new_from_strings(["Compress", "Extract", "Browse archive", "Test integrity"])
    setup.append(operation)
    setup.append(label("Sources", True))
    source_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE,
                             css_classes=["boxed-list"])
    source_scroll = Gtk.ScrolledWindow(min_content_height=70, max_content_height=160,
                                      propagate_natural_height=True, child=source_list)
    source_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    setup.append(source_scroll)
    source_buttons = box(False)
    setup.append(source_buttons)
    settings = desktop.read_json(desktop.config_path(APP_NAME))
    try:
        options = jobs.validated(settings)
    except (TypeError, ValueError):
        options = jobs.DEFAULTS.copy()

    def clear(container):
        while container.get_first_child() is not None:
            container.remove(container.get_first_child())

    def refresh_sources():
        clear(source_list)
        for path in sources:
            row = label(readable(path))
            row.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            row.set_tooltip_text(readable(path))
            source_list.append(row)
        run.set_sensitive(bool(sources))
        members.set_visible(len(sources) == 1 and sources[0] == state["browsed"])

    def choose(title, action, multiple, callback, dismiss=None):
        if state["chooser"] is not None:
            return
        picker = Gtk.FileChooserNative.new(title, win, action, "Select", "Cancel")
        picker.set_select_multiple(multiple)
        state["chooser"] = picker

        def response(obj, result):
            state["chooser"] = None
            if result == Gtk.ResponseType.ACCEPT:
                files = obj.get_files()
                paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
                if paths and all(paths):
                    callback(paths)
                else:
                    if dismiss is not None:
                        profile_error("Choose a destination on a mounted filesystem.")
                    else:
                        message.set_text("Choose files or folders on a local or mounted filesystem.")
            elif dismiss is not None:
                dismiss()
            obj.destroy()

        picker.connect("response", response)
        picker.show()

    def add_paths(paths):
        sources.extend(path for path in paths if path not in sources)
        refresh_sources()

    def remove_paths(_widget):
        for row in reversed(sorted(source_list.get_selected_rows(), key=lambda item: item.get_index())):
            del sources[row.get_index()]
        refresh_sources()

    source_buttons.append(button("Add files…", lambda _: choose("Select files", Gtk.FileChooserAction.OPEN, True, add_paths)))
    source_buttons.append(button("Add folders…", lambda _: choose("Select folders", Gtk.FileChooserAction.SELECT_FOLDER, True, add_paths)))
    source_buttons.append(button("Remove selected", remove_paths))

    destination_box = box()
    setup.append(destination_box)
    destination_box.append(label("Destination", True))
    destination_controls = box(False)
    destination_box.append(destination_controls)
    destination = Gtk.Entry(hexpand=True, placeholder_text="Choose an existing folder")
    destination_controls.append(destination)
    destination_controls.append(button("Browse…", lambda _: choose(
        "Select destination", Gtk.FileChooserAction.SELECT_FOLDER, False,
        lambda paths: destination.set_text(paths[0]))))
    conflict = Gtk.DropDown.new_from_strings(["Keep All — use a numbered name", "Skip existing names"])
    conflict.set_selected(options["conflict"] == "skip")
    destination_box.append(conflict)

    create_box = box()
    setup.append(create_box)
    create_box.append(label("Compression", True))
    names = list(FORMATS)
    formats = Gtk.DropDown.new_from_strings([name.upper() for name in names])
    formats.set_selected(names.index(options["format"]))
    archive_field = Gtk.Entry(text="Archive", max_length=225, hexpand=True, placeholder_text="Archive name")
    create_row = box(False)
    create_row.append(archive_field)
    create_row.append(formats)
    create_box.append(create_row)
    batch_toggle = Gtk.CheckButton(label="Create a separate archive for each source")
    create_box.append(batch_toggle)
    batch_toggle.connect("toggled", lambda widget: archive_field.set_sensitive(not widget.get_active()))
    verify = Gtk.CheckButton(label="Verify archive contents after creation", active=options["verify"])
    create_box.append(verify)
    level = Gtk.SpinButton.new_with_range(0, 9, 1)
    level.set_value(options["level"])
    level_controls = box(False)
    level_controls.append(label("Compression level"))
    level_controls.append(level)
    create_box.append(level_controls)

    profile_row = box(False)
    dropdown = Gtk.DropDown()
    profile_row.append(dropdown)
    saved = jobs.profiles()

    def update_profiles(active="Default"):
        nonlocal saved
        saved = jobs.profiles()
        dropdown.set_model(Gtk.StringList.new(list(saved)))
        dropdown.set_selected(list(saved).index(active))

    def load_profile(_widget, _param):
        profile = dropdown.get_selected_item()
        if profile is None:
            return
        apply_options(saved[profile.get_string()])

    def apply_options(prefs):
        formats.set_selected(names.index(prefs["format"]))
        level.set_value(prefs["level"])
        threads.set_value(prefs["threads"])
        concurrent.set_value(prefs["jobs"])
        verify.set_active(prefs["verify"])
        conflict.set_selected(prefs["conflict"] == "skip")

    def current_options():
        return {"format": names[formats.get_selected()], "level": level.get_value_as_int(),
                "threads": threads.get_value_as_int(), "jobs": concurrent.get_value_as_int(),
                "verify": verify.get_active(), "conflict": "skip" if conflict.get_selected() else "keep_all"}

    def save_profile(_widget):
        dialog = Gtk.Dialog(title="Save compression profile", transient_for=win, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        area = dialog.get_content_area()
        margins(area, 12)
        name = Gtk.Entry(placeholder_text="Profile name", max_length=64)
        area.append(name)
        status = label("")
        area.append(status)

        def response(widget, code):
            if code == Gtk.ResponseType.ACCEPT:
                try:
                    jobs.save_profile(name.get_text(), current_options())
                    update_profiles(name.get_text().strip())
                except (OSError, ValueError) as error:
                    status.set_text(str(error))
                    return
            widget.destroy()

        dialog.connect("response", response)
        dialog.present()

    profile_row.append(button("Save profile…", save_profile))
    create_box.append(profile_row)
    resources = box(False)
    threads = Gtk.SpinButton.new_with_range(1, 32, 1)
    concurrent = Gtk.SpinButton.new_with_range(1, 8, 1)
    threads.set_value(options["threads"])
    concurrent.set_value(options["jobs"])
    resources.append(label("Thread budget"))
    resources.append(threads)
    resources.append(label("Concurrent jobs"))
    resources.append(concurrent)
    setup.append(resources)
    dropdown.set_model(Gtk.StringList.new(list(saved)))
    dropdown.set_selected(Gtk.INVALID_LIST_POSITION)
    dropdown.connect("notify::selected-item", load_profile)

    password = Gtk.PasswordEntry(placeholder_text="Archive password (optional)", show_peek_icon=True)
    setup.append(password)
    members = Gtk.Expander(label="Archive contents")
    member_box = box()
    members.set_child(member_box)
    setup.append(members)
    selective = Gtk.CheckButton(label="Extract only checked entries")
    member_box.append(selective)
    member_hint = label("")
    member_box.append(member_hint)
    pages = box(False)
    member_box.append(pages)
    previous = button("Previous", lambda _: show_members(state["member_page"] - 1))
    following = button("Next", lambda _: show_members(state["member_page"] + 1))
    pages.append(previous)
    pages.append(following)
    member_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
    member_scroll = Gtk.ScrolledWindow(min_content_height=160, child=member_list)
    member_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    member_box.append(member_scroll)

    spacer = Gtk.Box(vexpand=True, visible=False)
    outer.append(spacer)
    footer = box()
    margins(footer, 12)
    outer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
    outer.append(footer)
    message = label("")
    footer.append(message)
    details = Gtk.Expander(label="Job results")
    results = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
    details.set_child(Gtk.ScrolledWindow(min_content_height=100, child=results))
    footer.append(details)
    details.set_visible(False)
    bar = Gtk.ProgressBar(show_text=True)
    footer.append(bar)
    bar.set_visible(False)
    actions = box(False)
    footer.append(actions)

    def show_setup(show):
        if not compact:
            return
        setup_scroll.set_visible(show)
        spacer.set_visible(not show)
        run.set_visible(show)
        prefs.set_visible(show)
        browse_button.set_visible(show)
        batch = state["batch"]
        finished_actions.set_visible(not show and batch is not None and batch.finished.is_set())
        size = suite_layout.CONTEXT_REVIEW_SIZE if show else suite_layout.CONTEXT_PROGRESS_SIZE
        suite_layout.size_window(win, Gdk, size)

    def show_details(widget, _property):
        if compact and not setup_scroll.get_visible():
            size = suite_layout.CONTEXT_DETAILS_SIZE if widget.get_expanded() else suite_layout.CONTEXT_PROGRESS_SIZE
            suite_layout.size_window(win, Gdk, size)

    details.connect("notify::expanded", show_details)

    def persist():
        desktop.write_json(desktop.config_path(APP_NAME), current_options())

    profile_fields = desktop.context_profile_fields("Default destination (optional)")
    profile_fields.update(
        alongside=("Save beside the selected items when Compress has no destination", True),
        name=("Archive name (blank uses the selected item’s name)", ""),
        batch=("Create a separate archive for each source", False),
        format=("Archive format", "zip", {name: name.upper() for name in names}),
        level=("Compression level", 6, range(10)),
        threads=("Thread budget", 4, range(1,33)),
        jobs=("Concurrent jobs", 2, range(1,9)),
        verify=("Verify created archives", True),
        conflict=("File conflicts", "keep_all", {"keep_all": "Keep All", "skip": "Skip existing names"}),
    )

    def validate_profile(values):
        profile = desktop.validated_context_profile(profile_fields, values)
        name = profile["name"].strip()
        if "/" in name or "\\" in name or len(os.fsencode(name)) > 225:
            raise ValueError("Enter a short archive name without path separators.")
        profile["name"] = name
        return profile

    def edit_profile(parent):
        initial = dict(current_options(), batch=batch_toggle.get_active())
        desktop.edit_context_profile(Gtk,parent,APP_NAME,profile_fields,initial,validate_profile,jobs.profiles())

    prefs = desktop.settings_button(Gtk, win, APP_NAME, persist, edit_profile)
    header.pack_end(prefs)

    def show_members(page):
        size = 100
        rows = state["member_rows"]
        state["member_page"] = page
        clear(member_list)
        begin = page * size
        end = min(len(rows), begin + size)
        previous.set_sensitive(page > 0)
        following.set_sensitive(end < len(rows))
        member_hint.set_text(f"Members {begin + 1 if rows else 0:,}–{end:,} of {len(rows):,}. "
                             "Check files and empty folders individually.")

        def toggled(widget, parts):
            if widget.get_active():
                state["selected"].add(parts)
            else:
                state["selected"].discard(parts)

        for path, length, is_dir in rows[begin:end]:
            parts = tuple(path)
            name = readable("/".join(parts)) + ("/" if is_dir else f"  •  {size_text(length)}")
            check = Gtk.CheckButton(active=parts in state["selected"], hexpand=True, tooltip_text=name)
            check.set_child(Gtk.Label(label=name, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE))
            check.connect("toggled", toggled, parts)
            if OPERATIONS[operation.get_selected()] == "browse" and not is_dir:
                row = box(False)
                row.append(check)
                preview = button("Preview text", lambda _, member=parts: preview_member(member))
                preview.set_sensitive(length <= MAX_PREVIEW_BYTES)
                row.append(preview)
                member_list.append(row)
            else:
                member_list.append(check)

    def render_members(result, path):
        state.update(browsed=path, member_rows=result["members"], selected=set(),
                     browse_fingerprint=result["fingerprint"])
        selective.set_active(False)
        show_members(0)
        members.set_expanded(False)
        refresh_sources()

    def show_operation(*_args):
        mode = OPERATIONS[operation.get_selected()]
        create_box.set_visible(mode == "compress")
        destination_box.set_visible(mode in ("compress", "extract"))
        password.set_visible(mode != "compress")
        resources.set_visible(mode in ("compress", "extract", "test"))
        selective.set_visible(mode == "extract")
        run.set_label({"compress": "Create archive", "extract": "Extract", "browse": "Browse", "test": "Test integrity"}[mode])
        if state["browsed"] is not None:
            show_members(state["member_page"])
        refresh_sources()

    def preview_member(parts):
        path = state["browsed"]
        try:
            records = context.take([path])
            if request:
                for record in request["sources"]:
                    if record[0] == path:
                        context.checked(record)
            if len(password.get_text().encode()) > 4096:
                raise ValueError("The archive password is too long.")
        except (OSError, ValueError) as error:
            message.set_text(readable(error))
            return
        work = [{"operation":"preview", "options":current_options(), "paths":[path],
                 "source_records":records, "member":parts, "password":password.get_text(),
                 "fingerprint":state["browse_fingerprint"]}]
        begin(None, save_defaults=False, work=work)

    def show_text_preview(text, member):
        dialog = Gtk.Dialog(title=readable("/".join(member)), transient_for=win, modal=True, destroy_with_parent=True)
        dialog.set_default_size(640, 480)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(text)
        dialog.get_content_area().append(Gtk.ScrolledWindow(child=view, vexpand=True, hexpand=True))
        def close_preview(widget, _response):
            state["dialog"] = None
            widget.destroy()
        dialog.connect("response", close_preview)
        state["dialog"] = dialog
        dialog.present()

    def collect():
        prefs = current_options()
        mode = OPERATIONS[operation.get_selected()]
        if not sources:
            raise ValueError("Select at least one source.")
        if mode == "browse" and len(sources) != 1:
            raise ValueError("Select one archive to browse.")
        paths = [context.checked(record) for record in context.take(sources)]
        if mode != "compress" and not all(Path(path).is_file() for path in paths):
            raise ValueError("Select archive files for this operation.")
        target = context.snapshot(destination.get_text(), True) if mode in ("compress", "extract") else None
        records = context.take(paths)
        if request:
            for record in request["sources"]:
                if record[0] in paths:
                    context.checked(record)
            original_target = request.get("destination")
            if original_target and target and original_target[0] == target[0]:
                context.checked(original_target, True)
        common = {"operation": mode, "options": prefs, "destination": target}
        password_text = password.get_text()
        if len(password_text.encode()) > 4096:
            raise ValueError("The archive password is too long.")
        if mode != "compress":
            common["password"] = password_text
        if mode == "extract" and selective.get_active() and members.get_visible():
            checked = list(state["selected"])
            if not checked:
                raise ValueError("Check archive members before extracting a selection.")
            common["selected"] = checked
            common["fingerprint"] = state["browse_fingerprint"]
        if mode == "compress" and not batch_toggle.get_active():
            return [dict(common, paths=paths, source_records=records, name=archive_field.get_text())]
        if mode != "compress":
            # Multiple selected RAR parts refer to one job.
            groups = {}
            for record in records:
                groups.setdefault(volume_group(Path(record[0])), record)
            records = list(groups.values())
        return [dict(common, paths=[record[0]], source_records=[record],
                     name=Path(record[0]).name if mode == "compress" else archive_name(Path(record[0])))
                for record in records]

    def browse_in_files(path, result):
        def fallback(reason):
            show_setup(True)
            members.set_expanded(True)
            message.set_text(f"Showing archive contents in Super Compress. {readable(reason)}")

        if not result["files_supported"]:
            fallback("Use the built-in browser for password-protected or multipart archives.")
            return
        files = archive_files.files_browser(Gio)
        if files is None:
            fallback("GNOME Files is unavailable.")
            return

        cancellable = Gio.Cancellable()
        state["files_mount"] = cancellable
        setup.set_sensitive(False)
        browse_button.set_sensitive(False)
        run.set_sensitive(False)
        prefs.set_sensitive(False)
        message.set_text("Opening archive in Files…")

        def completed(uri, error):
            if state["files_mount"] is not cancellable:
                return
            state["files_mount"] = None
            setup.set_sensitive(True)
            browse_button.set_sensitive(True)
            run.set_sensitive(bool(sources))
            prefs.set_sensitive(True)
            if error is not None:
                fallback(error)
                return
            try:
                if not files.launch_uris([uri], win.get_display().get_app_launch_context()):
                    raise RuntimeError("Files could not open the archive.")
            except (GLib.Error, RuntimeError) as launch_error:
                fallback(launch_error)
                return
            if compact:
                win.close()
            else:
                show_setup(True)
                message.set_text("Archive opened in Files.")

        archive_files.mount_archive(Gio, GLib, path, result["fingerprint"], cancellable, completed)

    def tick():
        batch = state["batch"]
        progress, outcomes, elapsed = batch.snapshot()
        done = sum(update[0] for update in progress.values())
        known = sum(update[1] for update in progress.values())
        summary = (f"{len(outcomes)} of {len(batch.jobs)} jobs • {duration_text(elapsed)}"
                   f" • {size_text(done / max(elapsed, .01))}/s processed")
        bar.set_text(summary)
        if compact:
            message.set_text("Working…" if not batch.cancelled.is_set() else "Cancelling…")
        if batch.finished.is_set():
            formatted = []
            archive_to_open = None
            failures = cancelled = skipped = 0
            for index, outcome in sorted(outcomes.items()):
                job = batch.jobs[index]
                name = readable(Path(job["paths"][0]).name)
                if "error" in outcome:
                    failures += 1
                    formatted.append(f"{name} — {readable(outcome['error'])}")
                elif outcome.get("cancelled"):
                    cancelled += 1
                    formatted.append(f"{name} — Cancelled")
                else:
                    result = outcome["result"]
                    if "members" in result:
                        render_members(result, job["paths"][0])
                        archive_to_open = (job["paths"][0], result)
                        formatted.append(f"{name} — {result['entries']:,} members")
                    elif "preview" in result:
                        show_text_preview(result["preview"], job["member"])
                        formatted.append(f"{name} — text preview")
                    elif "output" in result:
                        if result["output"] is None:
                            skipped += 1
                            formatted.append(f"{name} — Skipped existing output")
                        else:
                            line = readable(result["output"])
                            if "compressed" in result and progress.get(index, (0, 0))[1]:
                                size = progress[index][1] // (2 if job["options"]["verify"] else 1)
                                if size:
                                    line += f" • {size_text(result['compressed'])} • {result['compressed'] / size:.1%} of source size"
                            formatted.append(line)
                    else:
                        formatted.append(f"{name} — tested {result['entries']:,} members")
            status = ("Failed" if failures else "Cancelled" if cancelled else
                      "Completed with warnings" if skipped else "Completed")
            message.set_text(f"{status} • {summary}")
            desktop.notify(app, Gio, APP_NAME, desktop.classify(status), status)
            results.get_buffer().set_text("\n".join(formatted))
            details.set_visible(True)
            if archive_to_open is None:
                show_setup(any(job["operation"] in ("browse","preview") for job in batch.jobs))
            details.set_expanded(bool(failures or skipped))
            bar.set_visible(False)
            setup.set_sensitive(True)
            prefs.set_sensitive(True)
            browse_button.set_sensitive(True)
            cancel.set_visible(False)
            run.set_sensitive(bool(sources))
            if state["close"]:
                win.close()
            elif archive_to_open is not None:
                browse_in_files(*archive_to_open)
            return False
        if known and len(progress) == len(batch.jobs):
            bar.set_fraction(min(1, done / known))
        else:
            bar.pulse()
        return True

    def begin(_widget, *, save_defaults=True, work=None):
        try:
            if work is None:
                work = collect()
            options = current_options()
            password.set_text("")
            if save_defaults:
                try:
                    persist()
                except (ValueError, OSError) as error:
                    print("Super Compress settings: " + str(error), file=sys.stderr)
            state["batch"] = jobs.Batch(work, options["threads"], options["jobs"])
        except (ValueError, OSError, RuntimeError) as error:
            if save_defaults or OPERATIONS[operation.get_selected()] == "browse":
                show_setup(True)
                message.set_text(readable(error))
            else:
                profile_error(error)
            return
        setup.set_sensitive(False)
        show_setup(False)
        prefs.set_sensitive(False)
        browse_button.set_sensitive(False)
        cancel.set_sensitive(True)
        cancel.set_visible(True)
        run.set_sensitive(False)
        bar.set_visible(True)
        details.set_expanded(False)
        details.set_visible(False)
        message.set_text("Working…")
        GLib.timeout_add(100, tick)

    def stop(_widget):
        state["batch"].stop()
        cancel.set_sensitive(False)
        message.set_text("Cancelling after the current safe checkpoint…")

    def close(_widget):
        batch = state["batch"]
        if batch is None or batch.finished.is_set():
            if state["files_mount"] is not None:
                state["files_mount"].cancel()
                state["files_mount"] = None
            if state["chooser"] is not None:
                state["chooser"].destroy()
            return False
        if state["dialog"] is not None:
            return True
        dialog = Gtk.MessageDialog(transient_for=win, modal=True, text="Cancel archive jobs and close?")
        dialog.add_button("Keep open", Gtk.ResponseType.CANCEL)
        dialog.add_button("Cancel jobs and close", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        state["dialog"] = dialog

        def response(widget, code):
            state["dialog"] = None
            widget.destroy()
            if code == Gtk.ResponseType.ACCEPT:
                state["close"] = True
                stop(None)
                if batch.finished.is_set():
                    win.close()

        dialog.connect("response", response)
        dialog.present()
        return True

    def browse_archive(_widget):
        def open_selected(paths):
            sources[:] = paths
            operation.set_selected(OPERATIONS.index("browse"))
            refresh_sources()
            begin(None, save_defaults=False)
        choose("Select archive to browse", Gtk.FileChooserAction.OPEN, False, open_selected)

    browse_button = button("Browse Archive…", browse_archive)
    header.pack_start(browse_button)
    run = button("Create archive", begin, True)
    cancel = button("Cancel jobs", stop)
    cancel.set_visible(False)
    actions.append(cancel)
    actions.append(run)
    finished_actions = box(False)
    finished_actions.set_visible(False)
    finished_actions.append(button("Back to setup", lambda _: show_setup(True)))
    finished_actions.append(button("Close", lambda _: win.close(), True))
    actions.append(finished_actions)
    win.connect("close-request", close)
    operation.connect("notify::selected", show_operation)
    if request:
        paths, target = context.validate(request)
        sources.extend(paths)
        destination.set_text(target)
        operation.set_selected(OPERATIONS.index(request["mode"]))
    show_operation()

    def profile_error(error):
        show_setup(False)
        message.set_text(readable(error))
        close = button("Close", lambda _: win.close(), True)
        actions.append(close)

    def run_context_profile(raw):
        try:
            profile = validate_profile(raw)
            paths, _target = context.validate(request)
            if not paths:
                raise ValueError("Select source files or folders in Files.")
            compress = request["mode"] == "compress"
            target = context.destination_for_job(request,profile,paths,compress=compress)
            apply_options(profile)
            if compress:
                batch_toggle.set_active(profile["batch"])
                source_name = Path(paths[0]).name if len(paths) == 1 else "Archive"
                while len(os.fsencode(source_name)) > 225:
                    source_name = source_name[:-1]
                archive_field.set_text(readable(profile["name"] or source_name))
        except (OSError, ValueError, TypeError) as error:
            profile_error(error)
            return

        def start_at(path):
            try:
                destination.set_text(context.snapshot(path,True)[0])
            except (OSError,ValueError) as error:
                profile_error(error)
                return
            begin(None,save_defaults=False)

        def pick():
            choose("Select destination",Gtk.FileChooserAction.SELECT_FOLDER,False,
                   lambda paths:start_at(paths[0]),win.close)
            return False

        if target:
            start_at(target)
        else:
            show_setup(False)
            message.set_text("Choose destination")
            GLib.idle_add(pick)

    if request and request["mode"] == "browse":
        begin(None, save_defaults=False)
    else:
        profile = context.job_profile(APP_NAME,request,current_options())
        if profile is not None:
            run_context_profile(profile)
    release = suite_layout.version_footer(Gtk, root)
    if not compact:
        outer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        outer.append(release)
    return win, {"state": state, "version": release, "add_paths": add_paths, "operation": operation,
                 "destination": destination, "run": run, "cancel": cancel, "message": message,
                 "selective": selective, "results": results, "formats": formats,
                 "setup_scroll": setup_scroll, "bar": bar, "browse": browse_button,
                 "member_list": member_list}


def main():
    return desktop.run_standalone(APP_ID, APP_NAME, create_window, ROOT)


if __name__ == "__main__":
    sys.exit(main())
