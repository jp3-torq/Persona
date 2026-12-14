# Running Persona

Use Python 3.9+ on macOS or Linux. All examples assume `python3 -B persona.py` before the command and optionally `--home /absolute/private/workspace` **before** its verb. The conversational assistant supplies files or JSON over stdin (`--input -`). Keep data files outside Git. For a complete synthetic exercise run `python3 -B -m unittest -v test_acceptance`.

## New or returning user

1. Read `setup-flow status` and `status`. Select a private folder in the person's SharePoint or OneDrive. Use a separate folder and local home for each distinct privacy context. Select the exact folder through the host as in [Connections](CONNECTIONS.md). Confirm whether a workspace already exists before writing. A listing alone cannot satisfy setup.
2. For an existing v2 workspace, download the latest agreed version. Run `cloud pull --input DOWNLOAD` on a pristine device. On return, check `cloud status --input DOWNLOAD`. If remote changed and local is clean, pull. If both changed, preserve both, recover the remote into another empty home and reapply reviewed edits there. Never overwrite a changed version. Local-only data requires its own backup.
3. For a new user, agree on rooms and the scope of the profile. Use `schema` and `save --revision 0 --input FILE` to set them. Collect profile, recurring jobs and projects through the interview. Preserve tracker IDs and require evidence for completion. Users may start with partial records. Use the current revision on every save. For a single context, select one room and remove unused default rooms before initial save.
4. Use `cloud prepare --room Work` for the first upload. Repeat --room to include more rooms. On later prepares supply `--input DOWNLOAD` with the latest remote version. Inspect the staged file for scope. The document includes the global profile and preferences, scoped projects, linked roles, completion results and evidence, inbox summaries, work history and selected site settings. With all rooms selected, all jobs, coworker links and introduction are included. Project notes, original links, tokens, raw history, local grants and custom template files stay local. Use distinct profiles if global fields would cross a boundary. The room scope is fixed for this working copy.
5. Through the host connector create Persona.json without replacing another file. For updates, require the provider's last-read conditional version. The host adapter's digest is for comparison only, not a Microsoft ETag. If conditional updates are unavailable, use a new uniquely named revision file, record its URL and retrieve that version next time. Never guess between divergent versions. Download independently, then `cloud verify --room Work --input NEW_DOWNLOAD`. The adapter compares canonical JSON and relies on the host for provenance. Offline `cloud status` reports the last observed version and local changes. A simulation folder cannot satisfy cloud setup.
6. Select sources, test each, connect Computer History if requested, establish Dot and choose site visibility. Recheck the cloud copy after changes. Use `setup-flow defer --step STEP --reason REASON --revision N` for an explicit user choice. Read back outcomes and gaps. Once agreed use `setup-flow finish --review-token TOKEN --revision N` with the current setup revision. Reconnect providers on a fresh machine. Verification and grants are device-specific.

## Direct cloud transport

An optional Graph path supports automated readback and maintenance without a manually relayed download. Use an approved delegated access token supplied by the host secret manager as PERSONA_GRAPH_TOKEN, with file read/write permission for the exact intended drive and folder. Never pass secrets on a command line. This is separate from the read-only device flow. Use `cloud push --room Work --drive DRIVE --folder-id FOLDER` to initialize a new file. Substitute `cloud pull` on a clean device or `cloud status` to compare. Use the same drive and folder for subsequent pushes. The local working copy is bound to one transport. Upload sessions check version and perform readback. On conflict stop and reconcile. Do not rely on simultaneous writes to merge. Renew expired credentials outside Persona.

## Discovery, decisions and work

Use `work configure --input FILE` to replace local approval settings. Example:

```json
{"sources":{"email":["Work"],"files":["Work"],"teams":["Work"],"calendar":["Work"],"dev":["Work"],"dot":["Work"]},"interval_seconds":300}
```

Grants permit staging proposals only. Configure `manual`, `computer_history` or `sharepoint` similarly if needed. Revoke all via {"sources":{}}. Check `work status`. For existing assistant connections, read only agreed scopes, summarize candidate work and use `work discover --input FILE`:

```json
{"events":[{"source":"email","room":"Work","id":"msg-123-v1","kind":"task","project_id":"orchard","summary":"Review the pilot report","evidence":"Message 123","next_action":"Review report"}]}
```

Use stable per-source version IDs. Valid kinds are project (include project_name), task, commitment, decision and progress. Confirm dates before setting due. Supply optional owner. Without a project ID, unique same-room project names can match. Use `work list` with optional {"decision":"pending","room":"Work"}. Review via `work review --input FILE` with {"id":"RETURNED_ID","decision":"accepted"} or dismissed. Supply project_id for unmatched progress. Acceptance can create a proposed project or update a next action, never auto-complete a project. Close a reviewed task or commitment via `work complete --input FILE` with id and evidence. The older `capture` and `review` commands remain available for activity-only observations.

