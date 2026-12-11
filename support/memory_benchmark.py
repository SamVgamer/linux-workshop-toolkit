"""Memory throughput and dependent-access latency benchmarks (not a RAM integrity test)."""
import argparse
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

from file_transfer import dialog, graphical, make_log
import load_tests as load
import sensor_info as sensors
from benchmark_tests import package_version, cpu_policy

BLOCK_MIB = 64
LATENCY_MIB = 128
SECONDS = 10
# One randomized cycle of cache-line-spaced nodes. The volatile dependent
# loads cannot be optimized away or run independently. Includes TLB effects.
LATENCY_SOURCE = r"""
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
static uint32_t state=0x8c37d1a5u;
static uint32_t random32(void) {
    state ^= state << 13; state ^= state >> 17; state ^= state << 5; return state;
}
static double now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) exit(3);
    return (double)t.tv_sec + (double)t.tv_nsec/1e9;
}
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    char *end;
    unsigned long mib=strtoul(argv[1], &end, 10);
    if (*end || mib < 1 || mib > 128) return 2;
    size_t bytes=(size_t)mib*1024*1024, n=bytes/64;
    uint32_t *a=malloc(bytes), *p=malloc(n*sizeof(*p));
    if (!a || !p) { free(a); free(p); return 3; }
    for (size_t i=0;i<n;i++) p[i]=(uint32_t)i;
    for (size_t i=n-1;i>0;i--) {
        size_t j=random32()%(i+1);
        uint32_t t=p[i]; p[i]=p[j]; p[j]=t;
    }
    for (size_t i=0;i<n;i++) a[(size_t)p[i]*16]=p[(i+1)%n];
    uint32_t idx=p[0];
    free(p);
    volatile uint32_t *v=a;
    for (size_t i=0;i<n;i++) idx=v[(size_t)idx*16];
    const size_t rounds=4194304;
    double t=now();
    for (size_t i=0;i<rounds;i++) idx=v[(size_t)idx*16];
    double ns=(now()-t)*1e9/rounds;
    printf("LWT latency_ns %.6f checksum %u\n",ns,idx);
    free(a);
    return 0;
}
"""


def check_budget(cpus):
    if not cpus or len(cpus)>32 or len(set(cpus))!=len(cpus) or not set(cpus).issubset(load.available_cpus()):
        raise ValueError("Select 1–32 available logical CPUs.")
    allocated = max(len(cpus)*BLOCK_MIB, LATENCY_MIB*2)
    if load.available_mib() < max(allocated*2, allocated+1024):
        raise ValueError(f"Insufficient available memory for this worker count ({allocated} MiB budget).")
    return allocated


def bandwidth_command(cpus, operation, seconds=SECONDS, block=BLOCK_MIB):
    if operation not in ("read", "write") or not cpus or seconds not in (1, SECONDS) or block not in (1, BLOCK_MIB):
        raise ValueError("Invalid memory benchmark workload.")
    return ["taskset", "--cpu-list", ",".join(map(str, cpus)), "/usr/bin/sysbench",
            "memory", "--threads="+str(len(cpus)), "--time="+str(seconds),
            "--events=0", "--memory-block-size="+str(block)+"M",
            "--memory-total-size=0", "--memory-scope=local",
            "--memory-oper="+operation, "--memory-access-mode=seq",
            "--report-interval=1", "run"]


def bandwidth_score(output):
    match = re.findall(r"(?m)^\s*[\d.]+\s+MiB transferred \(([\d.]+) MiB/sec\)", output)
    value = float(match[-1]) if match else None
    return value if value is not None and math.isfinite(value) and value>0 else None


def latency_score(output):
    match = re.findall(r"(?m)^LWT latency_ns ([\d.]+) checksum \d+\s*$", output)
    value = float(match[-1]) if match else None
    return value if value is not None and math.isfinite(value) and value>0 else None


