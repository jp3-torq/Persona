import copy
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from office_store import Office, Conflict, blank, validate
from work_site import build
from persona import main


class OfficeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)/'private'
        self.office = Office(self.home)
        self.doc = blank()
        self.doc['profile'].update(name='Alex', office_name='Alex at work')
        self.doc['jobs'] = [dict(id='role-1',title='Designer',organization='Example',responsibilities='Design useful things',success='Accessible outcomes')]
        self.doc['projects'] = [dict(id='project-1',name='Website refresh',job_id='role-1',room='Work',status='active',outcome='A clearer website',next_action='Private next action',notes='NEVER PUBLISH',owner='Alex',links=['https://example.com/private-source'])]
        self.office.save(self.doc,0)

    def tearDown(self): self.temp.cleanup()

    def test_persists_across_new_process_object_and_conflict(self):
        fresh = Office(self.home)
        self.assertEqual(fresh.state()['workspace']['projects'][0]['name'],'Website refresh')
        with self.assertRaises(Conflict): fresh.save(self.doc,0)
        self.assertEqual(fresh.state()['revision'],1)

    def test_no_done_without_evidence(self):
        self.doc['projects'][0]['status']='done'
        with self.assertRaises(ValueError): self.office.save(self.doc,1)
        self.assertEqual(self.office.state()['revision'],1)
        self.doc['projects'][0].update(result='Published the revised pages',evidence='Release record')
        self.office.save(self.doc,1)
        self.assertEqual(self.office.state()['workspace']['projects'][0]['status'],'done')

    def test_reject_invalid_relationships_links_and_dates(self):
        for patch_values in [dict(job_id='missing'),dict(room='missing'),dict(links=['javascript:alert(1)']),dict(due='tomorrow')]:
            doc=copy.deepcopy(self.doc); doc['projects'][0].update(patch_values)
            with self.assertRaises(ValueError): validate(doc)

    def test_draft_does_not_complete_setup(self):
        self.assertFalse(self.office.state()['workspace']['setup_complete'])

    def test_handoff_scoped_expiring_once_and_no_private_notes(self):
        packet=self.office.handoff(['project-1'])
        self.assertNotIn('NEVER PUBLISH',packet['instructions'])
        self.assertNotIn('https://example.com/private-source',packet['instructions'])
        receipt=json.loads(packet['instructions'].split('## Return this receipt\n\n')[1])
        wrong=dict(receipt,challenge='wrong')
        with self.assertRaises(ValueError): self.office.receipt(wrong)
        self.assertFalse(self.office.receipt(receipt)['reader_authenticated'])
        with self.assertRaises(ValueError): self.office.receipt(receipt)
        packet=self.office.handoff(['project-1'])
        receipt=json.loads(packet['instructions'].split('## Return this receipt\n\n')[1])
        with self.office.db() as db: db.execute('UPDATE handshakes SET expires=0')
        with self.assertRaises(ValueError): self.office.receipt(receipt)

    def test_proposal_idempotent_and_review_does_not_complete(self):
        proposal=dict(id='source:1',source='computer_history',project_id='project-1',summary='A draft was opened',evidence='A source observation')
        self.office.propose(proposal); self.office.propose(proposal)
        self.assertEqual(len(self.office.state()['inbox']),1)
        with self.assertRaises(Conflict): self.office.propose(dict(proposal,summary='Changed'))
        self.office.review(dict(id='source:1',decision='accepted'))
        self.assertEqual(self.office.state()['workspace']['projects'][0]['status'],'active')
        with self.assertRaises(Conflict): self.office.review(dict(id='source:1',decision='accepted'))

    def test_site_projection_and_template_injection(self):
        doc=copy.deepcopy(self.doc)
        doc['projects'][0]['name']='<script>alert(1)</script>{{coworkers}}'
        self.office.save(doc,1)
        report=build(self.office,['project-1'],[dict(name='Morgan',role='Research',url='https://example.com/morgan')])
        page=Path(report['path']).read_text()
        self.assertIn('&lt;script&gt;',page)
        self.assertNotIn('<script>alert',page)
        self.assertIn('{{coworkers}}',page)
        for secret in ['NEVER PUBLISH','Private next action','https://example.com/private-source']:
            self.assertNotIn(secret,page)
        self.assertIn('https://example.com/morgan',page)
        self.assertFalse(report['published'])
        self.assertEqual(Path(report['path']).stat().st_mode & 0o777,0o600)

    def test_site_empty_by_default_and_rebuild(self):
        report=build(self.office)
        self.assertNotIn('Website refresh',Path(report['path']).read_text())
        build(self.office,['project-1'])
        doc=copy.deepcopy(self.doc);doc['projects'][0]['outcome']='Updated outcome'
        self.office.save(doc,1); report=build(self.office)
        self.assertIn('Updated outcome',Path(report['path']).read_text())

    def test_site_rejects_bad_coworker_and_keeps_previous(self):
        report=build(self.office,['project-1'])
        old=Path(report['path']).read_text()
        with self.assertRaises(ValueError): build(self.office,coworkers=[dict(name='Someone',url='javascript:alert(1)')])
        self.assertEqual(Path(report['path']).read_text(),old)

    def test_site_symlink_denied(self):
        target=self.home/'site'; target.symlink_to(Path(self.temp.name))
        result = build(self.office,['project-1'])
        self.assertIn('export_error', result)

    def test_cli_update_rebuilds_selected_site(self):
        report=build(self.office,['project-1'])
        changes=self.home/'update.json';changes.write_text(json.dumps(dict(outcome='Updated through assistant')))
        with patch('builtins.print'):
            self.assertEqual(main(['--home',str(self.home),'project','update','--id','project-1','--input',str(changes),'--revision','1']),0)
        self.assertIn('Updated through assistant',Path(report['path']).read_text())

    def test_backup_no_credentials_and_no_overwrite(self):
        out=Path(self.temp.name)/'backup.json'
        (self.home/'connections-secrets.json').write_text('TOKEN_SENTINEL')
        with patch('builtins.print'):
            self.assertEqual(main(['--home',str(self.home),'backup','--output',str(out)]),0)
            self.assertEqual(main(['--home',str(self.home),'backup','--output',str(out)]),1)
        self.assertNotIn('TOKEN_SENTINEL',out.read_text())
        self.assertEqual(json.loads(out.read_text())['workspace']['profile']['name'],'Alex')

    def test_private_home_and_database(self):
        self.assertEqual(self.home.stat().st_mode & 0o777,0o700)
        self.assertEqual(self.office.path.stat().st_mode & 0o777,0o600)
        other=Path(self.temp.name)/'link'; other.symlink_to(self.home)
        with self.assertRaises(ValueError): Office(other)


if __name__=='__main__': unittest.main()
