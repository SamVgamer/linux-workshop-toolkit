"""Read-only hardware inventory utilities for the Linux Workshop Toolkit."""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

UNKNOWN = "Unavailable"


def read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip() or UNKNOWN
    except OSError:
        return UNKNOWN


def run_text(args, timeout=8):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "LC_ALL": "C"})
        return p.stdout if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def run_json(args):
    try:
        result = json.loads(run_text(args))
        return result if isinstance(result, dict) else {}
    except ValueError:
        return {}


def bytes_text(value, binary=False):
    try:
        n = float(value)
        if not math.isfinite(n) or n < 0:
            return UNKNOWN
    except (TypeError, ValueError):
        return UNKNOWN
    base = 1024 if binary else 1000
    for unit in (("B", "KiB", "MiB", "GiB", "TiB", "PiB") if binary
                 else ("B", "KB", "MB", "GB", "TB", "PB")):
        if n < base or unit in ("PiB", "PB"):
            return f"{n:.2f} {unit}"
        n /= base


def memory_total():
    match = re.search(r"^MemTotal:\s*(\d+)\s*kB", read_text(Path("/proc/meminfo")), re.M)
    return bytes_text(int(match.group(1)) * 1024, True) if match else UNKNOWN


def useful(value):
    if value is None:
        return UNKNOWN
    value = str(value).strip()
    if value.lower() in ("", "unknown", "not specified", "not provided", "none",
                         "to be filled by o.e.m.", "default string", "not available",
                         "n/a", "not applicable", "undefined"):
        return UNKNOWN
    return value


def system_info():
    dmi = Path("/sys/class/dmi/id")
    def d(field):
        return useful(read_text(dmi / field))
    try:
        os_name = platform.freedesktop_os_release().get("PRETTY_NAME", platform.system())
    except OSError:
        os_name = platform.system()
    sections = [
        ("System", [("Manufacturer", d("sys_vendor")), ("Model", d("product_name")),
                    ("Operating system", os_name), ("Kernel", platform.release()),
                    ("Architecture", platform.machine())]),
        ("Motherboard and firmware", [("Manufacturer", d("board_vendor")),
                    ("Motherboard", d("board_name")), ("BIOS vendor", d("bios_vendor")),
                    ("BIOS version", d("bios_version")), ("BIOS date", d("bios_date"))]),
    ]
    cpu = {str(x.get("field", "")).rstrip(":").strip(): x.get("data")
           for x in run_json(["lscpu", "--json"]).get("lscpu", [])
           if isinstance(x, dict)}
    sections.append(("Processor", [
        ("Model", useful(cpu.get("Model name"))), ("Logical CPUs", useful(cpu.get("CPU(s)"))),
        ("Cores per socket (reported)", useful(cpu.get("Core(s) per socket"))),
        ("Threads per core (reported)", useful(cpu.get("Thread(s) per core"))),
        ("Sockets", useful(cpu.get("Socket(s)"))),
    ]))
    sections.append(("Memory", [("OS-visible RAM", memory_total()),
                                ("Module details", "Run MemoryInfo for installed memory and slots.")]))
    graphics = []
    for line in run_text(["lspci", "-D", "-nn"]).splitlines():
        if re.search(r"\[(0300|0302|0380)\]:", line):
            graphics.append(line.split(": ", 1)[-1])
    sections.append(("Graphics", [(f"GPU {i}", gpu) for i, gpu in enumerate(graphics, 1)]
                     or [("PCI display adapters", UNKNOWN)]))
    disks = run_json(["lsblk", "--json", "--bytes", "--nodeps", "--paths",
                      "--output", "PATH,TYPE,SIZE,MODEL,TRAN"]).get("blockdevices", [])
    storage = []
    for disk in disks:
        if disk.get("type") == "disk":
            storage.append((str(disk.get("path", UNKNOWN)),
                            " · ".join((useful(disk.get("model")), bytes_text(disk.get("size")),
                                        useful(disk.get("tran"))))))
    sections.append(("Storage", storage or [("Physical disks", UNKNOWN)]))
    return sections


