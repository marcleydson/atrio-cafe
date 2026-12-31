"""No real mail or real database. Exercise the one-use panel action."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

class DiagnosticTest(unittest.TestCase):
    def test_isolated(self):
        result=subprocess.run([sys.executable,__file__,'scenario'],capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        for value in ('SYNTHETIC-SECRET','SYNTHETIC-TOKEN','sender@example.invalid'):
            self.assertNotIn(value,result.stdout+result.stderr)

def scenario():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATABASE_PATH=str(Path(tmp)/'test.db'),ADMIN_PASSWORD='SyntheticDiagnostic123',
            ATRIO_TEST='1',ATRIO_ONLINE='0',ATRIO_GMAIL_ENABLED='0',ATRIO_OFFSITE_ENABLED='0',
            ATRIO_INTELLIGENCE_ENABLED='0')
        from app import app,db
        import email_receipts as mail
        a,b,g=(app.test_client() for _ in range(3))
        for user in (a,b):
            assert user.post('/api/login',json={'password':'SyntheticDiagnostic123'}).status_code==200
        endpoint='/api/admin/email-diagnostic'
        assert g.get(endpoint).status_code==401
        assert g.post(endpoint,json={}).status_code==401
        secret=Path(tmp)/'synthetic-gmail.json'
        credential={'schema':'atrio-gmail-v1','sender':'sender@example.invalid','scopes':[mail.SCOPE],
                    'client_id':'synthetic-client','client_secret':'SYNTHETIC-SECRET','refresh_token':'synthetic-refresh'}
        calls=[]
        def request(url,body,headers):
            calls.append(url)
            if url==mail.TOKEN_URL:
                assert b'SYNTHETIC-SECRET' in body
                return {'access_token':'SYNTHETIC-TOKEN','scope':mail.SCOPE}
            assert url==mail.SEND_URL
            assert headers['Authorization']=='Bearer SYNTHETIC-TOKEN'
            raw=base64.urlsafe_b64decode(json.loads(body)['raw'])
            msg=BytesParser(policy=policy.default).parsebytes(raw)
            assert msg['To']=='sender@example.invalid'
            assert msg['Subject']==mail.DIAG_SUBJECT
            assert ' '.join(msg.get_body().get_content().split())==mail.DIAG_BODY
            assert not msg['Cc'] and not msg['Bcc']
            return {'id':'synthetic-accepted'}
        tables=('products','tabs','orders','order_items','payments','receipt_contacts','receipt_bindings','receipt_outbox','audit')
        def snapshot():
            with db() as c:return {t:[tuple(r) for r in c.execute('SELECT * FROM '+t)] for t in tables}
        baseline=snapshot()
        with patch.object(mail,'SECRET_PATH',secret),patch.object(mail,'request_json',side_effect=request):
            assert a.get(endpoint).json==dict(available=False,status='not_started',nonce=None)
            assert a.post(endpoint,json=dict(nonce='a'*48,confirmed=True)).status_code==403
            assert calls==[]
            secret.write_text(json.dumps(credential))
            view=a.get(endpoint).json
            assert view['available'] and view['status']=='not_started'
            second_view=b.get(endpoint).json
            assert second_view['nonce']!=view['nonce']
            assert calls==[]
            assert a.post(endpoint,json=dict(nonce='x'*48,confirmed=True)).status_code==403
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=False)).status_code==403
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True,to='wrong@example.invalid')).status_code==403
            assert b.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==403
            with patch.dict(os.environ,{'ATRIO_GMAIL_ENABLED':'1'}):
                assert a.get(endpoint).json['available']==False
                assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==409
            secret.unlink()
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==409
            secret.write_text(json.dumps(credential))
            r=a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True))
            assert r.status_code==200 and r.json['status']=='accepted',r.get_data(as_text=True)
            assert calls==[mail.TOKEN_URL,mail.SEND_URL]
            assert a.get(endpoint).json['status']=='accepted'
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==409
            assert b.post(endpoint,json=dict(nonce=second_view['nonce'],confirmed=True)).status_code==409
            assert calls==[mail.TOKEN_URL,mail.SEND_URL]
            assert snapshot()==baseline
            with db() as c:
                v=c.execute('SELECT value FROM settings WHERE key=?',(mail.DIAG_KEY,)).fetchone()[0]
                assert 'sender@example.invalid' not in v and 'SYNTHETIC' not in v
                c.execute('DELETE FROM settings WHERE key=?',(mail.DIAG_KEY,))
            # Separate synthetic scenario: a token failure is definitive.
            with patch.object(mail,'token',side_effect=ValueError('SYNTHETIC-SECRET')):
                assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).json['status']=='failed'
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==409
            with db() as c:c.execute('DELETE FROM settings WHERE key=?',(mail.DIAG_KEY,))
            with patch.object(mail,'send',side_effect=TimeoutError('SYNTHETIC-TOKEN')):
                assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).json['status']=='uncertain'
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==409
            assert snapshot()==baseline
            # Simulated interrupted process: stale durable claim remains
            # permanently ineligible, read returns uncertainty (no resend).
            with db() as c:c.execute('UPDATE settings SET value=? WHERE key=?',
                (json.dumps(dict(status='sending',started_at='2000-01-01T00:00:00+00:00')),mail.DIAG_KEY))
            assert a.get(endpoint).json['status']=='uncertain'
            assert a.post(endpoint,json=dict(nonce=view['nonce'],confirmed=True)).status_code==409
        html=a.get('/painel').get_data(as_text=True)
        assert 'Enviar teste para meu Gmail' in html and '/static/email_receipts.js?v=2' in html
        assert snapshot()==baseline

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='scenario':scenario()
    else:unittest.main()
