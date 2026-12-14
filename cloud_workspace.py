"""Scoped cloud records and optimistic replication. Credentials never enter snapshots."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener

from connections import _NoRedirect
from initialize import destination, private_path
from office_store import Conflict, Office, blank, now, string, validate
from office_profiles import validate_style, profile_url

LIMIT = 16 * 1024 * 1024
FORMAT = 'persona-workspace-v2'
FILENAME = 'Persona.json'


def _name(name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,190}\.(json|md)', name):
        raise ValueError('Use a simple JSON or Markdown filename.')
    return name


def _size(raw):
    if not isinstance(raw, bytes) or len(raw) > LIMIT:
        raise ValueError('Cloud document exceeds 16 MiB or is not bytes.')
    return raw


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(document):
    return _size((json.dumps(document, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode())


class Folder:
    """Owner-only filesystem simulator. A successful write is never proof of cloud access."""
    def __init__(self, path):
        self.path = destination(path)
        self.path.mkdir(mode=0o700, exist_ok=True, parents=True)
        private_path(self.path, stat.S_ISDIR)
        self.key = 'folder:' + str(self.path)

    def read(self, name=FILENAME):
        path = self.path / _name(name)
        try:
            private_path(path, stat.S_ISREG)
            with path.open('rb') as stream:
                raw = _size(stream.read(LIMIT + 1))
        except FileNotFoundError:
            return None, None
        return raw, _hash(raw)

    def write(self, raw, etag, name=FILENAME):
        _size(raw)
        fd = os.open(self.path, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self.read(name)[1] != etag:
                raise Conflict('File changed since read. Reconcile before writing.')
            with tempfile.NamedTemporaryFile(dir=self.path, delete=False) as tmp:
                tmp.write(raw)
                tmp.flush()
                os.fsync(tmp.fileno())
            try:
                os.replace(tmp.name, self.path / name)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        finally:
            os.close(fd)
        return _hash(raw)


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch('[a-zA-Z0-9_!-]{1,500}', value):
        raise ValueError('Provide a Graph drive and item ID.')
    return quote(value, safe='!')


class Graph:
    """Business SharePoint transport. Never send a bearer token to a transfer URL."""
    def __init__(self, drive_id, folder_id, token):
        self.root = 'https://graph.microsoft.com/v1.0/drives/' + _identifier(drive_id) + '/items/'
        self.folder = self.root + _identifier(folder_id) + ':/'
        self.key = 'graph:' + drive_id + ':' + folder_id
        self.token = string(token, 'Delegated Graph token', True, 64000)
        if not self.token.isascii() or any(c.isspace() for c in self.token):
            raise ValueError('Invalid delegated token.')
        self.opener = build_opener(_NoRedirect())

    def _request(self, method, url, body=None, headers=None, missing=False):
        headers = dict(headers or {})
        if url.startswith(self.root):
            headers['Authorization'] = 'Bearer ' + self.token
        else:
            parts = urlsplit(url)
            if (parts.scheme != 'https' or not parts.hostname or parts.port not in (None, 443)
                    or parts.username is not None or not parts.hostname.endswith(('.sharepoint.com', '.up.1drv.com'))):
                raise ValueError('Unexpected Microsoft file transfer destination.')
        try:
            with self.opener.open(Request(url, data=body, headers=headers, method=method), timeout=30) as resp:
                return _size(resp.read(LIMIT + 1))
        except HTTPError as err:
            if err.code == 404 and missing:
                return None
            if err.code in (409, 412):
                raise Conflict('Cloud version changed. Reconcile edits.') from None
            raise ValueError('Microsoft file operation failed (HTTP %d).' % err.code) from None
        except (URLError, OSError):
            raise ValueError('Microsoft file service unavailable. Recheck status before retrying.') from None

    def _metadata(self, name):
        raw = self._request('GET', self.folder + _name(name), missing=True)
        if raw is None:
            return None
        item = json.loads(raw)
        if not isinstance(item, dict) or not item.get('eTag') or 'file' not in item or item.get('name') != name:
            raise ValueError('Expected a versioned file with the exact requested name.')
        return item

    def read(self, name=FILENAME):
        item = self._metadata(name)
        if item is None:
            return None, None
        raw = self._request('GET', item['@microsoft.graph.downloadUrl'])
        if (self._metadata(name) or {}).get('eTag') != item['eTag']:
            raise Conflict('Cloud document changed during download.')
        return raw, item['eTag']

    def write(self, raw, etag, name=FILENAME):
        _size(raw)
        item = self._metadata(name)
        if (item or {}).get('eTag') != etag:
            raise Conflict('Cloud file changed since read.')
        target = self.root + _identifier(item['id']) if item else self.folder + _name(name) + ':'
        headers = {'Content-Type': 'application/json'}
        if item:
            headers['If-Match'] = etag
        options = {'item': {'@microsoft.graph.conflictBehavior': 'replace' if item else 'fail', 'name': name}}
        session = json.loads(self._request('POST', target + '/createUploadSession', encode(options), headers))
        if (self._metadata(name) or {}).get('eTag') != etag:
            raise Conflict('Cloud document changed while opening the upload session.')
        result = json.loads(self._request('PUT', session['uploadUrl'], raw,
            {'Content-Type': 'application/octet-stream', 'Content-Range': 'bytes 0-%d/%d' % (len(raw)-1, len(raw))}))
        if not result.get('eTag') or result.get('name') != name:
            raise ValueError('Upload not confirmed. Verify before retrying.')
        return result['eTag']


def _binding(db):
    db.execute('''CREATE TABLE IF NOT EXISTS cloud_base (
        id INTEGER PRIMARY KEY CHECK(id=1), destination TEXT, rooms TEXT, revision INTEGER,
        digest TEXT, observed_at TEXT)''')
    return db.execute('SELECT * FROM cloud_base WHERE id=1').fetchone()


def _scope(rooms):
    if (not isinstance(rooms, list) or not 1 <= len(rooms) <= 20 or
            not all(isinstance(x, str) and x.strip() == x and x for x in rooms) or len(set(rooms)) != len(rooms)):
        raise ValueError('Select one or more unique room names explicitly.')
    return rooms


def _site(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='site_publication'").fetchone():
        row = db.execute('SELECT config FROM site_publication WHERE id=1').fetchone()
        if row:
            return json.loads(row[0])


def _snapshot(db, rooms, revision):
    from work_engine import export_work
    workspace = json.loads(db.execute('SELECT data FROM workspace WHERE id=1').fetchone()[0])
    if not set(_scope(rooms)) <= set(workspace['rooms']):
        raise ValueError('A selected room is missing from this workspace.')
    projects = []
    for p in workspace['projects']:
        if p['room'] in rooms:
            fields = ('id','name','job_id','room','status','outcome','owner','next_action','due')
            if p['status'] == 'done':
                fields += ('result','evidence')
            projects.append({k:p[k] for k in fields})
    ids = {p['id'] for p in projects}
    roles = {p['job_id'] for p in projects}
    jobs = [j for j in workspace['jobs'] if j['id'] in roles or set(rooms)==set(workspace['rooms'])]
    selected = dict(profile=workspace['profile'], office=workspace['office'], jobs=jobs, rooms=rooms, projects=projects)
    config = _site(db)
    site = None
    if config:
        partial = set(rooms) != set(workspace['rooms'])
        style = validate_style(config.get('style', {}))
        if partial:
            style['introduction'] = ''
        coworkers = [] if partial else config['coworkers']
        for person in coworkers:
            profile_url(person['url'])
        site = dict(project_ids=[pid for pid in config['project_ids'] if pid in ids],
                    coworkers=coworkers, style=style)
    inbox = [dict(row) for row in db.execute('SELECT * FROM inbox ORDER BY id') if row['project_id'] in ids]
    return dict(format=FORMAT, revision=revision, workspace=selected, work=export_work(db, rooms), inbox=inbox, site=site)


def _inspect(db, base):
    if not base:
        return dict(verified=False, dirty=True, transport=None, revision=0, rooms=[], digest=None)
    rooms = json.loads(base['rooms'])
    current = _snapshot(db, rooms, base['revision'])
    dirty = _hash(encode(current)) != base['digest']
    return dict(verified=not dirty and bool(base['observed_at']), dirty=dirty, transport=base['destination'].split(':',1)[0],
                rooms=rooms, destination=base['destination'], revision=base['revision'], digest=base['digest'], observed_at=base['observed_at'])


def status(office):
    with office.db() as db:
        db.execute('BEGIN')
        return _inspect(db, _binding(db))


def _restore_site(db, site, workspace, selected, revision, partial):
    from work_site import TEMPLATE, render
    prior = _site(db)
    if site is None:
        if prior:
            raise Conflict('Cloud site selection was removed. Reconcile it separately.')
        return
    if (not isinstance(site, dict) or not isinstance(site.get('project_ids'), list)
            or not isinstance(site.get('coworkers'), list) or len(site['coworkers']) > 100
            or any(pid not in selected for pid in site['project_ids'])):
        raise ValueError('Invalid cloud site selection.')
    style = validate_style(site['style'])
    for person in site['coworkers']:
        string(person['name'], 'Coworker name', True, 120)
        string(person['role'], 'Role', False, 200)
        profile_url(person['url'])
    template = Path(prior['template']) if prior else TEMPLATE
    projects = {p['id']:p for p in workspace['projects']}
    other = [pid for pid in (prior or {}).get('project_ids', []) if pid in projects and pid not in selected]
    config = dict(site, template=str(template), project_ids=site['project_ids'] + other, style=style)
    if prior and partial:
        config['coworkers'] = prior['coworkers']
        style['introduction'] = prior.get('style', {}).get('introduction', '')
    page = render(template, name=workspace['profile']['name'] or 'Your name',
                  title=workspace['profile']['office_name'] or 'My work',
                  selected=[projects[pid] for pid in config['project_ids']],
                  coworkers=config['coworkers'], style=style)
    db.execute('CREATE TABLE IF NOT EXISTS site_publication (id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL, html TEXT NOT NULL, revision INTEGER NOT NULL)')
    db.execute('INSERT OR REPLACE INTO site_publication VALUES(1,?,?,?)', (json.dumps(config),page,revision))


def _restore(db, doc, initial):
    from work_engine import export_work, restore_work
    current = db.execute('SELECT revision,data FROM workspace WHERE id=1').fetchone()
    local = json.loads(current['data'])
    if initial and (current['revision'] or local != blank() or _site(db) or export_work(db, local['rooms'])
                    or db.execute('SELECT 1 FROM inbox LIMIT 1').fetchone()):
        raise Conflict('Initial recovery requires an empty local workspace.')
    remote = validate(doc['workspace'])
    rooms = remote['rooms']
    ids = {p['id'] for p in remote['projects']}
    old = {p['id']:p for p in local['projects'] if p['room'] in rooms}
    if not initial:
        for pid in old.keys() - ids:
            if any(old[pid][field] for field in ('notes','links','evidence','result')):
                raise Conflict('Refusing to delete a project with private fields. Reconcile first.')
        for project in remote['projects']:
            prior = old.get(project['id'])
            if prior:
                for key in ('notes','links') if project['status']=='done' else ('notes','links','evidence','result'):
                    project[key] = prior[key]
        remote['projects'].extend(p for p in local['projects'] if p['room'] not in rooms)
        remote['rooms'] = rooms + [r for r in local['rooms'] if r not in rooms]
        outside = {p['job_id'] for p in local['projects'] if p['room'] not in rooms}
        remote_jobs = {j['id']:j for j in remote['jobs']}
        for job in local['jobs']:
            if job['id'] in outside and remote_jobs.get(job['id'], job) != job:
                raise Conflict('A role is shared with another room. Reconcile changes manually.')
            if job['id'] not in remote_jobs and len(remote['rooms']) != len(rooms):
                remote['jobs'].append(job)
    clean = validate(remote)
    db.execute('UPDATE workspace SET data=?,revision=revision+1 WHERE id=1', (json.dumps(clean),))
    db.executemany('DELETE FROM inbox WHERE project_id=?', [(pid,) for pid in old])
    if not isinstance(doc['inbox'], list) or len(doc['inbox']) > 100000:
        raise ValueError('Invalid inbox.')
    for item in doc['inbox']:
        if (item['project_id'] not in ids or item['source'] not in ('dot','computer_history','sharepoint','manual')
                or item['decision'] not in ('pending','accepted','dismissed')):
            raise ValueError('Unrecognized or out-of-scope inbox item.')
        for key in ('id','summary','evidence'):
            string(item[key], key, True, 200 if key=='id' else 4000)
        Office._backup_timestamp(item['created'])
        if db.execute('SELECT 1 FROM inbox WHERE id=?', (item['id'],)).fetchone():
            raise Conflict('Duplicate or cross-room inbox ID.')
        db.execute('INSERT INTO inbox VALUES(:id,:source,:project_id,:summary,:evidence,:created,:decision)',item)
    others = {r['id'] for r in export_work(db,[r for r in local['rooms'] if r not in rooms])}
    if any(r['id'] in others for r in doc['work']):
        raise Conflict('Work ID collides with another room.')
    restore_work(db,rooms,doc['work'],clean)
    _restore_site(db,doc['site'],clean,ids,current['revision']+1, len(rooms) != len(clean['rooms']))
    if encode(_snapshot(db,rooms,doc['revision'])) != encode(doc):
        raise ValueError('Workspace has unknown or noncanonical data. Nothing restored.')
    db.execute('INSERT INTO activity(at,kind,summary) VALUES(?,?,?)', (now(),'sync','Workspace pulled'))


def _decode(raw):
    doc = json.loads(_size(raw))
    if (not isinstance(doc,dict) or doc.get('format') != FORMAT or type(doc.get('revision')) is not int
            or not 1 <= doc['revision'] < 2**63 or not isinstance(doc.get('workspace'),dict)):
        raise ValueError('Expected a versioned Persona v2 workspace. Preserve older documents separately.')
    _scope(doc['workspace'].get('rooms'))
    return doc


def sync(office, transport, action, rooms=None):
    """Serialize the read/check/write cycle against local edits. Transport writes require CAS."""
    if action not in ('push','pull','status','prepare','verify'):
        raise ValueError('Choose push, pull, status, prepare or verify.')
    if isinstance(transport,Folder) and (transport.path == office.home or office.home in transport.path.parents):
        raise ValueError('Choose a separate folder outside the local working copy.')
    if rooms is not None:
        _scope(rooms)
    with office.db() as db:
        db.execute('BEGIN IMMEDIATE')
        base = _binding(db)
        local = _inspect(db,base)
        if base and (base['destination'] != transport.key or (rooms and rooms != local['rooms'])):
            raise Conflict('This working copy is bound to a different destination or room scope.')
        raw, etag = transport.read()
        remote = _decode(raw) if raw is not None else None
        digest = _hash(encode(remote)) if remote else None
        unchanged = digest == local['digest']
        if action == 'status':
            if base and unchanged != bool(base['observed_at']):
                local['observed_at'] = now() if unchanged else None
                db.execute('UPDATE cloud_base SET observed_at=? WHERE id=1',(local['observed_at'],))
            return dict(local, verified=bool(remote and unchanged and not local['dirty']),
                        remote_changed=not unchanged, remote_revision=remote['revision'] if remote else None)
        if action == 'pull':
            if not remote:
                raise ValueError('No cloud workspace found.')
            scope = remote['workspace']['rooms']
            if (rooms or local['rooms'] or scope) != scope:
                raise Conflict('Room scope mismatch.')
            if base and (local['dirty'] or (not unchanged and remote['revision'] <= local['revision'])):
                raise Conflict('Local edits or a stale cloud version require reconciliation.')
            if not unchanged:
                try:
                    _restore(db,remote,not base)
                except (KeyError, TypeError, AttributeError, IndexError) as exc:
                    raise ValueError('Invalid cloud records.') from exc
            revision = remote['revision']
        else:
            scope = _scope(rooms or local['rooms'])
            revision = local['revision'] + int(local['dirty'])
            doc = _snapshot(db,scope,revision)
            payload = encode(doc)
            # Never export tokens embedded in common URL/header forms, even in evidence.
            if re.search(rb'(?i)(?:[?&](?:sig|access_token|refresh_token|client_secret)=|Bearer [A-Za-z0-9._~-]{18,}|https?://[^ /:\s]+:[^ /\s]+@)',payload):
                raise ValueError('Possible credential in workspace. Remove or redact before uploading.')
            if action == 'verify':
                if digest != _hash(payload):
                    raise Conflict('Readback does not match the prepared version.')
            else:
                if not unchanged:
                    raise Conflict('Cloud content differs. Pull or reconcile before writing.')
                if action == 'prepare':
                    return dict(document=doc, etag=etag)
                if local['dirty']:
                    transport.write(payload,etag)
                    if transport.read()[0] != payload:
                        raise Conflict('Readback mismatch. Check the uploaded version before retrying.')
                    digest = _hash(payload)
        db.execute('INSERT OR REPLACE INTO cloud_base VALUES(1,?,?,?,?,?)',
                   (transport.key,json.dumps(scope),revision,digest,
                    (base['observed_at'] if base and base['digest'] == digest else None) or now()))
        result = _inspect(db,_binding(db))
    if action=='pull' and remote['site'] and not unchanged:
        from work_site import build
        result['site'] = build(office)
    return result
