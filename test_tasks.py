import concurrent.futures
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('ledger', Path(__file__).with_name('tasks.py'))
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'tasks.sqlite')
        self.db = ledger.connect(self.path)
        ledger.init(self.db)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def add(self, db=None, request_id='request-1', scope='personal', title='Test task'):
        return ledger.add(db or self.db, request_id, title, 'Test objective',
                          scope, 'unit test', 'Inspect fixture')

    def test_idempotent_retry_after_update_and_restart(self):
        task = self.add()
        ledger.update(self.db, task['id'], 1, state='active')
        self.db.close()
        self.db = ledger.connect(self.path)
        retry = self.add()
        self.assertEqual(retry['id'], task['id'])
        self.assertEqual(retry['state'], 'active')
        self.assertEqual(len(ledger.events(self.db, scope='personal')), 2)

    def test_conflicting_retry_is_rejected(self):
        self.add()
        with self.assertRaisesRegex(ledger.LedgerError, 'different contents'):
            self.add(title='Different')
        self.assertEqual(len(ledger.list_tasks(self.db)), 1)

    def test_stale_update_rolls_back_without_audit_entry(self):
        task = self.add()
        ledger.update(self.db, task['id'], 1, state='waiting')
        with self.assertRaisesRegex(ledger.LedgerError, 'stale version'):
            ledger.update(self.db, task['id'], 1, state='cancelled')
        self.assertEqual(ledger.show(self.db, task['id'])['state'], 'waiting')
        self.assertEqual(len(ledger.events(self.db, scope='personal')), 2)

    def test_done_requires_result_and_evidence_atomically(self):
        task = self.add()
        with self.assertRaises(ledger.LedgerError):
            ledger.update(self.db, task['id'], 1, state='done', result='Finished')
        self.assertEqual(ledger.show(self.db, task['id'])['version'], 1)
        finished = ledger.update(self.db, task['id'], 1, state='done',
                                 result='Finished', evidence='Fixture assertion passed')
        self.assertEqual(finished['version'], 2)
        self.assertEqual(ledger.events(self.db, scope='personal')[-1]['data']['changes']['state'], 'done')

    def test_completed_evidence_is_immutable_until_reopened(self):
        task = self.add()
        ledger.update(self.db, task['id'], 1, state='done', result='Verified', evidence='Test passed')
        with self.assertRaisesRegex(ledger.LedgerError, 'reopen the task'):
            ledger.update(self.db, task['id'], 2, evidence='Not verified')
        current = ledger.show(self.db, task['id'])
        self.assertEqual(current['version'], 2)
        self.assertEqual(current['evidence'], 'Test passed')
        reopened = ledger.update(self.db, task['id'], 2, state='active')
        self.assertIsNone(reopened['evidence'])

    def test_init_restricts_database_file_permissions(self):
        mode = os.stat(self.path).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_scope_filter_is_exact(self):
        self.add()
        self.add(request_id='request-2', scope='client:example')
        self.assertEqual(len(ledger.list_tasks(self.db, scope='personal')), 1)
        self.assertEqual(len(ledger.list_tasks(self.db, scope='client')), 0)

    def test_objective_can_change_without_breaking_original_retry(self):
        task = self.add()
        updated = ledger.update(self.db, task['id'], 1, title='Revised title',
                                objective='Revised objective')
        self.assertEqual(updated['version'], 2)
        self.assertEqual(self.add()['objective'], 'Revised objective')
        self.assertEqual(ledger.events(self.db, scope='personal')[-1]['data']['changes']['title'], 'Revised title')

    def test_reopening_clears_evidence_and_requires_fresh_completion(self):
        task = self.add()
        ledger.update(self.db, task['id'], 1, state='done',
                      result='Old result', evidence='Old evidence')
        self.assertEqual(ledger.list_tasks(self.db, unfinished=True), [])
        reopened = ledger.update(self.db, task['id'], 2, state='active')
        self.assertIsNone(reopened['result'])
        self.assertIsNone(reopened['evidence'])
        self.assertEqual(len(ledger.list_tasks(self.db, unfinished=True)), 1)
        with self.assertRaises(ledger.LedgerError):
            ledger.update(self.db, task['id'], 3, state='done')
        completed = ledger.update(self.db, task['id'], 3, state='done',
                                 result='New result', evidence='New evidence')
        self.assertEqual(completed['result'], 'New result')
        self.assertEqual(completed['version'], 4)

    def test_concurrent_duplicate_additions_have_one_creation(self):
        def insert(_):
            db = ledger.connect(self.path)
            try:
                return self.add(db=db)['id']
            finally:
                db.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(insert, range(16)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(ledger.events(self.db, scope='personal')), 1)

    def test_event_history_requires_scope_or_task_and_respects_scope(self):
        personal = self.add()
        client = self.add(request_id='request-2', scope='client:opaque')
        with self.assertRaisesRegex(ledger.LedgerError, 'specify a task id or exact scope'):
            ledger.events(self.db)
        self.assertEqual(len(ledger.events(self.db, scope='personal')), 1)
        self.assertEqual(len(ledger.events(self.db, scope='client:opaque')), 1)
        with self.assertRaisesRegex(ledger.LedgerError, 'requested scope'):
            ledger.events(self.db, task_id=client['id'], scope='personal')
        self.assertEqual(len(ledger.events(self.db, task_id=personal['id'])), 1)

    def test_default_path(self):
        home = Path(self.temp.name)
        with patch.object(Path, 'home', return_value=home), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ledger.main(['list']), 1)
            self.assertEqual(ledger.main(['init']), 0)
            self.assertTrue((home / '.personal-system' / 'tasks.sqlite3').is_file())
            self.assertEqual(ledger.main(['list']), 0)

    def test_cli_history_honors_scope(self):
        task = self.add()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(ledger.main(['--db', self.path, 'events', '--scope', 'personal']), 0)
        self.assertEqual(json.loads(output.getvalue())[0]['task_id'], task['id'])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ledger.main(['--db', self.path, 'events', '--id', task['id'],
                                          '--scope', 'other']), 1)

    def test_cli_json_file_and_status_alias(self):
        payload = Path(self.temp.name) / 'request.json'
        payload.write_text(json.dumps(dict(request_id='json-request', title='Quoted "title"',
            objective='Two lines\nwith literal $HOME', scope='personal', source='test',
            next_action='Review')), encoding='utf-8')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = ledger.main(['--db', self.path, 'add', '--input-json', str(payload)])
        self.assertEqual(code, 0)
        task = json.loads(output.getvalue())
        payload.write_text(json.dumps(dict(expected_version=1, state='active')), encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ledger.main(['--db', self.path, 'update', task['id'],
                '--input-json', str(payload)]), 0)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(ledger.main(['--db', self.path, 'list', '--scope',
                'personal', '--status', 'active']), 0)
        self.assertEqual(json.loads(output.getvalue())[0]['objective'], 'Two lines\nwith literal $HOME')


if __name__ == '__main__':
    unittest.main()
