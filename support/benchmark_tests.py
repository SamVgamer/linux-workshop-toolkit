"""Bounded graphics workloads, monitored benchmarks and reproducible result logs."""
import csv
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

from file_transfer import dialog, graphical, make_log
import load_tests as load
import sensor_info as sensors


RESOLUTIONS = ("1280x720", "1920x1080", "2560x1440", "3840x2160")
SOFTWARE = re.compile(r"llvmpipe|lavapipe|softpipe|swiftshader|software rasterizer", re.I)
RENDER_ERROR = re.compile(r"VK_ERROR_DEVICE_LOST|device lost|GPU hang|GPU reset|GL_OUT_OF_MEMORY|"
                          r"\b(?:error|fatal|failed)\s*:|:\s*(?:failed|unsupported)\b", re.I)


def probe(args, env=None, timeout=15):
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          timeout=timeout, env=env or {**os.environ, "LC_ALL": "C"})


def package_version(name):
    try:
        p = probe(["dpkg-query", "-W", "-f=${Version}", name], timeout=4)
        return p.stdout.strip() if p.returncode == 0 else "Unavailable"
    except (OSError, subprocess.SubprocessError):
        return "Unavailable"


def clean_environment():
    env = {**os.environ, "LC_ALL": "C"}
    # Don't silently inherit a previous offload/software override. Driver
    # installation and compositor settings themselves are left untouched.
    for name in ("DRI_PRIME", "LIBGL_ALWAYS_SOFTWARE", "MESA_LOADER_DRIVER_OVERRIDE",
                 "__NV_PRIME_RENDER_OFFLOAD", "__GLX_VENDOR_LIBRARY_NAME",
                 "__VK_LAYER_NV_optimus", "VK_INSTANCE_LAYERS", "VK_DEVICE_SELECT",
                 "MESA_VK_DEVICE_SELECT", "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE"):
        env.pop(name, None)
    return env


@dataclass(frozen=True)
class GPU:
    name: str
    uuid: str
    vendor: int
    device: int
    driver: str
    kind: str
    pci: Path


def parse_vulkan_devices(output):
    result = []
    for block in re.split(r"(?m)^\s*GPU\d+:\s*$", output)[1:]:
        fields = dict(re.findall(r"(?m)^\s*(\w+)\s*=\s*(.*?)\s*$", block))
        kind = fields.get("deviceType", "")
        name = fields.get("deviceName", "")
        uid = fields.get("deviceUUID", "").replace("-", "").lower()
        if kind not in ("PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU", "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU"):
            continue
        if not name or SOFTWARE.search(name) or not re.fullmatch(r"[0-9a-f]{32}", uid):
            continue
        try:
            vendor, device = int(fields["vendorID"], 16), int(fields["deviceID"], 16)
        except (KeyError, ValueError):
            continue
        result.append((name, uid, vendor, device, fields.get("driverInfo") or
                       fields.get("driverName") or "Unknown driver", kind))
    return result


def physical_devices(root=Path("/sys/bus/pci/devices")):
    result = []
    for path in sorted(root.glob("*")):
        try:
            cls = int(sensors.text(path / "class"), 16)
            vendor = int(sensors.text(path / "vendor"), 16)
            device = int(sensors.text(path / "device"), 16)
        except ValueError:
            continue
        if cls >> 16 == 3:
            result.append((vendor, device, path))
    return result


def match_devices(vulkan, pci):
    result = []
    for name, uid, vendor, device, driver, kind in vulkan:
        matches = [path for v, d, path in pci if (v, d) == (vendor, device)]
        # Never guess which identical card owns a sensor. Also refuse a UUID
        # that appears under multiple ICDs because vkmark could choose either.
        if len(matches) != 1 or sum(row[1] == uid for row in vulkan) != 1:
            continue
        result.append(GPU(name, uid, vendor, device, driver, kind, matches[0]))
    return result


def discover_gpus():
    p = probe(["vulkaninfo", "--summary"], clean_environment(), 25)
    if p.returncode:
        raise RuntimeError("Vulkan device discovery failed:\n" + p.stderr[-1600:])
    return match_devices(parse_vulkan_devices(p.stdout), physical_devices())


def pick_gpu():
    devices = discover_gpus()
    if not devices:
        raise RuntimeError("No unambiguously matched hardware Vulkan GPU and PCI device. "
                           "Software renderers and ambiguous identical cards are excluded.")
    choice = load.choose("Graphics device", "Select the GPU to test.", [
        (i + 1, f"{gpu.name} | {gpu.pci.name} | " +
         ("Integrated" if "INTEGRATED" in gpu.kind else "Dedicated"))
        for i, gpu in enumerate(devices)])
    return devices[choice-1] if choice is not None else None


def nvidia_readings(gpu):
    if gpu.vendor != 0x10de or not shutil.which("nvidia-smi"):
        return {}
    fields = ("temperature.gpu", "utilization.gpu", "memory.used", "memory.total",
              "clocks.gr", "power.draw", "fan.speed")
    try:
        p = probe(["nvidia-smi", "-i", gpu.pci.name, "--query-gpu=" + ",".join(fields),
                   "--format=csv,noheader,nounits"], timeout=1.5)
        rows = list(csv.reader(p.stdout.splitlines()))
        if p.returncode or len(rows) != 1 or len(rows[0]) != len(fields):
            return {}
    except (OSError, subprocess.SubprocessError):
        return {}
    result = {}
    for field, raw, group, unit in zip(fields, rows[0],
        ("gpu_temp", "gpu_usage", "gpu_memory", "gpu_memory_total", "gpu_clock", "gpu_power", "gpu_fan_pct"),
        ("°C", "%", "MiB", "MiB", "MHz", "W", "%")):
        try:
            value = float(raw.strip())
            if not math.isfinite(value) or value < 0 or (group == "gpu_temp" and value > 150) or (unit == "%" and value > 100):
                value = None
        except ValueError:
            value = None
        key = gpu.pci.name + ":nvidia:" + field
        result[key] = sensors.Reading(key, field, group, unit, value)
    return result


