"""Private-record integrity tests with synthetic temporary workspaces only."""
import copy
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from office_store import Office, Conflict, blank, validate, now


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.office = Office(self.root / 'source')

    def project(self):
        state = self.office.state()
        state['workspace']['profile'].update(name='Zoë', office_name='Studio')
        state['workspace']['projects'] = [dict(id='project-1', name='Synthetic project', room='Work', status='active')]
        return self.office.save(state['workspace'], state['revision'])

    def populate(self, pending=115, accepted=20, activity=70):
        self.project()
        with self.office.db() as db:
            db.executemany('INSERT INTO activity(at,kind,summary) VALUES(?,?,?)',
                           [(now(), 'reviewed', 'Synthetic outcome ' + str(i)) for i in range(activity)])
            db.executemany('INSERT INTO inbox VALUES(?,?,?,?,?,?,?)',
                           [('pending-' + str(i), 'manual', 'project-1', 'Draft ' + str(i), 'Synthetic evidence',
                             '2026-01-01T00:00:00+00:00', 'pending') for i in range(pending)])
            db.executemany('INSERT INTO inbox VALUES(?,?,?,?,?,?,?)',
                           [('accepted-' + str(i), 'manual', 'project-1', 'Reviewed ' + str(i), 'Synthetic evidence',
                             '2026-12-01T00:00:00+00:00', 'accepted') for i in range(accepted)])

    def test_nested_shapes_fail_as_validation_errors(self):
        cases = [('profile', None), ('profile', []), ('office', None), ('office', []),
                 ('jobs', [None]), ('jobs', ['bad']), ('projects', [None]), ('projects', [1])]
        for key, value in cases:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                doc = blank(); doc[key] = value; validate(doc)
        for method in (self.office.propose, self.office.review, self.office.receipt):
            with self.assertRaises(ValueError): method(None)
        self.assertEqual(self.office.state()['revision'], 0)

    def test_save_returns_own_document_even_if_another_writer_commits_after(self):
        original = self.office.db
        other = Office(self.root / 'source')
        triggered = []

        @contextmanager
        def interleaving():
            with original() as db:
                yield db
            if not triggered:
                triggered.append(True)
                state = other.state()
                state['workspace']['profile']['goal'] = 'Another writer'
                other.save(state['workspace'], state['revision'])

        doc = blank(); doc['profile']['goal'] = 'My writer'
        with patch.object(self.office, 'db', interleaving):
            saved = self.office.save(doc, 0)
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(saved['workspace']['profile']['goal'], 'My writer')
        self.assertEqual(self.office.state()['revision'], 2)
        self.assertEqual(self.office.state()['workspace']['profile']['goal'], 'Another writer')
        with self.assertRaises(Conflict): self.office.save(saved['workspace'], saved['revision'])

    def test_pending_first_pagination_and_totals(self):
        self.populate()
        status = self.office.state()
        self.assertEqual(status['inbox_total'], 135)
        self.assertEqual(status['inbox_pending'], 115)
        self.assertEqual(status['inbox_next_offset'], 100)
        self.assertTrue(all(row['decision'] == 'pending' for row in status['inbox']))
        first = self.office.inbox_page(limit=100, decision='pending')
        second = self.office.inbox_page(limit=100, offset=first['next_offset'], decision='pending')
        self.assertEqual(first['total'], 115)
        self.assertEqual(len(second['items']), 15)
        self.assertIsNone(second['next_offset'])
        self.assertEqual(len({x['id'] for x in first['items'] + second['items']}), 115)
        for args in ({'limit': 0}, {'limit': True}, {'offset': -1}, {'decision': 'other'}):
            with self.assertRaises(ValueError): self.office.inbox_page(**args)

    def test_full_backup_restore_preserves_all_records_and_revision(self):
        self.populate()
        self.office.handoff(['project-1'])
        with self.office.db() as db:
            db.execute('CREATE TABLE site_publication(id INTEGER PRIMARY KEY, config TEXT, html TEXT, revision INTEGER)')
            db.execute('INSERT INTO site_publication VALUES(1,?,?,?)',
                       (json.dumps(dict(project_ids=['project-1'], coworkers=[])), 'PRIVATE RENDER', 1))
        backup = self.office.export_backup()
        self.assertEqual(len(backup['activity']), 71)
        self.assertEqual(len(backup['inbox']), 135)
        self.assertEqual(len(backup['handshakes']), 1)
        self.assertEqual(backup['site_config']['project_ids'], ['project-1'])
        self.assertNotIn('PRIVATE RENDER', json.dumps(backup))
        target = Office(self.root / 'restored')
        result = target.restore_backup(backup)
        self.assertEqual(result['revision'], backup['revision'])
        self.assertEqual(result['workspace']['profile']['name'], 'Zoë')
        restored = target.export_backup()
        for key in ('revision', 'workspace', 'activity', 'inbox', 'handshakes'):
            self.assertEqual(restored[key], backup[key])
        self.assertIsNone(restored['site_config'])  # Caller rebuilds site separately.
        result['workspace']['profile']['goal'] = 'After recovery'
        target.save(result['workspace'], result['revision'])
        self.assertGreater(target.export_backup()['activity'][-1]['id'], backup['activity'][-1]['id'])

    def test_backup_uses_one_snapshot_during_concurrent_write(self):
        self.project()
        with self.office.db() as db:
            db.execute('PRAGMA journal_mode=WAL')
        original = self.office.db
        other = Office(self.root / 'source')
        changed = []

        class Proxy:
            def __init__(self, db): self.db = db
            def execute(self, query, *args):
                cursor = self.db.execute(query, *args)
                if query == 'SELECT revision,data FROM workspace WHERE id=1' and not changed:
                    changed.append(True)
                    with other.db() as writer:
                        writer.execute('UPDATE workspace SET revision=revision+1 WHERE id=1')
                        writer.execute('INSERT INTO activity(at,kind,summary) VALUES(?,?,?)',
                                       (now(), 'concurrent', 'Late event'))
                return cursor

        @contextmanager
        def interleaving():
            with original() as db:
                yield Proxy(db)

        with patch.object(self.office, 'db', interleaving):
            backup = self.office.export_backup()
        self.assertEqual(backup['revision'], 1)
        self.assertFalse(any(x['summary'] == 'Late event' for x in backup['activity']))
        self.assertEqual(self.office.state()['revision'], 2)
        self.assertTrue(any(x['summary'] == 'Late event' for x in self.office.state()['activity']))

    def cloud_setup(self):
        import dot_cloud
        import setup_flow
        self.project()
        setup_flow.decide(self.office, 'computer_history', 'defer', 'Not available on this computer', 0)
        packet = dot_cloud.prepare(self.office, ['project-1'], 'https://example.sharepoint.com/sites/Work/Shared%20Documents')
        dot_cloud.bind(self.office, dict(handshake_id=packet['handshake_id'],
                        file_url='https://example.sharepoint.com/sites/Work/Shared%20Documents/persona.md', content=packet['instructions']))
        receipt = json.loads(packet['instructions'].split('## Return this receipt\n\n', 1)[1])
        dot_cloud.receive(self.office, receipt)
        with self.office.db() as db:
            row = db.execute('SELECT data FROM setup_progress WHERE id=1').fetchone()
            value = json.loads(row['data'])
            value.update(reviewed_token='a' * 64, reviewed_at=now())
            db.execute('UPDATE setup_progress SET data=? WHERE id=1', (json.dumps(value),))
        return self.office.export_backup()

    def test_setup_and_cloud_backup_preserve_choices_not_current_verification(self):
        backup = self.cloud_setup()
        self.assertIsNotNone(backup['setup_progress']['data']['reviewed_token'])
        self.assertIsNotNone(backup['dot_cloud'][0]['readback_at'])
        target = Office(self.root / 'setup-restored')
        target.restore_backup(backup)
        restored = target.export_backup()
        self.assertEqual(restored['setup_progress']['revision'], backup['setup_progress']['revision'])
        self.assertEqual(restored['setup_progress']['data']['decisions'], backup['setup_progress']['data']['decisions'])
        self.assertIsNone(restored['setup_progress']['data']['reviewed_token'])
        self.assertIsNone(restored['setup_progress']['data']['reviewed_at'])
        self.assertEqual(restored['handshakes'], backup['handshakes'])
        cloud = dict(backup['dot_cloud'][0], readback_at=None)
        self.assertEqual(restored['dot_cloud'], [cloud])
        from connections import Connections
        self.assertEqual(Connections(target.home).public_status()['sharepoint']['status'], 'not_configured')

    def test_optional_backup_tables_reject_malformed_rows_atomically(self):
        backup = self.cloud_setup()
        cases = []
        bad = copy.deepcopy(backup); bad['setup_progress']['data']['decisions']['identity'] = dict(reason='Skip', at=now()); cases.append(bad)
        bad = copy.deepcopy(backup); bad['setup_progress']['revision'] = True; cases.append(bad)
        bad = copy.deepcopy(backup); bad['setup_progress']['data']['reviewed_at'] = None; cases.append(bad)
        bad = copy.deepcopy(backup); bad['dot_cloud'][0]['handshake_id'] = 'missing'; cases.append(bad)
        bad = copy.deepcopy(backup); bad['dot_cloud'].append(dict(bad['dot_cloud'][0])); cases.append(bad)
        bad = copy.deepcopy(backup); bad['dot_cloud'][0]['document_hash'] = 'invalid'; cases.append(bad)
        bad = copy.deepcopy(backup); bad['dot_cloud'][0]['file_url'] = 'https://evil.example/test'; cases.append(bad)
        bad = copy.deepcopy(backup); bad['dot_cloud'][0]['readback_at'] = 'invalid'; cases.append(bad)
        for i, bad in enumerate(cases):
            target = Office(self.root / ('invalid-cloud-' + str(i)))
            with self.subTest(case=i), self.assertRaises(ValueError): target.restore_backup(bad)
            self.assertEqual(target.state()['revision'], 0)
            self.assertEqual(target.export_backup()['handshakes'], [])
            self.assertIsNone(target.export_backup()['setup_progress'])
            self.assertEqual(target.export_backup()['dot_cloud'], [])

    def test_restore_accepts_default_setup_row_but_rejects_saved_choices(self):
        import setup_flow
        backup = self.cloud_setup()
        pristine = Office(self.root / 'default-progress')
        setup_flow.load(pristine)
        pristine.restore_backup(backup)
        existing = Office(self.root / 'existing-progress')
        setup_flow.decide(existing, 'site', 'defer', 'Later', 0)
        with self.assertRaises(Conflict): existing.restore_backup(backup)
        self.assertEqual(existing.state()['revision'], 0)
        self.assertEqual(existing.export_backup()['setup_progress']['data']['decisions']['site']['reason'], 'Later')

    def test_cloud_restore_database_failure_rolls_back_all_tables(self):
        backup = self.cloud_setup()
        target = Office(self.root / 'cloud-failure')
        with target.db() as db:
            db.execute('CREATE TABLE dot_cloud(handshake_id TEXT PRIMARY KEY, document_hash TEXT, folder_url TEXT, file_url TEXT, readback_at TEXT)')
            db.execute("CREATE TRIGGER reject_cloud BEFORE INSERT ON dot_cloud BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        with self.assertRaises(sqlite3.IntegrityError): target.restore_backup(backup)
        result = target.export_backup()
        self.assertEqual(result['revision'], 0)
        self.assertEqual(result['activity'], [])
        self.assertEqual(result['handshakes'], [])
        self.assertIsNone(result['setup_progress'])
        self.assertEqual(result['dot_cloud'], [])

    def test_older_backup_without_optional_tables_still_restores(self):
        self.project()
        backup = self.office.export_backup()
        del backup['setup_progress']; del backup['dot_cloud']
        target = Office(self.root / 'old-backup')
        target.restore_backup(backup)
        self.assertEqual(target.state()['workspace'], backup['workspace'])
        self.assertIsNone(target.export_backup()['setup_progress'])
        self.assertEqual(target.export_backup()['dot_cloud'], [])

    def test_restore_refuses_existing_workspace_and_existing_site(self):
        self.project()
        backup = self.office.export_backup()
        with self.assertRaises(Conflict): self.office.restore_backup(backup)
        target = Office(self.root / 'site-only')
        with target.db() as db:
            db.execute('CREATE TABLE site_publication(id INTEGER PRIMARY KEY, config TEXT, html TEXT, revision INTEGER)')
            db.execute("INSERT INTO site_publication VALUES(1,'{}','page',0)")
        with self.assertRaises(Conflict): target.restore_backup(backup)
        self.assertEqual(target.state()['workspace'], blank())

    def test_bad_backup_is_rejected_without_partial_restore(self):
        self.populate(pending=2, accepted=1, activity=2)
        backup = self.office.export_backup()
        cases = []
        bad = copy.deepcopy(backup); bad['schema'] = 'unknown'; cases.append(bad)
        bad = copy.deepcopy(backup); bad['revision'] = True; cases.append(bad)
        bad = copy.deepcopy(backup); bad['workspace']['profile'] = None; cases.append(bad)
        bad = copy.deepcopy(backup); bad['inbox'].append(copy.deepcopy(bad['inbox'][0])); cases.append(bad)
        bad = copy.deepcopy(backup); bad['activity'][-1]['at'] = 'not a date'; cases.append(bad)
        bad = copy.deepcopy(backup); del bad['handshakes']; cases.append(bad)
        bad = copy.deepcopy(backup); bad['activity'][-1]['unknown'] = 'value'; cases.append(bad)
        for i, case in enumerate(cases):
            target = Office(self.root / ('bad-' + str(i)))
            with self.subTest(case=i), self.assertRaises(ValueError): target.restore_backup(case)
            self.assertEqual(target.state()['workspace'], blank())
            self.assertEqual(target.export_backup()['activity'], [])
            self.assertEqual(target.export_backup()['inbox'], [])

    def test_restore_rolls_back_database_failure(self):
        self.populate(pending=2, accepted=1, activity=2)
        target = Office(self.root / 'failure')
        with target.db() as db:
            db.execute("CREATE TRIGGER fail_restore BEFORE INSERT ON inbox BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        with self.assertRaises(sqlite3.IntegrityError): target.restore_backup(self.office.export_backup())
        result = target.export_backup()
        self.assertEqual(result['revision'], 0)
        self.assertEqual(result['workspace'], blank())
        self.assertEqual(result['activity'], [])
        self.assertEqual(result['inbox'], [])

    def test_deleted_project_cannot_be_accepted_but_can_be_dismissed(self):
        self.project()
        self.office.propose(dict(id='event', source='manual', project_id='project-1', summary='A change', evidence='A source'))
        state = self.office.state(); state['workspace']['projects'] = []
        self.office.save(state['workspace'], state['revision'])
        with self.assertRaises(Conflict): self.office.review(dict(id='event', decision='accepted'))
        self.assertEqual(self.office.inbox_page()['items'][0]['decision'], 'pending')
        self.office.review(dict(id='event', decision='dismissed'))
        target = Office(self.root / 'history-restored')
        target.restore_backup(self.office.export_backup())
        self.assertEqual(target.inbox_page()['items'][0]['decision'], 'dismissed')

    def test_proposal_replay_conflict_does_not_mutate_original(self):
        self.project()
        value = dict(id='event', source='manual', project_id='project-1', summary='A change', evidence='A source')
        self.office.propose(value)
        self.office.propose(value)
        with self.assertRaises(Conflict): self.office.propose(dict(value, summary='Different'))
        self.assertEqual(self.office.inbox_page()['total'], 1)
        self.assertEqual(self.office.inbox_page()['items'][0]['summary'], 'A change')


if __name__ == '__main__':
    unittest.main()
