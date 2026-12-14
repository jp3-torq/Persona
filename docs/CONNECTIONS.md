# Connect your own work

Persona runs through your assistant. No connection is required merely to record a project. Use only your own accounts and the folders/projects you select. Connection state and test timestamps are recorded in your private workspace. Token files are owner-only but unencrypted; use your computer's account and disk protections.

Run all examples from the Persona checkout. Input JSON belongs outside the checkout. `--input -` can read a JSON object from stdin without putting credentials in command arguments. Never paste access or refresh tokens into chat.

See [Operations](OPERATIONS.md) for cloud workspace readback, direct Graph writes, scoped source collection, maintenance, and combined Dot responses. The legacy folder adapters described here check access only.

## SharePoint: use the assistant’s cloud connector

This is the first choice when SharePoint is already connected to the assistant. Select a folder in your own SharePoint or OneDrive account. The assistant resolves its canonical folder URL and lists only that folder’s immediate metadata. A sharing link may need resolution before it can be listed; do not guess a different folder or broaden scope.

The host records the actual successful check through a private input file:
```json
{
  "folder_url":"https://example-my.sharepoint.com/personal/person_example_com/Documents/Persona",
  "reported_at":"current ISO timestamp with timezone",
  "operation":"list_folder_items",
  "succeeded":true,
  "item_count":0,
  "truncated":false
}
```

```sh
python3 persona.py connections sharepoint connect_host --input /private/path/cloud-folder-check.json
```

The result is `host_read_reported`, not direct Graph authentication inside Persona. The cloud connector retains its credentials; Persona stores the selected scope and reported check. Refresh using the host connector before relying on current access. A stale report is marked after five minutes. No file contents are imported by this check.

## SharePoint: local synced folder

For a local-first setup, use OneDrive to sync the SharePoint library you want, then select the local folder. Persona does not set up or verify OneDrive synchronization.

Input file:
```json
{"path":"/absolute/path/to/your/synced/folder","site_url":"https://example.sharepoint.com/sites/YourSite"}
```
The `site_url` is optional in local mode. Use an actual path on your own computer.

```sh
python3 persona.py connections sharepoint connect_local --input /private/path/sharepoint.json
python3 persona.py connections sharepoint list
```

Successful local access is `local_folder_verified`, **not cloud authenticated**. Lists contain at most 50 immediate entries and say `truncated` if incomplete. No file contents are read and no recursive scan runs. The read is not a completion claim and does not automatically add projects.

## SharePoint: direct Microsoft Graph access

Use this when you need a direct read of your selected SharePoint folder instead of the synced copy. This implementation supports commercial `tenant.sharepoint.com` sites and Microsoft's public Graph endpoint, not sovereign clouds.

1. Register your own application in Microsoft Entra (or ask your administrator for an approved one). Choose account availability appropriate for your users. Enable public-client flows for device-code sign-in. No client secret is used.
2. Add delegated Microsoft Graph `Sites.Read.All`. This is broader than one folder at the provider-permission layer; Persona limits its own operations to the selected site/library/folder. Organizational policy may require administrator consent. `offline_access` allows local token refresh. The adapter is read-only and does not request file-write scopes.
3. Store `tenant_id`, `client_id`, and the canonical `site_url` in a private JSON input file. Use the application's real IDs; Persona has no shared application ID.
4. Run `begin`. Visit the Microsoft URL returned, enter the short-lived code, and sign in. These codes are for the user's own device authorization flow.
5. Run `poll` at the returned interval. `awaiting_sign_in` is pending; `authenticated` means token acquisition succeeded, not that the target folder is readable. Respect `retry_after`; start over if expired or declined.
6. Run `libraries`, select a returned `drive_id`, and provide a `folder_path` relative to that library. Empty path means its root. `select` performs a bounded read test. `read_verified` records what was actually checked.

```sh
python3 persona.py connections sharepoint begin --input /private/path/microsoft-app.json
python3 persona.py connections sharepoint poll
python3 persona.py connections sharepoint libraries
python3 persona.py connections sharepoint select --input /private/path/selected-folder.json
python3 persona.py connections sharepoint verify
```

Selection JSON:
```json
{"drive_id":"the-library-id-returned-by-libraries","folder_path":"Selected folder"}
```

