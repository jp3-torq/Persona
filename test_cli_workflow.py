import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI=Path(__file__).resolve().parent/'persona.py'


class WorkflowTests(unittest.TestCase):
    def test_interview_project_edit_site_backup_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);home=root/'persona'
            def run(*args,stdin=None,target=home):
                result=subprocess.run([sys.executable,'-B',str(CLI),'--home',str(target),*args],input=stdin,text=True,capture_output=True)
                self.assertEqual(result.returncode,0,result.stderr)
                return result.stdout
            replies=['Alex','Alex at work','Designer','Remember outcomes','Keep contexts separate',
                     'y','Designer','Example','Design products','Useful and accessible','n',
                     'y','Website refresh','A clear welcome','Alex','Review draft','','1','n']
            run('interview',stdin='\n'.join(replies)+'\n')
            state=json.loads(run('status'));project=state['workspace']['projects'][0]
            self.assertEqual(project['job_id'],state['workspace']['jobs'][0]['id'])
            self.assertFalse(state['workspace']['setup_complete'])
            run('site','build','--project',project['id'])
            change=root/'change.json';change.write_text(json.dumps({'outcome':'A tested accessible welcome'}))
            run('project','update','--id',project['id'],'--input',str(change),'--revision',str(state['revision']))
            self.assertIn('A tested accessible welcome',(home/'site/index.html').read_text())
            backup=root/'backup.json';run('backup','--output',str(backup))
            restored=root/'restored';run('restore','--input',str(backup),target=restored)
            restored_state=json.loads(run('status',target=restored))
            self.assertEqual(restored_state['workspace']['projects'][0]['outcome'],'A tested accessible welcome')
            self.assertIn('A tested accessible welcome',(restored/'site/index.html').read_text())
            self.assertEqual(restored_state['connections']['sharepoint']['status'],'not_configured')

    def test_repeated_interview_refreshes_existing_selected_site(self):
        with tempfile.TemporaryDirectory() as folder:
            from office_store import Office, blank
            from work_site import build
            home=Path(folder)/'persona';office=Office(home)
            doc=blank();doc['profile'].update(name='Alex',office_name='Old title')
            doc['projects']=[dict(id='one',name='Example project',room='Work',status='active')]
            office.save(doc,0);build(office,['one'])
            result=subprocess.run([sys.executable,'-B',str(CLI),'--home',str(home),'interview'],
                input='\nNew title\n\n\n\nn\nn\n',text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('New title',(home/'site/index.html').read_text())

    def test_interview_interruption_keeps_completed_answers(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)/'persona'
            result=subprocess.run([sys.executable,'-B',str(CLI),'--home',str(home),'interview'],input='Alex\n',text=True,capture_output=True)
            self.assertNotEqual(result.returncode,0)
            result=subprocess.run([sys.executable,'-B',str(CLI),'--home',str(home),'status'],text=True,capture_output=True,check=True)
            self.assertEqual(json.loads(result.stdout)['workspace']['profile']['name'],'Alex')


if __name__=='__main__':unittest.main()
