# Changelog

## Super Storage 0.5.1-alpha (Storage Development)

- Enable mdraid RAID5 and RAID6 creation with an updated helper and the existing drive checks.

## Super Storage 0.5.0-alpha (Storage Development)

- Compare and create single-disk, striped, mirrored and RAIDZ pools in the ZFS planner.
- Check persistent disk identities, signatures and the OpenZFS dry run before creation.

## Super Storage 0.4.4-alpha (Storage Development)

- Open to a Dashboard with existing RAID arrays, imported ZFS pools, health and capacity.
- Group RAID and ZFS under Array Creation, followed by Volume Management, future Shared Folders and Devices.

## Super Storage 0.4.3-alpha (Storage Development)

- Show a detected filesystem as unmounted with its type and label.
- Remove Super Storage’s boot-mount entry when deleting an array. Restore the entry if the array cannot be stopped.

## Super Storage 0.4.2-alpha (Storage Development)

- Delete eligible mdraid arrays by stopping the array and clearing RAID metadata on its verified members.

## Super Storage 0.4.1-alpha (Storage Development)

- Use a single `I AGREE` prompt for RAID creation, replacement and ext4 formatting.

## Super Storage 0.4.0-alpha (Storage Development)

- Add a Volumes tab with filesystem inventory, usage and UDisks mount and unmount actions.
- Create ext4 on eligible mdraid arrays with explicit device confirmation and signature checks.
- Configure removable UUID-based boot mounts for ext4 filesystems directly on mdraid.

## Super Storage 0.3.4-alpha (Storage Development)

- Show an estimated rebuild time when mdraid reports a usable sync speed.
- Label available and attached drive counts and explain absent filesystem usage without drawing a usage bar.

## Super Storage 0.3.3-alpha (Storage Development)

- Keep member health, filesystem usage and rebuild bars visible on mdraid cards, including when usage is unavailable or a spare is waiting for rebuild.
- Refresh mdraid readings automatically while its tab is open.
- Include the installed RAID helper and OpenZFS tools in Storage Manager’s **Update All**.

## Super Storage 0.3.2-alpha (Storage Development)

- Show mounted-filesystem usage and current mdraid sync progress on array cards.
- Add a confirmed blank-disk replacement flow for a degraded two-member RAID1.
- Move Repair, Rollback and Remove into **More** in Storage Manager.

## Super Storage 0.3.1-alpha (Storage Development)

- Make degraded mdraid arrays conspicuous and show how many RAID members are unavailable.
- Exercise discovery and checksum verification of a disposable RAID1 with one member absent.

## Super Storage 0.3.0-alpha (Storage Development)

- Add an OpenZFS dashboard for imported pool capacity, health, scrub or resilver status and member topology.
- Add an optional OpenZFS tools installer in Storage Manager.

## Super Storage 0.2.8-alpha (Storage Development)

- Add a RAID helper section in Storage Manager with installed version and separate Install and Update actions.
- Hand the Debian package to the system package manager as a sealed archive after explicit approval.

## Super Storage 0.2.7-alpha (Storage Development)

- Keep **Create array…** visible for supported layouts and explain when preflight or the separate RAID helper is required.

## Super Storage 0.2.6-alpha (Storage Development)

- Add confirmed RAID0, RAID1 and near-two-copy RAID10 creation through the optional system-installed RAID helper.
- Recheck drive identities and eligibility after authorization, and stop on existing storage signatures.

## Super Storage 0.2.5-alpha (Storage Development)

- Select a layout in the RAID planner and run preflight for that layout.
- Request exclusive read-only access through UDisks when direct reads require authentication.

## Super Storage 0.2.4-alpha (Storage Development)

- Add read-only RAID1 preflight with fresh drive identity, eligibility and signature checks.
- Verify disposable mirror reassembly and payload integrity in hosted integration tests.

## Super Storage 0.2.3-alpha (Storage Development)

- Fix blank RAID capacity bars and verify their coloured segments in the displayed GTK window.

## Super Storage 0.2.2-alpha (Storage Development)

