"""Read-only sensor discovery, bounded recording, CSV export and GTK graphs."""
import argparse
from collections import deque
import csv
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time

from file_transfer import graphical

CHANNEL = re.compile(r"(temp|fan|in|curr|power|freq)(\d+)_(input|average)$")
UNITS = {
    "temp": ("temperature", "°C", 1000),
    "fan": ("fan", "RPM", 1),
    "in": ("voltage", "V", 1000),
    "curr": ("current", "A", 1000),
    "power": ("power", "W", 1000000),
    "freq": ("frequency", "MHz", 1000000),
}
MAX_FRAMES = 1800


@dataclass(frozen=True)
class Reading:
    key: str
    label: str
    group: str
    unit: str
    value: float | None


def text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def integer(path):
    try:
        return int(text(path))
    except ValueError:
        return None


def valid(value, kind):
    if value is None:
        return False
    limits = {"temp": (-273150, 250000), "fan": (0, 100000),
              "in": (-1000000, 1000000), "curr": (-1000000, 1000000),
              "power": (0, 10000000000), "freq": (0, 20000000000)}
    lo, hi = limits[kind]
    return lo <= value <= hi


def hwmon_readings(root=Path("/sys/class/hwmon")):
    result = {}
    for chip in sorted(root.glob("hwmon*")):
        driver = text(chip / "name") or chip.name
        for path in sorted(chip.glob("*")):
            match = CHANNEL.fullmatch(path.name)
            if not match:
                continue
            kind, index, mode = match.groups()
            if mode == "average" and kind != "power":
                continue
            channel = kind + index
            label = text(chip / (channel + "_label")) or channel
            group, unit, divisor = UNITS[kind]
            raw = integer(path)
            # Drivers may explicitly flag unreliable data. Do not turn a
            # missing or faulted reading into zero (zero RPM is valid).
            fault = integer(chip / (channel + "_fault"))
            enabled = integer(chip / (channel + "_enable"))
            value = raw / divisor if valid(raw, kind) and fault in (None, 0) and enabled != 0 else None
            key = f"{chip.resolve()}:{path.name}"
            name = f"{driver} [{chip.name}] · {label}"
            if mode == "average":
                name += " (device average)"
            result[key] = Reading(key, name, group, unit, value)
    return result


def thermal_readings(root=Path("/sys/class/thermal")):
    result = {}
    for zone in sorted(root.glob("thermal_zone*")):
        raw = integer(zone / "temp")
        label = text(zone / "type") or zone.name
        key = f"{zone.resolve()}:temp"
        result[key] = Reading(key, f"{zone.name} · {label}", "temperature", "°C",
                              raw / 1000 if valid(raw, "temp") else None)
    return result


def cpu_ticks(path=Path("/proc/stat")):
    result = {}
    for line in text(path).splitlines():
        fields = line.split()
        if not fields or not re.fullmatch(r"cpu(?:\d+)?", fields[0]):
            continue
        try:
            # guest and guest_nice are already included in user/nice.
            ticks = [int(v) for v in fields[1:9]]
            if len(ticks) < 4:
                continue
            result[fields[0]] = (sum(ticks), ticks[3] + (ticks[4] if len(ticks) > 4 else 0))
        except ValueError:
            continue
    return result


def cpu_usage(before, after, cpus=None):
    keys = ["cpu"] if cpus is None else ["cpu" + str(cpu) for cpu in cpus]
    if not keys or any(key not in before or key not in after for key in keys):
        return None
    total = idle = 0
    for key in keys:
        dt = after[key][0] - before[key][0]
        di = after[key][1] - before[key][1]
        if dt <= 0 or not 0 <= di <= dt:
            return None
        total += dt
        idle += di
    return 100 * (total - idle) / total


