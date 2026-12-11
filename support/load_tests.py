"""Bounded CPU and allocated-RAM tests. No disk or swap stressors."""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import threading

from file_transfer import dialog, graphical, make_log


def choose(title, message, options):
    """Options are (value, description) pairs."""
    if graphical():
        args = ["zenity", "--list", "--title=" + title, "--text=" + message,
                "--column=Option", "--column=Description", "--print-column=1",
                "--width=580", "--height=330", "--"]
        for value, description in options:
            args.extend([str(value), description])
        result = subprocess.run(args, stdout=subprocess.PIPE, text=True)
        selected = result.stdout.strip() if result.returncode == 0 else ""
        return next((value for value, _ in options if str(value) == selected), None)
    print(message)
    for i, (value, description) in enumerate(options, 1):
        print(f"{i}. {value} — {description}")
    answer = input("Select option (0 to cancel): ").strip()
    return options[int(answer) - 1][0] if answer.isdecimal() and 1 <= int(answer) <= len(options) else None


def cpu_temperatures(hwmon=Path("/sys/class/hwmon"), thermal=Path("/sys/class/thermal")):
    readings = []
    def text(path):
        try:
            return path.read_text().strip()
        except OSError:
            return ""
    def add(path):
        try:
            value = int(path.read_text()) / 1000
            if -10 <= value <= 150:
                readings.append(value)
        except (OSError, ValueError):
            pass
    for chip in hwmon.glob("hwmon*"):
        name = text(chip / "name").lower()
        if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal",
                    "x86_pkg_temp", "soc_thermal"):
            for path in chip.glob("temp*_input"):
                # CPU sensors only. Never use SSD, GPU or battery temperature
                # as a substitute for a processor reading.
                add(path)
    for zone in thermal.glob("thermal_zone*"):
        name = text(zone / "type").lower()
        if name in ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "cpu", "cpu0-thermal",
                    "cpu1-thermal", "soc_thermal", "soc-thermal"):
            add(zone / "temp")
    return readings