- Add stacked capacity bars to RAID estimates for usable space, protection and unused capacity.

## Super Storage 0.2.1-alpha (Storage Development)

- Separate drive selection from layout estimates, align capacity figures and group exclusion reasons under **Excluded drives**.

## Super Storage 0.2.0-alpha (Storage Development)

- Keep essential drive information visible and move hardware identifiers and paths into **Device details**.
- Compare common mdraid layouts, capacity and redundancy using eligible drives in a read-only planner.

## Super Storage 0.1.2-alpha (Storage Development)

- Show only drives in the default Devices list. Partitions and other block devices are available in the full inventory.

## Super Storage 0.1.1-alpha (Storage Development)

- Show drives and their topology first, with an opt-in view of all block devices.
- Add a suite-style Super Storage icon and distinguish Storage Manager in the app menu.

## 1.4.0 (stable)

- Introduce Linux Toolkit Manager for per-app installation, updates, repair, rollback and release channels. Manager checks for updates on startup at most once every 24 hours.
- Migrate older installations to `Linux-ToolKit` with verified rollback packages and preserved preferences and recovery data.
- Refresh managed desktop shortcuts after updates and add **Refresh app menu** and direct app launch controls.
- Display the installed release in Super Recovery and the full Super Compress workspace.

## 1.4.5-alpha (development)

- Check for installed app updates when Toolkit Manager opens, at most once every 24 hours. Manual checks remain available and the startup check runs in the background.

## 1.4.4-alpha (development)

- Publish finished application shortcuts to desktop menu watchers after an update.
- Add **Refresh app menu** in Toolkit Manager to refresh existing shortcuts without reinstalling.

## 1.4.3-alpha (development)

- Show the running release at the bottom of Super Recovery and the full Super Compress workspace.
- Show app startup errors in Toolkit Manager when an app exits immediately after Open.
- Check the installed modular Workshop desktop launch on Ubuntu 26.04.

## 1.4.2-alpha (development)

- Launch Workshop Toolkit in graphical mode from its migrated application-menu shortcut.
- Add Open buttons in Toolkit Manager to launch the active app revision and identify legacy windows that need to close.

## 1.4.1-alpha (development)

- Retire the old installation after verifying the modular launchers and rollback packages. Remove verified duplicates, preserve unmatched files, and wait for legacy applications to close before finishing.

## 1.4.0-alpha (development)

- Add Linux Toolkit Manager for selective installation, updates, repair, removal, Update All and rollback.
- Install applications in versioned directories inside `Linux-ToolKit`. Activate a prepared set of versions together and preserve existing user preferences, logs and recovery data.
- Keep existing terminal commands and update Files integration to follow the active per-app versions.
- Register independent Storage Development and Storage Beta release streams as unavailable. Super Storage will ship separately.

## 1.3.0 (stable)

- Add standalone Super Recovery with guided drive imaging through Rescue and automatic handoff of the completed image and mapfile.
- Recover from a read-only filesystem mount or carve files with PhotoRec. Save named recovery profiles and export verified copies or use Super Sort rules.
- Show imaging percentage, verified export speed and ETA, and live recovery logs. Group each run and its logs under **Recovery jobs**.
- Recheck temporary image cleanup after a timeout. If successful recovery is followed by unresolved cleanup, show **Completed with warnings** and retain verified totals.

## 1.3.9-alpha (development)

- Report a temporary disk image cleanup problem as a warning after a verified recovery export, while retaining recovery failures and cancellations.
- Recheck UDisks after a cleanup reply times out to see whether the partition was unmounted or the image detached.

## 1.3.8-alpha (development)

- Add a live recovery log and job folder access for Standard and Deep recovery, with stage and quiet-period feedback.
- Group new runs under **Recovery jobs** in the selected output folder. Keep existing runs in place.

## 1.3.7-alpha (development)

- Show live processing speed, percentage complete and estimated time remaining for Super Recovery’s verified export.

## 1.3.6-alpha (development)

