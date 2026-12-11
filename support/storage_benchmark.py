"""Bounded filesystem benchmarks. Never pass a raw device or existing user file to fio."""
import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

from file_transfer import dialog, graphical, make_log, select_folder
import load_tests as load
import sensor_info as sensors

GIB = 1024**3
PRESETS = {"Quick": GIB, "Standard": 4*GIB, "Extended": 32*GIB}
LOCAL_FS = {"ext4", "ext3", "ext2", "xfs", "f2fs", "btrfs", "vfat", "exfat", "ntfs3"}
FILENAME = "payload.bin"
FIO = "/usr/bin/fio"
PHASE_TIMEOUT = 1800
TEMP_FALLBACK = 75.


@dataclass(frozen=True)
class Phase:
    row: str
    direction: str
    block: int
    depth: int
    random: bool = False

    @property
    def label(self):
        return self.row + " " + self.direction


# The first complete sequential write initializes every byte before any read.
PHASES = (
    Phase("SEQ 1MiB Q32", "write", 1048576, 32),
    Phase("SEQ 1MiB Q32", "read", 1048576, 32),
    Phase("SEQ 1MiB Q1", "write", 1048576, 1),
    Phase("SEQ 1MiB Q1", "read", 1048576, 1),
    Phase("RND 4KiB Q32", "write", 4096, 32, True),
    Phase("RND 4KiB Q32", "read", 4096, 32, True),
    Phase("RND 4KiB Q1", "write", 4096, 1, True),
    Phase("RND 4KiB Q1", "read", 4096, 1, True),
)
ROWS = tuple(dict.fromkeys(p.row for p in PHASES))


def query(args):
    p = subprocess.run(args, capture_output=True, text=True, timeout=10,
                       env={**os.environ, "LC_ALL": "C"})
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or "Command failed: " + args[0])
    return json.loads(p.stdout)


def dev_number(st):
    return f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}"


def block_leaves(number, root=Path("/sys/dev/block")):
    """Resolve partitions and stacked block devices to their physical leaves."""
    found = set()
    visited = set()
    def visit(node):
        node = node.resolve(strict=True)
        if node in visited:
            return
        visited.add(node)
        slaves = list((node / "slaves").glob("*"))
        if slaves:
            for child in slaves:
                visit(child)
        elif (node / "partition").exists():
            visit(node.parent)
        else:
            if re.match(r"^(?:loop|ram|zram|nbd|fd|sr|dm-)", node.name):
                raise ValueError("Unsupported virtual, optical or image-backed storage: " + node.name)
            found.add(node)
    try:
        visit(root / number)
    except FileNotFoundError:
        raise ValueError("The selected filesystem does not resolve to a local block device.") from None
    if not found:
        raise ValueError("No physical backing device could be identified.")
    return tuple(sorted(found))


def device_description(node):
    name = node.name
    try:
        data = query(["lsblk", "--json", "--bytes", "--nodeps", "--output",
                      "NAME,MODEL,TRAN,SIZE,TYPE", "/dev/" + name])
        info = data["blockdevices"][0]
    except (OSError, ValueError, KeyError, IndexError, RuntimeError, subprocess.SubprocessError):
        info = {}
    description = f"/dev/{name}: {str(info.get('model') or sensors.text(node / 'device/model') or 'Model unavailable').strip()}"
    description += f" • {info.get('tran') or 'transport unavailable'}"
    if isinstance(info.get("size"), (float, int)):
        description += f" • {info['size']/1e9:.1f} GB"
    # Report only directly associated USB or PCIe link attributes. Do not
    # invent negotiated SATA rates or confuse a controller link with throughput.
    for ancestor in (node, *node.parents):
        if (ancestor / "idVendor").is_file() and (ancestor / "speed").is_file():
            speed = sensors.text(ancestor / "speed")
            if speed:
                description += f" • reported USB link {speed} Mb/s"
                break
    else:
        if name.startswith("nvme"):
            for ancestor in node.parents:
                speed = sensors.text(ancestor / "current_link_speed")
                width = sensors.text(ancestor / "current_link_width")
                if speed and width:
                    description += f" • reported PCIe link {speed}, x{width}"
                    break
    return description


