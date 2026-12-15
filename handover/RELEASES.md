# Release planning register

Updated: 2026-12-15

Public technical planning only. This register records agreed scope separately from implementation and validation. It is not a promise of release dates.

## 1.4.0 — Stable modular Toolkit

The user approved promoting v1.4.5-alpha at `b880e599962807f48af6916153beaea25a1a790d` to Stable. The release keeps its application code and adds the stable version, documentation and channel-switch regression coverage. Super Storage remains a separate development stream.

## v1.4.0-alpha — Modular Architecture

- Rename the managed installation directory exactly to Linux-ToolKit. Introduce dedicated Linux Toolkit Manager, separate from Workshop Toolkit; centralise application install, update, repair, uninstall, version/channel management, selective updates, Update All and compatible rollback.
- Modular app directories and versioned shared components; install only selected apps and their required dependencies. Preserve current installed apps by default during migration. Retain settings, profiles, logs, recovery data, shortcuts, commands, Nautilus integration and channel choices. Preserve unrelated files; safe transactional migration, interrupted update recovery and compatibility checks.
- General channels remain main (stable), beta, alpha (development). Add independently installable Super Storage streams storage-alpha and storage-beta, separate from general updates. Manager must show unavailable when no validated release exists; no fake release or implicit switching. Super Storage may remain optional even after maturity. Keep privileged services in proper system locations; never let an unprivileged writable path become a root execution dependency.
- Validate existing installs, clean selective installs, dependencies, install/remove/repair, migration, rollback, downgrade, update interruption, channel separation and desktop integration. Keep existing safety safeguards and CLI compatibility. Ubuntu 24.04+ and current supported Ubuntu versions. Publish validated alpha only; stable requires separate approval.

The alpha implements the Manager using per-app revisions, a single activation pointer and integrity-checked local packages. The approved v1.4 scope does not include Super Storage implementation.

## Super Storage 0.5.1-alpha — Storage Development

Guarded RAID5 and RAID6 creation through the RAID planner.

## Super Storage 0.5.0-alpha — Storage Development

OpenZFS layout planning and guarded creation for single disks, stripes, mirrors and RAIDZ.

## Super Storage 0.4.4-alpha — Storage Development

Dashboard-first navigation and separate workspaces for array creation, volumes, future shares and devices.

## Super Storage 0.4.3-alpha — Storage Development

Clarify unmounted filesystems and remove app-managed boot mounts during array deletion.

## Super Storage 0.4.2-alpha — Storage Development

Guarded deletion of native mdraid arrays from the mdraid tab.

## Super Storage 0.4.1-alpha — Storage Development

Use `I AGREE` in the format, create-array and replacement dialogs.

## Super Storage 0.4.0-alpha — Storage Development

Volume inventory, mount and unmount, guarded ext4 creation on mdraid, and UUID-based boot mounts.

## Super Storage 0.3.4-alpha — Storage Development

Read-only rebuild ETA, explicit drive counts and clearer filesystem usage states.

## Super Storage 0.3.3-alpha — Storage Development

Live mdraid member, usage and rebuild bars with explicit idle and unavailable states. Storage Manager’s **Update All** includes installed RAID helper and OpenZFS system packages.

## Super Storage 0.3.2-alpha — Storage Development

Prioritize mdraid management with mounted filesystem usage, rebuild progress and confirmed blank-member replacement for degraded two-drive RAID1 arrays. Group infrequent Storage Manager controls under **More**.

## Super Storage 0.3.1-alpha — Storage Development

Clarify degraded mdraid status and exercise one-member read-only RAID1 assembly using disposable disks.

## Super Storage 0.3.0-alpha — Storage Development

First OpenZFS checkpoint. Inspect imported pool health, pool-level space usage and topology. Install optional distribution tools from Storage Manager. Pool creation and import remain pending.

## Super Storage 0.2.8-alpha — Storage Development

Install and update the root-owned RAID helper from its own Storage Manager section. System package ownership and explicit authorization are preserved independently of app updates.

## Super Storage 0.2.7-alpha — Storage Development

Expose the creation action for supported layouts and explain which requirements are still preventing it from being enabled.

## Super Storage 0.2.6-alpha — Storage Development