def parse_dmi_memory(text):
    """Parse SMBIOS type 16 and 17 records; exclude cache/legacy records."""
    arrays, devices = [], []
    current = None
    for line in text.splitlines():
        if line.startswith("Handle "):
            current = None
        elif line == "Physical Memory Array":
            current = {}
            arrays.append(current)
        elif line == "Memory Device":
            current = {}
            devices.append(current)
        elif current is not None and line.startswith("\t") and ":" in line:
            key, value = line.strip().split(":", 1)
            current[key] = value.strip()
    return arrays, devices


def memory_sections(text):
    arrays, devices = parse_dmi_memory(text)
    installed = []
    empty = []
    unknown = []
    for i, device in enumerate(devices, 1):
        locator = useful(device.get("Locator"))
        if locator == UNKNOWN:
            locator = f"Device {i}"
        size = useful(device.get("Size"))
        if size.lower() == "no module installed" or size in ("0 MB", "0 GB"):
            empty.append(locator)
        elif size == UNKNOWN:
            unknown.append(locator)
        else:
            installed.append((locator, device))
    overview = [("OS-visible RAM", memory_total()),
                ("Populated SMBIOS memory devices", str(len(installed)) if devices else UNKNOWN),
                ("Empty SMBIOS memory devices", str(len(empty)) if devices else UNKNOWN),
                ("Unknown device occupancy", str(len(unknown)) if devices else UNKNOWN)]
    if empty:
        overview.append(("Empty device locators", ", ".join(empty)))
    if unknown:
        overview.append(("Unknown occupancy locators", ", ".join(unknown)))
    overview.append(("Note", "SMBIOS devices may include soldered memory; empty entries do not guarantee upgradeable slots."))
    sections = [("Memory overview", overview)]
    for i, array in enumerate(arrays, 1):
        sections.append((f"Memory array {i}", [
            ("Location", useful(array.get("Location"))),
            ("Reported maximum capacity", useful(array.get("Maximum Capacity"))),
            ("Reported device count", useful(array.get("Number Of Devices"))),
        ]))
    for locator, device in installed:
        fields = [
            ("Capacity", "Size"), ("Memory type", "Type"), ("Form factor", "Form Factor"),
            ("Rated speed", "Speed"), ("Configured speed", "Configured Memory Speed"),
            ("Manufacturer", "Manufacturer"), ("Part number", "Part Number"),
            ("Serial number", "Serial Number"), ("Rank", "Rank"), ("Bank", "Bank Locator"),
        ]
        sections.append((locator, [(label, useful(device.get(key))) for label, key in fields]))
    if not devices:
        sections.append(("Module information", [("Status", "No readable SMBIOS memory-device records.")]))
    return sections


def memory_info():
    # Privilege is restricted to reading SMBIOS tables. No GUI runs as root.
    text = run_text(["dmidecode", "--type", "memory"])
    if not text and os.geteuid() != 0 and sys.stdin.isatty():
        print("MemoryInfo may require sudo to read SMBIOS memory details.", flush=True)
        if subprocess.run(["sudo", "-v"]).returncode == 0:
            text = run_text(["sudo", "-n", "--", "dmidecode", "--type", "memory"])
    return memory_sections(text)


