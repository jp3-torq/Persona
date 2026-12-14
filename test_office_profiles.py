import json
import tempfile
import unittest
from pathlib import Path

from office_profiles import action, profile_url, share_page
from office_store import Office, blank
from work_site import build, site_config, site_html


class OfficeProfiles(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.a = Office(Path(root.name)/'a')
        self.b = Office(Path(root.name)/'b')
        data = blank()
        data['profile'].update(name='Alex', role='PRIVATE_ROLE', office_name='PRIVATE_TITLE')
        data['projects'] = [
            dict(id='PRIVATE_ID', name='Demo <script>{{title}}', outcome='Clearer pages',
                 room='Work', status='active', next_action='PRIVATE_NEXT', notes='PRIVATE_NOTES'),
            dict(id='second', name='PRIVATE_PROJECT', room='Personal', status='active')]
        self.a.save(data, 0)
        self.url = 'https://example.org/alex'
        self.export = dict(url=self.url, project_ids=['PRIVATE_ID'], role='Designer')

    def test_only_explicit_fields_and_projects_can_leave(self):
        build(self.a, ['second'], [dict(url='https://example.org/private', name='PRIVATE_CONTACT')])
        action(self.a, 'style', dict(theme='ink', introduction='PRIVATE_INTRO'))
        doc = action(self.a, 'export', self.export)
        page = share_page(doc)
        self.assertNotIn('PRIVATE_', page + json.dumps(doc))
        self.assertNotIn('Private local preview', page)
        self.assertNotIn('<script>', page)
        self.assertIn('Demo &lt;script&gt;{{title}}', page)
        self.assertIn('data-theme="ink"', page)
        self.assertIn('Designer', page)
        self.assertIn('1 project<', page)
        self.assertEqual(action(self.a,'export',dict(url=self.url,project_ids=[]))['projects'], [])
        for request in (dict(url=self.url), dict(url=self.url,project_ids=['missing'])):
            with self.assertRaises(ValueError):
                action(self.a, 'export', request)

    def test_discovery_requires_exact_approval_and_only_imports_links(self):
        a = action(self.a, 'export', self.export)
        directory = dict(profiles=[a,dict(a,name='Jordan',url='https://example.org/jordan')])
        candidates = action(self.b,'discover',directory)
        self.assertEqual(len(candidates['candidates']), 2)
        self.assertIsNone(site_config(self.b))
        for invalid in ([],[self.url+'/'], ['https://example.org/alex?key=value']):
            with self.assertRaises(ValueError):
                action(self.b, 'import', dict(directory,approved_urls=invalid))
        self.assertIsNone(site_config(self.b))
        for _ in range(2):
            action(self.b, 'import', dict(directory, approved_urls=[self.url]))
        self.assertEqual(len(site_config(self.b)['coworkers']),1)
        page = site_html(self.b)
        self.assertIn('href="https://example.org/alex"', page)
        self.assertNotIn('Jordan', page)
        self.assertNotIn('Clearer pages', page)
        self.assertEqual(self.b.state()['workspace']['projects'], [])
        build(self.b,coworkers=[])
        self.assertNotIn(self.url,site_html(self.b))

    def test_style_survives_rebuild_and_invalid_inputs_preserve_site(self):
        build(self.a, ['PRIVATE_ID'])
        action(self.a,'style',dict(layout='list', introduction='<strong>Welcome</strong>'))
        action(self.a,'style',dict(theme='ocean'))
        build(self.a)
        page = site_html(self.a)
        self.assertIn('data-layout="list"', page)
        self.assertIn('data-theme="ocean"', page)
        self.assertIn('&lt;strong&gt;Welcome', page)
        backup = self.a.export_backup()
        self.b.restore_backup(backup)
        config = backup['site_config']
        build(self.b, config['project_ids'], config['coworkers'], style=config['style'])
        self.assertEqual(site_config(self.b)['style'],config['style'])
        for style in (dict(layout='raw'),dict(theme='red"'),dict(template='/bad'), [], 'html'):
            with self.assertRaises(ValueError):
                build(self.a, style=style)
        self.assertEqual(page,site_html(self.a))

    def test_bad_external_data(self):
        for value in ('http://example.org','https://user:pw@example.org',
                      'https://example.org/a?token=123', 'https://example.org/a#key',
                      'javascript:alert(1)', 'https://127.0.0.1/', 'https://example.org\\other'):
            with self.assertRaises(ValueError):
                profile_url(value)
        a = action(self.a,'export',self.export)
        for docs in ([dict(a, notes='private')], [a,a], [dict(a,projects=[dict(notes='private')])]):
            with self.assertRaises(ValueError):
                action(self.b,'discover',dict(profiles=docs))