RAID0, RAID1 and RAID10 creation with a separately installed privileged helper, typed confirmation and fresh member checks. Other planner layouts remain available for comparison.

## Super Storage 0.2.5-alpha — Storage Development

Selectable RAID layouts and per-layout preflight. UDisks can grant exclusive read-only access to drives that require authorization for signature checking.

## Super Storage 0.2.4-alpha — Storage Development

Read-only RAID1 preflight for identity, current eligibility and signatures. Disposable mirror reassembly and checksum verification extend the hosted safety checks. Array creation remains a future milestone.

## Super Storage 0.2.3-alpha — Storage Development

Fix blank capacity bars. Verify the visible segments in the hosted desktop test.

## Super Storage 0.2.2-alpha — Storage Development

Visualise usable, protection and unused capacity in a stacked bar for each read-only RAID layout estimate.

## Super Storage 0.2.1-alpha — Storage Development

Refine the read-only RAID planner with separate drive and layout lists, a selection count, aligned capacities and collapsible exclusion reasons.

## Super Storage 0.2.0-alpha — Storage Development

First mdraid planning increment, with read-only drive selection, capacity and redundancy comparisons and compact device details. Array creation, assembly and repair remain pending.

## Super Storage 0.1.2-alpha — Storage Development

The default Devices list shows only drives. Partitions and device topology remain accessible via **Show all block devices**. The future unified Manager is tracked separately.

## Future unified Linux Toolkit Manager

Replace the temporary Toolkit and Storage Managers with a single GTK management app, one desktop launcher and a dedicated suite-style logo. Give the app separate **Toolkit** and **Storage** sections. Preserve independent application releases, channel selection, and update and rollback behaviour for each stream. No release version is assigned.

## Super Storage 0.1.1-alpha — Storage Development

Read-only maintenance release for the drive-first Devices view, suite-style application icon and distinct Storage Manager launcher. See [installation and upgrade instructions](../super-storage/README.md).

## Super Storage 0.1.0-alpha — first Storage Development milestone

Read-only GTK dashboard for block devices, mountpoints, boot backing devices, assembled mdraid arrays and imported OpenZFS pools. Independent application packages and a separate Storage instance of Toolkit Manager are validated on `development/super-storage`. The general application channels use their existing release refs. See [the Storage installation instructions](../super-storage/README.md).

## Super Storage — complete scope approved 2026-12-15

See [SUPER_STORAGE.md](SUPER_STORAGE.md) for authoritative full scope: unrestricted safe custom layouts and drive-aware recommendations, interactive analyser, volume/shared folder management, SMB/NFS, storage-only users/groups, permissions and portable sharing configuration, maintenance, recovery and acceleration. Existing read-only prototype is the starting point. Milestones provisional; full implementation not complete.

## Super Storage — separate long-term stream (agreed direction)

- Free/open-source Linux storage manager for personal two-drive mirrors through large multi-pool arrays. Start with read-only discovery, mdadm RAID and OpenZFS; ext4/Btrfs/XFS on traditional arrays. Native Btrfs management later; exclude unsafe native RAID5/6 creation; LVM later.
- Replaceable independent boot drive is essential: discover and inspect existing pools read-only, import pools created elsewhere, restore mounts after fresh Ubuntu install without original app database. Use standard on-disk metadata and tools; no lock-in. Portable settings and separately secured encryption keys; verify data checksums before/after replacement, reboot and import for each supported backend.
- Basic and advanced creation, redundancy, pool expansion, drive identity and replacement, health, SMART, performance, persistent monitoring, scheduled scrubs/checks, snapshots and retention where supported, event history and alerts. Maintenance continues without GUI via appropriate system services/timers.
- Later acceleration: ZFS ARC/L2ARC, SLOG, special vdevs and spares; clearly distinguish cache vs permanent storage and failure risks; investigate bcache/LVM caching for mdadm, especially write-back safety. Preserve boot-drive portability with acceleration devices. No silent destructive operations; virtual disposable disks first, then extended hardware beta.
- Separate development and beta release streams; no dependency on general release cadence. Storage-specific dependencies and privileged helper/service isolated from ordinary suite. Uninstall must never destroy pools. Super Duplicate and ordinary feature development may proceed independently. No specific Super Storage release date or implementation version committed.