- Present a dedicated partition selection dialog with the volume label, filesystem and size.
- Reuse verified read-only mounts of the job’s own image and unmount its partitions before detaching.

## 1.3.5-alpha (development)

- Place **Image a physical drive…** above the image and mapfile fields.
- Default both imaging and recovery output to `~/Recovery` and fill in the matching image and mapfile after verified imaging completion.

## 1.3.4-alpha (development)

- Show ddrescue’s live percentage rescued beside the imaging counters and use it to fill the progress bar.

## 1.3.3-alpha (development)

- Restore Super Recovery’s imaging destination picker on Zenity 4. Keep the descriptive title and use Zenity’s default button label.

## 1.3.2-alpha (development)

- Explicitly request graphical sudo authentication when Super Recovery starts the existing Rescue command.
- Label the disk image and mapfile destination and show the imaging log only in a separate window opened on demand.

## 1.3.1-alpha (development)

- Put Super Recovery’s desktop notification preference under a clearly labelled Settings control.
- Show physical-drive imaging progress and results inside Super Recovery while preserving Rescue’s guided prompts and graphical authentication.

## 1.3.0-alpha (development)

- Add standalone Super Recovery with a source and destination review, named profiles, progress, cancellation and private output folders with stage records.
- Standard recovery uses a temporary read-only UDisks attachment. Deep recovery uses the existing PhotoRec backend and preserves raw output.
- Add verified copy or Super Sort exports with configurable workers, and link physical-drive imaging to the existing Rescue workflow.

## 1.2.0 (stable)

- Add Super Compress with verified archive creation, batch jobs, integrity tests, selective extraction and reusable compression profiles.
- Open supported archives through **Browse Archive** in GNOME Files as read-only folders. Use the built-in browser for fallback and small text previews.
- Add Nautilus menus for Super Copy, Super Sort and Super Compress. Use mixed selections, saved context profiles and compact progress windows. **Move and Sort** requires confirmation and verifies files before removing originals.
- Add per-app notification preferences and register the Super Compress launcher and Files integration during install and repair.

## 1.2.7-alpha (development)

- Open **Browse Archive** in GNOME Files as a read-only folder from Super Compress and from the Files context menu.
- Retain the built-in archive browser for selective extraction, text previews and archives that Files cannot open.

## 1.2.6-alpha (development)

- Add Browse Archive to the Super Compress header and the Files context menu.
- List archive contents and preview small UTF-8 text members in a read-only window without extracting files.

## 1.2.5-alpha (development)

- Give selected-item and folder-background Nautilus actions separate identifiers and check mixed selections through Copy, Sort and Compress.
- Show an explanation when a selected location cannot be resolved instead of quietly hiding all source actions.

## 1.2.4-alpha (development)

- Keep Files jobs on the installed build and discard older menu requests and selections after updating. Check the release of resident Super apps before reusing their workspace.
- Start direct Files jobs with regular saved options before a context profile has been configured. Keep the destination picker and Move confirmation as needed.
- Add Compress Here for the selected items' common parent and Compress to… for an explicit destination.

## 1.2.3-alpha (development)

- Use the exact selected items for file manager source actions and reserve folder-background menus for destination actions.
- Add independent Context Menu Profiles for Super Copy, Super Sort and Super Compress, with direct compact jobs and destination selection when needed.
- Add Move and Sort actions with confirmation and mandatory SHA-256 verification before removing each original.

## 1.2.2-alpha (development)

- Use compact review, progress and result windows for Nautilus jobs in Super Copy, Super Sort and Super Compress. Keep detailed results, logs and job controls accessible.
- Keep the regular workspace for app launcher and Open in app requests. Preserve existing Move confirmation and Sort preview requirements.

## 1.2.1-alpha (development)

- Fix missing Super menus on Nautilus releases that select the 4.1 API, including Ubuntu 26.04. The provider also accepts the 4.0 API used by Ubuntu 24.04.
- Match the Super Compress icon frame and visible size to Super Copy and Super Sort.

## 1.2.0-alpha (development)

