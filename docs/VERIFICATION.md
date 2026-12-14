# Persona v2 acceptance

## Reproduce from an empty installation

Run `python3 -B release_package.py build --name persona-source.zip` and `python3 -B release_package.py self-test output/persona-source.zip`. The second command verifies and extracts the exact archive under an isolated home, then runs a synthetic workflow and the full suite, including loopback HTTP. It returns a nonzero status on failure. No live credentials are needed. The manifest excludes workspaces, test runs, tokens, private links and generated sites.

| Phase | Exercise | Remaining limit |
| --- | --- | --- |
| Cloud | Push selected rooms, recover on clean device, reject a stale writer, preserve local private fields and reject mismatched readback | Host supplies download provenance. Direct Graph calls use simulated responses in tests. |
| Onboarding | Start from a private folder, resume partial interview, configure sources, defer optional steps, invalidate stale approval | Users choose their own scopes and provide credentials through their host. |
| Discovery | Read bounded synthetic Graph and GitHub feeds, block unauthorized rooms, detect replay and flag truncation | No live mailbox, calendar, chat or development content needed for this trial. |
| Work | Review projects, decisions, progress and commitments, require evidence to close tasks, back up under concurrency | Evidence quality requires review. |
| Dot | Reject an out-of-scope proposal, consume a valid response once, verify pending state before acceptance | Receipt verifies the handoff, not reader identity. Direct cloud response-file polling is simulated. |
| Maintenance | Process event files, retry failures, deduplicate, run bounded watcher and replicate changes | No unattended scheduler installed. |
| Office | Export selected public HTML, discover synthetic coworkers, approve individual links, restore style and selected site on another device | Hosting and account ownership are separate. |
| Distribution | Verify allowlist, manifest, installation, upgrade, checksum rejection, rollback and workspace preservation | Python 3.9+ on macOS or Linux. Review distribution terms before redistribution. |

## Live trial with fictional records

On 2026-12-14, the assistant uploaded an isolated example workspace and a scoped brief to the selected SharePoint folder without changing permissions. Independent cloud downloads matched the prepared workspace and brief. An empty working copy recovered the example project and coworker link. The user relayed a matching cloud-only Dot receipt and one progress proposal. The next action stayed unchanged until review. The assistant accepted the synthetic update, uploaded an independently named second revision, downloaded it and recovered the accepted record and changed next action on the second working copy. This exercised the assistant connector. It did not use a direct Graph token or grant Dot write access.

An earlier pilot checked the Computer History host status and accessible local metadata without importing activity. The v2 synthetic user opted out of history. Current account checks must be repeated when onboarding a real person.