## Status definitions

- Proposed: discussed, not approved.
- Agreed: approved for a named release or explicitly agreed future milestone.
- In development: implementation underway.
- Awaiting testing: implemented, but required validation remains outstanding.
- Completed: implemented and required validation recorded.
- Deferred: moved out of the original scope; retain the decision and reason.

## 0.15.0-alpha

Code checkpoint: `3d4e73474ace7da72c8986764cf8bbc1e5ab4789`. Automated checks passed ([run 366](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48788493291), [run 365](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48788257966)).

| Agreed scope | Status | Acceptance criteria / remaining validation |
| --- | --- | --- |
| Standalone Super Sort using shared transfer engine | Awaiting testing | Verify copy and move on disposable files; preserve originals on copy and failure, unmatched files and source folders; no overwrites. |
| Editable named sorting profiles and ordered rules | Awaiting testing | Create, edit, reorder, import and export validated profiles; verify first-match behavior. |
| Read-only sort preview | Awaiting testing | No destination writes before approval; changed source or destination identity invalidates preview. |
| Monitor-aware default sizes for all three apps | Awaiting testing | Confirm normal use on physical GNOME displays without unnecessary manual expansion; assess mixed-resolution setups. |
| Compact standalone pages and persistent action controls | Awaiting testing | Confirm relevant actions remain accessible during setup, transfer and results on smaller displays. |
| Preserve original workshop Sort and 29-tool menu | Awaiting testing | Automated regression checks passed; verify installed behavior. |
| Installer, desktop registration and release documentation | Awaiting testing | Confirm ToolsUpdate detects and installs 0.15.0-alpha and applications launch normally. |

## 0.16.0-alpha — published alpha

| Scope | Status | Acceptance criteria / notes |
| --- | --- | --- |
| Optional extension subfolders in sorting profiles | Awaiting testing | Category/extension/file layout; preserve flat category layout by default; persist setting and show paths in preview. Uppercase folder naming and NO_EXTENSION implemented. |
| Built-in rule library | Awaiting testing | Import predefined rules into editable profiles without replacing existing rules; local/offline library. Search and multi-select implemented. |
| Optional Unsorted catch-all library rule | Awaiting testing | Existing first-match semantics route remaining eligible files to a configurable destination; respect exclusions. |
| Catch-all ordering safeguards | Awaiting testing | Append imported catch-all at bottom and warn when earlier catch-all shadows subsequent rules. |
| Super Sort configuration sizing | Awaiting testing | Adding a small number of sources should not unnecessarily force the entire setup page to scroll; constrain source list growth and use available space. |
| Guided utility setup versus running state | Awaiting testing | Memory Benchmark currently reports Running during CPU selection and requires cancellation before navigation. Distinguish setup from actual workload; safely dismiss pending prompts on navigation while retaining active-workload locks and destructive-operation safeguards. Review shared guided utilities. |
| Advanced command output collapse and layout | Awaiting testing | Collapsing the console should reclaim its vertical allocation and restore the original configuration layout; repeat expand/collapse without cramped selection lists. Keep primary controls accessible. |

All agreed scope implemented at `5e4d97149ee7ef8e5b584439e5adfcfc6291bd11`; all 14 automated suites passed in [run 374](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48792007269). Tested code promoted to alpha. Physical display and installed-workflow validation remain pending.

### 0.15.0-alpha hands-on feedback

Installation and standalone Super Sort copy workflow observed working. A completed run reported 21 files copied, all transferred bytes verified, six conflicts renamed, unmatched files retained, and no warnings or errors. This is limited smoke validation, not full move/profile or display testing. Layout issues remain as listed above. No raw screenshots, filenames, paths or recovery logs retained.

## 1.0.0 — stable promotion

Approved scope: promote existing 0.16.0-alpha features without further feature development. Stable version and main-branch updater compatibility, documentation and migration instructions are the only release changes. All 14 automated suites passed in [run 379](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48795631513). Validated code `e71b24fabdee1b918fa37e4c4ec9043aa62baf98` promoted to main; physical hardware coverage remains limited. .deb packaging deferred to 1.1.

