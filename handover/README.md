# Development handover — Linux Workshop Toolkit

Updated: 2026-12-11 (AWST)

## Start here in every new development chat
- Read this file, WORKFLOW.md, RELEASES.md, README.md and CHANGELOG.md from the current alpha branch.
- Inspect actual branch heads, VERSION, source and CI results before claiming work is complete. GitHub is the source of truth, not chat history.
- Ask only about genuinely unresolved design choices. Do not redo implemented work.
- Update this handover after every meaningful development session with completed changes, tests, outstanding issues, next steps and exact refs.

## Current checkpoint
- Version: 0.16.0-alpha, promoted to the alpha update channel for hands-on testing; not a stable release.
- Tested code checkpoint: 5e4d97149ee7ef8e5b584439e5adfcfc6291bd11 on development/v0.16.0-alpha and promoted to alpha before documentation-only closeout.
- All 14 test suites passed in [GitHub Actions run 374](https://github.com/SamVgamer/linux-workshop-toolkit/actions/runs/48792007269).
- Previous fallback: development/v0.15.0-alpha at 3d4e73474ace7da72c8986764cf8bbc1e5ab4789. Its standalone sort copy smoke test succeeded; physical layout defects were reported.
- 0.16.0-alpha installation and physical GUI validation are not yet confirmed.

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
1. User runs ToolsUpdate and confirms ToolsVersion reports 0.16.0-alpha.
2. Test default startup sizing of all three desktop applications on actual GNOME displays; all key actions must be visible without manual expansion. Current sizing uses the smallest connected monitor, which may be conservative on mixed-resolution setups.
3. Test Super Sort with disposable copies: extension toggle, rule library, catch-all, profile editing, preview, duplicate names, exclusions, copy and verified move; inspect logs. Test setup navigation and repeated console expand/collapse.
4. Check Super Copy regression on SMB/GVFS, including permission warnings vs genuine failures. Do not use failing original drives.
5. Record feedback and agree the next release scope before changing version or promoting code.

## Known boundaries
- Automated GTK tests use a virtual display, not the user's physical GNOME/Wayland environment.
- Default recovery profile excludes Windows system directories including AppData; custom profiles can change this.
- Preview displays up to 200 matching files before conflict renaming; full totals are shown.
- Package-managed installation (.deb) is planned for release candidates; current installer is per-user alpha.
- No confirmed roadmap beyond current testing and the documented packaging intention. Do not invent commitments.