- Add Super Compress with single and batch jobs, archive browsing, selective extraction, integrity tests, verified archive creation and saved profiles.
- Use bounded workers and staged no-overwrite outputs for local or compatible mounted storage. Reject unsafe paths, links, special entries and resource limit violations.
- Add per-app desktop preferences and notifications plus Nautilus menus for reviewed copying, moving, sorting, compression and extraction. Use a separate toolkit selection clipboard.
- Integrate Super Compress and owned Nautilus registrations with install, repair, uninstall and confirmed channel downgrades. Fix the successful-check timer for prerelease channels.

## 1.1.0 (stable)

- Promote the shared verified parallel transfer engine for Super Copy and Super Sort, with 1–32 configurable workers and aggregate progress.
- Default to four workers for new settings; preserve saved choices. Interactive and duplicate-sensitive conflict policies remain sequential.
- Preserve release channel switching and all verification, no-overwrite and source removal safeguards.
- Add final parallel cancellation, pause/resume and worker preference regression tests. Defer adaptive concurrency, live adjustment and other optimisations.

## 1.0.1 (stable maintenance)

- Add explicit release channel selection and confirmed switching while retaining the sequential transfer engine.

## 1.1.0-alpha — development

- Shared bounded parallel transfers, aggregate progress and configurable concurrency.
- Opt-in release channel selection and confirmed switches; stable remains default for normal installations.


## 1.0.0 (stable)

- Promote the 0.16.0-alpha feature set without adding new utilities or changing transfer safeguards.
- Stable installations check the main branch and accept stable version numbers only. Existing alpha installations migrate using the stable installer once.
- Retain the per-user installer; defer .deb packaging to v1.1.

## 0.16.0-alpha (development)

- Add optional extension subfolders to Super Sort profiles, searchable offline rule library with multi-select import, optional Unsorted catch-all and ordering/overlap warnings. Preserve existing profile defaults and transfer safeguards.
- Compact standalone configuration spacing and bound source-list growth.
- Distinguish pending guided setup from active execution; allow safe navigation away from pending prompts after worker exit. Restore configuration space when command output is collapsed.
- Add sorting and guided UI regression coverage.

## 0.15.0-alpha (development)

- Add standalone Super Sort with graphical named profiles, ordered rules, JSON import/export, optional recursive scanning and read-only preview followed by a revalidated sort plan. Reuse Super Copy's verified Copy/Move, conflict handling, progress and logging. Leave unmatched files and source folders alone; keep Workshop Sort and all 29 workshop utilities unchanged.
- Use monitor-aware initial window sizing for the three apps. Compact standalone setup and result pages and pin main action controls outside the page scroller.
- Add standalone sort registration and real-file, profile-editor, preview and GTK regression tests.

## 0.14.3-alpha (development)

- Distinguish unsupported Unix permission changes on SMB/GVFS from actual transfer failures. Display a successful completion when this is the only warning, while retaining affected-file counts, errno, and detailed metadata warning records. Keep timestamps, other errors, omissions and retained move originals visible as warnings or incomplete results. No changes to copy, verification, sync or source-deletion safeguards.

## 0.14.2-alpha (development)

- Fix Super Copy Move stopping on unsupported destination permission or timestamp operations, as encountered on GNOME-mounted SMB shares. Attempt each attribute independently; log explicit unsupported-operation errors as warnings while retaining verification, publication and sync requirements. Other metadata errors still stop Move before source removal.
- Display metadata warning totals and explain possible metadata loss in Move confirmation. Add regressions for unsupported permissions/timestamps, actual I/O failures and checksum failure after metadata warnings.

## 0.14.1-alpha (development)

- Add explicit Copy/Move selection to Super Copy. Move requires confirmation and destination SHA-256 verification and sync before removing the original. Skips and failed files retain originals; only scanned empty source folders are cleaned up after a completed move.
- Report verified bytes, moved files, and retained/removed folders. Keep Copy as the default and preserve its separate verification setting. Add regression tests for sync failure, destination changes, cancellation and move confirmation.

