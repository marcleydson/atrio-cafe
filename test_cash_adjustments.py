"""Synthetic-only correction tests; never import with production database."""
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

tmp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_PATH=str(Path(tmp.name)/'cash.db'),ADMIN_PASSWORD='SyntheticCorrection123',
                  ATRIO_TEST='1',ATRIO_ONLINE='0',ATRIO_OFFSITE_ENABLED='0',ATRIO_INTELLIGENCE_ENABLED='0')
from app import app,db,DB
from intelligence.atrio_intelligence import snapshot

class Corrections(unittest.TestCase):
    def setUp(self):
        self.admin=app.test_client();self.guest=app.test_client()
        self.assertEqual(self.admin.post('/api/login',json={'password':'SyntheticCorrection123'}).status_code,200)
        ps=self.admin.get('/api/admin/state').json['products'][:2]
        self.combo,self.capp=ps
        for p,name,price in ((self.combo,'Combo sintético',1600),(self.capp,'Cappuccino sintético',1700)):
            p.update(name=name,price=price,team_price=price,stock=10,cost=200,options=[])
            self.assertEqual(self.admin.patch('/api/admin/products/'+str(p['id']),json=p).status_code,200)

    def order(self,table,items,person='Cliente fictício'):
        r=self.guest.post('/api/orders',json={'table':table,'name':person,'items':items})
        self.assertEqual(r.status_code,201,r.get_data(as_text=True))
        oid=r.json['order_id']
        with db() as c:tid=c.execute('SELECT tab_id FROM orders WHERE id=?',(oid,)).fetchone()[0]
        return oid,tid,r.json['tracking']

    def pay(self,tid,entries,person=None):
        data={'payments':entries}
        if person:data['customer']=person
        r=self.admin.post(f'/api/admin/tabs/{tid}/close',json=data)
        self.assertEqual(r.status_code,200,r.get_data(as_text=True))
        return r.json

    def test_closed_duplicate_and_false_receipt(self):
        # Exact synthetic shape from the reported failure: $49 consumed on screen,
        # $32 real, $17 false, actual quantity 1 + 1, $1 justified abatement.
        person='Pessoa fictícia'
        oid,tid,_=self.order(1,[{'id':self.combo['id'],'qty':2},{'id':self.capp['id'],'qty':1}],person)
        self.assertEqual(self.pay(tid,[{'method':'Pix','amount':3200}],person)['balance'],1700)
        self.assertEqual(self.pay(tid,[{'method':'Dinheiro','amount':1700}])['balance'],0)
        path=f'/api/admin/tabs/{tid}/adjust'
        self.assertEqual(self.guest.get(path).status_code,401)
        self.assertEqual(self.guest.post(path,json={}).status_code,401)
        day=datetime.now(timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo('America/Maceio')).date().isoformat()
        closing=self.admin.post('/api/admin/cash',json=dict(day=day,counted=0,note='Conferência sintética'))
        self.assertEqual(closing.status_code,200)
        before=self.admin.get(path).json
        self.assertEqual((before['total'],before['received']),(4900,4900))
        self.assertTrue(before['tab']['closed_at'])
        combo,capp=before['items'];legit,false=before['payments']
        data={'fingerprint':before['fingerprint'],'reason':'Duplicidade; recebimento de R$17 nunca ocorreu; erro cálculo.',
              'items':[{'id':combo['id'],'qty':1,'discount':100,'stock':'return'}],
              'voids':[false['id']],'confirm_unreceived':True}
        # Wrong received row, missing explicit confirmation, no balancing waiver:
        for bad in (dict(data,voids=[legit['id']]),dict(data,confirm_unreceived=False),
                    dict(data,items=[dict(data['items'][0],discount=0)]),
                    dict(data,items=[dict(data['items'][0],discount=200)])):
            self.assertGreaterEqual(self.admin.post(path,json=bad).status_code,400)
            self.assertEqual(self.admin.get(path).json['fingerprint'],before['fingerprint'])
        result=self.admin.post(path,json=data)
        self.assertEqual(result.status_code,200,result.get_data(as_text=True))
        self.assertEqual(result.json,dict(ok=True,total=3200,received=3200,balance=0))
        after=self.admin.get(path).json
        self.assertEqual(after['tab']['closed_at'],before['tab']['closed_at'])
        self.assertTrue(after['tab']['paid']);self.assertEqual(after['tab']['payment'],'Pix')
        self.assertEqual(after['items'][0]['qty'],1)
        self.assertEqual(after['items'][0]['current_stock'],9)
        self.assertEqual(after['payments'][0],legit)
        self.assertEqual(after['payments'][1]['amount'],1700)
        self.assertTrue(after['payments'][1]['voided_at'])
        self.assertEqual(self.admin.post(path,json=data).status_code,409)
        document=self.admin.get(f'/balcao/comandas/{tid}/recibo?cliente={person}')
        self.assertEqual(document.status_code,200)
        html=document.get_data(as_text=True)
        self.assertIn('R$ 32,00',html);self.assertIn('Abatimento',html)
        self.assertNotIn('Dinheiro: R$ 17,00',html)
        with db() as c:
            a=c.execute("SELECT details FROM audit WHERE action='correção de comanda' ORDER BY id DESC").fetchone()[0]
            self.assertIn('"unidades_repostas": 1',a)
            self.assertIn('"amount": 1700',a)
        report=self.admin.get('/api/admin/report?day='+day).json
        self.assertTrue(any(x['abatimento']==100 and x['qty']==1 and x['total']==1500 for x in report['items']))
        self.assertEqual(report['payments'],[dict(method='Pix',total=3200)])
        self.assertEqual(report['cash'][0]['expected'],1700)
        self.assertEqual(report['cash'][0]['expected_current'],0)
        table=snapshot(DB,days=1)['Diario'][-1]
        self.assertEqual(table[1],3200)
        self.assertEqual(table[2],3200)
        self.assertEqual(table[6],3200)

    def test_open_partial_cancel_line_and_keep_stock(self):
        oid,tid,token=self.order(2,[{'id':self.combo['id'],'qty':2},{'id':self.capp['id'],'qty':1}])
        self.pay(tid,[{'method':'Débito','amount':1700}],'Cliente fictício')
        path=f'/api/admin/tabs/{tid}/adjust'
        d=self.admin.get(path).json;combo,capp=d['items']
        # Remove invalid tracked combo line, but choose not to return stock.
        e=dict(id=combo['id'],qty=0,discount=0,stock='keep')
        request={'fingerprint':d['fingerprint'],'reason':'Lançamento indevido; produto descartado.','items':[e]}
        self.assertGreaterEqual(self.admin.post(path,json=dict(request,items=[dict(e,stock=None)])).status_code,400)
        result=self.admin.post(path,json=request)
        self.assertEqual(result.status_code,200,result.get_data(as_text=True))
        self.assertEqual(result.json['balance'],0)
        after=self.admin.get(path).json
        self.assertEqual(len(after['items']),1)
        self.assertEqual(after['received'],1700)
        self.assertEqual(after['items'][0]['id'],capp['id'])
        tracked=self.guest.get('/api/tracking/'+token).json
        self.assertEqual(len(tracked['items']),1)
        self.assertEqual(tracked['total'],1700)
        with db() as c:
            self.assertEqual(c.execute('SELECT stock FROM products WHERE id=?',(self.combo['id'],)).fetchone()[0],8)
        self.assertEqual(self.pay(tid,[])['balance'],0)

    def test_other_customers_protected_and_stale_snapshot(self):
        _,tid,_=self.order(3,[{'id':self.combo['id'],'qty':2}],'Pessoa A')
        self.order(3,[{'id':self.capp['id'],'qty':1}],'Pessoa B')
        self.pay(tid,[{'method':'Pix','amount':3200}],'Pessoa A')
        path=f'/api/admin/tabs/{tid}/adjust'
        d=self.admin.get(path).json
        # Although overall balance allows $16 reduction, paid A cannot be reduced.
        e=dict(id=d['items'][0]['id'],qty=1,discount=0,stock='return')
        stale=dict(fingerprint=d['fingerprint'],reason='Erro teste',items=[e])
        self.assertEqual(self.admin.post(path,json=stale).status_code,409)
        self.pay(tid,[{'method':'Crédito','amount':100}],'Pessoa B')
        self.assertEqual(self.admin.post(path,json=stale).status_code,409)
        self.assertEqual(self.admin.get(path).json['items'][0]['qty'],2)

if __name__=='__main__':unittest.main()
