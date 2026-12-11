"""Read-only internal battery diagnostics using Linux power_supply sysfs."""
import argparse
import os
from pathlib import Path
import sys

COLORS = {"Good": "#1672bd", "OK": "#e4b526", "Bad": "#c92b35", "Unknown": "#737780"}


def read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def read_integer(path):
    try:
        return int(read_text(path))
    except (TypeError, ValueError):
        return None


def health_percent(full, design):
    # Use matching capacity units and a whole percentage rounded down so
    # the displayed value always agrees with the workshop thresholds.
    if full is None or design is None or full < 0 or design <= 0:
        return None
    return min(100, (100 * full) // design)


def rating(health):
    if health is None:
        return "Unknown"
    if health >= 75:
        return "Good"
    if health >= 60:
        return "OK"
    return "Bad"


def read_batteries(root=Path("/sys/class/power_supply")):
    batteries = []
    for supply in sorted(root.iterdir()):
        if read_text(supply / "type") != "Battery":
            continue
        if (read_text(supply / "scope") == "Device"
                or read_integer(supply / "present") == 0):
            continue
        health = None
        # Never mix energy (uWh) and charge (uAh) readings, and never use
        # the current battery charge (capacity) as battery health.
        for unit in ("energy", "charge"):
            health = health_percent(
                read_integer(supply / (unit + "_full")),
                read_integer(supply / (unit + "_full_design")),
            )
            if health is not None:
                break
        cycles = read_integer(supply / "cycle_count")
        if cycles is not None and cycles < 0:
            cycles = None
        batteries.append({
            "name": supply.name,
            "health": health,
            "cycles": cycles,
            "rating": rating(health),
        })
    return batteries


def health_text(battery):
    return "Unavailable" if battery["health"] is None else str(battery["health"]) + "%"


def cycle_text(battery):
    return "Unavailable" if battery["cycles"] is None else str(battery["cycles"])


def show_gui(batteries, message):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopBatteryHealth")

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Battery Health")
        window.set_default_size(420, min(680, 290 + max(0, len(batteries) - 1) * 160))
        css = Gtk.CssProvider()
        styles = []
        for state, color in COLORS.items():
            foreground = "#191919" if state == "OK" else "#ffffff"
            styles.append(".battery-" + state.lower() +
                          " { background-color: " + color + "; color: " + foreground +
                          "; border-radius: 12px; padding: 14px; font-size: 25px; font-weight: bold; }")
        styles.append(".battery-value { font-size: 24px; font-weight: bold; }")
        css.load_from_data("\n".join(styles).encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for setter in (panel.set_margin_top, panel.set_margin_bottom,
                       panel.set_margin_start, panel.set_margin_end):
            setter(20)
        if message:
            banner = Gtk.Label(label="Unknown")
            banner.add_css_class("battery-unknown")
            panel.append(banner)
            panel.append(Gtk.Label(label=message, wrap=True, xalign=0))
        for battery in batteries:
            if len(batteries) > 1:
                panel.append(Gtk.Label(label=battery["name"], xalign=0))
            banner = Gtk.Label(label=battery["rating"])
            banner.add_css_class("battery-" + battery["rating"].lower())
            panel.append(banner)
            metrics = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
            for label, value in (("Battery health", health_text(battery)),
                                 ("Cycle count", cycle_text(battery))):
                metric = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                title = Gtk.Label(label=label)
                title.add_css_class("dim-label")
                field = Gtk.Label(label=value, wrap=True, selectable=True)
                field.add_css_class("battery-value")
                metric.append(title)
                metric.append(field)
                metrics.append(metric)
            panel.append(metrics)
        note = Gtk.Label(label="Good: 75% and above  •  OK: 60–74%  •  Bad: below 60%",
                         wrap=True, justify=Gtk.Justification.CENTER)
        note.add_css_class("dim-label")
        panel.append(note)
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda _: window.close())
        panel.append(close)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(panel)
        window.set_child(scroll)
        window.present()

    app.connect("activate", activate)
    return app.run([])


def main():
    parser = argparse.ArgumentParser(description="Show battery health and cycle count.")
    parser.add_argument("--text", action="store_true", help="Print results without opening a window.")
    args = parser.parse_args()
    message = None
    try:
        batteries = read_batteries()
    except OSError as error:
        batteries = []
        message = "Unable to read battery information: " + str(error)
    if not batteries and message is None:
        message = "No internal battery detected."
    print("\nLinux Workshop Toolkit — Battery Health\n")
    if message:
        print(message)
    for battery in batteries:
        if len(batteries) > 1:
            print(battery["name"])
        print("Status:       " + battery["rating"])
        print("Health:       " + health_text(battery))
        print("Cycle count:  " + cycle_text(battery))
        print()
    if not args.text and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        try:
            return show_gui(batteries, message)
        except (ImportError, ValueError, RuntimeError) as error:
            print("Graphical interface unavailable; results shown above: " + str(error), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