@dataclass(frozen=True)
class Target:
    folder: Path
    source: str
    mount: str
    fstype: str
    number: str
    leaves: tuple

    def description(self):
        return (f"Folder: {self.folder}\nMount: {self.mount} • {self.fstype}\n"
                f"Source: {self.source}\n" + "\n".join(device_description(n) for n in self.leaves))


def target_info(folder):
    path = Path(folder).resolve(strict=True)
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise ValueError("Select an existing writable folder.")
    info = query(["findmnt", "--json", "--target", str(path), "--output",
                  "SOURCE,TARGET,FSTYPE,MAJ:MIN,OPTIONS"])["filesystems"][0]
    number = dev_number(path.stat())
    if info["fstype"] not in LOCAL_FS or "ro" in info["options"].split(","):
        raise ValueError("Select a writable local block-backed filesystem. Network shares, RAM disks and images are excluded.")
    if info["maj:min"] != number:
        raise ValueError("Filesystem device identity is ambiguous (e.g. some Btrfs or FUSE mounts).")
    leaves = block_leaves(number)
    return Target(path, info["source"], info["target"], info["fstype"], number, leaves)


def check_space(folder, size, allocated=False):
    space = os.statvfs(folder)
    available = space.f_bavail * space.f_frsize
    needed = GIB + (0 if allocated else size)
    if available < needed:
        raise ValueError(f"Insufficient available space: keep at least 1 GiB free "
                         f"after allocating the test file (available {available/GIB:.2f} GiB).")


def identity(st):
    return st.st_dev, st.st_ino


def mount_id(fd):
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split()[1])
    raise RuntimeError("Mount identity unavailable.")