def available_mib():
    text = Path("/proc/meminfo").read_text()
    match = re.search(r"^MemAvailable:\s+(\d+)\s+kB", text, re.M)
    if not match:
        raise RuntimeError("Linux did not report available memory.")
    available = int(match.group(1)) // 1024
    # Account for the common cgroup v2 memory limit when running in a
    # constrained environment. Do not assume all host RAM is available.
    try:
        group = next(line.split(":", 2)[2] for line in Path("/proc/self/cgroup").read_text().splitlines()
                     if line.startswith("0::"))
        directory = Path("/sys/fs/cgroup") / group.lstrip("/")
        while directory.is_relative_to(Path("/sys/fs/cgroup")):
            limit = (directory / "memory.max").read_text().strip()
            if limit != "max":
                used = int((directory / "memory.current").read_text())
                available = min(available, max(0, (int(limit) - used) // (1024 ** 2)))
            if directory == Path("/sys/fs/cgroup"):
                break
            directory = directory.parent
    except (OSError, ValueError, StopIteration):
        pass
    return available


def memory_budget(available):
    # Reserve at least 1 GiB for the desktop and never allocate more than
    # half of reported available memory or 4 GiB in this quick test.
    return max(0, min(4096, available // 2, available - 1024))


def stop_group(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def run_bounded(args, log, duration, monitor=None, env=None):
    """Return (exit code, stop reason); terminate the whole child group."""
    started = time.monotonic()
    previous = {}
    process = None
    def interrupted(signum, _frame):
        raise KeyboardInterrupt
    for signum in (signal.SIGTERM, signal.SIGHUP):
        previous[signum] = signal.signal(signum, interrupted)
    reason = None
    try:
        process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True, env=env)
        while process.poll() is None:
            elapsed = time.monotonic() - started
            if elapsed >= duration:
                reason = "Time limit reached."
                break
            if monitor:
                reason = monitor(elapsed)
                if reason:
                    break
            time.sleep(1)
    except KeyboardInterrupt:
        reason = "Cancelled."
    finally:
        if process is not None:
            stop_group(process)
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return process.returncode if process else -1, reason


STRESS_LIMIT = 90.0


def stress_command(workers, seconds, load):
    if load not in (25, 50, 75, 100) or seconds not in (60, 300, 600) or not 1 <= workers <= 256:
        raise ValueError("Invalid CPU test settings.")
    return ["stress-ng", "--cpu", str(workers), "--cpu-load", str(load),
            "--cpu-method", "all", "--verify", "--timeout", str(seconds) + "s",
            "--metrics-brief"]


def thermal_stop(readings):
    if not readings:
        return "CPU temperature sensor became unavailable."
    if max(readings) >= STRESS_LIMIT:
        return f"Reported CPU temperature reached {STRESS_LIMIT:g}°C."
    return None


class StressMonitor:
    """Independent worker owns the process and temperature checks.
    GTK only reads snapshots, so slow drawing cannot delay the watchdog."""
    def __init__(self, command, logpath, seconds, load, workers, initial):
        self.command = command
        self.logpath = logpath
        self.seconds = seconds
        self.load = load
        self.workers = workers
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.thread = None
        self.code = -1
        self.reason = None
        self.snapshot = (0., initial, initial)

    def request_cancel(self, *_):
        self.cancel.set()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, name="lwt-stress-monitor")
            self.thread.start()

    def run(self):
        process = None
        start = None
        peak = self.snapshot[2]
        last_print = -5
        try:
            if self.cancel.is_set():
                self.reason = "Cancelled before starting."
                return
            readings = cpu_temperatures()
            self.reason = thermal_stop(readings)
            if readings:
                self.snapshot = (0., max(readings), max(peak, max(readings)))
                peak = self.snapshot[2]
            if self.reason:
                return
            with self.logpath.open("wb") as log:
                start = time.monotonic()
                process = subprocess.Popen(self.command, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True,
                                           env={**os.environ, "LC_ALL": "C"})
                while True:
                    elapsed = time.monotonic() - start
                    readings = cpu_temperatures()
                    current = max(readings) if readings else None
                    if current is not None:
                        peak = max(peak, current)
                    self.snapshot = (elapsed, current, peak)
                    if elapsed - last_print >= 5:
                        print(f"CPU: {current:.1f}°C | Peak: {peak:.1f}°C | "
                              f"{elapsed:.0f}/{self.seconds}s" if current is not None else
                              "CPU temperature unavailable.", flush=True)
                        last_print = elapsed
                    self.reason = thermal_stop(readings)
                    if self.reason:
                        break
                    code = process.poll()
                    if code is not None:
                        self.code = code
                        if code == 0 and elapsed < self.seconds - 2:
                            self.reason = "Stress tool exited before the requested duration."
                        break
                    if self.cancel.is_set():
                        self.reason = "Cancelled by technician."
                        break
                    if elapsed >= self.seconds + 30:
                        self.reason = "Time limit reached."
                        break
                    self.cancel.wait(.25)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.reason = "Stress test error: " + str(error)
        finally:
            try:
                if process is not None:
                    stop_group(process)
                    self.code = process.wait()
            except (OSError, subprocess.SubprocessError) as error:
                self.reason = "Could not confirm stress process termination: " + str(error)
            finally:
                self.finished.set()


def stress_progress_window(monitor):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib, Gio
    if not Gtk.init_check():
        raise RuntimeError("GTK could not connect to the display.")
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopStressTest",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Stress Test")
        window.set_default_size(540, 340)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(20)
        title = Gtk.Label(label="CPU stress test", xalign=0)
        title.add_css_class("title-2")
        outer.append(title)
        outer.append(Gtk.Label(label=f"{monitor.workers} workers • {monitor.load}% target load "
                                     f"• {monitor.seconds // 60} minute(s)", xalign=0, wrap=True))
        metrics = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True, spacing=12)
        values = []
        for label in ("CPU temperature", "Peak temperature", "Stop threshold"):
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            caption = Gtk.Label(label=label, wrap=True)
            caption.add_css_class("dim-label")
            value = Gtk.Label(label="—")
            value.add_css_class("title-1")
            panel.append(caption)
            panel.append(value)
            metrics.append(panel)
            values.append(value)
        values[2].set_text(f"{STRESS_LIMIT:g}°C")
        outer.append(metrics)
        elapsed = Gtk.Label(label="Elapsed: 00:00", xalign=0)
        outer.append(elapsed)
        bar = Gtk.ProgressBar()
        outer.append(bar)
        status = Gtk.Label(label="Starting...", xalign=0, wrap=True)
        outer.append(status)
        cancel = Gtk.Button(label="Cancel test")
        cancel.connect("clicked", monitor.request_cancel)
        outer.append(cancel)

        def close_requested(_window):
            monitor.request_cancel()
            return True

        def tick():
            duration, current, peak = monitor.snapshot
            values[0].set_text("Unavailable" if current is None else f"{current:.1f}°C")
            values[1].set_text(f"{peak:.1f}°C")
            values[0].remove_css_class("error")
            if current is not None and current >= STRESS_LIMIT:
                values[0].add_css_class("error")
            seconds = int(duration)
            elapsed.set_text(f"Elapsed: {seconds // 60:02d}:{seconds % 60:02d} / "
                             f"{monitor.seconds // 60:02d}:00")
            bar.set_fraction(min(1., duration / monitor.seconds))
            stopping = monitor.cancel.is_set() or bool(monitor.reason)
            cancel.set_sensitive(not stopping)
            status.set_text(monitor.reason or ("Stopping — waiting for stress-ng to exit..."
                            if stopping else "Running — monitoring CPU temperature"))
            if monitor.finished.is_set():
                application.quit()
                return False
            return True

        window.connect("close-request", close_requested)
        window.set_child(outer)
        window.present()
        # Let the window be shown before starting the workload.
        def begin():
            monitor.start()
            return False
        GLib.idle_add(begin)
        GLib.timeout_add(250, tick)

    app.connect("activate", activate)
    app.run([])


def run_stress_monitored(command, logpath, seconds, load, workers, initial):
    monitor = StressMonitor(command, logpath, seconds, load, workers, initial)
    previous = {}
    try:
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous[signum] = signal.signal(signum, monitor.request_cancel)
        if graphical():
            try:
                stress_progress_window(monitor)
            except (ImportError, RuntimeError, ValueError, OSError) as error:
                print("Progress window unavailable; showing terminal status: " + str(error),
                      flush=True)
        monitor.start()
        while not monitor.finished.wait(.25):
            pass
    finally:
        if monitor.thread is not None:
            if not monitor.finished.is_set():
                monitor.request_cancel()
            monitor.thread.join()
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return monitor.code, monitor.reason, monitor.snapshot[0], monitor.snapshot[2]


def stress_test():
    temperatures = cpu_temperatures()
    if not temperatures:
        raise RuntimeError("No supported CPU temperature sensor is readable. CPU stress test refused.")
    initial = max(temperatures)
    if initial >= STRESS_LIMIT:
        raise RuntimeError(f"CPU temperature is already at or above the {STRESS_LIMIT:g}°C stop threshold.")
    seconds = choose("Stress Test", "Choose a CPU-only stress test duration.",
                     [(60, "Quick (1 minute)"), (300, "Standard (5 minutes)"),
                      (600, "Extended (10 minutes)")])
    if seconds is None:
        return 0
    load = choose("CPU Load", "Choose the target CPU-worker load. Start low on laptops.",
                  [(25, "Light"), (50, "Moderate"), (75, "Heavy"), (100, "Maximum")])
    if load is None:
        return 0
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    workers = max(1, min(count, 256))
    if not dialog("question", "Stress Test — confirm",
                  f"Load {workers} CPU workers at a {load}% target for {seconds} seconds?\n\n"
                  "Save your work, connect AC power and keep ventilation clear. "
                  f"The test stops at a sampled CPU temperature of {STRESS_LIMIT:g}°C or if CPU sensors disappear. "
                  "Monitoring is best effort, not a hardware safety guarantee. "
                  "The actual CPU load may differ from the target. Use Cancel or Ctrl+C to stop."):
        return 0
    fresh = cpu_temperatures()
    if thermal_stop(fresh):
        raise RuntimeError("CPU temperature is unavailable or already too high.")
    logpath = make_log("cpu-test")
    print("CPU stress test. Log: " + str(logpath), flush=True)
    code, reason, elapsed, peak = run_stress_monitored(
        stress_command(workers, seconds, load), logpath, seconds, load, workers, max(fresh))
    status = "INCOMPLETE" if reason else ("PASS" if code == 0 else "FAIL / TOOL ERROR")
    summary = (f"{status}\n\nCPU workers: {workers}\nTarget load: {load}%\nRequested: {seconds}s\n"
               f"Elapsed: {elapsed:.0f}s\nPeak sampled CPU temperature: {peak:.1f}°C\n"
               f"Stop threshold: {STRESS_LIMIT:g}°C\nExit status: {code}\n"
               + (f"Stopped: {reason}\n" if reason else "") +
               f"\nLog: {logpath}\nA pass applies only to this test interval and selected load.")
    print(summary)
    if graphical():
        dialog("info" if status == "PASS" else "warning", "Stress Test — result", summary)
    return 0 if status == "PASS" else 1


def memory_result(code, output, reason, requested):
    if reason:
        return "INCOMPLETE", reason
    if code < 0:
        return "INCOMPLETE", "Memory tester was interrupted or killed."
    if code & 6:
        return "FAIL", "Memtester reported address or data-pattern errors."
    if code != 0:
        return "INCOMPLETE", "Memory allocation, locking or tool error."
    # Memtester may reduce its allocation when memory is scarce, or
    # continue without mlock. Do not report an unconditional full pass.
    match = re.search(r"got\s+([0-9.]+)MB\s+\((\d+)\s+bytes\),\s*trying mlock\s*\.\.\.\s*locked\.", output, re.I)
    if not match or int(match.group(2)) < requested * 1024 ** 2:
        return "INCOMPLETE", "Requested locked allocation could not be confirmed."
    if not re.search(r"\bDone\.", output):
        return "INCOMPLETE", "Completion marker was not found."
    return "PASS", "No errors reported in the tested allocated memory."


MEMORY_STAGES = (
    "Stuck Address", "Random Value", "Compare XOR", "Compare SUB",
    "Compare MUL", "Compare DIV", "Compare OR", "Compare AND",
    "Sequential Increment", "Solid Bits", "Block Sequential",
    "Checkerboard", "Bit Spread", "Bit Flip", "Walking Ones",
    "Walking Zeroes", "8-bit Writes", "16-bit Writes",
)
STAGE_PATTERN = re.compile(r"(?m)^[ \t]*(" + "|".join(map(re.escape, MEMORY_STAGES)) + r")\s*:")


def memory_log_tail(path):
    # A faulty RAM module can produce enormous logs. Never load the whole
    # file on every GUI refresh, and don't render terminal control characters.
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        stream.seek(max(0, stream.tell() - 16384))
        raw = stream.read().decode("utf-8", errors="replace")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", raw)


def reported_memory_stage(output, previous="Preparing / allocating memory"):
    matches = list(STAGE_PATTERN.finditer(output))
    if matches:
        return matches[-1].group(1)
    if "Loop 1/1:" in output:
        return "Running memory patterns"
    return previous


class MemoryMonitor:
    """Monitor the existing foreground sudo/timeout command without killing
    the sudo supervisor. The privileged watchdog remains the hard time bound."""
    def __init__(self, process, logpath):
        self.process = process
        self.logpath = logpath
        self.started = time.monotonic()
        self.stage = "Preparing / allocating memory"
        self.output = ""
        self.reason = None
        self.cancel_at = None
        self.term_sent = False
        self.last_print = -10
        self.last_stage = None

    def request_cancel(self, *_):
        if self.process.poll() is None and self.reason is None:
            self.reason = "Cancelled by technician."

    def send(self, signum):
        try:
            self.process.send_signal(signum)
        except (ProcessLookupError, PermissionError) as error:
            print("Could not relay cancellation: " + str(error) +
                  ". Waiting for the command or its watchdog to finish.", flush=True)

    def tick(self):
        now = time.monotonic()
        if self.reason and self.process.poll() is None:
            if self.cancel_at is None:
                self.cancel_at = now
                self.send(signal.SIGINT)
            elif now - self.cancel_at >= 5 and not self.term_sent:
                self.term_sent = True
                self.send(signal.SIGTERM)
        try:
            self.output = memory_log_tail(self.logpath)
            self.stage = reported_memory_stage(self.output, self.stage)
        except OSError as error:
            self.output = "Log read unavailable: " + str(error)
        elapsed = int(now - self.started)
        if self.stage != self.last_stage or elapsed - self.last_print >= 10:
            print(f"Memory Test | {elapsed // 60:02d}:{elapsed % 60:02d} | "
                  + ("Stopping..." if self.reason else self.stage), flush=True)
            self.last_stage, self.last_print = self.stage, elapsed
        return self.process.poll() is None


def memory_progress_window(monitor, requested):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib
    if not Gtk.init_check():
        raise RuntimeError("GTK could not connect to the display.")
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopMemoryTest")

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Memory Test")
        window.set_default_size(640, 420)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(20)
        title = Gtk.Label(label="Testing allocated memory", xalign=0)
        title.add_css_class("title-2")
        outer.append(title)
        outer.append(Gtk.Label(label=f"{requested} MiB • One pass • 20-minute time limit", xalign=0))
        elapsed = Gtk.Label(label="Elapsed: 00:00", xalign=0)
        outer.append(elapsed)
        stage = Gtk.Label(label="Last reported stage: Preparing / allocating memory",
                          xalign=0, wrap=True)
        outer.append(stage)
        bar = Gtk.ProgressBar()
        bar.set_pulse_step(.08)
        outer.append(bar)
        explanation = Gtk.Label(label="Test patterns take different amounts of time. "
                                "The activity bar does not represent a completion percentage.",
                                xalign=0, wrap=True)
        explanation.add_css_class("dim-label")
        outer.append(explanation)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_min_content_height(140)
        output = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                              wrap_mode=Gtk.WrapMode.CHAR)
        scroll.set_child(output)
        outer.append(scroll)
        cancel = Gtk.Button(label="Cancel test")
        outer.append(cancel)
        cancel.connect("clicked", monitor.request_cancel)

        def close_requested(_window):
            # Do not close the monitor while a privileged command is running.
            monitor.request_cancel()
            return True

        window.connect("close-request", close_requested)
        window.set_child(outer)

        def tick():
            running = monitor.tick()
            seconds = int(time.monotonic() - monitor.started)
            elapsed.set_text(f"Elapsed: {seconds // 60:02d}:{seconds % 60:02d}")
            stage.set_text("Stopping — waiting for memory tester to exit..." if monitor.reason
                           else "Last reported stage: " + monitor.stage)
            cancel.set_sensitive(not monitor.reason)
            bar.pulse()
            lines = "\n".join(monitor.output.splitlines()[-10:])
            buffer = output.get_buffer()
            buffer.set_text(lines)
            output.scroll_to_iter(buffer.get_end_iter(), 0.0, False, 0.0, 0.0)
            if not running:
                application.quit()
            return running

        window.present()
        GLib.timeout_add(250, tick)

    app.connect("activate", activate)
    app.run([])