## 0.14.0-alpha (development)

- Add standalone Super Copy with dedicated desktop registration and icon; keep the 29 Workshop Toolkit utilities and their existing frontends unchanged.
- Add shared file-transfer engine with multi-source scanning, non-overwriting numbered conflicts, optional identical-file skips, destination checksum verification, pause/resume within a job, cancellation, byte-based progress/ETA and JSONL logs. No replace or move mode in this initial release.
- Remember copy settings, provide results and log-folder actions, and test real file transfers and the standalone GUI.

## 0.13.2-alpha (development)

- Close the main window after safely cancelling an outstanding setup prompt; offer cancel-and-close for active monitored/console workloads and wait-for-completion for updates, repairs and information reads. Keep existing cleanup and cancellation safeguards.
- Improve benchmark cards, chart layout, numeric alignment and scrollbar clearance; combine path and Browse controls, support Enter on entry prompts and remove duplicate cancellation controls during setup.
- Shorten the native administrator password dialog title without changing the secure sudo askpass flow. Add virtual-display tests for close during setup and after workload cancellation.

## 0.13.1-alpha (development)

- Use native sudo askpass for guided command authentication, without running the application as root or changing sudoers. Keep explicit noninteractive sudo calls unchanged; no password storage.
- Keep command output collapsed during ordinary processing, simplify choice rows, remove nested selection scrollers, reset the page scroll on new prompts and pin Continue/Cancel below the content.
- Align integrated report fields in a two-column grid; add tests for authentication helper scope and pinned action controls.

## 0.13.0-alpha (development)

- Integrate the remaining toolkit workflows using a private per-command guided UI channel and native keyboard/screen configuration pages. Preserve all 29 commands, existing backends, typed confirmations, sudo, read-only checks and monitor cancellation logic.
- Fix privileged MemoryInfo and other informational reports waiting on standalone GTK windows. Keep results visible in the main application after child exit. Inline drive reports, recovery prompts, GPU/storage/memory graphs and benchmark results; retain the terminal for authentication and detailed output.
- Keep native file pickers, fullscreen display inspection and graphics renderers as intentional external windows. Add protocol, real GTK/PTY interaction and cancellation regressions. Hardware and destructive-operation testing remains a technician task on spare devices.

## 0.12.0-alpha (development)

- Keep a persistent sidebar while browsing, running integrated pages or using the existing terminal fallback. Replace arbitrary quick links with a system overview, category cards and real session history; compact cards and use safe icon fallbacks.
- Add native pages for SystemInfo, MemoryInfo, DisplayInfo, USBInfo, BatteryHealth, SensorInfo, CPUStressTest, CPUBenchmark and ToolsVersion. Share CPU workload commands, watchdog, classification and result/report functions with standalone tools.
- Retain all standalone commands and CLI menu. Mark the 20 not-yet-integrated utilities explicitly; privileged SMBIOS reads still use the existing console workflow. Add GTK integration tests for configuration, cancellation and report display without exercising physical hardware.
- This is the first GUI-integration stage, not the final unified or packaged release.

## 0.11.0-alpha (development)

- Add a unified native GTK4 launcher with six-category navigation, overview shortcuts, global search and a real embedded VTE terminal for the existing tools.
- Make `Tools` open the graphical launcher in an interactive graphical session; preserve `Tools --cli`, explicit `--gui`, listings, version reporting and individual commands. Share one dynamic catalogue across both interfaces.
- Preserve interactive confirmations and sudo prompts; prevent normal launcher close while a child command is running. Keep the existing periodic update policy without auto-installation. Add a per-user application-menu entry and icon, including repair and uninstall integration.
- Add GUI/PTY integration tests, shared catalogue and search tests, and desktop-entry ownership checks. No changes to the 29 existing utility implementations; `.deb` packaging remains a release-candidate task.

## 0.10.0-alpha (development)

