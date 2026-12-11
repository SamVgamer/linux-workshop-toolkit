"""Read-only verification and non-overwriting local file migration."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


def graphical():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def dialog(kind, title, message):
    if graphical():
        return subprocess.run(["zenity", "--" + kind, "--title=" + title,
                               "--no-markup", "--text=" + message,
                               "--width=540"]).returncode == 0
    print(message)
    if kind == "question":
        return input("Type YES to continue: ").strip() == "YES"
    return True


def select_folder(title, prompt):
    if graphical():
        print(prompt, flush=True)
        # Keep the native chooser arguments identical to the working v0.5.0
        # implementation except for the short, role-first title.
        p = subprocess.run(["zenity", "--file-selection", "--directory",
                            "--title=" + title], stdout=subprocess.PIPE, text=True)
        if p.returncode == 1:
            print("Folder selection cancelled or closed. See any Zenity errors above.", flush=True)
            return None
        if p.returncode != 0:
            raise RuntimeError(f"File chooser exited with status {p.returncode}. See terminal output.")
        return p.stdout.rstrip("\n") or None
    value = input(prompt + ": ").strip()
    return value or None


def mounted_paths():
    paths = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        if len(fields) >= 5:
            value = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
            paths.append(Path(value))
    return paths


def validate_folders(source, target, copy=False):
    source, target = Path(source).resolve(strict=True), Path(target).resolve(strict=True)
    if not source.is_dir() or not target.is_dir():
        raise ValueError("Select two existing directories.")
    if source == Path("/") or target == Path("/"):
        raise ValueError("Select specific folders, not the filesystem root.")
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("Source and destination must be separate, non-overlapping folders.")
    # Detect aliases via bind mounts and other alternate directory names.
    for a, b in ((source, target), (target, source)):
        if any(a.samefile(parent) for parent in (b, *b.parents)):
            raise ValueError("Source and destination refer to overlapping directories.")
    for mount in mounted_paths():
        if source in mount.parents or target in mount.parents:
            raise ValueError("Nested mount point detected: " + str(mount) +
                             ". Select a folder without additional mounted filesystems.")
    if not os.access(source, os.R_OK | os.X_OK) or not os.access(target, os.R_OK | os.X_OK):
        raise ValueError("Both folders must be readable and accessible.")
    # A bind-mounted alias can refer to a descendant even when canonical
    # path strings do not overlap. Compare directory identities as well.
    if source.stat().st_dev == target.stat().st_dev:
        for a, b in ((source, target), (target, source)):
            wanted = b.stat()
            for parent, dirs, _ in os.walk(a, followlinks=False):
                for name in dirs:
                    child = Path(parent) / name
                    try:
                        current = child.lstat()
                    except OSError:
                        continue
                    if (stat.S_ISDIR(current.st_mode) and
                            (current.st_dev, current.st_ino) == (wanted.st_dev, wanted.st_ino)):
                        raise ValueError("Source and destination refer to overlapping directory trees.")
    if copy:
        if not os.access(target, os.W_OK | os.X_OK):
            raise ValueError("Destination must be writable.")
        if next(target.iterdir(), None) is not None:
            raise ValueError("Destination must be empty, including hidden files. Nothing will be overwritten.")
    return source, target


def make_log(prefix, source=None, target=None):
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    candidates = [state / "linux-workshop-toolkit" / "logs", Path("/var/tmp"), Path("/tmp")]
    for directory in candidates:
        resolved = directory.resolve()
        if any(root is not None and (root == resolved or root in resolved.parents)
               for root in (source, target)):
            continue
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, path = tempfile.mkstemp(prefix="lwt-" + prefix + "-", suffix=".log", dir=directory)
        os.close(fd)
        return Path(path)
    raise ValueError("No suitable log location outside the selected directories.")


def snapshot(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def sha256_file(path, expected):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        start = os.fstat(stream.fileno())
        if not stat.S_ISREG(start.st_mode) or snapshot(start) != snapshot(expected):
            raise OSError("File changed since inventory.")
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
        if snapshot(os.fstat(stream.fileno())) != snapshot(start):
            raise OSError("File changed while being read.")
        if snapshot(path.lstat()) != snapshot(start):
            raise OSError("File was replaced or changed during verification.")
        return digest.hexdigest()


def inventory(root):
    items, errors = {}, []
    def failed(exc):
        errors.append(str(exc))
    for parent, directories, files in os.walk(root, followlinks=False, onerror=failed):
        for name in directories + files:
            path = Path(parent) / name
            relative = path.relative_to(root)
            try:
                items[relative] = path.lstat()
            except OSError as exc:
                errors.append(str(exc))
    return items, errors


def verify_tree(source, target, report, progress=False):
    source_items, source_errors = inventory(source)
    target_items, target_errors = inventory(target)
    counts = dict(files=0, links=0, directories=0, differences=0, errors=0)
    def issue(kind, path, detail=""):
        counts["errors" if kind == "ERROR" else "differences"] += 1
        report.write(f"{kind}: {str(path)!r} {detail}\n")
    for message in source_errors + target_errors:
        issue("ERROR", message)
    for rel in sorted(source_items.keys() | target_items.keys()):
        a, b = source_items.get(rel), target_items.get(rel)
        if a is None:
            issue("EXTRA", rel)
            continue
        if b is None:
            issue("MISSING", rel)
            continue
        if stat.S_IFMT(a.st_mode) != stat.S_IFMT(b.st_mode):
            issue("TYPE", rel, "Different entry types")
            continue
        try:
            if stat.S_ISREG(a.st_mode):
                if a.st_size != b.st_size:
                    issue("SIZE", rel, f"{a.st_size} vs {b.st_size} bytes")
                else:
                    if progress:
                        print(f"Verifying {str(rel)!r}", flush=True)
                    ha = sha256_file(source / rel, a)
                    hb = sha256_file(target / rel, b)
                    if ha == hb:
                        counts["files"] += 1
                        report.write(f"MATCH {ha} {str(rel)!r}\n")
                    else:
                        issue("HASH", rel, f"{ha} vs {hb}")
            elif stat.S_ISLNK(a.st_mode):
                if os.readlink(source / rel) == os.readlink(target / rel):
                    counts["links"] += 1
                else:
                    issue("LINK", rel, "Different symbolic link targets")
            elif stat.S_ISDIR(a.st_mode):
                counts["directories"] += 1
            else:
                issue("ERROR", rel, "Special file; not verified")
        except OSError as exc:
            issue("ERROR", rel, str(exc))
    # Detect additions, deletions or changes during the scan, without claiming
    # a snapshot of a directory that is actively being edited.
    for root, before in ((source, source_items), (target, target_items)):
        after, errors = inventory(root)
        for message in errors:
            issue("ERROR", message)
        for rel in sorted(before.keys() | after.keys()):
            if rel not in before or rel not in after or snapshot(before[rel]) != snapshot(after[rel]):
                issue("ERROR", root / rel, "Tree changed during verification")
    report.write("\n" + str(counts) + "\n")
    return counts


def run_verify(source, target):
    source, target = validate_folders(source, target)
    path = make_log("verify", source, target)
    print("Verification report: " + str(path), flush=True)
    with path.open("w", encoding="utf-8", errors="backslashreplace") as report:
        report.write(f"SHA-256 verification\nSource: {str(source)!r}\nDestination: {str(target)!r}\n\n")
        counts = verify_tree(source, target, report, progress=True)
    good = not counts["differences"] and not counts["errors"]
    summary = ("MATCH — verified file contents and directory entries." if good else
               "NOT VERIFIED — differences or read errors were found.")
    message = (f"{summary}\n\nMatching files: {counts['files']}\n"
               f"Matching links: {counts['links']}\nMatching directories: {counts['directories']}\n"
               f"Differences: {counts['differences']}\nErrors: {counts['errors']}\n\nReport: {path}")
    print("\n" + message)
    if graphical():
        dialog("info" if good else "warning", "Verify — result", message)
    return 0 if good else 1


def run_transfer(source, target):
    source, target = validate_folders(source, target, copy=True)
    if not dialog("question", "Data Transfer — confirm copy",
                  f"Source: {source}\n\nDestination: {target}\n\n"
                  "Copy into the empty destination, preserving folder structure and timestamps. "
                  "Existing files will not be overwritten or deleted. Unsafe symbolic links and "
                  "special files are not copied. Close programs that could change either folder."):
        return 0
    source, target = validate_folders(source, target, copy=True)
    log = make_log("transfer", source, target)
    print("Transfer log: " + str(log), flush=True)
    result = subprocess.run([
        "rsync", "--recursive", "--times", "--links", "--safe-links",
        "--ignore-existing", "--no-devices", "--no-specials", "--one-file-system",
        "--human-readable", "--info=progress2", "--stats", "--itemize-changes",
        "--log-file=" + str(log), "--", str(source) + "/", str(target) + "/",
    ])
    if result.returncode:
        message = f"Copy exited with status {result.returncode}. Some files may have been copied.\nLog: {log}"
        dialog("warning", "Data Transfer", message)
        return 1
    message = ("Copy completed. Rsync may skip unsafe links or special files. "
               "Verify checks the copied contents and detects missing or different entries.\n\n"
               f"Log: {log}\n\nRun SHA-256 verification now?")
    if dialog("question", "Data Transfer — verify", message):
        return run_verify(source, target)
    print("Copy completed; verification not run.")
    return 0


def main():
    if os.geteuid() == 0:
        print("Run as your normal user, not with sudo.", file=sys.stderr)
        return 1
    os.umask(0o077)
    tool = sys.argv[1] if len(sys.argv) == 2 else ""
    if tool not in ("Verify", "DataTransfer"):
        print("Usage: Verify or DataTransfer", file=sys.stderr)
        return 2
    try:
        action = "Data Transfer" if tool == "DataTransfer" else "Verify"
        source = select_folder("Source", action + " — step 1 of 2: select the original source folder")
        if not source:
            return 0
        destination_prompt = ("select the empty folder to copy into" if tool == "DataTransfer"
                              else "select the destination folder to compare")
        target = select_folder("Destination", action + " — step 2 of 2: " + destination_prompt)
        if not target:
            return 0
        return run_transfer(source, target) if tool == "DataTransfer" else run_verify(source, target)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"{tool}: {exc}", file=sys.stderr)
        if graphical():
            dialog("error", tool, str(exc))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
