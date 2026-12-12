"""Super Copy: standalone GTK4 interface for verified file transfer."""
import datetime
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading

import super_transfer as transfer
import suite_layout
import desktop_context
import desktop_settings as desktop

ROOT=Path(__file__).resolve().parent.parent
APP_ID="io.github.samvgamer.SuperCopy"
DEFAULTS={"policy":"keep_all","verify":True,"skip_identical":False,"destination":"","workers":4}


def settings_path():
    base=Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
    return base/"linux-workshop-toolkit"/"super-copy.json"


def load_settings(path=None):
    path=settings_path() if path is None else Path(path)
    try:
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size>65536:
            return DEFAULTS.copy()
        data=json.loads(path.read_text())
        if not isinstance(data,dict):
            return DEFAULTS.copy()
        result=DEFAULTS.copy()
        if data.get("policy") in transfer.POLICIES:
            result["policy"]=data["policy"]
        for key in ("verify","skip_identical"):
            if type(data.get(key)) is bool:
                result[key]=data[key]
        if isinstance(data.get("destination"),str) and "\0" not in data["destination"]:
            result["destination"]=data["destination"]
        if type(data.get("workers")) is int and 1<=data["workers"]<=32:
            result["workers"]=data["workers"]
        if isinstance(data.get("profile"),str):
            result["profile"]=data["profile"]
        if type(data.get("recursive")) is bool:
            result["recursive"]=data["recursive"]
        return result
    except (OSError,ValueError,UnicodeError):
        return DEFAULTS.copy()


def save_settings(values,path=None):
    path=settings_path() if path is None else Path(path)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Settings path is not a regular file.")
    fd,temp=tempfile.mkstemp(prefix=".super-copy-",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as output:
            json.dump(values,output,ensure_ascii=True,indent=2)
        os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)


def size_text(value):
    value=float(value)
    for unit in ("B","KB","MB","GB","TB","PB"):
        if value<1000 or unit=="PB":
            return f"{value:.0f} B" if unit=="B" else f"{value:.2f} {unit}"
        value/=1000


