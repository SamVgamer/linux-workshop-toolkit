"""Bounded CPU and allocated-RAM tests. No disk or swap stressors."""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from file_transfer import dialog, graphical, make_log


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


def cpu_temperatures(hwmon=Path("/sys/class/hwmon"), thermal=Path("/sys/class/thermal")):
    readings = []
    def text(path):
        try:
            return path.read_text().strip()
        except OSError:
            return ""
    def add(path):
        try:
            value = int(path.read_text()) / 1000
            if -10 <= value <= 150:
                readings.append(value)
        except (OSError, ValueError):
            pass
    for chip in hwmon.glob("hwmon*"):
        name = text(chip / "name").lower()
        if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal",
                    "x86_pkg_temp", "soc_thermal"):
            for path in chip.glob("temp*_input"):
                # CPU sensors only. Never use SSD, GPU or battery temperature
                # as a substitute for a processor reading.
                add(path)
    for zone in thermal.glob("thermal_zone*"):
        name = text(zone / "type").lower()
        if name in ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "cpu", "cpu0-thermal",
                    "cpu1-thermal", "soc_thermal", "soc-thermal"):
            add(zone / "temp")
    return readings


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


def stress_test():
    temperatures = cpu_temperatures()
    if not temperatures:
        raise RuntimeError("No supported CPU temperature sensor is readable. CPU stress test refused.")
    initial = max(temperatures)
    if initial >= 90:
        raise RuntimeError("CPU temperature is already at or above the 90°C stop threshold.")
    seconds = choose("Stress Test", "Choose a CPU-only stress test duration.",
                     [(60, "Quick (1 minute)"), (300, "Standard (5 minutes)"),
                      (600, "Extended (10 minutes)")])
    if seconds is None:
        return 0
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    workers = max(1, min(count, 256))
    if not dialog("question", "Stress Test — confirm",
                  f"Load {workers} CPU workers for {seconds} seconds?\n\n"
                  "Save your work, connect AC power and keep ventilation clear. "
                  "The test stops at a reported CPU temperature of 90°C or if CPU sensors disappear. "
                  "Monitoring is best effort, not a hardware safety guarantee. Press Ctrl+C in the terminal to cancel."):
        return 0
    fresh = cpu_temperatures()
    if not fresh or max(fresh) >= 90:
        raise RuntimeError("CPU temperature is unavailable or already too high.")
    logpath = make_log("cpu-test")
    peak = max(initial, max(fresh))
    last_print = -5
    def monitor(elapsed):
        nonlocal peak, last_print
        readings = cpu_temperatures()
        if not readings:
            return "CPU temperature sensor became unavailable."
        peak = max(peak, max(readings))
        if elapsed - last_print >= 5:
            print(f"CPU: {max(readings):.1f}°C | Peak: {peak:.1f}°C | {int(elapsed)}/{seconds}s", flush=True)
            last_print = elapsed
        if max(readings) >= 90:
            return "Reported CPU temperature reached 90°C."
        return None
    print("CPU stress test started. Ctrl+C to stop. Log: " + str(logpath), flush=True)
    started = time.monotonic()
    with logpath.open("wb") as log:
        code, reason = run_bounded(["stress-ng", "--cpu", str(workers), "--cpu-method", "all",
                                   "--verify", "--timeout", str(seconds) + "s", "--metrics-brief"],
                                  log, seconds + 30, monitor,
                                  env={**os.environ, "LC_ALL": "C"})
    elapsed = time.monotonic() - started
    if not reason and code == 0 and elapsed < seconds - 2:
        reason = "Stress tool exited before the requested duration."
    status = "INCOMPLETE" if reason else ("PASS" if code == 0 else "FAIL / TOOL ERROR")
    summary = (f"{status}\n\nCPU workers: {workers}\nRequested: {seconds}s\n"
               f"Elapsed: {elapsed:.0f}s\nPeak sampled CPU temperature: {peak:.1f}°C\n"
               f"Exit status: {code}\n" + (f"Stopped: {reason}\n" if reason else "") +
               f"\nLog: {logpath}\nA pass applies only to this test interval.")
    print(summary)
    if graphical():
        dialog("info" if status == "PASS" else "warning", "Stress Test — result", summary)
    return 0 if status == "PASS" else 1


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
                  "The test has a 20-minute time limit. Ctrl+C cancels."):
        return 0
    if subprocess.run(["sudo", "-v"]).returncode:
        raise RuntimeError("Administrator authentication was cancelled or failed.")
    if requested > memory_budget(available_mib()):
        raise RuntimeError("Available memory has decreased. Choose a smaller amount.")
    logpath = make_log("memory-test")
    print(f"Testing {requested} MiB. See live results with: tail -f {str(logpath)!r}", flush=True)
    # Keep sudo in the terminal foreground so Ctrl+C can be relayed to
    # the root-owned test. The independent timeout also bounds its lifetime.
    reason = None
    command = ["sudo", "-n", "--", "/usr/bin/env", "-u", "MEMTESTER_TEST_MASK", "LC_ALL=C",
               "/usr/bin/timeout", "--foreground", "-s", "INT", "-k", "5s", "1200s",
               "/usr/sbin/memtester", str(requested) + "M", "1"]
    with logpath.open("wb") as log:
        try:
            code = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT).returncode
        except KeyboardInterrupt:
            code, reason = -1, "Cancelled; sudo forwards the terminal interrupt."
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
