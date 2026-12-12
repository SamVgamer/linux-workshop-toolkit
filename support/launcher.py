"""Native GTK4 launcher for the existing Workshop Toolkit commands."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import integrated_views as views
import workflow_view as workflow_ui
import suite_layout
import desktop_settings as desktop

ROOT = Path(__file__).resolve().parent.parent
APP_ID = "io.github.samvgamer.WorkshopToolkit"
ICONS = {
    "Overview": "view-grid-symbolic",
    "Hardware & Diagnostics": "computer-symbolic",
    "Hardware Testing": "emblem-ok-symbolic",
    "Stress Testing": "utilities-system-monitor-symbolic",
    "Benchmarks": "speedometer-symbolic",
    "Data Recovery & File Management": "drive-harddisk-symbolic",
    "Toolkit Management": "preferences-system-symbolic",
}
GUIDED = frozenset(("DriveHealth","DriveTest","MemoryTest","AudioTest","GPUStressTest",
                    "GPUBenchmark","StorageBenchmark","MemoryBenchmark","Rescue","Recover",
                    "Sort","Mount","Unmount","Clone","DataTransfer","Verify",
                    "MemoryInfo","ToolsUpdate","ToolsRepair"))
TOOL_ICONS = {
    "BatteryHealth": "battery-symbolic", "DriveHealth": "drive-harddisk-symbolic",
    "SystemInfo": "computer-symbolic", "MemoryInfo": "computer-symbolic",
    "DisplayInfo": "video-display-symbolic", "USBInfo": "drive-removable-media-symbolic",
    "SensorInfo": "utilities-system-monitor-symbolic", "KeyboardTest": "input-keyboard-symbolic",
    "ScreenTest": "video-display-symbolic", "AudioTest": "audio-speakers-symbolic",
    "Rescue": "drive-harddisk-symbolic", "Recover": "folder-saved-search-symbolic",
    "Sort": "folder-symbolic", "Mount": "drive-harddisk-symbolic",
    "Unmount": "media-eject-symbolic", "Clone": "edit-copy-symbolic",
    "DataTransfer": "folder-symbolic", "Verify": "emblem-ok-symbolic",
    "ToolsUpdate": "software-update-available-symbolic",
    "ToolsRepair": "preferences-system-symbolic", "ToolsVersion": "help-about-symbolic",
}



@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    category: str
    path: Path


def catalogue(root=ROOT):
    result = subprocess.run(["/usr/bin/bash", str(root/"tools"/"Tools"), "--catalog"],
                            capture_output=True, timeout=15, check=True)
    fields = result.stdout.decode("utf-8").split("\0")
    if fields[-1] != "" or (len(fields)-1)%5:
        raise ValueError("Invalid toolkit catalogue.")
    tools = []
    seen = set()
    for i in range(0, len(fields)-1, 5):
        name, label, desc, category, path = fields[i:i+5]
        expected = root/"tools"/name
        if (not re.fullmatch(r"[A-Z][A-Za-z0-9]*", name) or name in seen or
                name=="Tools" or Path(path)!=expected or not expected.is_file() or not desc):
            raise ValueError("Invalid toolkit command entry.")
        seen.add(name)
        tools.append(Tool(name,label,desc,category,expected))
    return tools


def categories(tools):
    return tuple(dict.fromkeys(t.category for t in tools))


def filtered(tools, category, query):
    words = query.casefold().split()
    if words:
        return [t for t in tools if all(w in
                (t.name+" "+t.label+" "+t.description+" "+t.category).casefold() for w in words)]
    if category == "Overview":
        return []
    return [t for t in tools if t.category==category]


def command(tool):
    # No shell interpolation: only the selected installed toolkit script.
    return ["/usr/bin/bash",str(tool.path)]


def version(root=ROOT):
    return (root/"VERSION").read_text().strip()


def check_update(root=ROOT):
    """The existing updater owns its interval and lock. EOF prevents installation."""
    try:
        result=subprocess.run(["/usr/bin/bash",str(root/"tools"/"ToolsUpdate"),"--auto-check"],
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,text=True,timeout=35)
        match=re.search(r"(?m)^Available: ([0-9]+\.[0-9]+\.[0-9]+(?:-alpha|-beta)?)$",result.stdout)
        if match:
            return "Update available: "+match.group(1)
        if result.returncode or "unavailable" in result.stdout.lower():
            return "Automatic update check unavailable"
    except (OSError,subprocess.SubprocessError):
        return "Automatic update check unavailable"
    return "Toolkit ready"


def load_gui():
    import gi
    gi.require_version("Gtk","4.0")
    gi.require_version("Vte","3.91")
    from gi.repository import Gtk,Vte,GLib,Gio,Gdk
    if not Gtk.init_check():
        raise RuntimeError("GTK display unavailable.")
    return Gtk,Vte,GLib,Gio,Gdk


def spawn_terminal(terminal,Vte,GLib,argv,callback):
    # The GI signature varies by binding version: older introspection exposes
    # child_setup_data even when no child setup function is supplied.
    args=(Vte.PtyFlags.DEFAULT,str(Path.home()),argv,None,
          GLib.SpawnFlags(0),None)
    tail=(10000,None,callback,None)
    try:
        terminal.spawn_async(*args,*tail)
    except TypeError:
        terminal.spawn_async(*args,None,*tail)


def create_window(app,gui,tools,root=ROOT,skip_check=False):
    Gtk,Vte,GLib,Gio,Gdk=gui
    installed_version=version(root)
    state={"category":"Overview","active":False,"tool":None,"checking":False,
           "restart":False,"returncode":None,"spawn_error":None,"native_page":None,
           "recent":[],"last_query":None,"close_after":False,"close_dialog":None,
           "spawn_ready":False,"cancel_pending":False,"after_setup":None}
    window=Gtk.ApplicationWindow(application=app)
    window.set_title("Linux Workshop Toolkit")
    suite_layout.size_window(window,Gdk,(1280,900))
    theme=Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    theme.add_search_path(str(root/"assets"))
    window.set_icon_name(APP_ID)
    def icon(name):
        for candidate in (name,"applications-utilities-symbolic","system-run-symbolic","folder-symbolic"):
            if theme.has_icon(candidate):
                return Gtk.Image.new_from_icon_name(candidate)
        return Gtk.Image()
    css=Gtk.CssProvider()
    css.load_from_data(b"""
        .lwt-sidebar { background-color: alpha(@theme_fg_color, 0.045); }
        .lwt-card { padding: 10px; border-radius: 10px; }
        .lwt-card label { padding: 0; }
        .lwt-footer { padding: 9px 14px; }
        .lwt-subtle { opacity: 0.70; }
        .lwt-choice-list { border: 1px solid alpha(currentColor,0.18); border-radius: 10px; }
        .lwt-choice-list row { border-radius: 7px; margin: 3px; }
        .lwt-choice-list row:not(:last-child) { border-bottom: 1px solid alpha(currentColor,0.10); }
        .lwt-metric { padding: 10px 12px; border: 1px solid alpha(currentColor,0.15); border-radius: 10px; }
        .lwt-table-row { padding: 4px 2px; }
        .lwt-result-good { background: #1672bd; color: white; padding: 12px; border-radius: 10px; }
        .lwt-result-warning { background: #e4b526; color: #191919; padding: 12px; border-radius: 10px; }
        .lwt-result-bad { background: #c92b35; color: white; padding: 12px; border-radius: 10px; }
    """)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    header=Gtk.HeaderBar()
    titlebox=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
    title=Gtk.Label(label="Linux Workshop Toolkit")
    title.add_css_class("heading")
    subtitle=Gtk.Label(label=installed_version)
    subtitle.add_css_class("dim-label")
    subtitle.add_css_class("caption")
    titlebox.append(title)
    titlebox.append(subtitle)
    header.set_title_widget(titlebox)
    window.set_titlebar(header)
    header.pack_end(desktop.settings_button(Gtk,window,desktop.WORKSHOP))

    outer=Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    stack=Gtk.Stack(vexpand=True,hexpand=True,hhomogeneous=False,vhomogeneous=False)
    browser=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0)
    searchbar=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
    for setter in (searchbar.set_margin_top,searchbar.set_margin_bottom,
                   searchbar.set_margin_start,searchbar.set_margin_end):
        setter(12)
    search=Gtk.SearchEntry(hexpand=True)
    search.set_property("placeholder-text","Search utilities…")
    searchbar.append(search)
    browser.append(searchbar)
    browser.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    navigation=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,vexpand=True)
    sidebar_scroll=Gtk.ScrolledWindow()
    sidebar_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    sidebar_scroll.set_size_request(246,-1)
    sidebar_scroll.add_css_class("lwt-sidebar")
    sidebar=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
    sidebar.add_css_class("navigation-sidebar")
    sidebar.set_margin_top(10)
    sidebar.set_margin_bottom(10)
    rows={}
    for category in ("Overview",*categories(tools)):
        row=Gtk.ListBoxRow()
        row.category=category
        box=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=9)
        for setter in (box.set_margin_top,box.set_margin_bottom,
                       box.set_margin_start,box.set_margin_end):
            setter(9)
        box.append(icon(ICONS.get(category,"applications-utilities-symbolic")))
        label=Gtk.Label(label=category,xalign=0,wrap=True,hexpand=True)
        box.append(label)
        if category!="Overview":
            count=Gtk.Label(label=str(sum(t.category==category for t in tools)))
            count.add_css_class("dim-label")
            box.append(count)
        row.set_child(box)
        sidebar.append(row)
        rows[category]=row
    sidebar_scroll.set_child(sidebar)
    navigation.append(sidebar_scroll)
    navigation.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

    scroll=Gtk.ScrolledWindow(vexpand=True,hexpand=True)
    scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    body=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=14)
    for setter in (body.set_margin_top,body.set_margin_bottom,body.set_margin_start,body.set_margin_end):
        setter(22)
    heading=Gtk.Label(xalign=0,wrap=True)
    heading.add_css_class("title-1")
    description=Gtk.Label(xalign=0,wrap=True)
    description.add_css_class("dim-label")
    body.append(heading)
    body.append(description)
    flow=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,
                     column_spacing=12,row_spacing=12,min_children_per_line=1,max_children_per_line=2)
    flow.set_valign(Gtk.Align.START)
    overview_details=views.label(Gtk,"",dim=True)
    overview_details.set_visible(False)
    body.append(overview_details)
    body.append(flow)
    recent_title=views.label(Gtk,"Recently opened this session","title-3")
    recent_flow=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,
                            column_spacing=12,row_spacing=12,min_children_per_line=1,max_children_per_line=2)
    recent_title.set_visible(False)
    recent_flow.set_visible(False)
    body.append(recent_title)
    body.append(recent_flow)
    scroll.set_child(body)
    stack.add_named(scroll,"browse")
    navigation.append(stack)
    browser.append(navigation)
    outer.append(browser)
    native=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
    native_header=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    for setter in (native_header.set_margin_top,native_header.set_margin_bottom,
                   native_header.set_margin_start,native_header.set_margin_end):
        setter(10)
    native_back=Gtk.Button(label="Back")
    native_header.append(native_back)
    native_title=views.label(Gtk,"","title-2")
    native_title.set_hexpand(True)
    native_header.append(native_title)
    native.append(native_header)
    native.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
    native_host=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,vexpand=True)
    native.append(native_host)
    stack.add_named(native,"native")

    console=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12)
    for setter in (console.set_margin_top,console.set_margin_bottom,
                   console.set_margin_start,console.set_margin_end):
        setter(14)
    console_heading=Gtk.Label(xalign=0,wrap=True)
    console_heading.add_css_class("title-1")
    console.append(console_heading)
    console_help=Gtk.Label(label="Follow the steps below. Administrator authentication appears only when required.",xalign=0,wrap=True)
    console_help.add_css_class("dim-label")
    console.append(console_help)
    terminal=Vte.Terminal(hexpand=True,vexpand=False)
    terminal.set_scrollback_lines(10000)
    terminal.set_size(60,10)
    terminal.set_allow_hyperlink(False)
    terminal.set_input_enabled(False)
    workflow_scroll=Gtk.ScrolledWindow(vexpand=True,hexpand=True)
    workflow_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    workflow_box=views.vertical(Gtk,12)
    workflow_box.set_margin_end(14)
    workflow_box.set_margin_bottom(10)
    workflow_scroll.set_child(workflow_box)
    console.append(workflow_scroll)
    workflow_actions=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=10)
    workflow_actions.set_visible(False)
    workflow_actions.set_halign(Gtk.Align.END)
    console.append(workflow_actions)
    terminal_scroll=Gtk.ScrolledWindow(hexpand=True)
    terminal_scroll.set_min_content_height(180)
    terminal_scroll.set_child(terminal)
    terminal_expander=Gtk.Expander(label="Advanced: command output")
    terminal_expander.set_child(terminal_scroll)
    terminal_expander.set_vexpand(False)
    terminal_scroll.set_vexpand(False)
    console.append(terminal_expander)
    controls=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    back=Gtk.Button(label="Back to tools")
    controls.append(back)
    interrupt=Gtk.Button(label="Cancel operation")
    controls.append(interrupt)
    console_status=Gtk.Label(xalign=1,hexpand=True,wrap=True)
    controls.append(console_status)
    console.append(controls)
    stack.add_named(console,"console")

    outer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
    footer=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    footer.add_css_class("lwt-footer")
    status=Gtk.Label(label="Toolkit ready",xalign=0,hexpand=True,wrap=True)
    status.add_css_class("dim-label")
    footer.append(status)
    logs=Gtk.Button(label="Open logs")
    update=Gtk.Button(label="Check for updates")
    channel_names=("Stable","Beta","Development")
    channel_keys=("stable","beta","development")
    installed_channel=2 if installed_version.endswith("-alpha") else 1 if installed_version.endswith("-beta") else 0
    channel=Gtk.DropDown.new_from_strings(channel_names)
    channel.set_selected(installed_channel)
    channel.set_tooltip_text("Select a release channel, then Check for updates. Installation requires confirmation.")
    footer.append(logs)
    footer.append(channel)
    footer.append(update)
    outer.append(footer)
    window.set_child(outer)

    def notify(message):
        status.set_text(message)

    workflow=workflow_ui.Workflow(Gtk,GLib,window,workflow_box,terminal_expander,notify,workflow_actions,workflow_scroll)

    def send(event, message, key="result"):
        desktop.notify(app,Gio,desktop.WORKSHOP,event,message,key)

    def native_status(message):
        notify(message)
        send(desktop.classify(message),message)

    def pending_setup():
        return (state["active"] and not state["close_after"] and
                state["after_setup"] is None and workflow.session is not None and
                not workflow.session.cancelled and workflow.session.pending is not None and
                workflow.mode=="prompt")

    def sync_setup_state():
        if not state["active"] or stack.get_visible_child_name()!="console":
            return
        setup=pending_setup()
        sidebar.set_sensitive(setup)
        search.set_sensitive(setup)
        back.set_sensitive(setup)
        if setup:
            pending=workflow.session.pending
            if state.get("notified_prompt") is not pending:
                state["notified_prompt"]=pending
                send("attention",state["tool"].label+" needs input.","attention")
            console_status.set_text("Configuring")
            notify(state["tool"].label+" — configuring")
        elif state["after_setup"] is not None or (workflow.session and workflow.session.cancelled):
            console_status.set_text("Cancelling — waiting for safe exit")
        elif workflow.mode=="progress":
            console_status.set_text("Running")
        elif workflow.mode=="report":
            console_status.set_text("Finishing")
        else:
            console_status.set_text("Working…")

    workflow.on_state_change=sync_setup_state

    def leave_setup(action):
        if not pending_setup():
            return False
        state["after_setup"]=action
        sync_setup_state()
        cancel_command(None)
        return True

    def close_if_ready():
        if state["close_after"] and not state["active"]:
            window.close()
        return False

    def set_busy(busy):
        state["active"]=busy
        sidebar.set_sensitive(not busy)
        search.set_sensitive(not busy)
        native_back.set_sensitive(not busy)
        logs.set_sensitive(not busy)
        update.set_sensitive(not busy and not state["checking"] and not state["restart"])
        channel.set_sensitive(not busy and not state["checking"] and not state["restart"])
        if not busy and state["close_after"]:
            GLib.idle_add(close_if_ready)

    def clear_native():
        page=state["native_page"]
        if page is not None:
            page.close()
            native_host.remove(page.widget)
            state["native_page"]=None

    def restart_launcher():
        os.execv("/usr/bin/bash",["/usr/bin/bash",str(root/"tools"/"Tools"),"--gui","--no-update-check"])

    def finish(code,error=None):
        cancelled=state["cancel_pending"] or bool(workflow.session and workflow.session.cancelled)
        report_status=getattr(workflow,"report_status",None)
        event=("cancellation" if cancelled or code in (-2,130) else
               "failure" if error else desktop.classify(report_status) if report_status else
               "failure" if code else None)
        if event:
            send(event,state["tool"].label+" — "+(report_status or desktop.EVENTS[event]))
        if workflow.session is not None:
            workflow.complete(code)
        state["spawn_ready"]=False
        state["cancel_pending"]=False
        set_busy(False)
        state["returncode"]=code
        state["spawn_error"]=error
        terminal.set_input_enabled(False)
        interrupt.set_sensitive(False)
        back.set_sensitive(True)
        logs.set_sensitive(True)
        update.set_sensitive(not state["checking"])
        message=error or ("Command exited normally" if code==0 else f"Command exited with status {code}")
        # Exit 0 may also mean the user cancelled; it is not a diagnostic PASS.
        console_status.set_text(message)
        try:
            state["restart"]=version(root)!=installed_version
        except OSError:
            state["restart"]=True
        if state["restart"]:
            back.set_label("Restart toolkit")
            update.set_sensitive(False)
            channel.set_sensitive(False)
            notify("Toolkit files changed — restart before launching another utility.")
        else:
            notify(message)
        action=state.pop("after_setup",None)
        state["after_setup"]=None
        if action is not None and not state["close_after"] and not state["restart"]:
            GLib.idle_add(lambda:(action(),False)[1])

    def child_exited(_terminal,status_code):
        if state["active"] and stack.get_visible_child_name()=="console":
            try:
                code=os.waitstatus_to_exitcode(status_code)
            except ValueError:
                code=status_code
            finish(code)

    terminal.connect("child-exited",child_exited)

    def launch(tool,force_console=False,extra=()):
        if state["active"]:
            leave_setup(lambda:launch(tool,force_console,extra))
            return
        if state["restart"] or state["close_after"]:
            return
        if state["checking"] and tool.name=="ToolsUpdate":
            notify("An automatic update check is running.")
            return
        if not tool.path.is_file():
            notify("Tool is missing. Use ToolsRepair or reinstall.")
            return
        try:
            if version(root)!=installed_version:
                state["restart"]=True
                restart_launcher()
                return
        except OSError:
            notify("Toolkit version file missing.")
            return
        clear_native()
        workflow.dispose()
        state["tool"]=tool
        recent=state["recent"]
        if tool.name in recent:
            recent.remove(tool.name)
        recent.insert(0,tool.name)
        del recent[6:]
        if tool.name in views.INTEGRATED and not force_console:
            native_title.set_text(tool.label)
            stack.set_visible_child_name("native")
            notify(tool.label)
            try:
                page=views.build_page(Gtk,GLib,tool.name,root,set_busy,native_status,
                                      lambda:launch(tool,True),window,Gdk,app,lambda:go_back(None))
                state["native_page"]=page
                native_host.append(page.widget)
            except (OSError,ValueError,RuntimeError,GLib.Error) as error:
                set_busy(False)
                stack.set_visible_child_name("browse")
                notify("Could not open integrated view: "+str(error))
            return
        state.update(tool=tool,returncode=None,spawn_error=None,spawn_ready=False,cancel_pending=False,notified_prompt=None)
        set_busy(True)
        terminal.reset(True,True)
        terminal.set_input_enabled(True)
        views.clear(workflow_box)
        terminal_expander.set_expanded(tool.name not in GUIDED)
        workflow_actions.set_visible(False)
        workflow_scroll.set_visible(tool.name in GUIDED)
        console_help.set_text("Follow the steps below. Administrator authentication appears only when required." if tool.name in GUIDED else "Use this console to interact with the command.")
        console_heading.set_text(tool.label)
        console_status.set_text("Starting "+tool.name+"…")
        back.set_sensitive(False)
        interrupt.set_sensitive(False)
        update.set_sensitive(False)
        logs.set_sensitive(False)
        stack.set_visible_child_name("console")
        notify(tool.label+(" — preparing" if tool.name in GUIDED else " — running"))
        def spawned(_term,pid,error,_data=None):
            if error is not None or pid<0:
                finish(1,"Could not start tool: "+str(error))
            elif state["active"]:
                state["spawn_ready"]=True
                if tool.name in GUIDED:
                    sync_setup_state()
                else:
                    console_status.set_text("Running")
                interrupt.set_sensitive(True)
                if state["cancel_pending"]:
                    state["cancel_pending"]=False
                    cancel_command(None)
                    return
                if terminal_expander.get_expanded():
                    terminal.grab_focus()
        try:
            argv=command(tool)+list(extra)
            if tool.name in GUIDED:
                session=workflow.start(root,tool.label)
                argv=session.command(argv)
            spawn_terminal(terminal,Vte,GLib,argv,spawned)
        except (OSError,ValueError,TypeError,RuntimeError,GLib.Error) as error:
            finish(1,"Could not start tool: "+str(error))

    def card(tool):
        button=Gtk.Button(hexpand=True)
        button.add_css_class("lwt-card")
        button.set_tooltip_text("Launch "+tool.name)
        content=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5)
        content.set_hexpand(True)
        first=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=9)
        image=icon(TOOL_ICONS.get(tool.name,ICONS.get(tool.category,"applications-utilities-symbolic")))
        image.set_pixel_size(26)
        first.append(image)
        label=Gtk.Label(label=tool.label,xalign=0,wrap=True,hexpand=True)
        label.add_css_class("heading")
        label.set_max_width_chars(24)
        first.append(label)
        first.append(icon("go-next-symbolic"))
        content.append(first)
        caption=Gtk.Label(label=tool.description,xalign=0,wrap=True)
        caption.add_css_class("dim-label")
        caption.set_max_width_chars(34)
        content.append(caption)
        if tool.name not in views.INTEGRATED and tool.name not in GUIDED:
            name=Gtk.Label(label="Standalone window / console",xalign=0,wrap=True)
            name.add_css_class("caption")
            name.add_css_class("dim-label")
            name.set_max_width_chars(28)
            content.append(name)
        button.set_child(content)
        button.connect("clicked",lambda _:launch(tool))
        return button

    def category_card(category):
        button=Gtk.Button(hexpand=True)
        button.add_css_class("lwt-card")
        content=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        image=icon(ICONS.get(category,"applications-utilities-symbolic"))
        image.set_pixel_size(28)
        image.set_halign(Gtk.Align.START)
        content.append(image)
        name=Gtk.Label(label=category,xalign=0,wrap=True)
        name.add_css_class("heading")
        name.set_max_width_chars(26)
        content.append(name)
        count=Gtk.Label(label=f"{sum(t.category==category for t in tools)} utilities",xalign=0)
        count.add_css_class("dim-label")
        content.append(count)
        button.set_child(content)
        button.connect("clicked",lambda _:sidebar.select_row(rows[category]))
        return button

    def render(*_):
        query=search.get_text().strip()
        state["last_query"]=query
        category=state["category"]
        items=filtered(tools,category,query)
        overview=not query and category=="Overview"
        heading.set_text("Search results" if query else
                         "Workshop overview" if overview else category)
        description.set_text(f"{len(items)} matching utilities" if query else
                             f"{len(tools)} utilities • {len(categories(tools))} categories" if overview else
                             f"{len(items)} utilities")
        overview_details.set_visible(overview)
        if overview:
            overview_details.set_text(" • ".join(views.system_overview()))
        for box in (flow,recent_flow):
            while box.get_first_child() is not None:
                box.remove(box.get_first_child())
        if overview:
            for group in categories(tools):
                flow.append(category_card(group))
        else:
            for tool in items:
                flow.append(card(tool))
            if not items:
                description.set_text("No matching utilities. Try another search.")
        by_name={t.name:t for t in tools}
        recent=[by_name[n] for n in state["recent"] if n in by_name]
        recent_title.set_visible(overview and bool(recent))
        recent_flow.set_visible(overview and bool(recent))
        if overview:
            for tool in recent:
                recent_flow.append(card(tool))

    def category_selected(_sidebar,row):
        if row is not None and state["active"]:
            leave_setup(lambda:category_selected(_sidebar,row))
            return
        if row is not None and not state["active"]:
            if state["restart"]:
                restart_launcher()
                return
            clear_native()
            state["category"]=row.category
            stack.set_visible_child_name("browse")
            search.set_text("")
            render()

    def search_changed(*_):
        if state["active"]:
            if search.get_text().strip()!=state["last_query"]:
                leave_setup(lambda:search_changed())
            return
        if not state["active"] and search.get_text().strip()!=state["last_query"]:
            if state["restart"]:
                restart_launcher()
                return
            clear_native()
            stack.set_visible_child_name("browse")
            render()

    def go_back(_button):
        if state["active"]:
            leave_setup(lambda:go_back(None))
            return
        if state["restart"]:
            restart_launcher()
        clear_native()
        stack.set_visible_child_name("browse")
        render()

    def open_logs(_button):
        base=Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")
        directory=base/"linux-workshop-toolkit"/"logs"
        try:
            directory.mkdir(parents=True,exist_ok=True,mode=0o700)
            Gio.AppInfo.launch_default_for_uri(directory.as_uri(),None)
        except (OSError,ValueError,GLib.Error) as error:
            notify("Could not open logs: "+str(error))

    def request_update(_button):
        tool=next((t for t in tools if t.name=="ToolsUpdate"),None)
        if tool:
            launch(tool,extra=("--channel",channel_keys[channel.get_selected()]))

    def cancel_command(_):
        if not state["active"]:
            return
        if stack.get_visible_child_name()=="console":
            if not workflow.cancel():
                if state["spawn_ready"]:
                    terminal.feed_child(b"\x03")
                else:
                    state["cancel_pending"]=True
            interrupt.set_sensitive(False)
            console_status.set_text("Cancellation requested; waiting for safe exit")
        else:
            page=state["native_page"]
            controller=page.controller if page else None
            monitor=(controller or {}).get("state",{}).get("monitor")
            if monitor is not None:
                monitor.request_cancel()
            elif page is not None and state["tool"].name=="ScreenTest":
                page.close()
            # Information-only reads have no cancellable process: wait for
            # their existing bounded collection to finish.
        notify("Waiting for the current utility to finish safely…")

    def close_requested(_window):
        if not state["active"]:
            dialog=state["close_dialog"]
            state["close_dialog"]=None
            if dialog is not None:
                dialog.destroy()
            clear_native()
            workflow.dispose()
            return False
        if state["close_after"]:
            notify("Closing when the current utility finishes safely…")
            return True
        if stack.get_visible_child_name()=="console" and workflow.session is not None and workflow.session.pending:
            # Reject the outstanding selection or confirmation, then let
            # the original command unwind normally.
            state["close_after"]=True
            cancel_command(None)
            return True
        if state["close_dialog"] is not None:
            state["close_dialog"].present()
            return True
        is_management=state["tool"] is not None and state["tool"].name in ("ToolsUpdate","ToolsRepair")
        is_info=stack.get_visible_child_name()=="native" and state["tool"].name not in ("CPUStressTest","CPUBenchmark","ScreenTest")
        wait_only=is_management or is_info
        dialog=Gtk.MessageDialog(transient_for=window,modal=True,
                                 message_type=Gtk.MessageType.QUESTION,buttons=Gtk.ButtonsType.NONE,
                                 text="Close Workshop Toolkit?")
        dialog.set_title("Close application")
        dialog.set_property("secondary-text",
            "The current operation will finish before the application closes." if wait_only else
            "A utility is running. Request cancellation and close after it has safely stopped? Partial recovery files will be retained where supported.")
        dialog.add_button("Keep open",Gtk.ResponseType.CANCEL)
        dialog.add_button("Close when finished" if wait_only else "Cancel and close",Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        state["close_dialog"]=dialog
        def response(obj,answer):
            state["close_dialog"]=None
            obj.destroy()
            if answer!=Gtk.ResponseType.ACCEPT:
                return
            state["close_after"]=True
            if state["active"]:
                if wait_only:
                    notify("Closing when the current utility finishes…")
                else:
                    cancel_command(None)
            else:
                GLib.idle_add(close_if_ready)
        dialog.connect("response",response)
        dialog.present()
        return True

    back.connect("clicked",go_back)
    native_back.connect("clicked",go_back)
    interrupt.connect("clicked",cancel_command)
    workflow_actions.connect("notify::visible",lambda w,*_:interrupt.set_visible(not w.get_visible()))
    def resize_console(widget,*_):
        expanded=widget.get_expanded()
        guided=workflow_scroll.get_visible()
        # Explicitly suppress expansion from the hidden VTE subtree.
        terminal.set_vexpand(expanded and not guided)
        terminal_scroll.set_vexpand(expanded and not guided)
        terminal_scroll.set_visible(expanded)
        widget.set_vexpand(expanded and not guided)
        workflow_scroll.set_vexpand(guided)
        console.queue_resize()
        if expanded and state["active"]:
            terminal.grab_focus()
    terminal_expander.connect("notify::expanded",resize_console)
    workflow_scroll.connect("notify::visible",lambda *_:resize_console(terminal_expander))
    resize_console(terminal_expander)
    logs.connect("clicked",open_logs)
    update.connect("clicked",request_update)
    sidebar.connect("row-selected",category_selected)
    search.connect("search-changed",search_changed)
    window.connect("close-request",close_requested)
    sidebar.select_row(rows["Overview"])
    stack.set_visible_child_name("browse")
    render()

    if not skip_check and os.environ.get("LWT_NO_UPDATE_CHECK")!="1" and any(t.name=="ToolsUpdate" for t in tools):
        state["checking"]=True
        update.set_sensitive(False)
        notify("Checking for updates…")
        def done(message):
            state["checking"]=False
            if not state["active"] and not state["restart"]:
                update.set_sensitive(True)
                notify(message)
            return False
        def worker():
            GLib.idle_add(done,check_update(root))
        threading.Thread(target=worker,daemon=True,name="lwt-update-check").start()

    # Expose only the UI controller to the integration tests; no test command
    # is installed or callable from the public launcher.
    return window,{"state":state,"launch":launch,"terminal":terminal,"search":search,
                   "sidebar":sidebar,"rows":rows,"flow":flow,"stack":stack,
                   "back":back,"native_back":native_back,"update":update,"render":render,
                   "workflow":workflow,"interrupt":interrupt,"workflow_actions":workflow_actions,
                   "workflow_scroll":workflow_scroll,"terminal_expander":terminal_expander,
                   "close_requested":close_requested}


def main():
    parser=argparse.ArgumentParser(description="Linux Workshop Toolkit graphical launcher")
    parser.add_argument("--no-update-check",action="store_true")
    args=parser.parse_args()
    if os.geteuid()==0:
        print("Launch the toolkit as your normal user.",file=sys.stderr)
        return 1
    try:
        gui=load_gui()
    except (ImportError,ValueError,RuntimeError) as error:
        print("Graphical launcher unavailable: "+str(error),file=sys.stderr)
        return 77
    Gtk,Vte,GLib,Gio,Gdk=gui
    try:
        tools=catalogue()
        app=Gtk.Application(application_id=APP_ID,flags=Gio.ApplicationFlags.FLAGS_NONE)
        def activate(application):
            existing=application.get_active_window()
            if existing:
                existing.present()
                return
            window,_=create_window(application,gui,tools,skip_check=args.no_update_check)
            window.present()
        app.connect("activate",activate)
        return app.run([])
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,GLib.Error) as error:
        print("Toolkit launcher: "+str(error),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
