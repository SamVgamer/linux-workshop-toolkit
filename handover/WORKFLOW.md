# Development workflow and standing decisions

## Project identity
Independent Linux Workshop Toolkit project, MIT licensed, Ubuntu-first (24.04+). Public repository: SamVgamer/linux-workshop-toolkit. Keep private information, customer data, local paths containing personal identifiers, secrets and real recovery logs out of the public repository.

## Branches and release workflow
- main: preserve stable/default branch; do not promote alpha work without agreement.
- development/vX.Y.Z-alpha: version-specific development branch; preserve previous checkpoints.
- Channels: main = Stable (numeric X.Y.Z), beta = Beta (X.Y.Z-beta), alpha = Development (X.Y.Z-alpha). All published channels must retain the same selector/updater contract; never publish a build without channel regression tests. The installed VERSION suffix determines the active channel, so declined/failed switches leave it unchanged. Fresh ordinary installs use main. Explicit channel switches may downgrade only after UPDATE confirmation; automatic checks never switch channels.
- Approval of a release scope authorizes implementation, regression testing, in-scope fixes, promotion of validated alpha code and handover closeout without intermediate approval requests. Stop only for material unresolved scope, safety issues or unavailable validation.
- Start from the latest verified alpha code and inspect current branch heads before editing. Keep changes scoped; preserve prior behavior unless explicitly approved.
- Maintain VERSION, README.md, CHANGELOG.md and regression tests together for software releases. Documentation-only changes do not need a version bump.
- Review diffs and run syntax/unit/integration tests. Check GitHub Actions on the exact release commit. Only promote tested release code to the appropriate release branch; do not claim tests passed before results exist.
- Report exact commit/branch, changed files, tests, known limitations and installation instructions. Distinguish automated tests from physical device tests.
- ToolsUpdate checks the installed channel by default; --channel stable|beta|development requests an explicit switch. The launcher selector passes the same argument. Validate the target version suffix against the branch; keep channel-specific timers and require UPDATE confirmation. Never promote prerelease code to main. Close other toolkit applications before installing. ToolsUpdate runs install.sh as normal user. Automatic checks use the weekly successful-check interval and daily failed-attempt retry interval. ToolsVersion verifies installed version. Restart running GUI after updating.
- Keep handover/README.md current on the active release branch; use this folder for durable decisions and next steps rather than relying on chat memory. Do not store runtime configuration or distribute handover files as application components.

## Modular architecture and independent streams (v1.4 approved)

- Application revisions are self-contained, including matching shared modules. A private activation pointer selects a complete application set. Keep cached revisions for repair, rollback and running processes. Preserve XDG configuration and state locations for compatibility.
- Release payloads are fetched as an ordinary user from fixed GitHub branches and must match the stream and format. The installed Manager supplies package recipes. Only the system package manager is elevated; remote installers are not executed by the modular updater.
- Linux Toolkit Manager becomes central application management; Workshop Toolkit remains diagnostics/recovery/maintenance. Managed root name exactly Linux-ToolKit. Keep app-specific files isolated and shared dependencies version-compatible; migrate safely from actual legacy root, not arbitrary similarly named checkout directories.
- Retain general main/alpha/beta channel contract for legacy installs and migration. Introduce independent storage-alpha/storage-beta streams with explicit selection, independent installed versions, compatibility validation and no implicit switching. Unpublished streams are unavailable. General updates must not overwrite independently installed Storage code or settings.
- Selective installation, update, repair, uninstall and rollback must preserve user data and unrelated registrations. Protect privileged service/helper trust boundaries; never execute root code from a user-writable installation directory. Test interrupted migration, downgrade and channel independence.
- Super Storage development is separate and requires extended safety validation; no pool creation/destruction during discovery or uninstall. Standard backend metadata and fresh-boot import are foundational. See RELEASES.md.

## Super Storage specific workflow