class Scratch:
    """Private, descriptor-anchored directory and an exclusively created file.
    Never recursively remove a directory or operate on an arbitrary filename.
    """
    def __init__(self, target, size):
        self.target, self.size = target, size
        self.parent_fd = self.dir_fd = self.file_fd = None
        self.name = None
        self.cleanup_error = None

    def __enter__(self):
        try:
            self.parent_fd = os.open(self.target.folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if dev_number(os.fstat(self.parent_fd)) != self.target.number:
                raise ValueError("Selected filesystem changed.")
            self.mount = mount_id(self.parent_fd)
            self.parent_identity = identity(os.fstat(self.parent_fd))
            check_space(self.parent_fd, self.size)
            name = ".lwt-benchmark-" + secrets.token_hex(12)
            os.mkdir(name, 0o700, dir_fd=self.parent_fd)
            self.name = name
            self.dir_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                  dir_fd=self.parent_fd)
            self.dir_identity = identity(os.fstat(self.dir_fd))
            if mount_id(self.dir_fd) != self.mount:
                raise ValueError("Scratch directory is on a different mount.")
            self.file_fd = os.open(FILENAME, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                   0o600, dir_fd=self.dir_fd)
            self.file_identity = identity(os.fstat(self.file_fd))
            os.ftruncate(self.file_fd, self.size)
            self.verify()
            return self
        except BaseException:
            self.close()
            raise

    def verify(self):
        current = os.open(self.target.folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if identity(os.fstat(current)) != self.parent_identity or mount_id(current) != self.mount:
                raise ValueError("Selected mount or directory changed.")
        finally:
            os.close(current)
        if identity(os.stat(self.name, dir_fd=self.parent_fd, follow_symlinks=False)) != self.dir_identity:
            raise ValueError("Scratch directory changed.")
        item = os.stat(FILENAME, dir_fd=self.dir_fd, follow_symlinks=False)
        if (identity(item) != self.file_identity or not stat.S_ISREG(item.st_mode)
                or item.st_nlink != 1 or item.st_size != self.size):
            raise ValueError("Scratch file changed; refusing further I/O.")

    def close(self):
        try:
            if self.dir_fd is not None and self.file_fd is not None:
                try:
                    item = os.stat(FILENAME, dir_fd=self.dir_fd, follow_symlinks=False)
                    if identity(item) != self.file_identity or not stat.S_ISREG(item.st_mode):
                        raise ValueError("Scratch file replaced; left untouched.")
                    os.unlink(FILENAME, dir_fd=self.dir_fd)
                except FileNotFoundError:
                    pass
            if self.name is not None and self.parent_fd is not None:
                item = os.stat(self.name, dir_fd=self.parent_fd, follow_symlinks=False)
                if self.dir_fd is None or identity(item) != self.dir_identity:
                    raise ValueError("Scratch directory identity unavailable or changed; left untouched.")
                os.rmdir(self.name, dir_fd=self.parent_fd)
        except (OSError, ValueError) as error:
            self.cleanup_error = str(error)
        finally:
            for fd in (self.file_fd, self.dir_fd, self.parent_fd):
                if fd is not None:
                    os.close(fd)
            self.file_fd = self.dir_fd = self.parent_fd = None

    def __exit__(self, *_):
        self.close()


def fio_command(phase, size):
    if phase not in PHASES or type(size) is not int or size <= 0 or size % 1048576:
        raise ValueError("Invalid benchmark workload.")
    rw = ("rand" if phase.random else "") + phase.direction
    args = [FIO, "--name=lwt", "--filename=" + FILENAME, "--allow_file_create=0",
            "--size=" + str(size), "--io_size=" + str(size), "--rw=" + rw,
            "--bs=" + str(phase.block), "--iodepth=" + str(phase.depth),
            "--numjobs=1", "--ioengine=libaio", "--direct=1", "--thread=1",
            "--fallocate=none", "--overwrite=1", "--group_reporting=1",
            "--eta=never", "--output-format=json", "--status-interval=1",
            "--randrepeat=1", "--invalidate=1"]
    if phase.direction == "read":
        args.append("--readonly")
    else:
        args.extend(["--refill_buffers=1", "--end_fsync=1"])
    if phase.random:
        args.append("--runtime=15")
    return args


class JsonStream:
    """fio --status-interval emits consecutive JSON objects, not one document."""
    def __init__(self):
        self.buffer = ""
        self.last = None
        self.decoder = json.JSONDecoder()

    def feed(self, text):
        self.buffer += text
        objects = []
        while self.buffer.strip():
            self.buffer = self.buffer.lstrip()
            try:
                value, end = self.decoder.raw_decode(self.buffer)
            except json.JSONDecodeError:
                if len(self.buffer) > 2*1024*1024:
                    raise ValueError("Unexpected or oversized fio JSON output.")
                break
            if not isinstance(value, dict):
                raise ValueError("Invalid fio JSON object.")
            self.buffer = self.buffer[end:]
            self.last = value
            objects.append(value)
        return objects


@dataclass(frozen=True)
class Result:
    mbps: float
    iops: float
    latency_ms: float | None
    p99_ms: float | None
    bytes: int
    seconds: float


def numeric(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def read_stats(document, phase):
    jobs = document.get("jobs")
    if not isinstance(jobs, list) or len(jobs) != 1:
        raise ValueError("Expected one fio job.")
    job = jobs[0]
    if job.get("error") != 0:
        raise ValueError(f"fio job reported error {job.get('error')}.")
    row = job.get(phase.direction, {})
    if row.get("short_ios", 0) or row.get("drop_ios", 0):
        raise ValueError("fio reported short or dropped I/O.")
    values = [row.get(k) for k in ("io_bytes", "total_ios", "runtime", "bw_bytes", "iops")]
    if any(not numeric(v) or v < 0 for v in values):
        raise ValueError("Missing or invalid fio statistics.")
    return row


def result_from(document, phase, size):
    row = read_stats(document, phase)
    count = row["io_bytes"]
    if count <= 0 or count > size or row["runtime"] <= 0 or row["total_ios"] <= 0:
        raise ValueError("No valid bounded I/O result.")
    if not phase.random and count != size:
        raise ValueError("Sequential pass did not complete the entire file.")
    mean = row.get("lat_ns", {}).get("mean")
    p99 = row.get("clat_ns", {}).get("percentile", {}).get("99.000000")
    return Result(row["bw_bytes"]/1e6, row["iops"],
                  mean/1e6 if numeric(mean) and mean >= 0 else None,
                  p99/1e6 if numeric(p99) and p99 >= 0 else None,
                  int(count), row["runtime"]/1000)


def interval_readings(phase, previous, row):
    """Derive interval throughput and IOPS from cumulative fio statistics."""
    before = previous or {"io_bytes": 0, "total_ios": 0, "runtime": 0, "lat_ns": {"mean": 0}}
    elapsed = (row["runtime"]-before["runtime"])/1000
    count = row["total_ios"]-before["total_ios"]
    size = row["io_bytes"]-before["io_bytes"]
    if elapsed <= 0 or count < 0 or size < 0:
        return {}
    mean, old_mean = row.get("lat_ns", {}).get("mean"), before.get("lat_ns", {}).get("mean")
    latency = None
    if count and numeric(mean) and numeric(old_mean):
        total = mean*row["total_ios"] - old_mean*before["total_ios"]
        if total >= 0:
            latency = total/count/1e6
    direction = phase.direction.capitalize()
    return {key: sensors.Reading(key, label, group, unit, value)
            for key, label, group, unit, value in (
                ("storage:" + phase.direction + ":bw", direction, "storage_bw", "MB/s", size/elapsed/1e6),
                ("storage:" + phase.direction + ":iops", direction, "storage_iops", "IOPS", count/elapsed),
                ("storage:" + phase.direction + ":lat", direction, "storage_latency", "ms", latency))}


def drive_temperatures(leaves, root=Path("/sys/class/hwmon")):
    if not leaves:
        return {}
    result = {}
    for chip in sorted(root.glob("hwmon*")):
        driver = sensors.text(chip / "name")
        if driver not in ("nvme", "drivetemp"):
            continue
        device = (chip / "device").resolve()
        owners = []
        for leaf in leaves:
            candidates = {leaf, leaf.parent, (leaf / "device").resolve()}
            if device in candidates or chip.resolve().parent in candidates:
                owners.append(leaf.name)
        if len(owners) != 1:
            continue
        for key, reading in sensors.hwmon_readings(chip.parent).items():
            if reading.group != "temperature" or not key.startswith(str(chip.resolve()) + ":"):
                continue
            base, channel = key.rsplit(":", 1)
            threshold = sensors.integer(Path(base) / channel.replace("_input", "_crit"))
            cutoff = min(TEMP_FALLBACK, threshold/1000-5) if threshold is not None and 40000 <= threshold <= 150000 else TEMP_FALLBACK
            result[key] = (sensors.Reading(key, owners[0] + " · " + reading.label,
                                           "drive_temp", "°C", reading.value), cutoff)
    return result


class StorageRun:
    def __init__(self, target, size, logpath):
        self.target, self.size, self.logpath = target, size, logpath
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.frames = []
        self.results = {}
        self.phase = None
        self.index = 0
        self.elapsed = 0.
        self.reason = None
        self.cleanup_error = None
        self.bytes_written = 0
        self.temperature_available = False
        self.latest = {}

    def snapshot(self):
        with self.lock:
            return tuple(self.frames), dict(self.results)

    def record(self, elapsed, readings):
        with self.lock:
            self.frames.append((elapsed, dict(readings)))
            # Retain up to 30 minutes of live history; final result rows are separate.
            if len(self.frames) > 1800:
                del self.frames[:-1800]

    def request_cancel(self, *_):
        self.cancel.set()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, name="lwt-storage")
            self.thread.start()

    def run(self):
        scratch = Scratch(self.target, self.size)
        started = time.monotonic()
        try:
            if self.cancel.is_set():
                self.reason = "Cancelled"
                return
            with scratch, self.logpath.open("a", encoding="utf-8") as log:
                log.write(self.target.description() + f"\nFile size: {self.size} bytes\n")
                for index, phase in enumerate(PHASES):
                    if self.cancel.is_set():
                        self.reason = "Cancelled"
                        break
                    scratch.verify()
                    check_space(scratch.dir_fd, self.size,
                                allocated=index != 0 and self.target.fstype != "btrfs")
                    self.phase, self.index = phase, index
                    # Separate phases visually instead of connecting unlike workloads.
                    self.record(time.monotonic()-started, {})
                    result = self.run_phase(scratch, phase, started, log)
                    if result is None:
                        break
                    with self.lock:
                        self.results[(phase.row, phase.direction)] = result
                    print(f"{phase.label}: {result.mbps:.2f} MB/s, {result.iops:.0f} IOPS", flush=True)
                if len(self.results) != len(PHASES) and not self.reason:
                    self.reason = "Incomplete suite"
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, IndexError) as error:
            self.reason = str(error)
        finally:
            self.cleanup_error = scratch.cleanup_error
            self.elapsed = time.monotonic() - started
            self.finished.set()

    def run_phase(self, scratch, phase, started, log):
        stream = JsonStream()
        offset = 0
        previous = None
        process = None
        begin = time.monotonic()
        last_temp = {}
        temp_limits = {}
        last_poll = -1.
        current = {}
        last_rate = None
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            def drain():
                nonlocal offset, previous, current, last_rate
                while True:
                    block = os.pread(stdout.fileno(), 262144, offset)
                    if not block:
                        break
                    offset += len(block)
                    for doc in stream.feed(block.decode("utf-8", errors="replace")):
                        row = read_stats(doc, phase)
                        values = interval_readings(phase, previous, row)
                        if values:
                            current = values
                            last_rate = time.monotonic()
                            self.record(last_rate-started, {**values, **last_temp})
                        previous = row
            try:
                initial = drive_temperatures(self.target.leaves)
                last_temp = {key: r for key, (r, _) in initial.items()}
                self.temperature_available |= any(r.value is not None for r in last_temp.values())
                if last_temp:
                    self.record(time.monotonic()-started, last_temp)
                temp_limits = {key: limit for key, (r, limit) in initial.items() if r.value is not None}
                for key, (r, limit) in initial.items():
                    if r.value is not None and r.value >= limit:
                        raise ValueError(f"Storage thermal cutoff: {r.label} {r.value:g}°C (limit {limit:g}°C).")
                process = subprocess.Popen(fio_command(phase, self.size),
                    cwd=f"/proc/self/fd/{scratch.dir_fd}", pass_fds=(scratch.dir_fd,),
                    stdout=stdout, stderr=stderr, start_new_session=True,
                    env={**os.environ, "LC_ALL": "C"})
                while True:
                    now = time.monotonic()
                    self.elapsed = now-started
                    if self.cancel.is_set():
                        self.reason = "Cancelled"
                        break
                    if now-begin >= PHASE_TIMEOUT:
                        self.reason = "Phase watchdog expired"
                        break
                    if now-last_poll >= 1:
                        scratch.verify()
                        check_space(scratch.dir_fd, self.size, allocated=True)
                        temp = drive_temperatures(self.target.leaves)
                        last_temp = {key: r for key, (r, _) in temp.items()}
                        self.temperature_available |= any(r.value is not None for r in last_temp.values())
                        for key, limit in temp_limits.items():
                            if key not in last_temp or last_temp[key].value is None:
                                self.reason = "Previously readable drive temperature became unavailable."
                                break
                        for key, (r, limit) in temp.items():
                            if r.value is not None:
                                temp_limits.setdefault(key, limit)
                                if r.value >= limit:
                                    self.reason = f"Storage thermal cutoff: {r.label} {r.value:g}°C (limit {limit:g}°C)."
                                    break
                        self.latest = {**current, **last_temp}
                        # Preserve temperature-only samples when I/O stalls,
                        # without breaking each normal interval line.
                        if last_temp and (self.reason or last_rate is None or now-last_rate > 2):
                            self.record(self.elapsed, dict(last_temp))
                        last_poll = now
                    if self.reason:
                        break
                    drain()
                    self.latest = {**current, **last_temp}
                    code = process.poll()
                    if code is not None:
                        drain()
                        if code != 0 or stream.last is None or stream.buffer.strip():
                            self.reason = f"fio exited with status {code}, or incomplete JSON result."
                            break
                        result = result_from(stream.last, phase, self.size)
                        return result
                    self.cancel.wait(.2)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                self.reason = str(error)
            finally:
                if process is not None:
                    load.stop_group(process)
                    process.wait()
                if phase.direction == "write" and previous is not None:
                    self.bytes_written += min(self.size, int(previous["io_bytes"]))
                # Preserve diagnostics and the last JSON object, not megabytes
                # of duplicated cumulative status dumps.
                log.write("\n\n" + phase.label + "\n")
                if stream.last is not None:
                    log.write(json.dumps(stream.last, indent=2) + "\n")
                detail = os.pread(stderr.fileno(), 32768, 0).decode("utf-8", errors="replace").strip()
                if detail:
                    log.write(detail + "\n")
                    if self.reason:
                        self.reason += "\n" + detail[-1600:]
                log.flush()
        return None