def duration_text(value):
    if value is None:
        return "Estimating…"
    value=max(0,int(value+.5))
    h,r=divmod(value,3600)
    m,s=divmod(r,60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s" if m else f"{s}s"


def result_status(data,moving=False):
    """Distinguish unsupported Unix permissions from other job warnings.

    Do not downgrade actual errors, timestamp loss, omitted entries or
    retained move originals to a successful result.
    """
    phase=data["phase"]
    unsupported=data.get("unsupported_permissions",0)
    permission_only=(phase=="Completed with warnings" and unsupported>0
                     and data["warnings"]==unsupported and not data["errors"]
                     and not data["excluded"] and
                     not (moving and (data["skipped"] or data["retained_dirs"])))
    if permission_only:
        return "Completed",True
    return phase,phase=="Completed"


def create_window(app,Gtk,GLib,Gio,Gdk,Pango,root=ROOT,initial=None,sorter=None,context=None):
    app_name="Super Sort" if sorter else "Super Copy"
    app_id=sorter.APP_ID if sorter else APP_ID
    desktop_name=desktop.SORT if sorter else desktop.COPY
    config_path=settings_path().with_name("super-sort.json") if sorter else settings_path()
    settings=load_settings(config_path)
    compact=desktop_context.compact_window(context)
    sources=[]
    state={"run":None,"timer":None,"chooser":None,"close_after":False,"dialog":None,
           "shown_conflict":None,"result":None,"preview":None,"preview_timer":None}
    win=Gtk.ApplicationWindow(application=app)
    win.set_title(app_name)
    full_size=(1080,920) if sorter else (1000,880)
    suite_layout.size_window(win,Gdk,suite_layout.CONTEXT_REVIEW_SIZE if compact else full_size)
    Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(root/"assets"))
    win.set_icon_name(app_id)
    css=Gtk.CssProvider()
    css.load_from_data(b"""
        .sc-card { border: 1px solid alpha(currentColor,0.14); border-radius: 12px; padding: 10px; }
        .sc-progress progress { background-color: #25816d; }
        .sc-success { background-color: #25816d; color: white; border-radius: 10px; padding: 12px; }
        .sc-warning { background-color: #e4b526; color: #191919; border-radius: 10px; padding: 12px; }
        .sc-source row { padding: 8px; }
    """)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    header=Gtk.HeaderBar()
    title=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
    title.append(Gtk.Label(label=app_name,css_classes=["heading"]))
    if not compact:
        title.append(Gtk.Label(label="Linux Workshop Toolkit Suite",css_classes=["dim-label","caption"]))
    header.set_title_widget(title)
    win.set_titlebar(header)

    def text(value="",style=None,dim=False):
        label=Gtk.Label(label=value,xalign=0,wrap=True)
        label.set_max_width_chars(76)
        if style:
            label.add_css_class(style)
        if dim:
            label.add_css_class("dim-label")
        return label

    def box(spacing=12):
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=spacing)

    def row(spacing=8):
        return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=spacing)

    def button(label,callback,primary=False):
        widget=Gtk.Button(label=label)
        if primary:
            widget.add_css_class("suggested-action")
        widget.connect("clicked",callback)
        return widget

    def clear(container):
        while container.get_first_child() is not None:
            container.remove(container.get_first_child())

    outer=box(0)
    win.set_child(outer)
    stack=Gtk.Stack(vexpand=True,hexpand=True,hhomogeneous=False,vhomogeneous=False)
    outer.append(stack)
    footer=row(10)
    for setter in (footer.set_margin_top,footer.set_margin_bottom,footer.set_margin_start,footer.set_margin_end):
        setter(12)
    version=text((root/"VERSION").read_text().strip(),dim=True)
    version.set_hexpand(True)
    footer.append(version)
    footer.append(text("Rule-based file organisation" if sorter else "Verified file transfer",dim=True))
    if not compact:
        outer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        outer.append(footer)

    def show_page(name, size=suite_layout.CONTEXT_REVIEW_SIZE):
        stack.set_visible_child_name(name)
        if compact:
            suite_layout.size_window(win,Gdk,size)


    page_actions={}
    def page(name):
        frame=box(0)
        container=box(5 if name=="config" else 8)
        for setter in (container.set_margin_top,container.set_margin_bottom,container.set_margin_start,container.set_margin_end):
            setter(10 if name=="config" else 16)
        scroller=Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(container)
        frame.append(scroller)
        frame.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        actions=box(6)
        for setter in (actions.set_margin_top,actions.set_margin_bottom,actions.set_margin_start,actions.set_margin_end):
            setter(10)
        frame.append(actions)
        page_actions[name]=actions
        stack.add_named(frame,name)
        return container

    config=page("config")
    config.append(text("Organise files with sorting rules" if sorter else "Copy or move files","title-1"))
    config.append(text("Preview a sorting plan before transferring files." if sorter else "Select sources and a destination. Existing files are never overwritten.",dim=True))
    config.append(text("Operation","title-3"))
    operation=Gtk.DropDown.new_from_strings(["Copy — keep originals","Move — remove verified originals"])
    config.append(operation)
    move_help=text("Move always verifies destination contents before removing originals. Skipped files remain at the source.",dim=True)
    move_help.set_visible(False)
    config.append(move_help)
    config.append(text("Sources","title-3"))
    source_box=box(6)
    source_box.add_css_class("sc-card")
    source_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE)
    source_list.add_css_class("sc-source")
    source_list.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
    source_scroll=Gtk.ScrolledWindow()
    source_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    source_scroll.set_min_content_height(28)
    source_scroll.set_max_content_height(88)
    source_scroll.set_visible(False)
    source_scroll.set_propagate_natural_height(False)
    source_scroll.set_child(source_list)
    source_box.append(source_scroll)
    source_summary=text("No sources selected",dim=True)
    source_box.append(source_summary)
    source_actions=row()
    source_box.append(source_actions)
    config.append(source_box)

    def refresh_sources():
        clear(source_list)
        for path in sources:
            entry=Gtk.ListBoxRow()
            item=text(transfer.readable(path))
            item.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            item.set_tooltip_text(transfer.readable(path))
            entry.set_child(item)
            source_list.append(entry)
        source_scroll.set_min_content_height(min(88,max(28,len(sources)*28)))
        source_scroll.set_visible(bool(sources))
        source_summary.set_text(f"{len(sources)} selected source"+("s" if len(sources)!=1 else "") if sources else "No sources selected")
        start.set_sensitive(bool(sources and destination.get_text().strip()))

    def chooser(title,action,multiple,callback,dismiss=None):
        if state["chooser"] is not None:
            return
        dialog=Gtk.FileChooserNative.new(title,win,action,"Select","Cancel")
        dialog.set_select_multiple(multiple)
        state["chooser"]=dialog
        def response(obj,code):
            state["chooser"]=None
            if code==Gtk.ResponseType.ACCEPT:
                model=obj.get_files()
                paths=[model.get_item(i).get_path() for i in range(model.get_n_items())]
                callback([p for p in paths if p is not None])
            elif dismiss is not None:
                dismiss()
            obj.destroy()
        dialog.connect("response",response)
        dialog.show()

    def add_paths(paths):
        for raw in paths:
            if raw not in sources:
                sources.append(raw)
        refresh_sources()

    def remove_selected(_):
        for entry in sorted(source_list.get_selected_rows(),key=lambda r:r.get_index(),reverse=True):
            del sources[entry.get_index()]
        refresh_sources()

    source_actions.append(button("Add files…",lambda _:chooser("Select source files",Gtk.FileChooserAction.OPEN,True,add_paths)))
    source_actions.append(button("Add folders…",lambda _:chooser("Select source folders",Gtk.FileChooserAction.SELECT_FOLDER,True,add_paths)))
    source_actions.append(button("Remove selected",remove_selected))
    source_actions.append(button("Clear",lambda _:(sources.clear(),refresh_sources())))

    config.append(text("Destination","title-3"))
    destination_row=row()
    destination=Gtk.Entry(hexpand=True)
    destination.set_placeholder_text("Choose an existing destination folder")
    destination.set_text(settings["destination"])
    destination_row.append(destination)
    destination_row.append(button("Browse…",lambda _:chooser("Select destination",Gtk.FileChooserAction.SELECT_FOLDER,False,
                                      lambda paths:destination.set_text(paths[0]) if paths else None)))
    config.append(destination_row)
    config.append(text("Matched files are grouped into the destination folders defined by your rules." if sorter else "Folder structure is retained; existing directories are merged.",dim=True))
    if sorter:
        config.append(text("Sorting profile","title-3"))
        profile_controls,get_profile,recursive=sorter.create_profile_controls(Gtk,Gdk,win,settings.get("profile",""))
        recursive.set_active(settings.get("recursive",True))
        config.append(profile_controls)

    config.append(text("File conflicts","title-3"))
    policies=["keep_all","ask","skip"]
    descriptions=["Keep All — number incoming files automatically","Ask on each conflict","Skip existing names"]
    policy=Gtk.DropDown.new_from_strings(descriptions)
    policy.set_selected(policies.index(settings["policy"]))
    config.append(policy)
    config.append(text("Keep All uses the next free numbered filename, e.g. Report (1).pdf.",dim=True))
    verify=Gtk.CheckButton(label="Verify copied files at the destination (SHA-256)",active=settings["verify"])
    duplicates=Gtk.CheckButton(label="Skip byte-identical files when a name conflicts",active=settings["skip_identical"])
    config.append(verify)
    config.append(duplicates)
    worker_row=row()
    worker_row.append(text("Concurrent files"))
    workers=Gtk.SpinButton.new_with_range(1,32,1)
    workers.set_value(settings["workers"])
    worker_row.append(workers)
    worker_row.append(text("Ask and identical-file skipping use one worker.",dim=True))
    config.append(worker_row)
    details=Gtk.Expander(label="Metadata and file handling")
    details.set_child(text("Symbolic links and special files are excluded and logged. Ownership, ACLs and extended attributes are not copied.",dim=True))
    config.append(details)
    config_error=text("")
    config_error.add_css_class("error")
    page_actions["config"].append(config_error)
    config_error.set_visible(False)
    config_error.connect("notify::label",lambda *_:config_error.set_visible(bool(config_error.get_text())))
    start=Gtk.Button(label="Preview sort" if sorter else "Start copy")
    start.add_css_class("suggested-action")
    page_actions["config"].append(start)
    destination.connect("changed",lambda _:start.set_sensitive(bool(sources and destination.get_text().strip())))
    copy_verify=[verify.get_active()]
    def context_fields(sort_profiles=None):
        fields=desktop.context_profile_fields()
        fields.update(policy=("File conflicts","keep_all",dict(zip(policies,descriptions))),
                      verify=("Verify copies with SHA-256",True),
                      skip_identical=("Skip identical files on conflicts",False),
                      workers=("Concurrent files",4,range(1,33)))
        if sorter:
            choices=sort_profiles if sort_profiles is not None else [sorter.rules.DEFAULT,*sorter.rules.load_profiles()]
            fields.update(profile=("Sorting profile",sorter.rules.DEFAULT.name,{p.name:p.name for p in choices}),
                          recursive=("Include subfolders",True))
        return fields

    def edit_profile(parent):
        try:
            fields=context_fields()
            desktop.edit_context_profile(Gtk,parent,desktop_name,fields,current_settings(operation.get_selected()==1),
                                         lambda values:desktop.validated_context_profile(fields,values))
        except (OSError,ValueError,TypeError) as error:
            issue=Gtk.MessageDialog(transient_for=parent,modal=True,buttons=Gtk.ButtonsType.CLOSE,
                                    text="Could not load context menu profile")
            issue.set_property("secondary-text",str(error))
            issue.connect("response",lambda obj,_answer:obj.destroy())
            issue.present()

    prefs_button=desktop.settings_button(Gtk,win,desktop_name,
        lambda: save_settings(current_settings(operation.get_selected()==1),config_path),edit_profile)
    header.pack_end(prefs_button)
    def operation_changed(*_):
        moving=operation.get_selected()==1
        if moving:
            copy_verify[0]=verify.get_active()
            verify.set_active(True)
        else:
            verify.set_active(copy_verify[0])
        verify.set_sensitive(not moving)
        move_help.set_visible(moving)
        start.set_label("Preview sort" if sorter else "Start move" if moving else "Start copy")
    operation.connect("notify::selected",operation_changed)

    if sorter:
        preview_page=page("preview")
        preview_heading=text("Sorting preview","title-1")
        preview_page.append(preview_heading)
        preview_summary=text("Scanning files…",dim=True)
        preview_page.append(preview_summary)
        preview_list=box(6)
        preview_page.append(preview_list)
        preview_actions=row()
        preview_back=Gtk.Button(label="Back to setup")
        preview_apply=Gtk.Button(label="Start sort")
        preview_apply.add_css_class("suggested-action")
        preview_actions.append(preview_back)
        preview_actions.append(preview_apply)
        page_actions["preview"].append(preview_actions)

    progress_page=page("progress")
    status=text("Scanning","title-3" if compact else "title-1")
    progress_page.append(status)
    totals=text("0 B of 0 B","heading" if compact else "title-2")
    progress_page.append(totals)
    bar=Gtk.ProgressBar(show_text=True)
    bar.add_css_class("sc-progress")
    progress_page.append(bar)
    metrics=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,min_children_per_line=1,max_children_per_line=3,
                        column_spacing=10,row_spacing=10)
    values={}
    for key,caption in (("rate","Transfer speed"),("eta","Time remaining"),("files","Files processed"),
                        ("renamed","Conflicts renamed"),("verified","Verified"),("skipped","Skipped"),("moved","Originals removed"),("workers","Active workers")):
        panel=box(4)
        panel.add_css_class("sc-card")
        panel.append(text(caption,dim=True))
        value=text("—","title-2")
        values[key]=value
        if key=="moved":
            moved_panel=panel
        panel.append(value)
        metrics.append(panel)
    progress_page.append(metrics)
    metrics.set_visible(not compact)
    compact_metrics=text("",dim=True)
    if compact:
        progress_page.append(compact_metrics)
    moved_panel.get_parent().set_visible(False)
    current=text("",dim=True)
    current.set_selectable(True)
    if compact:
        current.set_wrap(False)
        current.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    progress_page.append(current)
    conflict_box=box(10)
    conflict_box.set_visible(False)
    progress_page.append(conflict_box)
    note=text("")
    note.set_selectable(True)
    progress_page.append(note)
    control_row=row()
    pause=Gtk.Button(label="Pause")
    cancel=Gtk.Button(label="Cancel")
    control_row.append(pause)
    control_row.append(cancel)
    page_actions["progress"].append(control_row)
    def toggle_pause(_):
        run=state["run"]
        if run:
            run.set_paused(not run.snapshot()["paused"])
    pause.connect("clicked",toggle_pause)
    cancel.connect("clicked",lambda _:state["run"].request_cancel() if state["run"] else None)

    result_page=page("result")
    result_body=box(12)
    result_page.append(result_body)

    def reveal(path):
        try:
            Gio.AppInfo.launch_default_for_uri(Path(path).absolute().as_uri(),None)
        except (OSError,GLib.Error) as error:
            config_error.set_text(str(error))

    def render_conflict(conflict):
        if conflict==state["shown_conflict"]:
            return
        state["shown_conflict"]=conflict
        clear(conflict_box)
        conflict_box.set_visible(conflict is not None)
        if compact:
            size=suite_layout.CONTEXT_DETAILS_SIZE if conflict else suite_layout.CONTEXT_PROGRESS_SIZE
            suite_layout.size_window(win,Gdk,size)
        if not conflict:
            return
        conflict_box.add_css_class("sc-card")
        desktop.notify(app,Gio,desktop_name,"attention","A file conflict needs a decision.","attention")
        conflict_box.append(text("File conflict","title-3"))
        conflict_box.append(text("These files have identical SHA-256 contents." if conflict["identical"] else
                                 "An existing destination entry has the same name.",dim=True))
        def date(ns):
            try:
                return datetime.datetime.fromtimestamp(ns/1e9).strftime("%d %b %Y, %H:%M:%S")
            except (OSError,ValueError,OverflowError):
                return "Unavailable"
        grid=Gtk.Grid(column_spacing=12,row_spacing=7,column_homogeneous=True)
        for col,(caption,path,size,mtime) in enumerate((
            ("Incoming",conflict["source"],conflict["incoming_size"],conflict["incoming_mtime"]),
            ("Existing",conflict["destination"],conflict["existing_size"],conflict["existing_mtime"]))):
            panel=box(5)
            panel.append(text(caption,"heading"))
            path_label=text(path)
            path_label.set_selectable(True)
            panel.append(path_label)
            panel.append(text(size_text(size)+" • "+date(mtime),dim=True))
            grid.attach(panel,col,0,1,1)
        conflict_box.append(grid)
        if conflict["existing_type"]!="file":
            conflict_box.append(text("Existing entry is not a regular file; it will not be followed or replaced."))
        actions=row()
        def choose(choice,apply):
            actions.set_sensitive(False)
            state["run"].choose(choice,apply)
        actions.append(button("Keep both",lambda _:choose("keep_all",False)))
        actions.append(button("Keep All",lambda _:choose("keep_all",True),True))
        actions.append(button("Skip",lambda _:choose("skip",False)))
        actions.append(button("Skip All",lambda _:choose("skip",True)))
        conflict_box.append(actions)

    def show_result(data):
        clear(result_body)
        status_text,ok=result_status(data,state["run"].move)
        banner=text(status_text,"title-3" if compact else "title-1")
        banner.set_xalign(.5)
        banner.add_css_class("sc-success" if ok else "sc-warning")
        result_body.append(banner)
        report=result_body
        if compact:
            result_body.append(text(
                f'{data["done"]-data["skipped"]:,} files transferred • {size_text(data["copied"])} • {duration_text(data["elapsed"])}'))
            details=Gtk.Expander(label="Transfer details",expanded=not ok)
            report=box(8)
            details.set_child(report)
            result_body.append(details)
            def resize_details(widget,_property):
                size=suite_layout.CONTEXT_DETAILS_SIZE if widget.get_expanded() else suite_layout.CONTEXT_PROGRESS_SIZE
                suite_layout.size_window(win,Gdk,size)
            details.connect("notify::expanded",resize_details)
        summary=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,min_children_per_line=1,max_children_per_line=2,column_spacing=18,row_spacing=3)
        summary.add_css_class("sc-card")
        rows=[("Transferred",size_text(data["copied"])),
                            ("Verified",size_text(data["verified"]) if state["run"].verify else "Disabled"),
                            ("Files copied",str(data["done"]-data["skipped"])),
                            ("Conflicts renamed",str(data["renamed"])),
                            ("Files skipped",str(data["skipped"])),
                            ("Unsupported entries excluded",str(data["excluded"])),
                            ("Unsupported Unix permissions",str(data["unsupported_permissions"])),
                            ("Other metadata warnings",str(data["metadata_warnings"]-data["unsupported_permissions"])),
                            ("Transfer errors",str(data["errors"])),
                            ("Other warnings",str(data["warnings"]-data["unsupported_permissions"])),
                            ("Elapsed",duration_text(data["elapsed"]))]
        if state["run"].move:
            rows[2]=("Files transferred",str(data["done"]-data["skipped"]))
            rows[3:3]=[("Moved",size_text(data["moved"])),("Original files removed",str(data["moved_files"])),
                        ("Empty source folders removed",str(data["removed_dirs"])),("Source folders retained",str(data["retained_dirs"]))]
        if sorter:
            rows.insert(3,("Unmatched files retained",str(data.get("unmatched",0))))
        for name,value in rows:
            line=row()
            label=text(name,dim=True)
            label.set_hexpand(True)
            line.append(label)
            line.append(text(value,"heading"))
            summary.append(line)
        report.append(summary)
        if data["unsupported_permissions"]:
            report.append(text(
                f'{data["unsupported_permissions"]:,} file(s): destination does not support setting Unix permissions. '
                "File contents are unaffected by this metadata limitation. Details are retained in the log.",dim=True))
        if data["metadata_warnings"]>data["unsupported_permissions"]:
            report.append(text("Other permissions or timestamps could not be preserved. See the transfer log for the affected files.",dim=True))
        if data["reason"]:
            reason=text(transfer.readable(data["reason"]))
            reason.set_selectable(True)
            report.append(reason)
        log_label=text("Transfer log: "+str(state["run"].log),dim=True)
        log_label.set_selectable(True)
        report.append(log_label)
        clear(page_actions["result"])
        actions=row()
        actions.append(button("Open destination",lambda _:reveal(state["run"].destination)))
        logs=button("Open log folder",lambda _:reveal(state["run"].log.parent))
        if compact:
            logs.set_halign(Gtk.Align.START)
            report.append(logs)
            actions.append(button("Close",lambda _:win.close(),True))
        else:
            actions.append(logs)
            actions.append(button("New sort" if sorter else "New transfer",lambda _:show_page("config"),True))
        page_actions["result"].append(actions)
        show_page("result",suite_layout.CONTEXT_PROGRESS_SIZE if ok else suite_layout.CONTEXT_DETAILS_SIZE)

    def tick():
        run=state["run"]
        data=run.snapshot()
        state["result"]=data
        phase="Moving" if run.move and data["phase"]=="Copying" else data["phase"]
        status.set_text("Cancelling…" if data["cancelled"] and not run.finished.is_set() else
                        "Paused" if data["paused"] else "Waiting for conflict decision" if data["conflict"] else phase)
        scanning=data["phase"]=="Scanning"
        copied=data["copied"]+data["inflight"]
        totals.set_text("Found "+size_text(data["total"]) if scanning else
                        f'{size_text(copied)} of {size_text(data["total"])} transferred')
        if scanning:
            bar.pulse()
            bar.set_text("Scanning sources…")
        else:
            fraction=(data["processed"]/data["total"] if data["total"] else
                      data["done"]/data["files"] if data["files"] else 0.)
            bar.set_fraction(min(1.,max(0.,fraction)))
            bar.set_text(f"{fraction*100:.1f}% processed"+(" (includes skipped)" if data["skipped"] else ""))
        values["rate"].set_text(size_text(data["rate"])+"/s")
        values["eta"].set_text("Paused" if data["paused"] else "Awaiting choice" if data["conflict"] else duration_text(data["eta"]))
        values["files"].set_text(f'{data["done"]:,} / {data["files"]:,}' if not scanning else f'{data["scanned"]:,} found')
        values["renamed"].set_text(str(data["renamed"]))
        values["verified"].set_text(size_text(data["verified"]+data["verify_inflight"]) if run.verify else "Off")
        values["skipped"].set_text(str(data["skipped"]))
        moved_panel.get_parent().set_visible(run.move)
        values["workers"].set_text(f'{data["active_workers"]} / {data["workers"]}')
        values["moved"].set_text(f'{data["moved_files"]:,} files')
        if compact:
            files=f'{data["scanned"]:,} files found' if scanning else f'{values["files"].get_text()} files'
            compact_metrics.set_text(f'{files} • {values["rate"].get_text()} • {values["eta"].get_text()}')
        current.set_text("Current: "+data["current"] if data["current"] else "")
        note.set_text("Stopping after the current safe cleanup…" if data["cancelled"] and not run.finished.is_set() else
                      "Move verifies each destination file before removing its original." if run.move else
                      "Verification rereads the destination file before publication." if run.verify else
                      "Checksum verification is disabled for this job.")
        note.set_visible(not compact or (data["cancelled"] and not run.finished.is_set()))
        pause.set_label("Resume" if data["paused"] else "Pause")
        pause.set_sensitive(not data["conflict"] and not data["cancelled"])
        cancel.set_sensitive(not data["cancelled"])
        render_conflict(data["conflict"])
        if run.finished.is_set():
            run.thread.join()
            state["timer"]=None
            status_text,_=result_status(data,state["run"].move)
            desktop.notify(app,Gio,desktop_name,desktop.classify(status_text),status_text)
            prefs_button.set_sensitive(True)
            if state["close_after"]:
                GLib.idle_add(lambda:(win.close(),False)[1])
            else:
                show_result(data)
            return False
        return True

    def begin(_):
        if state["dialog"] is not None:
            return
        if sorter:
            begin_preview()
        else:
            confirm_transfer(operation.get_selected()==1)

    def confirm_transfer(moving,job=None):
        if state["dialog"] is not None:
            return
        if moving:
            dialog=Gtk.MessageDialog(transient_for=win,modal=True,message_type=Gtk.MessageType.QUESTION,
                                     buttons=Gtk.ButtonsType.NONE,text="Move selected files?")
            dialog.set_property("secondary-text","Verified originals will be removed after successful destination writes. Skipped and failed files remain at the source. Do not edit the selected files during transfer. Ownership, ACLs, extended attributes and hardlink relationships are not preserved. Permissions or timestamps unsupported by the destination may be lost and will be logged as warnings.")
            dialog.add_button("Cancel",Gtk.ResponseType.CANCEL)
            dialog.add_button("Start move",Gtk.ResponseType.ACCEPT)
            if job and job.get("context"):
                dialog.set_property("secondary-text",
                    "SHA-256 verification is required before removing originals. Skipped and failed files remain at the source.")
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
            state["dialog"]=dialog
            def response(obj,answer):
                state["dialog"]=None
                obj.destroy()
                if answer==Gtk.ResponseType.ACCEPT:
                    launch_transfer(True,job)
                elif job and job.get("context"):
                    win.close()
            dialog.connect("response",response)
            dialog.present()
        else:
            launch_transfer(False,job)

    def current_settings(moving):
        selected={"policy":policies[policy.get_selected()],"verify":copy_verify[0] if moving else verify.get_active(),
                  "skip_identical":duplicates.get_active(),"destination":destination.get_text(),"workers":workers.get_value_as_int()}
        if sorter:
            selected.update(profile=get_profile().name,recursive=recursive.get_active())
        return selected

    def job_inputs(moving):
        raw_target=destination.get_text().strip()
        target=Path(raw_target).expanduser().resolve(strict=True)
        if not raw_target or not target.is_dir() or target==Path("/"):
            raise ValueError("Choose a specific existing destination folder.")
        paths=[str(Path(p).expanduser().absolute()) for p in sources]
        if context:
            for record in context["sources"]:
                if record[0] in paths:
                    desktop_context.checked(record)
            record=context.get("destination")
            if record and raw_target==record[0]:
                desktop_context.checked(record,True)
        selected=current_settings(moving)
        selected["destination"]=str(target)
        return paths,target,selected

    def launch_transfer(moving,job=None):
        if state["run"] is not None and not state["run"].finished.is_set():
            return
        config_error.set_text("")
        try:
            planner=None
            direct=bool(job and job.get("context"))
            if direct:
                paths,target,selected=job["inputs"]
                records=job["source_records"]
                target_record=job["destination"]
                def planner(paths,target,checkpoint,on_scan,move=False):
                    # Check the exact Files selection on the worker before
                    # and after the scan, before the transfer can publish.
                    for record in records:
                        checkpoint()
                        desktop_context.checked(record)
                    desktop_context.checked(target_record,True)
                    if sorter:
                        plan=sorter.rules.sort_plan(job["profile"],selected["recursive"],
                                                    paths,target,checkpoint,on_scan,move)
                    else:
                        plan=transfer.build_plan(paths,target,checkpoint,on_scan,move)
                    for record in records:
                        checkpoint()
                        desktop_context.checked(record)
                    desktop_context.checked(target_record,True)
                    return plan
                log=transfer.log_path(paths,target,kind="sort" if sorter else "copy")
            elif sorter:
                if job is None or job.get("plan") is None:
                    raise ValueError("Generate a sorting preview first.")
                paths,target,selected=job["inputs"]
                planner=sorter.rules.checked_planner(job["profile"],job["recursive"],job["plan"],job["destination_identity"])
                log=transfer.log_path(paths,target,kind="sort")
            else:
                paths,target,selected=job_inputs(moving)
                log=transfer.log_path(paths,target)
            try:
                # Avoid modifying a selected source settings file or a
                # settings directory contained in a source tree.
                settings_file=config_path.resolve()
                if not direct and not any(settings_file==p or p in settings_file.parents for p in
                           (Path(raw).resolve() for raw in paths)):
                    save_settings(selected,config_path)
            except (OSError,ValueError) as error:
                print(app_name+" settings not saved: "+str(error),file=sys.stderr)
            run=transfer.Transfer(paths,target,log,selected["policy"],selected["verify"],selected["skip_identical"],move=moving,planner=planner,workers=selected["workers"])
            state.update(run=run,shown_conflict=None,result=None,close_after=False)
            clear(conflict_box)
            conflict_box.set_visible(False)
            bar.set_visible(True)
            control_row.set_visible(True)
            show_page("progress",suite_layout.CONTEXT_PROGRESS_SIZE)
            run.start()
            prefs_button.set_sensitive(False)
            state["timer"]=GLib.timeout_add(250,tick)
        except (OSError,ValueError,RuntimeError) as error:
            if job and job.get("context"):
                profile_error(error)
            else:
                show_page("config")
                config_error.set_text(transfer.readable(error))

    def begin_preview():
        if state["preview_timer"] is not None:
            return
        config_error.set_text("")
        try:
            moving=operation.get_selected()==1
            inputs=job_inputs(moving)
            paths,target,selected=inputs
            job={"inputs":inputs,"profile":get_profile(),"recursive":recursive.get_active(),
                 "moving":moving,"cancel":threading.Event(),"done":threading.Event(),
                 "scanned":0,"bytes":0,"plan":None,"error":None,
                 "destination_identity":transfer.identity(target.stat())}
        except (OSError,ValueError,RuntimeError) as error:
            config_error.set_text(transfer.readable(error))
            return
        state["preview"]=job
        clear(preview_list)
        preview_heading.set_text("Sorting preview")
        preview_summary.set_text("Scanning files…")
        preview_back.set_label("Cancel scan")
        preview_back.set_sensitive(True)
        preview_apply.set_sensitive(False)
        show_page("preview")

        def checkpoint():
            if job["cancel"].is_set():
                raise transfer.Cancelled()

        def on_scan(n,b):
            job.update(scanned=n,bytes=b)

        def work():
            try:
                job["plan"]=sorter.rules.sort_plan(job["profile"],job["recursive"],paths,target,
                                                  checkpoint,on_scan,moving)
            except transfer.Cancelled:
                pass
            except Exception as error:
                job["error"]=str(error)
            finally:
                job["done"].set()

        def update_preview():
            if not job["done"].is_set():
                preview_summary.set_text(f'Scanning… {job["scanned"]:,} files • {size_text(job["bytes"])}')
                return True
            state["preview_timer"]=None
            preview_back.set_label("Back to setup")
            if job["cancel"].is_set():
                state["preview"]=None
                show_page("config")
                return False
            if job["error"]:
                preview_summary.set_text("Preview failed: "+transfer.readable(job["error"]))
                return False
            plan=job["plan"]
            preview_summary.set_text(f'{len(plan.files):,} matching files • {size_text(plan.total)} • '
                                     f'{plan.unmatched:,} unmatched files retained • {len(plan.excluded):,} unsupported entries excluded')
            preview_list.append(text("Proposed destinations (before conflict renaming). No files have been changed.",dim=True))
            for item in plan.files[:200]:
                line=box(2)
                line.append(text(transfer.readable(item.source),"heading"))
                line.append(text("→ "+transfer.readable(target.joinpath(*item.parts))+" • "+size_text(item.size),dim=True))
                preview_list.append(line)
                preview_list.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            if len(plan.files)>200:
                preview_list.append(text(f"Showing first 200 of {len(plan.files):,} matching files.",dim=True))
            if not plan.files:
                preview_list.append(text("No files match the selected rules. Adjust the profile or sources.",dim=True))
            preview_apply.set_label("Move sorted files" if moving else "Copy sorted files")
            preview_apply.set_sensitive(bool(plan.files))
            return False
        threading.Thread(target=work,name="lwt-sort-preview",daemon=True).start()
        state["preview_timer"]=GLib.timeout_add(150,update_preview)

    if sorter:
        def back_preview(_):
            job=state["preview"]
            if state["preview_timer"] is not None:
                job["cancel"].set()
                preview_back.set_sensitive(False)
                preview_summary.set_text("Cancelling scan…")
            else:
                state["preview"]=None
                show_page("config")
        def apply_preview(_):
            job=state["preview"]
            if job and job["done"].is_set() and job["plan"] is not None and job["plan"].files:
                confirm_transfer(job["moving"],job)
        preview_back.connect("clicked",back_preview)
        preview_apply.connect("clicked",apply_preview)

    start.connect("clicked",begin)

    def close_requested(_):
        if state["preview_timer"] is not None:
            state["preview"]["cancel"].set()
            GLib.source_remove(state["preview_timer"])
            state["preview_timer"]=None
        run=state["run"]
        if run is None or run.finished.is_set():
            if state["chooser"] is not None:
                state["chooser"].destroy()
            if state["dialog"] is not None:
                state["dialog"].destroy()
            return False
        if state["close_after"]:
            return True
        if state["dialog"] is not None:
            state["dialog"].present()
            return True
        dialog=Gtk.MessageDialog(transient_for=win,modal=True,message_type=Gtk.MessageType.QUESTION,
                                 buttons=Gtk.ButtonsType.NONE,text="Cancel transfer and close?")
        dialog.set_property("secondary-text","Completed destination files will remain. Unmoved originals are retained. The current temporary file will be cleaned up before closing.")
        dialog.add_button("Keep open",Gtk.ResponseType.CANCEL)
        dialog.add_button("Cancel and close",Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        state["dialog"]=dialog
        def response(obj,answer):
            state["dialog"]=None
            obj.destroy()
            if answer==Gtk.ResponseType.ACCEPT:
                state["close_after"]=True
                run.request_cancel()
                if run.finished.is_set():
                    win.close()
        dialog.connect("response",response)
        dialog.present()
        return True
    win.connect("close-request",close_requested)
    show_page("config")
    if context:
        initial,target=desktop_context.validate(context)
        destination.set_text(target)
        if context["mode"] in ("move","move-sort"):
            operation.set_selected(1)
    if initial:
        add_paths(initial)
    else:
        refresh_sources()
    controls={"state":state,"add_paths":add_paths,"destination":destination,"policy":policy,
                "verify":verify,"operation":operation,"duplicates":duplicates,"start":start,"stack":stack,"cancel":cancel,
                "workers":workers,"pause":pause,"totals":totals,"bar":bar,"values":values,"page_actions":page_actions}
    if sorter:
        controls.update(preview_apply=preview_apply,preview_back=preview_back,recursive=recursive,profile=get_profile)
    def profile_error(error):
        status.set_text("Could not start job")
        totals.set_text(transfer.readable(error))
        bar.set_visible(False)
        control_row.set_visible(False)
        close=button("Close",lambda _:win.close(),True)
        close.set_halign(Gtk.Align.END)
        page_actions["progress"].append(close)
        show_page("progress",suite_layout.CONTEXT_PROGRESS_SIZE)

    def run_context_profile(raw):
        try:
            available=[sorter.rules.DEFAULT,*sorter.rules.load_profiles()] if sorter else None
            selected=desktop.validated_context_profile(context_fields(available),raw)
            paths,_target=desktop_context.validate(context)
            if not paths:
                raise ValueError("Select source files or folders in Files.")
            moving=context["mode"] in ("move","move-sort")
            profile=None
            if sorter:
                profile=next((p for p in available if p.name==selected["profile"]),None)
                if profile is None:
                    raise ValueError("Choose an available sorting profile in Settings.")
            target=desktop_context.destination_for_job(context,selected,paths)
        except (OSError,ValueError,TypeError) as error:
            profile_error(error)
            return

        def start_at(path):
            try:
                records=context["sources"]
                for record in records:
                    desktop_context.checked(record)
                dest=context.get("destination") or desktop_context.snapshot(path,True)
                target=Path(desktop_context.checked(dest,True))
                job={"context":True,"inputs":(paths,target,selected),"profile":profile,
                     "source_records":records,"destination":dest}
                confirm_transfer(moving,job)
            except (OSError,ValueError) as error:
                profile_error(error)

        def pick_or_start():
            if target:
                start_at(target)
            else:
                chooser("Select destination",Gtk.FileChooserAction.SELECT_FOLDER,False,
                        lambda paths:start_at(paths[0]) if paths else profile_error(
                            "Choose a destination on a mounted filesystem."),win.close)
            return False

        status.set_text("Ready to move" if target and moving else
                        "Preparing files…" if target else "Choose destination")
        totals.set_text(f"{len(paths)} selected source(s)")
        bar.set_visible(False)
        control_row.set_visible(False)
        show_page("progress",suite_layout.CONTEXT_PROGRESS_SIZE)
        if target and not moving:
            start_at(target)
        else:
            GLib.idle_add(pick_or_start)

    default_context=dict(current_settings(operation.get_selected()==1),destination="")
    profile=desktop_context.job_profile(desktop_name,context,default_context)
    if profile is not None:
        run_context_profile(profile)
    elif (context and not sorter and context.get("quick") and context["mode"]=="copy"
            and target and preferences_allow_quick(settings)
            and not desktop_context.profile_path(desktop_name).exists()):
        begin(None)
    return win,controls


def preferences_allow_quick(settings):
    return (desktop.preferences(desktop.COPY)["quick_start"] and settings["verify"]
            and settings["policy"]=="keep_all" and not settings["skip_identical"])


def main(sorter=None):
    def window(app, Gtk, GLib, Gio, Gdk, Pango, root, request):
        return create_window(app,Gtk,GLib,Gio,Gdk,Pango,root=root,sorter=sorter,context=request)
    return desktop.run_standalone(sorter.APP_ID if sorter else APP_ID,
                                  desktop.SORT if sorter else desktop.COPY,window,ROOT)


if __name__=="__main__":
    sys.exit(main())
