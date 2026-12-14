# Persona works behind the scenes

The assistant is the interface. Persona stores private records and connects selected evidence. The custom work site is a separate, optional projection of those records, where someone can show selected projects and open coworkers' shared profiles.

```
Private SharePoint or OneDrive folder (Persona.json) <-> assistant <-> Dot via cloud
    | host verifies uploaded content
Conversation / assistant skill
    | interview, explicit changes, reviewed observations
    v
Private local workspace (~/.persona)
    | office.sqlite3: roles, projects, rooms, revisions, inbox, receipts
    | connector configuration and separate protected credentials
    | selected project projection only
    v
Custom local site -> coworkers' explicitly supplied profile links
```

The setup flow is a resumable conversation in the existing assistant. There is no onboarding web app or editor. The selected custom site uses an authenticated loopback preview. Dot operates through cloud SharePoint handoffs only; it never requires access to the person’s computer.

The existing profile, note vault, and task ledger remain compatible and separate. The new office registry stores roles and bounded projects. A task is not silently promoted to a project. No migration overwrites existing tasks.

## Integration boundaries

- SharePoint: existing host cloud connector, selected synced local folder, or delegated Graph device sign-in. The host separately uploads and checks the workspace document. Local folder verification is not cloud sync verification.
- Computer History: host plugin provides status; Persona verifies local paths and metadata. Import selected evidence as proposals. No recorder configuration changes and no bulk raw-event ingestion.
- Dot: scoped brief plus expiring challenge and receipt. Reader identity is unverified. The host uploads a scoped document to the selected cloud folder and verifies its readback before giving Dot the cloud URL. It is not a public Dot OAuth connector.
- Site: a deterministic template projection saved after relevant CLI changes. Only project name, room, status, outcome and explicitly configured coworker links appear. Notes, next actions, source links, activity, tokens and evidence do not.
- Coworkers: validate an explicitly supplied directory of exported profiles, then import only approved HTTPS links.
- Cloud replication: v2 JSON, fixed room scope, optimistic version checks, readback, transactional recovery and locally retained private fields.
- Discovery: approved Graph or GitHub feeds and normalized host events enter a durable review queue. Optional polling runs in the foreground. See [Operations](OPERATIONS.md).

## What is not established by this package

Unit tests and synthetic exercises do not prove any person's accounts are connected. Each person must complete provider sign-in or the host handoff, and its readback check. No perpetual monitoring, hosting, organizational directory or remote site writeback is enabled. Dot itself uses cloud access only. Local custom site generation is the current supported destination. Git publication and public hosting are separate actions.
