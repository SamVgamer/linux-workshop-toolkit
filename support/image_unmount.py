"""Detach read-only, user-created UDisks image attachments; never force."""
import json
import os
import re
import subprocess
import sys

from file_transfer import dialog, graphical


def decode_path(value):
    if isinstance(value, str):
        return value.rstrip("\0")
    return os.fsdecode(bytes(value).rstrip(b"\0"))


def owned_loops(objects, uid):
    result = {}
    if uid == 0:
        return result
    for interfaces in objects.values():
        loop = interfaces.get("org.freedesktop.UDisks2.Loop", {})
        block = interfaces.get("org.freedesktop.UDisks2.Block", {})
        if loop.get("SetupByUID") != uid or block.get("ReadOnly") is not True:
            continue
        device = decode_path(block.get("Device", []))
        backing = decode_path(loop.get("BackingFile", []))
        if not re.fullmatch(r"/dev/loop[0-9]+", device) or not backing:
            continue
        result[device] = {"backing": backing, "number": block.get("DeviceNumber")}
    return result


def list_loops():
    from gi.repository import Gio
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    response = bus.call_sync(
        "org.freedesktop.UDisks2", "/org/freedesktop/UDisks2",
        "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
        None, None, Gio.DBusCallFlags.NONE, 5000, None)
    return owned_loops(response.unpack()[0], os.getuid())


def select_loop(loops):
    if graphical():
        args = ["zenity", "--list", "--title=Unmount — select recovery image",
                "--text=Only read-only image loops set up by your user are listed.",
                "--width=850", "--height=350", "--print-column=1",
                "--column=Device", "--column=Backing image", "--"]
        for dev, info in sorted(loops.items()):
            args.extend([dev, info["backing"]])
        p = subprocess.run(args, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    devices = sorted(loops)
    for i, dev in enumerate(devices, 1):
        print(f"{i}. {dev} — {loops[dev]['backing']}")
    choice = input("Select image (0 to cancel): ").strip()
    return devices[int(choice) - 1] if choice.isdecimal() and 1 <= int(choice) <= len(devices) else None


def inspect(loop):
    p = subprocess.run(["lsblk", "--json", "--paths", "--tree", "--output",
                        "NAME,TYPE,RO,MOUNTPOINTS", loop],
                       capture_output=True, text=True, check=True)
    roots = json.loads(p.stdout)["blockdevices"]
    if len(roots) != 1 or roots[0].get("name") != loop or roots[0].get("type") != "loop":
        raise RuntimeError("Unable to confirm selected loop device.")
    nodes = []

    def visit(node):
        if node.get("type") not in ("loop", "part") or node.get("ro") not in (True, 1):
            raise RuntimeError("Image has writable or mapped descendants; refusing automatic detach.")
        for child in node.get("children", []):
            visit(child)
        if any(node.get("mountpoints") or []):
            nodes.append(node["name"])

    visit(roots[0])
    return nodes


def same_loop(device, identity):
    current = list_loops().get(device)
    if current is None:
        # Autoclear may detach the image after the last unmount. Never operate
        # on a reused device name if it is not still our selected attachment.
        if os.path.exists("/sys/class/block/" + os.path.basename(device) + "/loop/backing_file"):
            raise RuntimeError("Loop ownership, identity or read-only status changed.")
        return False
    if current != identity:
        raise RuntimeError("Loop identity changed; refusing to detach.")
    return True


def detach(device, identity):
    if not same_loop(device, identity):
        return
    for volume in inspect(device):
        if not same_loop(device, identity):
            return
        if volume not in inspect(device):
            continue
        subprocess.run(["udisksctl", "unmount", "--block-device", volume], check=True)
    if not same_loop(device, identity):
        return
    if inspect(device):
        raise RuntimeError("A filesystem is still mounted; close programs using it and retry.")
    subprocess.run(["udisksctl", "loop-delete", "--block-device", device], check=True)


def main():
    if os.geteuid() == 0:
        print("Run Unmount as your normal user.", file=sys.stderr)
        return 1
    try:
        loops = list_loops()
        if not loops:
            dialog("info", "Unmount", "No read-only UDisks images created by your user were found.")
            return 0
        device = select_loop(loops)
        if not device:
            return 0
        if device not in loops:
            raise RuntimeError("Invalid image selection.")
        if not dialog("question", "Unmount — confirm",
                      f"Unmount and detach {device}?\n\nImage: {loops[device]['backing']}\n\n"
                      "Close files and file manager windows using this image first. The image file will not be deleted."):
            return 0
        detach(device, loops[device])
        dialog("info", "Unmount", "Image detached. The backing image file has been retained.")
        return 0
    except (KeyboardInterrupt, EOFError):
        return 130
    except Exception as exc:
        message = "Could not detach the image: " + str(exc) + "\nNo forced unmount was attempted."
        print(message, file=sys.stderr)
        if graphical():
            dialog("error", "Unmount", message)
        return 1


if __name__ == "__main__":
    sys.exit(main())