def gpu_readings(gpu):
    result = {}
    for key, r in sensors.hwmon_readings(gpu.pci / "hwmon").items():
        group = {"temperature": "gpu_temp", "fan": "gpu_fan", "frequency": "gpu_clock",
                 "power": "gpu_power"}.get(r.group)
        if group:
            value = r.value
            if group == "gpu_temp" and value is not None and not 0 <= value <= 150:
                value = None
            result[key] = sensors.Reading(key, r.label, group, r.unit, value)
    for name, label, group, unit, div in (
        ("gpu_busy_percent", "GPU activity", "gpu_usage", "%", 1),
        ("mem_info_vram_used", "VRAM used", "gpu_memory", "MiB", 1048576),
        ("mem_info_vram_total", "VRAM total", "gpu_memory_total", "MiB", 1048576)):
        path = gpu.pci / name
        if path.exists():
            raw = sensors.integer(path)
            value = raw / div if raw is not None and raw >= 0 else None
            if group == "gpu_usage" and value is not None and value > 100:
                value = None
            key = str(path)
            result[key] = sensors.Reading(key, label, group, unit, value)
    result.update(nvidia_readings(gpu))
    return result


def gpu_limits(readings, gpu, requested=None):
    result = {}
    for key, reading in readings.items():
        if reading.group != "gpu_temp" or reading.value is None:
            continue
        label = reading.label.lower()
        # A GPU edge sensor and junction sensor are not interchangeable.
        limit = 100. if any(word in label for word in ("junction", "hotspot", "mem")) else 85.
        if requested is not None:
            limit = requested
        if not key.startswith(gpu.pci.name + ":nvidia:"):
            base, channel = key.rsplit(":", 1)
            for suffix, margin in (("_crit", 0), ("_emergency", 5)):
                threshold = sensors.integer(Path(base) / channel.replace("_input", suffix))
                if threshold is not None and 50000 <= threshold <= 150000:
                    limit = min(limit, threshold / 1000 - margin)
        result[key] = limit
    return result


def temperature_stop(readings, limits):
    if not limits:
        return "No readable selected-GPU temperature sensor."
    for key, limit in limits.items():
        reading = readings.get(key)
        if reading is None or reading.value is None:
            return "Selected GPU temperature sensor became unavailable."
        if reading.value >= limit:
            return f"Thermal cutoff: {reading.label} reached {reading.value:g}°C (limit {limit:g}°C)."
    return None


def gl_identity(gpu, env):
    if not os.environ.get("DISPLAY"):
        raise RuntimeError("OpenGL mode currently requires X11 or XWayland.")
    p = probe(["glxinfo", "-B"], env)
    renderer = re.search(r"(?m)^OpenGL renderer string:\s*(.+)$", p.stdout)
    vendor = re.search(r"(?m)^\s*Vendor:.*\(0x([0-9a-f]+)\)\s*$", p.stdout, re.I)
    device = re.search(r"(?m)^\s*Device:.*\(0x([0-9a-f]+)\)\s*$", p.stdout, re.I)
    if (p.returncode or not renderer or SOFTWARE.search(renderer.group(1)) or
            not re.search(r"(?im)^\s*Accelerated:\s*yes\s*$", p.stdout) or not vendor or not device or
            (int(vendor.group(1), 16), int(device.group(1), 16)) != (gpu.vendor, gpu.device)):
        raise RuntimeError("OpenGL GPU identity could not be verified through Mesa GLX. "
                           "Use Vulkan for this device.")
    return renderer.group(1).strip()


def parse_vkmark_devices(output):
    """vkmark 2025.01 calls pipelineCacheUUID 'Device UUID'.
    This is not VkPhysicalDeviceIDProperties.deviceUUID.
    Parse its own list, including hardware identity, rather than guessing.
    """
    rows = []
    for block in re.split(r"(?im)^[ \t]*Vendor ID:[ \t]*", output)[1:]:
        vendor = re.match(r"0x([0-9a-f]+)", block, re.I)
        device = re.search(r"(?im)^[ \t]*Device ID:[ \t]*0x([0-9a-f]+)[ \t]*$", block)
        name = re.search(r"(?im)^[ \t]*Device Name:[ \t]*(.+)$", block)
        uid = re.search(r"(?im)^[ \t]*Device UUID:[ \t]*([0-9a-f]{32})[ \t]*$", block)
        if vendor and device and name and uid:
            rows.append((int(vendor.group(1), 16), int(device.group(1), 16),
                         name.group(1).strip(), uid.group(1).lower()))
    return rows