## Future milestones

| Idea | Status | Notes |
| --- | --- | --- |
| Package-managed installation and updates (.deb) | Deferred | On hold until further notice; existing installer and stable updater meet current needs. No target release. |

## v1.1 — agreed development focus

Shared transfer performance improvements for Super Copy and Super Sort: configurable parallel workers, thread-safe conflict handling and aggregate progress, coordinated pause/cancel, and benchmark-driven concurrency settings. Preserve verification, no-overwrite and verified source-removal safeguards. Parallel engine implemented and hands-on Copy benchmarks recorded. Stable 1.1.0 promotion approved with four workers as the default for new settings; saved preferences retained. Final candidate passed all automated checks in run 403; published to main at 744c8e133cc98ec3eaa12663a90484567e424884. No packaging requirement.

### Release channels — agreed

Implement persistent installed-channel selection, explicit confirmed switches including downgrade, branch/version validation, separate automatic-check timers and compatibility across future published releases. Stable bootstrap and beta availability require separate validated publication. No automatic channel changes.

## v1.2 — approved development scope

Status: 1.2.0-alpha was published on the Development channel. Code checkpoint `1654ff63186928aaaefdbbea59f6922605ee7f2e` passed all Ubuntu checks in [run 414](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48920175806). Stable remains 1.1.0.

Validation includes GTK4 workflows, the Nautilus 4 menu provider, the channel selector and updater, disposable archive round trips and safety checks, and owned integration lifecycle tests. An isolated installation exercised cached repair, downgrade to the unmodified stable payload and uninstall. Stored RAR and RAR5, a multipart RAR5 fixture and encrypted ZIP were read successfully. Encrypted RAR/RAR5, physical GNOME notification delivery and real SMB/GVFS writes remain unverified. The current extraction layout uses one output folder per archive, with atomic no-replace publication.

- Native desktop notifications for Workshop Toolkit, Super Copy, Super Sort and Super Compress; independent per-app master toggle and event preferences (completion, warning, failure, attention enabled by default; cancellation off by default). Notification failure must not affect job outcome. Respect desktop notification settings.
- Per-app settings for defaults, worker count, conflict policy, verification, duplicate handling, sorting profile where applicable; independent Nautilus integration toggles for standalone Super apps. Review configuration by default; optional quick start only where safe. Keep mandatory Move confirmation and sort preview/revalidation.
- Nautilus submenus for Super Copy (Copy, Cut/Move, Paste here, Copy to, Open in app), Super Sort (Select for sorting, Sort here, Sort to, Open in app), and Super Compress (Compress, Extract here, Extract to, Open in app). Use independent Super selection clipboard, not the system clipboard. Support selected items and folder background; validate paths/identities including accessible network mounts. Avoid overwrites and unsafe silent actions.
- Super Compress: single and batch compress/extract, browse and selective extraction, archive integrity testing, named compression profiles, compression levels, configurable thread and concurrent job budgets, progress/throughput/ratio/elapsed metrics, local and network storage. Preserve original files and archives by default; verify created archives by default. Use established backends. Target ZIP, 7z, TAR, TAR.GZ, TAR.ZST, TAR.XZ, TAR.LZ4 creation/extraction; RAR/RAR5 extraction only, including multipart detection and password support subject to secure backend validation. No proprietary paid requirement; completely free to use.
- Extraction safety: reject traversal, unsafe links/special files and unsafe resource consumption; no overwriting; safe staging and cleanup; do not pass passwords in logs or expose them via process arguments if avoidable. Validate backend capabilities rather than promising universal support.
- Update installer, repair, uninstall, downgrade and release channel compatibility; preserve settings and unrelated file manager extensions. Test using disposable fixtures, including malicious archive paths, conflicts, cancellation, parallel jobs, settings persistence and notification classification. Publish alpha only when validated.
- v1.3 remains Super Recovery; Super Duplicate exploratory. Further transfer optimisation and .deb packaging deferred.

## 1.2.1-alpha — published desktop integration hotfix

