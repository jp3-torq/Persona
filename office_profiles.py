"""Opt-in coworker profiles. The host supplies a selected directory of documents.
No remote requests, uploads, identity assertions or directory scans happen here.
"""
import re
from urllib.parse import urlsplit

from office_store import STATUSES, string

SCHEMA = 'persona-profile/v1'


def profile_url(value):
    """Use the same exact HTTPS URL during discovery and approval."""
    url = string(value, 'Coworker site URL', True, 2048)
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or '@' in parsed.netloc
            or parsed.port not in (None, 443) or re.search(r'[\\?#\s\x00-\x1f\x7f]', url)
            or not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,63}', parsed.hostname, re.I)):
        raise ValueError('Use the canonical HTTPS site address without credentials, query or fragment.')
    return url


def validate_style(value):
    if not isinstance(value, dict) or set(value) - {'theme', 'layout', 'introduction'}:
        raise ValueError('Specify theme, layout or introduction in a style object.')
    theme = value.get('theme', 'paper')
    layout = value.get('layout', 'grid')
    if theme not in ('paper', 'ocean', 'ink') or layout not in ('grid', 'list'):
        raise ValueError('Choose paper, ocean or ink and grid or list.')
    intro = string(value.get('introduction', ''), 'Introduction', False, 300)
    return dict(theme=theme, layout=layout, introduction=intro)


def validate_profile(doc):
    if (not isinstance(doc, dict) or doc.get('schema') != SCHEMA
            or set(doc) - {'schema', 'name', 'url', 'role', 'projects', 'theme', 'layout'}):
        raise ValueError('Expected a shareable Persona profile, without private or unknown fields.')
    style = validate_style({k:doc[k] for k in ('theme', 'layout') if k in doc})
    rows = doc.get('projects', [])
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError('Share up to 100 projects per profile.')
    projects = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'name', 'status', 'outcome'}
                or not isinstance(row['status'], str) or row['status'] not in STATUSES):
            raise ValueError('A shared project contains only a name, status and outcome.')
        projects.append(dict(name=string(row['name'], 'Project', True),
                             status=row['status'], outcome=string(row['outcome'], 'Outcome')))
    return dict(schema=SCHEMA, name=string(doc.get('name'), 'Profile name', True, 120),
                role=string(doc.get('role', ''), 'Shared role', False, 200),
                url=profile_url(doc.get('url')), projects=projects,
                theme=style['theme'], layout=style['layout'])


def share_page(document):
    """Render a self-contained page from public fields and the bundled template only."""
    from work_site import render, TEMPLATE
    profile = validate_profile(document)
    return render(TEMPLATE, name=profile['name'], title=profile['name'],
                  selected=profile['projects'], coworkers=[],
                  style=dict(theme=profile['theme'], layout=profile['layout'],
                             introduction=profile['role']), shared=True)


def _export(office, data):
    from work_site import site_config
    if set(data) - {'project_ids', 'url', 'role'}:
        raise ValueError('Export expects url, project_ids and optional role.')
    ids = data.get('project_ids')
    if (not isinstance(ids, list) or not all(isinstance(k, str) for k in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Select unique project IDs explicitly. Use [] for a profile only.')
    workspace = office.state()['workspace']
    rows = {p['id']: p for p in workspace['projects']}
    if any(k not in rows for k in ids):
        raise ValueError('One of the selected projects no longer exists.')
    style = validate_style((site_config(office) or {}).get('style', {}))
    return validate_profile(dict(schema=SCHEMA, name=workspace['profile']['name'],
                                 url=data.get('url'), role=data.get('role', ''),
                                 theme=style['theme'], layout=style['layout'],
                                 projects=[{k: rows[i][k] for k in ('name','status','outcome')}
                                           for i in ids]))


def action(office, action, data):
    from work_site import build
    if not isinstance(data, dict):
        raise ValueError('Expected a profile request object.')
    if action == 'export':
        return _export(office, data)
    if action == 'style':
        validate_style(data)
        return build(office, style=data)
    if action not in ('discover', 'import'):
        raise ValueError('Choose export, discover, import or style.')
    docs = data.get('profiles')
    if not isinstance(docs, list) or len(docs) > 100:
        raise ValueError('Supply a directory of up to 100 shared profile documents.')
    candidates = {}
    for doc in docs:
        profile = validate_profile(doc)
        url = profile['url']
        if url in candidates:
            raise ValueError('Duplicate profile URL in directory.')
        candidates[url] = {k:profile[k] for k in ('name','role','url')}
    if action == 'discover':
        return dict(candidates=list(candidates.values()), identity_verified=False,
                    note='Confirm the site addresses with their owners before importing.')
    approved = data.get('approved_urls')
    if not isinstance(approved, list) or not approved:
        raise ValueError('Select specific coworker site addresses.')
    urls = [profile_url(url) for url in approved]
    if len(set(urls)) != len(urls) or any(url not in candidates for url in urls):
        raise ValueError('Each approved URL must match one directory entry exactly.')
    return build(office, add_coworkers=[candidates[url] for url in urls])
