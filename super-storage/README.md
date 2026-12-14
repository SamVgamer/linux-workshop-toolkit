# Super Storage 0.1.0-alpha

Read-only GTK storage inventory for Ubuntu 24.04 and newer. Review device topology, boot and root backing devices, kernel mdraid arrays, imported OpenZFS pools and mount locations. Physical disk totals are deduplicated by kernel device number. Pool capacity and allocation are shown separately.

## Install on Storage Development

Download and extract the [Storage alpha ZIP](https://github.com/SamVgamer/linux-workshop-toolkit/archive/refs/heads/storage-alpha.zip). Run the installer as your normal user.

```bash
bash super-storage/install.sh
```

Open **Super Storage** or **Linux Toolkit Manager · Storage** from the app menu. The Storage Manager uses its own activation state and can update, repair, roll back or remove Storage packages. Its installation does not switch the general Toolkit or its Manager to another channel. Storage Beta is reserved and has no release.

```bash
ToolkitStorageManager list
ToolkitStorageManager update-all
SuperStorage --inventory
```

The dashboard needs no privileged helper. The installer can request authentication for GTK and other distro dependencies. For OpenZFS discovery, the system must already have usable OpenZFS tools and an imported pool. The app does not install or load OpenZFS kernel services. The first alpha uses the kernel's existing block and mdraid state. If root backing storage, stable identity, or an optional backend cannot be observed, its status is shown as unknown. A major/minor number is specific to the running system and may change after reboot.

This milestone is read-only. Pool assembly, import, repair, storage creation and mount or permission changes are later milestones. See [the scope and roadmap](../handover/SUPER_STORAGE.md#provisional-roadmap).
