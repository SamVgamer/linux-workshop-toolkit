# Super Storage discovery

This prototype reads the Linux block-device tree as the current user.

```sh
python3 super-storage/inventory.py
```

It reports device topology, size, kernel read-only status, visible filesystem metadata and mount locations. A device can appear below several parents, such as an assembled mdraid array. The major/minor number identifies it within an inventory snapshot and may change after reboot. Filesystem metadata can be unavailable to a normal user. Inventory errors produce a nonzero exit status.

The first checkpoint covers devices Linux already knows about. Backend-specific discovery of mdadm arrays and OpenZFS pools is the next step. Pool import, mount changes and storage creation are outside this prototype. See [the release planning register](../handover/RELEASES.md) for the longer-term scope.
