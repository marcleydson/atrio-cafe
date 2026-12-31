"""Synthetic test only. No network or real recipients."""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

class ReceiptTests(unittest.TestCase):
    def test_isolated_api_flow_and_outbox(self):
        # Fresh interpreter: other suites also define their own databases.
        result=subprocess.run([sys.executable,__file__,'scenario'],capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertNotIn('SENSITIVE-SYNTHETIC-SECRET',result.stdout+result.stderr)
        self.assertNotIn('SYNTHETIC-TOKEN',result.stdout+result.stderr)

def scenario():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATABASE_PATH=str(Path(tmp)/'receipt-test.db'),ADMIN_PASSWORD='SyntheticOnly123',
            ATRIO_TEST='1',ATRIO_ONLINE='0',ATRIO_GMAIL_ENABLED='0',ATRIO_OFFSITE_ENABLED='0',
            ATRIO_INTELLIGENCE_ENABLED='0')
        from app import app,db
        import email_receipts as mail
        a,g=app.test_client(),app.test_client()
        assert a.post('/api/login',json={'password':'SyntheticOnly123'}).status_code==200
        reg='/api/admin/receipt-contacts'
        assert g.get(reg).status_code==401
        assert g.post(reg,json={}).status_code==401
        assert a.post(reg,json=dict(name='Falso',kind='Equipe',email='bad\r\nBcc:test@example.invalid',
            whatsapp='',preference='email',consent=True)).status_code==400
        def register(name,email,consent=True):
            r=a.post(reg,json=dict(name=name,kind='Equipe',email=email,whatsapp='',
                preference='email' if consent else 'none',consent=consent))
            assert r.status_code==200,r.get_data(as_text=True)
            return r.json['id']
        alice=register('Pessoa A','alice@example.invalid')
        bob=register('Pessoa B','bob@example.invalid',False)
        c=next(c for c in a.get(reg).json['contacts'] if c['id']==bob)
        assert a.post(reg,json=dict(c,email='alice@example.invalid',consent=False)).status_code==409
        assert next(c for c in a.get(reg).json['contacts'] if c['id']==bob)['email']=='bob@example.invalid'
        composed=register('JOSÉ','jose@example.invalid')
        with db() as c:
            c.execute("UPDATE products SET price=1600,team_price=1200,options='[]' WHERE id=1")
            c.execute("UPDATE products SET price=1700,team_price=0,options='[]' WHERE id=2")
            c.execute("UPDATE products SET name='Produto de B NÃO divulgar',price=800,team_price=0 WHERE id=3")
        def raw_manual(name,contact,table=1,tid=None,product=1,qty=1,total=1600,team=False):
            return a.post('/api/admin/orders/manual',json=dict(key=secrets.token_hex(20),table=table,tab_id=tid,
                name=name,contact_id=contact,delivered=True,team=team,total=total,
                item=dict(id=product,qty=qty,options=[])))
        def manual(*args,**kwargs):
            r=raw_manual(*args,**kwargs)
            assert r.status_code==201,r.get_data(as_text=True)
            return r.json['tab_id'],r.json['order_id']
        def close(tid,amount,person=None):
            data=dict(payments=[dict(method='Pix',amount=amount)] if amount else [])
            if person is not None:data['customer']=person
            return a.post(f'/api/admin/tabs/{tid}/close',json=data)
        def outbox():
            with db() as c:return [dict(r) for r in c.execute('SELECT * FROM receipt_outbox ORDER BY id')]
        def account(tid,name,**extra):
            return a.post(f'/api/admin/tabs/{tid}/receipt-contact',json=dict(customer=name,**extra))
        def manual_send(tid,name,confirm=False,view=None):
            v=view or account(tid,name).json
            return account(tid,name,action='send',contact_id=v['contact']['id'],
                revision=v['contact']['revision'],fingerprint=v['data']['fingerprint'],key=v['key'],confirm_resend=confirm)
        def state(tid):
            return next(t for t in a.get('/api/admin/state').json['tabs'] if t['id']==tid)
        def deliver(captured,fail=None):
            with patch.object(mail,'read_credentials',return_value=dict(sender='sender@example.invalid')), \
                 patch.object(mail,'token',return_value='SYNTHETIC-TOKEN'), \
                 patch.object(mail,'send',side_effect=fail or (lambda *args:captured.append(args) or {'id':'synthetic'})):
                return mail.deliver_one(db)
        # Disabled config: no delivery work, even after payment.
        disabled,_=manual('Pessoa A',alice,table=7)
        assert close(disabled,1600).status_code==200
        assert not outbox()
        assert manual_send(disabled,'Pessoa A').status_code==409
        assert 'alice@example.invalid' not in g.get('/api/products').get_data(as_text=True)
        # Occupied table: no silent binding of legacy same-name account, not
        # even via a Unicode-equivalent spelling. No new orders are committed.
        qr=g.post('/api/orders',json=dict(table=4,name='Pessoa B',items=[dict(id=1,qty=1)]))
        assert qr.status_code==201
        with db() as c:qtid=c.execute('SELECT tab_id FROM orders WHERE id=?',(qr.json['order_id'],)).fetchone()[0]
        r=raw_manual('Pessoa B',bob,tid=qtid)
        assert r.status_code==409 and 'Cadastro / e-mail' in r.json['error']
        assert state(qtid)['total']==1600 and account(qtid,'Pessoa B').json['contact'] is None
        qr=g.post('/api/orders',json=dict(table=5,name='JOSÉ',items=[dict(id=1,qty=1)]))
        assert qr.status_code==201
        with db() as c:utid=c.execute('SELECT tab_id FROM orders WHERE id=?',(qr.json['order_id'],)).fetchone()[0]
        assert raw_manual('JOSÉ',composed,tid=utid).status_code==409
        assert raw_manual('JOSÉ',None,tid=utid).status_code==409
        assert state(utid)['total']==1600 and account(utid,'JOSÉ').json['contact'] is None
        v=account(utid,'JOSÉ').json
        assert account(utid,'JOSÉ',action='link',contact_id=composed,fingerprint=v['data']['fingerprint'],confirmed=False).status_code==400
        assert account(utid,'JOSÉ',action='link',contact_id=composed,fingerprint=v['data']['fingerprint'],confirmed=True).status_code==200
        assert account(utid,'JOSÉ').json['contact']['id']==composed
        # Even when all prior items are cancelled, a stable binding remains;
        # another customer cannot reuse the name accidentally.
        ctid,coid=manual('Pessoa A',alice,table=6)
        assert a.patch('/api/admin/orders/'+str(coid),json=dict(status='Cancelado',reason='Teste')).status_code==200
        assert raw_manual('Pessoa A',None,tid=ctid).status_code==409
        assert raw_manual('Pessoa A',bob,tid=ctid).status_code==409
        assert raw_manual('Pessoa A',alice,tid=ctid).status_code==201
        with patch.object(mail,'configured',return_value=True):
            tid,oid=manual('Pessoa A',alice,qty=2,total=3200)
            # Explicit team mode only, and later non-team product remains normal.
            ids=sorted(i['id'] for o in state(tid)['orders'] for i in o['items'])
            assert a.post(f'/api/admin/tabs/{tid}/team',json={'enabled':True,'items':ids}).status_code==200
            assert a.post(f'/api/admin/tabs/{tid}/add',json=dict(key=secrets.token_hex(20),parent=oid,
                team=True,total=1700,item=dict(id=2,qty=1,options=[]),delivered=True)).status_code==201
            manual('Pessoa B',bob,tid=tid,product=3,total=800,team=True)
            assert g.post('/api/orders',json=dict(table=1,name='Pessoa A',items=[dict(id=1,qty=1)])).status_code==400
            # First, manually send a pending consumption summary, not a receipt.
            v=account(tid,'Pessoa A').json
            assert v['data']['total']==4100
            assert g.post(f'/api/admin/tabs/{tid}/receipt-contact',json=dict(customer='Pessoa A')).status_code==401
            assert manual_send(tid,'Pessoa A',view=v).status_code==200
            assert manual_send(tid,'Pessoa A',view=v).json['duplicate']
            assert manual_send(tid,'Pessoa A').status_code==409
            assert len(outbox())==1
            captured=[]
            assert deliver(captured)
            assert outbox()[0]['status']=='sent'
            assert captured[0][2]=='alice@example.invalid'
            assert 'Saldo: R$ 41,00' in captured[0][4] and 'R$ 12,00/un.' in captured[0][4]
            assert 'NÃO divulgar' not in captured[0][4] and 'Pessoa B' not in captured[0][4]
            assert close(tid,4200,'Pessoa A').status_code==400
            assert len(outbox())==1
            assert close(tid,4000,'Pessoa A').status_code==200
            assert len(outbox())==1
            assert close(tid,100,'Pessoa A').status_code==200
            assert len(outbox())==2 and outbox()[-1]['kind']=='receipt'
            assert close(tid,100,'Pessoa A').status_code==409
            assert close(tid,800).status_code==200
            assert len(outbox())==2  # duplicate closing + opted-out B
            # Correct after payment but before delivery: void the erroneous
            # payment of 100, and reduce the actual total by exactly 100.
            d=a.get(f'/api/admin/tabs/{tid}/adjust').json
            edited=next(i for i in d['items'] if i['order_id']==oid)
            invalid=next(p for p in d['payments'] if p['amount']==100)
            r=a.post(f'/api/admin/tabs/{tid}/adjust',json=dict(fingerprint=d['fingerprint'],
                reason='Ajuste sintético',items=[dict(id=edited['id'],qty=edited['qty'],discount=100)],
                voids=[invalid['id']],confirm_unreceived=True))
            assert r.status_code==200,r.get_data(as_text=True)
            assert deliver(captured) and len(captured)==1
            assert outbox()[-1]['status']=='cancelled'
            assert account(tid,'Pessoa A').json['data']['paid']==4000
            assert manual_send(tid,'Pessoa A').status_code==200
            assert deliver(captured)
            assert len(captured)==2 and 'Abatimento: R$ 1,00' in captured[-1][4]
            assert 'Pago: R$ 40,00' in captured[-1][4] and 'Saldo: R$ 0,00' in captured[-1][4]
            assert 'NÃO divulgar' not in captured[-1][4]
            assert manual_send(tid,'Pessoa A').status_code==409
            assert manual_send(tid,'Pessoa A',confirm=True).status_code==200
            assert deliver(captured,TimeoutError('SENSITIVE-SYNTHETIC-SECRET'))
            assert outbox()[-1]['status']=='uncertain'
            assert manual_send(tid,'Pessoa A').status_code==409
            assert not deliver(captured) # no silent repeat
            # Contact edit invalidates a pending automatic job.
            t,_=manual('Pessoa A',alice,table=2)
            assert close(t,1600).status_code==200
            assert outbox()[-1]['status']=='pending'
            c=next(c for c in a.get(reg).json['contacts'] if c['id']==alice)
            c.update(preference='none',consent=False)
            assert a.post(reg,json=c).status_code==200
            assert outbox()[-1]['status']=='cancelled'
            assert not deliver(captured)
            # No inferred links for same names, even with an enrolled contact.
            p=g.post('/api/orders',json=dict(table=3,name='Pessoa B',items=[dict(id=1,qty=1)]))
            assert p.status_code==201
            with db() as c:other=c.execute('SELECT tab_id FROM orders WHERE id=?',(p.json['order_id'],)).fetchone()[0]
            assert close(other,1600).status_code==200
            assert account(other,'Pessoa B').json['contact'] is None
        # UI entry points available in the same authenticated panel.
        pane=a.get('/painel').get_data(as_text=True)
        assert 'receiptContactDialog' in pane and 'email_receipts.js?v=1' in pane
        assert a.get('/static/email_receipts.js').status_code==200
        with db() as c:assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='scenario':scenario()
    else:unittest.main()
