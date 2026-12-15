"""Read-only Linux block-device inventory for Super Storage."""

from dataclasses import asdict, dataclass
import json
import re
import subprocess
import sys


@dataclass(frozen=True)
class BlockDevice:
    path: str
    kind: str
    major_minor: str
    size_bytes: int | None
    read_only: bool | None
    filesystem: str | None
    label: str | None
    uuid: str | None
    mounts: tuple[str, ...]
    children: tuple["BlockDevice", ...]
    kernel_name: str | None = None
    model: str | None = None
    serial: str | None = None
    wwn: str | None = None
    transport: str | None = None
    partition_uuid: str | None = None
    stable_paths: tuple[str, ...] = ()
    partition_table: str | None = None
    disk_sequence: int | None = None


def block_device(row):
    path = row["path"]
    kind = row["type"]
    device_number = row["maj:min"]
    if (not isinstance(path, str) or not path.startswith("/dev/")
            or not isinstance(kind, str) or not kind
            or not isinstance(device_number, str) or not re.fullmatch(r"[0-9]+:[0-9]+", device_number)):
        raise ValueError("Incomplete block-device identity.")
    mounts = row.get("mountpoints") or []
    if not isinstance(mounts, list) or any(point is not None and not isinstance(point, str) for point in mounts):
        raise ValueError(f"Invalid mountpoints for {path}.")
    size = row.get("size")
    read_only = row.get("ro")
    if size is not None and (type(size) is not int or size < 0):
        raise ValueError(f"Invalid size for {path}.")
    if read_only is not None and type(read_only) is not bool:
        raise ValueError(f"Invalid read-only status for {path}.")
    return BlockDevice(
        path=path,
        kind=kind,
        major_minor=device_number,
        size_bytes=size,
        read_only=read_only,
        filesystem=row.get("fstype"),
        label=row.get("label"),
        uuid=row.get("uuid"),
        mounts=tuple(point for point in mounts if point),
        children=tuple(block_device(child) for child in row.get("children", [])),
        kernel_name=row.get("kname"),
        model=row.get("model"),
        serial=row.get("serial"),
        wwn=row.get("wwn"),
        transport=row.get("tran"),
        partition_uuid=row.get("partuuid"),
        partition_table=row.get("pttype"),
    )


def discover():
    result = subprocess.run(
        ["/usr/bin/lsblk", "--json", "--bytes", "--paths", "--tree",
         "--output", "NAME,KNAME,PATH,TYPE,MAJ:MIN,SIZE,RO,FSTYPE,LABEL,UUID,MOUNTPOINTS,"
         "MODEL,SERIAL,WWN,TRAN,PARTUUID,PTTYPE"],
        check=True, capture_output=True, text=True, timeout=10,
    )
    rows = json.loads(result.stdout)["blockdevices"]
    if not isinstance(rows, list):
        raise ValueError("Invalid block-device inventory.")
    return tuple(block_device(row) for row in rows)


def main():
    try:
        print(json.dumps([asdict(device) for device in discover()], indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Super Storage inventory unavailable: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