- Read [SUPER_STORAGE.md](SUPER_STORAGE.md) before changes on development/super-storage. No artificial limits or lock-in; safe custom layouts and standard metadata. Storage-specific alpha/beta streams remain isolated. Preserve root trust boundary, read-only discovery, explicit destructive confirmation, boot-drive protection and data-preserving uninstall. Validate actual access permissions and fresh-OS imports with disposable isolated fixtures. Record tested vs pending milestones; no live-data tests. Publish validated Storage alpha only; beta/stable require separate approval.

## Architecture and compatibility

- Standalone data-management applications follow the agreed naming convention **Super <function>**. Preserve independent launch, consistent GTK4 interface, shared installer and release channels, configurable resources where appropriate, and data integrity before performance. Workshop Toolkit remains the diagnostic, recovery and maintenance utility collection.
- Desktop apps: Linux Workshop Toolkit (Tools), Super Copy (SuperCopy), Super Sort (SuperSort), Super Compress (SuperCompress).
- GTK4 native UI with embedded guided workers; preserve CLI, individual commands, 29-tool menu and StressTest compatibility alias.
- Super Copy and Super Sort share support/super_transfer.py; Super Sort uses support/sort_rules.py and support/super_sort.py and shares the standalone UI in support/super_copy.py.
- Keep workshop Sort and bundled Organize rules separate from standalone configurable sorting profiles.
- Keep setup compact, monitor-aware initial sizing, and primary actions pinned outside scrollable content. Avoid requiring manual window expansion for normal use. Preserve native authentication and file choosers where appropriate.
- Installer is per-user; preserve settings and existing commands, require explicit approval for replacement, use sudo only for required system operations. No credential storage or sudoers changes.

## Shared desktop integration rules

- All apps have independent notification settings; applicable Super apps have independent Nautilus menu toggles and configurable context defaults. Native notifications are best-effort and must never change operation outcomes.
- Context-menu entry points use exact selected-item URIs and treat the background as a destination. Preserve normal clipboard behavior and validate source and destination identity. Explicit job actions use the enabled context profile or regular saved options. Validate the menu protocol and installed release before accepting the request. Sort scans and checks the selected roots and destination before publishing. Normal workspace reviews and mandatory Move confirmation remain in place.
- Future Super apps inherit shared desktop integration. Installer, repair, uninstall and channel downgrade must safely manage only owned integration files and preserve user settings.
- Archive features must preserve originals by default, verify outputs, guard extraction against traversal, unsafe links/special files, resource abuse and overwrites; do not expose passwords or private file data.
- Approved v1.2 scope authorizes full implementation and validated alpha publication without additional intermediate permission. Stable promotion requires separate agreement.

## File and recovery safety
- Keep Super Recovery orchestration and its preflight in the standalone app. Call existing Toolkit functions through their current interfaces. Changes to existing Toolkit commands or backends require separate scope approval.
- Recovery work: use an image or disposable test data, not failing original media for sorting or file transfers. ddrescue, read-only mounting and existing destructive-operation confirmations must remain intact.
- Copy defaults to retaining originals. Never overwrite existing destination files; number conflicts or skip according to selected policy. SHA-256 verification default on copy; mandatory on move.
- Remove originals only after verified publication and required syncs, with identity checks. Preserve failed/skipped sources. Super Sort never removes source folders.
- Unsupported Unix metadata operations may be warnings; do not weaken checksum, no-clobber, sync or deletion protections. Other metadata failures and timestamp loss remain visible as appropriate.
- Profiles use validated declarative JSON, not arbitrary scripts. Preview is read-only and revalidated before execution.
- Use disposable files/fixtures for automated and hands-on tests, including collision, source-change, cancellation and error paths. Never test destructive workflows on live user data.

## Handover checklist
For every development session record: date, version, branch/commit, requested scope, implementation, actual test results and links, unresolved bugs or assumptions, user feedback, and next concrete action. Keep the checkpoint concise; use CHANGELOG for historical release changes and README for current user-facing behavior. If a decision is uncertain, label it as such rather than inventing prior agreement.
