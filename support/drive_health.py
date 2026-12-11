"""Read-only SMART collection and conservative drive-health classification."""
import json
import os
import stat
import subprocess
import sys

COLORS = {"Good": "#1672bd", "Caution": "#e4b526", "Bad": "#c92b35", "Unknown": "#737780"}


def number(value):
    return value if type(value) is int and value >= 0 else None


def classify(data, status):
    """Return (rating, explanations, rows). Never invent missing values."""
    bad, caution, unknown = [], [], []
    rows = {}
    smart = data.get("smart_status", {}).get("passed")
    protocol = data.get("device", {}).get("protocol", "Unknown")
    if status < 0 or status > 255:
        unknown.append("SMART command did not finish normally.")
        status = 7
    if status & 7:
        unknown.append("SMART collection was incomplete or the device could not be opened.")
    if smart is False or status & 8:
        bad.append("The drive reports a failed SMART health assessment.")
    if status & 16:
        bad.append("A pre-failure SMART attribute has reached its threshold.")
    if status & 32:
        caution.append("A SMART attribute reached its threshold in the past.")
    if status & 64:
        caution.append("SMART error history is present; review the report.")
    if status & 128:
        caution.append("SMART self-test history contains errors.")
    if smart is not True and smart is not False:
        unknown.append("No explicit SMART health verdict was returned.")

    def add(label, value, suffix=""):
        if value is not None and value != "":
            rows[label] = str(value) + suffix

    def count(label, value, warning=None):
        n = number(value)
        add(label, n)
        if n and warning:
            caution.append(warning + " (" + str(n) + ").")

    def endurance(used):
        used = number(used)
        if used is None:
            return
        add("Estimated endurance remaining", max(0, 100 - used), "%")
        add("Rated endurance used", used, "%")
        if used >= 100:
            caution.append("Estimated rated endurance has been consumed; plan replacement.")
        elif used >= 80:
            caution.append("At least 80% of rated endurance has been consumed.")

    add("SMART protocol", protocol)
    add("SMART verdict", {True: "Passed", False: "Failed"}.get(smart, "Unavailable"))
    add("Model", data.get("model_name") or data.get("scsi_model_name"))
    add("Serial", data.get("serial_number"))
    add("Firmware", data.get("firmware_version") or data.get("scsi_revision"))
    capacity = number(data.get("user_capacity", {}).get("bytes"))
    if capacity is not None:
        add("Capacity", human_size(capacity))
    temp = data.get("temperature", {}).get("current")
    if type(temp) is int:
        add("Temperature", temp, " °C")
    add("Power-on hours", number(data.get("power_on_time", {}).get("hours")), " h")
    add("Power cycles", number(data.get("power_cycle_count")))

    nvme = data.get("nvme_smart_health_information_log")
    if isinstance(nvme, dict):
        warning = number(nvme.get("critical_warning"))
        add("NVMe critical warning", None if warning is None else hex(warning))
        if warning:
            bad.append("NVMe critical warning is set (" + hex(warning) + ").")
        spare = number(nvme.get("available_spare"))
        threshold = number(nvme.get("available_spare_threshold"))
        add("Available spare", spare, "%")
        add("Spare threshold", threshold, "%")
        if spare is not None and threshold is not None and spare < threshold:
            bad.append("Available spare is below the drive's threshold.")
        endurance(nvme.get("percentage_used"))
        count("Media/data integrity errors", nvme.get("media_errors"),
              "Media or data integrity errors have been recorded")
        count("Error log entries", nvme.get("num_err_log_entries"))
        count("Unsafe shutdowns", nvme.get("unsafe_shutdowns"))
        if "Temperature" not in rows and type(nvme.get("temperature")) is int:
            add("Temperature", nvme["temperature"], " °C")
        if "Power-on hours" not in rows:
            add("Power-on hours", number(nvme.get("power_on_hours")), " h")
        if "Power cycles" not in rows:
            add("Power cycles", number(nvme.get("power_cycles")))
        if warning is None:
            unknown.append("NVMe critical-warning information is missing.")
    elif protocol == "NVMe":
        unknown.append("NVMe health log is missing.")

    attrs = data.get("ata_smart_attributes", {}).get("table", [])
    # Only interpret recognized attribute names, not vendor-specific IDs alone.
    names = {
        "reallocated_sector_ct": "Reallocated sectors",
        "reallocated_event_count": "Reallocation events",
        "current_pending_sector": "Pending sectors",
        "offline_uncorrectable": "Offline uncorrectable sectors",
        "reported_uncorrect": "Reported uncorrectable errors",
        "end_to_end_error": "End-to-end errors",
    }
    for attr in attrs:
        key = str(attr.get("name", "")).lower()
        raw = number(attr.get("raw", {}).get("value"))
        if key in names:
            count(names[key], raw, names[key] + " reported")
        elif key in ("udma_crc_error_count", "interface_crc_error_count"):
            count("Interface CRC errors", raw, "Interface errors recorded; check the cable or connection")
        failed = str(attr.get("when_failed", "")).lower()
        if failed in ("now", "failing_now"):
            bad.append(str(attr.get("name", "SMART attribute")) + " reports a current threshold failure.")
        elif failed in ("past", "in_the_past"):
            caution.append(str(attr.get("name", "SMART attribute")) + " reports a past threshold failure.")
        # ATA endurance attributes vary by vendor. Preserve their original
        # values in the raw report rather than guessing a life percentage.
    if protocol == "ATA" and not attrs:
        unknown.append("ATA SMART attribute table is missing.")

    count("SCSI grown defects (reported)", data.get("scsi_grown_defect_list"),
          "The SCSI grown-defect indicator is nonzero")
    for operation in ("read", "write", "verify"):
        entry = data.get("scsi_error_counter_log", {}).get(operation, {})
        count("SCSI " + operation + " uncorrected errors", entry.get("total_uncorrected_errors"),
              "SCSI " + operation + " uncorrected errors have been recorded")
    endurance(data.get("scsi_percentage_used_endurance_indicator"))
    if bad:
        return "Bad", bad + caution + unknown, rows
    if caution:
        return "Caution", caution + unknown, rows
    if unknown:
        return "Unknown", unknown, rows
    return "Good", ["No concerning indicators were detected in the available SMART data."], rows