Nautilus menu loading follows the host typelib selection on Ubuntu 24.04 (4.0) and Ubuntu 26.04 (4.1). The Super Compress icon uses the same frame geometry as Super Copy and Super Sort. Code checkpoint `750ea36c8053c6ba6e7912f974c4de861ee1213c` passed the full suite and the Ubuntu 26.04 provider regression in [run 419](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48923318016).

## 1.2.2-alpha — published context window update

Nautilus jobs in the three Super apps use compact review, progress and result views. Transfer details, logs, conflict decisions, cancellation, Move confirmation and Sort preview remain available. The standard workspace opens from the app launcher or Open in app. Code checkpoint `67e6fea2a590a72a0e0f4a711ba5d5aff026ebde` passed [run 425](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48924750550).

## 1.2.3-alpha — published context profile update

Exact selected-item sources, independent Context Menu Profiles and Move and Sort ship on Development. Profiles opt in to direct jobs and retain a destination picker when needed. Move confirmation and SHA-256 verification remain required. Sort checks source and destination identities around its worker scan before publishing. Code checkpoint `9516f9e6951684d2e04e32733c556e2674a00b96` passed [run 430](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48926673803).

## 1.2.4-alpha — published Files runtime update

Files jobs launch the installed build and reject outdated requests and old clipboard data. **Compress Here** targets the selected items' parent. Direct Sort and Compress use regular saved options until a context profile is enabled. Code checkpoint `2ce49b87fe85b453a32400185eb1cb3b8f2dc067` passed [run 435](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48928166047). A local session-bus test covered launching alongside an older running workspace.

## 1.2.5-alpha — published mixed-selection update

Distinct selected-item and folder-background menu IDs keep the complete mixed selection available to Copy, Sort and Compress. Code checkpoint `9312459675cf5626184f8bf1bf6fc94cc9559eff` passed [run 440](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48930363309). Native Files click-through and GTK job regressions used disposable file and folder fixtures.

## 1.2.6-alpha — published archive browser

Super Compress exposes **Browse Archive** in its header and in Files. The browser reads the member list directly and offers an in-memory preview for UTF-8 text files up to 256 KiB. The read-only actions require no destination. Code checkpoint `209dc7e9a0a90be04a7cbf3d1c6142735f03c6df` passed [run 446](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48931487143).

## 1.2.7-alpha — published Files archive viewer

Both **Browse Archive** actions open supported archives as read-only folders in GNOME Files using GVfs. Super Compress keeps its built-in browser for fallback, text previews and selective extraction. Code checkpoint `6800e1edbc7df3d55bebd94e2936afeddea3eb48` passed [run 451](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48933603026), including a real read-only GVfs mount with a ZIP filename containing spaces, punctuation and Unicode.

## 1.2.0 — stable feature release