def fmt(value, digits=2):
    return "—" if value is None else f"{value:,.{digits}f}"


def result_lines(results):
    lines = ["Workload | Read / Write MB/s | Read / Write IOPS | Mean R/W ms | P99 completion R/W ms"]
    for row in ROWS:
        r, w = results.get((row, "read")), results.get((row, "write"))
        def pair(key, digits):
            return " / ".join(fmt(getattr(value, key) if value else None, digits) for value in (r, w))
        lines.append(f"{row} | {pair('mbps', 2)} | {pair('iops', 0)} | {pair('latency_ms', 3)} | {pair('p99_ms', 3)}")
    return "\n".join(lines)


def result_window(run, summary=None):
    import gui_bridge as bridge
    if bridge.active():
        charts=[("Throughput (MB/s)","storage_bw","MB/s"),("IOPS","storage_iops","IOPS"),
                ("Mean I/O latency (ms)","storage_latency","ms"),("Drive temperature (°C)","drive_temp","°C")]
        def data():
            frames,results=run.snapshot()
            table=[["Workload","Read MB/s","Write MB/s","Read IOPS","Write IOPS","Mean R/W ms","P99 clat R/W ms"]]
            for row in ROWS:
                r,w=results.get((row,"read")),results.get((row,"write"))
                def pair(key,digits):
                    return " / ".join(fmt(getattr(v,key) if v else None,digits) for v in (r,w))
                table.append([row,fmt(r.mbps if r else None),fmt(w.mbps if w else None),
                              fmt(r.iops if r else None,0),fmt(w.iops if w else None,0),
                              pair("latency_ms",3),pair("p99_ms",3)])
            peak=max((r.value for _,readings in frames for r in readings.values()
                      if r.group=="drive_temp" and r.value is not None),default=None)
            metrics=[("Peak sampled drive temperature",sensors.value_text(peak,"°C")),
                     ("Completed workloads",f"{len(results)}/8"),("Elapsed",f"{run.elapsed:.1f}s")]
            return frames,table,metrics,len(results)
        def snapshot():
            frames,table,metrics,count=data()
            return {"detail":(run.phase.label if run.phase else "Preparing")+" • "+run.target.description()
                    +("\n"+run.reason if run.reason else ""), "frames":frames,"charts":charts,
                    "metrics":metrics,"table":table,"fraction":count/8}
        if summary is None:
            return bridge.monitor(run,"Storage benchmark",snapshot)
        frames,table,metrics,_=data()
        return bridge.report("Storage Benchmark",summary,status=summary.splitlines()[0],
                             charts=charts,frames=frames,metrics=metrics,table=table)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib, Gio, Gdk
    if not Gtk.init_check():
        raise RuntimeError("GTK display unavailable.")
    live = summary is None
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopStorage",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Storage Benchmark")
        window.set_default_size(1050, 780)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (outer.set_margin_top, outer.set_margin_bottom, outer.set_margin_start, outer.set_margin_end):
            setter(16)
        title = Gtk.Label(label="Storage benchmark" if live else summary.splitlines()[0], wrap=True, xalign=0)
        title.add_css_class("title-1")
        if not live:
            css = Gtk.CssProvider()
            color = "#1672bd" if summary.startswith("COMPLETED") else "#e4b526"
            fg = "#ffffff" if color == "#1672bd" else "#191919"
            css.load_from_data(f".storage-result {{ background-color: {color}; color: {fg}; border-radius: 10px; padding: 12px; }}".encode())
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            title.add_css_class("storage-result")
            title.set_xalign(.5)
        outer.append(title)
        target = Gtk.Label(label=run.target.description() + f"\nTest file: {run.size/GIB:g} GiB • direct I/O", wrap=True, xalign=0)
        outer.append(target)
        table = Gtk.Grid(column_spacing=14, row_spacing=10, column_homogeneous=False)
        cells = {}
        for col, label in enumerate(("Workload", "Read MB/s", "Write MB/s", "Read IOPS", "Write IOPS", "Mean latency R/W (ms)", "P99 clat R/W (ms)")):
            heading = Gtk.Label(label=label, wrap=True, xalign=0)
            heading.add_css_class("heading")
            table.attach(heading, col, 0, 1, 1)
        for index, row in enumerate(ROWS, 1):
            table.attach(Gtk.Label(label=row, xalign=0), 0, index, 1, 1)
            for col in range(1, 7):
                cell = Gtk.Label(label="—", selectable=True, xalign=0)
                cell.add_css_class("title-3" if col in (1, 2) else "numeric")
                table.attach(cell, col, index, 1, 1)
                cells[row, col] = cell
        outer.append(table)
        detail = Gtk.Label(label="", xalign=0, wrap=True, selectable=True)
        outer.append(detail)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        graphs = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        updates = []
        for i, (label, group, unit) in enumerate((
            ("Throughput (MB/s)", "storage_bw", "MB/s"),
            ("IOPS", "storage_iops", "IOPS"),
            ("Mean I/O latency (ms)", "storage_latency", "ms"),
            ("Drive temperature (°C)", "drive_temp", "°C"))):
            panel, update = sensors.graph_panel(Gtk, label, group, unit)
            graphs.attach(panel, i%2, i//2, 1, 1)
            updates.append((panel, update, group))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.append(graphs)
        if not live:
            report = Gtk.Expander(label="Full report and log paths")
            report.set_child(Gtk.Label(label=summary, xalign=0, wrap=True, selectable=True))
            body.append(report)
        scroll.set_child(body)
        outer.append(scroll)
        progress = Gtk.ProgressBar(show_text=True)
        if live:
            outer.append(progress)
        button = Gtk.Button(label="Cancel benchmark" if live else "Close")
        outer.append(button)

        def refresh():
            frames, results = run.snapshot()
            for row in ROWS:
                r, w = results.get((row, "read")), results.get((row, "write"))
                for col, value, key, digits in ((1, r, "mbps", 2), (2, w, "mbps", 2),
                                                (3, r, "iops", 0), (4, w, "iops", 0)):
                    cells[row, col].set_text(fmt(getattr(value, key) if value else None, digits))
                for col, key in ((5, "latency_ms"), (6, "p99_ms")):
                    cells[row, col].set_text(" / ".join(fmt(getattr(v, key) if v else None, 3) for v in (r, w)))
            for panel, update, group in updates:
                visible = group != "drive_temp" or any(r.group == group and r.value is not None
                    for _, readings in frames for r in readings.values())
                panel.set_visible(visible)
                if visible:
                    update(frames)
            status = (run.phase.label if run.phase else "Preparing") if live else summary.splitlines()[0]
            peak = max((r.value for _, readings in frames for r in readings.values()
                        if r.group == "drive_temp" and r.value is not None), default=None)
            if peak is not None:
                status += f" • Peak sampled drive temperature: {peak:.1f}°C"
            detail.set_text(f"{status} • {run.elapsed:.1f}s • {len(results)}/8 phases completed"
                            + ("\nDrive temperature unavailable (no accessible mapped sensor)." if not run.temperature_available else "")
                            + ("\n" + run.reason if run.reason else "")
                            + ("\nCleanup warning: " + run.cleanup_error if run.cleanup_error else ""))
            if live:
                progress.set_fraction(len(results)/len(PHASES))
                progress.set_text(f"{len(results)} of {len(PHASES)} workloads complete")
                if run.finished.is_set():
                    window.destroy()
                    application.quit()
                    return False
            return True
        if live:
            button.connect("clicked", run.request_cancel)
            def close_requested(_):
                run.request_cancel()
                return True
            window.connect("close-request", close_requested)
            GLib.timeout_add(1000, refresh)
            GLib.idle_add(lambda: (run.start(), False)[1])
        else:
            button.connect("clicked", lambda _: window.close())
            refresh()
        window.set_child(outer)
        window.present()
    app.connect("activate", activate)
    app.run([])


def main():
    parser = argparse.ArgumentParser(description="Benchmark a temporary file on a mounted local filesystem.")
    parser.add_argument("--text", action="store_true", help="Use terminal progress and results.")
    args = parser.parse_args()
    if os.geteuid() == 0:
        print("Run as your normal user, not root.", file=sys.stderr)
        return 1
    os.umask(0o077)
    try:
        version = subprocess.run([FIO, "--version"], capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        if not version.startswith("fio-"):
            raise RuntimeError("Flexible I/O Tester is not installed at /usr/bin/fio.")
        folder = select_folder("Benchmark folder", "Choose a writable folder on the drive to benchmark.")
        if folder is None:
            return 0
        target = target_info(folder)
        preset = load.choose("Storage benchmark size", target.description(),
                             [(name, f"{size/GIB:g} GiB file; up to {4*size/GIB:g} GiB benchmark writes")
                              for name, size in PRESETS.items()])
        if preset is None:
            return 0
        size = PRESETS[preset]
        if target.fstype == "vfat" and size >= 4*GIB:
            raise ValueError("FAT32 cannot hold this test file. Choose Quick.")
        check_space(target.folder, size)
        if not dialog("question", "Confirm storage benchmark",
                      target.description() + f"\n\n{preset}: {size/GIB:g} GiB scratch file; at most {4*size/GIB:g} GiB of fio write I/O "
                      "(plus filesystem overhead and device write amplification).\n"
                      "This tests the selected filesystem, not the raw disk. A unique private temporary file is created and removed. "
                      "Never benchmark a failing recovery drive or irreplaceable data. Back up important data. "
                      "Stop if the drive overheats. Some drives do not expose temperature without privileged SMART access. "
                      "The extended pass may reveal cache exhaustion but does not guarantee it. No sudo is used."):
            return 0
        run = StorageRun(target, size, make_log("storage-benchmark"))
        previous = {}
        try:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                previous[sig] = signal.signal(sig, run.request_cancel)
            if graphical() and not args.text:
                try:
                    result_window(run)
                except (ImportError, OSError, ValueError, RuntimeError) as error:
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
        frames, results = run.snapshot()
        csv_path = sensors.export_history(frames, "storage-history")
        status = "COMPLETED" if not run.reason and not run.cleanup_error and len(results) == 8 else "INCOMPLETE"
        summary = (f"{status}\n{target.description()}\n{version} • {preset} • {size/GIB:g} GiB file\n"
                   f"Elapsed: {run.elapsed:.1f}s\nDirect I/O, libaio, one worker; decimal MB/s. "
                   "Sequential full file passes; random up to 15 seconds or one file-size of I/O. "
                   "Write phases request an end fsync; scores do not necessarily include flush time. "
                   "Latency is mean total I/O latency; P99 is completion latency.\n"
                   f"Observed fio write bytes: {run.bytes_written:,} (partial totals may undercount after cancellation)\n"
                   + result_lines(results) + "\n"
                   + ("Stop: " + run.reason + "\n" if run.reason else "")
                   + ("Cleanup warning: " + run.cleanup_error + "\n" if run.cleanup_error else "")
                   + ("Drive temperature unavailable; thermal monitoring incomplete.\n" if not run.temperature_available else
                      "Accessible drive temperatures checked against conservative software limits; not manufacturer ratings.\n")
                   + f"CSV: {csv_path}\nLog: {run.logpath}\n"
                   "Filesystem, cache, encryption, other activity and free space affect performance. Compare matching settings.")
        print(summary, flush=True)
        with run.logpath.open("a", encoding="utf-8") as log:
            log.write("\n\nToolkit summary:\n" + summary + "\n")
        if graphical() and not args.text:
            try:
                result_window(run, summary)
            except (ImportError, OSError, ValueError, RuntimeError):
                dialog("info", "Storage Benchmark result", summary)
        return 0 if status == "COMPLETED" else 1
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, subprocess.SubprocessError) as error:
        print("Storage Benchmark: " + str(error), file=sys.stderr)
        if graphical():
            dialog("error", "Storage Benchmark", str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
