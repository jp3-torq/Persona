#!/usr/bin/env python3
"""Local task ledger. All output is JSON; no tasks are executed by this program."""
import argparse
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

STATES = ('open', 'active', 'waiting', 'done', 'cancelled')


class LedgerError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def connect(path):
    db = sqlite3.connect(path, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS tasks (
      id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
      original_request TEXT NOT NULL, title TEXT NOT NULL,
      objective TEXT NOT NULL, scope TEXT NOT NULL, source TEXT NOT NULL,
      next_action TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open'
        CHECK(state IN ('open','active','waiting','done','cancelled')),
      result TEXT, evidence TEXT, version INTEGER NOT NULL DEFAULT 1,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      CHECK(state != 'done' OR (length(trim(result)) > 0 AND
          length(trim(evidence)) > 0 AND result IS NOT NULL AND evidence IS NOT NULL))
    );
    CREATE TABLE IF NOT EXISTS events (
      sequence INTEGER PRIMARY KEY AUTOINCREMENT,
      task_id TEXT NOT NULL REFERENCES tasks(id), timestamp TEXT NOT NULL,
      kind TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL
    );
    ''')
    database_path = db.execute('PRAGMA database_list').fetchone()['file']
    if database_path:
        os.chmod(database_path, 0o600)
    return {'initialized': True}


def nonempty(value, field):
    if not isinstance(value, str) or not value.strip():
        raise LedgerError(field + ' must be nonempty')
    return value


def show(db, task_id):
    row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    if row is None:
        raise LedgerError('task not found: ' + task_id)
    result = dict(row)
    result.pop('original_request')
    return result


def audit(db, task_id, kind, version, data, timestamp):
    db.execute('INSERT INTO events(task_id,timestamp,kind,version,data) VALUES(?,?,?,?,?)',
               (task_id, timestamp, kind, version, json.dumps(data, sort_keys=True)))


def add(db, request_id, title, objective, scope, source, next_action):
    fields = dict(title=title, objective=objective, scope=scope,
                  source=source, next_action=next_action)
    for key, value in dict(request_id=request_id, **fields).items():
        nonempty(value, key)
    original = json.dumps(fields, sort_keys=True)
    db.execute('BEGIN IMMEDIATE')
    try:
        prior = db.execute('SELECT id,original_request FROM tasks WHERE request_id=?',
                           (request_id,)).fetchone()
        if prior:
            if prior['original_request'] != original:
                raise LedgerError('request-id already used with different contents')
            result = show(db, prior['id'])
        else:
            task_id, timestamp = str(uuid.uuid4()), now()
            db.execute('''INSERT INTO tasks(id,request_id,original_request,title,objective,
              scope,source,next_action,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
              (task_id, request_id, original, title, objective, scope, source,
               next_action, timestamp, timestamp))
            result = show(db, task_id)
            audit(db, task_id, 'created', 1, result, timestamp)
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise


def update(db, task_id, expected_version, *, state=None, next_action=None,
           result=None, evidence=None, title=None, objective=None):
    changes = {k: v for k, v in dict(state=state, next_action=next_action,
                                    title=title, objective=objective,
                                    result=result, evidence=evidence).items() if v is not None}
    if not changes:
        raise LedgerError('provide at least one change')
    if state is not None and state not in STATES:
        raise LedgerError('invalid state')
    for key, value in changes.items():
        nonempty(value, key)
    db.execute('BEGIN IMMEDIATE')
    try:
        old = show(db, task_id)
        if old['version'] != expected_version:
            raise LedgerError('stale version: current version is ' + str(old['version']))
        if old['state'] == 'done' and state in (None, 'done') and ('result' in changes or 'evidence' in changes):
            raise LedgerError('reopen the task before changing completion result or evidence')
        if old['state'] == 'done' and state in ('open', 'active', 'waiting', 'cancelled'):
            changes.update(result=None, evidence=None)
        if state == 'done' and old['state'] != 'done':
            nonempty(result, 'fresh result for completion')
            nonempty(evidence, 'fresh evidence for completion')
        merged = dict(old, **changes)
        if merged['state'] == 'done':
            nonempty(merged['result'], 'result for done task')
            nonempty(merged['evidence'], 'evidence for done task')
        timestamp = now()
        assignments = ','.join(k + '=?' for k in changes)
        db.execute('UPDATE tasks SET ' + assignments +
                   ',version=version+1,updated_at=? WHERE id=?',
                   (*changes.values(), timestamp, task_id))
        updated = show(db, task_id)
        audit(db, task_id, 'updated', updated['version'],
              {'changes': changes, 'previous_version': old['version']}, timestamp)
        db.commit()
        return updated
    except BaseException:
        db.rollback()
        raise


def list_tasks(db, scope=None, state=None, unfinished=False):
    clauses, values = [], []
    if unfinished:
        clauses.append("state IN ('open','active','waiting')")
    for key, value in (('scope', scope), ('state', state)):
        if value is not None:
            clauses.append(key + '=?')
            values.append(value)
    query = 'SELECT id FROM tasks'
    if clauses:
        query += ' WHERE ' + ' AND '.join(clauses)
    query += ' ORDER BY created_at,id'
    return [show(db, row['id']) for row in db.execute(query, values).fetchall()]


def events(db, task_id=None, scope=None):
    if task_id is None and scope is None:
        raise LedgerError('specify a task id or exact scope for event history')
    if task_id is not None:
        task = show(db, task_id)
        if scope is not None and task['scope'] != scope:
            raise LedgerError('task not found in requested scope')
    clauses, values = [], []
    if task_id is not None:
        clauses.append('events.task_id=?')
        values.append(task_id)
    if scope is not None:
        clauses.append('tasks.scope=?')
        values.append(scope)
    query = 'SELECT events.* FROM events JOIN tasks ON tasks.id=events.task_id'
    if clauses:
        query += ' WHERE ' + ' AND '.join(clauses)
    rows = db.execute(query + ' ORDER BY events.sequence', values).fetchall()
    return [dict(dict(row), data=json.loads(row['data'])) for row in rows]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=Path.home() / '.personal-system' / 'tasks.sqlite3',
                        help='SQLite database path (default ~/.personal-system/tasks.sqlite3)')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('init')
    create = sub.add_parser('add')
    create.add_argument('--input-json', help='JSON object file; keys use underscores')
    for field in ('request-id', 'title', 'objective', 'scope', 'source', 'next-action'):
        create.add_argument('--' + field)
    listing = sub.add_parser('list')
    listing.add_argument('--scope')
    listing.add_argument('--state', '--status', dest='state', choices=STATES)
    listing.add_argument('--unfinished', action='store_true',
                         help='Return recorded open, active, and waiting tasks')
    view = sub.add_parser('show')
    view.add_argument('id')
    edit = sub.add_parser('update')
    edit.add_argument('id')
    edit.add_argument('--input-json', help='JSON object file; keys use underscores')
    edit.add_argument('--expected-version', type=int)
    edit.add_argument('--state', '--status', dest='state', choices=STATES)
    for field in ('next-action', 'result', 'evidence', 'title', 'objective'):
        edit.add_argument('--' + field)
    history = sub.add_parser('events')
    history.add_argument('--id')
    history.add_argument('--scope', help='Exact scope; required when --id is omitted')
    args = vars(parser.parse_args(argv))
    path, command = args.pop('db'), args.pop('command')
    path = path.expanduser()
    if path.is_symlink() or path.parent.is_symlink():
        print(json.dumps({'error': 'refusing symlinked database or data directory'}))
        return 1
    if command != 'init' and not path.is_file():
        print(json.dumps({'error': 'database does not exist; run init first'}))
        return 1
    db = None
    try:
        if command in ('add', 'update'):
            input_path = args.pop('input_json')
            if input_path:
                payload = json.loads(Path(input_path).read_text(encoding='utf-8'))
                allowed = set(args) - {'id'}
                if not isinstance(payload, dict) or set(payload) - allowed:
                    raise LedgerError('input JSON must be an object with supported fields only')
                for key, value in payload.items():
                    if args[key] is not None:
                        raise LedgerError('field supplied both by CLI and JSON: ' + key)
                    args[key] = value
            if command == 'add':
                for key, value in args.items():
                    nonempty(value, key)
            elif type(args['expected_version']) is not int or args['expected_version'] < 1:
                raise LedgerError('expected_version must be a positive integer')
        if command == 'init':
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.touch(mode=0o600, exist_ok=True)
        db = connect(path)
        if command == 'init':
            output = init(db)
        elif command == 'add':
            output = add(db, **args)
        elif command == 'list':
            output = list_tasks(db, **args)
        elif command == 'show':
            output = show(db, args['id'])
        elif command == 'events':
            output = events(db, args['id'], args['scope'])
        else:
            args['task_id'] = args.pop('id')
            output = update(db, **args)
        print(json.dumps(output, ensure_ascii=False))
        return 0
    except (LedgerError, sqlite3.Error, OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}))
        return 1
    finally:
        if db is not None:
            db.close()


if __name__ == '__main__':
    sys.exit(main())
