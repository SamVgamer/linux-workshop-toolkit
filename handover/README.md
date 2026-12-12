# Development handover — Linux Workshop Toolkit

Updated: 2026-12-12 (AWST)

## Start here in every new development chat
- Read this file, WORKFLOW.md, RELEASES.md, README.md and CHANGELOG.md from the current stable branch or active development branch.
- Inspect actual branch heads, VERSION, source and CI results before claiming work is complete. GitHub is the source of truth, not chat history.
- Ask only about genuinely unresolved design choices. Do not redo implemented work.
- Update this handover after every meaningful development session with completed changes, tests, outstanding issues, next steps and exact refs.

## Active v1.2 handover — 2026-12-12 (AWST)

- Development branch: development/v1.2.0-alpha, created from stable 1.1.0 at 9c2c18e753c4d62d358263f280974459f7134ec3.
- No functional v1.2 implementation has been committed. An attempted tree construction failed on a CI text replacement mismatch (the actual workflow uses inline `run: python3 tests/test_update_check.py`). Do not assume any drafted changes exist on GitHub. VERSION still 1.1.0 until changed in the development candidate.
- Full v1.2 scope approved; see RELEASES.md. Carry out implementation, testing, in-scope fixes, validated alpha publication and handover without intermediate approval. Stable main remains untouched.
- Suggested order: shared per-app settings/notifications; Nautilus menus and independent selection clipboard; archive engine and safety; Super Compress GUI/profiles; installer/repair/uninstall/channel downgrade compatibility; regression testing and alpha publication.
- Test real GNOME/Nautilus behavior where possible; distinguish automated tests from physical desktop validation. Do not publish incomplete work as finished.
- Start from current branch heads, inspect exact source files and workflow before editing. Use synthetic fixtures only. No private screenshots, paths or data.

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
1. Stable 1.1.0 is published; select Stable in the channel selector and confirm installation; verify ToolsVersion reports 1.1.0. Close all other toolkit apps before updating.
2. Test default startup sizing of all three desktop applications on actual GNOME displays; all key actions must be visible without manual expansion. Current sizing uses the smallest connected monitor, which may be conservative on mixed-resolution setups.
3. Test Super Sort with disposable copies: extension toggle, rule library, catch-all, profile editing, preview, duplicate names, exclusions, copy and verified move; inspect logs. Test setup navigation and repeated console expand/collapse.
4. Check Super Copy regression on SMB/GVFS, including permission warnings vs genuine failures. Do not use failing original drives.
5. Record feedback and agree the next release scope before changing version or promoting code.

## Known boundaries
- Automated GTK tests use a virtual display, not the user's physical GNOME/Wayland environment.
- Default recovery profile excludes Windows system directories including AppData; custom profiles can change this.
- Preview displays up to 200 matching files before conflict renaming; full totals are shown.
- Package-managed installation (.deb) is on hold indefinitely; current installer is per-user.
- See RELEASES.md for current approved and proposed scope. Do not invent commitments.

