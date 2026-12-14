# Persona

A private system that works with you, behind the scenes.

Persona lives in your existing assistant. It learns about your jobs and projects through a guided conversation, keeps a Dot-readable workspace in your private SharePoint or OneDrive folder, connects selected sources, and maintains an optional custom site showing your work and coworkers’ profile links. **There is no separate Persona app or setup dashboard.**

## What ships in v2

The private cloud document is portable across clean installations. The assistant can collect scoped leads, maintain a review queue, reconnect a new device, exchange project briefs with Dot, and build an optional office with approved coworker profiles. Work proposals need review. Cloud service access always depends on the account you connect.

See the [operating guide](docs/OPERATIONS.md) for setup, recovery, conflict handling, approved feeds, polling, privacy boundaries and upgrades. Run `python3 -B -m unittest -v test_acceptance` to try the fictional two-device workflow without signing in.

## Start with your assistant

Requirements: Python 3.9+ on macOS or Linux; an assistant that can read this checkout and run local commands. No Python packages are required. Connections require your own accounts and permissions.

Clone your own copy, then open the Persona folder in an assistant that can work with local files:

```sh
git clone https://github.com/jp3-torq/Persona.git
cd Persona
python3 persona.py setup-flow status
```

You can also use GitHub’s **Code → Download ZIP**, extract it, and open the extracted folder. Each person uses their own private workspace and account connections; no example account is shared.

From this checkout, give your assistant this instruction:

> Read `assistant/SKILL.md` and help me set up Persona. Start with my private cloud folder and verify Persona.json. Interview me about my jobs, responsibilities, and projects in short steps. Reuse what I have already told you. Explain how to connect my SharePoint files, Dot, and Computer History, and test each connection I choose. Keep my records private. Then help me choose what to show on my own custom work site and which coworkers' profiles to include. Do not publish anything or enable monitoring without my request.

The assistant can use the skill from the checkout. Installing it into an agent's skill directory is optional and depends on that host. The CLI runs on a trusted Python host. Dot only needs its cloud SharePoint connection.

For a terminal fallback:

```sh
python3 persona.py interview
```

Answers are saved between interview steps. The assistant then guides the connection checks and site choices. The fallback doesn't pretend to authenticate external services.

## What setup covers

1. A private cloud folder with a verified readback, or an explicit local-only choice. Your name, role, goals, preferences, and context boundaries.
2. Your jobs and ongoing responsibilities.
3. Your projects: outcomes, status, next actions, owners, dates, and sources.
4. SharePoint, Dot, and Computer History: what each can do, the exact scope you choose, and what has actually been verified.
5. Your optional custom site: selected work and explicitly supplied coworker profile links.
6. A readback of saved configuration, connection gaps, and where everything lives.

Setup resumes from its saved checklist. `setup-flow status` gives the next question and existing evidence. An explicit `setup-flow defer --step STEP --reason REASON --revision N` records the person’s choice to postpone a step; it never marks that connection verified. A final readback records the current configuration and is invalidated when it changes. Dot uses only a cloud SharePoint handoff, never access to the person’s computer. See [the assistant workflow](assistant/SKILL.md), [connection instructions](docs/CONNECTIONS.md), and [architecture](docs/ARCHITECTURE.md).

## Private storage and work management

The assistant maintains `Persona.json` in your selected cloud folder. It includes the profile, selected roles and projects, work records, evidence and scoped site settings. Dot can read it through SharePoint and propose updates. The assistant uploads and verifies changes during sessions. Optional Graph maintenance runs on demand or while the foreground watcher is running. The terminal interview alone is local. Persona keeps its working copy and private records in `~/.persona`, outside this repository. Use `--home /absolute/private/path` before a command for another workspace. Files are unencrypted and owner-only; use separate OS accounts for different people. Room labels organize work and are not access controls.

```sh
python3 persona.py setup-flow status
python3 persona.py status
python3 persona.py projects list
python3 persona.py inbox --decision pending
python3 persona.py schema
```

The assistant creates/updates records with JSON input files stored outside Git. `status` returns the current revision; use that exact revision to avoid overwriting another change.

```sh
python3 persona.py job add --input /private/path/role.json --revision 0
python3 persona.py project add --input /private/path/project.json --revision 1
python3 persona.py project update --id PROJECT_ID --input /private/path/changes.json --revision 2
```

Example project input (use your own values):

```json
{
  "name": "Website refresh",
  "room": "Work",
  "outcome": "A clearer, more accessible website",
  "status": "planned",
  "next_action": "Review the existing pages"
}
```

IDs remain stable. A completed project requires `result` and `evidence`. External observations enter an inbox and do not automatically change project status. The assistant maintains records; no background process is installed.

## Your custom site

The site is the only visual surface. Customize [web/site.html](web/site.html), or supply your own HTML template using its named placeholders. The assistant can tailor it to your style without changing the private system.

```sh
python3 persona.py site build --project PROJECT_ID
python3 persona.py site serve
```

`serve` opens an authenticated, loopback-only local preview. It is not reachable from coworkers' computers and is not a hosted deployment. Repeated `--project` arguments select more projects. Selected records are refreshed after assistant/CLI changes; reload the site to see them. A standalone HTML export is also generated in the private workspace.

To include coworkers, explicitly supply a private JSON list of names, optional roles, and HTTPS profile URLs:

```json
[{"name":"Morgan","role":"Research","url":"https://example.com/morgan"}]
```

```sh
python3 persona.py site build --coworkers /private/path/coworkers.json
```

Only selected project names, rooms, statuses, outcomes, and supplied coworker links appear. Private notes, next actions, source links, evidence, raw activity, and credentials are excluded. Coworker links are not a live employee directory or presence system. Sharing the site requires a separately chosen host and audience.

## Back up and restore

```sh
python3 persona.py backup --output /private/backup/persona-backup.json
python3 persona.py --home /absolute/new/private/workspace restore --input /private/backup/persona-backup.json
```

JSON backups support up to 64 MB and 100,000 records per history table; larger workspaces require an offline filesystem backup. A backup includes all office records and site selection, not provider tokens, original source files, the old V1 task ledger, or custom template files. Restore only into a new empty office. Reconnect providers afterward and reapply a custom site template if needed. Backups are private; never commit them.

## Existing V1 starter

The original `initialize.py`, `tasks.py`, and `today.py` commands remain available with their original `~/.personal-system` default. They are not automatically migrated. If that profile already exists, launching Persona with `--home ~/.personal-system` reads its profile without overwriting its task ledger. Use the assistant to decide which commitments belong in the project registry.

## Verification and limits

```sh
python3 -B -m unittest discover
```

The package tests use synthetic workspaces and mocked Microsoft responses. They cover durable records, revision conflicts, reviewed updates, connector state, private site projection, and local server boundaries. They do not establish live Dot, Computer History, or SharePoint acceptance for a user. Complete those checks during that person's setup.

Installing the package does not publish a Git release, host a site, connect an account, enable recording, send messages, or create scheduled monitoring. A separate user-authorized pilot verified a cloud handoff and selected connector access; its private data is excluded from the package. Review the source and release terms before redistributing; no new license is assumed.

## Build a review package

```sh
python3 -B release_package.py build --name persona-review.zip
python3 -B release_package.py verify output/persona-review.zip
python3 -B release_package.py self-test output/persona-review.zip
```

The allowlist includes only reusable source, documentation, templates, and tests. Private workspaces, archived experiments, credentials, Git history and generated sites are excluded. Self-test extracts the exact archive under an isolated temporary home and exercises the CLI and full test suite. The result is a local review candidate; license and publication decisions remain separate.
