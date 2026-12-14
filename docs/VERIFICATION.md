# Implementation evidence — 2026-12-14

Persona is a behind-the-scenes, assistant-led system. Setup is a resumable conversation; there is no onboarding web app or project dashboard. The only visual output is a customizable work site. Dot uses cloud SharePoint access only.

## Requirement evidence

| Requirement | Observed evidence | Limits |
| --- | --- | --- |
| Clear setup interview | Saved next-step checklist, jobs/projects questions, partial record updates, explicit deferrals and revision-bound readback; automated resume tests | A deferred step is never reported as a verified connection |
| Store and manage projects | Durable SQLite records, stable IDs, revision conflicts, result/evidence requirement, reviewed intake, backup/restore | No automatic inference that observed work is completed |
| Connect Dot | Live scoped document uploaded to a user-selected cloud folder, downloaded and hash-checked; user relayed Dot’s matching receipt and validation passed | Reader identity is not authenticated; no local computer access or continuous monitoring |
| Connect Computer History | Live plugin status checked; local metadata bridge verified accessible segments without importing raw events or changing recording settings | Recorder state is host-reported and freshness expires |
| Connect SharePoint | Live selected-folder list succeeded through existing cloud connector; synthetic handoff upload/download round trip succeeded | No bulk import, permission change or direct-Graph account acceptance implied |
| Save changes to custom site | Test project update persisted, rebuilt selected projection and appeared as Done through authenticated local HTTP readback | Local preview only; hosting is not enabled |
| See coworkers | Configurable HTTPS coworker profiles rendered; navigation and safe external links checked on desktop/mobile | Explicit links, not an organization-wide employee directory or live presence |

## Automated and visual checks

- 95 tests passed in the development checkout, including loopback HTTP tests, cloud-only Dot boundaries, stale receipts, setup resumability, revision conflicts, pending-first pagination, full backup/restore, private-field exclusion and package verification tests.
- End-to-end subprocess exercise: interview → role/project creation → selected site → project edit → refresh → backup → restore under a separate workspace.
- Restored workspaces retain decisions and historical evidence but reset setup approval and cloud-readback verification.
- Synthetic site rendered at 1440×1000 and 390×844. Checked typography, project wrapping, selected-work layout, coworker rows, navigation anchors and mobile width. Content width matched the 390px viewport.
- Package builder uses an explicit source allowlist, per-file hashes, private-pattern scanning and isolated-HOME self-test. See the generated self-test result for the exact archive tested.
- Live-test data and cloud identifiers remain outside reusable source and the archive. No Git push or hosted deployment was performed.

## Operational limits

Each new person must choose their own sources and complete account-specific checks. The successful scoped pilot does not grant other people access. The Python Graph adapter has mocked OAuth coverage; the pilot used the existing assistant cloud connector. Git publication, license choice, hosted access and any shared employee directory remain separate decisions. No schedules, background recording changes, or unattended work are enabled by installation.