def human_size(value):
    n = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1000 or unit == "PB":
            return f"{n:.2f} {unit}"
        n /= 1000


def select_drive(gui):
    result = subprocess.run(
        ["lsblk", "--json", "--bytes", "--nodeps", "--paths",
         "--output", "PATH,TYPE,SIZE,MODEL,SERIAL,TRAN"],
        capture_output=True, text=True, check=True)
    disks = [d for d in json.loads(result.stdout)["blockdevices"] if d["type"] == "disk"]
    if not disks:
        raise RuntimeError("No physical disks were detected.")
    if gui:
        args = ["zenity", "--list", "--title=Drive Health - Select drive",
                "--text=Select a disk to read its SMART health information.",
                "--width=860", "--height=420", "--print-column=1",
                "--column=Device", "--column=Capacity", "--column=Model",
                "--column=Serial", "--column=Connection", "--"]
        for disk in disks:
            args.extend([disk["path"], human_size(disk["size"]),
                         disk.get("model") or "Unknown", disk.get("serial") or "Unknown",
                         disk.get("tran") or "Unknown"])
        selection = subprocess.run(args, capture_output=True, text=True)
        if selection.returncode:
            return None
        return next((d for d in disks if d["path"] == selection.stdout.strip()), None)
    for i, disk in enumerate(disks, 1):
        print(f"{i}. {disk['path']}  {human_size(disk['size'])}  {disk.get('model') or 'Unknown'}")
    choice = input("Select drive (0 to cancel): ").strip()
    return disks[int(choice) - 1] if choice.isdecimal() and 1 <= int(choice) <= len(disks) else None


def collect(device, transport):
    if not device.startswith("/dev/") or not stat.S_ISBLK(os.stat(device).st_mode):
        raise RuntimeError("Selected device is no longer a block device.")
    print("Reading SMART information; sudo may request your password.", flush=True)
    if subprocess.run(["sudo", "-v"]).returncode:
        raise RuntimeError("Administrator authentication failed or was cancelled.")

    def read(extra):
        command = ["sudo", "-n", "--", "smartctl", "-a", "--json=o", *extra, device]
        p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True)
        try:
            data = json.loads(p.stdout)
            if not isinstance(data, dict):
                data = {}
        except ValueError:
            data = {}
        lines = data.get("smartctl", {}).get("output", [])
        raw = "\n".join(str(line) for line in lines) if lines else p.stdout
        if p.stderr:
            raw = (raw or "") + "\n" + p.stderr
        # Preserve errors even when smartctl or sudo cannot return JSON.
        report = ("Command: " + " ".join(command[3:]) +
                  "\nExit status: " + str(p.returncode) + "\n\n" +
                  (raw.strip() or "No SMART report returned."))
        # Without JSON, the return code could belong to sudo or another
        # failed invocation, not the SMART health bitmask.
        status = p.returncode if data else 1
        return data, status, report

    data, status, raw = read([])
    if transport == "usb" and status & 7 and not data.get("smart_status"):
        alternative, alt_status, alt_raw = read(["-d", "sat"])
        raw += "\n\nUSB SAT fallback:\n" + alt_raw
        if alternative.get("smart_status") or alternative.get("ata_smart_attributes"):
            data, status = alternative, alt_status
    return data, status, raw