- Add Recover: select a raw image and output folder; run whole-image PhotoRec carving in a unique output directory, with source-identity checks, space reserve, progress, cancellation and preserved partial files/logs.
- Add MemoryBenchmark: selected-CPU Sysbench read/write transfer throughput and a native randomized dependent-access latency helper; allocation/thermal safeguards and CSV history.
- Give storage results a matching status banner and prominent peak sampled drive temperature.
- Add TestDisk, GCC and libc development headers; cover real synthetic-image recovery with a source hash check, and real Sysbench/native latency execution in CI.

## 0.9.0-alpha (development)

- Add StorageBenchmark in Benchmarks, using fio direct file-backed sequential and random workloads at queue depths 1 and 32. Offer 1, 4 and 32 GiB presets, bounded writes, free-space checks, mount/file identity checks and descriptor-anchored cleanup.
- Display backing device metadata, throughput, IOPS, mean/P99 latency, live graphs, mapped drive temperatures where available, result logs and CSV. Add a precautionary thermal cutoff and cancellation/phase watchdog. No raw-device writes or sudo.
- Add synthetic regression tests and a small real fio temporary-file CI suite. Physical storage performance, sensor availability and GTK rendering still require hands-on testing.

## 0.8.3-alpha (hotfix)

- Configure CPU and GPU software cutoffs independently for both graphics tools. Keep model-rated CPU reference and critical protection margins, and report CPU reference warnings separately from cutoff termination.
- Display combined CPU/GPU temperature and utilization graphs and key temperature/time metrics. Thermal stops identify the triggering sensor, reading and cutoff; preserve the final watchdog sample and withhold partial benchmark scores.
- Require readable CPU and selected GPU thermal sensors for monitored graphics workloads; add regression tests for independent cutoffs, exact stop readings and sensor loss. Vulkan completion and desktop layout still need hardware validation.

## 0.8.2-alpha (hotfix)

- Move CPU and GPU benchmark scores and key result details above the sensor graphs, with expandable full reports and log paths below. Use a matching result banner for GPU results.
- Hide unsupported GPU sensor graphs and reflow the remaining panels. Retain zero-valued readings and show other reported fans separately, including shared system fans where the driver exposes RPM.
- Add a regression test for missing, zero and newly available sensor groups. Desktop layout still requires hands-on validation.

## 0.8.1-alpha (hotfix)

- Fix Vulkan GPU selection: vkmark uses pipelineCacheUUID, not vulkaninfo's deviceUUID. Resolve the identifier through vkmark's device list, uniquely match vendor/device/name, reject ambiguous UUIDs, and confirm the renderer identity in results.
- Show backend failure messages directly in the GPU result window and retain the backend selection UUID in the report.
- Add regression tests with different physical-device and pipeline-cache UUIDs, duplicate identifiers, mismatches and diagnostic messages. Real graphics rendering still requires validation.

## 0.8.0-alpha (development)

- Split the menu into six categories, rename StressTest to CPUStressTest, and retain the old command as a hidden compatibility alias.
- Add GPUStressTest (timed Vulkan scene rendering), GPUBenchmark (Vulkan / verified Mesa GLX) and CPUBenchmark (30-second Sysbench throughput).
- Add selected-GPU telemetry, bounded rendering workloads, thermal checks, cancellation, native backend scores, result graphs and local CSV/log records.
- Add separate CPU thermal reference and software cutoff lines and tighter temperature graph scaling.
- Add vkmark, vulkan-tools, glmark2-x11, mesa-utils and sysbench dependencies; add synthetic GPU and benchmark regression tests. Driver/desktop compatibility and physical GPU rendering still require hands-on validation.

## 0.7.1-alpha (hotfix)

- Separate the automatic and model-rated thermal reference from the technician's custom software stop threshold. Preserve the 110°C software ceiling and a lower exposed CPU thermal-zone critical trip margin. Do not change hardware protections.
- Show the reference separately, warn near and at the reference, and require confirmation when a custom threshold exceeds it. A higher threshold is not a safe operating rating.
- Distinguish completed computational tests with thermal warnings from thermal cutoffs and tool failures. Add tests for threshold selection and result classification.