class Sampler:
    def __init__(self, cpus=None):
        self.cpus = cpus
        self.previous_ticks = cpu_ticks()
        self.rapl = {}

    def package_power(self, root=Path("/sys/class/powercap")):
        # Read only accessible top-level package energy counters. Compute
        # average W over the sample interval, including wraparound.
        result = {}
        now = time.monotonic()
        seen = {}
        for zone in sorted(root.glob("*-rapl:*")):
            if not re.fullmatch(r"(?:intel|amd)-rapl:\d+", zone.name):
                continue
            label = text(zone / "name")
            if not label.startswith("package"):
                continue
            energy = integer(zone / "energy_uj")
            maximum = integer(zone / "max_energy_range_uj")
            key = f"{zone.resolve()}:energy_uj"
            power = None
            if energy is not None and maximum and 0 <= energy <= maximum:
                seen[key] = (energy, maximum, now)
                if key in self.rapl:
                    previous, old_max, stamp = self.rapl[key]
                    elapsed = now - stamp
                    delta = energy - previous
                    if delta < 0:
                        delta += maximum
                    if old_max == maximum and elapsed > 0 and delta >= 0:
                        estimate = delta / 1000000 / elapsed
                        if 0 <= estimate <= 10000:
                            power = estimate
            result[key] = Reading(key, f"{zone.name} · {label} (energy delta)",
                                  "power", "W", power)
        self.rapl = seen
        return result

    def sample(self):
        readings = hwmon_readings()
        readings.update(thermal_readings())
        readings.update(self.package_power())
        now = cpu_ticks()
        key = "summary:system_usage"
        readings[key] = Reading(key, "Total CPU usage", "usage", "%",
                                cpu_usage(self.previous_ticks, now))
        if self.cpus is not None:
            key = "summary:selected_usage"
            readings[key] = Reading(key, "Selected CPU usage", "usage", "%",
                                    cpu_usage(self.previous_ticks, now, self.cpus))
        self.previous_ticks = now
        return readings


class Recorder:
    """One-second snapshots in an independent read-only worker.
    Keep at most 30 minutes; never run stress safety logic in this worker.
    """
    def __init__(self, cpus=None, extras=None, max_frames=MAX_FRAMES):
        self.frames = deque(maxlen=max_frames)
        self.lock = threading.Lock()
        self.sampler = Sampler(cpus)
        self.extras = extras
        self.started = time.monotonic()
        self.stop_event = threading.Event()
        self.thread = None
        self.error = None

    def capture(self):
        elapsed = time.monotonic() - self.started
        readings = self.sampler.sample()
        if self.extras:
            readings.update(self.extras())
        with self.lock:
            self.frames.append((elapsed, readings))

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.capture()
                self.error = None
            except (OSError, ValueError, RuntimeError) as error:
                self.error = str(error)
                with self.lock:
                    self.frames.append((time.monotonic() - self.started, {}))
            self.stop_event.wait(1)

    def start(self):
        if self.thread is None:
            self.started = time.monotonic()
            self.thread = threading.Thread(target=self.run, daemon=True, name="lwt-sensor-history")
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)

    def history(self):
        with self.lock:
            return tuple(self.frames)


def summary_readings(temperature, clock):
    return {
        "summary:cpu_temp": Reading("summary:cpu_temp", "Hottest sampled CPU", "cpu_temp", "°C", temperature),
        "summary:cpu_clock": Reading("summary:cpu_clock", "Selected CPU policy clock", "clock", "MHz", clock),
    }


def csv_safe(value):
    # Protect spreadsheet users from formula injection via device labels.
    value = str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def write_csv(path, frames):
    with Path(path).open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("elapsed_seconds", "sensor_id", "sensor", "group", "unit", "value"))
        for elapsed, readings in frames:
            if not readings:
                writer.writerow((f"{elapsed:.3f}", "", "Sample unavailable", "", "", ""))
            for key, reading in sorted(readings.items()):
                writer.writerow((f"{elapsed:.3f}", csv_safe(key), csv_safe(reading.label),
                                 reading.group, reading.unit,
                                 "" if reading.value is None else f"{reading.value:.6g}"))


def export_history(frames, prefix="sensors"):
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    folder = root / "linux-workshop-toolkit" / "logs"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="lwt-" + prefix + "-", suffix=".csv", dir=folder)
    os.close(fd)
    path = Path(name)
    try:
        write_csv(path, frames)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


def series_for(frames, group, maximum=4):
    seen = {}
    for _, readings in frames:
        for key, reading in readings.items():
            if reading.group == group:
                seen[key] = reading
    def priority(item):
        label = item[1].label.lower()
        # Prefer explicit package energy and PPT before unrelated rails.
        preferred = "package" in label or "ppt" in label or "cros_ec" in label
        return (not preferred, label, item[0])
    return [r for _, r in sorted(seen.items(), key=priority)[:maximum]], len(seen)


def value_text(value, unit):
    if value is None:
        return "Unavailable"
    precision = 0 if unit == "RPM" else 1
    return f"{value:.{precision}f} {unit}"


def stats(frames, key):
    values = [r[key].value for _, r in frames if key in r and r[key].value is not None]
    return (min(values), sum(values) / len(values), max(values)) if values else (None, None, None)


