# Development handover — Linux Workshop Toolkit

Updated: 2026-12-15 (AWST)

## Start here in every new development chat
- Read this file, WORKFLOW.md, RELEASES.md, README.md and CHANGELOG.md from the current stable branch or active development branch.
- Inspect actual branch heads, VERSION, source and CI results before claiming work is complete. GitHub is the source of truth, not chat history.
- Ask only about genuinely unresolved design choices. Do not redo implemented work.
- Update this handover after every meaningful development session with completed changes, tests, outstanding issues, next steps and exact refs.

## Super Storage 0.5.1-alpha — mdraid parity creation

- Enable RAID5 with at least three drives and RAID6 with at least four. Both use the existing read-only preflight, confirmation and helper safety checks.
- Disposable CI creates and reassembles both layouts, verifies checksums at their intended degraded levels, then deletes the arrays. Physical-disk testing remains a follow-up.

## Super Storage 0.5.0-alpha — ZFS pool creation

- ZFS uses the shared planner for drive eligibility, capacity estimates, read-only preflight and explicit confirmation. The root helper uses stable by-id links, repeats boot and signature checks and runs the OpenZFS dry run before creating the pool.
- Initial layouts are single disk, stripe, mirror, RAIDZ1, RAIDZ2 and RAIDZ3. The root dataset starts unmounted. Import and dataset management are the next OpenZFS checkpoints.
- Hosted CI uses disposable loop-backed devices for packaged-helper creation and checks online inventory. Physical-disk testing remains a follow-up.

## Super Storage 0.4.4-alpha — storage navigation

- Set Dashboard as the first page and show existing RAID arrays and imported ZFS pools there. RAID health, rebuild progress and array actions are available on Dashboard.
- Place the working RAID planner and the future ZFS workflow under Array Creation. Follow with Volume Management, future Shared Folders and Devices.
- GTK coverage checks navigation order, nested creation tabs and live dashboard updates. Implementing ZFS creation is the next checkpoint.

## Super Storage 0.4.3-alpha — filesystem status and boot-mount cleanup

- mdraid cards distinguish a detected filesystem that is unmounted from the absence of a detected filesystem.
- Deletion removes the verified app-managed UUID mount through UDisks. It rejects manually configured mounts for the array and restores an app-managed entry when a stop fails. Disposable RAID1 checks the cleanup and forced stop failure.

## Super Storage 0.4.2-alpha — delete mdraid arrays

- Deletion requires a verified, idle array with all expected members and native 1.x metadata. The helper checks persistent mounts, active consumers, boot protection, kernel identities and member RAID UUIDs.
- The helper stops the verified kernel array and uses mdadm to clear native superblocks. It reports partial completion if a member fails.
- Disposable tests verify removal of RAID0, RAID1 and RAID10, refusal while a boot mount is configured, and reassembly failure after deletion.

## Super Storage 0.4.1-alpha — shorter confirmations

- The UI accepts `I AGREE` for RAID creation, drive replacement and ext4 creation. Changing the selected replacement clears the entry. The helper still verifies the original operation-specific confirmation and device identity.

## Super Storage 0.4.0-alpha — filesystems on mdraid

- The Volumes page lists filesystem type, label, mount paths and usage. UDisks handles mounting, unmounting and UUID-based fstab entries. Boot volumes and duplicate filesystem identities are protected.
- The root-owned RAID helper formats healthy, idle, blank mdraid devices after rechecking stable identity, boot ancestry, usage and on-device signatures.
- The disposable test exercises ext4 creation, duplicate format refusal, UDisks mounting, fstab configuration and checksum preservation through array reassembly and systemd remount. Full OS reboot and physical disk validation remain follow-up checks.

## Super Storage 0.3.4-alpha — rebuild ETA and drive counts

- Calculate the rebuild ETA from mdraid progress and speed without starting or changing the operation. Display available and attached drive counts separately.
- Display a usage bar only when the app can read usage from a mounted filesystem. The card distinguishes an unmounted array from an unreadable mounted filesystem.
- Regression coverage uses synthetic progress and missing-speed fixtures plus a GTK test for the rendered ETA, drive counts and absence of a usage bar on an unmounted array.

## Super Storage 0.3.3-alpha — live RAID status and system tool updates

- The hands-on 0.3.2-alpha screenshot showed a degraded mirror with two attached devices and no kernel rebuild percentage. Health, usage and rebuild each have a visible bar. A spare reported by mdraid shows as pending until the kernel reports active progress. A raw or unmounted array cannot supply filesystem usage.
- The mdraid tab refreshes its array cards without rebuilding the planner or clearing selections. **Update All** in Storage Manager covers installed system tools. The helper follows the selected Storage release, and OpenZFS uses the distribution package manager.
- Validation covers synthetic spare and rebuild states, GTK rendering and live refresh, package selection and partial failure, and the installed helper upgrade on a disposable runner. Physical follow-up is to observe the pending-to-rebuilding-to-healthy transition and mounted usage on disposable drives.

## Super Storage 0.3.2-alpha — RAID usage and member replacement

- Pause further OpenZFS feature development while filling mdraid management gaps. The existing OpenZFS dashboard and optional tools remain available.
- Array cards show array capacity, mounted filesystem usage and kernel sync progress on refresh. Storage Manager moves low-frequency application controls to **More**.
- The helper supports adding a blank replacement to an active, idle two-member RAID1 with one member unavailable. It rechecks the array UUID alias, device number, kernel sequence, boot ancestry and replacement eligibility. It checks signatures again after authorization and uses mdadm’s spare-add operation. It performs no fail, remove or force operation and does not re-add old RAID signatures.
- Disposable CI checks the replacement, restored member count, checksum and mounted filesystem reporting. Physical-drive replacement and interactive authentication are separate acceptance checks.

