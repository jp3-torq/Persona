import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from office_store import Office, blank
from work_site import build, make_server, site_config, site_html


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.office = Office(Path(self.tmp.name)/'private')
        self.doc = blank()
        self.doc['profile'].update(name='Alex',office_name='Alex’s work')
        self.doc['projects'] = [dict(id='one',name='A project',outcome='A useful outcome',room='Work',status='active')]
        self.office.save(self.doc,0)
        build(self.office,['one'])
        self.server=make_server(self.office,0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()

    def get(self,path='/',headers=None):
        con=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        con.request('GET',path,headers=headers or {})
        response=con.getresponse(); result=(response.status,dict(response.getheaders()),response.read().decode())
        con.close();return result

    def login(self):
        url=urlsplit(self.server.launch_url)
        code,headers,_=self.get(url.path+'?'+url.query)
        self.assertEqual(code,303)
        self.assertIn('HttpOnly',headers['Set-Cookie']);self.assertIn('SameSite=Strict',headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';')[0]

    def test_auth_host_and_no_private_paths(self):
        self.assertEqual(self.get()[0],401)
        self.assertEqual(self.get(headers={'Host':'attacker.example'})[0],403)
        cookie=self.login()
        code,headers,body=self.get(headers={'Cookie':cookie})
        self.assertEqual(code,200);self.assertIn('A project',body)
        self.assertIn("frame-ancestors 'none'",headers['Content-Security-Policy'])
        for path in ['/office.sqlite3','/connections-secrets.json','/../profile.json','/api/state']:
            self.assertEqual(self.get(path,{'Cookie':cookie})[0],404)

    def test_changes_visible_after_reload(self):
        cookie=self.login(); self.doc['projects'][0]['outcome']='Updated behind the scenes'
        self.office.save(self.doc,1);build(self.office)
        self.assertIn('Updated behind the scenes',self.get(headers={'Cookie':cookie})[2])

    def test_failed_template_keeps_atomic_publication(self):
        prior=site_html(self.office); config=site_config(self.office)
        with self.assertRaises(ValueError): build(self.office,[],template=Path(self.tmp.name)/'missing.html')
        self.assertEqual(site_html(self.office),prior);self.assertEqual(site_config(self.office),config)

    def test_export_error_does_not_lie_about_committed_site(self):
        self.doc['projects'][0]['outcome']='Committed safely';self.office.save(self.doc,1)
        with patch('work_site.atomically',side_effect=OSError('disk full')):
            report=build(self.office)
        self.assertIn('export_error',report)
        self.assertIn('Committed safely',site_html(self.office))

    def test_nested_coworker_input(self):
        with self.assertRaises(ValueError):build(self.office,coworkers=[None])


if __name__=='__main__': unittest.main()
