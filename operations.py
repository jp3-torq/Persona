"""Assistant-facing commands for portable workspaces, cloud exchange and routine maintenance."""
import hashlib
import json
import os
import time
from pathlib import Path
from cloud_workspace import Graph, Folder, sync, status, encode, LIMIT
from office_store import Conflict
from connections import Connections
from initialize import destination
import dot_cloud
import work_engine


def register(sub):
    for name, actions in {
        'cloud':'prepare verify push pull status',
        'work':'configure status discover collect list review complete once watch',
        'profiles':'style export discover import',
        'exchange':'send receive',
        'maintain':'once watch'
    }.items():
        parser = sub.add_parser(name)
        parser.add_argument('action',choices=actions.split())
        parser.add_argument('--input',help='JSON input or - for stdin')
        if name in ('cloud','maintain','exchange'):
            parser.add_argument('--drive')
            parser.add_argument('--folder-id')
        if name in ('cloud','maintain'):
            parser.add_argument('--simulation',type=Path,help='Private offline test folder')
            parser.add_argument('--room',action='append')
        if name=='profiles':
            parser.add_argument('--html',type=Path)
        if name=='exchange':
            parser.add_argument('--project',action='append')
            parser.add_argument('--handshake')


class Host:
    """The host is responsible for resolving the folder and downloading the current file."""
    def __init__(self,office,path):
        folder=Connections(office.home).public_status()['sharepoint'].get('folder_url')
        if not folder:
            raise ValueError('Select and check the exact cloud folder with connect_host.')
        self.key='host:'+dot_cloud.cloud_url(folder).rstrip('/')
        self.path=Path(path) if path else None
        if self.path and self.path.resolve()==(office.home/'Persona.json').resolve():
            raise ValueError('Supply a separate cloud download, not the prepared file.')

    def read(self):
        if not self.path: return None,None
        with self.path.open('rb') as stream:
            raw=stream.read(LIMIT+1)
        if len(raw)>LIMIT: raise ValueError('Cloud workspace exceeds 16 MiB.')
        return raw,hashlib.sha256(raw).hexdigest()


def transport(office,args):
    if args.drive or args.folder_id:
        if getattr(args,'simulation',None): raise ValueError('Choose one transport.')
        return Graph(args.drive,args.folder_id,os.getenv('PERSONA_GRAPH_TOKEN',''))
    if getattr(args,'simulation',None):
        folder=destination(args.simulation)
        if folder==office.home or folder in office.home.parents or office.home in folder.parents:
            raise ValueError('Keep the simulated store separate from the local workspace.')
        return Folder(folder)
    if args.cmd=='cloud':
        if args.action in ('pull','verify') and not args.input:
            raise ValueError('Supply a new independent cloud download with --input.')
        return Host(office,args.input)
    raise ValueError('Select a Graph drive and folder ID.')


def cloud(office,args):
    from persona import write_private
    if args.action=='status' and not (args.drive or args.folder_id or args.input or args.simulation):
        return status(office)
    remote=transport(office,args)
    if isinstance(remote,Host) and args.action=='push':
        raise ValueError('Use prepare, host upload and verify for host-managed storage.')
    if args.action=='prepare':
        packet=sync(office,remote,'prepare',args.room)
        path=office.home/'Persona.json'
        write_private(path,encode(packet['document']).decode())
        return dict(staging_path=str(path),uploaded=False,etag=packet.get('etag'),
                    destination=remote.key,revision=packet['document']['revision'])
    return sync(office,remote,args.action,args.room)


def response_name(handshake):
    from uuid import UUID
    if not handshake or str(UUID(handshake))!=handshake: raise ValueError('Choose an exact handshake ID.')
    return 'Response-'+handshake+'.json'


def send(office,remote,projects):
    folder=json.loads(remote._request('GET',remote.folder[:-2]+'?$select=webUrl,folder'))
    if 'folder' not in folder: raise ValueError('Select a cloud folder.')
    url=dot_cloud.cloud_url(folder['webUrl']).rstrip('/')
    packet=dot_cloud.prepare(office,projects,url)
    hid=packet['handshake_id']
    name='Brief-'+hid+'.md'
    remote.write(packet['instructions'].encode(),None,name)
    raw,_=remote.read(name)
    if raw is None: raise ValueError('Cloud readback missing.')
    bound=dot_cloud.bind(office,dict(handshake_id=hid,file_url=url+'/'+name,content=raw.decode()))
    return dict(bound,response_url=url+'/'+response_name(hid))


def receive(office,remote,hid):
    name=response_name(hid)
    with office.db() as db:
        row=db.execute('SELECT project_ids,returned,expires FROM handshakes WHERE id=?',(hid,)).fetchone()
        if not row or row['expires']<time.time(): raise ValueError('Missing or expired handoff.')
        dot_cloud.tables(db)
        binding=db.execute('SELECT * FROM dot_cloud WHERE handshake_id=?',(hid,)).fetchone()
    if not binding or not binding['readback_at']: raise ValueError('Verify the cloud brief first.')
    folder=json.loads(remote._request('GET',remote.folder[:-2]+'?$select=webUrl,folder'))
    if 'folder' not in folder or folder['webUrl'].rstrip('/')!=binding['folder_url'].rstrip('/'):
        raise ValueError('The response folder must match the brief.')
    raw,_=remote.read(name)
    if raw is None: return dict(status='waiting_for_response')
    if len(raw)>1000000: raise ValueError('Response too large.')
    return accept_response(office,hid,raw)


