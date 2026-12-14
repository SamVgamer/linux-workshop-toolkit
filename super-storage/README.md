# Super Storage 0.1.1-alpha

Read-only GTK storage inventory for Ubuntu 24.04 and newer. Devices shows drives and their partitions and backing topology by default. Enable **Show all block devices** to see additional devices such as Snap loop mounts and RAM-backed disks. Disk totals are deduplicated by kernel device number. mdraid arrays and imported OpenZFS pools have their own tabs.

## Install on Storage Development

Download and extract the [Storage alpha ZIP](https://github.com/SamVgamer/linux-workshop-toolkit/archive/refs/heads/storage-alpha.zip). Run the installer as your normal user.

```bash
bash super-storage/install.sh
```

Open **Super Storage** or **Storage Manager** from the app menu. Storage Manager can update, repair, roll back or remove Storage packages independently of the general Toolkit. Storage Beta is reserved and has no release.

If you already have 0.1.0-alpha, open **Linux Toolkit Manager · Storage**, choose **Update All**, then close and reopen that window to refresh the desktop entries. It will reopen as **Storage Manager**. If your Linux Toolkit Manager offers a **Manage** button on the Super Storage row, that opens the same Storage Manager.

```bash
ToolkitStorageManager list
ToolkitStorageManager update-all
SuperStorage --inventory
```

The dashboard needs no privileged helper. The installer can request authentication for GTK and other distro dependencies. For OpenZFS discovery, the system must already have usable OpenZFS tools and an imported pool. The app does not install or load OpenZFS kernel services. The first alpha uses the kernel's existing block and mdraid state. If root backing storage, stable identity, or an optional backend cannot be observed, its status is shown as unknown. A major/minor number is specific to the running system and may change after reboot.

This milestone is read-only. Pool assembly, import, repair, storage creation and mount or permission changes are later milestones. See [the scope and roadmap](../handover/SUPER_STORAGE.md#provisional-roadmap).
