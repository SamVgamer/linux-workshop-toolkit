# Super Storage 0.5.1-alpha

GTK storage management for Ubuntu 24.04 and newer. Devices shows the drive model, capacity, interface and boot or in-use status when known. Expand **Device details** for identifiers, mount paths and other metadata. **Show all block devices** includes partitions, mapped devices, Snap loop mounts and RAM-backed disks. The **Dashboard** opens first and shows existing RAID arrays and imported ZFS pools together. **Array Creation** groups the RAID and ZFS planners. **Volume Management** provides filesystem controls, **Shared Folders** is reserved for a future release, and **Devices** shows the hardware inventory.

Under **Array Creation → RAID**, select drives to compare mirrors, stripes, parity arrays and RAID10 with two near copies. The comparison shows estimated capacity and drive-failure tolerance for each layout. Expand **Excluded drives** to see why drives with observed boot roles, mounts, storage metadata or uncertain identities are unavailable. Estimates use equal-sized members based on the smallest selected drive and exclude array and filesystem overhead. See the creation steps below for supported layouts.

Each bar represents the total raw capacity of the selected drives. **Usable** is estimated capacity for data, **Protection** is capacity used by mirroring or parity, and **Unused** is the extra capacity on larger drives under the equal-member estimate. Hover over a bar for the three amounts.

Click a layout row, then choose **Run preflight** for that layout. Super Storage checks that the drives still match the original selection and reports existing signatures. If direct access is denied, it asks the system’s UDisks service for exclusive read-only access and may show the system authentication prompt. The preflight cannot confirm that a drive is empty or safe to overwrite.

## Create a RAID0, RAID1, RAID5, RAID6 or RAID10 array

The Dashboard flags degraded arrays, shows the expected and available member counts, and lists the member devices still attached to the array.

Each array card shows bars for member availability, filesystem usage and rebuild or sync progress. RAID cards refresh every few seconds while the Dashboard is open. Drive health shows the available and attached drive counts. The rebuild ETA uses the kernel’s measured sync speed and can change as the workload changes. Filesystem usage bars appear when mounted usage statistics are available. If there is no mounted filesystem, the card says so. An attached spare can be visible before mdraid reports a rebuild percentage.

Selecting one of these layouts shows **Create array…**. The button is enabled after a successful preflight with the RAID helper installed. RAID5 requires at least three eligible drives and RAID6 requires at least four. Update the RAID helper to enable parity creation.

After a successful preflight, choose **Create array…**, check the member drives, enter a name of up to 24 letters, digits, underscores or hyphens beginning with a letter or digit, and type `I AGREE`. Creation can overwrite data on the selected drives. After authorization, the helper independently checks device identity, boot ancestry, current use and signatures. RAID10 uses two near copies. The helper does not format the resulting array, mount it, or remove arrays. Array creation remains a separate installation from the general Toolkit update stream.

### Install the RAID helper

Open **Storage Manager → RAID helper**, then choose **Install** or **Update** and approve system authentication. The Manager uses Super Storage’s installed release channel, or its own channel when Super Storage is absent. The helper is a system package. **Update All** in Storage Manager also updates an installed helper and checks for distribution updates to installed OpenZFS tools. Install either optional package from its own section. App rollback and removal leave system packages in place. For terminal use, run `ToolkitStorageManager raid-helper`.

### Replace a missing RAID1 member

Update the RAID helper, then choose **Replace missing member…** on a degraded two-drive RAID1. Select a blank disk at least as large as the remaining member, check its identity and type `I AGREE`. Super Storage revalidates the array and candidate after authorization. The helper adds the drive as a spare so mdraid can rebuild the mirror. It stops if the replacement has existing signatures. Healthy-member replacement, re-adding an old member and replacement for other RAID levels are outside this release.

For offline installation, the Debian package is available from [Storage CI](https://github.com/SamVgamer/linux-workshop-toolkit/actions/workflows/storage-checks.yml?query=branch%3Adevelopment%2Fsuper-storage). To build it yourself from a verified checkout, run `bash super-storage/build-raid-helper.sh` as your normal user.

## Delete an mdraid array

On the **Dashboard**, choose **Delete array…**, review the array and member devices, and type `I AGREE`. Update the RAID helper first. The operation stops the array and clears its native RAID 1.x member metadata. This makes the array's data inaccessible. The operation leaves unrelated disk signatures and other contents in place.

Deletion requires an idle array with every expected member present. Unmount its filesystems and deactivate stacked storage first. Deletion removes the boot mount created by Super Storage. Manually configured mounts for the array must be removed separately. Boot arrays are protected. If clearing a member fails after the array stops, the helper reports the members it cleared and the error.

## Volumes

The mdraid card shows a detected filesystem's type and label when it is unmounted. **Volume Management** lists supported filesystems with their label, type, device, mount locations and readable usage. Use **Mount** and **Unmount** on eligible volumes. Ubuntu's UDisks service performs these operations and may ask for authentication. Boot filesystems are protected.

For a healthy, idle mdraid array with no detected filesystem, choose **Create ext4 filesystem…** after updating the RAID helper. Check the array path, enter a label and type `I AGREE`. The helper checks the identity and scans for signatures again after authentication. Formatting can overwrite data on the selected array.

For ext4 directly on an mdraid array, **Mount at boot…** can register a system mount at `/srv/super-storage-<filesystem UUID>`. The operating system must be able to assemble the array at startup. Boot can continue if the array is missing. The dialog can remove a mount entry created by Super Storage while preserving the filesystem and its contents.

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

The dashboard runs without elevation. The installer can request authentication for GTK and other distro dependencies. OpenZFS discovery requires the ZFS kernel module and the distribution’s tools. If root backing storage, stable identity, or an optional backend cannot be observed, the dashboard reports the missing information. A major/minor number is specific to the running system and may change after reboot.

## Create and inspect OpenZFS pools

Install **OpenZFS tools** and update the **RAID helper** in Storage Manager. Open **Array Creation → ZFS** to choose drives and compare capacity. Supported layouts include a single disk, stripe, mirror and RAIDZ1 through RAIDZ3. Estimates exclude ZFS overhead. Preflight checks identity and known signatures without writing to the drives.

After a clean preflight, review the member drives and the selected layout, name the pool and type `I AGREE`. Creation can overwrite data on the selected drives. The helper repeats the drive checks and runs OpenZFS's dry run before creating the pool. The root dataset starts unmounted. Dataset and import controls are future work.

Use **Storage Manager → OpenZFS tools → Install** if the distribution’s tools are missing. Open the **Dashboard** in Super Storage and refresh. Imported pools show health and pool-level allocated and free capacity. Expand **Pool details** for the GUID, scrub or resilver status, vdev groups, member paths and error counts when available. Pool capacity describes allocation by ZFS. Dataset quotas and available space can differ.

This milestone is read-only. Pool assembly, import, repair, storage creation and mount or permission changes are later milestones. See [the scope and roadmap](../handover/SUPER_STORAGE.md#provisional-roadmap).