## Super Storage 0.3.1-alpha — degraded RAID1 reporting

- Hands-on feedback showed a degraded RAID1 with two expected members and one detected. The mdraid view now displays a prominent Degraded status, available member count and separate detected-member list.
- The disposable mirror integration reassembles read-only with one loop member detached. It verifies the same kernel degradation state and checks the payload checksum. The GTK test covers the badge and member summary. The release adds display and testing only.

## Super Storage 0.3.0-alpha — OpenZFS inventory

- Hands-on testing confirmed RAID1 creation via the Manager-installed helper. GNOME Disks showed the resulting raw array. Filesystem creation is separate.
- The OpenZFS tab now shows allocated and free pool space, a health label and expandable status for already imported pools including vdev members, scrub or resilver output and reported errors. A failed backend or absent tools is visible instead of being counted as an empty inventory. Capacity stays available if the detailed status command fails.
- Storage Manager can explicitly install the distro’s `zfsutils-linux` package. OpenZFS inspection is unprivileged and only uses `zpool list` and `zpool status`. Pool creation, import, export and recovery remain future checkpoints.

## Super Storage 0.2.8-alpha — RAID helper management

- Storage Manager lists the RAID helper’s installed system package version and handles installation or update after explicit authorization. It follows the installed Super Storage channel, falling back to the Storage Manager channel. The terminal command is `ToolkitStorageManager raid-helper`.
- A fixed unprivileged recipe packages the approved helper files without executing a remote build script. Dpkg receives a sealed archive and refuses downgrades. App rollback and uninstall remain independent of the system package.
- Tests cover Storage-only Manager controls, version comparison, package sealing and real installation through Manager on the disposable Ubuntu RAID runner. Interactive desktop administrator authorization remains to be checked on physical hardware.

## Super Storage 0.2.7-alpha — Create array availability

- Show **Create array…** as soon as RAID0, RAID1 or RAID10 is selected. Keep it disabled until preflight passes and the RAID helper is installed. Show the missing-helper explanation and link before preflight. The 0.2.6 helper remains compatible.
- GTK regression covers a missing helper, blocked preflight, a successful preflight and typed confirmation. The privileged write path is unchanged.

## Super Storage 0.2.6-alpha — RAID0, RAID1 and RAID10 creation

- Hands-on preflight was confirmed for two SATA drives. After a clean preflight for RAID0, RAID1 or near-two-copy RAID10, the GUI can show a typed confirmation with the named member drives and request administrator authorization through the separately installed helper package.
- The Debian helper package installs root-owned code. After authorization it independently checks boot ancestry, device identity, current use and signatures, then calls the system mdadm with boot-scoped disk-sequence paths. There is no force, wipe, format or automatic retry. The helper requires the system's by-diskseq links. mdadm opens member paths itself, so this is not an atomic transfer of the checked descriptors.
- Hosted integration uses a dedicated VM and disposable loop-backed members for all three layouts, with the production helper and a test-only inventory adapter. It checks md discovery and read-only reassembly with a payload checksum. Physical hardware, OS replacement and the interactive authentication path need hands-on verification.

## Super Storage 0.2.5-alpha — layout selection and read-only authorization

- Hands-on testing found that normal desktop permissions blocked both signature reads and that layout estimates were not selectable. Layout rows now select the plan being reviewed. Preflight validates that layout against the drive count and rechecks the identities.
- On permission denial, request an exclusive read-only descriptor through UDisks and check its identity and access mode before using libblkid directly on the descriptor. Report authorization cancellation or denial and busy-drive errors separately. There is no privileged Storage helper or write path.
- Fixtures verify layout validation, the exact read-only UDisks request, descriptor closure and probing a disposable ext4 image through an open descriptor. The real desktop authorization prompt and physical-drive checks remain pending.

## Super Storage 0.2.4-alpha — RAID1 preflight and reassembly

- Hands-on testing confirmed the capacity bar fix. The RAID planner now offers **Run RAID1 preflight** for two or more selected drives. It compares a fresh inventory and kernel disk sequence against the selection, blocks newly in-use or missing drives, and reports detected signatures or an incomplete probe. Signature listing runs unprivileged and never authorises a write.
- Synthetic tests cover reuse of a device number, changed mounts, absent sequence, existing RAID signatures and read permission errors. The hosted disposable test creates a loop-backed mirror, writes a synthetic payload, stops and reassembles the array read-only, and compares SHA-256. GTK exercises the preflight controls with a synthetic report.
- A narrow privileged write path, fresh-OS recovery and physical hardware validation remain pending before array creation can be added to the app.

## Super Storage 0.2.3-alpha — RAID capacity bar rendering

- Hands-on feedback showed a legend and empty rows where the bars should appear in 0.2.2-alpha. Use a GTK picture backed by a memory texture. Keep the existing capacity estimates, legend, hover amounts and accessible text.
- The desktop test captures the mapped planner under Xvfb and checks the visible segment colours for both a mirror and a stripe with unequal drives. The old test invoked the snapshot method directly and did not check on-screen pixels.

## Super Storage 0.2.2-alpha — RAID capacity bars