def run_memory_monitored(command, logpath, requested):
    """Use GTK when available, falling back to live terminal status."""
    with logpath.open("wb") as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT)
        monitor = MemoryMonitor(process, logpath)
        previous = {}
        try:
            for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                previous[signum] = signal.signal(signum, monitor.request_cancel)
            if graphical():
                try:
                    memory_progress_window(monitor, requested)
                except (ImportError, RuntimeError, ValueError, OSError) as error:
                    print("Progress window unavailable; showing terminal status: " + str(error),
                          flush=True)
            while monitor.tick():
                time.sleep(.25)
        finally:
            if process.poll() is None:
                monitor.request_cancel()
                while monitor.tick():
                    time.sleep(.25)
            for signum, handler in previous.items():
                signal.signal(signum, handler)
        return process.wait(), monitor.reason


def memory_test():
    budget = memory_budget(available_mib())
    options = [(n, f"One pass over {n} MiB of available memory")
               for n in (128, 256, 512, 1024, 2048, 4096) if n <= budget]
    if not options:
        raise RuntimeError("Not enough available RAM for a safe quick memory test.")
    requested = choose("Memory Test", "Choose the amount of available memory to test.", options)
    if requested is None:
        return 0
    if not dialog("question", "Memory Test — confirm",
                  f"Test {requested} MiB of allocated RAM for one pass?\n\n"
                  "Save your work and close other applications. This tests only an allocated region, "
                  "not all physical RAM. A bootable memory test is still needed for full coverage. "
                  "Administrator authentication is required to lock the memory. "
                  "The test has a 20-minute time limit. Use Cancel in the progress window or Ctrl+C."):
        return 0
    if subprocess.run(["sudo", "-v"]).returncode:
        raise RuntimeError("Administrator authentication was cancelled or failed.")
    if requested > memory_budget(available_mib()):
        raise RuntimeError("Available memory has decreased. Choose a smaller amount.")
    logpath = make_log("memory-test")
    print(f"Testing {requested} MiB. See live results with: tail -f {str(logpath)!r}", flush=True)
    # Keep the privileged watchdog and existing allocation checks.
    command = ["sudo", "-n", "--", "/usr/bin/env", "-u", "MEMTESTER_TEST_MASK", "LC_ALL=C",
               "/usr/bin/timeout", "--foreground", "-s", "INT", "-k", "5s", "1200s",
               "/usr/sbin/memtester", str(requested) + "M", "1"]
    code, reason = run_memory_monitored(command, logpath, requested)
    output = logpath.read_text(errors="replace")
    if code == 124 or code == 137:
        reason = "Time limit reached or test was killed."
    status, detail = memory_result(code, output, reason, requested)
    summary = (f"{status}\n\nRequested memory: {requested} MiB\n{detail}\n"
               f"Exit status: {code}\nLog: {logpath}\n\n"
               "This is not a full physical-memory certification.")
    print(output[-6000:])
    print(summary)
    if graphical():
        dialog("info" if status == "PASS" else "warning", "Memory Test — result", summary)
    return 0 if status == "PASS" else 1


def main():
    if os.geteuid() == 0:
        print("Run as your normal user.", file=sys.stderr)
        return 1
    os.umask(0o077)
    tool = sys.argv[1] if len(sys.argv) == 2 else ""
    try:
        if tool == "StressTest":
            return stress_test()
        if tool == "MemoryTest":
            return memory_test()
        return 2
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"{tool}: {error}", file=sys.stderr)
        if graphical():
            dialog("error", tool, str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