The user approved promotion after confirming the v1.2.7-alpha archive browser in Files. Stable 1.2.0 includes Super Compress, the read-only Files archive viewer, and the finished Nautilus integration for all three Super apps. The release uses the tested v1.2.7-alpha checkpoint `67a267da7918701947405ba53acbe6d29e7bcc18` with stable version and documentation changes. See the [stable release branch checks](https://github.com/SamVgamer/linux-workshop-toolkit/actions/workflows/alpha-tests.yml?query=branch%3Adevelopment%2Fv1.2.0-stable).

## Proposed ideas for exploration

### Super Duplicate — standalone duplicate-file finder

Status: Proposed; approved for exploration only. Candidate for v1.1 or later; no implementation or release assignment agreed.

- Scan selected directories for duplicate file contents, including identical files with different names.
- Explore size-based candidate grouping followed by content hashing and final verification.
- Provide a read-only review of duplicate groups, file locations, sizes and potential reclaimable space.
- Explore explicit keep/remove selection, safe cancellation, progress reporting and protection against changed files, symlinks and accidental removal of every copy.
- No automatic deletion by default. Evaluate reversible removal or quarantine, especially on network filesystems where trash support may vary.
- Evaluate performance on large local and network file collections and possible integration with Super Copy and Super Sort without weakening existing safeguards.

Design, naming, scope and acceptance criteria require further discussion before development.


### Super Compress — standalone archive management

Status: Agreed as the next new standalone application after the current transfer-performance work; detailed implementation scope remains to be refined.

- Compress selected files and directories into one archive, or batch-compress separate archives concurrently.
- Extract individual archives or batch-extract into separate named folders or a shared destination.
- Explore archive browsing, selective extraction and integrity checks.
- Use established compression backends; evaluate ZIP, 7z, tar.gz, tar.zst, tar.xz and tar.lz4 for compatibility and parallel capability.
- Explore configurable compression levels, thread budgets and concurrent jobs, progress, throughput, compression ratios, elapsed time and safe cancellation.
- Preserve original files and archives by default. Explore verified archive creation and safe conflict policies without overwrites. Extraction must guard against path traversal, unsafe links and special files, and excessive resource consumption.
- Follow the Super application naming and shared interface conventions.

### Super Recovery — standalone recovery orchestration

Status: v1.3 alpha implements standalone recovery orchestration on `development/v1.3.0-alpha`. Super Recovery reviews an existing raw image and optional complete mapfile, supports temporary read-only UDisks recovery or PhotoRec carving, and exports verified copies or sorts. Physical-drive acquisition opens the existing Rescue workflow and the user imports the result. Named profiles capture recovery and export settings. Private jobs retain stage records, raw output and logs. Existing Toolkit backends are called through their current interfaces. Code checkpoint `8c48694125578ecf636d8434e13d94c73f921455` passed [run 462](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48937099768). Resume and encrypted-volume recovery remain future work. The physical-drive handoff uses the existing Rescue command and has yet to be exercised with real drives in this release.

- Reusable named recovery profiles define imaging, recovery method, sorting or structure-preserving copy, resource settings and retention preferences.
- Select physical source drive or existing image, destination and profile; confirm source identity and preflight checks before starting.
- Standard workflow: DDrescue image and mapfile, read-only image mount, verified copy or Super Sort output.
- Deep workflow: DDrescue image and mapfile, PhotoRec against the image, verified sorting of recovered files.
- Reuse existing engines; retain images, mapfiles, raw recovery output and logs by default. Never write to the original source or parallelize reads of a failing drive.
- Explore persistent stage checkpoints, safe resume, capacity checks, explicit handling of partial images, encryption, mount failures and disconnections. Stop for unsafe or unresolved conditions rather than blindly continuing.
- No unattended destructive operations; validate on disposable fixtures.

#### 1.3.1-alpha — Super Recovery usability update

The Settings menu labels the desktop-notification preference. Physical-drive imaging keeps Rescue’s normal drive selection, confirmation and authentication, and puts command output in Super Recovery. The standalone app owns launch and monitoring for the existing Toolkit Rescue command. Code checkpoint `489364808e8833d3f05577c9aad8ed4046f2daad` passed [run 467](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48938013348).

#### 1.3.2-alpha — imaging authentication and layout

Super Recovery explicitly passes the sudo askpass option through its private launch environment. Its destination picker labels the files it will save. The main window shows a short status and keeps the full imaging log in a separate window opened on demand. Code checkpoint `f154781bc1d56b628e6caafd07a8f830c37c3b1d` passed [run 472](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48938948856), including Ubuntu 26.04 sudo-rs authentication without a terminal.

#### 1.3.3-alpha — restore the imaging destination picker

Zenity 4 rejected the custom acceptance button option added by Super Recovery. The private launcher now keeps Zenity’s default button labels and passes through the other existing directory-picker arguments with a descriptive title. Code checkpoint `ccd815ea062bde1e882850feff9d71596a324f89` passed [run 477](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48939658145), including the visible Zenity 4.2.1 chooser on Ubuntu 26.04.

#### 1.3.4-alpha — live imaging percentage

Super Recovery reads the latest percentage rescued from ddrescue’s output and displays it beside the existing counters. The progress bar fills with the same reported value. Code checkpoint `b85c29c57ebeb0fa6c89bd85b7f7f628c5a3eab8` passed [run 482](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48940509898), including a real GNU ddrescue 1.30 run and the live GTK display regression.

#### 1.3.5-alpha — imaging handoff and output defaults

Super Recovery defaults both workflows to `~/Recovery`, places imaging above the image fields, and fills in the image and matching mapfile after successful imaging. The original Rescue command retains its existing behavior. Code checkpoint `6023bf79c5a3664e2da1cb8501027ac0d57db234` passed [run 487](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48941851531).

#### 1.3.6-alpha — partition selection and mount reuse

Multiple eligible partitions are shown in a dedicated dialog with filesystem, size and label. Super Recovery can reuse a verified read-only mount on the job's own image attachment and releases the associated partitions before detaching. Code checkpoint `21b32118bec7d5c5ab3041fb4385256fdd829c38` passed [run 493](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48947303452).

#### 1.3.7-alpha — verified export progress

Super Recovery shows the percentage complete, measured processing speed and estimated time remaining in its export panel. The metrics cover both copying and verification. Code checkpoint `2396b81642912a27380f49e8aed7e628700c285b` passed [run 498](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48948031333).

#### 1.3.8-alpha — recovery diagnostics and output grouping

Both recovery modes expose a live log, current stage and quiet-period feedback in Super Recovery. New runs and their logs are grouped under **Recovery jobs**. Existing run folders remain available at their original paths. Code checkpoint `1f4d4deae3644f0ce093671b31dcb08cec7e1b39` passed [run 503](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48949050943).

#### 1.3.9-alpha — verified export and image cleanup outcomes

Standard recovery checks UDisks after a timeout to confirm whether the image was released. When cleanup remains unresolved after a successful verified export, the app reports **Completed with warnings** and keeps the verified counts and log. Recovery and source validation failures retain **Incomplete**. Changes are confined to standalone Super Recovery.

## 1.3.0 — Stable Super Recovery release

The user approved promotion of `c032e1bb992bd75b2178ed543ed728a73a7d8fcf` from v1.3.9-alpha. Stable includes Super Recovery with the existing Rescue imaging workflow, read-only Standard recovery, Deep recovery through PhotoRec, verified exports, progress, live logs and separate reporting of cleanup warnings. The release changes the version and documentation from the approved alpha. All three hosted jobs passed in [the stable candidate’s GitHub Actions run](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/49240474975).

### Release sequence

Finish current v1.1 transfer-performance iteration, then Super Compress, then Super Recovery. Suggested feature versions v1.2 and v1.3 respectively; numbering is provisional. Super Duplicate remains an unassigned exploration item; packaging remains deferred.

### Next performance iteration

- Live worker adjustment during active transfers: deferred beyond 1.1.0 by agreement. Safely drain excess workers when reducing concurrency; preserve pause, cancel, verification and no-clobber guarantees. Do not interrupt individual file commits merely to resize the pool.
- Adaptive concurrency, filename allocation caching and SMB server-side copying: deferred beyond 1.1.0; benchmark before implementation.
- Investigate same-NAS transfers via a client, including SMB server-side copy support and safe verification; no assumption that offload is available or that full-duplex bandwidth is halved.
- Preliminary hands-on copy benchmarks (18.89 GB, 6,625 files, SHA-256 enabled, no reported errors/warnings): NVMe to NVMe elapsed seconds at 1/4/8/16/32 workers: 126/60/39/25/21 (32-worker repeat 22); sort: 118/64/49/27/23 with 4,408 renamed conflicts each. Worker counts inferred from reported test sequence; uncontrolled caching, single system, not a controlled benchmark. SMB to NVMe at 8 workers: 161 seconds. Same-NAS workload reportedly benefits from 32 workers; no measured timings supplied. Retain only aggregate technical results.

## Maintaining this register

- Record the feature, target release, status, acceptance criteria and relevant public issue/commit/test links when scope is agreed.
- Record proposed ideas separately from approved scope; do not assign a release or deadline without agreement.
- Update the status as implementation and testing progress. Record deferrals, scope changes and technical rationale without erasing previous decisions.
- At release closeout, retain the final scope here and summarize shipped changes in CHANGELOG.md. Use handover/README.md for the active checkpoint.
- Public repository: publish only project-relevant technical information. Never include private conversations or transcripts, personal or organisational details unrelated to the project, customer information, credentials, private URLs, identifying local paths, real recovery data/logs, or confidential screenshots. Use synthetic examples and sanitized technical summaries. If a detail is uncertain to be safe for publication, leave it out.
