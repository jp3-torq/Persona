#!/usr/bin/env python3
"""Persona's assistant-facing CLI. Private records, connections, and an optional work site."""
import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from office_store import Office, validate
from connections import Connections


def read_input(path, maximum=2_000_000):
    if path == '-':
        raw = sys.stdin.read(maximum + 1)
    else:
        p = Path(path).expanduser()
        if p.stat().st_size > maximum:
            raise ValueError('Input exceeds the supported size limit.')
        raw = p.read_text(encoding='utf-8')
    if len(raw.encode('utf-8')) > maximum:
        raise ValueError('Input exceeds the supported size limit.')
    return json.loads(raw)


def write_private(path, value):
    from initialize import private_path
    import stat
    if path.exists() or path.is_symlink():
        private_path(path, stat.S_ISREG)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(value)


def cloud_document(state):
    doc = state['workspace']
    data = dict(format='persona-workspace-v1', revision=state['revision'],
                dot='Use this cloud workspace only. Return proposed updates with project ID, summary and evidence for review. Do not edit the workspace directly.',
                profile=doc['profile'], jobs=doc['jobs'], rooms=doc['rooms'],
                projects=[{k:p[k] for k in ('id','name','job_id','room','outcome','status','next_action','owner','due')}
                          for p in doc['projects']])
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'