## 0.7.0-alpha (development)

- Add SensorInfo, a read-only live sensor table with per-channel min/max, terminal snapshot and exportable CSV history.
- Stress Test supports all logical CPUs, a pinned single logical CPU, one logical CPU per reported physical core, or a custom CPU set. Retain 25%, 50%, 75% and 100% per-worker load targets.
- Add live temperature, fan RPM, selected CPU policy clocks, reported power and measured CPU usage graphs; preserve graphs and show fan statistics in a new GTK result window. Export sensor history automatically.
- Keep sensor reads separate from the temperature watchdog. Preserve thermal cutoff and cancellation; add a verified 100°C ceiling for the exact AMD Ryzen 5 7640U and Ryzen 7 7840U models. No firmware or fan controls are changed.
- Add regression coverage for CPU affinity, topology, sensor unit conversion, unavailable data, counter deltas and CSV export. Actual GUI/hardware validation remains necessary.

## 0.6.3-alpha (development)

- Stress Test now offers Automatic CPU-specific thermal ceilings and explicit technician-verified custom cutoffs; 90°C is only the automatic fallback when no usable limit is exposed.
- Read supported CPU thermal limits, use the lowest reported ceiling, and retain a 5°C margin below CPU thermal-zone critical trips. Do not change firmware protection settings.
- Warn within 5°C of the selected cutoff; stop at the selected cutoff or loss of all supported temperature readings.
- Display average sampled hottest CPU temperature, reported policy clock speeds and exposed thermal-throttle counter changes in the live window and result log. Requested clock readings and counter availability are labelled honestly.
- Add fixture tests for thermal limit discovery, custom limits, warnings, telemetry and cutoff behavior. Actual hardware validation remains necessary.

## 0.6.2-alpha (development)

- Add live GTK CPU stress progress with current and peak sampled temperature, the 90°C stop threshold, elapsed time and cancellation.
- Offer 25%, 50%, 75% and 100% target CPU-worker loads without raising the existing thermal limit.
- Monitor CPU temperature independently of GUI updates at approximately 250 ms intervals. Preserve the duration watchdog and incomplete status for thermal stops, missing sensors, cancellation and early exits.
- Add regression tests for load selection, thermal stop paths, cancellation and GUI fallback; real-device and GTK verification remain necessary.

## 0.6.1-alpha (development)

- Memory Test displays a live GTK window during the allocated RAM test, with elapsed time, last reported Memtester stage, recent log output and an activity indicator.
- Add Cancel and window-close cancellation requests; retain the existing privileged watchdog, allocation bounds and result classification. Wait for the process to exit before showing results.
- Provide live terminal status when GTK is unavailable, and test progress parsing, bounded log reads, cancellation and fallback.

## 0.6.0-alpha (development)

- Add DriveTest, StressTest, MemoryTest, KeyboardTest, ScreenTest and AudioTest under Hardware & Diagnostics.
- Add short/extended SMART self-test control and history; distinguish a start request from a completed result.
- Bound CPU and RAM load tests, monitor CPU temperature, and retain diagnostic logs.
- Add interactive keyboard event highlighting, fullscreen colour inspection and manual stereo/microphone tests.
- Install stress-ng, memtester, PulseAudio client utilities and GTK Cairo bindings. Add hardware-test regression fixtures; physical hardware and desktop validation remain necessary.

## 0.5.2-alpha (hotfix)

- Restore the previously working native Zenity chooser arguments after a reported chooser launch failure in 0.5.1. Retain short Source, Destination and Disk image titles and terminal instructions.
- Remove requested chooser dimensions and custom confirmation labels; leave Zenity error output visible instead of silently capturing it. Treat unexpected chooser exit statuses as errors.
- Add regression tests for minimal picker arguments, cancellation and failure reporting.

## 0.5.1-alpha (development)

- Shorten recovery and transfer chooser titles to Source, Destination or Disk image, with action-specific confirmation labels.
- Request larger picker windows and print the full selection purpose before each chooser; desktop file chooser implementations may control actual size and appearance.
- No changes to imaging, cloning, sorting, copying or verification logic.