The current connector reads one bounded page, labels incomplete listings, and never advances a background sync cursor. It does not promise a full inventory. Reauthentication may be needed after revoked consent, policy changes, or token expiry. Disconnect removes local credentials; revoke application consent in Microsoft separately when needed.

Authoritative references: [device-code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code), [site resolution](https://learn.microsoft.com/en-us/graph/api/site-getbypath?view=graph-rest-1.0), [library discovery](https://learn.microsoft.com/en-us/graph/api/drive-list?view=graph-rest-1.0), [folder children](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0).

## Computer History: bridge through the assistant

The Computer History plugin lives in the desktop host. Persona cannot enable it or invoke its MCP tools from a standalone Python process.

Ask the assistant:
> Check Computer History status using its installed skill. Do not change recording settings. Show me the recording state and ask which work context I want Persona to use. Pass the live status receipt and its exact event-stream root to Persona's local bridge. Do not copy raw activity into my site.

The assistant calls `computer_history_status`, then writes a protected input file:
```json
{
  "root":"the exact eventStreamRootPath from the tool",
  "reported_at":"a current ISO timestamp with timezone from the host",
  "receipt":{
    "state":"running",
    "eventStreamRootPath":"the same exact root",
    "currentSegmentEventsPath":"the path returned by the tool",
    "currentSegmentMetadataPath":"the path returned by the tool"
  }
}
```

```sh
python3 persona.py connections computer_history connect --input /private/path/history-status.json
python3 persona.py connections computer_history verify
```

The report must be fresh, and paths must match accessible local metadata. `local_metadata_verified` establishes local access, not authenticated plugin identity or ongoing recording. Reported recorder state, report age, and activity freshness are separate. A stopped or paused recorder may still have old readable records. The bridge never reads raw event bytes; an authorized assistant can inspect relevant evidence through the host and propose a short sourced update.

## Dot: cloud-only handoff

Persona uses Dot’s cloud SharePoint connection only. Do not connect Dot to the person’s Mac, hand it a local path, or request local-computer access. [Dot setup](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot) describes connected apps; availability and permissions depend on the person’s account.

1. Resolve the person’s chosen cloud folder through the host connector.
2. Prepare a narrow handoff for selected projects:
```sh
python3 persona.py dot prepare --project YOUR_PROJECT_ID --cloud-folder https://example.sharepoint.com/sites/Team/Documents/Persona
```
3. The result identifies a local staging file for the uploader. **Do not give this staging path to Dot.** Upload the exact document to a new file in the selected cloud folder, using the host connector and the user’s authorization. Do not overwrite an unrelated file or broaden sharing permissions.
4. Fetch or download the cloud file back. Some connectors return metadata but no extracted text for Markdown; request the original file contents when needed. Bind the exact cloud readback:
```json
{"handshake_id":"the-id-returned-by-prepare","file_url":"https://example.sharepoint.com/sites/Team/Documents/Persona/handoff.md","content":"the exact fetched document text"}
```
```sh
python3 persona.py dot bind-cloud --input /private/path/cloud-readback.json
```
5. Give Dot only the verified cloud file URL. Ask it to read with its own SharePoint connection and return the receipt at the end. Dot’s cloud access is separate from the current assistant’s access.
6. Validate the returned JSON:
```sh
python3 persona.py dot receipt --input /private/path/dot-receipt.json
```

The cloud readback must match the generated document hash. The returned receipt must match the challenge and brief digest, arrive within 24 hours, and not have been used before. This establishes a returned handoff, not authenticated reader identity or continuous monitoring. If Dot cannot read the cloud file, report its missing cloud access; do not fall back to the person’s computer. After a backup is restored, prepare a fresh cloud handoff rather than reusing old verification.

To propose an update from Dot, History, or SharePoint:
```json
{"id":"stable-source-event-id","source":"dot","project_id":"exact-project-id","summary":"Observed progress to review","evidence":"A source reference supporting the observation"}
```
```sh
python3 persona.py capture --input /private/path/proposal.json
python3 persona.py review --id stable-source-event-id --decision accepted
```
Accepting an observation adds reviewed activity. It does not mark a project done.

## Check or disconnect

```sh
python3 persona.py connections sharepoint status
python3 persona.py connections sharepoint disconnect
python3 persona.py connections computer_history disconnect
```

No provider credentials, host receipts, private paths or work records belong in the Git repository. No direct live account connection is established merely by installing the package.
