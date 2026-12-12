"""Own a temporary read-only image attachment in the standalone recovery app."""

import os
from pathlib import Path
import time

SERVICE = "org.freedesktop.UDisks2"
ROOT = "/org/freedesktop/UDisks2"
LOOP = SERVICE + ".Loop"
BLOCK = SERVICE + ".Block"
PARTITION = SERVICE + ".Partition"
FILESYSTEM = SERVICE + ".Filesystem"
SUPPORTED = frozenset(("ext2", "ext3", "ext4", "ntfs", "vfat", "exfat", "btrfs",
                       "xfs", "iso9660", "udf", "hfs", "hfsplus", "f2fs"))


def filename(value):
    return os.fsdecode(bytes(value).rstrip(b"\0"))


class Attachment:
    def __init__(self, Gio, GLib, image, fd):
        self.Gio, self.GLib = Gio, GLib
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.image, self.fd = image, fd
        self.loop = None
        self.mounted = None

    def call(self, path, interface, method, signature=None, arguments=()):
        values = self.GLib.Variant(signature, arguments) if signature else None
        return self.bus.call_sync(SERVICE, path, interface, method, values, None,
                                  self.Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                                  120_000, None).unpack()

    def objects(self):
        return self.call(ROOT, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")[0]

    def __enter__(self):
        descriptors = self.Gio.UnixFDList.new()
        index = descriptors.append(self.fd)
        options = {"read-only": self.GLib.Variant("b", True)}
        result, _ = self.bus.call_with_unix_fd_list_sync(
            SERVICE, ROOT + "/Manager", SERVICE + ".Manager", "LoopSetup",
            self.GLib.Variant("(ha{sv})", (index, options)), None,
            self.Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, 120_000, descriptors, None)
        self.loop = result.unpack()[0]
        return self

    def attached(self, objects):
        loop = objects.get(self.loop, {}).get(LOOP, {})
        return filename(loop.get("BackingFile", ())) == str(self.image)

    def owned(self, objects, readonly=True):
        entry = objects.get(self.loop, {})
        loop = entry.get(LOOP, {})
        if loop.get("SetupByUID") != os.getuid() or not self.attached(objects):
            raise ValueError("The temporary loop device could not be identified. Review attached images in Files.")
        if readonly and entry.get(BLOCK, {}).get("ReadOnly") is not True:
            raise ValueError("The image loop device is not read-only.")
        return entry

    def related(self, path, entry):
        return path == self.loop or entry.get(PARTITION, {}).get("Table") == self.loop

    def volumes(self, checkpoint):
        until = time.monotonic() + 8
        while True:
            checkpoint()
            objects = self.objects()
            self.owned(objects)
            choices = []
            for path, entry in sorted(objects.items()):
                block = entry.get(BLOCK, {})
                fs = block.get("IdType")
                if (self.related(path, entry) and FILESYSTEM in entry and block.get("ReadOnly") is True
                        and fs in SUPPORTED and not entry[FILESYSTEM].get("MountPoints")):
                    device = filename(block.get("Device", ()))
                    choices.append((path, f"{device} · {fs} · {block.get('IdLabel') or 'No label'}"))
            if choices:
                return tuple(choices)
            if time.monotonic() >= until:
                raise ValueError("No supported, unmounted filesystem was found. Use Deep recovery for file carving.")
            time.sleep(.3)

    def candidate(self, choice, objects):
        self.owned(objects)
        path = choice[0]
        entry = objects.get(path, {})
        if (not self.related(path, entry) or FILESYSTEM not in entry
                or entry.get(BLOCK, {}).get("ReadOnly") is not True):
            raise ValueError("The selected filesystem is no longer on the read-only image.")
        return entry

    def open(self, choice):
        entry = self.candidate(choice, self.objects())
        if entry[FILESYSTEM].get("MountPoints"):
            raise ValueError("The selected filesystem is already mounted.")
        path = choice[0]
        destination = Path(self.call(path, FILESYSTEM, "Mount", "(a{sv})",
                                     ({"options": self.GLib.Variant("s", "ro")},))[0])
        self.mounted = path
        self.verify(choice, destination)
        return destination

    def verify(self, choice, destination):
        entry = self.candidate(choice, self.objects())
        mounts = [filename(raw) for raw in entry[FILESYSTEM].get("MountPoints", ())]
        if (not destination.is_absolute() or str(destination) not in mounts
                or not os.path.ismount(destination) or destination.is_symlink()
                or not os.statvfs(destination).f_flag & os.ST_RDONLY
                or destination.stat().st_dev != entry[BLOCK].get("DeviceNumber")):
            raise ValueError("Cannot confirm a read-only mount for the selected filesystem.")

    def __exit__(self, _type, error, _traceback):
        try:
            objects = self.objects()
            if not self.attached(objects):
                return
            self.owned(objects, readonly=False)
            if self.mounted:
                entry = objects.get(self.mounted, {})
                if not self.related(self.mounted, entry):
                    raise ValueError("The mounted partition no longer belongs to this image.")
                if entry.get(FILESYSTEM, {}).get("MountPoints"):
                    self.call(self.mounted, FILESYSTEM, "Unmount", "(a{sv})", ({},))
            objects = self.objects()
            if self.attached(objects):
                self.owned(objects, readonly=False)
                self.call(self.loop, LOOP, "Delete", "(a{sv})", ({},))
                until = time.monotonic() + 5
                while self.attached(self.objects()):
                    if time.monotonic() >= until:
                        raise ValueError("UDisks still lists the image as attached.")
                    time.sleep(.15)
        except Exception as cleanup:
            raise RuntimeError(f"{error or 'Recovery data is retained.'} "
                               f"Could not release the temporary image attachment. {cleanup}") from cleanup
