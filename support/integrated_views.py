"""Native pages for the desktop shell. Workloads use the existing guarded engines."""
from dataclasses import dataclass
import os
from pathlib import Path
import platform
import signal
import threading

import battery_health as battery
import benchmark_tests as benchmark
import hardware_info as hardware
import interactive_tests as interactive
import load_tests as load
import sensor_info as sensors
from file_transfer import make_log

INTEGRATED = frozenset(("SystemInfo", "MemoryInfo", "DisplayInfo", "USBInfo",
                        "BatteryHealth", "SensorInfo", "CPUStressTest",
                        "CPUBenchmark", "ToolsVersion", "KeyboardTest", "ScreenTest"))


@dataclass
class Page:
    widget: object
    close: object = lambda: None
    controller: object = None


def system_overview():
    dmi = Path("/sys/class/dmi/id")
    model = " ".join(x for x in (hardware.read_text(dmi/"sys_vendor"),
                                 hardware.read_text(dmi/"product_name")) if x)
    try:
        operating_system = platform.freedesktop_os_release().get("PRETTY_NAME", platform.system())
    except OSError:
        operating_system = platform.system()
    return (model or "System model unavailable", operating_system, hardware.memory_total())


def clear(box):
    while box.get_first_child() is not None:
        box.remove(box.get_first_child())


def label(Gtk, text="", size=None, dim=False):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, selectable=True)
    if size:
        widget.add_css_class(size)
    if dim:
        widget.add_css_class("dim-label")
    widget.set_max_width_chars(72)
    return widget


def vertical(Gtk, spacing=12):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def action(Gtk, text, callback, suggested=False):
    button = Gtk.Button(label=text)
    if suggested:
        button.add_css_class("suggested-action")
    button.connect("clicked", callback)
    return button


def scroll_page(Gtk):
    scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    body = vertical(Gtk)
    for setter in (body.set_margin_top, body.set_margin_bottom,
                   body.set_margin_start, body.set_margin_end):
        setter(16)
    scroll.set_child(body)
    return scroll, body


def section(Gtk, body, heading, rows):
    body.append(label(Gtk, heading, "title-3"))
    grid=Gtk.Grid(column_spacing=18,row_spacing=8)
    grid.set_hexpand(True)
    for index,(key,value) in enumerate(rows):
        caption=label(Gtk,str(key),dim=True)
        caption.set_max_width_chars(26)
        caption.set_size_request(145,-1)
        caption.set_valign(Gtk.Align.START)
        result=label(Gtk,str(value))
        result.set_hexpand(True)
        result.set_valign(Gtk.Align.START)
        grid.attach(caption,0,index,1,1)
        grid.attach(result,1,index,1,1)
    body.append(grid)
    body.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))


def info_page(Gtk, GLib, name, root, set_busy, notify, standalone):
    scroll, body = scroll_page(Gtk)
    data = vertical(Gtk)
    status = label(Gtk, "Reading hardware information…", dim=True)
    alive = True
    running = False

    def collect():
        if name == "SystemInfo":
            return hardware.system_info()
        if name == "MemoryInfo":
            # Never ask for a password on the launcher's inherited stdin.
            return hardware.memory_sections(hardware.run_text(["dmidecode","--type","memory"]))
        if name == "DisplayInfo":
            return hardware.display_info()
        if name == "USBInfo":
            return hardware.usb_info()
        if name == "BatteryHealth":
            records = battery.read_batteries()
            return [(r["name"], [("Status",r["rating"]),("Health",battery.health_text(r)),
                                ("Cycle count",battery.cycle_text(r))]) for r in records] or [
                                    ("Unknown",[("Status","No internal battery detected.")])]
        return [("Installation",[("Version",(root/"VERSION").read_text().strip()),
                                 ("Location",str(root)),("Channel","Alpha")])]

    def finished(rows, error):
        nonlocal running
        running = False
        if not alive:
            return False
        clear(data)
        if error:
            data.append(label(Gtk,error))
        else:
            for heading, entries in rows:
                section(Gtk,data,heading,entries)
        refresh.set_sensitive(True)
        set_busy(False)
        status.set_text("Read failed" if error else "Information refreshed")
        notify(status.get_text())
        return False

    def begin(*_):
        nonlocal running
        if not alive or running:
            return
        running = True
        refresh.set_sensitive(False)
        set_busy(True)
        status.set_text("Reading hardware information…")
        def worker():
            try:
                rows = collect()
                GLib.idle_add(finished,rows,None)
            except Exception as error:
                GLib.idle_add(finished,[],str(error))
        threading.Thread(target=worker,daemon=True,name="lwt-info-view").start()

    refresh=action(Gtk,"Refresh",begin)
    body.append(refresh)
    if name=="MemoryInfo":
        body.append(label(Gtk,"Module details may require privileged SMBIOS access.",dim=True))
        body.append(action(Gtk,"Full SMBIOS report (administrator access)",lambda _:standalone()))
    if name=="BatteryHealth":
        body.append(label(Gtk,"Good: 75% and above • OK: 60–74% • Bad: below 60%",dim=True))
    body.append(status)
    body.append(data)
    def close():
        nonlocal alive
        alive=False
    GLib.idle_add(lambda:(begin(),False)[1])
    return Page(scroll,close)