def edid_identity(data):
    """Read validated EDID base-block identity and detailed timing descriptors."""
    if len(data) < 128 or data[:8] != bytes.fromhex("00 ff ff ff ff ff ff 00") or sum(data[:128]) % 256:
        return {}
    code = int.from_bytes(data[8:10], "big")
    letters = [(code >> shift) & 31 for shift in (10, 5, 0)]
    vendor = "".join(chr(x + 64) for x in letters) if all(1 <= x <= 26 for x in letters) else UNKNOWN
    product = int.from_bytes(data[10:12], "little")
    serial = int.from_bytes(data[12:16], "little")
    info = {"Manufacturer": vendor, "Product code": f"0x{product:04X}",
            "Model": UNKNOWN, "Serial number": str(serial) if serial else UNKNOWN}
    if data[21] and data[22]:
        info["Physical size (reported)"] = f"{data[21]} × {data[22]} cm"
    timings = []

    def descriptor(block):
        if len(block) != 18:
            return
        clock = int.from_bytes(block[:2], "little") * 10000
        if clock:
            h = block[2] + ((block[4] & 0xf0) << 4)
            hb = block[3] + ((block[4] & 0x0f) << 8)
            v = block[5] + ((block[7] & 0xf0) << 4)
            vb = block[6] + ((block[7] & 0x0f) << 8)
            # Interlaced timings need field/frame conversion; don't guess.
            if h and v and h + hb and v + vb and not block[17] & 0x80:
                timings.append((h, v, round(clock / ((h + hb) * (v + vb)), 2)))
        elif block[:3] == b"\0\0\0" and block[3] in (0xfc, 0xff):
            name = block[5:18].decode("ascii", "replace").strip(" \n\r\0")
            if name:
                info["Model" if block[3] == 0xfc else "Serial number"] = name

    for offset in range(54, 126, 18):
        descriptor(data[offset:offset + 18])
    # CTA extension detailed timings only; other advertised timing formats
    # are not assumed to be covered by this fallback.
    for i in range(1, min(data[126] + 1, len(data) // 128)):
        ext = data[128 * i:128 * (i + 1)]
        if ext[0] == 2 and 4 <= ext[2] <= 109 and sum(ext) % 256 == 0:
            for offset in range(ext[2], 110, 18):
                descriptor(ext[offset:offset + 18])
    info["timings"] = sorted(set(timings))
    return info


def mode_text(width, height, refresh, interlaced=False):
    return f"{width} × {height} @ {refresh:.2f} Hz" + (" (interlaced)" if interlaced else "")


def gnome_sections(monitors):
    sections = []
    for spec, modes, props in monitors:
        connector, vendor, product, serial = spec
        rows = [("Manufacturer", useful(vendor)), ("Model", useful(product)),
                ("Serial number", useful(serial))]
        if props.get("display-name"):
            rows.insert(0, ("Display", str(props["display-name"])))
        current, preferred, supported = [], [], []
        for mode in modes:
            _, width, height, refresh, _, _, flags = mode
            label = mode_text(width, height, refresh, flags.get("is-interlaced", False))
            if flags.get("refresh-rate-mode") == "variable":
                label += " (variable)"
            supported.append(label)
            if flags.get("is-current"):
                current.append(label)
            if flags.get("is-preferred"):
                preferred.append(label)
        rows.extend([("Current mode", "\n".join(dict.fromkeys(current)) or UNKNOWN),
                     ("Preferred mode", "\n".join(dict.fromkeys(preferred)) or UNKNOWN),
                     ("Available modes (GNOME)", "\n".join(dict.fromkeys(supported)) or UNKNOWN)])
        sections.append((connector, rows))
    return sections


def gnome_displays():
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return []
    try:
        from gi.repository import Gio
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        result = bus.call_sync(
            "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
            "org.gnome.Mutter.DisplayConfig", "GetCurrentState", None, None,
            Gio.DBusCallFlags.NO_AUTO_START, 2500, None)
        return gnome_sections(result.unpack()[1])
    except Exception:
        # A non-GNOME session, missing bus or different interface should
        # still return the kernel's connector and EDID information.
        return []


def drm_displays(root=Path("/sys/class/drm")):
    sections = []
    for connector in sorted(root.glob("card*-*")):
        if read_text(connector / "status") != "connected":
            continue
        try:
            info = edid_identity((connector / "edid").read_bytes())
        except OSError:
            info = {}
        timings = info.pop("timings", [])
        rows = list(info.items()) or [("Monitor identity", UNKNOWN)]
        modes = read_text(connector / "modes")
        rows.append(("Kernel-reported resolutions", "\n".join(dict.fromkeys(modes.splitlines()))))
        rows.append(("EDID detailed timings (partial)",
                     "\n".join(mode_text(*mode) for mode in timings) or UNKNOWN))
        rows.append(("Current mode / complete refresh list", "Unavailable outside supported GNOME display sessions."))
        sections.append((connector.name, rows))
    return sections


def display_info():
    return gnome_displays() or drm_displays() or [
        ("Displays", [("Status", "No connected displays could be identified.")])]


def usb_speed(value):
    try:
        speed = float(value)
        if not math.isfinite(speed) or speed <= 0:
            return UNKNOWN
    except (TypeError, ValueError):
        return UNKNOWN
    return f"{speed / 1000:g} Gbit/s" if speed >= 1000 else f"{speed:g} Mbit/s"


def usb_sections(root=Path("/sys/bus/usb/devices"), names=None):
    sections = []
    names = names or {}
    for dev in sorted(root.iterdir()):
        # Device-level records have busnum/devnum. Interface records do not.
        bus, number = read_text(dev / "busnum"), read_text(dev / "devnum")
        if not (bus.isdecimal() and number.isdecimal()):
            continue
        vendor, product_id = read_text(dev / "idVendor"), read_text(dev / "idProduct")
        manufacturer, product = useful(read_text(dev / "manufacturer")), useful(read_text(dev / "product"))
        fallback = names.get((int(bus), int(number)), "")
        title = product if product != UNKNOWN else (fallback or f"USB device {vendor}:{product_id}")
        sections.append((f"{dev.name} — {title}", [
            ("Manufacturer", manufacturer), ("Product", product),
            ("USB ID", f"{vendor}:{product_id}"), ("Bus / device", f"{bus} / {number}"),
            ("USB descriptor version", useful(read_text(dev / "version"))),
            ("Negotiated link speed", usb_speed(read_text(dev / "speed"))),
            ("Serial number", useful(read_text(dev / "serial"))),
        ]))
    return sections


def usb_info():
    names = {}
    for line in run_text(["lsusb"]).splitlines():
        match = re.match(r"Bus (\d+) Device (\d+): ID [0-9a-fA-F:]+ (.*)", line)
        if match:
            names[(int(match[1]), int(match[2]))] = match[3]
    try:
        sections = usb_sections(names=names)
    except OSError:
        sections = []
    return sections or [("USB devices", [("Status", "No readable USB device records.")])]


def show_gui(title, sections):
    import gui_bridge as bridge
    if bridge.active():
        return bridge.report(title, sections=sections)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk
    app = Gtk.Application(application_id="io.github.samvgamer.Workshop" + title.replace(" ", ""))

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — " + title)
        window.set_default_size(720, 620)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(20)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for index, (heading, rows) in enumerate(sections):
            if index:
                panel.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            label = Gtk.Label(label=heading, xalign=0, wrap=True)
            label.add_css_class("title-3")
            panel.append(label)
            for key, value in rows:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=15)
                caption = Gtk.Label(label=key, xalign=0, yalign=0, wrap=True)
                caption.add_css_class("dim-label")
                caption.set_width_chars(23)
                value_label = Gtk.Label(label=str(value), xalign=0, yalign=0,
                                        hexpand=True, wrap=True, selectable=True)
                value_label.set_max_width_chars(50)
                row.append(caption)
                row.append(value_label)
                panel.append(row)
        scroll.set_child(panel)
        outer.append(scroll)
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda _: window.close())
        outer.append(close)
        window.set_child(outer)
        window.present()

    app.connect("activate", activate)
    return app.run([])


def main():
    parser = argparse.ArgumentParser(description="Read-only hardware information.")
    parser.add_argument("tool", choices=("SystemInfo", "MemoryInfo", "DisplayInfo", "USBInfo"))
    parser.add_argument("--text", action="store_true", help="Terminal output only.")
    args = parser.parse_args()
    title, function = {
        "SystemInfo": ("System Info", system_info),
        "MemoryInfo": ("Memory Info", memory_info),
        "DisplayInfo": ("Display Info", display_info),
        "USBInfo": ("USB Info", usb_info),
    }[args.tool]
    try:
        sections = function()
        print("\nLinux Workshop Toolkit — " + title)
        for heading, rows in sections:
            print("\n" + heading)
            for label, value in rows:
                print(f"  {label}: {str(value).replace(chr(10), chr(10) + '    ')}")
        if not args.text and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            try:
                return show_gui(title, sections)
            except (ImportError, ValueError, RuntimeError) as error:
                print("Graphical interface unavailable; results shown above: " + str(error), file=sys.stderr)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(title + ": " + str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
