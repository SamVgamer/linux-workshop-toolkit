# Linux Workshop Toolkit

Ubuntu-first, modular technician utilities with graphical prompts and terminal progress. Personal open-source project, MIT licensed.

**Current stable version is 1.4.0.** This Development branch contains **1.5.3-alpha**.

## Performance example — Super Copy and Super Sort

The shared parallel transfer engine introduced in **v1.1.0-alpha (Development)** can process up to 32 files concurrently. These preliminary hands-on results illustrate the effect of concurrency with SHA-256 verification enabled, without disabling no-overwrite safeguards.

![Horizontal comparison of verified Super Copy and Super Sort throughput at 1, 4, 8, 16 and 32 workers](docs/transfer-performance.svg)

| Concurrent workers | Super Copy elapsed | Super Copy MB/s | Super Sort elapsed | Super Sort MB/s |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 126s | 150 | 118s | 160 |
| 4 | 60s | 315 | 64s | 295 |
| 8 | 39s | 484 | 49s | 386 |
| 16 | 25s | 756 | 27s | 700 |
| 32 | 21s | 900 | 23s | 821 |

**Test conditions:** approximately 18.89 GB across 6,625 files, Crucial T705 source to Crucial P3 destination, Copy mode, Keep All, identical-file skipping disabled, destination SHA-256 verification enabled. Super Sort renamed 4,408 conflicts per run. All runs reported zero errors or warnings. Throughput is estimated from displayed rounded data totals and elapsed times; worker counts follow the reported testing sequence. Best 32-worker Copy result was 21 seconds (repeat: 22 seconds). An 8-worker SMB-to-NVMe Copy run completed in 161 seconds (~117 MB/s).

This is an illustrative single-system benchmark, not a controlled or independently reproduced performance guarantee. Filesystem caching, storage state, file sizes, network latency and hardware affect performance. Sort preview time is excluded. Parallel transfers are available in stable 1.1.0. Select 1–32 concurrent files; the default is four for new settings, and saved preferences are retained. Ask, Skip and identical-file skipping use one worker to preserve policy ordering.

## Installation