def vkmark_uuid(gpu, env):
    p = probe(["vkmark", "--list-devices"], env, 25)
    if p.returncode:
        detail = (p.stderr + "\n" + p.stdout).strip()[-1800:]
        raise RuntimeError("vkmark could not list devices. Version 2025.01 or newer is required "
                           "for explicit GPU selection.\n" + detail)
    rows = parse_vkmark_devices(p.stdout + "\n" + p.stderr)
    matches = [row for row in rows if row[:3] == (gpu.vendor, gpu.device, gpu.name)]
    if len(matches) != 1 or SOFTWARE.search(matches[0][2]):
        raise RuntimeError("vkmark does not report a unique matching hardware GPU: " +
                           gpu.name + "\n" + (p.stdout + "\n" + p.stderr).strip()[-1800:])
    uid = matches[0][3]
    if sum(row[3] == uid for row in rows) != 1:
        raise RuntimeError("vkmark pipeline cache UUID is ambiguous. Refusing to select a different GPU.")
    return uid


def gpu_command(gpu, api, resolution, repeat=False):
    if resolution not in RESOLUTIONS or api not in ("Vulkan", "OpenGL"):
        raise ValueError("Invalid graphics workload.")
    env = clean_environment()
    if api == "Vulkan":
        # vkmark selects by pipelineCacheUUID, not vulkaninfo deviceUUID.
        expected = vkmark_uuid(gpu, env)
        args = ["vkmark", "--use-device", expected, "--size", resolution,
                "--winsys", "wayland" if env.get("WAYLAND_DISPLAY") else "xcb",
                "--present-mode", "mailbox"]
    else:
        if repeat:
            raise ValueError("Continuous stress uses Vulkan only.")
        env["DRI_PRIME"] = "pci-" + gpu.pci.name.replace(":", "_").replace(".", "_")
        expected = gl_identity(gpu, env)
        args = ["glmark2", "--size", resolution, "--off-screen"]
    if repeat:
        args.append("--run-forever")
    return args, env, expected


def output_identity(output, api, expected, gpu=None):
    if api == "Vulkan":
        match = re.search(r"(?im)^\s*Device UUID:\s*([0-9a-f-]+)\s*$", output)
        if not match or match.group(1).replace("-", "").lower() != expected:
            return False
        if gpu is None:
            return True
        return any(row == (gpu.vendor, gpu.device, gpu.name, expected)
                   for row in parse_vkmark_devices(output))
    match = re.search(r"(?im)^\s*GL_RENDERER:\s*(.+)$", output)
    return bool(match and not SOFTWARE.search(match.group(1)) and match.group(1).strip() == expected)


def gpu_score(output, api):
    tool = "vkmark" if api == "Vulkan" else "glmark2"
    values = re.findall(r"(?im)^\s*" + tool + r" Score:\s*(\d+)\s*$", output)
    return int(values[-1]) if values and int(values[-1]) > 0 else None


def backend_diagnostic(output):
    # Show actual backend messages, not just the subprocess return code.
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    errors = [line for line in lines if RENDER_ERROR.search(line)]
    return "\n".join(errors[-12:] or lines[-12:])[-2000:] or "No renderer output."


def cpu_score(output):
    matches = re.findall(r"(?im)^\s*events per second:\s*(\d+(?:\.\d+)?)\s*$", output)
    return float(matches[-1]) if matches and float(matches[-1]) > 0 else None


def classify_gpu(output, api, expected, repeat, completed, code, reason, gpu=None):
    if reason:
        return "INCOMPLETE — " + reason, None
    if RENDER_ERROR.search(output):
        return "FAIL / RENDER ERROR", None
    if not completed or (not repeat and code != 0):
        return "INCOMPLETE — workload exited early or failed", None
    if not output_identity(output, api, expected, gpu):
        return "INCOMPLETE — renderer identity not confirmed", None
    if not re.search(r"(?i)\bFPS:\s*[1-9]\d*", output):
        return "INCOMPLETE — no completed rendering scene", None
    if repeat:
        return "COMPLETED — NO REPORTED RENDER ERRORS", None
    score = gpu_score(output, api)
    return ("COMPLETED", score) if score is not None else ("INCOMPLETE — score unavailable", None)


def cpu_policy():
    detected, source = load.reported_cpu_limit()
    model, model_source = load.verified_cpu_model_limit()
    reference = model if model is not None else detected
    reference_source = model_source if model is not None else source
    if model is not None and (detected is None or model < detected):
        detected, source = model, model_source
    critical, _ = load.reported_cpu_limit(critical_only=True)
    ceiling = min(load.CUSTOM_LIMIT_MAX, critical) if critical is not None else load.CUSTOM_LIMIT_MAX
    return detected, source, reference, reference_source, ceiling


def hottest(readings, group):
    return max((r for r in readings.values() if r.group == group and r.value is not None),
               key=lambda r: r.value, default=None)


