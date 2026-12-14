"""Synthetic tests: no Microsoft calls or real Computer History content."""
import io
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from connections import Connections, RemoteError, _NoRedirect, _request_json, _stamp, sharepoint_url


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'private'
        self.connections = Connections(self.home)
        self.folder = self.base / 'synced'
        self.folder.mkdir()
        self.args = dict(tenant_id='organizations', client_id='11111111-2222-3333-4444-555555555555',
                         site_url='https://example.sharepoint.com/sites/Studio')
        self.device = dict(device_code='PRIVATE-DEVICE', user_code='VISIBLE-CODE',
                           verification_uri='https://microsoft.com/devicelogin', expires_in=900, interval=5)
        self.tokens = dict(access_token='PRIVATE-ACCESS', refresh_token='PRIVATE-REFRESH', token_type='Bearer', expires_in=3600)

    def begin(self):
        with patch('connections._request_json', return_value=self.device):
            return self.connections.action('sharepoint', 'begin', self.args)

    def authenticate(self):
        self.begin()
        state, secret = self.connections._load()
        secret['sharepoint']['next_poll'] = 0
        self.connections._save(state, secret)
        with patch('connections._request_json', return_value=self.tokens):
            return self.connections.action('sharepoint', 'poll', {})

    def library(self):
        self.authenticate()
        with patch('connections._request_json', side_effect=[{'id': 'site-id'}, {'value': [{'id': 'drive-id', 'name': 'Documents'}]}]):
            return self.connections.action('sharepoint', 'libraries', {})

    def test_empty_status_and_invalid_provider(self):
        self.assertEqual(self.connections.public_status()['sharepoint']['status'], 'not_configured')
        with self.assertRaises(ValueError):
            self.connections.action('dot', 'connect', {})

    def test_local_folder_reopen_disconnect_and_metadata(self):
        (self.folder / 'document.txt').write_text('NEVER IMPORT THIS CONTENT')
        with patch('connections._request_json', side_effect=AssertionError('No network allowed')):
            result = self.connections.action('sharepoint', 'connect_local', {'path': str(self.folder)})
            self.assertEqual(result['status'], 'local_folder_verified')
            reopened = Connections(self.home)
            listed = reopened.action('sharepoint', 'list', {})
            self.assertEqual(listed['items'][0]['name'], 'document.txt')
            self.assertNotIn('NEVER IMPORT', json.dumps(listed))
            self.assertIn('does not verify cloud', listed['message'])
            reopened.action('sharepoint', 'disconnect', {})
            self.assertEqual(reopened.public_status()['sharepoint']['status'], 'not_configured')

    def test_lost_local_folder_replaces_verified_state_with_error(self):
        self.connections.action('sharepoint', 'connect_local', {'path': str(self.folder)})
        self.folder.rmdir()
        result = self.connections.action('sharepoint', 'verify', {})
        self.assertEqual(result['status'], 'error')
        self.assertEqual(self.connections.public_status()['sharepoint']['status'], 'error')

    def test_redirects_cannot_forward_authorization(self):
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, 'redirect', {}, 'https://evil.test'))

    def test_bounded_local_scan(self):
        for number in range(70):
            (self.folder / str(number)).touch()
        self.connections.action('sharepoint', 'connect_local', {'path': str(self.folder)})
        result = self.connections.action('sharepoint', 'list', {})
        self.assertLessEqual(len(result['items']), 50)
        self.assertTrue(result['truncated'])

    def test_url_validation(self):
        self.assertEqual(sharepoint_url(self.args['site_url'])[1], 'example.sharepoint.com')
        for url in ['http://example.sharepoint.com/sites/Studio', 'https://evil.test/sites/X',
                    'https://example.sharepoint.com.evil.test/sites/X', 'https://a@other.sharepoint.com/sites/X',
                    'https://example.sharepoint.com:443/sites/X', 'https://example.sharepoint.com/:f:/s/X',
                    'https://example.sharepoint.com/sites/X?token=private', 'https://example.sharepoint.com/sites/../X',
                    'https://example.sharepoint.com/sites/%2e%2e', 'https://example.sharepoint.com/sites/X/Documents']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                sharepoint_url(url)

    def test_begin_keeps_credentials_out_of_public_status(self):
        result = self.begin()
        self.assertEqual(result['status'], 'awaiting_sign_in')
        self.assertEqual(result['user_code'], 'VISIBLE-CODE')
        self.assertNotIn('PRIVATE-DEVICE', json.dumps(self.connections.public_status()))
        self.assertIn('PRIVATE-DEVICE', self.connections.secret_path.read_text())
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE(self.connections.secret_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.connections.state_path.stat().st_mode), 0o600)

    def test_poll_interval_pending_slowdown_and_expiry(self):
        self.begin()
        with patch('connections._request_json') as request:
            early = self.connections.action('sharepoint', 'poll', {})
            self.assertIn('retry_after', early)
            request.assert_not_called()
        state, secret = self.connections._load()
        secret['sharepoint']['next_poll'] = 0
        self.connections._save(state, secret)
        with patch('connections._request_json', side_effect=RemoteError('slow_down', 400)):
            result = self.connections.action('sharepoint', 'poll', {})
            self.assertEqual(result['interval'], 10)
        state, secret = self.connections._load()
        secret['sharepoint']['device_expires'] = time.time() - 1
        self.connections._save(state, secret)
        with patch('connections._request_json') as request:
            self.assertEqual(self.connections.action('sharepoint', 'poll', {})['status'], 'sign_in_expired')
            request.assert_not_called()
        self.assertNotIn('device_code', self.connections._load()[1]['sharepoint'])

    def test_authentication_is_not_read_verification(self):
        self.assertEqual(self.authenticate()['status'], 'authenticated')
        public = json.dumps(self.connections.public_status())
        for credential in ('PRIVATE-DEVICE', 'PRIVATE-ACCESS', 'PRIVATE-REFRESH'):
            self.assertNotIn(credential, public)
        with self.assertRaises(ValueError):
            self.connections.action('sharepoint', 'verify', {})

    def test_library_folder_selection_and_bounded_metadata(self):
        self.library()
        files = [{'id': str(i), 'name': 'file' + str(i), 'size': 10, 'file': {}, 'lastModifiedDateTime': _stamp()} for i in range(51)]
        with patch('connections._request_json', side_effect=[{'id': 'folder-id', 'folder': {}}, {'value': files, '@odata.nextLink': 'https://evil.test/no-follow'}]) as request:
            result = self.connections.action('sharepoint', 'select', {'drive_id': 'drive-id', 'folder_path': 'Project Files'})
            self.assertEqual(result['status'], 'read_verified')
            self.assertEqual(len(result['items']), 50)
            self.assertTrue(result['truncated'])
            self.assertEqual(request.call_count, 2)
            self.assertIn('Project%20Files', request.call_args_list[0].args[1])
            self.assertNotIn('PRIVATE-ACCESS', json.dumps(result))
        self.assertEqual(Connections(self.home).public_status()['sharepoint']['folder_path'], 'Project Files')

    def test_selection_rejects_other_drive_and_traversal(self):
        self.library()
        for values in ({'drive_id': 'other'}, {'drive_id': 'drive-id', 'folder_path': '../Elsewhere'}, {'drive_id': 'drive-id', 'folder_path': 'folder\\child'}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.connections.action('sharepoint', 'select', values)

    def test_graph_denial_does_not_claim_connected(self):
        self.authenticate()
        with patch('connections._request_json', side_effect=RemoteError('http_403', 403)):
            result = self.connections.action('sharepoint', 'libraries', {})
            self.assertEqual(result['status'], 'error')
            self.assertEqual(result['error'], 'http_403')
        self.assertEqual(self.connections.public_status()['sharepoint']['status'], 'error')

    def test_expired_access_token_refresh_and_disconnect(self):
        self.authenticate()
        state, secret = self.connections._load()
        secret['sharepoint']['token_expires'] = 0
        self.connections._save(state, secret)
        with patch('connections._request_json', side_effect=[dict(self.tokens, access_token='RENEWED'), {'id': 'site'}, {'value': []}]) as request:
            self.connections.action('sharepoint', 'libraries', {})
            self.assertEqual(request.call_args_list[0].args[2]['grant_type'], 'refresh_token')
            self.assertEqual(request.call_args_list[1].kwargs['token'], 'RENEWED')
        self.connections.action('sharepoint', 'disconnect', {})
        self.assertNotIn('RENEWED', self.connections.secret_path.read_text())
        self.assertNotIn('PRIVATE-REFRESH', self.connections.secret_path.read_text())

    def test_remote_errors_are_sanitized_and_endpoints_fixed(self):
        body = io.BytesIO(json.dumps({'error': {'code': 'forbidden', 'message': 'SECRET'}}).encode())
        error = HTTPError('https://graph.microsoft.com/v1.0/me', 403, 'SECRET', {}, body)
        with patch('connections.build_opener') as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(RemoteError) as caught:
                _request_json('GET', 'https://graph.microsoft.com/v1.0/me', token='SECRET')
        self.assertNotIn('SECRET', str(caught.exception))
        self.assertEqual(caught.exception.code, 'http_403')
        for url in ['https://evil.test/x', 'http://graph.microsoft.com/x', 'https://graph.microsoft.com:444/x', 'https://user@graph.microsoft.com/x']:
            with self.assertRaises(ValueError):
                _request_json('GET', url, token='SECRET')

    def history(self, state='running'):
        root = self.base / 'history'
        segment = root / 'segments' / '2026-12-14T00-00-00Z'
        segment.mkdir(parents=True)
        (segment / 'metadata.json').write_text(json.dumps({'eventCount': 2}))
        (segment / 'events.jsonl').write_text('PRIVATE ACTIVITY MUST NOT BE READ')
        return dict(root=str(root), reported_at=_stamp(), receipt=dict(state=state, eventStreamRootPath=str(root),
                    currentSegmentMetadataPath=str(segment / 'metadata.json'), currentSegmentEventsPath=str(segment / 'events.jsonl')))

    def test_history_checks_metadata_only_and_honest_state(self):
        result = self.connections.action('computer_history', 'connect', self.history('paused'))
        self.assertEqual(result['reported_state'], 'paused')
        self.assertEqual(result['status'], 'local_metadata_verified')
        self.assertEqual(result['verified_segments'], 1)
        self.assertFalse(result['report_authenticated'])
        self.assertNotIn('PRIVATE ACTIVITY', self.connections.state_path.read_text())
        self.assertNotIn('eventCount', self.connections.state_path.read_text())
        with patch('connections.time.time', return_value=time.time() + 400):
            verified = self.connections.action('computer_history', 'verify', {})
        self.assertTrue(verified['report_stale'])
        with patch('connections.time.time', return_value=time.time() + 400):
            self.assertTrue(self.connections.public_status()['computer_history']['report_stale'])

    def test_history_rejects_stale_report_mismatched_root_and_paths(self):
        values = self.history()
        variants = [dict(values, reported_at=_stamp(time.time() - 1000)),
                    dict(values, receipt=dict(values['receipt'], eventStreamRootPath=str(self.folder))),
                    dict(values, receipt=dict(values['receipt'], currentSegmentEventsPath=str(self.folder / 'events.jsonl'))),
                    dict(values, receipt=dict(values['receipt'], state='connected'))]
        for case in variants:
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.connections.action('computer_history', 'connect', case)
        self.assertEqual(self.connections.public_status()['computer_history']['status'], 'not_configured')

    def test_history_empty_segments_is_not_verified_activity(self):
        values = self.history('stopped')
        Path(values['receipt']['currentSegmentMetadataPath']).unlink()
        result = self.connections.action('computer_history', 'connect', values)
        self.assertEqual(result['status'], 'awaiting_activity')
        self.assertTrue(result['activity_stale'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX permissions and links')
    def test_private_secrets_and_selected_folder_symlinks(self):
        link = self.base / 'link'
        link.symlink_to(self.folder)
        with self.assertRaises(ValueError):
            self.connections.action('sharepoint', 'connect_local', {'path': str(link)})
        outside = self.base / 'outside.json'
        outside.write_text('{}')
        self.connections.secret_path.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.connections.public_status()
        self.assertEqual(outside.read_text(), '{}')

    def test_invalid_oauth_response_never_persists_token(self):
        with patch('connections._request_json', return_value=dict(self.device, verification_uri='https://evil.test/steal')):
            result = self.connections.action('sharepoint', 'begin', self.args)
        self.assertEqual(result['status'], 'error')
        self.assertNotIn('PRIVATE-DEVICE', self.connections.secret_path.read_text())


if __name__ == '__main__':
    unittest.main()