- RAID layout estimates now use an equal-width bar per layout, scaled to the total raw capacity of the selected drives. Segments distinguish usable data capacity, protection and unused capacity from unequal drive sizes. Exact rounded amounts are available on hover and via the accessible label. Metadata and filesystem overhead remain outside the estimates.
- Automated fixtures cover mixed sizes, RAID6 with equal members, RAID0 with no protection and the GTK rendering path. The next functional checkpoint remains isolated identity revalidation and write-path work.

## Super Storage 0.2.1-alpha — RAID planner presentation

- Hands-on testing of 0.2.0-alpha confirmed layout planning with two drives and the boot-drive exclusion. The updated GTK planner separates selectable drives, exclusion reasons, and layout estimates. Capacities are right-aligned beside the drive or layout they describe.
- The planner remains read-only, using the same eligibility and capacity calculations as 0.2.0-alpha. The GTK regression covers selection count, excluded boot-drive details and layout visibility. Identity revalidation and isolated write-path work remain the next functional checkpoint.

## Super Storage 0.2.0-alpha — first mdraid planning checkpoint

- Device rows show model and essential status. **Device details** contains paths and identifiers.
- **mdraid → Plan a RAID layout** compares RAID0, RAID1, RAID5, RAID6 and RAID10 near-two-copy layouts. Estimates use the smallest selected member, omit overhead and explain excluded drives. The planner only uses existing unprivileged inventory.
- Synthetic eligibility and layout fixtures cover boot ancestry, mounts, metadata, member disks, ambiguous identity and unequal capacities. The hosted GTK checks exercise device details and layout selection, alongside kit regressions and existing disposable mdraid discovery. Physical hardware and clean-OS recovery remain pending.
- Next checkpoint is disposable-disk identity revalidation and a scoped privilege boundary, followed by checksum and fresh-OS recovery acceptance before adding write actions.

## Super Storage 0.1.2-alpha — drive-only Devices view

- Hands-on feedback confirmed the new Super Storage icon and found that the default list still showed EFI and root partitions as separate rows. The default view now shows one row per drive, with boot backing status. **Show all block devices** includes partitions and their topology. The hosted GTK test exercises the checkbox against a synthetic boot disk and Snap loop mount.
- Treat the two current Manager apps and their icons as temporary. The agreed follow-up is one suite-styled Manager with **Toolkit** and **Storage** sections, a single launcher and a dedicated logo. Keep version and channel operations independent across the two sections. The Manager merge is deferred.

## Super Storage 0.1.1-alpha — desktop and device list feedback