class GraphicsRun:
    def __init__(self, gpu, command, env, expected, api, limits, seconds, repeat, logpath,
                 cpu_limit=None, cpu_reference=None, cpu_limit_source=None, cpu_reference_source=None):
        self.gpu, self.command, self.env, self.expected, self.api = gpu, command, env, expected, api
        self.limits, self.seconds, self.repeat, self.logpath = limits, seconds, repeat, logpath
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.thread = None
        self.frames = ()
        self.elapsed = 0.
        self.code = -1
        self.reason = None
        self.completed = False
        self.current = {}
        self.cpu_current = {}
        self.cpu_peak = None
        self.cpu_total = 0.
        self.cpu_count = 0
        self.gpu_peak = {}
        self.gpu_total = {}
        self.gpu_count = {}
        self.sampled = False
        if cpu_limit is None:
            detected, source, cpu_reference, cpu_reference_source, _ = cpu_policy()
            cpu_limit = detected if detected is not None else load.STRESS_LIMIT
            cpu_limit_source = source if detected is not None else "90°C fallback"
        self.cpu_limit = cpu_limit
        self.cpu_reference = cpu_reference
        self.cpu_limit_source = cpu_limit_source or "Selected CPU cutoff"
        self.cpu_reference_source = cpu_reference_source or ""
        # Record the selected-device readings the watchdog sees, without
        # independently repeating expensive nvidia-smi queries.
        self.recorder = sensors.Recorder(extras=self.snapshot_readings)

    def snapshot_readings(self):
        readings = {**self.current, **self.cpu_current}
        cpu = hottest(readings, "cpu_sensor")
        key = "summary:cpu_temp"
        readings[key] = sensors.Reading(key, "Hottest sampled CPU", "cpu_temp", "°C",
                                        cpu.value if cpu is not None else None)
        return readings

    def sample(self):
        self.current = gpu_readings(self.gpu)
        self.cpu_current = load.cpu_temperature_readings()
        self.sampled = True
        cpu = hottest(self.cpu_current, "cpu_sensor")
        if cpu is not None:
            self.cpu_peak = cpu.value if self.cpu_peak is None else max(self.cpu_peak, cpu.value)
            self.cpu_total += cpu.value
            self.cpu_count += 1
        for key, r in self.current.items():
            if r.group == "gpu_temp" and r.value is not None:
                self.gpu_peak[key] = max(self.gpu_peak.get(key, r.value), r.value)
                self.gpu_total[key] = self.gpu_total.get(key, 0.) + r.value
                self.gpu_count[key] = self.gpu_count.get(key, 0) + 1
        reason = temperature_stop(self.current, self.limits)
        if reason:
            return reason
        if cpu is None:
            return "CPU temperature sensors unavailable; graphics workload cannot be monitored."
        if cpu.value >= self.cpu_limit:
            return (f"CPU thermal cutoff: {cpu.label} reached {cpu.value:g}°C "
                    f"(limit {self.cpu_limit:g}°C).")
        return None

    def request_cancel(self, *_):
        self.cancel.set()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, name="lwt-gpu-watchdog")
            self.thread.start()

    def run(self):
        process = None
        try:
            self.reason = self.sample()
            if self.reason or self.cancel.is_set():
                self.reason = self.reason or "Cancelled"
                return
            if (self.gpu.vendor, self.gpu.device, self.gpu.pci) not in physical_devices():
                self.reason = "GPU identity changed"
                return
            start = time.monotonic()
            with self.logpath.open("wb") as log:
                process = subprocess.Popen(self.command, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True, env=self.env)
                self.recorder.start()
                last_print = -5
                while True:
                    self.reason = self.sample()
                    self.elapsed = time.monotonic() - start
                    if self.reason:
                        break
                    if self.cancel.is_set():
                        self.reason = "Cancelled"
                        break
                    code = process.poll()
                    if code is not None:
                        self.completed = not self.repeat and code == 0
                        if not self.completed:
                            self.reason = f"Rendering process exited early (status {code})"
                        break
                    if self.elapsed >= self.seconds:
                        if self.repeat:
                            self.completed = True
                        else:
                            self.reason = "Benchmark exceeded time limit"
                        break
                    with self.logpath.open("rb") as reader:
                        reader.seek(0, os.SEEK_END)
                        reader.seek(max(0, reader.tell()-16384))
                        tail = reader.read().decode("utf-8", errors="replace")
                    if re.search(r"VK_ERROR_DEVICE_LOST|device lost|GPU hang|GPU reset|GL_OUT_OF_MEMORY", tail, re.I):
                        self.reason = "Renderer reported a device or memory error"
                        break
                    if self.elapsed - last_print >= 5:
                        values = ", ".join(f"{r.label}: {r.value:g}°C" for r in self.current.values()
                                           if r.group == "gpu_temp" and r.value is not None)
                        cpu = hottest(self.cpu_current, "cpu_sensor")
                        print(f"{self.elapsed:.0f}s | CPU: {cpu.value:g}°C | {values}", flush=True)
                        last_print = self.elapsed
                    self.cancel.wait(.5)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.reason = str(error)
        finally:
            try:
                if process is not None:
                    load.stop_group(process)
                    self.code = process.wait()
            except (OSError, subprocess.SubprocessError) as error:
                self.reason = "Process termination could not be confirmed: " + str(error)
            finally:
                self.recorder.stop()
                frames = self.recorder.history()
                # Include the exact final watchdog sample, including a
                # cutoff-triggering temperature between normal CSV ticks.
                if self.sampled:
                    stamp = max(self.elapsed, frames[-1][0] if frames else 0.)
                    frames += ((stamp, self.snapshot_readings()),)
                self.frames = frames
                self.finished.set()


GPU_CHARTS = (
    ("GPU temperatures (°C)", "gpu_temp", "°C"),
    ("GPU utilisation (%)", "gpu_usage", "%"),
    ("CPU temperature (°C)", "cpu_temp", "°C"),
    ("Total CPU utilisation (%)", "usage", "%"),
    ("GPU clock (MHz)", "gpu_clock", "MHz"),
    ("Reported GPU / board power (W)", "gpu_power", "W"),
    ("VRAM used (MiB)", "gpu_memory", "MiB"),
    ("Selected GPU fan (RPM)", "gpu_fan", "RPM"),
    ("Selected GPU fan duty (%)", "gpu_fan_pct", "%"),
    ("Other reported fans (RPM)", "fan", "RPM"),
)