def build_latency(directory):
    source = directory/"latency.c"
    executable = directory/"latency"
    source.write_text(LATENCY_SOURCE, encoding="utf-8")
    result = subprocess.run(["/usr/bin/gcc", "-O3", "-std=c11", "-Wall", "-Wextra",
                             str(source), "-o", str(executable)], capture_output=True,
                            text=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Latency helper compilation failed:\n"+result.stderr[-1200:])
    return executable


class MemoryRun:
    def __init__(self, cpus, limit, reference, logpath):
        self.cpus, self.limit, self.reference, self.logpath = cpus, limit, reference, logpath
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.thread = None
        self.phase = "Preparing"
        self.scores = {}
        self.reason = None
        self.elapsed = 0.
        self.peak = None
        self.current = None
        self.frames = ()
        self.rates = {}
        self.recorder = sensors.Recorder(cpus=cpus, extras=self.extra_readings)

    def extra_readings(self):
        return {**self.rates, **sensors.summary_readings(self.current, None)}

    def request_cancel(self, *_):
        self.cancel.set()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, name="lwt-memory-benchmark")
            self.thread.start()

    def safety(self):
        if self.cancel.is_set():
            return "Cancelled"
        temperatures = load.cpu_temperature_readings()
        reading = max(temperatures.values(), key=lambda r:r.value, default=None)
        self.current = reading.value if reading is not None else None
        if self.current is None:
            return "CPU temperature unavailable"
        self.peak = self.current if self.peak is None else max(self.peak, self.current)
        if self.current >= self.limit:
            return f"CPU thermal cutoff: {reading.label} {self.current:g}°C (limit {self.limit:g}°C)"
        if load.available_mib() < 512:
            return "Available memory reserve reached"
        return None

    def run_stage(self, command, started, log, timeout):
        process = None
        with tempfile.TemporaryFile() as output:
            try:
                self.reason = self.safety()
                if self.reason:
                    return None
                begin = time.monotonic()
                process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                           start_new_session=True, env={**os.environ, "LC_ALL":"C"})
                while True:
                    self.elapsed = time.monotonic()-started
                    self.reason = self.safety()
                    if self.reason:
                        break
                    if time.monotonic()-begin > timeout:
                        self.reason = "Memory benchmark stage timed out"
                        break
                    # Read recent interval rates without blocking on output.
                    end = os.fstat(output.fileno()).st_size
                    tail = os.pread(output.fileno(), min(end, 16384), max(0,end-16384)).decode(errors="replace")
                    if self.phase in ("read","write"):
                        rates = re.findall(r"(?m)^\[\s*[\d.]+s\s*\]\s*([\d.]+)\s+MiB/sec",tail)
                        if rates:
                            value=float(rates[-1])
                            key="memory:"+self.phase
                            self.rates={key:sensors.Reading(key,self.phase.capitalize(),"memory_bw","MiB/s",value)}
                    code = process.poll()
                    if code is not None:
                        output.seek(0)
                        result = output.read().decode(errors="replace")
                        if code != 0:
                            self.reason = f"Backend exited {code}: "+result[-1000:]
                            break
                        return result
                    self.cancel.wait(.25)
            finally:
                if process is not None:
                    load.stop_group(process)
                    process.wait()
                output.seek(0)
                log.write("\n"+self.phase+"\n"+output.read().decode(errors="replace")+"\n")
                log.flush()
        return None

    def run(self):
        started=time.monotonic()
        try:
            check_budget(self.cpus)
            with tempfile.TemporaryDirectory(prefix="lwt-memory-") as tmp, self.logpath.open("a", encoding="utf-8") as log:
                executable=build_latency(Path(tmp))
                self.recorder.start()
                for phase in ("read","write","latency"):
                    self.phase=phase
                    self.rates={}
                    check_budget(self.cpus)
                    if phase=="latency":
                        command=["taskset","--cpu-list",str(self.cpus[0]),str(executable),str(LATENCY_MIB)]
                    else:
                        command=bandwidth_command(self.cpus,phase)
                    output=self.run_stage(command,started,log,45)
                    if output is None:
                        break
                    score=latency_score(output) if phase=="latency" else bandwidth_score(output)
                    if score is None:
                        self.reason="Valid "+phase+" score unavailable"
                        break
                    self.scores[phase]=score
                    print(f"{phase}: {score:.2f} "+("ns" if phase=="latency" else "MiB/s"),flush=True)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.reason=str(error)
        finally:
            self.recorder.stop()
            self.frames=self.recorder.history()
            self.elapsed=time.monotonic()-started
            self.finished.set()