def accept_response(office,hid,raw):
    packet=json.loads(raw)
    if not isinstance(packet,dict) or set(packet)!={'receipt','updates'} or not isinstance(packet['receipt'],dict) or packet['receipt'].get('handshake_id')!=hid:
        raise ValueError('Response must contain matching receipt and updates.')
    updates=packet['updates']
    if not isinstance(updates,list) or len(updates)>100: raise ValueError('Expected at most 100 updates.')
    with office.db() as db:
        db.execute('BEGIN IMMEDIATE')
        dot_cloud.tables(db)
        row=db.execute('SELECT h.*,c.readback_at FROM handshakes h JOIN dot_cloud c ON h.id=c.handshake_id WHERE h.id=?',(hid,)).fetchone()
        if not row or not row['readback_at'] or row['returned'] or row['expires']<time.time():
            raise ValueError('Handoff missing, unverified, expired or already returned.')
        import secrets
        for key in ('challenge','digest'):
            if not secrets.compare_digest(row[key],str(packet['receipt'].get(key,''))):
                raise ValueError('Invalid response receipt.')
        scope=json.loads(row['project_ids'])
        workspace=json.loads(db.execute('SELECT data FROM workspace WHERE id=1').fetchone()[0])
        rooms={p['id']:p['room'] for p in workspace['projects'] if p['id'] in scope}
        events=[]
        for item in updates:
            if (not isinstance(item,dict) or set(item)-{'id','project_id','kind','summary','evidence','next_action','due','owner'}
                    or item.get('project_id') not in rooms or item.get('kind')=='project'):
                raise ValueError('Updates must reference a selected project only.')
            events.append(dict(item,source='dot',room=rooms[item['project_id']]))
        work_engine._tables(db)
        result=work_engine._discover(db,{'events':events},workspace,work_engine._config(db)) if events else dict(added=0,ids=[])
        from office_store import now
        db.execute('UPDATE handshakes SET returned=? WHERE id=?',(now(),hid))
        db.execute('INSERT INTO activity(at,kind,summary) VALUES(?,?,?)',(now(),'dot','Cloud response received for review'))
    return dict(status='handoff_returned',reader_authenticated=False,review=result)


def maintain(office,remote,settings,rooms):
    from sources import collect
    result={}
    if remote:
        local=status(office)
        if local.get('transport') and not local['dirty']:
            result['pull']=sync(office,remote,'pull',rooms)
        elif not local.get('transport'):
            raise ValueError('Pull or push the initial workspace before enabling maintenance.')
    if settings.get('feeds'): result['feeds']=collect(office,settings['feeds'])
    if settings.get('handshake'):
        if not isinstance(remote,Graph): raise ValueError('Dot requires cloud SharePoint.')
        with office.db() as db:
            previous=db.execute('SELECT returned FROM handshakes WHERE id=?',(settings['handshake'],)).fetchone()
        if previous and previous['returned']:
            result['response']=dict(status='already_returned')
        else:
            result['response']=receive(office,remote,settings['handshake'])
    result['inbox']=work_engine.run(office,'once',{})
    if remote and status(office)['dirty']:
        result['push']=sync(office,remote,'push',rooms)
    return result


def execute(office,args):
    from persona import read_input, write_private
    if args.cmd=='cloud': return cloud(office,args)
    data=read_input(args.input) if args.input else {}
    if not isinstance(data,dict): raise ValueError('Use a JSON object.')
    if args.cmd=='profiles':
        if args.html and args.action!='export': raise ValueError('Use --html for profile exports only.')
        from office_profiles import action,share_page
        result=action(office,args.action,data)
        if args.html:
            path=destination(args.html)
            if path.exists(): raise ValueError('Choose a new HTML file.')
            write_private(path,share_page(result))
        return result
    if args.cmd=='work':
        if args.action=='collect':
            from sources import collect
            return collect(office,data['feeds'])
        return work_engine.run(office,args.action,data)
    if args.cmd=='exchange':
        if args.action=='send' and args.input: raise ValueError('Select projects with --project for exchange send.')
        if args.action=='send': return send(office,transport(office,args),args.project)
        if args.input:
            if not isinstance(data.get('receipt'),dict) or not isinstance(data['receipt'].get('handshake_id'),str):
                raise ValueError('Expected a receipt with a handshake ID.')
            return accept_response(office,data['receipt']['handshake_id'],encode(data))
        return receive(office,transport(office,args),args.handshake)
    remote=transport(office,args) if args.simulation or args.drive or args.folder_id else None
    while True:
        result=maintain(office,remote,data,args.room)
        if args.action=='once': return result
        print(json.dumps(result),flush=True)
        time.sleep(work_engine.run(office,'status',{})['interval_seconds'])
