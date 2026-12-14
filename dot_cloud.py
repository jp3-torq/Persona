"""Cloud-only Dot handoffs. The host connector uploads and reads the exact document."""
import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qs, unquote
from office_store import string, now


def cloud_url(value):
    value = string(value, 'SharePoint file URL', True, 3000)
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or not parsed.hostname.endswith('.sharepoint.com')
            or parsed.username or parsed.password or parsed.port or parsed.fragment):
        raise ValueError('Use the exact HTTPS SharePoint or OneDrive URL returned by the cloud connector.')
    if any(k.lower() in ('access_token','tempauth','authkey','token','authorization') for k in parse_qs(parsed.query)):
        raise ValueError('Use a stable cloud web URL, not a credential-bearing download URL.')
    return value


def tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS dot_cloud (handshake_id TEXT PRIMARY KEY, document_hash TEXT NOT NULL, folder_url TEXT NOT NULL, file_url TEXT, readback_at TEXT)')


def prepare(office, projects, folder_url):
    folder_url = cloud_url(folder_url)
    handoff = office.handoff(projects)
    instructions = handoff['instructions']
    instructions = instructions.replace('# Persona: scoped Dot handoff', '# Persona: cloud-only Dot handoff')
    instructions = instructions.replace('Read only the projects below.',
        'Read this document using your cloud SharePoint connection. Do not request local computer access or use local filesystem paths. Read only the projects below.')
    instructions = instructions.replace('change connected files','modify existing files')
    identity = json.loads(instructions.split('## Return this receipt\n\n',1)[1])
    instructions = instructions.replace('## Return this receipt', (
        'If authorized to write to this folder, create Response-' + identity['handshake_id']
        + '.json alongside the brief with two fields: receipt (the object below) and updates (an array, empty if none). '
        'Each update needs id (stable source event ID), project_id, summary and evidence. Optional kind is progress, task, commitment or decision. '
        'Otherwise return this same JSON through the assistant. Never change existing files or sharing.\n\n## Return this receipt'))
    receipt = identity
    digest = hashlib.sha256(instructions.encode('utf-8')).hexdigest()
    with office.db() as db:
        tables(db)
        db.execute('INSERT INTO dot_cloud VALUES(?,?,?,NULL,NULL)', (receipt['handshake_id'], digest, folder_url))
    return dict(instructions=instructions, handshake_id=receipt['handshake_id'], folder_url=folder_url,
                document_sha256=digest, expires_in_hours=24, status='awaiting_cloud_upload',
                next='Upload this exact document to the selected cloud folder, fetch it back, then bind-cloud. Never give Dot its local staging path.')


def bind(office, data):
    if not isinstance(data, dict): raise ValueError('Provide a cloud readback object.')
    handoff_id = string(data.get('handshake_id',''), 'Handoff ID', True, 200)
    url = cloud_url(data.get('file_url', ''))
    content = string(data.get('content', ''), 'Fetched cloud document', True, 200000)
    # Normalize only terminal whitespace: host text extraction may omit the final newline.
    digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
    with office.db() as db:
        tables(db); db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM dot_cloud WHERE handshake_id=?', (handoff_id,)).fetchone()
        if not row: raise ValueError('Prepare a cloud handoff before binding a cloud file.')
        if row['document_hash'] != digest:
            raise ValueError('The fetched cloud file does not match the prepared handoff. Do not send it to Dot.')
        if urlsplit(url).hostname != urlsplit(row['folder_url']).hostname:
            raise ValueError('The cloud file must belong to the selected SharePoint hostname.')
        folder = unquote(urlsplit(row['folder_url']).path).rstrip('/')
        path = unquote(urlsplit(url).path)
        if (not folder or path.rpartition('/')[0] != folder or not path.rpartition('/')[2]
                or any(k in ('.','..') for k in path.split('/')) or chr(92) in path):
            raise ValueError('Use a canonical file URL directly inside the selected folder.')
        live = db.execute('SELECT expires,returned FROM handshakes WHERE id=?',(handoff_id,)).fetchone()
        import time
        if not live or live['returned'] or live['expires'] < time.time():
            raise ValueError('This handoff is expired or already returned. Prepare a fresh one.')
        db.execute('UPDATE dot_cloud SET file_url=?,readback_at=? WHERE handshake_id=?', (url,now(),handoff_id))
    return dict(status='cloud_readback_verified',file_url=url,handshake_id=handoff_id,
                dot_access_verified=False, transport='cloud_only',
                next='Ask Dot to open this cloud file using its own SharePoint connection and return its receipt. Do not broaden sharing permissions.')


def receive(office, data):
    if not isinstance(data, dict): raise ValueError('Provide the receipt returned by Dot.')
    with office.db() as db:
        tables(db)
        row = db.execute('SELECT file_url,readback_at FROM dot_cloud WHERE handshake_id=?',(data.get('handshake_id'),)).fetchone()
        if not row or not row['file_url'] or not row['readback_at']:
            raise ValueError('Bind a verified cloud file before accepting a Dot receipt. Local-only handoffs are unsupported.')
    result=office.receipt(data)
    return dict(result, transport='cloud_only',file_url=row['file_url'], reader_authenticated=False)


def status(office):
    with office.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='dot_cloud' AND type='table'").fetchone():
            return dict(status='not_configured',transport='cloud_only')
        row=db.execute('SELECT c.*,h.expires,h.returned FROM dot_cloud c JOIN handshakes h ON h.id=c.handshake_id ORDER BY h.expires DESC LIMIT 1').fetchone()
        if not row:return dict(status='not_configured',transport='cloud_only')
        import time
        state='needs_fresh_handoff' if row['file_url'] and not row['readback_at'] else 'handoff_returned' if row['returned'] else 'expired' if row['expires']<time.time() else 'awaiting_dot_receipt' if row['readback_at'] else 'awaiting_cloud_upload'
        return dict(status=state,transport='cloud_only',file_url=row['file_url'],folder_url=row['folder_url'],
                    readback_at=row['readback_at'],returned_at=row['returned'],reader_authenticated=False)