def window(run, summary=None):
    import gui_bridge as bridge
    if bridge.active():
        charts=[("Memory bandwidth (MiB/s)","memory_bw","MiB/s"),
                ("CPU temperature (°C)","cpu_temp","°C",run.limit,run.reference)]
        def metrics():
            return [(title, "—" if key not in run.scores else f"{run.scores[key]:,.2f} {unit}")
                    for key,title,unit in (("read","Read","MiB/s"),("write","Write","MiB/s"),("latency","Dependent-access latency","ns"))]
        def snapshot():
            return {"detail":f"{run.phase.capitalize()} • {run.elapsed:.1f}s • Peak CPU: "
                    +sensors.value_text(run.peak,"°C")+f" • Cutoff: {run.limit:g}°C"
                    +("\n"+run.reason if run.reason else ""),"metrics":metrics(),
                    "charts":charts,"frames":run.recorder.history(),"fraction":len(run.scores)/3}
        if summary is None:
            return bridge.monitor(run,"Memory benchmark",snapshot)
        return bridge.report("Memory Benchmark",summary,status=summary.splitlines()[0],
                             metrics=metrics(),charts=charts,frames=run.frames)
    import gi
    gi.require_version("Gtk","4.0")
    from gi.repository import Gtk,Gio,GLib,Gdk
    if not Gtk.init_check():
        raise RuntimeError("GTK display unavailable")
    live=summary is None
    app=Gtk.Application(application_id="io.github.samvgamer.WorkshopMemoryBench",flags=Gio.ApplicationFlags.NON_UNIQUE)
    def activate(application):
        win=Gtk.ApplicationWindow(application=application)
        win.set_title("Linux Workshop Toolkit — Memory Benchmark")
        win.set_default_size(860,610)
        outer=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=14)
        for setter in (outer.set_margin_top,outer.set_margin_bottom,outer.set_margin_start,outer.set_margin_end):
            setter(16)
        title=Gtk.Label(label="Memory Benchmark" if live else summary.splitlines()[0],wrap=True)
        title.add_css_class("title-1")
        if not live:
            css=Gtk.CssProvider()
            color="#1672bd" if summary.startswith("COMPLETED") and "WARNING" not in summary.splitlines()[0] else "#e4b526"
            fg="#ffffff" if color=="#1672bd" else "#191919"
            css.load_from_data(f".memory-result {{ background-color: {color}; color: {fg}; border-radius: 10px; padding: 12px; }}".encode())
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            title.add_css_class("memory-result")
        outer.append(title)
        outer.append(Gtk.Label(label=f"{len(run.cpus)} selected threads • {BLOCK_MIB} MiB per thread\n"
                                      f"Latency: single thread, {LATENCY_MIB} MiB working set",xalign=0,wrap=True))
        cards=Gtk.Grid(column_homogeneous=True,column_spacing=12)
        values={}
        for i,(key,label,unit) in enumerate((("read","Read","MiB/s"),("write","Write","MiB/s"),("latency","Dependent-access latency","ns"))):
            box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4)
            box.append(Gtk.Label(label=label,wrap=True))
            value=Gtk.Label(label="—",selectable=True)
            value.add_css_class("title-1")
            box.append(value)
            box.append(Gtk.Label(label=unit))
            cards.attach(box,i,0,1,1)
            values[key]=value
        outer.append(cards)
        detail=Gtk.Label(label="",xalign=0,wrap=True,selectable=True)
        outer.append(detail)
        scroll=Gtk.ScrolledWindow(vexpand=True)
        body=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12)
        bw,update_bw=sensors.graph_panel(Gtk,"Memory bandwidth (MiB/s)","memory_bw","MiB/s")
        temp,update_temp=sensors.graph_panel(Gtk,"CPU temperature (°C)","cpu_temp","°C",run.limit,run.reference)
        body.append(bw)
        body.append(temp)
        if not live:
            report=Gtk.Expander(label="Full report and logs")
            report.set_child(Gtk.Label(label=summary,xalign=0,wrap=True,selectable=True))
            body.append(report)
        scroll.set_child(body)
        outer.append(scroll)
        progress=Gtk.ProgressBar(show_text=True)
        if live:
            outer.append(progress)
        button=Gtk.Button(label="Cancel benchmark" if live else "Close")
        outer.append(button)
        def tick():
            frames=run.recorder.history() if live else run.frames
            update_bw(frames)
            update_temp(frames)
            for key,widget in values.items():
                value=run.scores.get(key)
                widget.set_text("—" if value is None else f"{value:,.2f}")
            detail.set_text(f"{run.phase.capitalize()} • {run.elapsed:.1f}s • Peak CPU: "
                            +sensors.value_text(run.peak,"°C")+f" • Cutoff: {run.limit:g}°C"
                            +("\n"+run.reason if run.reason else ""))
            if live:
                progress.set_fraction(len(run.scores)/3)
                progress.set_text(f"{len(run.scores)} of 3 workloads complete")
                if run.finished.is_set():
                    win.destroy()
                    application.quit()
                    return False
            return True
        if live:
            button.connect("clicked",run.request_cancel)
            def close_requested(_):
                run.request_cancel()
                return True
            win.connect("close-request",close_requested)
            GLib.timeout_add(500,tick)
            GLib.idle_add(lambda:(run.start(),False)[1])
        else:
            button.connect("clicked",lambda _:win.close())
            tick()
        win.set_child(outer)
        win.present()
    app.connect("activate",activate)
    app.run([])


