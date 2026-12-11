"""Whole-disk cloning with explicit destructive confirmation and guarded opens."""
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import stat
import struct
import subprocess
import sys
import tempfile

# Linux UAPI block-device ioctls (supported 64-bit Ubuntu architectures).
BLKROSET = 0x125D
BLKROGET = 0x125E
BLKSSZGET = 0x1268
BLKGETSIZE64 = 0x80081272
BLKGETDISKSEQ = 0x80081280


def ioctl_number(fd, request, fmt):
    return struct.unpack(fmt, fcntl.ioctl(fd, request, bytes(struct.calcsize(fmt))))[0]


def read_lsblk(device=None):
    args = ["/usr/bin/lsblk", "--json", "--bytes", "--paths", "--tree",
            "--output", "PATH,TYPE,SIZE,LOG-SEC,RO,MODEL,SERIAL,WWN,MAJ:MIN,MOUNTPOINTS"]
    if device is not None:
        args += ["--", device]
    result = subprocess.run(args, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)["blockdevices"]


def identity(node, sysroot=Path("/sys/class/block")):
    path = node.get("path", "")
    if node.get("type") != "disk" or not re.fullmatch(r"/dev/[A-Za-z0-9_.-]+", path):
        raise ValueError("Select a whole physical disk.")
    def check(child):
        if child.get("type") not in ("disk", "part"):
            raise ValueError("Disk has active mapped devices.")
        if any(child.get("mountpoints") or []):
            raise ValueError("Disk or a partition is mounted or active as swap.")
        name = Path(child["path"]).name
        if any((sysroot / name / "holders").iterdir()):
            raise ValueError("Disk or partition has active kernel holders.")
        for sub in child.get("children", []):
            check(sub)
    check(node)
    sequence = int((sysroot / Path(path).name / "diskseq").read_text())
    size, sector = int(node["size"]), int(node["log-sec"])
    if sequence <= 0 or size <= 0 or sector <= 0 or size % sector:
        raise ValueError("Cannot establish a valid disk identity and geometry.")
    major, minor = (int(n) for n in node["maj:min"].split(":"))
    return {"path": path, "diskseq": sequence, "size": size, "sector": sector,
            "rdev": os.makedev(major, minor),
            "readonly": bool(node["ro"]),
            "model": (node.get("model") or "").strip(),
            "serial": (node.get("serial") or "").strip(),
            "wwn": (node.get("wwn") or "").strip()}


def check_pair(source, target):
    if (source["path"] == target["path"] or source["rdev"] == target["rdev"]
            or source["diskseq"] == target["diskseq"]
            or (source["wwn"] and source["wwn"] == target["wwn"])
            or (source["serial"] and source["serial"] == target["serial"]
                and source["model"] == target["model"])):
        raise ValueError("Source and destination may refer to the same drive.")
    if target["readonly"]:
        raise ValueError("Destination is read-only.")
    if target["size"] < source["size"]:
        raise ValueError("Destination must be at least as large as the source in bytes.")
    if source["sector"] != target["sector"]:
        raise ValueError("Logical sector sizes differ; raw cloning is not supported.")


def inspect(path):
    nodes = read_lsblk(path)
    if len(nodes) != 1 or nodes[0].get("path") != path:
        raise ValueError("Selected disk is no longer available.")
    result = identity(nodes[0])
    st = os.stat(path, follow_symlinks=False)
    if not stat.S_ISBLK(st.st_mode) or st.st_rdev != result["rdev"]:
        raise ValueError("Device identity could not be confirmed.")
    return result


def eligible_disks():
    disks = []
    for node in read_lsblk():
        if node.get("type") != "disk":
            continue
        try:
            disks.append(identity(node))
        except (OSError, ValueError, KeyError, TypeError):
            print("Excluded busy or unidentified disk: " + str(node.get("path")), flush=True)
    return disks


def verify_fd(fd, disk):
    st = os.fstat(fd)
    if not stat.S_ISBLK(st.st_mode) or st.st_rdev != disk["rdev"]:
        raise ValueError("Opened device does not match selected disk.")
    if (ioctl_number(fd, BLKGETDISKSEQ, "=Q") != disk["diskseq"]
            or ioctl_number(fd, BLKGETSIZE64, "=Q") != disk["size"]
            or ioctl_number(fd, BLKSSZGET, "=I") != disk["sector"]):
        raise ValueError("Opened device identity or geometry changed.")