def sensor_page(Gtk,GLib,notify):
    scroll,body=scroll_page(Gtk)
    recorder=sensors.Recorder()
    body.append(label(Gtk,"Live read-only sensor data • recent 30 minutes retained",dim=True))
    message=label(Gtk,"Collecting readings…",dim=True)
    body.append(message)
    def save(*_):
        try:
            notify("CSV saved: "+str(sensors.export_history(recorder.history())))
        except OSError as error:
            notify("CSV export failed: "+str(error))
    export=action(Gtk,"Export CSV history",save)
    body.append(export)
    grid=Gtk.Grid(column_spacing=12,row_spacing=7)
    body.append(grid)
    for i,title in enumerate(("Sensor","Current","Min","Max")):
        grid.attach(label(Gtk,title,"heading"),i,0,1,1)
    rows={}
    def tick():
        frames=recorder.history()
        current=frames[-1][1] if frames else {}
        for key,r in sorted(current.items(),key=lambda item:(item[1].group,item[1].label)):
            if key not in rows:
                widgets=[label(Gtk,r.label)]+[label(Gtk,"—") for _ in range(3)]
                row=len(rows)+1
                for col,w in enumerate(widgets):
                    grid.attach(w,col,row,1,1)
                rows[key]=(r,widgets)
        for key,(r,widgets) in rows.items():
            minimum,_,maximum=sensors.stats(frames,key)
            values=(current[key].value if key in current else None,minimum,maximum)
            for widget,value in zip(widgets[1:],values):
                widget.set_text(sensors.value_text(value,r.unit))
        message.set_text(f"{len(current)} channels • {len(frames)} retained samples"
                         +(" • "+recorder.error if recorder.error else ""))
        export.set_sensitive(bool(frames))
        return True
    recorder.start()
    timer=GLib.timeout_add(1000,tick)
    tick()
    def close():
        GLib.source_remove(timer)
        recorder.stop()
    return Page(scroll,close)


def cpu_selection(mode, raw, allowed, physical):
    if mode=="All logical CPUs":
        result=tuple(allowed[:256])
    elif mode=="Physical cores":
        result=tuple(physical or ())
    elif mode in ("Single logical CPU","Custom"):
        result=load.parse_cpu_set(raw,allowed)
        if mode=="Single logical CPU" and len(result)!=1:
            raise ValueError("Select exactly one logical CPU.")
    else:
        raise ValueError("Unknown CPU selection.")
    if not 1<=len(result)<=256 or not set(result).issubset(allowed):
        raise ValueError("Selected logical CPUs are unavailable.")
    return result


def cpu_cutoff(policy, custom, value):
    detected,source,reference,reference_source,ceiling=policy
    if custom:
        if not 50<=value<=min(ceiling,load.CUSTOM_LIMIT_MAX):
            raise ValueError("Custom CPU cutoff is outside the permitted range.")
        return value,"Technician-selected cutoff"
    return (detected,source) if detected is not None else (
        load.STRESS_LIMIT,"90°C fallback; CPU limit unavailable")


