"""Synthetic test of the admin-only counter workflow; no real records."""
import hashlib
import hmac
import os
import secrets
import tempfile
import unittest
from pathlib import Path


class ManualOrders(unittest.TestCase):
    def test_manual_order_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            secret=secrets.token_hex(32)
            os.environ.update(DATABASE_PATH=str(Path(folder)/'test.db'),
                ADMIN_PASSWORD='SyntheticManual123', SECRET_KEY=secret,
                ATRIO_TEST='1', ATRIO_ONLINE='1',ATRIO_OFFSITE_ENABLED='0',
                ATRIO_INTELLIGENCE_ENABLED='0')
            from app import app,db
            admin, guest, second=(app.test_client() for _ in range(3))
            for client in (admin,second):
                self.assertEqual(client.post('/api/login',json={'password':'SyntheticManual123'}).status_code,200)
            path='/api/admin/orders/manual'
            def state():
                return admin.get('/api/admin/state?operacao=1').json['tabs']
            def stock():
                with db() as c:return c.execute('SELECT stock FROM products WHERE id=1').fetchone()[0]
            def offer():
                return admin.get('/api/admin/additions').json['key']
            with db() as c:
                c.execute("UPDATE products SET price=1000,team_price=600,stock=10,options='[]' WHERE id=1")
                c.execute('UPDATE products SET price=800,team_price=0 WHERE id=2')
            def body(**changes):
                result=dict(key=offer(),team=False,total=1000,name='Cliente teste',
                    tab_id=None,table=1,delivered=False,item=dict(id=1,qty=1,options=[]))
                result.update(changes);return result
            self.assertEqual(guest.post(path,json=body()).status_code,401)
            self.assertEqual(admin.post(path,json=body(total=999)).status_code,400)
            self.assertEqual(stock(),10)
            self.assertEqual(state(),[])
            data=body()
            first=admin.post(path,json=data)
            self.assertEqual(first.status_code,201,first.get_data(as_text=True))
            tid=first.json['tab_id']
            first_order=first.json['order_id']
            self.assertEqual(second.post(path,json=data).json['duplicate'],True)
            self.assertEqual(second.post(path,json=dict(data,name='Outro')).status_code,409)
            self.assertEqual(second.post(path,json=body()).status_code,409)
            self.assertEqual(state()[0]['total'],1000)
            self.assertEqual(stock(),9)
            self.assertEqual(state()[0]['orders'][0]['status'],'Novo')
            self.assertFalse(state()[0]['team_mode'])
            # A QR guest order can use the same open table.
            code=hmac.new(secret.encode(),b'atrio/mesa/1',hashlib.sha256).hexdigest()
            self.assertEqual(guest.post('/api/orders',json=dict(table=1,table_code=code,
                name='QR teste',items=[dict(id=2,qty=1)])).status_code,201)
            self.assertEqual(len(state()),1)
            # Add a second staff customer to an existing table and preserve normal prices.
            self.assertEqual(admin.post(path,json=body(tab_id=tid,name='Outro cliente',delivered=True)).status_code,201)
            self.assertEqual(admin.post(path,json=body(tab_id=tid,name='OUTRO CLIENTE')).status_code,409)
            # Toggle team explicitly; subsequent staff order inherits the actual mode.
            ids=sorted(i['id'] for o in state()[0]['orders'] for i in o['items'])
            self.assertEqual(admin.post(f'/api/admin/tabs/{tid}/team',json={'enabled':True,'items':ids}).status_code,200)
            self.assertEqual(admin.post(path,json=body(tab_id=tid,name='Equipe',team=False)).status_code,400)
            self.assertEqual(stock(),8)
            self.assertEqual(admin.post(path,json=body(tab_id=tid,name='Equipe',team=True,total=600)).status_code,201)
            # Existing manual customer accepts another item through normal additions flow.
            result=admin.post(f'/api/admin/tabs/{tid}/add',json=dict(key=offer(),parent=first_order,
                team=True,total=600,item=dict(id=1,qty=1),delivered=True))
            self.assertEqual(result.status_code,201,result.get_data(as_text=True))
            self.assertEqual(stock(),6)
            # New studio orders remain separate even if they share a location and name.
            studio=body(table=8,location='Maca',bed='2',delivered=True)
            a=admin.post(path,json=studio)
            b=admin.post(path,json=dict(studio,key=offer()))
            self.assertEqual(a.status_code,201);self.assertEqual(b.status_code,201)
            self.assertNotEqual(a.json['tab_id'],b.json['tab_id'])
            s=[t for t in state() if t['table_no']<0]
            self.assertEqual(len(s),2)
            self.assertTrue(all(t['studio_location']=='Maca 2' for t in s))
            self.assertEqual(admin.post(path,json=body(table=8,location='Inválido')).status_code,400)
            self.assertEqual(stock(),4)
            self.assertEqual(len(state()),3)
            with db() as c:
                self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')


if __name__=='__main__':
    unittest.main()