def map_complete(path, size):
    """Require contiguous '+' records covering exactly the source domain."""
    end = 0
    try:
        for line in path.read_text().splitlines():
            fields = line.split("#", 1)[0].split()
            if not fields or fields[1] in ("?", "*", "/", "-", "+", "F", "G"):
                continue  # ddrescue current-position/status line
            if len(fields) != 3 or fields[2] != "+":
                return False
            pos, length = int(fields[0], 0), int(fields[1], 0)
            if pos != end or length <= 0:
                return False
            end += length
        return end == size
    except (OSError, ValueError, IndexError):
        return False


def worker(payload):
    if os.geteuid() != 0:
        raise ValueError("The clone worker requires sudo.")
    uid, gid = int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"])
    if uid <= 0 or gid < 0:
        raise ValueError("Run Clone from a normal user session.")
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    os.umask(0o077)
    source, target = payload
    # Re-read after sudo and refuse any change in physical identity or state.
    if inspect(source["path"]) != source or inspect(target["path"]) != target:
        raise ValueError("A selected disk changed after confirmation; restart Clone.")
    check_pair(source, target)
    if not hasattr(os, "O_EXCL") or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Required exclusive block-device open is unavailable.")
    sf = tf = None
    directory = None
    child = None
    interrupted = False
    def relay(signum, _frame):
        nonlocal interrupted
        interrupted = True
        if child is not None and child.poll() is None:
            try:
                child.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
    try:
        sf = os.open(source["path"], os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW)
        tf = os.open(target["path"], os.O_RDWR | os.O_EXCL | os.O_NOFOLLOW)
        verify_fd(sf, source)
        verify_fd(tf, target)
        # Kernel exclusive claims reject mounted/in-use block devices.
        if inspect(source["path"]) != source or inspect(target["path"]) != target:
            raise ValueError("A selected disk changed before cloning.")
        if ioctl_number(tf, BLKROGET, "=I"):
            raise ValueError("Destination is read-only.")
        directory = Path(tempfile.mkdtemp(prefix="lwt-clone-", dir="/var/tmp"))
        mapfile = directory / "clone.map"
        (directory / "devices.json").write_text(json.dumps(payload, indent=2) + "\n")
        print(f"\nClone mapfile: {mapfile}", flush=True)
        # Keep the source read-only after the run, matching Rescue.
        fcntl.ioctl(sf, BLKROSET, struct.pack("=I", 1))
        if ioctl_number(sf, BLKROGET, "=I") != 1:
            raise ValueError("Could not lock source read-only.")
        verify_fd(sf, source)
        verify_fd(tf, target)
        # Hold exclusive descriptors throughout the run. ddrescue receives
        # inherited descriptor paths rather than fresh /dev/sdX selections.
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(signum, relay)
        if interrupted:
            return 130
        child = subprocess.Popen([
            "/usr/bin/ddrescue", "--force", "--idirect", "--retry-passes=3",
            "--sector-size=" + str(source["sector"]),
            "--size=" + str(source["size"]),
            f"/proc/self/fd/{sf}", f"/proc/self/fd/{tf}", str(mapfile),
        ], pass_fds=(sf, tf))
        if interrupted:
            relay(signal.SIGINT, None)
        result = child.wait()
        os.fsync(tf)
        if interrupted or result:
            print("Clone interrupted or failed. Do not rely on the destination.", flush=True)
            return 130 if interrupted else 1
        if not map_complete(mapfile, source["size"]):
            print("Clone incomplete: some source blocks are unreadable or unverified.", flush=True)
            return 1
        print("DDrescue mapfile covers every source byte. Destination data has been flushed.", flush=True)
        return 0
    finally:
        if child is not None and child.poll() is None:
            child.send_signal(signal.SIGINT)
            child.wait()
        for fd in (tf, sf):
            if fd is not None:
                os.close(fd)
        if directory is not None:
            # Root creates and owns a private directory until all root writes
            # finish. No user-supplied output paths are opened as root.
            for entry in directory.iterdir():
                st = entry.lstat()
                if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                    os.chown(entry, uid, gid, follow_symlinks=False)
            os.chown(directory, uid, gid, follow_symlinks=False)
            print(f"Clone records: {directory}\nSource remains read-only until disconnected or explicitly changed.",
                  flush=True)