def show_gui(rating, reasons, rows, raw):
    import gui_bridge as bridge
    if bridge.active():
        return bridge.report("Drive Health", raw, status=rating,
                             metrics=[("Endurance remaining", rows.get("Estimated endurance remaining","Unavailable")),
                                      ("Temperature", rows.get("Temperature","Unavailable"))],
                             sections=[("Assessment", [("Finding", reason) for reason in reasons]),
                                       ("Drive details", list(rows.items()))])
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gdk

    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopDriveHealth")

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Drive Health")
        window.set_default_size(650, 650)
        css = Gtk.CssProvider()
        foreground = "#191919" if rating == "Caution" else "#ffffff"
        css.load_from_data((
            ".health-status { background-color: " + COLORS[rating] +
            "; color: " + foreground + "; border-radius: 12px; padding: 16px;"
            " font-size: 26px; font-weight: bold; }"
            ".drive-key-value { font-size: 24px; font-weight: bold; }").encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (panel.set_margin_top, panel.set_margin_bottom,
                       panel.set_margin_start, panel.set_margin_end):
            setter(20)
        banner = Gtk.Label(label=rating)
        banner.add_css_class("health-status")
        panel.append(banner)
        metrics = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        for title, value in (("Endurance remaining", rows.get("Estimated endurance remaining", "Unavailable")),
                             ("Temperature", rows.get("Temperature", "Unavailable"))):
            metric = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            caption = Gtk.Label(label=title, wrap=True)
            caption.add_css_class("dim-label")
            field = Gtk.Label(label=str(value), wrap=True, selectable=True)
            field.add_css_class("drive-key-value")
            metric.append(caption)
            metric.append(field)
            metrics.append(metric)
        panel.append(metrics)
        for reason in reasons:
            label = Gtk.Label(label="• " + reason, xalign=0, wrap=True)
            panel.append(label)
        panel.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        for key, value in rows.items():
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            title = Gtk.Label(label=key, xalign=0, wrap=True, hexpand=True)
            title.add_css_class("dim-label")
            field = Gtk.Label(label=str(value), xalign=1, wrap=True, selectable=True)
            field.set_max_width_chars(32)
            row.append(title)
            row.append(field)
            panel.append(row)
        notice = Gtk.Label(label="SMART is a diagnostic snapshot, not a guarantee against failure. "
                                 "Missing or vendor-specific values are not guessed.", xalign=0, wrap=True)
        notice.add_css_class("dim-label")
        panel.append(notice)
        expander = Gtk.Expander(label="Full SMART report")
        raw_scroll = Gtk.ScrolledWindow()
        raw_scroll.set_min_content_height(280)
        raw_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
        raw_view.get_buffer().set_text(raw)
        raw_scroll.set_child(raw_view)
        expander.set_child(raw_scroll)
        panel.append(expander)
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda _: window.close())
        panel.append(close)
        scroll.set_child(panel)
        window.set_child(scroll)
        window.present()

    app.connect("activate", activate)
    return app.run([])


def main():
    gui = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    try:
        disk = select_drive(gui)
        if disk is None:
            return 0
        data, status, raw = collect(disk["path"], disk.get("tran"))
        rating, reasons, rows = classify(data, status)
        rows = {"Device": disk["path"], **rows}
        rows.setdefault("Model", disk.get("model") or "Unknown")
        rows.setdefault("Capacity", human_size(disk["size"]))
        rows.setdefault("Serial", disk.get("serial") or "Unknown")
        print("\nDrive Health: " + rating)
        for reason in reasons:
            print(" - " + reason)
        for label, value in rows.items():
            print(f"{label}: {value}")
        if gui:
            return show_gui(rating, reasons, rows, raw)
        print("\nFull SMART report:\n" + raw)
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, ImportError) as error:
        print("Drive Health: " + str(error), file=sys.stderr)
        if gui:
            subprocess.run(["zenity", "--error", "--title=Drive Health",
                            "--no-markup", "--text=" + str(error)], check=False)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