def interview(office):
    state = office.state()
    doc = state['workspace']
    print('Persona setup — a conversation about your work. Enter keeps an existing answer.')
    print('Answers stay in %s. Skip confidential details you do not want stored.' % office.home)
    prompts = {'name': 'What should I call you?', 'office_name': 'What should your work site be called?',
               'role': 'What do you do?', 'goal': 'What should Persona help you keep track of?',
               'preferences': 'How do you prefer to work? What should stay separate or private?'}
    for key, prompt in prompts.items():
        answer = input(prompt + (' [%s]' % doc['profile'][key] if doc['profile'][key] else '') + '\n> ').strip()
        if answer:
            doc['profile'][key] = answer
        state = office.save(doc, state['revision'])
        doc = state['workspace']
    while input('Add a job or recurring role? [y/N] ').strip().lower() == 'y':
        job = dict(id=str(uuid.uuid4()))
        for key, prompt in [('title','Role title'),('organization','Organization (optional)'),('responsibilities','Responsibilities'),('success','What does good work look like?')]:
            job[key] = input(prompt + ': ').strip()
        doc['jobs'].append(job)
        state = office.save(doc, state['revision'])
        doc = state['workspace']
    while input('Add a project? [y/N] ').strip().lower() == 'y':
        row = dict(id=str(uuid.uuid4()), job_id='', room=doc['rooms'][0], status='planned', links=[])
        for key, prompt in [('name','Project name'),('outcome','Desired outcome'),('owner','Owner'),('next_action','Next action'),('due','Confirmed due date YYYY-MM-DD (optional)')]:
            row[key] = input(prompt + ': ').strip()
        if doc['jobs']:
            for i, job in enumerate(doc['jobs'], 1):
                print('%s. %s' % (i, job['title']))
            choice = input('Associated role number (optional): ').strip()
            if choice:
                row['job_id'] = doc['jobs'][int(choice)-1]['id']
        doc['projects'].append(row)
        state = office.save(doc, state['revision'])
        doc = state['workspace']
    doc['setup_step'] = 2
    office.save(doc, state['revision'])
    print('\nYour interview is saved. Continue with your assistant using assistant/SKILL.md.')
    print('Next: choose SharePoint folder or Graph sign-in; test Dot handoff; supply Computer History status.')
    print('Then choose which projects and coworkers belong on your optional custom site.')
    return dict(saved=True, setup_complete=False, next='connections', home=str(office.home))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, default=Path.home()/'.persona')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    cloud = sub.add_parser('cloud')
    cloud.add_argument('action', choices=['prepare','verify'])
    cloud.add_argument('--input')
    sub.add_parser('interview')
    sub.add_parser('schema')
    setup = sub.add_parser('setup-flow'); setup.add_argument('action', choices=['status','defer','revisit','finish']); setup.add_argument('--step'); setup.add_argument('--reason', default=''); setup.add_argument('--revision', type=int); setup.add_argument('--review-token')
    save = sub.add_parser('save'); save.add_argument('--input', required=True); save.add_argument('--revision', type=int, required=True)
    projects = sub.add_parser('projects'); projects.add_argument('action', choices=['list'])
    for entity in ('project', 'job', 'room'):
        item = sub.add_parser(entity)
        item.add_argument('action', choices=['add', 'update'] if entity != 'room' else ['add'])
        item.add_argument('--input', required=True); item.add_argument('--id'); item.add_argument('--revision', type=int, required=True)
    con = sub.add_parser('connections'); con.add_argument('provider', choices=['help','sharepoint','computer_history']); con.add_argument('action', nargs='?', default='status'); con.add_argument('--input')
    dot = sub.add_parser('dot'); dot.add_argument('action', choices=['prepare','bind-cloud','receipt']); dot.add_argument('--project', action='append', default=[]); dot.add_argument('--input'); dot.add_argument('--cloud-folder')
    capture = sub.add_parser('capture'); capture.add_argument('--input', required=True)
    inbox = sub.add_parser('inbox'); inbox.add_argument('--offset', type=int, default=0); inbox.add_argument('--limit', type=int, default=100); inbox.add_argument('--decision', choices=['pending','accepted','dismissed'])
    restore = sub.add_parser('restore'); restore.add_argument('--input', required=True)
    review = sub.add_parser('review'); review.add_argument('--id', required=True); review.add_argument('--decision', choices=['accepted','dismissed'], required=True)
    site = sub.add_parser('site'); site.add_argument('action', choices=['build','serve']); site.add_argument('--project', action='append'); site.add_argument('--coworkers'); site.add_argument('--port', type=int, default=8765); site.add_argument('--template', type=Path)
    backup = sub.add_parser('backup'); backup.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        office = Office(args.home)
        state = office.state()
        if args.cmd == 'status':
            result = dict(home=str(office.home), **state, connections=Connections(office.home).public_status())
        elif args.cmd == 'cloud':
            folder = Connections(office.home).public_status()['sharepoint'].get('folder_url')
            if not folder:
                raise ValueError('Connect your selected cloud folder first.')
            payload = cloud_document(state)
            result = dict(folder=folder, revision=state['revision'], file='Persona.json')
            if args.action == 'prepare':
                path = office.home/'Persona.json'
                write_private(path, payload)
                result.update(staging_path=str(path), uploaded=False)
            else:
                if not args.input or Path(args.input).resolve() == (office.home/'Persona.json').resolve():
                    raise ValueError('Supply a separate download from the cloud folder.')
                if Path(args.input).read_bytes() != payload.encode('utf-8'):
                    raise ValueError('Cloud copy differs. Reconcile changes before writing.')
                result.update(download_matches=True)
        elif args.cmd == 'setup-flow':
            import setup_flow
            if args.action == 'status': result = setup_flow.status(office)
            elif args.action == 'finish': result = setup_flow.finish(office, args.review_token, args.revision)
            else: result = setup_flow.decide(office, args.step, args.action, args.reason, args.revision)
        elif args.cmd == 'schema':
            from office_store import blank
            result = blank()
        elif args.cmd == 'interview':
            result = interview(office)
        elif args.cmd == 'save':
            result = office.save(read_input(args.input), args.revision)
        elif args.cmd == 'projects':
            result = state['workspace']['projects']
        elif args.cmd in ('project', 'job', 'room'):
            doc = state['workspace']; data = read_input(args.input)
            if args.cmd == 'room':
                doc['rooms'].append(data['name'])
            else:
                key = 'projects' if args.cmd == 'project' else 'jobs'
                if args.action == 'add':
                    if 'id' not in data: data['id'] = str(uuid.uuid4())
                    if args.cmd == 'project':
                        data.setdefault('room', doc['rooms'][0]); data.setdefault('status', 'planned')
                    doc[key].append(data)
                else:
                    row = next((r for r in doc[key] if r['id'] == args.id), None)
                    if not row: raise ValueError('No matching %s.' % args.cmd)
                    if 'id' in data and data['id'] != row['id']: raise ValueError('Stable IDs cannot be changed.')
                    row.update(data)
            result = office.save(doc, args.revision)
        elif args.cmd == 'connections':
            if args.provider == 'help':
                print((Path(__file__).resolve().parent/'docs/CONNECTIONS.md').read_text()); return 0
            con = Connections(office.home)
            result = con.public_status() if args.action == 'status' else con.action(args.provider, args.action, read_input(args.input) if args.input else {})
        elif args.cmd == 'dot':
            from dot_cloud import prepare, bind, receive
            if args.action == 'prepare':
                if not args.cloud_folder: raise ValueError('Dot uses cloud access only. Select --cloud-folder with its SharePoint URL.')
                handoff = prepare(office, args.project, args.cloud_folder)
                path = office.home/'dot-handoff.md'
                write_private(path, handoff.pop('instructions'))
                result = dict(handoff, staging_path=str(path))
            else:
                if not args.input: raise ValueError('Provide the cloud readback or returned receipt with --input.')
                result = bind(office, read_input(args.input)) if args.action == 'bind-cloud' else receive(office, read_input(args.input))
        elif args.cmd == 'capture':
            result = office.propose(read_input(args.input))
        elif args.cmd == 'inbox':
            result = office.inbox_page(args.limit, args.offset, args.decision)
        elif args.cmd == 'restore':
            backup = read_input(args.input, 64_000_000)
            result = office.restore_backup(backup)
            if backup.get('site_config'):
                from work_site import build, TEMPLATE
                config = backup['site_config']
                try:
                    if not isinstance(config, dict): raise ValueError('Invalid site configuration in backup.')
                    result['site'] = build(office, config.get('project_ids', []), config.get('coworkers', []), TEMPLATE)
                    result['site']['note'] = 'Restored with the default template. Reapply any custom design separately.'
                except (ValueError, OSError, TypeError) as exc:
                    result['site'] = dict(updated=False, error=str(exc), note='Office records restored; site must be configured separately.')
        elif args.cmd == 'review':
            result = office.review(dict(id=args.id, decision=args.decision))
        elif args.cmd == 'site':
            from work_site import build, serve
            if args.action == 'serve':
                serve(office, args.port); return 0
            result = build(office, args.project, read_input(args.coworkers) if args.coworkers else None, args.template)
        elif args.cmd == 'backup':
            output = args.output.expanduser().resolve()
            if office.home == output or office.home in output.parents:
                raise ValueError('Choose a backup outside the active workspace.')
            if output.exists(): raise ValueError('Choose a new backup file; existing backups are not replaced.')
            from initialize import destination
            destination(output)  # Never put a private backup inside this source tree.
            snapshot = office.export_backup()
            encoded = json.dumps(snapshot, indent=2)
            if len(encoded.encode('utf-8')) > 64_000_000 or any(len(snapshot[k]) > 100000 for k in ('activity','inbox','handshakes')):
                raise ValueError('This office exceeds JSON backup limits. Use an offline filesystem backup of the private workspace instead.')
            write_private(output, encoded)
            result = dict(path=str(output), contains='Private office records; connection tokens and original files excluded')
        else:
            raise ValueError('Unknown command.')
        from work_site import site_config
        if args.cmd in ('save','project','job','room','review','interview') and site_config(office):
            from work_site import build
            try:
                result['site'] = build(office)
            except (ValueError, OSError) as exc:
                result['site'] = dict(updated=False, error=str(exc), note='Records saved; previous site retained.')
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, TypeError, IndexError, EOFError) as exc:
        print(json.dumps({'error': str(exc)}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