def choose(disks, title, graphical):
    if graphical:
        args = ["zenity", "--list", "--title=" + title,
                "--text=Only currently unmounted, identifiable whole disks are listed.",
                "--width=900", "--height=420", "--print-column=1",
                "--column=Device", "--column=Capacity (GB)", "--column=Model",
                "--column=Serial", "--column=Read-only", "--"]
        for disk in disks:
            args += [disk["path"], f"{disk['size']/1e9:.2f}", disk["model"] or "Unknown",
                     disk["serial"] or "Unknown", "Yes" if disk["readonly"] else "No"]
        p = subprocess.run(args, capture_output=True, text=True)
        selected = p.stdout.strip() if p.returncode == 0 else None
        return next((d for d in disks if d["path"] == selected), None)
    print(title)
    for i, disk in enumerate(disks, 1):
        print(f"{i}. {disk['path']} {disk['size']/1e9:.2f} GB {disk['model']} {disk['serial']}")
    value = input("Select disk (0 to cancel): ").strip()
    return disks[int(value)-1] if value.isdecimal() and 1 <= int(value) <= len(disks) else None


def frontend():
    from file_transfer import dialog, graphical
    if os.geteuid() == 0:
        raise ValueError("Run Clone as your normal user.")
    if len(sys.argv) != 1:
        raise ValueError("Usage: Clone")
    gui = graphical()
    disks = eligible_disks()
    if len(disks) < 2:
        raise ValueError("At least two unmounted, identifiable whole disks are required.")
    source = choose(disks, "Clone — select SOURCE disk", gui)
    if source is None:
        return 0
    targets = []
    for disk in disks:
        try:
            check_pair(source, disk)
            targets.append(disk)
        except ValueError:
            pass
    if not targets:
        raise ValueError("No eligible destination with sufficient capacity and matching sector size.")
    target = choose(targets, "Clone — select DESTINATION disk (will be overwritten)", gui)
    if target is None:
        return 0
    check_pair(source, target)

    def describe(d):
        return (f"{d['path']} — {d['size']:,} bytes\nModel: {d['model'] or 'Unknown'}\n"
                f"Serial: {d['serial'] or 'Unknown'}\nLogical sector: {d['sector']} bytes")
    summary = ("SOURCE (read only):\n" + describe(source) +
               "\n\nDESTINATION (OVERWRITTEN):\n" + describe(target) +
               "\n\nAll existing destination data must be considered lost. "
               "Only the source-sized region is copied; a larger target is not automatically "
               "resized and trailing data may remain. Unreadable source sectors may retain old "
               "destination contents. Do not disconnect either drive. Use spare disks for alpha testing.")
    if not dialog("question", "Clone — destructive operation", summary):
        return 0
    token = "ERASE " + target["path"]
    if gui:
        p = subprocess.run(["zenity", "--entry", "--title=Clone — final confirmation",
                            "--text=Type " + token + " to overwrite the destination."],
                           capture_output=True, text=True)
        answer = p.stdout.rstrip("\n") if p.returncode == 0 else ""
    else:
        answer = input("Type " + token + " to overwrite the destination: ")
    if answer != token:
        print("Cancelled. No clone started.")
        return 0
    print("Administrator authentication is required to open the disks.", flush=True)
    result = subprocess.run([
        "sudo", "--", "/usr/bin/python3", "-I", str(Path(__file__).resolve()),
        "--worker", json.dumps([source, target]),
    ]).returncode
    if result:
        dialog("warning", "Clone", "Clone did not finish successfully. Review the terminal and mapfile.")
    else:
        dialog("info", "Clone", "DDrescue reports every source byte copied. Review the clone records before use.")
    return result


def main():
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--worker":
            return worker(json.loads(sys.argv[2]))
        return frontend()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("Clone: " + str(exc), file=sys.stderr)
        if os.geteuid() != 0:
            from file_transfer import dialog, graphical
            if graphical():
                dialog("error", "Clone", str(exc))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
