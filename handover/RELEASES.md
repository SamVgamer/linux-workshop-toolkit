# Release planning register

Updated: 2026-12-11

Public technical planning only. This register records agreed scope separately from implementation and validation. It is not a promise of release dates.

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

## Next release — not yet scoped

No confirmed version or feature commitments. Review alpha testing feedback before agreeing scope. Do not automatically promote a potential improvement into an approved feature.

## Future milestones

| Idea | Status | Notes |
| --- | --- | --- |
| Package-managed installation and updates (.deb) | Agreed | Planned for release candidates in the existing project README; exact release and implementation remain unassigned. |

## Maintaining this register

- Record the feature, target release, status, acceptance criteria and relevant public issue/commit/test links when scope is agreed.
- Record proposed ideas separately from approved scope; do not assign a release or deadline without agreement.
- Update the status as implementation and testing progress. Record deferrals, scope changes and technical rationale without erasing previous decisions.
- At release closeout, retain the final scope here and summarize shipped changes in CHANGELOG.md. Use handover/README.md for the active checkpoint.
- Public repository: publish only project-relevant technical information. Never include private conversations or transcripts, personal or organisational details unrelated to the project, customer information, credentials, private URLs, identifying local paths, real recovery data/logs, or confidential screenshots. Use synthetic examples and sanitized technical summaries. If a detail is uncertain to be safe for publication, leave it out.