Install the alpha from the [Development ZIP](https://github.com/SamVgamer/linux-workshop-toolkit/archive/refs/heads/alpha.zip). Open a terminal in the extracted checkout and run one of these commands.

```bash
bash install.sh
bash install.sh --apps super-copy super-recovery
bash install.sh --manager-only
```

The first command installs the full suite, the second installs the named apps and the Manager, and the third installs the Manager by itself. The installer runs as your normal user on Ubuntu 24.04 or newer and asks for authentication when it needs system packages.

From an existing v1.3.0 installation, close Toolkit windows and finish active jobs, then use `ToolsUpdate --channel development` and confirm with `UPDATE`. The Manager activates the modular installation at `${XDG_DATA_HOME:-$HOME/.local/share}/Linux-ToolKit`. Default migration keeps all v1.3 applications. After it verifies the new launchers and rollback packages, the Manager retires the old installation directory and removes verified duplicate files. It keeps unmatched files under `Linux-ToolKit/legacy-files`. If the update started in an old Workshop window, close that window and reopen Toolkit Manager to finish migration. Settings, profiles and logs stay in their existing XDG locations. Recovery job and image folders stay wherever you saved them. After migration, close Files with `nautilus -q` and reopen it.

## Linux Toolkit Manager

Open **Linux Toolkit Manager** from your application menu or run `ToolkitManager`. Use **Open** to launch an installed app directly. The Manager refreshes the desktop shortcuts after updating. Use **Refresh app menu** to request another refresh without reinstalling. Each app can be installed, switched to a compatible channel, updated, repaired, removed or rolled back. **Update All** uses each installed app’s selected channel. The Manager checks for updates in the background when opened, at most once every 24 hours. **Check for updates** checks immediately. Repair checks the local package before restoring files. Rollback activates a previous compatible package and its channel. Installed system dependencies remain available for other applications, and removed apps’ settings and data are retained. The Manager keeps cached revisions for repair, rollback and programs that were open during an update.

Use `ToolkitManager list` to see app identifiers or `ToolkitManager --help` for available operations. Existing commands remain available. `ToolsUpdate` checks for updates and prompts before installing, `ToolsRepair` restores installed apps, and `ToolsVersion` shows installed package versions. If terminal commands are missing from your shell path, add `$HOME/.local/bin`.

### Install Super Storage

In Toolkit Manager, find **Super Storage** and select **Install**. The same action is available as `ToolkitManager install super-storage`. This installs the read-only Storage Development release and its separate Manager. Use **Manage** beside Super Storage for its updates, channel, repair and rollback. General **Update All** continues to update the general suite.

## Standalone suite applications

**Super Copy** is installed alongside Workshop Toolkit. Open it in the desktop application menu or run `SuperCopy`. The original `DataTransfer`, `Verify`, `Sort` and the workshop diagnostic and recovery commands keep their established behavior. Super Copy shares the installation, update channel, settings root and log directory.

Select multiple files and/or folders, then an existing destination. Selected folders retain their top-level names and internal structure; existing directories merge. Keep All (default) automatically chooses the next available `filename (1).ext`, `filename (2).ext`, etc. Ask provides Keep both, Keep All, Skip and Skip All for the rest of the current job. An optional SHA-256 duplicate comparison skips byte-identical name conflicts. Keep All otherwise retains identical files too. No overwrite/replace policy is offered. Directory/file structure collisions stop the job safely rather than replacing a directory. The last chosen policy, verification option, duplicate option and destination are saved when a transfer starts.

Choose Copy or Move before starting. Copy is the default on each launch. Move requires explicit confirmation and SHA-256 destination verification even if verification is disabled for Copy. It publishes and syncs each verified file before removing its original; skipped files, failed files and unmoved originals remain. Only scanned, empty, non-mounted source folders are removed after successful completion. If the destination filesystem cannot sync files or directories, or source metadata or identity checks fail, the job stops with the affected originals retained. Network shares may not support the required sync operations. Do not edit source or destination files during a move. A move is not an atomic multi-filesystem transaction, and is not intended to preserve filesystem-level metadata or archival attributes.

Progress is based on bytes transferred, with skipped bytes accounted for separately in the processed progress bar. Live figures include transfer rate, remaining time (rolling estimate that includes verification work), files processed, renamed conflicts, verified bytes and skipped files. Pause/resume is in-session only; cancel preserves published files and cleans the current temporary file. No resume across app restart.

The shared Python transfer engine scans first, refuses overlapping folder trees, nested mounts, destination symlinks and special-file writes, and checks source identity/metadata before and after copying. Symbolic links and special source files inside folders are excluded and logged. Each regular file is written to an exclusive temporary file, synced, optionally reread and SHA-256-verified (default), then atomically published with no-clobber rename or hardlink fallback. The destination filesystem must support one of those operations. Failures stop the job and preserve completed files. Directory creation is not transactional; empty directories can remain after cancellation. Normal file mode and modification time are attempted independently. Explicit unsupported-operation errors (such as SMB/GVFS rejecting Unix permissions) become logged warnings even in Move mode; other metadata errors still stop a move. Unsupported metadata does not relax checksum verification or file/directory sync requirements. Basic permissions or timestamps may be lost on such filesystems; ACLs, ownership, xattrs, symlink/hardlink relationships and sparse allocation are not preserved. Verification checks file contents through the filesystem, not independent physical-media readback. Never use it on a failing original recovery drive.

The result screen reports unsupported Unix permission changes separately from other warnings and transfer errors. A completed job with only this filesystem limitation displays Completed; affected-file counts and full warning records remain visible. Timestamp loss, other warnings, skipped move originals and excluded entries retain the warning result.

JSONL transfer logs include source/destination filenames, byte counts, SHA-256 digests when enabled, skipped/excluded entries and warnings. Settings and logs remain after uninstall. 

**Super Sort** is a separate desktop application (`SuperSort`) using the same verified Copy/Move engine. The built-in Recovery categories profile matches the original eight workshop sorting categories and excludes familiar Windows system folders. The original Workshop Toolkit Sort command and its Organize YAML are unchanged.

Select source files/folders and a separate destination, choose Copy or Move, and select a sorting profile. Customize opens a graphical ordered rule editor: match file extensions, filename globs, minimum/maximum size in decimal MB, modification date, or all files. Set a relative destination folder per rule (nested names such as `Documents/Invoices` are supported), reorder, add, update or remove rules, and save a named profile. Rules use the first match. Import/export uses validated JSON rather than arbitrary scripts; built-in rules remain immutable. Custom profiles and standalone sort settings are stored separately from the workshop configuration. Recursive scanning can be disabled. Profiles can optionally group matching files into uppercase extension subfolders (NO_EXTENSION for missing or unsuitable suffixes). The searchable offline rule library imports selected rules without replacing existing ones, includes an optional Unsorted catch-all, and warns about overlapping extensions or rules shadowed by an early catch-all. Existing profiles default to the original flat category structure.

Preview is read-only and displays totals and up to the first 200 matching files with proposed destination paths before conflict renaming. Unmatched files and excluded directories remain untouched. Starting a sort rechecks the planned files and destination identity; changed plans require a new preview. All matching files use the shared Keep All/Ask/Skip policy, progress display, verification and logs. Move removes only verified originals, never cleans up source folders. Existing files are never overwritten. Logs use `lwt-super-sort-*.jsonl`. Profiles, rules and file selection are not scheduled or monitored automatically.

The desktop applications choose initial logical-pixel sizes based on attached displays. Super Copy and Super Sort use compact setup and results, with fixed bottom action controls even when content needs scrolling on smaller screens.

### Super Magnet

Install **Super Magnet** through Toolkit Manager, selecting the Development channel, or run `ToolkitManager install super-magnet --channel development` on the Development channel. Launch it from the application menu or with `SuperMagnet`.

- Paste or drop magnet URIs into the app, or click **Add clipboard**. Turn on **Automatically add pasted or dropped links** to collect links immediately after a paste or drag-and-drop; the preference is remembered. With the toggle off, dropped links remain in the editor until you choose Add pasted links. Invalid text stays in the editor. Browser drag formats (URI lists, text, Firefox URL/title pairs and HTML anchors) are handled without opening any URLs or files. Enable **Monitor clipboard while open** to collect copied magnets automatically when the desktop permits it.
- **Copy All** and **Copy Selected** produce plain text with exactly one link per line in collection order. Paste the result into your torrent client's multiple-link input. Super Magnet does not connect to or control the client.
- Repeated BitTorrent v1 and v2 hashes are ignored; the original accepted URI is retained. Remove selected links, clear the list, or import/export a local UTF-8 text file.
- The private collection survives app restarts and uninstall. Monitoring and optional count-only desktop notifications must be enabled for each session. Closing the app stops clipboard monitoring. Ubuntu GNOME/Wayland may restrict clipboard access while unfocused or minimized; automatic clipboard collection is best-effort. Browser capture below does not use the clipboard.
- No root, torrent downloads, torrent-client API or permanent background service. Super Clipboard remains a separate future application.

**Direct browser capture (1.5.1-alpha):** Open **Browser shortcuts…** in Super Magnet, choose your Chromium-based browser and select **Prepare extension and copy folder path**. In the browser's Extensions page, turn on Developer mode, select Load unpacked, and paste the generated folder path. Pin Super Magnet's browser extension for capture status. Select **Test Super Magnet connection** in its popup to verify the native host without adding a link. If a capture fails, reopen the popup to view the last result and error. The browser's link context menu also offers **Add link to Super Magnet** without enabling mouse capture on that website; non-magnet links are ignored. In its popup choose Middle / wheel click, Mouse button 4 (Back), or Mouse button 5 (Forward), then enable mouse capture on each desired website. Hover over an actual magnet hyperlink and press the chosen button. The link goes directly to the collection, even if the desktop app is closed. Change the keyboard alternative (initially Alt+Shift+M) in the browser's extension shortcut settings. That keyboard alternative does not require a persistent site grant.

The extension only requests persistent site access when you explicitly enable mouse capture on a website. It sends the selected magnet to an allow-listed local native messaging host. It does not monitor general browsing or the clipboard. Browser-managed or hardware-specific mouse buttons may not be delivered to web pages; map such a mouse button to the extension keyboard shortcut with your mouse's own remapping software, or use the keyboard shortcut. Sandboxed browsers (Snap/Flatpak), custom profiles, restricted pages, cross-origin embedded frames and nonstandard link controls are not validated. Firefox is not supported by this build. Browser extensions are loaded locally, not published to a browser store. To disconnect, use the app's **Disconnect selected browser** button and remove the extension in the browser. Disconnect before uninstalling or rolling back below 1.5.1; saved links remain. After an app update, prepare again, reload the extension and refresh the target webpage to apply browser integration updates.


Manager 1.5.0 or newer is required to manage Super Magnet. Remove Super Magnet before downgrading Manager to a version older than 1.5.0; saved links are retained.

### Super Compress

Open **Super Compress** from the application menu or run `SuperCompress`. Create one archive from several sources, create separate archives in a batch, browse a member list, test integrity, or extract a whole archive or checked members. Extraction places each archive in a separate subfolder of the chosen destination. Files and source archives are retained. Keep All numbers conflicting output names. Skip leaves the existing output in place.

Use **Browse Archive…** in the Super Compress header or **Super Compress → Browse Archive** on a single archive in Files. Supported archives open as read-only folders in GNOME Files. Navigate the folders with the usual Files controls and eject the archive from the sidebar when finished.

Super Compress shows its built-in browser if Files or the GVfs archive backend is unavailable or cannot open the archive. Use **Archive contents** in Super Compress to preview UTF-8 text members up to 256 KiB or select entries for extraction. Both viewers browse without extracting files.

Creation and extraction support ZIP, 7z, TAR, TAR.GZ, TAR.ZST, TAR.XZ and TAR.LZ4 through libarchive. RAR and RAR5 are extraction-only and contiguous volume sets are detected by name. Decoder support varies with the system libarchive version. Encrypted ZIP has regression coverage. Encrypted or multipart RAR variants that libarchive cannot read fail without publishing a partial extraction. Passwords are passed to the worker over a private pipe and retained only in memory during the operation.

Verification is enabled by default and compares the created archive's contents with SHA-256 hashes computed while reading the originals. Archive integrity tests read all members and use the checksum validation available in the format. Extraction rejects traversal, links, special files, repeated names and path collisions. It stages files privately and publishes the archive's output directory only after the selected files have been extracted. The destination must support atomic no-replace directory rename. POSIX-mounted network storage can be used when its filesystem supports these operations. Paths, expanded size, expansion ratio, member count and per-job resources are bounded. An interrupted in-flight job is discarded at its next safe checkpoint. Completed batch outputs remain available.

Save named profiles to reuse compression format, level, verification, conflict policy and resource budgets. The thread budget is divided across concurrent jobs. XZ and Zstandard can use multiple backend threads per job. Other formats use one backend thread per job. Run integrity tests and extract into disposable directories when evaluating an unfamiliar archive.

### Super Recovery

Open **Super Recovery** or run `SuperRecovery`. Select a raw disk image and an existing output folder. If you are starting from a physical drive, **Image a physical drive…** opens the existing Rescue dialogs and shows the percentage rescued and the imaging counters in Super Recovery. In the **Choose folder for disk image and mapfile** dialog, choose the parent folder, then name the image. Select **View imaging log…** to open the optional detailed log. Open **Settings** in the header to change desktop notifications. Imaging and recovery output default to `~/Recovery`. After a successful image with a complete mapfile, the app fills in both paths so you can review the recovery. Super Recovery checks that a supplied mapfile describes a completed rescue covering the image size. Finish imaging before beginning recovery.

- **Standard** temporarily attaches the image through UDisks, verifies the loop and filesystem mount are read-only, then exports recovered files. If the image contains multiple eligible partitions, choose one by label, filesystem and size in the partition dialog. A verified read-only mount from the same image can be reused if the desktop mounts it first.
- **Deep** runs PhotoRec on the read-only image and retains the raw carved files and logs. It exports a verified copy or a verified sort based on a selected Super Sort profile. File carving generally cannot recover the original names and folder structure.

Save named profiles for recovery mode, copy or sorting rules, recursion and export workers. Each run creates a private output folder under **Recovery jobs** in the selected destination. **View recovery log…** shows the current stage and the latest PhotoRec or verified export output during the run. The job folder contains its stage record and logs when the run ends. Super Recovery reports when the active stage has stopped sending progress updates. While exporting, Super Recovery shows processing speed, percentage complete and estimated time remaining for copy and verification. The verified export needs free space in addition to the raw PhotoRec output. Use the job folder to review partial results and logs if a run stops. Super Recovery keeps images, mapfiles, raw output and logs. It starts fresh jobs and leaves stage records for inspection. If the verified export finishes and the image cannot be released, the result shows **Completed with warnings**. If the image remains attached, detach it in Disks. A failed mount can be reviewed before explicitly choosing Deep; the app does not repair or unlock a filesystem.

### Desktop settings and Nautilus

Each app has separate desktop notification settings. Completion, warnings, failures and attention are enabled by default. Cancellation is off by default. GNOME notification settings still apply.

Nautilus submenus are enabled by default in the three Super apps. Restart Files after installation to load the provider. After updating, close Files with `nautilus -q`, reopen it, and select your sources again. Right-click one of the highlighted items to use the entire selection, including mixed files and folders. Shift+F10 also opens the selected-item menu. Use the background or a selected destination folder for Paste here, Sort here, or Move and Sort here. Super Copy and Super Sort share a toolkit-only selection clipboard.

Open **Settings → Context Menu Profile** in each app and save the settings for jobs started from Files. Set transfer workers, verification and conflict handling in Copy and Sort. Sort also lets you select a rules profile and choose whether to include subfolders. In Compress, load an existing compression preset or set the format, level, resources, verification, conflict handling, batch settings and archive name directly. Compress can save beside selected items with a common parent or in a configured destination.

Files actions go straight to compact progress once the destination is known. They use the enabled context profile when available and the regular saved options until you configure one. **Compress Here** writes the archive beside the selected items and **Compress to…** opens a destination picker. Choose a folder when needed, and confirm moves before verified originals are removed. Sort uses the saved rules after checking the selection and destination. Use **Open in app** for full review, custom one-off options, or archive passwords. Expanded details and logs are available on the compact result. Local paths and supported mounted locations are accepted.

Super Compress and the Files menus are available on Stable. If you tested them on Development, select **Stable** in Workshop Toolkit or run `ToolsUpdate --channel stable`. Confirm with `UPDATE` to switch while keeping your preferences. Finish active jobs, close the other toolkit apps before updating, and restart Files after installation.

## Commands

| Command | Purpose |
| --- | --- |
| `Tools` | Unified GTK4 launcher in an interactive graphical session; terminal menu otherwise |
| `Tools --gui` | Explicitly open the graphical launcher |
| `Tools --cli` | Original interactive numbered category menu |
| `Sort` | Select source and output folders, preview and copy files into categories |
| `Rescue` | Create a disk image using GNU ddrescue |
| `Recover` | Carve files from a raw image into a fresh folder using PhotoRec |
| `DriveHealth` | Drive Health: graphical SMART status and full report |
| `BatteryHealth` | Battery Health: simple battery health, cycle count and condition rating |
| `SystemInfo` | System hardware and operating system overview |
| `MemoryInfo` | SMBIOS memory details, module speeds and device occupancy |
| `DisplayInfo` | Monitor identity and available display modes |
| `USBInfo` | Connected USB devices and negotiated link speed |
| `SensorInfo` | Live read-only hardware sensor values, min/max and CSV history |
| `DriveTest` | Start, inspect or abort short and extended SMART tests |
| `CPUStressTest` | CPU stress test with monitored temperature and time limits (`StressTest` remains an alias) |
| `GPUStressTest` | Timed continuous Vulkan rendering, GPU telemetry and logs |
| `CPUBenchmark` | Sysbench CPU throughput with selectable logical CPU set |
| `GPUBenchmark` | Vulkan or verified Mesa GLX OpenGL performance score |
| `StorageBenchmark` | Bounded sequential/random filesystem read/write benchmark using fio |
| `MemoryBenchmark` | Memory transfer bandwidth and randomized dependent-access latency |
| `MemoryTest` | Limited allocated-memory test using memtester |
| `KeyboardTest` | Interactive local keyboard event test |
| `ScreenTest` | Fullscreen solid colour inspection |
| `AudioTest` | Manual stereo-channel and microphone playback tests |
| `Mount` | Select and mount a raw image read-only |
| `Clone` | Clone one unmounted disk to another with DDrescue |
| `DataTransfer` | Copy into an empty destination with Rsync and logs |
| `Verify` | Verify file contents and directory entries with SHA-256 |
| `Unmount` | Detach user-created read-only UDisks images |
| `SuperCompress` | Create, browse, test and extract archives |
| `SuperRecovery` | Recover files from a raw image through Standard or Deep recovery |
| `ToolsUpdate` | Check the installed channel or switch channels after confirmation |
| `ToolsRepair` | Reinstall toolkit files from the local cached package |
| `ToolsVersion` | Show version and installation directory |
| `Tools --version` | Show toolkit version |
| `Tools --list` | Print tool descriptions without opening the menu |

The menu groups the 29 primary utilities into Hardware & Diagnostics (7), Hardware Testing (5), Stress Testing (2), Benchmarks (4), Data Recovery & File Management (8), and Toolkit Management (3). The compatibility alias `StressTest` is installed but not duplicated in the menu.

Graphical prompts use Zenity on desktop sessions; headless sessions use terminal prompts. File and directory choosers use short role-first titles and native confirmation buttons, with full selection instructions in the terminal. Live command output remains visible in the terminal.

### Unified application

Open **Linux Workshop Toolkit** from the desktop application menu, or type `Tools` in a graphical terminal. The overview shows system information, six category cards and utilities actually opened in the current session. A persistent sidebar and global search share the CLI command catalogue. Cards adapt to available space and use theme-safe icon fallbacks.

All 29 utilities are accessible through the integrated desktop application. Eleven use directly hosted native pages (SystemInfo, MemoryInfo, DisplayInfo, USBInfo, BatteryHealth, SensorInfo, CPUStressTest, CPUBenchmark, KeyboardTest, ScreenTest and ToolsVersion). The other 18 use isolated workers with inline guided selections, confirmations, progress and retained results. The privileged full MemoryInfo report also uses a guided worker; its result is no longer a separate GTK window. Keyboard events are scoped to its focused page. ScreenTest opens only the intentionally fullscreen inspection canvas, and Vulkan rendering still uses its renderer window.

Existing tool engines retain control of their safety checks and filesystem operations. A private per-command Unix socket and restricted Zenity-compatible shim route only the toolkit's supported prompt forms to the GTK shell; there is no network listener or automatic confirmation. The user's shell PATH and standalone commands are unchanged. Native file chooser dialogs, actual graphics renderer windows and system authentication dialogs remain separate where appropriate. The main app runs as the normal user. Guided workers use a private sudo wrapper with the standard sudo askpass mechanism for graphical administrator authentication; noninteractive sudo calls retain their original behaviour. The password is read directly by sudo from a native password dialog and is not stored or sent over the toolkit UI channel. No sudoers or system credential-cache settings are modified. Authentication may be requested again for a different tool or when the normal sudo cache expires. The embedded PTY remains available under Advanced: command output, collapsed by default for guided tools. Choice lists share the page scroller, with fixed Continue/Cancel controls outside it. Installer update/repair confirmations still require the exact UPDATE/REPAIR tokens. The original Clone ERASE confirmation and all device checks remain mandatory.

Informational results are acknowledged by the UI and retained after the worker exits. Pending guided setup prompts permit navigation by safely rejecting the prompt and waiting for the worker to exit before switching. Active operations lock navigation; Cancel rejects a pending prompt, requests cancellation through the monitored workload channel, or sends Ctrl+C to the PTY for console commands. Closing the window during a pending setup prompt rejects the prompt and closes after the command exits. For an active workload, the close confirmation offers safe cancellation followed by exit; information reads and ongoing update/repair installation instead finish before closing. A non-responsive worker must still exit before the app can close; no forced process termination is used. Benchmark metrics use responsive cards and charts use up to two columns, with extra scrollbar clearance and compact path/Browse controls. The GUI waits for the command to exit before enabling navigation; it does not force-kill privileged recovery operations. When the GUI channel disappears, monitored workloads request cancellation and wait for existing cleanup. The result report and console remain inspectable after the operation.

`Tools --cli` retains the original numbered menu. `Tools --gui` opens the launcher even when started from a desktop shortcut. Headless sessions and piped input keep the terminal menu by default. `Tools --list`, `Tools --version`, all individual commands and `StressTest` remain compatible. `--no-update-check` may be combined with `--gui` or `--cli`. The Workshop footer opens Toolkit Manager, where update checks and installation are handled. Restart the launcher after an update changes its version. Open logs opens the toolkit state log folder in the default file manager.

The user installer registers the application and icon in the per-user desktop menu, preserving unrelated entries. The installer is a per-user installation, not a `.deb` package; package-managed installation and updates are on hold indefinitely. Automated regression checks do not replace physical hardware and desktop validation.

### Sort

The bundled rules copy recognised file types into Documents, Spreadsheets, Presentations, Pictures, Videos, Audio, Archives and Email. They skip common Windows system directories and rename new copies on filename conflicts rather than overwriting. Unmatched files are not copied. Originals are retained.

Choose separate, non-overlapping source and output folders. Sort runs configuration validation and a simulation before asking permission to copy. Review its output, especially any errors or skipped files.

Default configuration: `${XDG_CONFIG_HOME:-$HOME/.config}/linux-workshop-toolkit/organize.yaml`. You may edit this file with Nano; modified rules can change the behaviour of Sort, so keep recovery rules copy-only. The toolkit does not overwrite your original standalone Organize configuration.

### Rescue

Use a spare test drive during validation. Select an unmounted whole disk, choose an output directory and image name, and confirm the operation. The source is set read-only; ddrescue uses direct access, detected logical sector size, three retries and a mapfile. The recovery image and mapfile are returned to your user ownership on normal exit or handled interruption. A forced kill or power loss can still require manual ownership correction.

Do not disconnect the source or mount the image while imaging. A read-only loop-setup command is printed after completion. Review the mapfile before relying on recovered data. The source remains read-only until disconnected or explicitly changed.

### Drive Health

Choose a physical disk. The terminal requests sudo to run read-only SMART queries; a GTK window displays the result. Good (blue) means no concerning indicators were detected, Caution (yellow) indicates degradation or historical errors, Bad (red) indicates critical warnings or threshold failures, and Unknown (grey) means diagnostics are insufficient. No rating guarantees future reliability. NVMe endurance is estimated from the drive's reported percentage used. Vendor-specific ATA endurance values remain in the full SMART report rather than being guessed. SAS and USB adapter coverage depends on SMART passthrough and the information returned by smartctl.

### Battery Health

Reads internal battery data directly from Linux power-supply information without sudo. Battery health is the reported full-charge capacity divided by design capacity, expressed as a whole percentage rounded down and capped at 100%. It is not the current charge level. The dashboard shows health, cycle count and a colour-coded workshop condition: Good (75% and above), OK (60–74%), Bad (below 60%) or Unknown when capacity information is unavailable. A missing cycle count is shown as Unavailable, not zero. Multiple internal batteries are shown separately; peripheral batteries and absent batteries are excluded when identifiable. Use `BatteryHealth --text` for terminal-only output. Results depend on what the battery firmware exposes to Linux.

### Hardware information

`SystemInfo` shows system and motherboard identity, BIOS, processor, PCI graphics, OS-visible memory and physical storage.
`MemoryInfo` reads SMBIOS memory arrays and devices (sudo may be needed). It reports rated and configured speeds, module identification and reported occupancy. Firmware may omit or misreport fields, and empty SMBIOS devices do not prove that a physical upgradeable slot exists.
`DisplayInfo` reads monitor identity and current, preferred and available modes from GNOME's Mutter DisplayConfig session API. Outside supported GNOME sessions it falls back to kernel DRM connector information and validated EDID identity/detailed timings; those timings are only a partial list, and current refresh rate is not inferred.
`USBInfo` reads USB device descriptors and negotiated link speed from sysfs. Link speed is not measured file-transfer throughput. The USB descriptor version is reported separately.
All four have GTK dashboards, terminal output, and a `--text` option for terminal-only use. Missing data is labelled unavailable.

### Sensor Info

`SensorInfo` shows kernel hwmon and thermal-zone temperatures, fan RPM, voltages, current, power and frequency readings where exposed, plus actual total CPU utilization. It uses read-only sysfs and `/proc/stat`; accessible top-level RAPL package energy counters provide interval-average package power. Each reading retains its source label and unit; disabled, faulted or unavailable readings are not reported as zero. A GTK table updates approximately every second and retains the latest 1,800 samples (about 30 minutes). Export CSV history writes a private, timestamp-relative log to the toolkit state directory; `SensorInfo --text` prints a snapshot. No sudo or sensor-control operations. Sensor and motherboard scaling/labels depend on the kernel driver; voltage readings are not necessarily calibrated rail measurements. Power readings from amdgpu (including PPT) are kept under the reporting device's name, not assumed to be CPU-only power.

### Mount

Select a raw disk image (for example, a Rescue .img), then choose a detected filesystem. The toolkit attaches a read-only loop device and requests a read-only filesystem mount. It refuses unsupported/encrypted filesystems and will not make an image writable to repair it. Eject the volume in Files or use the detach commands printed in the terminal when done.

### Clone

**Destructive operation: use disposable test drives during validation.** Select an unmounted whole source disk and a distinct, unmounted writable destination of at least the same byte capacity and matching logical sector size. Check the displayed device paths, sizes, models and serial numbers, then type `ERASE /dev/<destination>` exactly. The privileged worker rechecks disk identity and geometry after authentication, requires exclusive device opens, locks the source read-only, and runs GNU DDrescue with direct input access and three retries. A fresh private directory in `/var/tmp/lwt-clone-*` retains the mapfile and selected device identities; it is returned to the invoking user after the worker exits normally or handles interruption. A forced kill can leave root-owned records.

All previous destination data must be treated as lost. A larger destination is not resized or cleared beyond the source-sized region; unreadable source sectors may retain previous destination bytes. No partition repair, filesystem resizing, automatic resume, or byte-for-byte destination readback is performed. A complete mapfile indicates DDrescue copied the full source domain, not that the destination has been independently verified. Never unplug disks while cloning. The source remains read-only until disconnected or explicitly changed. Physical-device cloning has not yet been validated; do not use important disks for the first test.

### Data Transfer and Verify

DataTransfer selects two separate existing directories, requires the destination to be empty, and copies using Rsync without delete or overwrite options. It preserves directory structure, file modification times, and safe symbolic links where supported. It skips unsafe symbolic links and special files; it does not preserve all permissions, ownership, ACLs, extended attributes, or hard-link topology. Nested mountpoints and overlapping directory trees are refused. Keep both trees stationary during the operation. A failed or interrupted copy may leave files in the destination; use a fresh empty destination for another run.

Verify compares regular files by SHA-256 (and size), symbolic links by their target text, and directory entry paths/types. Missing, extra, different, unreadable, special, or changed entries prevent a successful result. It does not compare ACLs, permissions or all filesystem metadata and is not a disk-image verifier. DataTransfer offers Verify after copying. Reports are stored under the toolkit state directory's `logs` folder, or a temporary location outside the selected trees. No sudo is required for these tools.

### Unmount

Select a read-only loop attachment created by your own user through UDisks. It unmounts detected filesystem volumes, then detaches the loop; no forced unmount or backing-file deletion is attempted. System loops, root-created attachments, writable loops and mapped descendants are excluded or refused. Close open files first. A busy volume may require a retry after closing programs.

### Hardware testing

These tools are intended for workshop checks, not certification. Save work before load tests and use known-safe test hardware during validation.

- **DriveTest:** select a physical disk, start a short or extended firmware SMART self-test, inspect current status/history, or request an abort. Sudo is required. Keep the device powered and connected; firmware tests may continue after closing the tool. Return to Status for the actual result. Do not stress a failing recovery drive before making an image. SMART passthrough and device firmware support vary. No force or captive test mode is used.
- **CPUStressTest** (also `StressTest`): CPU-only stress-ng test for 1, 5 or 10 minutes, at a selectable target CPU-worker load of 25%, 50%, 75% or 100%. Choose all available logical CPUs (up to 256), one specific logical CPU, one thread per reported physical core, or a custom set of logical CPU IDs/ranges (e.g. `0,2,4-7`). The workload is pinned to the chosen CPU set using taskset, with one worker per selected logical CPU; multiple workers may migrate within that set. CPU load is a target per worker, not a system-wide utilization guarantee. The live GTK dashboard shows temperature, selected-policy clock, measured system and selected-CPU activity, fan RPM and reported power histories, plus current/peak temperature, thermal warnings and progress. The completed result window retains the graphs and per-fan mean/peak readings. The graph displays up to four channels per group; the automatic CSV history retains all collected channels. Optional sensor sampling runs separately from the thermal watchdog, roughly once per second. Missing data remains unavailable. The temperature watchdog runs independently of GUI rendering and samples approximately four times per second. A result log is retained. Requires a supported CPU temperature sensor. Select Automatic for the lowest supported reported CPU-specific limit (Intel coretemp TjMax, AMD k10temp hardware thermal-control threshold, or a CPU thermal zone's critical trip minus 5°C), capped at 110°C. For the exact AMD Ryzen 5 7640U and Ryzen 7 7840U models, use AMD's published 100°C maximum as the rated reference and an upper bound for the automatic cutoff (see AMD product specifications linked in source). If no usable limit or verified model entry is available, Automatic falls back to 90°C. Custom separates the software stop threshold from the rated reference and permits 50–110°C, subject to a lower reported CPU thermal-zone critical trip minus 5°C. Selecting a cutoff above the known thermal reference requires explicit confirmation and does not establish that operation above the rating is safe. Do not intentionally run outside the manufacturer-rated operating range. No firmware limits are changed. The test refuses to start at or above the selected cutoff, warns within 5°C of the lower of the reference and cutoff, warns when the reference is reached, and stops at the cutoff or if all supported sensors disappear. Completed computational tests that reach the thermal reference are labelled PASS — THERMAL WARNING, not a cooling pass. Thermal cutoffs are labelled INCOMPLETE — THERMAL CUTOFF. Reported thresholds may not cover every sensor and are not a safety guarantee. Reports include the average of sampled hottest CPU readings, mean reported cpufreq policy clocks (which may be requested rather than effective frequencies), and increases in exposed thermal-throttle counters; unavailable readings are identified as such. No increase in exposed counters does not establish that throttling never occurred. Cancel, close the progress window or press Ctrl+C to request termination. Save work and maintain cooling. Thermal stops are incomplete tests, not automatic CPU failures; a pass does not certify stability.
- **MemoryTest:** choose 128 MiB to 4 GiB, subject to available RAM. Retains at least 1 GiB and never requests more than half of available memory. One memtester pass, with sudo to lock pages, a 20-minute watchdog, live GTK activity window and a report. The window shows elapsed time, the last reported test stage and recent log output; the activity indicator is not a measured completion percentage. The command checks for successful allocation and locking; interrupted or unconfirmed tests are incomplete. Cancel or Ctrl+C requests termination through sudo, and the monitor remains active until the process exits. Terminal-only status is used if the GUI is unavailable. This cannot test every physical RAM address; use a bootable memory test for more complete coverage.
- **KeyboardTest:** a GTK reference keyboard highlights pressed and released physical key events delivered to its focused window. Includes optional ISO and numeric keypad keys. No global key capture, storage or automatic full-keyboard pass. Fn and desktop-reserved combinations may be invisible. Hardware keycodes follow common Linux X11/Wayland conventions; layouts may vary.
- **ScreenTest:** choose a monitor and cycle white, black, red, green, blue and grey fullscreen. Click or Space/Right advances; Left goes back; Escape/right-click closes fullscreen. Visual inspection only, no automatic grading.
- **AudioTest:** plays low-amplitude stereo tones through the default PulseAudio-compatible output. With explicit confirmation, records five seconds from the default microphone and offers playback. Recordings remain local and temporary. Results are entered manually. Requires a working PulseAudio or PipeWire-Pulse session; set input/output and comfortable volume in system settings.

CPU, memory and SMART reports are retained in the toolkit logs directory. CPU stress tests also save a CSV of sensor history, with the path in the result. No hardware tests are run automatically by installation or CI.

### GPU stress testing and benchmarks

Use a normal graphical desktop session with existing working graphics drivers. Graphics tools discover hardware Vulkan devices and require a unique match to their PCI vendor/device identity. Vulkan rendering uses vkmark 2025.01 or newer and selects the pipeline cache UUID returned by vkmark's own device list (not the Vulkan physical-device UUID). The renderer's reported UUID, vendor/device ID and name must match before results are accepted. Software rendering and ambiguous identical devices/duplicate ICD UUIDs are excluded. The installer does not configure proprietary graphics drivers. OpenGL mode additionally requires X11/XWayland and verified accelerated Mesa GLX identification; it is not supported on every GPU. Do not compare scores across different APIs, backend versions, resolution, window-system/present modes or materially different settings. Windowed Vulkan results may be affected by the compositor and refresh rate.

- **GPUStressTest:** runs the vkmark scene suite continuously for 1, 5 or 10 minutes at the selected 720p, 1080p, 1440p or 2160p window size. Resolution changes the rendering workload, not an exact GPU utilization percentage. Live GTK graphs show selected-device GPU temperatures, utilization, frequencies, reported power, VRAM and fan speed/duty where the driver exposes them. Device temperature monitoring is required. Automatic software cutoffs are conservative (85°C for edge/other temperatures, 100°C for junction/hotspot/memory), bounded by exposed critical/emergency limits. Custom accepts a verified 50–110°C cutoff, still bounded by those limits. These defaults are not universal manufacturer ratings. Graphics tests now require readable CPU and selected-GPU temperature sensors. CPU and GPU software cutoffs are configured independently. The CPU automatic/reference/custom policy is the same as CPUStressTest, including warnings and critical-trip margins. Custom cutoffs are not safe operating ratings. Both thresholds and the CPU reference are displayed, with CPU temperature and total CPU utilisation graphs alongside the GPU graphs. Exact triggering sensor, observed temperature and software limit are reported for thermal stops. A CPU reference excursion during a completed workload produces a thermal warning. The final watchdog sample is retained even between normal history ticks. The workload is cancelled on sensor loss, cutoff, user cancellation or detected fatal rendering error; no overclock, power or cooling controls are changed. Inspect the renderer visually. Completing a workload without reported render errors does not prove full GPU/VRAM stability or rule out artifacts.
- **GPUBenchmark:** runs one normal vkmark Vulkan suite (windowed, mailbox requested) or glmark2 OpenGL suite (GLX offscreen), with a 10-minute watchdog, identical selected-GPU thermal monitoring and a reported native score. Scores are withheld if renderer identity, completed rendering or successful completion cannot be confirmed. A score is backend-specific, not a universal graphics rating.
- **CPUBenchmark:** runs a 30-second Sysbench CPU test with a prime limit of 20000, at full load on the selected logical CPU set. Supports single logical CPU, all logical CPUs, physical-core representatives or custom set. Uses the CPU stress monitor, thermal reference, configurable cutoff and cancellation. Reports completed events per second, selected CPU count, hardware identity, backend version and sensor history. Compare matching settings; a benchmark score is not a stability certification.

The CPU and GPU result windows put the benchmark score and essential test details above the graphs; the full report, settings and log paths are expandable below. GPU graphs only display groups with actual readings, and other reported fans (including shared system cooling on laptops) are identified separately from selected-GPU fans. Missing readings are not treated as zero. CSV history and full logs are saved locally. Failed graphics runs show the actual renderer diagnostic before the graphs. Readings depend on the kernel and graphics driver. AMD hwmon and accessible NVIDIA SMI sensors are supported where available; some Intel and other GPUs lack temperature or activity readings. Driver error reporting is limited to renderer output, not all kernel events. GPU rendering and GUI paths require real hardware validation, even when the synthetic regression tests pass. No GPU tests run automatically.

### Storage benchmarking

`StorageBenchmark` measures a selected writable folder on a mounted local block-backed filesystem, not raw sectors. Choose Quick (1 GiB), Standard (4 GiB), or Extended (32 GiB). The tool displays the resolved filesystem, backing devices, model, transport and associated PCIe/USB link rates when reported. Ambiguous filesystem/device mappings, virtual images, network shares, RAM disks and read-only mounts are excluded. Some Btrfs/FUSE mounts and filesystems without direct I/O support are not supported in this release; FAT32 is limited to Quick. No root privileges or raw block-device I/O.

Confirm the test size and write budget. A uniquely named private directory contains an exclusively created temporary file. The tool verifies mount, directory and file identity before each workload and periodically while running, reserves at least 1 GiB of free space, and deletes only its own file and empty scratch directory after normal completion, cancellation or handled failure. Never benchmark a failing recovery drive or unbacked irreplaceable data. Abrupt power loss or forced termination can leave a scratch directory; remove only the identified temporary test data after confirming no benchmark is running. A cleanup error is reported rather than recursively deleting anything.

The eight fio workloads use direct I/O, libaio, one job and sequential 1 MiB or random 4 KiB I/O at queue depths 1 and 32. Sequential writes and reads cover the full file; random workloads stop after 15 seconds or at most one file-size of I/O, whichever comes first. The first sequential write initializes the file before any read. Four write workloads are each bounded to one file-size, so requested fio writes are at most 4/16/128 GiB, respectively, plus filesystem overhead and device write amplification. The extended sequential pass may expose cache exhaustion, but does not guarantee it. Writes request an end fsync; reported speed does not necessarily include flush time. Results depend on filesystem, hardware caches, encryption and concurrent activity, and are not directly comparable to raw-disk or different benchmark presets.

The live GTK table and result window show decimal MB/s, IOPS, mean total I/O latency and P99 completion latency for each workload/direction. Live graphs derive interval measurements from fio cumulative JSON reports; unsupported temperature sensors are marked unavailable. Where safely mapped NVMe/drivetemp sensors are accessible without sudo, the benchmark uses a conservative 75°C software ceiling or a lower reported critical threshold minus 5°C. This is not a manufacturer rating. Previously readable sensor loss stops the workload. Each phase has a 30-minute watchdog. Cancel or Ctrl+C requests termination and cleanup. The log includes fio's final JSON statistics and a summary; the CSV retains up to the latest 1,800 samples (roughly 30 minutes at one-second intervals). Partial/failed runs are not reported as completed. Use `StorageBenchmark --text` for terminal progress/results (desktop selection prompts remain available).

### Recover files from an image

`Recover` prompts for a finished raw disk image and an existing writable output directory. Confirm once to scan the entire image with PhotoRec's whole-disk signature carving, default enabled file formats and corruption checks. No original-drive selector, sudo, mounting, or partition repair. It opens the source as a read-only regular-file descriptor and verifies its size and identity during the scan. PhotoRec receives the descriptor path, not a shell-expanded filename. A new private `Recovered-*` folder contains `recup_dir.*` subfolders, PhotoRec logs and the terminal transcript. The output may be on the same filesystem as an image file, but never on the physical drive from which the image was acquired. A free-space warning appears if the image is larger than the available space; a 512 MiB output reserve is checked periodically. This is not a guarantee against filling a disk during a burst of writes. Cancel retains partial files; incomplete sessions are not reported as successful. Review the recovered files, then use Sort on the recovery folder if desired. Never execute unknown carved files.

Whole-image carving deliberately ignores partition boundaries; partition-specific PhotoRec recovery may do better with some filesystems. Original filenames and directory structure are generally not preserved. Fragmented, encrypted, overwritten and trimmed data may not recover. Known compressed/virtual image containers and special files are rejected; this is for raw ddrescue images, not arbitrary disk formats. The progress window shows elapsed time and recognizable PhotoRec pass/sector information, not a fabricated completion percentage. The original image must remain unchanged throughout.

### Memory benchmarking

`MemoryBenchmark` uses selectable CPU affinity and 64 MiB per worker, with 1–32 threads. Two 10-second sequential Sysbench memory phases measure read/write transfer throughput in MiB/s, not a universal peak DRAM bandwidth. A small bundled C helper is compiled in a temporary directory by the installed GCC compiler and measures single-thread randomized dependent loads through a 128 MiB working set with 64-byte spacing. The result in ns includes cache and TLB effects, not pure DRAM timings. Compare matching working sets, thread count, CPU, compiler and backend versions. Memory allocation limits, available-memory reserve, CPU sensor requirement, automatic/custom CPU cutoff, cancellation, stage watchdog, live graphs and CSV/log output are included. No root, no persistent binary, and no RAM integrity claim; use MemoryTest for that purpose.

### Updates and repair

Use **Linux Toolkit Manager** for update checks, channel changes, selective repair and rollback. Workshop Toolkit opens the Manager from its footer. `ToolsUpdate --channel stable` switches compatible general applications to Stable and keeps the Manager available to administer them. On Stable 1.3, compatible application packages can be selected individually inside the Manager. Finish active jobs before changing versions and reopen applications afterward.

## Testing

After installation, from the extracted repository run:

```bash
bash tests/smoke.sh
```

This tests Bash syntax, tool discovery, synthetic SMART and battery health classification, hardware parser fixtures, update timing, category navigation, recovery-tool safeguards, local file migration, hardware-test logic, and the bundled Sort rules with temporary sample files. It does not touch physical drives. Separately test Rescue on a spare drive and verify output ownership, image mounting and cancellation. A clean Ubuntu VM installation and full recovery test are still required before release.

## Adding a tool

Place a Bash script with an uppercase command name in `tools/`. Include a `# Description: ...` header and optionally a `# Menu: ...` friendly label and `# Category: ...` category. Existing tools are grouped under Hardware & Diagnostics, Data Recovery & File Management, and Toolkit Management; new categories are discovered automatically. The menu discovers it automatically; reinstall to create its direct command link.

## Uninstall

Use the **Remove** button in Linux Toolkit Manager or run `ToolkitManager remove APP`. Use `ToolkitManager uninstall-all` to deactivate the whole suite and remove its registered commands and desktop entries. The Manager asks for confirmation. User data, cached packages and installed system dependencies are retained.

## Release channels

Stable (`main`), Beta (`beta`) and Development (`alpha`) are supported for general applications. A channel is usable when it has an available compatible release. Super Storage will use Storage Development (`storage-alpha`) and Storage Beta (`storage-beta`). Both are currently unavailable. The Manager keeps release selections per app, so a Storage channel change will leave the other apps on their selected versions.

