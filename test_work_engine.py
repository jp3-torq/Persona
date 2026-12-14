import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office_store import Conflict, Office, blank
from work_engine import SOURCES, export_work, restore_work, run


class WorkTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.office = Office(Path(t.name)/'office')
        self.doc = blank()
        self.doc['projects'] = [dict(id='web', name='Website refresh', room='Work', status='active'),
                                dict(id='secret', name='Private', room='Personal')]
        self.office.save(self.doc,0)
        self.event = dict(id='issue-1', room='Work', source='dev', kind='task',
                          summary='Website refresh needs accessibility review', evidence='issues/1')
        run(self.office, 'configure', dict(sources={source:['Work'] for source in SOURCES}))

    def discover(self, *events):
        return run(self.office, 'discover', dict(events=list(events)))

    def accept(self, key, **extra):
        return run(self.office, 'review', dict(id=key, decision='accepted', **extra))

    def test_batch_is_atomic_approved_and_replay_safe(self):
        for patch_event in (dict(room='Personal'), dict(source='unauthorized'), dict(project_id='secret'),
                            dict(evidence=''), dict(body='raw'), dict(due='tomorrow')):
            with self.assertRaises(ValueError):
                self.discover(self.event, dict(self.event, id='bad', **patch_event))
            self.assertEqual(run(self.office,'list',{})['total'], 0)
        result = self.discover(self.event)
        replay = self.discover(self.event)
        self.assertEqual(replay['ids'], result['ids'])
        self.assertEqual(replay['duplicates'], 1)
        with self.assertRaises(Conflict):
            self.discover(dict(self.event, summary='Edited'))

    def test_task_review_and_completion_are_separate_from_project_status(self):
        key = self.discover(dict(self.event, next_action='Test contrast'))['ids'][0]
        self.assertEqual(self.office.state()['workspace']['projects'][0]['next_action'], '')
        item = self.accept(key)
        self.assertEqual(item['project_id'],'web')
        with self.assertRaises(Conflict): self.accept(key)
        with self.assertRaises(ValueError): run(self.office,'complete',dict(id=key))
        run(self.office,'complete',dict(id=key,evidence='report/2'))
        with self.assertRaises(Conflict): run(self.office,'complete',dict(id=key,evidence='again'))
        project = self.office.state()['workspace']['projects'][0]
        self.assertEqual(project['next_action'], 'Test contrast')
        self.assertEqual(project['status'], 'active')
        self.assertEqual(run(Office(self.office.home),'list',{})['items'][0]['completion_evidence'],'report/2')

    def test_reconcile_before_editing(self):
        key = self.discover(dict(self.event,next_action='Do A'))['ids'][0]
        self.doc['projects'][0]['next_action'] = 'Do B'
        self.office.save(self.doc, self.office.state()['revision'])
        with self.assertRaises(Conflict): self.accept(key)
        self.assertEqual(run(self.office,'review',dict(id=key,decision='dismissed'))['decision'],'dismissed')

    def test_same_obligation_from_two_sources_does_not_duplicate_work(self):
        first, second = self.discover(self.event, dict(self.event, source='teams', kind='commitment',
                                                       evidence='messages/2'))['ids']
        self.accept(first)
        with self.assertRaises(Conflict):
            self.accept(second)
        self.assertEqual(run(self.office, 'list', dict(decision='pending'))['items'][0]['id'], second)

    def test_project_discovery_rejects_duplicate_and_assignment_is_bounded(self):
        proposal = dict(self.event, kind='project', project_name='Book index', next_action='Read')
        key = self.discover(proposal)['ids'][0]
        target = self.accept(key)['project_id']
        self.assertEqual(self.office.state()['workspace']['projects'][-1]['status'],'planned')
        other = self.discover(dict(proposal, source='files', project_name='BOOK INDEX'))['ids'][0]
        with self.assertRaises(Conflict): self.accept(other)
        for kind in ('decision','commitment','progress'):
            key = self.discover(dict(self.event, id=kind, kind=kind, summary='Needs review'))['ids'][0]
            with self.assertRaises(Conflict): self.accept(key)
            with self.assertRaises(Conflict): self.accept(key, project_id='secret')
            self.assertEqual(self.accept(key, project_id=target)['project_id'],target)

    def test_revocation_and_room_filtered_restore(self):
        key = self.discover(self.event)['ids'][0]
        run(self.office,'configure',dict(sources={}))
        with self.assertRaises(ValueError): self.accept(key)
        with self.office.db() as db:
            self.assertEqual(export_work(db,['Personal']),[])
            rows = export_work(db,['Work'])
            with self.assertRaises(ValueError):
                restore_work(db,['Personal'],rows,self.doc)
            with self.assertRaises(ValueError):
                restore_work(db,['Work'],[dict(rows[0],project_id='secret')],self.doc)
            self.assertEqual(export_work(db,['Work']),rows)
        fresh = Office(self.office.home.parent/'restore')
        fresh.restore_backup(self.office.export_backup())
        self.assertEqual(run(fresh,'list',{})['items'],rows)
        self.assertEqual(run(fresh,'status',{})['sources'],{})

    def test_scanner_retries_invalid_and_skips_symlink(self):
        run(self.office,'once',{})
        folder=self.office.home/'incoming'
        (folder/'linked.json').symlink_to(self.office.path)
        (folder/'invalid.json').write_text('{')
        (folder/'invalid.json').chmod(0o600)
        good=folder/'approved.json'
        good.write_text(json.dumps(dict(events=[self.event])))
        good.chmod(0o600)
        with patch('work_engine.time.sleep') as sleep:
            result=run(self.office,'watch',dict(cycles=2))
        sleep.assert_called_once_with(300)
        self.assertEqual(result['added'],1)
        self.assertEqual(len(result['last']['failed']),2)
        self.assertEqual(run(Office(self.office.home),'status',{})['last_incoming_poll']['failed'],2)
        self.assertEqual(run(self.office,'list',dict(decision='pending'))['total'],1)
        self.assertFalse(good.exists())
        self.assertEqual(len(list((folder/'processed').iterdir())),1)
