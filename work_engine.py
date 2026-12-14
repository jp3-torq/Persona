"""Evidence inbox, work ledger and optional foreground maintenance.

Host connectors supply short, scoped event summaries and evidence references.
No source grants, timers, computer activity or credentials travel with work.
"""
import hashlib
import json
import os
import re
import stat
import time
from datetime import date

from initialize import directory, private_path
from office_store import Conflict, Office, now, string, validate

SOURCES = ('email', 'calendar', 'teams', 'files', 'dev', 'computer_history',
           'dot', 'sharepoint', 'manual')
KINDS = ('project', 'task', 'decision', 'commitment', 'progress')
FIELDS = ('id', 'source', 'room', 'kind', 'project_id', 'project_name',
          'summary', 'evidence', 'owner', 'due', 'next_action')
REQUIRED = ('id', 'source', 'room', 'kind', 'summary', 'evidence')


def _tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS work_events (id TEXT PRIMARY KEY, room TEXT NOT NULL, data TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS work_config (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS work_polls (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')


def _config(db):
    row = db.execute('SELECT data FROM work_config WHERE id=1').fetchone()
    return json.loads(row[0]) if row else dict(sources={}, interval_seconds=300)


def _workspace(db):
    return json.loads(db.execute('SELECT data FROM workspace WHERE id=1').fetchone()[0])


def _configure(db, data, workspace):
    sources = data.get('sources')
    interval = data.get('interval_seconds', 300)
    if type(interval) is not int or not 10 <= interval <= 86400:
        raise ValueError('Choose a polling interval of 10–86400 seconds.')
    if not isinstance(sources, dict) or set(data) - {'sources', 'interval_seconds'}:
        raise ValueError('Specify approved sources and their allowed rooms.')
    for key, rooms in sources.items():
        if (key not in SOURCES or not isinstance(rooms, list) or not rooms
                or any(room not in workspace['rooms'] for room in rooms)):
            raise ValueError('Every source must name supported, existing rooms.')
    cfg = dict(sources=sources, interval_seconds=interval)
    db.execute('INSERT OR REPLACE INTO work_config VALUES (1,?)', (json.dumps(cfg),))
    return cfg


def _event(raw):
    if not isinstance(raw, dict) or set(raw) - set(FIELDS):
        raise ValueError('Only normalized events are supported. Omit raw content.')
    item = {k: string(raw.get(k, 'progress' if k == 'kind' else ''), k, k in REQUIRED,
                      2000 if k in ('summary', 'next_action', 'evidence') else 500) for k in FIELDS}
    if item['source'] not in SOURCES or item['kind'] not in KINDS:
        raise ValueError('Unknown source or work kind.')
    if item['kind'] == 'project' and not item['project_name']:
        raise ValueError('Provide a name for the suggested project.')
    if item['due'] and date.fromisoformat(item['due']).isoformat() != item['due']:
        raise ValueError('Use YYYY-MM-DD for confirmed dates.')
    return item


def _key(item):
    data = json.dumps([item['source'], item['room'], item['id']]).encode()
    return hashlib.sha256(data).hexdigest()


def _allowed(cfg, item, workspace):
    if (item['room'] not in cfg['sources'].get(item['source'], [])
            or item['room'] not in workspace['rooms']):
        raise ValueError('Source is not approved for this room.')


def _normalize(value):
    return ' '.join(value.casefold().split())


def _match(workspace, item):
    projects = workspace['projects']
    if item['project_id']:
        project = next((p for p in projects if p['id'] == item['project_id']), None)
        if not project and item['kind'] == 'project':
            return None
        if not project or project['room'] != item['room']:
            raise ValueError('Unknown or out-of-scope project.')
        if item['project_name'] and _normalize(item['project_name']) != _normalize(project['name']):
            raise Conflict('Project ID and name disagree.')
        return project
    candidates = []
    for project in projects:
        if project['room'] != item['room']:
            continue
        name = _normalize(project['name'])
        if item['project_name']:
            matches = name == _normalize(item['project_name'])
        else:
            matches = re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', _normalize(item['summary']))
        if matches:
            candidates.append(project)
    return candidates[0] if len(candidates) == 1 else None


def _get(db, key):
    row = db.execute('SELECT data FROM work_events WHERE id=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _save(db, row):
    db.execute('INSERT OR REPLACE INTO work_events VALUES (?,?,?)',
               (row['id'], row['event']['room'], json.dumps(row)))


def export_work(db, rooms):
    # Do not promote a read snapshot to a writer during a concurrent backup.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_events'").fetchone():
        return []
    return [json.loads(data) for room, data in db.execute('SELECT room,data FROM work_events ORDER BY id')
            if room in rooms]


def restore_work(db, rooms, records, workspace):
    """Caller owns the transaction. Local grants never come from a snapshot."""
    _tables(db)
    if not isinstance(records, list) or len(records) > 100000:
        raise ValueError('Unsupported work records.')
    ids = set()
    project_rooms = {p['id']: p['room'] for p in workspace['projects']}
    for row in records:
        if not isinstance(row, dict) or set(row) != {
            'id', 'event', 'project_id', 'created', 'decision', 'reviewed_at',
            'completed_at', 'completion_evidence', 'previous_action'
        }:
            raise ValueError('Invalid work record fields.')
        item = _event(row['event'])
        if (item != row['event'] or item['room'] not in rooms or item['room'] not in workspace['rooms']
                or row['id'] != _key(item) or row['id'] in ids):
            raise ValueError('Invalid, duplicate or out-of-scope work record.')
        ids.add(row['id'])
        decision = row['decision']
        if decision not in ('pending', 'accepted', 'dismissed'):
            raise ValueError('Invalid work decision.')
        target = string(row['project_id'], 'Project')
        if (target != row['project_id'] or (target and project_rooms.get(target, item['room']) != item['room'])
                or (decision == 'accepted' and not target)):
            raise ValueError('Invalid work target.')
        string(row['previous_action'], 'Previous action')
        Office._backup_timestamp(row['created'])
        if decision == 'pending':
            if row['reviewed_at'] != '':
                raise ValueError('Pending work cannot have a decision time.')
        else:
            Office._backup_timestamp(row['reviewed_at'])
        if row['completed_at'] != '':
            Office._backup_timestamp(row['completed_at'])
            if decision != 'accepted' or item['kind'] not in ('task', 'commitment'):
                raise ValueError('Invalid work completion.')
            string(row['completion_evidence'], 'Completion evidence', True, 2000)
        elif row['completion_evidence'] != '':
            raise ValueError('Unexpected completion evidence.')
    db.executemany('DELETE FROM work_events WHERE room=?', [(r,) for r in rooms])
    for row in records:
        _save(db, row)


def _discover(db, data, workspace, cfg):
    events = data.get('events')
    if set(data) != {'events'} or not isinstance(events, list) or not 1 <= len(events) <= 500:
        raise ValueError('Supply 1–500 normalized events.')
    added, ids = 0, []
    for raw in events:
        item = _event(raw)
        _allowed(cfg, item, workspace)
        key = _key(item)
        ids.append(key)
        previous = _get(db, key)
        if previous:
            if previous['event'] != item:
                raise Conflict('Source ID reused with changed evidence. Supply a distinct event version.')
            continue
        match = _match(workspace, item)
        row = dict(id=key, event=item, project_id=match['id'] if match else '',
                   created=now(), decision='pending', reviewed_at='', completed_at='',
                   completion_evidence='', previous_action=match['next_action'] if match else '')
        _save(db, row)
        added += 1
    return dict(ids=ids, added=added, duplicates=len(ids)-added)


def _apply(row, workspace, data):
    item = row['event']
    target = string(data.get('project_id', row['project_id']), 'Project')
    if row['project_id'] and target != row['project_id']:
        raise Conflict('A matched proposal cannot be silently reassigned.')
    if item['kind'] == 'project':
        if target or _match(workspace, item) or any(
            p['room'] == item['room'] and _normalize(p['name']) == _normalize(item['project_name'])
            for p in workspace['projects']
        ):
            raise Conflict('Project exists. Dismiss this proposal and submit progress against the existing ID.')
        target = item['project_id'] or 'project-' + row['id'][:24]
        workspace['projects'].append(dict(id=target, name=item['project_name'], room=item['room'],
            outcome=item['summary'], owner=item['owner'], due=item['due'], next_action=item['next_action'],
            status='planned'))
    else:
        project = next((p for p in workspace['projects'] if p['id'] == target and p['room'] == item['room']), None)
        if not project:
            raise Conflict('Choose a current project in this room.')
        if item['next_action']:
            if project['next_action'] != row['previous_action']:
                raise Conflict('The next action changed. Review a fresh proposal.')
            project['next_action'] = item['next_action']
    row['project_id'] = target


def _review(db, action, data, workspace, cfg):
    key = string(data.get('id', ''), 'Work ID', True, 64)
    row = _get(db, key)
    if row is None:
        raise ValueError('Work record not found.')
    item = row['event']
    if action == 'complete':
        if (row['decision'] != 'accepted' or row['completed_at']
                or item['kind'] not in ('task', 'commitment')):
            raise Conflict('Choose an open, accepted task or commitment.')
        row['completed_at'] = now()
        row['completion_evidence'] = string(data.get('evidence',''), 'Completion evidence', True, 2000)
    else:
        if row['decision'] != 'pending' or data.get('decision') not in ('accepted', 'dismissed'):
            raise Conflict('Choose a pending proposal and accept or dismiss it.')
        if data['decision'] == 'accepted':
            _allowed(cfg, item, workspace)
            _apply(row, workspace, data)
            if item['kind'] in ('task', 'commitment'):
                # Two connectors can describe the same outstanding obligation.
                # Preserve both sources, but do not open it twice.
                def obligation(record):
                    event = record['event']
                    return (record['project_id'], _normalize(event['summary']),
                            _normalize(event['owner']), event['due'])
                for prior in export_work(db, [item['room']]):
                    if (prior['decision'] == 'accepted' and not prior['completed_at']
                            and prior['event']['kind'] in ('task', 'commitment')
                            and obligation(prior) == obligation(row)):
                        raise Conflict('An identical obligation is open. Reconcile against '+prior['id'])
        row.update(decision=data['decision'], reviewed_at=now())
    _save(db, row)
    db.execute('UPDATE workspace SET revision=revision+1,data=? WHERE id=1', (json.dumps(validate(workspace)),))
    db.execute('INSERT INTO activity(at,kind,summary) VALUES(?,?,?)',
               (now(), 'work', item['kind'] + ' ' + ('completed' if action == 'complete' else row['decision'])))
    return row


def _once(office):
    """Read only private, atomically deposited batches. Never remove source files."""
    incoming = office.home/'incoming'
    directory(incoming)
    processed = incoming/'processed'
    directory(processed)
    result = dict(added=0, duplicates=0, processed=0, failed=[])
    for path in sorted(incoming.glob('*.json')):
        try:
            private_path(path, stat.S_ISREG)
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size > 2_000_000:
                    raise ValueError('Use a regular file of at most 2 MB.')
                payload = stream.read(2_000_001)
            if len(payload) > 2_000_000:
                raise ValueError('Batches cannot exceed 2 MB.')
            report = run(office, 'discover', json.loads(payload))
            result['added'] += report['added']
            result['duplicates'] += report['duplicates']
            after = path.lstat()
            if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
                raise Conflict('A writer changed this file during processing.')
            path.replace(processed/(hashlib.sha256(payload).hexdigest()+'.json'))
            result['processed'] += 1
        except (ValueError, OSError, RecursionError) as exc:
            result['failed'].append(dict(file=path.name, error=str(exc)))
    with office.db() as db:
        _tables(db)
        check = dict(at=now(), added=result['added'], processed=result['processed'],
                     failed=len(result['failed']), duplicates=result['duplicates'])
        db.execute('INSERT OR REPLACE INTO work_polls VALUES(1,?)', (json.dumps(check),))
    return result


def run(office, action, data):
    if not isinstance(data, dict):
        raise ValueError('Work input must be an object.')
    if action == 'once':
        return _once(office)
    if action == 'watch':
        cycles = data.get('cycles')
        if cycles is not None and (type(cycles) is not int or cycles < 1):
            raise ValueError('Choose a positive cycle count or omit it to run until stopped.')
        count = added = failed = 0
        while cycles is None or count < cycles:
            cfg = run(office, 'status', {})
            if not cfg['sources']:
                raise ValueError('Configure approved sources before watching.')
            report = _once(office)
            count += 1
            added += report['added']
            failed += len(report['failed'])
            if cycles is None or count < cycles:
                time.sleep(cfg['interval_seconds'])
        return dict(cycles=count, added=added, failed=failed, last=report)
    with office.db() as db:
        db.execute('BEGIN IMMEDIATE')
        _tables(db)
        workspace = _workspace(db)
        cfg = _config(db)
        if action == 'configure':
            return _configure(db, data, workspace)
        if action == 'status':
            last = db.execute('SELECT data FROM work_polls WHERE id=1').fetchone()
            return dict(**cfg, incoming=str(office.home/'incoming'), supported_sources=list(SOURCES),
                        last_incoming_poll=json.loads(last[0]) if last else None)
        if action == 'discover':
            return _discover(db, data, workspace, cfg)
        if action in ('review', 'complete'):
            return _review(db, action, data, workspace, cfg)
        if action == 'list':
            room, decision = data.get('room'), data.get('decision')
            if room is not None and room not in workspace['rooms']:
                raise ValueError('Unknown room.')
            if decision is not None and decision not in ('pending', 'accepted', 'dismissed'):
                raise ValueError('Unknown decision.')
            rows = export_work(db, [room] if room else workspace['rooms'])
            if decision:
                rows = [row for row in rows if row['decision'] == decision]
            return dict(items=sorted(rows, key=lambda r:r['created'], reverse=True), total=len(rows))
        raise ValueError('Unknown work action.')
