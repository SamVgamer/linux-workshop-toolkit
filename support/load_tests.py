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
import sensor_info as sensors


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


def cpu_temperature_readings(hwmon=Path("/sys/class/hwmon"), thermal=Path("/sys/class/thermal")):
    """Named CPU readings for diagnostic reports; never substitute GPU/SSD sensors."""
    readings = {}
    def text(path):
        try:
            return path.read_text().strip()
        except OSError:
            return ""
    def add(path, label):
        try:
            value = int(path.read_text()) / 1000
            if -10 <= value <= 150:
                key = f"{path.resolve()}:cpu_temperature"
                readings[key] = sensors.Reading(key, label, "cpu_sensor", "°C", value)
        except (OSError, ValueError):
            pass
    for chip in hwmon.glob("hwmon*"):
        name = text(chip / "name").lower()
        if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal",
                    "x86_pkg_temp", "soc_thermal"):
            for path in chip.glob("temp*_input"):
                label = text(path.with_name(path.name.replace("_input", "_label"))) or path.stem
                add(path, f"{name} [{chip.name}] · {label}")
    for zone in thermal.glob("thermal_zone*"):
        name = text(zone / "type").lower()
        if name in ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "cpu", "cpu0-thermal",
                    "cpu1-thermal", "soc_thermal", "soc-thermal"):
            add(zone / "temp", f"{zone.name} · {name}")
    return readings


def cpu_temperatures(hwmon=Path("/sys/class/hwmon"), thermal=Path("/sys/class/thermal")):
    return [reading.value for reading in cpu_temperature_readings(hwmon, thermal).values()]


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


STRESS_LIMIT = 90.0  # Fallback, not a universal CPU rating.
CUSTOM_LIMIT_MAX = 110.0  # Software cutoff ceiling, not a safe operating temperature.
CPU_HW_MONITORS = {"coretemp", "k10temp"}
CPU_THERMAL_ZONES = {"x86_pkg_temp", "cpu-thermal", "cpu_thermal", "cpu",
                     "cpu0-thermal", "cpu1-thermal", "soc_thermal", "soc-thermal"}