- The Devices tab defaults to drives and their descendants. **Show all block devices** restores the full tree. CLI inventory, boot ancestry and mdraid and ZFS discovery use the full topology.
- The standalone launcher is named **Storage Manager** and retains its existing desktop ID and command. A packaged blue disk-stack icon replaces the symbolic icon for Super Storage. On upgrade from 0.1.0-alpha, the new Manager refreshes both existing entries when reopened.
- Synthetic fixtures, the upgrade from the published 0.1.0-alpha recipe, coexistence with Stable 1.4.0, and independent update/rollback/removal passed locally. The [Storage workflow](https://github.com/SamVgamer/linux-workshop-toolkit/actions/workflows/storage-checks.yml?query=branch%3Adevelopment%2Fsuper-storage) also includes hosted GTK startup and disposable mdraid discovery. GNOME app-grid appearance on physical hardware is pending.
- The next product checkpoint is 0.2 mdadm. Continue with isolated privilege-boundary, drive identity and clean-OS recovery tests.

## Super Storage 0.1.0-alpha — read-only inventory

- The first Storage milestone adds a native GTK dashboard based on the existing block-device tree, disk identification, boot ancestry, sysfs mdraid status and imported OpenZFS pool discovery. No privileged Storage helper or mutation actions are installed.
- Storage uses a separate Linux Toolkit Manager instance and activation state. The already-published Manager 1.4.0 has a fixed catalog. The Storage manager can manage its own channels without replacing the existing Manager or any general apps.
- [Storage CI](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/49420187724) passed the GTK package launch and unprivileged discovery of a RAID1 array backed by two disposable loop images on an Ubuntu VM. Local fixtures cover multi-parent boot ancestry, mdraid, ZFS parsing and Storage package lifecycle. OpenZFS pool discovery is fixture-tested only. Physical-drive testing and fresh-boot recovery remain later checkpoints.
- Next milestone is 0.2 mdadm. Start with isolated drive identity revalidation, privilege boundaries, checksum acceptance and recovery from a clean OS before adding mutating operations.

## Super Storage — approved scope, 2026-12-15

- Read [SUPER_STORAGE.md](SUPER_STORAGE.md) for the full approved product scope, provisional milestones and safety acceptance gates. Continue the existing prototype below. Stable Manager 1.4.0 is the baseline; do not change general publication streams. No new functional changes in this documentation checkpoint.

## Super Storage — read-only discovery checkpoint

- Branch `development/super-storage` starts from Stable 1.4.0. The prototype lives in `super-storage/`. It reads the working kernel's block-device view with `lsblk` as the current user and returns device trees, filesystem metadata and mount locations.
- Three synthetic tests passed. They cover shared mdraid topology, missing metadata and malformed inventory. The next step is backend-specific read-only mdadm and OpenZFS discovery against disposable virtual disks, then an inventory view in the standalone app.
- Storage Development and Storage Beta remain reserved, with no installable build at this checkpoint. The stable Toolkit and Manager catalog retain their existing releases.

## Stable 1.4.0 release — 2026-12-14 (AWST)

- The user approved publishing the tested v1.4.5-alpha application code at `b880e599962807f48af6916153beaea25a1a790d` on Stable. Stable 1.4.0 adds the modular Manager, the daily startup check, version footers, and the verified migration and desktop refresh work.
- Users on Stable 1.3.0 run `ToolsUpdate`. Development users run `ToolsUpdate --channel stable` and confirm the switch with `UPDATE`. Finish jobs first, then reopen Manager and other Toolkit apps.
- The approved alpha passed [GitHub Actions](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/49274085987). Stable validation runs on [development/v1.4.0-stable](https://github.com/SamVgamer/linux-workshop-toolkit/actions/workflows/alpha-tests.yml?query=branch%3Adevelopment%2Fv1.4.0-stable). The previous Stable checkpoint is `8279555b513113391845f4897a03e4c5c8ee08b0`.

## v1.4.5-alpha — Manager startup update check

- Toolkit Manager automatically checks installed app channels once per 24-hour period on startup. The attempt time is stored per install. Manual checks bypass the cooldown. The background check leaves app versions and controls untouched while release metadata is fetched.
- Tests cover the exact cooldown boundary, offline retry suppression, read-only behavior, manual checks and update indicators in GTK.

## v1.4.4-alpha — refresh desktop shortcuts

- On the reported machine, Manager Open and the desktop ID launched Workshop successfully while the system app grid icon failed. The updater now stages desktop entries outside the watched menu directory when both use the same filesystem, then publishes a final desktop entry update after registration is complete. Manager offers **Refresh app menu** and the CLI offers `ToolkitManager refresh-shortcuts`. These operations preserve unrelated shortcuts and leave active app versions in place.
- A live GIO monitor regression checks that the change notification resolves to the completed Workshop shortcut. The user's existing GNOME session remains the hands-on check.

## v1.4.3-alpha — version display and Workshop startup

- Super Recovery and the full Super Compress workspace display their own installed release from the package's VERSION file.
- Toolkit Manager shows early launch failures after Open. Hosted verification launches the packaged Workshop shortcut on Ubuntu 26.04 from a clean temporary profile without a terminal.

## v1.4.2-alpha — correct migrated app launches

- The modular Workshop desktop entry omitted `--gui`, so desktop launches without a terminal could exit from the CLI. Desktop and Manager launch commands now use the same graphical arguments. The Manager opens the current installed app and reports when a matching legacy window needs to close.
- Launch regression coverage uses a terminal-free process. Migration tests exercise Stable 1.3.0 and the published 1.3.8-alpha payload, including their actual desktop registrations.

## v1.4.1-alpha — finish legacy migration

- The user found Workshop Toolkit still open at 1.3.8-alpha after installing the modular suite. After verifying active launchers, Nautilus and local rollback copies, the Manager now retires the legacy directory and removes duplicate payload files. Files without a verified duplicate remain under `Linux-ToolKit/legacy-files`. Cleanup waits for legacy processes to close and resumes when the Manager opens.

## v1.4.0-alpha — modular Manager

- Starting baseline is Stable 1.3.0 at `8279555b513113391845f4897a03e4c5c8ee08b0`. The active branch is `development/v1.4.0-alpha`.
- Linux Toolkit Manager stages each app under `Linux-ToolKit/apps`. A single activation pointer selects the app revisions together. Cached packages support integrity-checked repair and rollback. Active jobs can continue using their original revisions. The old v1.3 payload, user configuration and recovery output are kept.
- Selected recipes determine the dependency set. The Manager uses distro apt tools for system packages and stages Python environments as the user. General channels remain Stable, Beta and Development. Both Storage channels remain unavailable pending a compatible Super Storage package.
- Local discovery passed 265 tests with 43 environment-dependent skips, including tests against the actual v1.3.0 payload. A hosted Ubuntu runner bootstrapped Manager-only in a clean profile. The [development workflow](https://github.com/SamVgamer/linux-workshop-toolkit/actions/workflows/alpha-tests.yml?query=branch%3Adevelopment%2Fv1.4.0-alpha) checks GTK, Nautilus, UDisks and existing applications. Use `ToolsUpdate --channel development` from v1.3.0 after active jobs finish, then restart Files.

## Stable 1.3.0 release — 2026-12-14 (AWST)

- Approved for Stable after the user confirmed v1.3.9-alpha worked. The release uses the approved code at `c032e1bb992bd75b2178ed543ed728a73a7d8fcf` with the stable version and release documentation. The previous Stable checkpoint is `62a5f5e5b60bb342a3b2d72ee62c58136e718379`.
- Super Recovery includes guided drive imaging, read-only Standard recovery, Deep recovery through PhotoRec and verified exports. Existing Toolkit commands and recovery backends keep their established behavior.
- Stable 1.2.0 users run `ToolsUpdate`. Development users run `ToolsUpdate --channel stable` or select Stable in Workshop Toolkit. Confirm with UPDATE and reopen the app. Recovery preferences and job folders are preserved.
- Stable candidate `60fda237e28487c5a47127f96df8a4d082e01d1d` passed [the stable candidate’s GitHub Actions run](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/49240474975), including read-only UDisks recovery, native PhotoRec and GTK. Isolated upgrades from 1.2.0 and 1.3.9-alpha exercised the updater and installer with system dependencies stubbed. Both required UPDATE and retained settings, recovery output and an unrelated Nautilus extension.

## v1.3.9-alpha development — 2026-12-14 (AWST)

- Standard recovery on a large image reported an incomplete job after verified export because temporary image cleanup timed out. Super Recovery now checks fresh UDisks state after timeout, retains the verified export totals and reports a cleanup warning only if release remains unconfirmed. A failed mount, source change, failed export or cancellation keeps its own outcome.
- Local Super Recovery and updater regressions passed. The candidate `cee844bb939071db8229e9fe9956f21a79ba0dc6` passed native read-only ext4 and partitioned exFAT recovery, plus the Ubuntu 26.04 Nautilus, imaging, sudo-rs and picker checks in [the hosted workflow](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/49239353358). The timeout regression uses simulated late UDisks replies. The user subsequently confirmed v1.3.9-alpha worked and approved stable promotion.

## v1.3.8-alpha development — 2026-12-12 (AWST)

- Standard and Deep expose a live recovery log with job stages, worker activity, and bounded excerpts from PhotoRec or verified export. The app distinguishes quiet periods, cancellation waiting, and detaching the read-only image. Log-file reads run outside GTK.
- New job folders are grouped under **Recovery jobs** in the selected destination. Existing recovery outputs are kept in place.
- A reported stall on a large image with 32 export workers motivated the diagnostics. Standard with 32 workers and native Deep carving use disposable fixtures. A matching stall on the reported image has yet to be reproduced. Code checkpoint `1f4d4deae3644f0ce093671b31dcb08cec7e1b39` passed [run 503](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48949050943), including a live GTK log while a worker is waiting, real PhotoRec carving, and native UDisks recovery. Run `ToolsUpdate` on Development after active jobs finish.

## v1.3.7-alpha development — 2026-12-12 (AWST)

- The Super Recovery verified-export panel displays percentage, processing speed and time remaining based on the shared transfer engine's copy and verification counters. Scanning stays indeterminate. The display is specific to Super Recovery. Code checkpoint `2396b81642912a27380f49e8aed7e628700c285b` passed [run 498](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48948031333), including the export-metrics regressions and native read-only recovery tests. Run `ToolsUpdate` on Development after active jobs finish.

## v1.3.6-alpha development — 2026-12-12 (AWST)

- A dedicated modal lists eligible image partitions with their volume labels, filesystems and sizes. There is no default selection when more than one partition is eligible.
- Super Recovery verifies and reuses a read-only mount when the desktop mounted a partition on the fresh job-owned loop. Cleanup unmounts that loop's partitions before detaching it. Code checkpoint `21b32118bec7d5c5ab3041fb4385256fdd829c38` passed [run 493](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48947303452). Hosted tests cover the GTK dialog and reproduce the mount race on a disposable image with ext4 and exFAT, checking verified export, release of both image mounts, and an unchanged image digest. Run `ToolsUpdate` on Development.

## v1.3.5-alpha development — 2026-12-12 (AWST)

- **Image a physical drive…** is above the image and mapfile fields. The standalone app defaults both output folders to `~/Recovery`.
- Super Recovery fills the image and mapfile paths after a successful Rescue run whose outputs match and whose mapfile covers the complete image. The recovery review remains a separate action. Code checkpoint `6023bf79c5a3664e2da1cb8501027ac0d57db234` passed [run 487](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48941851531), including long logs, incomplete maps, an actual ddrescue-generated pair, the native destination picker, and the GTK handoff. Run `ToolsUpdate` on Development after active jobs finish.

## v1.3.4-alpha development — 2026-12-12 (AWST)

- The Super Recovery status and progress bar use ddrescue’s reported percentage rescued. The existing image, mapfile, confirmation and authentication workflow is reused. Code checkpoint `b85c29c57ebeb0fa6c89bd85b7f7f628c5a3eab8` passed [run 482](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48940509898). Tests include real ddrescue output on Ubuntu 26.04 using a disposable file, incomplete log updates, and the GTK progress display. Run `ToolsUpdate` on Development after imaging has finished.
- On v1.3.3-alpha the user confirmed that imaging started successfully on a physical drive after ejecting its mounted volume. The screenshot showed imaging in progress. A completed physical run has yet to be reported.

## v1.3.3-alpha development — 2026-12-12 (AWST)

- Zenity rejected the custom acceptance button label on the imaging destination chooser. Super Recovery now only renames the picker and keeps Zenity’s normal buttons. Code checkpoint `ccd815ea062bde1e882850feff9d71596a324f89` passed [run 477](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48939658145). The native regression opened the real Zenity 4.2.1 dialog on Ubuntu 26.04 through the Super Recovery wrapper and checked the visible title. Detached sudo-rs authentication also passed.
- Run `ToolsUpdate` on Development and reopen Super Recovery. The standalone app continues to use the existing Rescue command.

## v1.3.2-alpha development — 2026-12-12 (AWST)

- Physical-drive imaging uses process-private wrappers to ask sudo for graphical authentication and to clarify the image and mapfile destination. The existing Rescue command and shared askpass helper keep their existing behavior.
- The main window shows a short imaging status. **View imaging log…** opens a separate dialog and closing it returns to the same recovery layout. Code checkpoint `f154781bc1d56b628e6caafd07a8f830c37c3b1d` passed [run 472](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48938948856), including actual detached sudo-rs authentication on Ubuntu 26.04 with a disposable account, destination chooser argument tests, cancellation, and the GTK window layout. Physical-drive imaging still needs a hands-on check. Run `ToolsUpdate` on Development and reopen Super Recovery.

## v1.3.1-alpha development — 2026-12-12 (AWST)

- Super Recovery puts notification preferences under Settings. Physical-drive imaging opens the existing Rescue dialogs and captures its progress in the app. A dedicated Cancel imaging action sends an interrupt to the private Rescue process group and waits for the existing cleanup. Logs stay in the user state directory.
- The Toolkit’s existing Rescue command and graphical authentication helper are reused through their current interfaces. Code checkpoint `489364808e8833d3f05577c9aad8ed4046f2daad` passed [run 467](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48938013348). The regressions check the detached process, graphical authentication handoff, safe interruption, notification preference and imaging results in GTK. Physical-drive imaging remains a hands-on check. Run `ToolsUpdate` on Development and reopen Super Recovery.

## v1.3.0-alpha development — 2026-12-12 (AWST)

- Built standalone Super Recovery on `development/v1.3.0-alpha` from Stable 1.2.0 checkpoint `62a5f5e5b60bb342a3b2d72ee62c58136e718379`. Existing Toolkit commands and recovery backends are reused through their existing interfaces. Shared installation and desktop registration add the new app.
- Standard temporarily mounts a reviewed raw image read-only through UDisks. Deep hands its read-only image to the existing PhotoRec controller. Both export verified copies or use a selected Super Sort profile. The acquisition shortcut opens the existing Rescue workflow in a terminal. Select its image and mapfile when Rescue finishes.
- Preserve images, mapfiles, raw carved data and logs. Jobs record stage, profile and results in a private folder. Profiles control method, export mode, sorting rules, recursion and worker count. Stage records are available for review. App-level resume, encrypted filesystem support and bypassing incomplete mapfiles are outside this alpha.
- Candidate `8c48694125578ecf636d8434e13d94c73f921455` passed [run 462](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48937099768), including synthetic ext4 recovery through UDisks, automatic detach, real PhotoRec carving and verified sorting, GTK review, and the existing Toolkit regressions. An isolated installation confirmed the new launcher and verified that a downgrade disables it. Physical-drive imaging remains a hands-on check.
- On Development run `ToolsUpdate`, confirm UPDATE, and open Super Recovery. From Stable use `ToolsUpdate --channel development` to switch explicitly.

## Stable 1.2.0 release — 2026-12-12 (AWST)

- Approved promotion of the complete v1.2.7-alpha feature set as the v1.2.0 feature release. The user confirmed the GNOME Files archive viewer worked. The stable package uses the tested alpha source at `67a267da7918701947405ba53acbe6d29e7bcc18` with the stable version and release documentation. The previous stable checkpoint is `9c2c18e753c4d62d358263f280974459f7134ec3`.
- Super Compress, read-only archive browsing in GNOME Files, mixed selections, compact context jobs and per-app profiles are on Stable. GNOME Files browsing requires the GVfs archive backend. The built-in viewer remains available for fallback and selective extraction.
- Stable 1.1.0 users run `ToolsUpdate`. Development users run `ToolsUpdate --channel stable` or select Stable in the launcher. Confirm with UPDATE, then reopen toolkit apps and restart Files.
- Isolated installs verified the upgrade from Stable 1.1.0 and explicit switch from Development 1.2.7-alpha. Both required UPDATE, installed the new provider, and preserved user configuration and an unrelated Nautilus extension. The Development switch also retained its compression profiles.
- Release preparation and CI are tracked on [development/v1.2.0-stable](https://github.com/SamVgamer/linux-workshop-toolkit/actions/workflows/alpha-tests.yml?query=branch%3Adevelopment%2Fv1.2.0-stable). Development remains on the v1.2.7-alpha checkpoint.

## 1.2.7-alpha release — 2026-12-12 (AWST)

- Published native archive browsing on `alpha` from `development/v1.2.7-alpha`. Code checkpoint `6800e1edbc7df3d55bebd94e2936afeddea3eb48` passed [run 451](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48933603026). Stable remains 1.1.0.
- Both **Browse Archive** actions open supported archives as read-only folders in GNOME Files after Super Compress validates the archive. The context action closes its progress window when Files opens. Eject the archive in Files when finished.
- The in-app browser handles fallback and keeps selective extraction and bounded text previews available. Passwords stay inside Super Compress. The native GVfs mount is optional and checks the archive fingerprint before and after mounting.
- Tests cover the GTK launch, in-app fallback, Nautilus 4.0 and 4.1 providers and reading a ZIP member through the real read-only GVfs mount. Run `ToolsUpdate`, confirm UPDATE, and reopen Super Compress and Files.

## 1.2.6-alpha release — 2026-12-12 (AWST)

- Published archive browsing on `alpha` from `development/v1.2.6-alpha`. Code checkpoint `209dc7e9a0a90be04a7cbf3d1c6142735f03c6df` passed [run 446](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48931487143). Stable remains 1.1.0.
- **Browse Archive…** in Super Compress opens an archive picker. In Files, **Super Compress → Browse Archive** opens the contents of a single supported archive directly. The browser lists names, sizes and folders. Checked entries remain available when switching to Extract.
- **Preview text** reads a UTF-8 member up to 256 KiB in memory through the bounded archive worker. Browse and preview need no destination and create no extracted files. Archive fingerprints protect a preview from a change between listing and reading.
- Tests cover the Nautilus 4.0/4.1 action, GTK picker, context launch into the browser, read-only text display, and rejection of binary, missing and oversized members. Run `ToolsUpdate`, confirm UPDATE, and restart Files.

## 1.2.5-alpha release — 2026-12-12 (AWST)

- Published the mixed-selection update on `alpha` from `development/v1.2.5-alpha`. Code checkpoint `9312459675cf5626184f8bf1bf6fc94cc9559eff` passed [run 440](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48930363309). Stable remains 1.1.0.
- Nautilus selected-item and background actions have distinct IDs. The provider handles the complete selection as one set and shows an explanation when a selected location cannot be resolved.
- A native Files session with two files and two folders captured all four items through Copy and Select for Sorting. Compress Here produced a ZIP containing the exact selected set. GTK tests verified all three job pipelines excluded unselected siblings. Nautilus 4.1 also passed the provider test.
- Run `ToolsUpdate`, confirm UPDATE, and restart Files. Open the menu on a highlighted item or press Shift+F10 with the selection active.

## 1.2.4-alpha release — 2026-12-12 (AWST)

- Published the Files runtime and Compress Here fixes on `alpha` from `development/v1.2.4-alpha`. Code checkpoint `2ce49b87fe85b453a32400185eb1cb3b8f2dc067` passed [run 435](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48928166047). Stable remains 1.1.0.
- Toolkit jobs from Files start in a current-build process. The standalone launcher reuses a workspace only after checking its release. A local session-bus test kept 1.2.3-alpha open while launching the new workspace and running a direct Sort with the exact selected folder.
- Files requests carry a protocol and release stamp. Stale requests alert the user to restart Files and reselect. Old clipboard entries are discarded so a previously captured parent folder cannot be used.
- **Compress Here** sets the selected items' common parent as the destination. **Compress to…** opens a folder picker. Direct job actions use an enabled context profile or regular saved settings, with no setup preview. Move confirmation and verification still apply. Settings displays the running version.
- Run `ToolsUpdate`, confirm UPDATE, close Files with `nautilus -q`, and reopen it. Reselect sources to refresh the Toolkit clipboard. `ToolsVersion` should report 1.2.4-alpha. The reported physical GNOME session remains to be checked after updating.

## 1.2.3-alpha release — 2026-12-12 (AWST)

- Published saved Nautilus job profiles on `alpha` from `development/v1.2.3-alpha`. Code checkpoint `9516f9e6951684d2e04e32733c556e2674a00b96` passed [run 430](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48926673803). Stable remains 1.1.0.
- Use **Settings → Context Menu Profile** in each Super app. Profiles are saved separately from regular defaults. A saved, enabled profile runs selected-item jobs directly in the compact window. Files actions with a known destination use it first. Other jobs use the profile destination, save the archive beside selected items when configured, or open a destination picker.
- Nautilus source actions use selected-item URIs. Background menus supply destinations and cannot substitute the current folder as a source. Move and Sort uses the selected rules and confirms the move before writing. It verifies each file before removal and retains source folders.
- Tests exercised folder selection, profile editing, preset archive options, exact-source copy, direct Sort, destination-picker cancellation, Move and Sort confirmation and verification, and Nautilus 4.0/4.1. Physical Files interaction and live SMB/GVFS are still hands-on.
- Run `ToolsUpdate`, confirm UPDATE, and restart Files to load the new menu actions.

## 1.2.2-alpha release — 2026-12-12 (AWST)

- Published compact Nautilus job windows on `alpha` from `development/v1.2.2-alpha`. Code checkpoint `67e6fea2a590a72a0e0f4a711ba5d5aff026ebde` passed [run 425](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48924750550). Stable remains 1.1.0.
- Super Copy, Super Sort and Super Compress use a smaller review window for file manager requests and a compact progress and result view after launch. Progress and successful results target 490 × 235 logical pixels. Conflict decisions and expanded reports have additional room. Open in app and the regular launcher use the standard workspace.
- Virtual-display tests verified the allocated window size, quick Copy, Move confirmation, Sort preview and archive extraction. A disposable collision confirmed that the compact window expands for a conflict decision and shrinks after the no-overwrite result. Standard workspace and Nautilus 4.0/4.1 provider regressions passed. Physical Wayland placement and scaling remain hands-on.
- Run `ToolsUpdate` on Development and confirm with UPDATE. Restart Files to load the updated Open in app action.

## 1.2.1-alpha release — 2026-12-12 (AWST)

- Published the Nautilus and icon hotfix on `alpha` from `development/v1.2.1-alpha`. Code checkpoint `750ea36c8053c6ba6e7912f974c4de861ee1213c` passed [run 419](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48923318016). Stable remains 1.1.0.
- Nautilus 50 selects the 4.1 typelib before importing providers. The old provider pinned 4.0 and failed to import. The installed-provider regression checks both loader selections and verifies selection and background menu behavior.
- Super Compress uses the same outer and inner icon frame dimensions as Super Copy and Super Sort. The actual desktop session remains the place to confirm GNOME redraws the icon and shows the refreshed menus after Files restarts.
- On the Development channel, run `ToolsUpdate` and confirm with UPDATE. `ToolsVersion` should report 1.2.1-alpha. Restart Files to load the updated provider.

## 1.2.0-alpha release — 2026-12-12 (AWST)

- **1.2.0-alpha was published on `alpha`.** The release branch was `development/v1.2.0-alpha`. Validated code checkpoint `1654ff63186928aaaefdbbea59f6922605ee7f2e` passed all Ubuntu checks in [run 414](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48920175806). Stable 1.1.0 remains on main at `9c2c18e753c4d62d358263f280974459f7134ec3`.
- Added Super Compress, per-app desktop settings and notifications, Nautilus menus, a toolkit-only clipboard, and installer lifecycle integration. Copy review remains the default. Move confirmation and Sort preview/revalidation apply to context actions.
- The automated suite covers verified creation and extraction for all seven formats, stored RAR/RAR5 fixtures, encrypted ZIP, bad member paths and types, resource limits, cancellation, batch jobs, profile/settings persistence, notification preferences, real GTK/Nautilus API interactions and confirmed downgrade cleanup. A local eight-volume RAR5 regression fixture also passed integrity testing and extraction.
- The actual install, cached repair, Stable downgrade and uninstall scripts passed in an isolated user directory using pre-provisioned dependencies, an apt stub and an unmodified stable checkout served through a local Git fixture. Settings and unrelated extensions were retained in lifecycle tests.
- Physical GNOME/Wayland, desktop notification delivery, and live SMB/GVFS validation remain hands-on. Encrypted RAR/RAR5 remains unvalidated. Extraction requires atomic no-replace directory rename on the destination filesystem.

## Stable 1.1.0 — published

- Approved promotion of the tested parallel engine; default four workers for new settings, saved preferences preserved. Engine API default remains one; Ask, Skip and identical-file skipping remain sequential.
- Final parallel pause/resume/cancel and worker preference tests added. Stable candidate passed all automated checks in run 403 and was promoted to main at 744c8e133cc98ec3eaa12663a90484567e424884.
- Hands-on benchmark results are in RELEASES.md and the public README. No private data retained.
- Live worker adjustment, adaptive concurrency, filename caching and SMB offload deferred beyond this release.
- Next feature milestones: Super Compress (1.2), then Super Recovery (1.3); Super Duplicate remains exploratory.

## Published channel checkpoint — 2026-12-11
- Stable 1.0.1 published on main at 50165d26739bbb566a862d6207b46ee0d838fb5d; [run 388](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48812732981) passed. Includes channel selector only, retains stable sequential transfer engine.
- Development 1.1.0-alpha published on alpha at 63be08bd56d2a8d3aa3ea20d716a127df73cbb28; [run 387](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48811743544) passed. Includes bounded parallel engine and selector.
- Upgrade from 1.0.0 normally, restart, select Development, confirm update, restart. Beta unpublished. Real hardware performance and channel switching on installed systems remain to be verified. Default worker count remains 1; Ask and identical-file skipping force sequential processing. Do not update while other toolkit applications are active.

## Previous checkpoint
- Version 1.0.0 published on main, based on tested 0.16.0-alpha code with stable updater and documentation changes only.
- Validated code checkpoint: e71b24fabdee1b918fa37e4c4ec9043aa62baf98; all 14 automated suites passed in [run 379](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48795631513). Physical hardware coverage remains limited.
- Existing alpha copy smoke test succeeded on a larger workload; extension folders and catch-all output were observed working. No private logs or screenshots retained.
- Previous tested alpha checkpoint: 5e4d97149ee7ef8e5b584439e5adfcfc6291bd11; all 14 suites passed in run 374.
- Stable migration requires running the main branch installer once; future stable updates use ToolsUpdate.
- .deb packaging on hold indefinitely. v1.1 focuses on shared transfer performance and release channel selection.
- Parallel engine checkpoint 43a566be9c7e5b2a54111725cea7b8baa2c50464 passed run 385; configurable 1–32 workers, default 1; interactive/duplicate-sensitive modes remain sequential. Real storage benchmarking pending.
- Channel selector implementation in development: Stable/main, Beta/beta, Development/alpha; installed VERSION determines active channel, switches require confirmation, target suffix validated. Stable compatibility backport and channel publication must be tested before advertising availability.

## Completed in 0.16.0-alpha
- Optional extension subfolders in sorting profiles; uppercase names, NO_EXTENSION bucket, legacy profiles unchanged by default.
- Offline searchable multi-select rule library, optional Unsorted catch-all, import ordering and overlap/shadow warnings.
- Compact setup spacing and bounded source list sizing.
- Pending guided setup prompts allow navigation after safe rejection and worker exit; actual workload remains protected.
- Advanced console collapse returns available space to the guided page.
- Regression tests and version documentation updated; all CI suites passed.

## Completed in 0.15.0-alpha
- Standalone Super Sort (SuperSort), sharing the verified Super Copy engine; original Sort/Organize rules and 29 workshop utilities remain intact.
- Named profiles, ordered GUI rules, first-match semantics, JSON import/export, optional recursion, read-only preview and revalidation before transfer.
- Match extension, filename glob, size or modification date; unmatched entries remain untouched; sorting never cleans source folders.
- Shared monitor-aware startup sizes; compact setup/results and fixed bottom actions.
- Installer, desktop entries, icon, documentation, unit and real GTK integration tests.
- Previous SMB/GVFS unsupported-permission warning fix retained; verification, sync and deletion safeguards unchanged.

## Next session

1. On a physical GNOME session, test the three Nautilus submenus, independent toggles, context review, verified Copy quick start, Move confirmation, Sort preview, archive member selection and native notifications. Use disposable files.
2. Test Super Compress on a mounted SMB/GVFS share, including atomic directory publication and conflict handling. Record which mount types support the required operations.
3. Test the installed Development-to-Stable path on Ubuntu and confirm `ToolsVersion` reports 1.1.0 after switching. Keep configuration and unrelated extensions intact.
4. Record alpha feedback and fix verified issues on the development branch. Stable promotion requires separate approval.

## Known boundaries
- Automated GTK tests use a virtual display, not the user's physical GNOME/Wayland environment.
- Default recovery profile excludes Windows system directories including AppData; custom profiles can change this.
- Preview displays up to 200 matching files before conflict renaming; full totals are shown.
- Package-managed installation (.deb) is on hold indefinitely; current installer is per-user.
- See RELEASES.md for current approved and proposed scope. Do not invent commitments.