PALETTE = [(0.30, .68, .98), (.98, .69, .31), (.38, .83, .63), (.79, .56, .96)]


def graph_panel(Gtk, title, group, unit, cutoff=None, reference=None):
    """GTK/Cairo line chart. Every series has its own identifiable sensor."""
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
    heading = Gtk.Label(label=title, xalign=0)
    heading.add_css_class("heading")
    outer.append(heading)
    area = Gtk.DrawingArea(hexpand=True)
    area.set_content_width(280)
    area.set_content_height(126)
    outer.append(area)
    legend = Gtk.Label(label="Waiting for readings", xalign=0, wrap=True)
    legend.add_css_class("dim-label")
    outer.append(legend)
    cache = [(), []]

    def draw(_area, cr, width, height):
        frames, series = cache
        cr.set_source_rgb(.13, .15, .18)
        cr.paint()
        left, top, right, bottom = 48., 9., max(49., width - 9.), max(10., height - 22.)
        vals = [r[s.key].value for _, r in frames for s in series
                if s.key in r and r[s.key].value is not None]
        if cutoff is not None:
            vals.append(cutoff)
        if reference is not None:
            vals.append(reference)
        low = min(0., min(vals)) if vals else 0.
        high = max(1., max(vals)) if vals else 1.
        if group in ("usage", "gpu_usage", "gpu_fan_pct"):
            high = max(high, 100.)
        if group in ("cpu_temp", "gpu_temp") and vals:
            low = min(40., math.floor((min(vals)-5)/10)*10)
            high = max(low+20., math.ceil((max(vals)+5)/10)*10)
        if high == low:
            high += 1.
        cr.select_font_face("Sans")
        cr.set_font_size(10)
        for n in range(4):
            fraction = n / 3
            y = bottom - fraction * (bottom - top)
            cr.set_source_rgb(.27, .30, .34)
            cr.move_to(left, y)
            cr.line_to(right, y)
            cr.stroke()
            cr.set_source_rgb(.77, .79, .82)
            cr.move_to(3, y + 3)
            cr.show_text(f"{low + fraction * (high-low):.0f}")
        if not frames:
            return
        first, last = frames[0][0], frames[-1][0]
        span = max(1., last-first)
        def xy(t, value):
            return (left+(t-first)/span*(right-left), bottom-(value-low)/(high-low)*(bottom-top))
        for threshold, color in ((reference, (.98, .69, .31)), (cutoff, (.95, .4, .4))):
            if threshold is not None:
                _, y = xy(first, threshold)
                cr.set_source_rgb(*color)
                cr.set_dash([5, 4])
                cr.move_to(left, y)
                cr.line_to(right, y)
                cr.stroke()
                cr.set_dash([])
        for i, reading in enumerate(series):
            cr.set_source_rgb(*PALETTE[i])
            cr.set_line_width(1.8)
            connected = False
            for stamp, readings in frames:
                sample = readings.get(reading.key)
                if sample is None or sample.value is None:
                    if connected:
                        cr.stroke()
                    connected = False
                    continue
                x, y = xy(stamp, sample.value)
                if connected:
                    cr.line_to(x, y)
                else:
                    cr.move_to(x, y)
                connected = True
            if connected:
                cr.stroke()
            latest = frames[-1][1].get(reading.key)
            if latest is not None and latest.value is not None:
                x, y = xy(last, latest.value)
                cr.arc(x, y, 2.4, 0, math.tau)
                cr.fill()
        cr.set_source_rgb(.77, .79, .82)
        cr.move_to(left, height-5)
        cr.show_text(f"{first:.0f}s")
        label = f"{last:.0f}s"
        cr.move_to(max(left, right-cr.text_extents(label)[2]), height-5)
        cr.show_text(label)

    def refresh(frames):
        series, total = series_for(frames, group)
        cache[:] = [frames, series]
        current = frames[-1][1] if frames else {}
        lines = []
        for i, reading in enumerate(series):
            sample = current.get(reading.key)
            # Keep label text readable and correlate it with line colour.
            name = ("Blue", "Orange", "Green", "Purple")[i]
            lines.append(f"{name}: {reading.label} — {value_text(sample.value if sample else None, unit)}")
        if reference is not None:
            lines.append(f"Orange dashed: thermal reference {reference:g}°C")
        if cutoff is not None:
            lines.append(f"Red dashed: software cutoff {cutoff:g}°C")
        if total > len(series):
            lines.append(f"{total-len(series)} more channels in CSV")
        legend.set_text("\n".join(lines) or "No supported readings")
        area.queue_draw()

    area.set_draw_func(draw)
    return outer, refresh