def read_value(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def read_int(path):
    try:
        return int(read_value(path))
    except ValueError:
        return None


def reported_cpu_limit(hwmon=Path("/sys/class/hwmon"), thermal=Path("/sys/class/thermal"),
                       critical_only=False):
    """Choose a conservative global ceiling from CPU-specific readable sensors.
    Intel coretemp crit is TjMax; AMD k10temp crit is a hardware thermal
    control threshold. Neither generic max nor unrelated sensors are used.
    A CPU-zone critical trip is a protection threshold, not TjMax: retain
    a 5 C margin below it. Multiple thresholds use the lowest ceiling.
    """
    candidates = []
    # For a custom cutoff, retain protection against reported critical
    # thermal-zone trips without treating CPU TjMax as a mandatory cutoff.
    for chip in (() if critical_only else sorted(hwmon.glob("hwmon*"))):
        name = read_value(chip / "name").lower()
        if name not in CPU_HW_MONITORS:
            continue
        for path in sorted(chip.glob("temp*_input")):
            current = read_int(path)
            critical = read_int(path.with_name(path.name.replace("_input", "_crit")))
            if current is None or not -10000 <= current <= 150000:
                continue
            if critical is not None and 50000 <= critical <= 115000:
                label = read_value(path.with_name(path.name.replace("_input", "_label"))) or path.stem
                kind = "reported TjMax" if name == "coretemp" else "hardware thermal-control threshold"
                candidates.append((min(110., critical / 1000),
                                   f"{name} {label}: {kind} ({critical / 1000:g}°C)"))
    for zone in sorted(thermal.glob("thermal_zone*")):
        name = read_value(zone / "type").lower()
        current = read_int(zone / "temp")
        if name not in CPU_THERMAL_ZONES or current is None or not -10000 <= current <= 150000:
            continue
        for path in sorted(zone.glob("trip_point_*_type")):
            if read_value(path) != "critical":
                continue
            critical = read_int(path.with_name(path.name.replace("_type", "_temp")))
            if critical is not None and 55000 <= critical <= 115000:
                candidates.append((min(110., critical / 1000 - 5),
                                   f"{name}: critical trip {critical / 1000:g}°C minus 5°C margin"))
    if candidates:
        return min(candidates, key=lambda item: item[0])
    return None, "No supported CPU-specific limit exposed by Linux"


def verified_cpu_model_limit(cpuinfo=Path("/proc/cpuinfo")):
    # Exact models only; AMD's published TjMax for these SKUs is 100 C.
    # https://www.amd.com/en/products/processors/laptop/ryzen/7000-series/amd-ryzen-5-7640u.html
    # https://www.amd.com/en/products/processors/laptop/ryzen/7000-series/amd-ryzen-7-7840u.html
    models = set(re.findall(r"^model name\s*:\s*(.+)$", read_value(cpuinfo), re.M))
    if len(models) == 1:
        match = re.search(r"\bAMD Ryzen (?:5 7640U|7 7840U)\b", next(iter(models)), re.I)
        if match:
            return 100., "AMD published TjMax: " + match.group()
    return None, "No verified model-specific entry"


def available_cpus():
    return tuple(sorted(os.sched_getaffinity(0))) if hasattr(os, "sched_getaffinity") else tuple(range(os.cpu_count() or 1))


def parse_cpu_set(raw, allowed):
    """Parse comma-separated IDs or inclusive ranges, bounded by affinity."""
    if not re.fullmatch(r"\s*\d{1,6}(?:\s*-\s*\d{1,6})?(?:\s*,\s*\d{1,6}(?:\s*-\s*\d{1,6})?)*\s*", raw):
        raise ValueError("Use logical CPU IDs or comma-separated ranges, e.g. 0,2,4-7.")
    allowed = set(allowed)
    selected = set()
    for item in raw.split(","):
        parts = [int(x) for x in item.split("-")]
        start, end = parts[0], parts[-1]
        if end < start or end - start >= 256:
            raise ValueError("Invalid CPU range or more than 256 CPUs.")
        for cpu in range(start, end + 1):
            if cpu not in allowed:
                raise ValueError(f"Logical CPU {cpu} is not available to this process.")
            selected.add(cpu)
    if not selected or len(selected) > 256:
        raise ValueError("Select between 1 and 256 available logical CPUs.")
    return tuple(sorted(selected))


def cpu_location(cpu, root=Path("/sys/devices/system/cpu")):
    directory = root / f"cpu{cpu}" / "topology"
    package = read_int(directory / "physical_package_id")
    core = read_int(directory / "core_id")
    die = read_int(directory / "die_id")
    if package is None or core is None or package < 0 or core < 0:
        return None
    return package, die if die is not None and die >= 0 else 0, core


def physical_cpu_set(allowed, root=Path("/sys/devices/system/cpu")):
    chosen = {}
    for cpu in allowed:
        location = cpu_location(cpu, root)
        if location is None:
            return None
        chosen.setdefault(location, cpu)
    return tuple(sorted(chosen.values()))


def choose_cpu_set():
    allowed = available_cpus()
    if not allowed:
        raise RuntimeError("No logical CPUs available.")
    physical = physical_cpu_set(allowed)
    choices = [("All logical CPUs", f"{len(allowed)} available logical CPUs" if len(allowed) <= 256
                else f"First 256 of {len(allowed)} available logical CPUs"),
               ("Single logical CPU", "Pin the test to a specific logical CPU")]
    if physical and len(physical) <= 256:
        choices.append(("Physical cores", f"One logical CPU per reported physical core ({len(physical)})"))
    choices.append(("Custom", "Choose specific logical CPU IDs and ranges"))
    mode = choose("CPU Selection", "Choose which CPU threads to exercise. The test is pinned to this set.", choices)
    if mode is None:
        return None
    if mode == "All logical CPUs":
        return allowed[:256], mode
    if mode == "Physical cores":
        return physical, mode
    if mode == "Single logical CPU":
        options = []
        for cpu in allowed:
            loc = cpu_location(cpu)
            detail = f"Package {loc[0]} · Core {loc[2]}" if loc else "Topology unavailable"
            options.append((cpu, detail))
        selected = choose("Logical CPU", "Select one logical CPU.", options)
        return None if selected is None else ((selected,), mode)
    message = ("Enter logical CPU IDs or ranges, e.g. 0,2,4-7.\nAvailable CPUs: "
               + ", ".join(map(str, allowed)))
    if graphical():
        result = subprocess.run(["zenity", "--entry", "--title=Select logical CPUs",
                                 "--text=" + message], stdout=subprocess.PIPE, text=True)
        if result.returncode:
            return None
        raw = result.stdout.strip()
    else:
        raw = input(message + "\nCPUs: ").strip()
        if not raw:
            return None
    return parse_cpu_set(raw, allowed), mode


def choose_thermal_limit(detected, source, custom_ceiling=CUSTOM_LIMIT_MAX, reference=None):
    automatic = detected if detected is not None else STRESS_LIMIT
    mode = choose("Temperature Limit",
                  f"Automatic cutoff: {automatic:g}°C\n{source}\n"
                  f"Custom software cutoff: up to {custom_ceiling:g}°C. "
                  "The custom cutoff does not change the CPU rating or firmware protections.",
                  [("Automatic", f"{automatic:g}°C" + (" (fallback)" if detected is None else "")),
                   ("Custom", "Enter a temperature appropriate for this CPU")])
    if mode is None:
        return None
    if mode == "Automatic":
        return automatic, source if detected is not None else "90°C fallback; CPU limit unavailable"
    maximum = min(CUSTOM_LIMIT_MAX, custom_ceiling)
    if maximum < 50:
        raise ValueError("Reported critical protection threshold is too low for a custom test.")
    if reference is None:
        reference = detected
    message = (f"Enter a software stop threshold in °C from 50 to {maximum:g}.\n"
               "This is an emergency stop setting, not a target operating temperature. "
               "Keep the CPU within its manufacturer-rated operating range. "
               "Hardware protections remain unchanged.")
    if graphical():
        response = subprocess.run(["zenity", "--entry", "--title=Custom CPU cutoff",
                                   "--text=" + message, "--entry-text=" + f"{automatic:g}"],
                                  stdout=subprocess.PIPE, text=True)
        if response.returncode:
            return None
        raw = response.stdout.strip()
    else:
        raw = input(message + "\nTemperature: ").strip()
        if not raw:
            return None
    if not re.fullmatch(r"\d{2,3}(?:\.\d)?", raw):
        raise ValueError("Enter a numeric temperature in Celsius.")
    limit = float(raw)
    if not 50 <= limit <= maximum:
        raise ValueError(f"Custom cutoff must be between 50 and {maximum:g}°C.")
    caution = ""
    if reference is not None and limit > reference:
        caution = (f"\n\nWARNING: The selected software cutoff exceeds the known "
                   f"thermal reference of {reference:g}°C. This does not make operation "
                   "above that temperature safe. Stop the test if temperatures exceed "
                   "the processor's specified operating range.")
    if not dialog("question", "Confirm CPU cutoff",
                  f"Use {limit:g}°C as the software stop threshold?\n\n{source}"
                  + caution + "\n\nConfirm that you have checked the manufacturer's specification "
                  "and that the cutoff is appropriate. No firmware protections are changed."):
        return None
    return limit, "Technician-selected cutoff"


def cpu_clock_sample(root=Path("/sys/devices/system/cpu/cpufreq"), cpus=None):
    # scaling_cur_freq is often a requested P-state, not actual effective
    # clock speed. Sample each distinct policy once and label it accordingly.
    frequencies = []
    for policy in sorted(root.glob("policy*")):
        if cpus is not None:
            membership = read_value(policy / "affected_cpus") or read_value(policy / "related_cpus")
            try:
                policy_cpus = set(int(value) for value in membership.split())
            except ValueError:
                continue
            if not policy_cpus.intersection(cpus):
                continue
        value = read_int(policy / "scaling_cur_freq")
        if value is not None and 0 < value <= 20000000:
            frequencies.append(value / 1000)
    return sum(frequencies) / len(frequencies) if frequencies else None


def throttle_counters(root=Path("/sys/devices/system/cpu")):
    counters = {}
    for cpu in root.glob("cpu[0-9]*"):
        for name in ("core_throttle_count", "package_throttle_count"):
            path = cpu / "thermal_throttle" / name
            value = read_int(path)
            if value is not None and value >= 0:
                counters[str(path)] = value
    return counters


def throttle_observation(before, after):
    # Package counters can be duplicated on multiple logical CPUs. Do not sum.
    if any(after[key] > value for key, value in before.items() if key in after):
        return "Thermal throttle counter increased"
    if not before or before.keys() != after.keys() or any(after[k] < v for k, v in before.items()):
        return "Unavailable / incomplete counters"
    return "No new events in exposed counters"


def telemetry_text(value, unit):
    return "Unavailable" if value is None else f"{value:.1f}{unit}"


class StressTelemetry:
    def __init__(self, cpus=None, recorder=None):
        self.cpus = cpus
        self.recorder = recorder
        self.reference = None
        self.reference_source = ""
        self.temp_sum = 0.
        self.temp_count = 0
        self.clock_sum = 0.
        self.clock_count = 0
        self.before = {}
        self.last_poll = -1.
        self.snapshot = (None, None, None, "Unavailable / incomplete counters")

    def begin(self):
        self.before = throttle_counters()

    def sample(self, elapsed, temperature, force=False):
        if temperature is not None:
            self.temp_sum += temperature
            self.temp_count += 1
        average = self.temp_sum / self.temp_count if self.temp_count else None
        _, clock, mean_clock, throttle = self.snapshot
        if force or elapsed - self.last_poll >= 1:
            self.last_poll = elapsed
            clock = cpu_clock_sample() if self.cpus is None else cpu_clock_sample(cpus=self.cpus)
            if clock is not None:
                self.clock_sum += clock
                self.clock_count += 1
            mean_clock = self.clock_sum / self.clock_count if self.clock_count else None
            throttle = throttle_observation(self.before, throttle_counters())
            # Preserve a detected event even if a counter later disappears.
            if self.snapshot[3] == "Thermal throttle counter increased":
                throttle = self.snapshot[3]
        self.snapshot = (average, clock, mean_clock, throttle)


def thermal_warning(current, limit):
    return current is not None and limit - 5 <= current < limit


def thermal_notice(current, limit, reference=None):
    if current is None:
        return None
    if current >= limit:
        return f"Software cutoff reached ({limit:g}°C)"
    if reference is not None and current >= reference:
        return f"WARNING — thermal reference reached ({reference:g}°C); stop if outside rated range"
    if thermal_warning(current, min(limit, reference) if reference is not None else limit):
        return "Warning — approaching thermal limit"
    return None


def stress_result_status(code, reason, peak, reference=None):
    if reason:
        if reason.startswith("Reported CPU temperature reached"):
            return "INCOMPLETE — THERMAL CUTOFF"
        return "INCOMPLETE"
    if code != 0:
        return "FAIL / TOOL ERROR"
    if reference is not None and peak >= reference:
        return "PASS — THERMAL WARNING"
    return "PASS"



def stress_command(workers, seconds, load, cpus=None):
    if load not in (25, 50, 75, 100) or seconds not in (60, 300, 600) or not 1 <= workers <= 256:
        raise ValueError("Invalid CPU test settings.")
    command = ["stress-ng", "--cpu", str(workers), "--cpu-load", str(load),
               "--cpu-method", "all", "--verify", "--timeout", str(seconds) + "s",
               "--metrics-brief"]
    if cpus is not None:
        if len(cpus) != workers or len(set(cpus)) != workers or any(type(cpu) is not int or cpu < 0 for cpu in cpus):
            raise ValueError("CPU worker count must match the selected logical CPU set.")
        if not set(cpus).issubset(available_cpus()):
            raise ValueError("Selected CPUs are no longer available.")
        command = ["taskset", "--cpu-list", ",".join(map(str, cpus))] + command
    return command


def thermal_stop(readings, limit=STRESS_LIMIT):
    if not readings:
        return "CPU temperature sensor became unavailable."
    if max(readings) >= limit:
        return f"Reported CPU temperature reached {limit:g}°C."
    return None


class StressMonitor:
    """Independent worker owns the process and temperature checks.
    GTK only reads snapshots, so slow drawing cannot delay the watchdog."""
    def __init__(self, command, logpath, seconds, load, workers, initial,
                 limit=STRESS_LIMIT, limit_source="90°C fallback", telemetry=None):
        self.command = command
        self.logpath = logpath
        self.seconds = seconds
        self.load = load
        self.workers = workers
        self.limit = limit
        self.limit_source = limit_source
        self.telemetry = telemetry if telemetry is not None else StressTelemetry()
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.thread = None
        self.code = -1
        self.reason = None
        self.snapshot = (0., initial, initial)
        if self.telemetry.recorder is not None:
            self.telemetry.recorder.extras = lambda: sensors.summary_readings(
                self.snapshot[1], self.telemetry.snapshot[1])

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
            self.reason = thermal_stop(readings, self.limit)
            if readings:
                self.snapshot = (0., max(readings), max(peak, max(readings)))
                peak = self.snapshot[2]
            if self.reason:
                return
            self.telemetry.begin()
            if self.telemetry.cpus is not None and not set(self.telemetry.cpus).issubset(available_cpus()):
                self.reason = "Selected logical CPUs are no longer available."
                return
            with self.logpath.open("wb") as log:
                start = time.monotonic()
                process = subprocess.Popen(self.command, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True,
                                           env={**os.environ, "LC_ALL": "C"})
                if self.telemetry.recorder is not None:
                    self.telemetry.recorder.start()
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
                    self.reason = thermal_stop(readings, self.limit)
                    if self.reason:
                        # Stop first; nonessential telemetry must not delay a thermal stop.
                        if current is not None:
                            self.telemetry.temp_sum += current
                            self.telemetry.temp_count += 1
                            _, clock, mean_clock, throttle = self.telemetry.snapshot
                            self.telemetry.snapshot = (self.telemetry.temp_sum / self.telemetry.temp_count,
                                                       clock, mean_clock, throttle)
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
                    self.telemetry.sample(elapsed, current)
                    self.cancel.wait(.25)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.reason = "Stress test error: " + str(error)
        finally:
            try:
                if process is not None:
                    stop_group(process)
                    self.code = process.wait()
                    # Read final counters after the load has stopped, without
                    # adding idle-clock or cooldown samples to the averages.
                    average, clock, mean_clock, throttle = self.telemetry.snapshot
                    final = throttle_observation(self.telemetry.before, throttle_counters())
                    if throttle != "Thermal throttle counter increased":
                        self.telemetry.snapshot = (average, clock, mean_clock, final)
            except (OSError, subprocess.SubprocessError) as error:
                self.reason = "Could not confirm stress process termination: " + str(error)
            finally:
                if self.telemetry.recorder is not None:
                    self.telemetry.recorder.stop()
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
        window.set_title("Linux Workshop Toolkit — " + getattr(monitor.telemetry, "title", "CPU Stress Test"))
        window.set_default_size(1030, 820)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(20)
        title = Gtk.Label(label=getattr(monitor.telemetry, "title", "CPU stress test"), xalign=0)
        title.add_css_class("title-2")
        outer.append(title)
        outer.append(Gtk.Label(label=f"{monitor.workers} workers • {monitor.load}% target per worker "
                                     f"• {monitor.seconds}s", xalign=0, wrap=True))
        if monitor.telemetry.cpus is not None:
            outer.append(Gtk.Label(label="Pinned logical CPUs: " + ", ".join(map(str, monitor.telemetry.cpus)),
                                   xalign=0, wrap=True))
        metrics = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True, spacing=12)
        values = []
        for label in ("CPU temperature", "Peak temperature", "Software cutoff"):
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            caption = Gtk.Label(label=label, wrap=True)
            caption.add_css_class("dim-label")
            value = Gtk.Label(label="—")
            value.add_css_class("title-1")
            panel.append(caption)
            panel.append(value)
            metrics.append(panel)
            values.append(value)
        values[2].set_text(f"{monitor.limit:g}°C")
        outer.append(metrics)
        reference = monitor.telemetry.reference
        reference_text = (f"Thermal reference: {reference:g}°C ({monitor.telemetry.reference_source})"
                          if reference is not None else "Thermal reference: Unavailable")
        source = Gtk.Label(label=reference_text + "\nCutoff: " + monitor.limit_source, xalign=0, wrap=True)
        source.add_css_class("dim-label")
        outer.append(source)
        telemetry = Gtk.Label(label="Collecting temperature, clock and throttle samples...",
                              xalign=0, wrap=True)
        outer.append(telemetry)
        graph_refresh = None
        if monitor.telemetry.recorder is not None:
            charts, graph_refresh = sensors.stress_graphs(Gtk, monitor.limit, reference)
            scroll = Gtk.ScrolledWindow(vexpand=True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_child(charts)
            outer.append(scroll)
        last_graph = -1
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
            nonlocal last_graph
            duration, current, peak = monitor.snapshot
            values[0].set_text("Unavailable" if current is None else f"{current:.1f}°C")
            values[1].set_text(f"{peak:.1f}°C")
            values[0].remove_css_class("error")
            values[0].remove_css_class("warning")
            if current is not None and current >= monitor.limit:
                values[0].add_css_class("error")
            elif thermal_notice(current, monitor.limit, reference):
                values[0].add_css_class("warning")
            average, clock, mean_clock, throttle = monitor.telemetry.snapshot
            telemetry.set_text("Average hottest CPU sample: " + telemetry_text(average, "°C") +
                               "\nReported policy clock: " + telemetry_text(clock, " MHz") +
                               "  |  Mean: " + telemetry_text(mean_clock, " MHz") +
                               "\nThermal throttling: " + throttle)
            seconds = int(duration)
            if graph_refresh and seconds != last_graph:
                graph_refresh(monitor.telemetry.recorder.history())
                last_graph = seconds
            elapsed.set_text(f"Elapsed: {seconds // 60:02d}:{seconds % 60:02d} / "
                             f"{monitor.seconds // 60:02d}:{monitor.seconds % 60:02d}")
            bar.set_fraction(min(1., duration / monitor.seconds))
            stopping = monitor.cancel.is_set() or bool(monitor.reason)
            cancel.set_sensitive(not stopping)
            warning = thermal_notice(current, monitor.limit, reference)
            status.remove_css_class("warning")
            if warning and not stopping:
                status.add_css_class("warning")
            status.set_text(monitor.reason or ("Stopping — waiting for workload to exit..."
                            if stopping else warning or "Running — monitoring CPU temperature"))
            if monitor.finished.is_set():
                window.destroy()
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


def run_stress_monitored(command, logpath, seconds, load, workers, initial,
                         limit=STRESS_LIMIT, limit_source="90°C fallback", telemetry=None):
    monitor = StressMonitor(command, logpath, seconds, load, workers, initial,
                            limit, limit_source, telemetry)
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


def stress_report(code, reason, elapsed, peak, telemetry, mode, cpus, seconds, load, limit,
                  limit_source, logpath):
    """Shared final report for the standalone and integrated CPU stress test."""
    workers = len(cpus)
    reference = telemetry.reference
    reference_source = telemetry.reference_source
    recorder = telemetry.recorder
    average, clock, mean_clock, throttle = telemetry.snapshot
    status = stress_result_status(code, reason, peak, reference)
    reference_text = (f"{reference:g}°C ({reference_source})" if reference is not None else "Unavailable")
    thermal_assessment = ("Thermal reference reached or exceeded; cooling requires review."
                          if reference is not None and peak >= reference else
                          "Thermal reference not reached in sampled readings."
                          if reference is not None else "Thermal reference unavailable.")
    frames = recorder.history()
    csv_path = None
    try:
        csv_path = sensors.export_history(frames, "cpu-history")
        export_status = str(csv_path)
    except OSError as error:
        export_status = "Export failed: " + str(error)
    fan_series, total_fans = sensors.series_for(frames, "fan", maximum=256)
    fan_lines = []
    for fan in fan_series:
        _, mean, maximum = sensors.stats(frames, fan.key)
        fan_lines.append(f"{fan.label}: mean {sensors.value_text(mean, 'RPM')}, "
                         f"peak {sensors.value_text(maximum, 'RPM')}")
    fan_summary = "\n".join(fan_lines) or "Fan RPM unavailable"
    summary = (f"{status}\n\nMode: {mode}\nCPU workers: {workers}\nLogical CPUs: {', '.join(map(str, cpus))}\n"
               f"Target load per worker: {load}%\nRequested: {seconds}s\n"
               f"Elapsed: {elapsed:.0f}s\nPeak sampled CPU temperature: {peak:.1f}°C\n"
               f"Average hottest CPU sample: {telemetry_text(average, '°C')}\n"
               f"Mean reported policy clock: {telemetry_text(mean_clock, ' MHz')}\n"
               f"Thermal throttling: {throttle}\n"
               f"Thermal reference: {reference_text}\n{thermal_assessment}\n"
               f"Software cutoff: {limit:g}°C ({limit_source})\nExit status: {code}\n"
               + (f"Stopped: {reason}\n" if reason else "") +
               f"\nFan readings:\n{fan_summary}\n\nCSV sensor history: {export_status}"
               f"\nLog: {logpath}\nA pass applies only to computational stability during this test; it is not a cooling pass.")
    with logpath.open("a", encoding="utf-8") as log:
        log.write("\n\nToolkit summary:\n" + summary + "\n")
    print(summary)
    return status, summary, frames


def stress_test():
    temperatures = cpu_temperatures()
    if not temperatures:
        raise RuntimeError("No supported CPU temperature sensor is readable. CPU stress test refused.")
    initial = max(temperatures)
    detected, source = reported_cpu_limit()
    model_limit, model_source = verified_cpu_model_limit()
    reference = model_limit if model_limit is not None else detected
    reference_source = model_source if model_limit is not None else source
    critical_limit, _ = reported_cpu_limit(critical_only=True)
    custom_ceiling = min(CUSTOM_LIMIT_MAX, critical_limit) if critical_limit is not None else CUSTOM_LIMIT_MAX
    if model_limit is not None and (detected is None or model_limit < detected):
        detected, source = model_limit, model_source
    choice = choose_thermal_limit(detected, source, custom_ceiling, reference)
    if choice is None:
        return 0
    limit, limit_source = choice
    if initial >= limit:
        raise RuntimeError(f"CPU temperature is already at or above the {limit:g}°C stop threshold.")
    seconds = choose("Stress Test", "Choose a CPU-only stress test duration.",
                     [(60, "Quick (1 minute)"), (300, "Standard (5 minutes)"),
                      (600, "Extended (10 minutes)")])
    if seconds is None:
        return 0
    load = choose("CPU Load", "Choose the target CPU-worker load. Start low on laptops.",
                  [(25, "Light"), (50, "Moderate"), (75, "Heavy"), (100, "Maximum")])
    if load is None:
        return 0
    selected = choose_cpu_set()
    if selected is None:
        return 0
    cpus, mode = selected
    workers = len(cpus)
    if not dialog("question", "Stress Test — confirm",
                  f"{mode}: {workers} workers at {load}% target per worker for {seconds} seconds?\n"
                  f"Logical CPUs: {', '.join(map(str, cpus))}\n\n"
                  "Save your work, connect AC power and keep ventilation clear. "
                  f"The test stops at a sampled CPU temperature of {limit:g}°C or if CPU sensors disappear. "
                  f"Limit source: {limit_source}. "
                  "Monitoring is best effort, not a hardware safety guarantee. "
                  "The actual CPU load may differ from the target. Use Cancel or Ctrl+C to stop."):
        return 0
    fresh = cpu_temperatures()
    if thermal_stop(fresh, limit):
        raise RuntimeError("CPU temperature is unavailable or already too high.")
    logpath = make_log("cpu-test")
    print("CPU stress test. Log: " + str(logpath), flush=True)
    recorder = sensors.Recorder(cpus=cpus)
    telemetry = StressTelemetry(cpus=cpus, recorder=recorder)
    telemetry.reference = reference
    telemetry.reference_source = reference_source
    code, reason, elapsed, peak = run_stress_monitored(
        stress_command(workers, seconds, load, cpus), logpath, seconds, load, workers, max(fresh),
        limit, limit_source, telemetry)
    status, summary, frames = stress_report(code, reason, elapsed, peak, telemetry, mode, cpus,
                                             seconds, load, limit, limit_source, logpath)
    if graphical():
        try:
            stress_result_window(status, summary, frames, limit, reference)
        except (ImportError, RuntimeError, ValueError, OSError) as error:
            print("Result window unavailable: " + str(error))
            dialog("info" if status == "PASS" else "warning", "Stress Test — result", summary)
    return 0 if status.startswith("PASS") else 1


def stress_result_window(status, summary, frames, limit, reference=None, title="Stress Test Result",
                         score=None, score_label=None):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gio, Gdk
    if not Gtk.init_check():
        raise RuntimeError("GTK could not connect to the display.")
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopStressResult",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — " + title)
        window.set_default_size(1030, 820)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(20)
        css = Gtk.CssProvider()
        color = "#1672bd" if status in ("PASS", "COMPLETED") else "#c92b35" if status.startswith("FAIL") else "#e4b526"
        fg = "#ffffff" if status in ("PASS", "COMPLETED") or status.startswith("FAIL") else "#191919"
        css.load_from_data((".stress-result { background-color: " + color +
                            "; color: " + fg + "; border-radius: 10px; padding: 14px;"
                            " font-weight: bold; font-size: 24px; }").encode())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        banner = Gtk.Label(label=status)
        banner.add_css_class("stress-result")
        outer.append(banner)
        if score is not None:
            value = Gtk.Label(label=f"{score:,.2f}", selectable=True)
            value.add_css_class("title-1")
            outer.append(value)
            caption = Gtk.Label(label=score_label or "Benchmark score")
            caption.add_css_class("dim-label")
            outer.append(caption)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        overview = "\n".join(line for line in summary.splitlines() if line.startswith((
            "CPU:", "Mode:", "Threads:", "CPU workers:", "Elapsed:", "Target load",
            "Peak sampled CPU temperature:", "Average hottest CPU sample:",
            "Thermal reference:", "Software cutoff:", "Cutoff:", "Stopped:")))
        body.append(Gtk.Label(label=overview, xalign=0, wrap=True, selectable=True))
        charts, refresh = sensors.stress_graphs(Gtk, limit, reference)
        body.append(charts)
        refresh(frames)
        report = Gtk.Expander(label="Full report, settings and log paths")
        report.set_child(Gtk.Label(label=summary, xalign=0, wrap=True, selectable=True))
        body.append(report)
        scroll.set_child(body)
        outer.append(scroll)
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda _: window.close())
        outer.append(close)
        window.set_child(outer)
        window.present()
    app.connect("activate", activate)
    app.run([])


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
    import gui_bridge as bridge
    if bridge.active():
        last=-1.
        try:
            while monitor.tick():
                now=time.monotonic()
                if now-last>=.75:
                    answer=bridge.progress("Testing allocated memory",
                        f"{requested} MiB • One pass • {now-monitor.started:.0f}s elapsed\n"
                        +("Stopping…" if monitor.reason else "Stage: "+monitor.stage)
                        +"\n"+"\n".join(monitor.output.splitlines()[-10:]))
                    if answer.get("cancel") or not answer.get("accepted"):
                        monitor.request_cancel()
                    last=now
                time.sleep(.25)
        except (OSError,ValueError,RuntimeError):
            monitor.request_cancel()
            raise
        return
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