def main():
    parser=argparse.ArgumentParser(description="Measure memory bandwidth and dependent-access latency.")
    parser.add_argument("--text",action="store_true")
    args=parser.parse_args()
    if os.geteuid()==0:
        print("Run as a normal user.",file=sys.stderr)
        return 1
    os.umask(0o077)
    try:
        chosen=load.choose_cpu_set()
        if chosen is None:
            return 0
        cpus,mode=chosen
        allocated=check_budget(cpus)
        detected,source,reference,reference_source,ceiling=cpu_policy()
        choice=load.choose_thermal_limit(detected,source,ceiling,reference)
        if choice is None:
            return 0
        limit,limit_source=choice
        if not dialog("question","Memory Benchmark",
                      f"{mode}: {len(cpus)} threads, {BLOCK_MIB} MiB per thread\n"
                      f"10-second read and write phases; single-thread {LATENCY_MIB} MiB dependent-load latency.\n"
                      f"Allocation budget: {allocated} MiB; CPU cutoff: {limit:g}°C.\n"
                      "Save work. This measures performance, not RAM integrity."):
            return 0
        run=MemoryRun(cpus,limit,reference,make_log("memory-benchmark"))
        previous={}
        try:
            for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
                previous[sig]=signal.signal(sig,run.request_cancel)
            if graphical() and not args.text:
                try:
                    window(run)
                except (ImportError,OSError,RuntimeError,ValueError) as error:
                    print("GUI unavailable: "+str(error))
            run.start()
            while not run.finished.wait(.25):
                pass
        finally:
            if run.thread is not None:
                if not run.finished.is_set():
                    run.request_cancel()
                run.thread.join()
            for sig,handler in previous.items():
                signal.signal(sig,handler)
        status="COMPLETED" if len(run.scores)==3 and not run.reason else "INCOMPLETE"
        if status=="COMPLETED" and reference is not None and run.peak is not None and run.peak>=reference:
            status+=" — THERMAL WARNING"
        csv=sensors.export_history(run.frames,"memory-benchmark")
        cpu=next((line.split(":",1)[1].strip() for line in load.read_value(Path("/proc/cpuinfo")).splitlines()
                  if line.startswith("model name")),"Unavailable")
        compiler=subprocess.run(["/usr/bin/gcc","--version"],capture_output=True,text=True,timeout=5).stdout.splitlines()
        summary=(f"{status}\nCPU: {cpu}\nMode: {mode}\nLogical CPUs: {', '.join(map(str,cpus))}\n"
                 f"Sysbench {package_version('sysbench')} • {BLOCK_MIB} MiB per worker • 10s per bandwidth phase\n"
                 f"Latency helper: {compiler[0] if compiler else 'compiler version unavailable'}; {LATENCY_MIB} MiB, CPU {cpus[0]}\n"
                 +"\n".join(f"{key}: {value:,.2f} "+("ns" if key=="latency" else "MiB/s") for key,value in run.scores.items())
                 +f"\nElapsed: {run.elapsed:.1f}s\nPeak CPU: {sensors.value_text(run.peak,'°C')}\n"
                  f"Cutoff: {limit:g}°C ({limit_source})\n"
                 +("Reason: "+run.reason+"\n" if run.reason else "")
                 +f"CSV: {csv}\nLog: {run.logpath}\n"
                  "Sysbench reports transfer throughput; cache, NUMA, CPU and compiler affect results. "
                  "Latency measures randomized dependent accesses including cache and TLB effects; not pure DRAM timing.")
        print(summary,flush=True)
        with run.logpath.open("a",encoding="utf-8") as log:
            log.write("\n"+summary+"\n")
        if graphical() and not args.text:
            try:
                window(run,summary)
            except (ImportError,OSError,RuntimeError,ValueError):
                dialog("info","Memory Benchmark result",summary)
        return 0 if status.startswith("COMPLETED") else 1
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
        print("MemoryBenchmark: "+str(error),file=sys.stderr)
        if graphical():
            dialog("error","Memory Benchmark",str(error))
        return 1
    except (KeyboardInterrupt,EOFError):
        return 130


if __name__=="__main__":
    sys.exit(main())
