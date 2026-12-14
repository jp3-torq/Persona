# Persona architecture and scope

The user's explicit direction (2026-12-14): Persona is a behind-the-scenes system, not a real UI, other than a custom site people can build to show their work and see coworkers.

- Setup is a guided conversation in the existing assistant. Keep a terminal interview as an optional fallback.
- Do not introduce a browser onboarding wizard, project-management dashboard, or separate Persona app.
- The optional custom site displays selected work and coworker profile links. Keep private records and credentials separate.
- Dot uses cloud SharePoint handoffs only. Do not add a local-computer connection or tell Dot to read local paths.
- Preserve honest connector states: a URL is not authentication; a returned Dot receipt does not prove reader identity; local metadata access does not prove ongoing recording or cloud sync.
- Run `python3 -B -m unittest discover` for substantive changes. Some tests bind loopback-only servers.
- Do not overwrite concurrent edits. Coordinate shared-file work and preserve conflicting work separately before resolving it against the user's current instructions.
