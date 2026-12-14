import json
import tempfile
import unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from office_store import Office, blank
from dot_cloud import prepare, bind, receive, status, cloud_url
from connections import Connections

FOLDER='https://example-my.sharepoint.com/personal/person_example_com/Documents/Persona'
FILE=FOLDER+'/handoff.md'


class CloudDotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.office=Office(Path(self.tmp.name)/'private')
        doc=blank();doc['projects']=[dict(id='one',name='Test project',room='Work',status='active')]
        self.office.save(doc,0)

    def test_cloud_only_handoff_requires_matching_readback(self):
        packet=prepare(self.office,['one'],FOLDER)
        self.assertIn('Do not request local computer access',packet['instructions'])
        receipt=json.loads(packet['instructions'].split('## Return this receipt\n\n')[1])
        with self.assertRaises(ValueError):receive(self.office,receipt)
        with self.assertRaises(ValueError):bind(self.office,dict(handshake_id=packet['handshake_id'],file_url=FILE,content='Wrong'))
        bound=bind(self.office,dict(handshake_id=packet['handshake_id'],file_url=FILE,content=packet['instructions']))
        self.assertFalse(bound['dot_access_verified'])
        self.assertEqual(status(self.office)['status'],'awaiting_dot_receipt')
        self.assertEqual(receive(self.office,receipt)['status'],'handoff_returned')
        with self.assertRaises(ValueError):receive(self.office,receipt)

    def test_cloud_urls_and_hosts(self):
        for url in ['file:///tmp/brief','http://example.com/brief','https://example.com/brief','https://example.sharepoint.com/x?tempauth=secret']:
            with self.assertRaises(ValueError):cloud_url(url)
        packet=prepare(self.office,['one'],FOLDER)
        with self.assertRaises(ValueError):bind(self.office,dict(handshake_id=packet['handshake_id'],file_url='https://contoso.sharepoint.com/x',content=packet['instructions']))

    def test_restored_receipt_is_not_current_verification(self):
        packet=prepare(self.office,['one'],FOLDER)
        bind(self.office,dict(handshake_id=packet['handshake_id'],file_url=FILE,content=packet['instructions']))
        receive(self.office,json.loads(packet['instructions'].split('## Return this receipt\n\n')[1]))
        with self.office.db() as db:db.execute('UPDATE dot_cloud SET readback_at=NULL')
        self.assertEqual(status(self.office)['status'],'needs_fresh_handoff')
        self.assertIsNotNone(status(self.office)['returned_at'])

    def test_host_connector_receipt_no_credentials_or_false_cloud_auth(self):
        con=Connections(self.office.home)
        data=dict(folder_url=FOLDER,reported_at=datetime.now(timezone.utc).isoformat(),operation='list_folder_items',succeeded=True,item_count=0,truncated=False)
        result=con.action('sharepoint','connect_host',data)
        self.assertEqual(result['status'],'host_read_reported');self.assertFalse(result['report_authenticated'])
        self.assertEqual(json.loads(con.secret_path.read_text()),{})
        with self.assertRaises(ValueError):con.action('sharepoint','verify',{})
        data['reported_at']=(datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat()
        with self.assertRaises(ValueError):con.action('sharepoint','connect_host',data)


if __name__=='__main__':unittest.main()
