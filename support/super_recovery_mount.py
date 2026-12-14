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
        self.cleanup_warning = None

    def call(self, path, interface, method, signature=None, arguments=(), *, timeout_ms=120_000):
        values = self.GLib.Variant(signature, arguments) if signature else None
        return self.bus.call_sync(SERVICE, path, interface, method, values, None,
                                  self.Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                                  timeout_ms, None).unpack()

    def objects(self, *, timeout_ms=120_000):
        return self.call(ROOT, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                         timeout_ms=timeout_ms)[0]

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
                        and fs in SUPPORTED):
                    device = filename(block.get("Device", ()))
                    label = block.get("IdLabel") or "Unlabelled partition"
                    size = self.GLib.format_size(block.get("Size", 0))
                    choices.append((path, f"{label} · {fs} · {size} · {device}"))
            if choices:
                return tuple(choices)
            if time.monotonic() >= until:
                raise ValueError("No supported filesystem was found. Use Deep recovery for file carving.")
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
        path = choice[0]
        entry = self.candidate(choice, self.objects())
        mounts = entry[FILESYSTEM].get("MountPoints", ())
        if not mounts:
            try:
                mount_path, = self.call(path, FILESYSTEM, "Mount", "(a{sv})",
                                        ({"options": self.GLib.Variant("s", "ro")},))
            except self.GLib.Error as error:
                if self.Gio.DBusError.get_remote_error(error) != SERVICE + ".Error.AlreadyMounted":
                    raise
                # A desktop automounter may win between the property read and Mount.
                entry = self.candidate(choice, self.objects())
                mounts = entry[FILESYSTEM].get("MountPoints", ())
            else:
                destination = Path(mount_path)
                self.verify(choice, destination)
                return destination
        if len(mounts) != 1:
            raise ValueError("Could not identify a single mount for the selected image partition.")
        destination = Path(filename(mounts[0]))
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

    def wait_for_release(self, released):
        until = time.monotonic() + 5
        while True:
            if released(self.objects(timeout_ms=2_000)):
                return True
            if time.monotonic() >= until:
                return False
            time.sleep(.15)

    def release(self, path, interface, method, released):
        try:
            self.call(path, interface, method, "(a{sv})", ({},))
        except self.GLib.Error as error:
            if not (error.matches(self.Gio.io_error_quark(), self.Gio.IOErrorEnum.TIMED_OUT)
                    or self.Gio.DBusError.get_remote_error(error) in (
                        "org.freedesktop.DBus.Error.NoReply", "org.freedesktop.DBus.Error.Timeout")):
                raise
            # A reply can time out even when UDisks finishes the operation.
            if not self.wait_for_release(released):
                raise
        else:
            if not self.wait_for_release(released):
                raise ValueError("UDisks still lists the resource as in use.")

    def mounted(self, objects, path):
        entry = objects.get(path, {})
        return (self.attached(objects) and self.related(path, entry)
                and bool(entry.get(FILESYSTEM, {}).get("MountPoints")))

    def __exit__(self, _type, _error, _traceback):
        action = "detach the temporary disk image"
        try:
            objects = self.objects()
            for path in sorted(objects):
                if not self.mounted(objects, path):
                    continue
                # A desktop client can mount another partition while the user
                # chooses. Only unmount filesystems backed by our own loop.
                current = self.objects()
                if self.mounted(current, path):
                    action = "unmount a partition on the temporary disk image"
                    self.owned(current, readonly=False)
                    self.release(path, FILESYSTEM, "Unmount",
                                 lambda updated: not self.mounted(updated, path))
            action = "detach the temporary disk image"
            objects = self.objects()
            if self.attached(objects):
                self.owned(objects, readonly=False)
                self.release(self.loop, LOOP, "Delete", lambda updated: not self.attached(updated))
        except Exception as error:
            self.cleanup_warning = (f"Super Recovery could not {action}. "
                                    f"If the image is still attached, detach it in Disks. {error}")