For direct bounded reads run `work collect --input FILE` with only the approved feeds below. Use the same Graph environment variable with appropriate delegated read permissions per feed, and PERSONA_GITHUB_TOKEN for GitHub. Host connector users can skip direct tokens and use discovery batches instead.

```json
{"feeds":[
  {"source":"email","folder":"inbox","room":"Work","limit":10},
  {"source":"calendar","calendar":"CALENDAR_ID","room":"Work"},
  {"source":"teams","team":"TEAM_ID","channel":"CHANNEL_ID","room":"Work"},
  {"source":"files","drive":"DRIVE_ID","folder":"FOLDER_ID","room":"Work"},
  {"source":"dev","owner":"example","repo":"demo","room":"Work","project_id":"orchard"}
]}
```

Each feed stages metadata leads from one page (default 20, maximum 50), flags truncation and avoids copying bodies. The calendar window is the next seven days. This is a bounded check, not exhaustive synchronization. Review source documents before making commitments. See [mail](https://learn.microsoft.com/en-us/graph/api/user-list-messages?view=graph-rest-1.0), [calendar](https://learn.microsoft.com/en-us/graph/api/calendar-list-calendarview?view=graph-rest-1.0), [channel messages](https://learn.microsoft.com/en-us/graph/api/channel-list-messages?view=graph-rest-1.0), [files](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0) and [issues](https://docs.github.com/en/rest/issues/issues#list-repository-issues).

## Cloud-only Dot

Use a separate private exchange folder for a limited brief. Never give Dot a local path. The host route is documented in [Connections](CONNECTIONS.md). For direct Graph, use `exchange send --drive DRIVE --folder-id BRIEFS --project ID` with one or more selected IDs. Give Dot only the returned cloud URL. The brief requests a JSON response containing receipt and updates. If approved for cloud writes, Dot creates the named response file alongside the brief. Use `exchange receive --drive DRIVE --folder-id BRIEFS --handshake UUID` to read it. Otherwise relay the response unchanged via `exchange receive --input FILE`. Receipt alone uses `dot receipt --input FILE`. Do not process both. Updates need the dot grant, a selected project_id, stable id, summary and evidence. Review the resulting queue. A one-use receipt expires in 24 hours and does not authenticate the reader. No Dot messaging or login API is bundled.

## Maintenance

A trusted host can atomically deposit owner-only JSON event batches into the workspace's incoming directory. `work once` processes batches and retains processed files locally. `work watch` polls in the foreground. For both cloud and discovery use `maintain once --drive DRIVE --folder-id FOLDER --input FEEDS`, or `maintain watch` with those options for foreground repetition. Stop with Ctrl+C. A user-approved scheduler can invoke once. The assistant must not install a schedule implicitly. A clean copy pulls first. A changed copy requires an unchanged remote before push. An optional handshake field polls a response only when the exchange uses this same authorized folder. Otherwise use exchange receive separately. Inspect failed batches and provider errors. Re-authenticate and restart after an error. A stopped process performs no work.

## Office and coworkers

Use `site build --project ID` for a selection, `site build --clear-projects` to remove it, and `profiles style --input FILE` with {"theme":"ocean","layout":"list","introduction":"Current work"}. Choices include paper, ocean and ink, grid and list. The private site can use a custom template. `profiles export --input FILE --html NEW_FILE` expects {"url":"https://example.org/alex","project_ids":["orchard"],"role":"Research"}. Review both the returned public JSON and standalone HTML. Host only with explicit approval. For directory discovery supply {"profiles":[...]} containing approved exported JSON documents to `profiles discover --input FILE`. Use `profiles import --input FILE` with the same array plus approved_urls listing the exact chosen HTTPS destinations. This adds links, without tracking presence or establishing ownership.

## Install and upgrade

Build a package using release_package.py, record its SHA-256, then run `python3 -B install.py output/persona-source.zip --sha256 EXPECTED`. The versioned install lives under ~/.persona-app/current. Use `python3 -B ~/.persona-app/current/persona.py setup-flow status`. Keep private data under a separate home. Verify provenance before running code. Before upgrading, back up the working copy separately and retain the previous package. Run the new release's installer against its archive. Reinstall the previous trusted archive with its installer to switch back. Use the corresponding private backup under a fresh home if a data downgrade is required. The installer never migrates credentials. Legacy v1 cloud summaries are incomplete. Preserve them and upgrade from the originating local workspace into a fresh destination, never overwrite the v1 file.
