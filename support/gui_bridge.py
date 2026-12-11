"""Private per-launch UI channel. The original command remains the authority for all I/O."""
import json
import math
import os
from pathlib import Path
import socket
import sys
import time

MAX_MESSAGE = 16 * 1024 * 1024
ENV_SOCKET = "LWT_UI_SOCKET"
ENV_TOKEN = "LWT_UI_TOKEN"


def active():
    return bool(os.environ.get(ENV_SOCKET) and os.environ.get(ENV_TOKEN)) and os.geteuid() != 0


def exchange(payload, timeout=None):
    if not active():
        raise RuntimeError("No integrated desktop session.")
    data = json.dumps({"token": os.environ[ENV_TOKEN], **payload},
                      ensure_ascii=True, allow_nan=False).encode() + b"\n"
    if len(data) > MAX_MESSAGE:
        raise ValueError("Desktop message exceeds its size limit.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(os.environ[ENV_SOCKET])
        conn.sendall(data)
        with conn.makefile("rb") as stream:
            raw = stream.readline(65537)
        if not raw or len(raw) > 65536:
            raise RuntimeError("Desktop session disconnected.")
        response = json.loads(raw)
        if not isinstance(response, dict):
            raise RuntimeError("Invalid desktop response.")
        return response


def parse_dialog(args):
    """Accept only the subset actually used by toolkit commands."""
    kinds = ("list", "entry", "file-selection", "question", "info", "warning", "error", "text-info")
    flags = {"--no-markup", "--directory", "--modal"}
    values = {"title", "text", "width", "height", "print-column", "column", "entry-text",
              "filename", "file-filter", "ok-label", "cancel-label"}
    result = {"kind": None, "columns": [], "filters": [], "rows": []}
    rest = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            rest = args[i:]
            break
        if arg in ("--"+k for k in kinds):
            if result["kind"] is not None:
                raise ValueError("Multiple dialog types.")
            result["kind"] = arg[2:]
        elif arg in flags:
            result[arg[2:]] = True
        elif arg.startswith("--"):
            key, eq, value = arg[2:].partition("=")
            if key not in values:
                raise ValueError("Unsupported dialog option: " + arg)
            if not eq:
                if i >= len(args):
                    raise ValueError("Missing dialog argument.")
                value = args[i]
                i += 1
            if key in ("column", "file-filter"):
                result["columns" if key == "column" else "filters"].append(value)
            else:
                result[key] = value
        else:
            rest = [arg, *args[i:]]
            break
    if result["kind"] not in kinds:
        raise ValueError("Unsupported dialog type.")
    if result["kind"] == "list":
        n = len(result["columns"])
        if not n or len(rest) % n or result.get("print-column", "1") != "1":
            raise ValueError("Unsupported list structure.")
        result["rows"] = [rest[i:i+n] for i in range(0,len(rest),n)]
    elif rest:
        raise ValueError("Unexpected dialog arguments.")
    if result["kind"] == "text-info":
        path = Path(result.pop("filename", ""))
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            result["text"] = stream.read(1024*1024)
    return result


def zenity(args):
    if not active():
        # This shim is only put on PATH for a guided child command.
        os.execv("/usr/bin/zenity", ["/usr/bin/zenity", *args])
    try:
        dialog = parse_dialog(args)
        answer = exchange({"type":"prompt", "dialog":dialog})
        if not answer.get("accepted"):
            return 1
        if dialog["kind"] in ("entry", "file-selection", "list"):
            value = answer.get("value")
            if not isinstance(value, str) or "\0" in value or "\n" in value or "\r" in value:
                return 1
            if dialog["kind"] == "list" and value not in [r[0] for r in dialog["rows"]]:
                return 1
            print(value)
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print("Integrated dialog refused: "+str(error),file=sys.stderr,flush=True)
        return 1
    except KeyboardInterrupt:
        return 1


def encode_frames(frames, charts):
    groups = {chart[1] for chart in charts}
    rows = []
    for stamp, readings in frames[-1800:]:
        values = [[r.key, r.label, r.group, r.unit, r.value] for r in readings.values()
                  if r.group in groups and (r.value is None or math.isfinite(r.value))]
        rows.append([stamp, values])
    return rows


def report(title, summary="", *, sections=(), metrics=(), charts=(), frames=(), status=None, table=()):
    """Present a retained result without waiting on a second window."""
    response = exchange({"type":"report","title":title,"summary":summary,
                         "sections":sections,"metrics":metrics,"charts":charts,
                         "frames":encode_frames(frames,charts),"status":status,"table":table},
                        timeout=8)
    if not response.get("accepted"):
        raise RuntimeError("Desktop report unavailable.")
    return 0


def progress(title, detail, *, charts=(), frames=(), fraction=None, metrics=(), table=()):
    return exchange({"type":"progress","title":title,"detail":detail,"charts":charts,
                     "frames":encode_frames(frames[-3:],charts),"fraction":fraction,
                     "metrics":metrics,"table":table},timeout=3)


def monitor(run, title, snapshot):
    """UI-independent workload watchdog stays in the existing worker.
    A disconnected UI requests cancellation and waits for normal cleanup.
    """
    run.start()
    try:
        while not run.finished.is_set():
            response = progress(title, **snapshot())
            if not response.get("accepted") or response.get("cancel"):
                run.request_cancel()
            run.finished.wait(.75)
    except (OSError, ValueError, RuntimeError):
        run.request_cancel()
        raise
    finally:
        if not run.finished.is_set():
            run.request_cancel()
            run.finished.wait()
        if run.thread is not None:
            run.thread.join()


if __name__ == "__main__":
    sys.exit(zenity(sys.argv[1:]))
