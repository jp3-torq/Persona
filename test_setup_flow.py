import copy
import tempfile
import unittest
from pathlib import Path
from office_store import Office, Conflict, blank
from setup_flow import status, decide, finish
from work_site import build


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.office=Office(Path(self.tmp.name)/'private')

    def identity(self):
        state=self.office.state();doc=state['workspace']
        doc['profile'].update(name='Alex',role='Designer',goal='Track outcomes',office_name='My work')
        self.office.save(doc,state['revision'])

    def test_cloud_scope(self):
        from persona import cloud_document
        import json
        self.identity()
        state=self.office.state()
        state['workspace']['projects']=[dict.fromkeys(('id','name','job_id','room','outcome','status','next_action','owner','due'),'visible') | {'notes':'private','links':['private'],'evidence':'private'}]
        payload=cloud_document(state)
        self.assertNotIn('private',payload)
        self.assertEqual(json.loads(payload)['projects'][0]['id'],'visible')

    def test_resumes_from_existing_records(self):
        self.assertEqual(status(self.office)['next_question']['step'],'sharepoint')
        decide(self.office,'sharepoint','defer','Local only',0)
        self.assertEqual(status(self.office)['next_question']['step'],'identity')
        self.identity()
        self.assertEqual(status(Office(self.office.home))['next_question']['step'],'jobs')
        state=self.office.state();doc=state['workspace']
        doc['jobs']=[dict(id='role',title='Designer',responsibilities='Design',success='Accessible work')]
        self.office.save(doc,state['revision'])
        self.assertEqual(status(self.office)['next_question']['step'],'projects')

    def test_unconfigured_is_not_deferred_and_revisit_restores_question(self):
        self.assertEqual(status(self.office)['deferred'],[])
        decide(self.office,'sharepoint','defer','Local only',0)
        self.identity();s=status(self.office)
        s=decide(self.office,'jobs','defer','No recurring role to add yet',s['setup_revision'])
        self.assertIn('jobs',s['deferred'])
        self.assertEqual(status(Office(self.office.home))['deferred'],['sharepoint','jobs'])
        s=decide(self.office,'jobs','revisit','',s['setup_revision'])
        self.assertEqual(s['next_question']['step'],'jobs')
        with self.assertRaises(Conflict): decide(self.office,'jobs','defer','Later',0)

    def test_legacy_checkbox_does_not_finish_real_setup(self):
        doc=blank();doc['profile'].update(name='Alex',office_name='My work');doc['setup_complete']=True
        self.office.save(doc,0)
        self.assertEqual(status(self.office)['state'],'in_progress')

    def test_readback_distinguishes_deferred_integrations_and_invalidates_on_change(self):
        self.identity();s=status(self.office)
        for step in ('jobs','projects','sharepoint','computer_history','dot','site','coworkers'):
            s=decide(self.office,step,'defer','User chose to configure later',s['setup_revision'])
        self.assertEqual(s['state'],'ready_for_readback')
        with self.assertRaises(Conflict):finish(self.office,'wrong',s['setup_revision'])
        s=finish(self.office,s['review_token'],s['setup_revision'])
        self.assertEqual(s['state'],'reviewed');self.assertFalse(s['all_connections_checked'])
        state=self.office.state();state['workspace']['profile']['goal']='New goal'
        self.office.save(state['workspace'],state['revision'])
        self.assertEqual(status(self.office)['state'],'ready_for_readback')

    def test_site_selection_and_coworkers_visible_to_assistant(self):
        self.identity();s=self.office.state();doc=s['workspace']
        doc['projects']=[dict(id='one',name='Example project',outcome='Useful outcome',next_action='Review draft',room='Work',status='active')]
        self.office.save(doc,s['revision'])
        build(self.office,['one'],[dict(name='Example colleague',role='Research',url='https://example.com/colleague')])
        s=status(self.office)
        self.assertEqual(s['site']['project_ids'],['one'])
        self.assertEqual(s['site']['coworkers'][0]['name'],'Example colleague')
        checks={c['step']:c for c in s['checks']}
        self.assertEqual(checks['site']['status'],'satisfied');self.assertEqual(checks['coworkers']['status'],'satisfied')

    def test_cannot_skip_identity_or_finish_unresolved(self):
        with self.assertRaises(ValueError):decide(self.office,'identity','defer','Later',0)
        s=status(self.office)
        with self.assertRaises(ValueError):finish(self.office,s['review_token'],s['setup_revision'])
        with self.assertRaises(ValueError):decide(self.office,'dot','defer','',s['setup_revision'])


if __name__=='__main__':unittest.main()