## 0.5.0-alpha (development)

- Add Clone: graphical whole-disk selection, typed destination confirmation, exclusive opens, post-authentication identity checks, source read-only protection and DDrescue mapfile retention.
- Add DataTransfer: copy into an empty directory using Rsync with live progress, no overwrite/delete and optional verification.
- Add Verify: SHA-256 comparison of regular file contents, directory entries and symbolic-link targets; report missing, extra, changed or unreadable entries.
- Add Unmount: safely detach read-only UDisks loop attachments created by the current user, without force or image deletion.
- Install rsync and add recovery-tool regression tests. Real-device cloning and loop detachment still require hands-on testing on disposable media.

## 0.4.0-alpha (development)

- Add SystemInfo, MemoryInfo, DisplayInfo and USBInfo with graphical reports and text-only output.
- Introduce a dynamically populated category menu with Back navigation; direct commands and flat Tools --list remain available.
- Change automatic update checks from 30 to 7 days; preserve 24-hour failure backoff and installation confirmation.
- Highlight reported endurance remaining and temperature at the top of Drive Health. Do not infer a percentage if unavailable.
- Install inventory dependencies and add parser and category-navigation regression tests.

## 0.3.1-alpha (development)

- Check for updates when opening Tools interactively if the last successful check was at least 30 days ago.
- Show an installation prompt only for newer versions; preserve manual update and reinstall options. Never install automatically or offer an older version.
- Automatic checks use existing Git authentication, a bounded network wait, and a 24-hour retry interval after failure. No background service or scheduled task.
- Add isolated update-check regression tests and a per-launch opt-out.

## 0.3.0-alpha (development)

- Battery Health: compact GTK 4 dashboard and terminal output for internal battery health and cycle count, with Good (75%+), OK (60–74%), Bad (below 60%) and Unknown ratings.
- Uses full-charge and design capacity in matching units; current charge is never treated as health. Missing data is explicitly marked unavailable, and no sudo is required.
- Automatically registers in the Tools menu; add synthetic threshold and power-supply fixture tests.

## 0.2.1-alpha (hotfix)

- Correct smartctl JSON option to `--json=o` so SMART queries are accepted.
- Preserve command output, stderr and exit status in the full SMART report; failed non-JSON invocations remain Unknown rather than being mistaken for SMART failures.
- Add mocked command invocation regression tests.

## 0.2.0-alpha (development)

- Drive Health: Zenity disk picker and GTK 4 SMART dashboard with Good, Caution, Bad and Unknown ratings, temperature, available metrics and raw report. Recognized SATA, NVMe and SCSI data; USB passthrough attempted where appropriate.
- Mount: select raw image and filesystem graphically; require read-only loop device and read-only mount. Print detach commands.
- ToolsUpdate: fetch the private repository's alpha channel using authenticated Git, show version and commit, and request confirmation before installation.
- ToolsRepair: reinstall the local cached payload and dependencies, preserving user configuration.
- ToolsVersion: display installed version and path. Tools menu supports friendly labels while retaining direct command names.
- Installer adds SMART, GTK and Git dependencies and caches a repair package. Existing Rescue and Sort scripts and default sorting rules are unchanged.
- Synthetic SMART classifier tests added; hardware and GUI validation remains necessary.

## 0.1.0-alpha (development)

- Rescue: graphical drive, output directory, image name and confirmation dialogs; DDrescue direct access, three retries, logical sector sizing and ownership cleanup.
- Sort: graphical folder prompts, configuration check, dry run and explicit copy confirmation. Bundled recovery categories and Windows system-directory exclusions.
- Tools: automatically discover named scripts using description headers; launch by number or directly.
- Ubuntu-first user installer with isolated Organize dependency, backup of pre-existing commands on explicit approval, and configuration preservation.
- Uninstaller and non-destructive smoke test.

Not a stable release. Physical-drive recovery and clean Ubuntu installation require hands-on validation.