def available_gpu_charts(frames):
    """A measured zero is valid; a missing or unavailable sensor is not."""
    groups = {r.group for _, readings in frames for r in readings.values()
              if r.value is not None and math.isfinite(r.value)}
    return tuple(group for _, group, _ in GPU_CHARTS if group in groups)


def gpu_charts(Gtk, cpu_limit=None, cpu_reference=None, gpu_cutoff=None):
    grid = Gtk.Grid(column_spacing=14, row_spacing=14, column_homogeneous=True)
    placeholder = Gtk.Label(label="No supported sensor readings yet", xalign=0, wrap=True)
    placeholder.add_css_class("dim-label")
    grid.attach(placeholder, 0, 0, 2, 1)
    panels = {group: sensors.graph_panel(Gtk, title, group, unit,
              cpu_limit if group == "cpu_temp" else gpu_cutoff if group == "gpu_temp" else None,
              cpu_reference if group == "cpu_temp" else None)
              for title, group, unit in GPU_CHARTS}
    active = ()

    def refresh(frames):
        nonlocal active
        groups = available_gpu_charts(frames)
        if groups != active:
            if not active:
                grid.remove(placeholder)
            for group in active:
                grid.remove(panels[group][0])
            for i, group in enumerate(groups):
                span = 2 if i == len(groups)-1 and len(groups) % 2 else 1
                grid.attach(panels[group][0], i % 2, i // 2, span, 1)
            if not groups:
                grid.attach(placeholder, 0, 0, 2, 1)
            active = groups
        for group in active:
            panels[group][1](frames)
    return grid, refresh


def gpu_window(run=None, frames=(), summary=None, overview=None, score=None, score_label=None,
               diagnostic=None, cpu_limit=None, cpu_reference=None, gpu_cutoff=None, metrics=()):
    import gui_bridge as bridge
    if bridge.active():
        def specs(cutoff,reference,gpu_limit):
            return [(title,group,unit,cutoff if group=="cpu_temp" else gpu_limit if group=="gpu_temp" else None,
                     reference if group=="cpu_temp" else None) for title,group,unit in GPU_CHARTS]
        if run is not None:
            charts=specs(run.cpu_limit,run.cpu_reference,common_gpu_cutoff(run.limits))
            def snapshot():
                cpu=hottest(run.cpu_current,"cpu_sensor")
                value=cpu.value if cpu is not None else None
                detail=f"{run.gpu.name} • {run.api} • {run.elapsed:.0f}s elapsed\n"
                detail+=f"CPU: {sensors.value_text(value,'°C')} / {run.cpu_limit:g}°C cutoff\n"
                detail+="\n".join(f"{r.label}: {sensors.value_text(r.value,'°C')} / {limit:g}°C cutoff"
                    for key,limit in run.limits.items() if (r:=run.current.get(key)) is not None)
                warning=load.thermal_notice(value,run.cpu_limit,run.cpu_reference)
                if warning: detail+="\n"+warning
                if run.reason: detail+="\n"+run.reason
                return {"detail":detail,"charts":charts,"frames":run.recorder.history(),
                        "fraction":min(1.,run.elapsed/run.seconds) if run.repeat else None}
            return bridge.monitor(run,"GPU workload",snapshot)
        cards=list(metrics)
        if score is not None:
            cards.insert(0,(score_label or "Benchmark score",f"{score:,}"))
        return bridge.report("GPU Test",summary or "",status=summary.splitlines()[0],
                             sections=[("Workload",[("Settings",overview or ""),("Diagnostic",diagnostic or "See full report")])],
                             metrics=cards,charts=specs(cpu_limit,cpu_reference,gpu_cutoff),frames=frames)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib, Gio, Gdk
    if not Gtk.init_check():
        raise RuntimeError("GTK display unavailable.")
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopGraphics",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("GPU Test — " + ("live" if run else "result"))
        window.set_default_size(980, 780)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(16)
        title = Gtk.Label(label=run.gpu.name if run else summary.splitlines()[0], wrap=True)
        title.add_css_class("title-1")
        if not run:
            status = summary.splitlines()[0]
            background = "#c92b35" if status.startswith("FAIL") else "#1672bd" if status.startswith("COMPLETED") and "WARNING" not in status else "#e4b526"
            foreground = "#191919" if background == "#e4b526" else "#ffffff"
            css = Gtk.CssProvider()
            css.load_from_data((".gpu-result-banner { background-color: " + background +
                                "; color: " + foreground + "; border-radius: 10px;"
                                " padding: 12px; font-weight: bold; }").encode())
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            title.add_css_class("gpu-result-banner")
        else:
            title.set_xalign(0)
        outer.append(title)
        if not run and score is not None:
            score_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            value = Gtk.Label(label=f"{score:,}", selectable=True)
            value.add_css_class("title-1")
            caption = Gtk.Label(label=score_label or "Benchmark score")
            caption.add_css_class("dim-label")
            score_box.append(value)
            score_box.append(caption)
            outer.append(score_box)
        detail = Gtk.Label(label="", xalign=0, wrap=True, selectable=True)
        if run:
            outer.append(detail)
        charts, refresh = gpu_charts(Gtk, run.cpu_limit if run else cpu_limit,
                                    run.cpu_reference if run else cpu_reference,
                                    common_gpu_cutoff(run.limits) if run else gpu_cutoff)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        if not run:
            content.append(Gtk.Label(label=overview or summary, xalign=0, wrap=True, selectable=True))
            if metrics:
                cards = Gtk.Grid(column_spacing=12, row_spacing=10, column_homogeneous=True)
                for i, (label, text) in enumerate(metrics):
                    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    caption = Gtk.Label(label=label, wrap=True)
                    caption.add_css_class("dim-label")
                    value = Gtk.Label(label=text, selectable=True)
                    value.add_css_class("title-2")
                    box.append(caption)
                    box.append(value)
                    cards.attach(box, i % 3, i // 3, 1, 1)
                content.append(cards)
            if diagnostic:
                error = Gtk.Label(label=diagnostic, xalign=0, wrap=True, selectable=True)
                error.add_css_class("warning")
                content.append(error)
        content.append(charts)
        if not run:
            report = Gtk.Expander(label="Full report, settings and log paths")
            report.set_child(Gtk.Label(label=summary, xalign=0, wrap=True, selectable=True))
            content.append(report)
            refresh(frames)
        scroll.set_child(content)
        outer.append(scroll)
        progress = Gtk.ProgressBar()
        if run:
            outer.append(progress)
        button = Gtk.Button(label="Cancel test" if run else "Close")
        outer.append(button)
        if run:
            button.connect("clicked", run.request_cancel)
            def close_requested(_):
                run.request_cancel()
                return True
            window.connect("close-request", close_requested)
            def tick():
                temperatures = []
                for key, limit in run.limits.items():
                    reading = run.current.get(key)
                    if reading:
                        temperatures.append(f"{reading.label}: {sensors.value_text(reading.value, '°C')} / {limit:g}°C cutoff")
                cpu = hottest(run.cpu_current, "cpu_sensor")
                cpu_value = cpu.value if cpu is not None else None
                cpu_line = (f"CPU: {sensors.value_text(cpu_value, '°C')} / {run.cpu_limit:g}°C cutoff"
                            + (f" ({run.cpu_reference:g}°C reference)" if run.cpu_reference is not None else ""))
                warning = load.thermal_notice(cpu_value, run.cpu_limit, run.cpu_reference)
                detail.set_text(f"{run.elapsed:.0f}s elapsed • {run.api}\n" + cpu_line + "\n" +
                                "\n".join(temperatures) + ("\n" + warning if warning else "") +
                                ("\nStopping: " + run.reason if run.reason else ""))
                refresh(run.recorder.history())
                if run.repeat:
                    progress.set_fraction(min(1., run.elapsed / run.seconds))
                else:
                    progress.pulse()
                if run.finished.is_set():
                    window.destroy()
                    application.quit()
                    return False
                return True
            GLib.timeout_add(1000, tick)
        else:
            button.connect("clicked", lambda _: window.close())
        window.set_child(outer)
        window.present()
        if run:
            GLib.idle_add(lambda: (run.start(), False)[1])
    app.connect("activate", activate)
    app.run([])


def run_graphics(run):
    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous[sig] = signal.signal(sig, run.request_cancel)
        if graphical():
            try:
                gpu_window(run=run)
            except (ImportError, RuntimeError, OSError, ValueError) as error:
                print("GUI unavailable: " + str(error), flush=True)
        run.start()
        while not run.finished.wait(.25):
            pass
    finally:
        if run.thread is not None:
            if not run.finished.is_set():
                run.request_cancel()
            run.thread.join()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def common_gpu_cutoff(limits):
    values = set(limits.values())
    return next(iter(values)) if len(values) == 1 else None


def graphics_test(repeat):
    if not graphical():
        raise RuntimeError("A graphical desktop session is required.")
    gpu = pick_gpu()
    if gpu is None:
        return 0
    api = "Vulkan" if repeat else load.choose("Graphics API", "Choose a benchmark backend.",
                                               [("Vulkan", "vkmark"), ("OpenGL", "glmark2 / verified Mesa GLX")])
    if api is None:
        return 0
    resolution = load.choose("Resolution", "Select rendering resolution (workload, not a fixed GPU load percentage).",
                             [(r, r) for r in RESOLUTIONS])
    if resolution is None:
        return 0
    seconds = load.choose("Duration", "Select continuous rendering test duration.",
                          [(60, "1 minute"), (300, "5 minutes"), (600, "10 minutes")]) if repeat else 600
    if seconds is None:
        return 0
    current = gpu_readings(gpu)
    if not any(r.group == "gpu_temp" and r.value is not None for r in current.values()):
        raise RuntimeError("Selected GPU temperature is unavailable. Monitored graphics testing is not supported.")
    mode = load.choose("GPU temperature cutoff", "Automatic uses conservative per-sensor thresholds. "
                       "Custom selects a software cutoff, still bounded by exposed critical protection.",
                       [("Automatic", "Per-sensor default"), ("Custom", "Enter a verified cutoff")])
    if mode is None:
        return 0
    requested = None
    if mode == "Custom":
        p = subprocess.run(["zenity", "--entry", "--title=GPU cutoff",
                   "--text=Enter a verified GPU cutoff in Celsius, 50 to 110. Do not exceed the rated range."],
                   stdout=subprocess.PIPE, text=True)
        if p.returncode:
            return 0
        try:
            requested = float(p.stdout.strip())
        except ValueError:
            raise ValueError("Invalid GPU cutoff.") from None
        if not math.isfinite(requested) or not 50 <= requested <= 110:
            raise ValueError("GPU cutoff must be between 50 and 110°C.")
    limits = gpu_limits(current, gpu, requested)
    reason = temperature_stop(current, limits)
    if reason:
        raise RuntimeError(reason)
    detected, source, reference, reference_source, ceiling = cpu_policy()
    cpu_choice = load.choose_thermal_limit(detected, "CPU cutoff for graphics workload: " + source,
                                           ceiling, reference)
    if cpu_choice is None:
        return 0
    cpu_limit, cpu_limit_source = cpu_choice
    if not load.cpu_temperature_readings():
        raise RuntimeError("Readable CPU temperature sensors required for monitored graphics tests.")
    command, env, expected = gpu_command(gpu, api, resolution, repeat)
    tool = "vkmark" if api == "Vulkan" else "glmark2-x11"
    cutoff_text = "\n".join(f"{current[key].label}: {limit:g}°C" for key, limit in limits.items())
    cutoff_text += f"\nCPU: {cpu_limit:g}°C ({cpu_limit_source})"
    if reference is not None:
        cutoff_text += f"\nCPU thermal reference: {reference:g}°C ({reference_source})"
    if not dialog("question", "Graphics test — confirm",
                  f"{gpu.name}\n{api} · {resolution}\n"
                  + (f"Continuous rendering: {seconds}s\n" if repeat else "One benchmark suite (10 minute watchdog)\n")
                  + f"\nSoftware cutoffs:\n{cutoff_text}\n\n"
                  "Save work and keep cooling unobstructed. Stop if temperatures exceed rated limits. "
                  "Keep the renderer visible and do not resize it. No overclock or fan control is changed. "
                  "Close the renderer or cancel the dashboard to stop. This is not a full VRAM or artifact test."):
        return 0
    logpath = make_log("gpu-stress" if repeat else "gpu-benchmark")
    run = GraphicsRun(gpu, command, env, expected, api, limits, seconds, repeat, logpath,
                      cpu_limit, reference, cpu_limit_source, reference_source)
    run_graphics(run)
    output = logpath.read_text(errors="replace")
    status, score = classify_gpu(output, api, expected, repeat, run.completed, run.code, run.reason, gpu)
    if status.startswith("COMPLETED") and reference is not None and run.cpu_peak is not None and run.cpu_peak >= reference:
        status += " — CPU THERMAL WARNING"
    csv_path = sensors.export_history(run.frames, "gpu-history")
    lines = [status, f"GPU: {gpu.name} ({gpu.pci.name})", f"Driver: {gpu.driver}",
             f"API: {api}", f"Backend package: {tool} {package_version(tool)}",
             f"Resolution: {resolution}", "Mode: windowed mailbox request" if api == "Vulkan" else "Mode: GLX offscreen",
             f"Elapsed: {run.elapsed:.1f}s", f"Score: {score if score is not None else 'Not available'}",
             "Software cutoffs:\n" + cutoff_text]
    if api == "Vulkan":
        lines.append(f"vkmark selection UUID: {expected}")
    diagnostic = None
    if not status.startswith("COMPLETED"):
        lines.insert(1, "Renderer output:\n" + backend_diagnostic(output))
        if RENDER_ERROR.search(output) or not run.reason or "exited early" in run.reason:
            diagnostic = "Renderer output:\n" + backend_diagnostic(output)
        elif run.reason:
            diagnostic = run.reason
        if gpu_score(output, api) is not None:
            lines.append("Renderer printed a partial score; it is not a completed benchmark.")
    overview = [f"{gpu.name} • {api} • {resolution}",
                f"Elapsed: {run.elapsed:.1f}s",
                "Software cutoffs:\n" + cutoff_text]
    cpu_average = run.cpu_total / run.cpu_count if run.cpu_count else None
    lines.append(f"CPU hottest sensor: mean {sensors.value_text(cpu_average, '°C')}, "
                 f"peak {sensors.value_text(run.cpu_peak, '°C')}")
    peak_gpu = max(run.gpu_peak.values(), default=None)
    metrics = [("Peak CPU", sensors.value_text(run.cpu_peak, "°C")),
               ("Average CPU", sensors.value_text(cpu_average, "°C")),
               ("Elapsed", f"{run.elapsed:.1f}s")]
    for key, cutoff in limits.items():
        average = run.gpu_total[key] / run.gpu_count[key] if key in run.gpu_count else None
        peak = run.gpu_peak.get(key)
        item = (f"{current[key].label}: mean {sensors.value_text(average, '°C')}, "
                f"peak {sensors.value_text(peak, '°C')}")
        lines.append(item)
        if len(limits) == 1:
            metrics.extend([("Average GPU", sensors.value_text(average, "°C")),
                            ("Peak GPU", sensors.value_text(peak, "°C"))])
        else:
            overview.append(item)
    if len(limits) != 1:
        metrics.append(("Hottest GPU sensor peak", sensors.value_text(peak_gpu, "°C")))
    lines += [f"CSV: {csv_path}", f"Log: {logpath}",
              "Compare scores only with matching backend version, API, resolution, driver/settings and rendering mode.",
              "No automatic visual artifact detection or full VRAM validation. Driver errors are limited to renderer output."]
    summary = "\n".join(lines)
    with logpath.open("a", encoding="utf-8") as log:
        log.write("\n\nToolkit summary:\n" + summary + "\n")
    print(summary)
    try:
        gpu_window(frames=run.frames, summary=summary, overview="\n".join(overview),
                   score=score, score_label=("vkmark" if api == "Vulkan" else "glmark2") + " score",
                   diagnostic=diagnostic, cpu_limit=cpu_limit, cpu_reference=reference,
                   gpu_cutoff=common_gpu_cutoff(limits), metrics=metrics)
    except (ImportError, OSError, RuntimeError, ValueError):
        dialog("info", "Graphics result", summary)
    return 0 if status.startswith("COMPLETED") else 1


def cpu_benchmark_command(cpus):
    workers = len(cpus)
    if not 1 <= workers <= 256 or len(set(cpus)) != workers:
        raise ValueError("Invalid selected CPU count.")
    command = ["taskset", "--cpu-list", ",".join(map(str, cpus)), "sysbench", "cpu",
               "--threads=" + str(workers), "--time=30", "--events=0", "--cpu-max-prime=20000",
               "--report-interval=1", "run"]
    if not set(cpus).issubset(load.available_cpus()):
        raise RuntimeError("Selected CPUs changed.")
    return command


def cpu_benchmark_report(code, reason, elapsed, peak, telemetry, mode, cpus, limit,
                         limit_source, logpath):
    """Shared Sysbench report; incomplete workloads never receive a score."""
    workers = len(cpus)
    reference = telemetry.reference
    recorder = telemetry.recorder
    model_name = re.search(r"(?m)^model name\s*:\s*(.+)$", load.read_value(Path("/proc/cpuinfo")))
    output = logpath.read_text(errors="replace")
    score = cpu_score(output) if not reason and code == 0 else None
    status = ("COMPLETED — THERMAL WARNING" if reference is not None and peak >= reference else "COMPLETED") if score is not None else "INCOMPLETE — " + (reason or "No valid score")
    frames = recorder.history()
    csv_path = sensors.export_history(frames, "cpu-benchmark")
    summary = (f"{status}\nCPU: {model_name.group(1) if model_name else 'Unknown'}\n"
               f"Sysbench: {package_version('sysbench')}\nMode: {mode}\n"
               f"Threads: {workers} | Logical CPUs: {', '.join(map(str, cpus))}\n"
               f"Workload: CPU primes to 20000, 30 seconds\nElapsed: {elapsed:.1f}s\n"
               f"Events per second: {score if score is not None else 'Unavailable'}\n"
               f"Peak sampled CPU temperature: {peak:.1f}°C\nCutoff: {limit:g}°C ({limit_source})\n"
               f"Thermal reference: {reference if reference is not None else 'Unavailable'}\n"
               f"CSV: {csv_path}\nLog: {logpath}\n"
               "This is Sysbench throughput, not a universal CPU rating or stability certification.")
    with logpath.open("a", encoding="utf-8") as log:
        log.write("\n\nToolkit summary:\n" + summary + "\n")
    print(summary)
    return status, summary, frames, score


def cpu_benchmark():
    readings = load.cpu_temperatures()
    if not readings:
        raise RuntimeError("Readable CPU temperature sensors required.")
    detected, source = load.reported_cpu_limit()
    model, model_source = load.verified_cpu_model_limit()
    if model is not None and (detected is None or model < detected):
        detected, source = model, model_source
    reference = model if model is not None else detected
    reference_source = model_source if model is not None else source
    critical, _ = load.reported_cpu_limit(critical_only=True)
    choice = load.choose_thermal_limit(detected, source, min(load.CUSTOM_LIMIT_MAX, critical)
                                      if critical is not None else load.CUSTOM_LIMIT_MAX, reference)
    if choice is None:
        return 0
    limit, limit_source = choice
    if load.thermal_stop(readings, limit):
        raise RuntimeError("CPU temperature is already at the benchmark cutoff.")
    choice = load.choose_cpu_set()
    if choice is None:
        return 0
    cpus, mode = choice
    seconds = 30
    workers = len(cpus)
    if not dialog("question", "CPU Benchmark", f"{mode}: {workers} selected threads at full load for 30 seconds.\n"
                  f"Sysbench CPU prime limit: 20000. Software cutoff: {limit:g}°C.\n"
                  "Save your work. Compare identical thread counts and benchmark versions."):
        return 0
    logpath = make_log("cpu-benchmark")
    recorder = sensors.Recorder(cpus=cpus)
    telemetry = load.StressTelemetry(cpus=cpus, recorder=recorder)
    telemetry.reference = reference
    telemetry.reference_source = reference_source
    telemetry.title = "CPU Benchmark — Sysbench"
    command = cpu_benchmark_command(cpus)
    code, reason, elapsed, peak = load.run_stress_monitored(command, logpath, seconds, 100, workers,
        max(readings), limit, limit_source, telemetry)
    status, summary, frames, score = cpu_benchmark_report(code, reason, elapsed, peak, telemetry,
                                                          mode, cpus, limit, limit_source, logpath)
    if graphical():
        try:
            load.stress_result_window(status, summary, frames, limit, reference,
                                      title="CPU Benchmark Result", score=score,
                                      score_label="Sysbench events per second")
        except (ImportError, RuntimeError, OSError, ValueError):
            dialog("info", "CPU Benchmark result", summary)
    return 0 if score is not None else 1


def main():
    if os.geteuid() == 0:
        print("Run as your normal desktop user.", file=sys.stderr)
        return 1
    os.umask(0o077)
    tool = sys.argv[1] if len(sys.argv) == 2 else ""
    try:
        if tool == "CPU Benchmark":
            return cpu_benchmark()
        if tool in ("GPU Benchmark", "GPU Stress Test"):
            return graphics_test(tool == "GPU Stress Test")
        return 2
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(tool + ": " + str(error), file=sys.stderr)
        if graphical():
            dialog("error", tool, str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
