"""Start, inspect or abort drive-firmware SMART self-tests."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from drive_health import human_size
from file_transfer import dialog, graphical, make_log
from load_tests import choose


def identity(path):
    if not re.fullmatch(r"/dev/[A-Za-z0-9_.-]+", path):
        raise ValueError("Select a whole physical disk.")
    st = os.stat(path, follow_symlinks=False)
    if not stat.S_ISBLK(st.st_mode):
        raise ValueError("Selected device is not a physical block device.")
    seq = int((Path("/sys/class/block") / Path(path).name / "diskseq").read_text())
    return st.st_rdev, seq


def disks():
    p = subprocess.run(["lsblk", "--json", "--bytes", "--paths", "--nodeps",
                        "--output", "PATH,TYPE,SIZE,MODEL,SERIAL,TRAN"],
                       capture_output=True, text=True, check=True)
    results = []
    for disk in json.loads(p.stdout)["blockdevices"]:
        if disk.get("type") != "disk":
            continue
        try:
            disk["identity"] = identity(disk["path"])
            results.append(disk)
        except (OSError, ValueError):
            continue
    return results


def smart(disk, options, transport=None):
    if identity(disk["path"]) != disk["identity"]:
        raise RuntimeError("Drive identity changed; restart Drive Test.")
    args = ["sudo", "-n", "--", "smartctl"]
    if transport:
        args += ["-d", transport]
    args += options + [disk["path"]]
    p = subprocess.run(args, capture_output=True, text=True,
                       env={**os.environ, "LC_ALL": "C"}, timeout=35)
    return p.returncode, (p.stdout + "\n" + p.stderr).strip()


def bad_command(code):
    # Lower 3 smartctl status bits indicate command/open/SMART-command errors.
    # Higher bits may merely report historical health/error-log entries.
    return code < 0 or bool(code & 7)


def show_report(title, output):
    path = make_log("drive-test")
    path.write_text(output + "\n", encoding="utf-8")
    print(output + "\n\nReport: " + str(path), flush=True)
    if graphical():
        subprocess.run(["zenity", "--text-info", "--title=" + title,
                        "--filename=" + str(path), "--width=800", "--height=570"])


def main():
    if os.geteuid() == 0:
        print("Run as your normal user.", file=sys.stderr)
        return 1
    try:
        found = disks()
        if not found:
            raise RuntimeError("No identifiable physical disks were found.")
        selected = choose("Drive Test", "Select a physical drive.",
                          [(d["path"], f"{human_size(d['size'])} | {d.get('model') or 'Unknown'} | "
                            f"{d.get('serial') or 'Unknown'}") for d in found])
        if selected is None:
            return 0
        disk = next(d for d in found if d["path"] == selected)
        action = choose("Drive Test", "Choose an operation. Drive tests run in the firmware.",
                        [("short", "Start short SMART self-test"),
                         ("long", "Start extended SMART self-test"),
                         ("status", "View current status and self-test history"),
                         ("abort", "Abort an active self-test")])
        if action is None:
            return 0
        if action in ("short", "long"):
            if not dialog("question", "Drive Test — confirm",
                          f"Start a {action} SMART self-test on {selected}?\n"
                          f"{disk.get('model') or 'Unknown'} | {disk.get('serial') or 'Unknown'}\n\n"
                          "Back up important data first. Self-tests can stress failing drives; "
                          "image failing recovery media before testing. Keep the drive connected "
                          "and powered. Extended tests may take hours. No user data is intentionally overwritten."):
                return 0
        elif action == "abort":
            if not dialog("question", "Drive Test — abort",
                          f"Request cancellation of the active firmware self-test on {selected}?"):
                return 0
        print("Reading drive information. Administrator authentication may be required.", flush=True)
        if subprocess.run(["sudo", "-v"]).returncode:
            raise RuntimeError("Administrator authentication failed or was cancelled.")
        transport = None
        code, before = smart(disk, ["-c", "-l", "selftest"])
        if bad_command(code) and disk.get("tran") == "usb":
            alt_code, alt = smart(disk, ["-d", "sat", "-c", "-l", "selftest"])
            if not bad_command(alt_code):
                transport, code, before = "sat", alt_code, alt
        if action == "status":
            show_report("Drive Test — status and history",
                        "Review the current status and the newest dated/logged test entry. "
                        "A historical pass does not prove that a newly started test passed.\n\n" + before)
            return 1 if bad_command(code) else 0
        if bad_command(code):
            show_report("Drive Test — unsupported or unavailable",
                        "The capability/self-test query was unsuccessful. No test action was sent.\n\n" + before)
            return 1
        # Never use force or captive mode; refuse to override a running test.
        if action in ("short", "long"):
            if re.search(r"(self[- ]test routine in progress|self[- ]test in progress|self[- ]test.*in progress)", before, re.I):
                show_report("Drive Test — already running",
                            "A self-test appears to be running. Use Status or Abort first.\n\n" + before)
                return 1
            args = ["-t", action]
        else:
            args = ["-X"]
        result, raw = smart(disk, args, transport)
        status = "Command reported an error; inspect the drive output." if bad_command(result) else (
            "Self-test start requested. This is NOT a completed test result. "
            "Reopen DriveTest and choose Status to see progress and the result."
            if action in ("short", "long") else "Abort requested. Reopen DriveTest and choose Status to confirm.")
        show_report("Drive Test — " + action, status + "\n\n" + raw)
        return 1 if bad_command(result) else 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print("Drive Test: " + str(exc), file=sys.stderr)
        if graphical():
            dialog("error", "Drive Test", str(exc))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
