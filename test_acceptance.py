"""Exercise a clean checkout entirely with fictional users and simulated providers."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from office_store import Office, now, blank
from cloud_workspace import encode
from operations import send, receive, response_name
from sources import collect
from work_engine import run
from install import install


class ExampleDrive:
    folder='https://graph.microsoft.com/v1.0/drives/demo/items/folder:/'
    url='https://example.sharepoint.com/sites/demo/Documents/Briefs'

    def __init__(self):
        self.files={}

    def _request(self,method,url):
        assert method=='GET' and '/items/folder?' in url
        return encode(dict(webUrl=self.url,folder={}))

    def read(self,name):
        return self.files.get(name),None

    def write(self,raw,etag,name):
        assert name not in self.files and etag is None
        self.files[name]=raw


class Journey(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name).resolve()
        self.a=self.root/'a'
        self.b=self.root/'b'
        self.cli=Path(__file__).resolve().parent/'persona.py'

    def command(self,*argv,home=None,data=None,fail=False):
        cmd=[sys.executable,'-B',str(self.cli),'--home',str(home or self.a),*map(str,argv)]
        if data is not None: cmd+=['--input','-']
        process=subprocess.run(cmd,input=json.dumps(data),text=True,capture_output=True)
        if fail:
            self.assertNotEqual(process.returncode,0)
            return process.stderr
        self.assertEqual(process.returncode,0,process.stderr)
        return json.loads(process.stdout)

    def setup_user(self):
        doc=blank()
        doc.update(rooms=['Work'],jobs=[dict(id='ops',title='Operations',responsibilities='Run pilots',success='Reviewed trials')])
        doc['profile'].update(name='Alex',office_name='Studio',role='Lead',goal='Track trials')
        doc['projects']=[dict(id='alpha',job_id='ops',room='Work',name='Orchard',outcome='Trial report',
                              next_action='Plan trial',notes='LOCAL_ONLY',status='active')]
        self.command('save','--revision',0,data=doc)
        self.command('work','configure',data={'sources':{x:['Work'] for x in ('email','teams','calendar','files','dev','dot')}})

    def test_complete_journey(self):
        self.assertEqual(self.command('setup-flow','status')['next_question']['step'],'sharepoint')
        self.setup_user()
        url='https://example.sharepoint.com/sites/demo/Documents/Office'
        self.command('connections','sharepoint','connect_host',data=dict(folder_url=url,reported_at=now(),
                      operation='list_folder_items',succeeded=True,item_count=0,truncated=False))
        self.assertEqual(self.command('setup-flow','status')['next_question']['step'],'sharepoint')
        event=dict(id='mail-1',room='Work',source='email',kind='task',summary='Orchard draft',evidence='Message 1')
        task=self.command('work','discover',data=dict(events=[event]))['ids'][0]
        self.command('work','review',data=dict(id=task,decision='accepted'))
        self.command('work','complete',data=dict(id=task,evidence='Draft 2'))
        self.command('site','build','--project','alpha')
        self.command('profiles','style',data=dict(theme='ocean',layout='list'))
        peer=blank()
        peer['profile']['name']='Morgan'
        self.command('save','--revision',0,data=peer,home=self.b)
        coworker=self.command('profiles','export',home=self.b,data=dict(url='https://example.com/morgan',project_ids=[]))
        self.command('profiles','import',data=dict(profiles=[coworker],approved_urls=[coworker['url']]))
        staged=self.command('cloud','prepare','--room','Work')
        self.assertFalse(staged['uploaded'])
        download=self.root/'download.json'
        download.write_bytes(Path(staged['staging_path']).read_bytes())
        self.assertNotIn('LOCAL_ONLY',download.read_text())
        self.command('cloud','verify','--room','Work','--input',download)
        machine=self.root/'machine2'
        self.command('connections','sharepoint','connect_host',home=machine,data=dict(folder_url=url,
                     reported_at=now(),operation='list_folder_items',succeeded=True,item_count=1,truncated=False))
        self.command('cloud','pull','--input',download,home=machine)
        self.assertIn('Morgan',(machine/'site/index.html').read_text())
        self.assertEqual(self.command('work','list',home=machine)['items'][0]['completion_evidence'],'Draft 2')
        self.assertEqual(self.command('work','status',home=machine)['sources'],{})
        self.assertEqual(self.command('setup-flow','status')['next_question']['step'],'computer_history')
        self.command('setup-flow','defer','--step','computer_history','--reason','Test user opted out','--revision',0)
        drive=ExampleDrive()
        office=Office(self.a)
        packet=send(office,drive,['alpha'])
        hid=packet['handshake_id']
        self.assertEqual(receive(office,drive,hid)['status'],'waiting_for_response')
        brief=drive.files['Brief-'+hid+'.md'].decode()
        self.assertNotIn('LOCAL_ONLY',brief)
        receipt=json.loads(brief.split('## Return this receipt\n\n')[1])
        update=dict(id='step-1',project_id='outside',summary='Trial ready',evidence='Trial notes',next_action='Review trial')
        drive.files[response_name(hid)]=encode(dict(receipt=receipt,updates=[update]))
        with self.assertRaises(ValueError): receive(office,drive,hid)
        update['project_id']='alpha'
        drive.files[response_name(hid)]=encode(dict(receipt=receipt,updates=[update]))
        returned=receive(office,drive,hid)
        self.assertFalse(returned['reader_authenticated'])
        with self.assertRaises(ValueError): receive(office,drive,hid)
        self.assertEqual(self.command('projects','list')[0]['next_action'],'Plan trial')
        self.command('work','review',data=dict(id=returned['review']['ids'][0],decision='accepted'))
        self.assertEqual(self.command('projects','list')[0]['next_action'],'Review trial')
        self.assertTrue(self.command('cloud','status')['dirty'])
        self.command('cloud','prepare','--input',download)
        download.write_bytes(Path(staged['staging_path']).read_bytes())
        self.command('cloud','verify','--input',download)
        self.command('cloud','pull','--input',download,home=machine)
        self.assertEqual(self.command('projects','list',home=machine)[0]['next_action'],'Review trial')
        setup=self.command('setup-flow','status')
        self.assertEqual(setup['state'],'ready_for_readback')
        reviewed=self.command('setup-flow','finish','--revision',setup['setup_revision'],'--review-token',setup['review_token'])
        self.assertEqual(reviewed['state'],'reviewed')
        self.command('connections','sharepoint','connect_host',data=dict(folder_url=url+'2',reported_at=now(),
                     operation='list_folder_items',succeeded=True,item_count=0,truncated=False))
        self.assertEqual(self.command('setup-flow','status')['next_question']['step'],'sharepoint')

    def test_scoped_reads_and_maintenance(self):
        self.setup_user()
        office=Office(self.a)
        feeds=[dict(source='email',folder='inbox'),dict(source='teams',team='t',channel='c'),
               dict(source='files',drive='d',folder='f'),dict(source='calendar',calendar='example'),
               dict(source='dev',owner='example',repo='demo')]
        def fetch(url,token):
            row=dict(id='one',name='Orchard',body='EXCLUDED')
            return ([row] if 'api.github.com' in url else {'value':[row]}),True
        for spec in feeds: spec['room']='Work'
        with self.assertRaises(ValueError):
            collect(office,[dict(feeds[0],room='Personal')],lambda *a:self.fail('Read outside approved room'))
        self.assertTrue(all(f['truncated'] for f in collect(office,feeds,fetch)['feeds']))
        self.assertEqual(sum(f['result']['duplicates'] for f in collect(office,feeds,fetch)['feeds']),5)
        self.assertNotIn('EXCLUDED',json.dumps(run(office,'list',{})))
        simulation=self.root/'sim'
        self.command('cloud','push','--simulation',simulation,'--room','Work')
        self.assertEqual(self.command('setup-flow','status')['next_question']['step'],'sharepoint')
        folder=self.a/'incoming'
        folder.mkdir(mode=0o700,exist_ok=True)
        batch=folder/'events.json'
        batch.write_text(json.dumps({'events':[dict(id='review',source='teams',room='Work',summary='Orchard review',evidence='Chat')]}))
        batch.chmod(0o600)
        report=self.command('maintain','once','--simulation',simulation)
        self.assertEqual(report['inbox']['added'],1)
        self.assertTrue(report['push']['verified'])
        self.assertEqual(len(json.loads((simulation/'Persona.json').read_text())['work']),6)

    def test_install_and_reinstall(self):
        import release_package
        import shutil
        source=self.root/'src'
        for name in release_package.FILES:
            dst=source/name
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(self.cli.parent/name,dst)
        root=self.root/'app'
        package=release_package.build_package(source,'one.zip')
        installed=install(package['path'],root,package['sha256'])
        self.cli=Path(installed['cli'])
        self.setup_user()
        with self.assertRaises(ValueError): install(package['path'],root,'incorrect')
        with (source/'README.md').open('a') as notes: notes.write('Fixture upgrade')
        new=install(release_package.build_package(source,'two.zip')['path'],root)
        self.assertEqual(new['previous'],installed['version'])
        self.assertEqual(self.command('projects','list')[0]['name'],'Orchard')
        self.assertEqual(install(package['path'],root)['previous'],new['version'])
