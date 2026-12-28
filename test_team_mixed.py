"""Synthetic integration test for a mixed-price team tab (no production DB)."""
import os
import tempfile
import unittest
from pathlib import Path


class MixedTeam(unittest.TestCase):
    def test_mixed_prices_and_closing(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.update(DATABASE_PATH=str(Path(tmp)/'mixed.db'),
                              ADMIN_PASSWORD='SyntheticTeam123', ATRIO_TEST='1')
            from app import app, db
            admin=app.test_client()
            guest=app.test_client()
            self.assertEqual(admin.post('/api/login',json={'password':'SyntheticTeam123'}).status_code,200)
            products=admin.get('/api/admin/state').json['products'][:3]
            for p,(regular,special) in zip(products,[(1600,0),(1000,600),(800,0)]):
                p.update(price=regular,team_price=special,stock=None,cost=100,
                         options=[{'name':'Extra','price':200,'group':'extra'}])
                self.assertEqual(admin.patch('/api/admin/products/'+str(p['id']),json=p).status_code,200)
            ids=[p['id'] for p in products]
            response=guest.post('/api/orders',json={'table':6,'name':'Equipe teste',
                       'items':[{'id':i,'qty':1} for i in ids]})
            self.assertEqual(response.status_code,201)
            def tab():
                return admin.get('/api/admin/state?operacao=1').json['tabs'][0]
            t=tab()
            self.assertEqual(t['total'],3400)
            tid=t['id']
            # Recreate a legacy zero team snapshot and a pre-snapshot item.
            with db() as c:
                c.execute('UPDATE order_items SET team_unit=0 WHERE product_id=?',(ids[0],))
                c.execute('UPDATE order_items SET list_unit=NULL,team_unit=NULL WHERE product_id=?',(ids[2],))
                c.execute('UPDATE products SET team_price=0 WHERE id=?',(ids[0],))
            def toggle(enabled):
                item_ids=sorted(i['id'] for o in tab()['orders'] if o['status']!='Cancelado' for i in o['items'])
                return admin.post(f'/api/admin/tabs/{tid}/team',json={'enabled':enabled,'items':item_ids})
            self.assertEqual(toggle(True).status_code,200)
            self.assertTrue(tab()['team_mode'])
            self.assertEqual(tab()['total'],3000)
            self.assertEqual([i['unit_price'] for i in tab()['orders'][0]['items']],[1600,600,800])
            self.assertEqual(toggle(False).status_code,200)
            self.assertEqual(tab()['total'],3400)
            self.assertEqual(toggle(True).status_code,200)
            # A new item with no special rate + extra keeps the regular rate.
            data=admin.get('/api/admin/additions').json
            offer=next(p for p in data['products'] if p['id']==ids[0])
            self.assertEqual(offer['team_price'],1600)
            added=admin.post(f'/api/admin/tabs/{tid}/add',json={
                'key':data['key'],'parent':response.json['order_id'],'team':True,'delivered':True,
                'total':1800,'item':{'id':ids[0],'qty':1,'options':['Extra']}})
            self.assertEqual(added.status_code,201,added.get_data(as_text=True))
            # New discounted item keeps full surcharge.
            new=guest.post('/api/orders',json={'table':6,'name':'Equipe teste',
                   'items':[{'id':ids[1],'qty':1,'options':['Extra']}]})
            self.assertEqual(new.status_code,201)
            self.assertEqual(tab()['total'],5600)
            self.assertEqual(toggle(False).status_code,200)
            self.assertEqual(tab()['total'],6400)
            self.assertEqual(toggle(True).status_code,200)
            self.assertEqual(tab()['total'],5600)
            # Receiving partial payment must keep the price table locked.
            path=f'/api/admin/tabs/{tid}/close'
            first=admin.post(path,json={'payments':[{'method':'Pix','amount':1000}]})
            self.assertEqual(first.status_code,200)
            self.assertEqual(toggle(False).status_code,409)
            final=admin.post(path,json={'payments':[{'method':'Dinheiro','amount':4600}]})
            self.assertEqual(final.status_code,200,final.get_data(as_text=True))
            self.assertEqual(final.json['balance'],0)
            self.assertEqual(admin.get('/api/admin/state?operacao=1').json['tabs'],[])
            self.assertTrue(guest.get('/api/tracking/'+response.json['tracking']).json['paid'])


if __name__=='__main__':
    unittest.main()