def cpu_page(Gtk,GLib,name,set_busy,notify):
    scroll,body=scroll_page(Gtk)
    benchmark_mode=name=="CPUBenchmark"
    state={"monitor":None,"timer":None,"signals":{},"result":None}
    config=vertical(Gtk)
    body.append(config)
    def dropdown(title, options):
        config.append(label(Gtk,title,"heading"))
        widget=Gtk.DropDown.new_from_strings(options)
        config.append(widget)
        return widget
    allowed=load.available_cpus()
    physical=load.physical_cpu_set(allowed)
    modes=["All logical CPUs","Single logical CPU"]
    if physical and len(physical)<=256:
        modes.append("Physical cores")
    modes.append("Custom")
    mode=dropdown("CPU selection",modes)
    entry=Gtk.Entry()
    entry.set_text(str(allowed[0]) if allowed else "")
    entry.set_placeholder_text("e.g. 0,2,4-7")
    config.append(entry)
    selection_note=label(Gtk,"",dim=True)
    config.append(selection_note)
    def selected_cpus():
        return cpu_selection(modes[mode.get_selected()],entry.get_text(),allowed,physical)
    def update_selection(*_):
        entry.set_visible(modes[mode.get_selected()] in ("Single logical CPU","Custom"))
        try:
            selected=selected_cpus()
            selection_note.set_text(f"{len(selected)} workers • Logical CPUs: "+", ".join(map(str,selected)))
        except ValueError as error:
            selection_note.set_text(str(error))
    mode.connect("notify::selected",update_selection)
    entry.connect("changed",update_selection)
    update_selection()
    duration=target=None
    if benchmark_mode:
        config.append(label(Gtk,"Workload: Sysbench CPU primes to 20000 • 30 seconds • full load",dim=True))
    else:
        target=dropdown("Target load per worker",["25%","50%","75%","100%"])
        duration=dropdown("Duration",["1 minute","5 minutes","10 minutes"])
    policy=benchmark.cpu_policy()
    detected,source,reference,reference_source,ceiling=policy
    automatic,_=cpu_cutoff(policy,False,0)
    limit_mode=dropdown("Thermal cutoff",["Automatic","Custom"] if ceiling>=50 else ["Automatic"])
    config.append(label(Gtk,f"Automatic: {automatic:g}°C ({source})\nThermal reference: "+
                        (f"{reference:g}°C ({reference_source})" if reference is not None else "Unavailable"),dim=True))
    custom=Gtk.SpinButton.new_with_range(50,max(50,min(ceiling,load.CUSTOM_LIMIT_MAX)),.5)
    custom.set_digits(1)
    custom.set_value(min(max(50,automatic),max(50,ceiling)))
    config.append(custom)
    warning=label(Gtk,"",dim=True)
    config.append(warning)
    config.append(label(Gtk,"Save work, check the manufacturer specification and ensure adequate ventilation before testing.",dim=True))
    confirm=Gtk.CheckButton(label="I have reviewed the test and thermal settings.")
    confirm.set_active(False)
    error=label(Gtk)
    error.add_css_class("error")
    config.append(confirm)
    config.append(error)
    start=Gtk.Button(label="Start benchmark" if benchmark_mode else "Start stress test")
    start.add_css_class("suggested-action")
    config.append(start)
    def settings_changed(*_):
        custom.set_visible(limit_mode.get_selected()==1)
        limit,_=cpu_cutoff(policy,limit_mode.get_selected()==1,custom.get_value())
        text="Monitoring is best effort. A software cutoff is not a safe operating temperature."
        if reference is not None and limit>reference:
            text+="\nWARNING: cutoff exceeds the manufacturer's thermal reference. Do not operate beyond the rated temperature."
        warning.set_text(text)
        confirm.set_active(False)
    for widget in (mode,target,duration,limit_mode):
        if widget is not None:
            widget.connect("notify::selected",settings_changed)
    entry.connect("changed",settings_changed)
    custom.connect("value-changed",settings_changed)
    settings_changed()
    confirm.connect("toggled",lambda w:start.set_sensitive(w.get_active()))
    start.set_sensitive(False)

    live=vertical(Gtk)
    live.set_visible(False)
    body.append(live)
    def restore_signals():
        for sig,handler in state["signals"].items():
            signal.signal(sig,handler)
        state["signals"].clear()

    def finish(monitor, mode_text, cpus, seconds, percent, limit, limit_source, logpath, telemetry):
        try:
            monitor.thread.join()
            elapsed,_,peak=monitor.snapshot
            if benchmark_mode:
                status,summary,frames,score=benchmark.cpu_benchmark_report(
                    monitor.code,monitor.reason,elapsed,peak,telemetry,mode_text,cpus,limit,limit_source,logpath)
            else:
                status,summary,frames=load.stress_report(
                    monitor.code,monitor.reason,elapsed,peak,telemetry,mode_text,cpus,seconds,percent,limit,limit_source,logpath)
                score=None
            state["result"]=status
            clear(live)
            banner=label(Gtk,status,"title-1")
            banner.add_css_class("success" if status in ("PASS","COMPLETED") else "warning")
            live.append(banner)
            if score is not None:
                live.append(label(Gtk,f"{score:,.2f}","title-1"))
                live.append(label(Gtk,"Sysbench events per second",dim=True))
            live.append(label(Gtk,f"Peak CPU: {peak:.1f}°C • Elapsed: {elapsed:.1f}s"))
            charts,refresh=sensors.stress_graphs(Gtk,limit,telemetry.reference)
            live.append(charts)
            refresh(frames)
            report=Gtk.Expander(label="Full report, settings and log paths")
            report.set_child(label(Gtk,summary))
            live.append(report)
            notify(status)
        except Exception as exc:
            clear(live)
            live.append(label(Gtk,"Report unavailable: "+str(exc)))
            live.append(label(Gtk,"Raw workload log: "+str(logpath)))
            notify("Report generation failed")
        finally:
            restore_signals()
            state["monitor"]=None
            state["timer"]=None
            set_busy(False)
            live.append(action(Gtk,"Configure another test",reset))

    def reset(*_):
        clear(live)
        live.set_visible(False)
        config.set_visible(True)
        confirm.set_active(False)
        error.set_text("")

    def begin(*_):
        if not confirm.get_active() or state["monitor"] is not None:
            return
        try:
            cpus=selected_cpus()
            if not set(cpus).issubset(load.available_cpus()):
                raise ValueError("Available CPU set changed.")
            current_policy=benchmark.cpu_policy()
            if current_policy!=policy:
                raise ValueError("Thermal policy changed. Reopen this utility to review the new limits.")
            limit,limit_source=cpu_cutoff(policy,limit_mode.get_selected()==1,custom.get_value())
            fresh=load.cpu_temperatures()
            reason=load.thermal_stop(fresh,limit)
            if reason:
                raise RuntimeError(reason)
            seconds=30 if benchmark_mode else (60,300,600)[duration.get_selected()]
            percent=100 if benchmark_mode else (25,50,75,100)[target.get_selected()]
            command=benchmark.cpu_benchmark_command(cpus) if benchmark_mode else load.stress_command(len(cpus),seconds,percent,cpus)
            logpath=make_log("cpu-benchmark" if benchmark_mode else "cpu-test")
            recorder=sensors.Recorder(cpus=cpus)
            telemetry=load.StressTelemetry(cpus=cpus,recorder=recorder)
            telemetry.reference=reference
            telemetry.reference_source=reference_source
            monitor=load.StressMonitor(command,logpath,seconds,percent,len(cpus),max(fresh),
                                       limit,limit_source,telemetry)
            clear(live)
            metrics=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12,homogeneous=True)
            values=[]
            for caption in ("CPU temperature","Peak temperature","Software cutoff"):
                box=vertical(Gtk,4)
                box.append(label(Gtk,caption,dim=True))
                value=label(Gtk,"—","title-1")
                box.append(value)
                values.append(value)
                metrics.append(box)
            values[2].set_text(f"{limit:g}°C")
            live.append(metrics)
            live.append(label(Gtk,f"{len(cpus)} workers • {percent}% target • {seconds}s",dim=True))
            current_status=label(Gtk,"Starting…")
            live.append(current_status)
            progress=Gtk.ProgressBar(show_text=True)
            live.append(progress)
            cancel=action(Gtk,"Cancel test",monitor.request_cancel)
            state["cancel_button"]=cancel
            live.append(cancel)
            charts,refresh=sensors.stress_graphs(Gtk,limit,reference)
            live.append(charts)
            live.append(label(Gtk,"Log: "+str(logpath),dim=True))
            last_second=-1
            def tick():
                nonlocal last_second
                if monitor.finished.is_set():
                    finish(monitor,modes[mode.get_selected()],cpus,seconds,percent,limit,limit_source,logpath,telemetry)
                    return False
                try:
                    elapsed,current,peak=monitor.snapshot
                    values[0].set_text(sensors.value_text(current,"°C"))
                    values[1].set_text(sensors.value_text(peak,"°C"))
                    progress.set_fraction(min(1.,elapsed/seconds))
                    progress.set_text(f"{elapsed:.0f} / {seconds}s")
                    average,clock,mean,throttle=telemetry.snapshot
                    notice=load.thermal_notice(current,limit,reference)
                    current_status.set_text((monitor.reason or ("Stopping…" if monitor.cancel.is_set() else notice or "Running"))+
                        "\nAverage CPU: "+sensors.value_text(average,"°C")+
                        " • Mean policy clock: "+sensors.value_text(mean,"MHz")+"\n"+throttle)
                    cancel.set_sensitive(not monitor.cancel.is_set())
                    if int(elapsed)!=last_second:
                        refresh(recorder.history())
                        last_second=int(elapsed)
                except Exception as exc:
                    monitor.request_cancel()
                    current_status.set_text("Dashboard error; stopping workload: "+str(exc))
                return True
            for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
                state["signals"][sig]=signal.signal(sig,monitor.request_cancel)
            state["monitor"]=monitor
            state["result"]=None
            set_busy(True)
            config.set_visible(False)
            live.set_visible(True)
            notify("Running "+name)
            monitor.start()
            state["timer"]=GLib.timeout_add(250,tick)
        except Exception as exc:
            monitor=state["monitor"]
            if monitor is not None:
                monitor.request_cancel()
                if monitor.thread is not None and monitor.thread.is_alive():
                    monitor.thread.join()
            restore_signals()
            state["monitor"]=None
            set_busy(False)
            reset()
            error.set_text(str(exc))
            notify("Cannot start test")

    start.connect("clicked",begin)
    def close():
        if state["monitor"] is not None:
            state["monitor"].request_cancel()
            raise RuntimeError("Finish or cancel the running workload before leaving.")
    return Page(scroll,close,{"state":state,"start":start,"confirm":confirm,
                               "mode":mode,"entry":entry,"limit":limit_mode,
                               "custom":custom,"error":error})


def build_page(Gtk,GLib,name,root,set_busy,notify,standalone,window=None,Gdk=None,app=None,on_back=None):
    if name=="KeyboardTest":
        panel,dispose=interactive.keyboard_panel(Gtk,Gdk,window,on_back,integrated=True)
        GLib.idle_add(lambda:(panel.grab_focus(),False)[1])
        return Page(panel,dispose)
    if name=="ScreenTest":
        panel,dispose=interactive.screen_panel(app,Gtk,Gdk,window,set_busy,on_back,integrated=True)
        return Page(panel,dispose)
    if name in ("CPUStressTest","CPUBenchmark"):
        return cpu_page(Gtk,GLib,name,set_busy,notify)
    if name=="SensorInfo":
        return sensor_page(Gtk,GLib,notify)
    if name in INTEGRATED:
        return info_page(Gtk,GLib,name,root,set_busy,notify,standalone)
    raise ValueError("This tool does not yet have an integrated view.")