def stress_graphs(Gtk, limit, reference=None):
    grid = Gtk.Grid(column_spacing=14, row_spacing=14, column_homogeneous=True)
    updates = []
    for i, (title, group, unit, cutoff) in enumerate([
        ("CPU temperature (°C)", "cpu_temp", "°C", limit),
        ("Fan speeds (RPM)", "fan", "RPM", None),
        ("Reported CPU clock (MHz)", "clock", "MHz", None),
        ("Reported power (W)", "power", "W", None),
        ("Actual CPU usage (%)", "usage", "%", None),
    ]):
        panel, update = graph_panel(Gtk, title, group, unit, cutoff,
                                    reference if group == "cpu_temp" else None)
        grid.attach(panel, i % 2, i // 2, 2 if i == 4 else 1, 1)
        updates.append(update)
    def refresh(frames):
        for update in updates:
            update(frames)
    return grid, refresh


def sensor_window(recorder):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gio, GLib
    if not Gtk.init_check():
        raise RuntimeError("GTK could not connect to the display.")
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopSensorInfo",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Sensor Info")
        window.set_default_size(920, 650)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(16)
        notice = Gtk.Label(label="Live, read-only kernel sensor readings • approximately 1 second refresh "
                           "• recent 30 minutes retained • no fan or voltage controls",
                           xalign=0, wrap=True)
        notice.add_css_class("dim-label")
        outer.append(notice)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        grid = Gtk.Grid(column_spacing=16, row_spacing=7)
        for col, label in enumerate(("Sensor", "Current", "Min", "Max")):
            heading = Gtk.Label(label=label, xalign=0)
            heading.add_css_class("heading")
            grid.attach(heading, col, 0, 1, 1)
        scroll.set_child(grid)
        outer.append(scroll)
        rows = {}
        status = Gtk.Label(label="Reading sensors...", xalign=0, wrap=True, selectable=True)
        outer.append(status)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        export = Gtk.Button(label="Export CSV history")
        close = Gtk.Button(label="Close")
        buttons.append(export)
        buttons.append(close)
        outer.append(buttons)

        def save(_):
            try:
                path = export_history(recorder.history())
                status.set_text("CSV saved: " + str(path))
                print("CSV saved: " + str(path), flush=True)
            except OSError as error:
                status.set_text("Export failed: " + str(error))

        def refresh():
            frames = recorder.history()
            current = frames[-1][1] if frames else {}
            for key, reading in sorted(current.items(), key=lambda item: (item[1].group, item[1].label)):
                if key not in rows:
                    row = len(rows) + 1
                    labels = [Gtk.Label(label=reading.label, xalign=0, wrap=True, selectable=True)]
                    labels.extend(Gtk.Label(label="—", xalign=0, selectable=True) for _ in range(3))
                    for col, label in enumerate(labels):
                        grid.attach(label, col, row, 1, 1)
                    rows[key] = (reading, labels)
            for key, (reading, labels) in rows.items():
                latest = current.get(key)
                minimum, _, maximum = stats(frames, key)
                for widget, value in zip(labels[1:], (latest.value if latest else None, minimum, maximum)):
                    widget.set_text(value_text(value, reading.unit))
            notice.set_text(f"{len(current)} reported channels • {len(frames)} retained samples • read-only" +
                            (" • " + recorder.error if recorder.error else ""))
            export.set_sensitive(bool(frames))
            return True

        export.connect("clicked", save)
        close.connect("clicked", lambda _: window.close())
        window.set_child(outer)
        window.present()
        refresh()
        source = GLib.timeout_add(1000, refresh)
        window.connect("close-request", lambda *_: (GLib.source_remove(source), False)[1])

    app.connect("activate", activate)
    return app.run([])


def main():
    parser = argparse.ArgumentParser(description="Read hardware sensors without changing settings.")
    parser.add_argument("--text", action="store_true", help="Print one snapshot.")
    args = parser.parse_args()
    if not args.text and graphical():
        recorder = Recorder()
        recorder.start()
        try:
            return sensor_window(recorder)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            print("GUI unavailable: " + str(error), file=sys.stderr)
        finally:
            recorder.stop()
    readings = Sampler().sample()
    for reading in sorted(readings.values(), key=lambda r: (r.group, r.label)):
        print(f"{reading.label}: {value_text(reading.value, reading.unit)}")
    if not readings:
        print("No readable hardware sensor channels.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
