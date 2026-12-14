from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from office_store import Office, Conflict
from cloud_workspace import Folder, Graph, encode, status, sync
from work_site import build, site_config


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.first = Office(root / 'a')
        self.second = Office(root / 'b')
        self.folder = Folder(root / 'remote')
        doc = self.first.state()['workspace']
        doc['profile']['name'] = 'Avery'
        doc['jobs'] = [dict(id='role',title='Designer'),dict(id='other',title='SECRET')]
        doc['projects'] = [dict(id='p1',name='Website',job_id='role',room='Work',notes='SECRET'),
                           dict(id='p2',name='SECRET',job_id='other',room='Personal')]
        self.first.save(doc,0)
        self.first.propose(dict(id='one',project_id='p1',source='dot',summary='Review',evidence='Evidence'))
        self.first.propose(dict(id='two',project_id='p2',source='manual',summary='SECRET',evidence='Evidence'))

    def edit(self, office, name):
        state = office.state()
        state['workspace']['projects'][0]['name'] = name
        office.save(state['workspace'],state['revision'])

    def test_resume_scoped_records_and_refresh_site(self):
        build(self.first,['p1','p2'],[dict(name='SECRET',url='https://example.com/profile')],
              style={'theme':'ink','introduction':'SECRET'})
        with self.assertRaises(ValueError):
            sync(self.first,self.folder,'push')
        sync(self.first,self.folder,'push',['Work'])
        self.assertNotIn(b'SECRET',self.folder.read()[0])
        self.assertTrue(sync(self.second,self.folder,'pull')['verified'])
        self.assertEqual(site_config(self.second)['project_ids'],['p1'])
        self.assertEqual(self.second.state()['inbox_total'],1)
        self.edit(self.second,'Renamed')
        self.assertTrue(status(self.second)['dirty'])
        self.assertEqual(sync(self.second,self.folder,'push')['revision'],2)
        self.assertTrue(sync(self.first,self.folder,'status')['remote_changed'])
        self.assertFalse(status(self.first)['verified'])
        sync(self.first,self.folder,'pull')
        projects = self.first.state()['workspace']['projects']
        self.assertEqual(projects[0]['name'],'Renamed')
        self.assertEqual(projects[0]['notes'],'SECRET')
        self.assertEqual(projects[1]['name'],'SECRET')
        self.assertEqual(self.first.state()['inbox_total'],2)
        self.assertEqual(site_config(self.first)['coworkers'][0]['name'],'SECRET')
        self.assertIn('Renamed',(self.first.home/'site/index.html').read_text())

    def test_credential_like_reference_blocked(self):
        self.first.propose(dict(id='three',project_id='p1',source='dot',summary='Review',
                                evidence='https://example.org/file?access_token=example'))
        with self.assertRaises(ValueError):
            sync(self.first,self.folder,'push',['Work'])
        self.assertIsNone(self.folder.read()[0])

    def test_no_lost_update(self):
        sync(self.first,self.folder,'push',['Work'])
        sync(self.second,self.folder,'pull')
        self.edit(self.first,'From A')
        self.edit(self.second,'From B')
        sync(self.first,self.folder,'push')
        for action in ('push','pull','verify'):
            with self.assertRaises(Conflict):
                sync(self.second,self.folder,action)
        self.assertIn(b'From A',self.folder.read()[0])
        self.assertEqual(self.second.state()['workspace']['projects'][0]['name'],'From B')

    def test_manual_handoff_verification_and_rejection(self):
        prep = sync(self.first,self.folder,'prepare',['Work'])
        self.assertFalse(status(self.first)['verified'])
        prep['document']['workspace']['projects'][0]['notes']='hidden'
        self.folder.write(encode(prep['document']),None)
        with self.assertRaises(Conflict):
            sync(self.first,self.folder,'verify',['Work'])
        with self.assertRaises(ValueError):
            sync(self.second,self.folder,'pull')
        self.assertEqual(self.second.state()['revision'],0)
        self.assertEqual(self.second.state()['inbox_total'],0)

    def test_folder_cas_and_path_bounds(self):
        self.folder.write(b'one',None)
        with self.assertRaises(Conflict):
            self.folder.write(b'two',None)
        with self.assertRaises(ValueError):
            self.folder.read('../secret.json')
        self.assertEqual(self.folder.read()[0],b'one')

    def test_graph_conditional_and_no_token_on_transfer(self):
        graph=Graph('drive','folder','synthetic')
        graph.opener=Mock()
        records=[dict(eTag='old',id='file',file={},name='Persona.json'),
                 dict(uploadUrl='https://example.sharepoint.com/upload'),
                 dict(eTag='old',id='file',file={},name='Persona.json'),
                 dict(eTag='new',name='Persona.json')]
        graph.opener.open.return_value.__enter__ = Mock()
        graph.opener.open.return_value.__exit__ = Mock(return_value=False)
        graph.opener.open.return_value.__enter__.return_value.read.side_effect=[encode(rec) for rec in records]
        self.assertEqual(graph.write(b'{}','old'),'new')
        calls=graph.opener.open.call_args_list
        self.assertEqual(calls[1].args[0].get_header('If-match'),'old')
        self.assertIsNone(calls[-1].args[0].get_header('Authorization'))
        with self.assertRaises(ValueError):
            graph._request('GET','https://example.org/file')
