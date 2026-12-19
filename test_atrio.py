import os, tempfile, unittest, sqlite3
from io import BytesIO
from zipfile import ZipFile
from pathlib import Path

tmp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_PATH=str(Path(tmp.name)/'atrio.db'),ADMIN_PASSWORD='TesteSeguro123',ATRIO_TEST='1')
import app

class Fluxos(unittest.TestCase):
    def test_logo_e_tela(self):
        client=app.app.test_client()
        for route in ('/painel','/equipe','/mesa/1','/mesa/7'):
            page=client.get(route)
            self.assertEqual(page.status_code,200)
            self.assertIn('/static/logo.jpg?v=201',page.get_data(as_text=True))
        logo=client.get('/static/logo.jpg?v=201')
        self.assertEqual(logo.status_code,200)
        self.assertEqual(logo.mimetype,'image/jpeg')
        self.assertTrue(logo.data.startswith(b'\xff\xd8'))
        logo.close()
        self.assertEqual(client.post('/api/login',json={'password':'SenhaErradaç'}).status_code,401)

    def test_fluxo_completo(self):
        client=app.app.test_client()
        admin=app.app.test_client()
        team=app.app.test_client()
        def post(c,path,data):return c.post(path,json=data)
        self.assertEqual(client.get('/api/admin/state').status_code,401)
        self.assertEqual(post(admin,'/api/login',{'password':'TesteSeguro123'}).status_code,200)
        state=admin.get('/api/admin/state').json
        p=state['products'][0]
        p.update(stock=5,price=1000,team_price=600,cost=300,commission=1000,options=[{'name':'Aveia','price':200,'group':'leite'}])
        self.assertEqual(admin.patch('/api/admin/products/'+str(p['id']),json=p).status_code,200)
        public=client.get('/api/products').json[0]
        self.assertFalse({'cost','team_price','commission','stock'} & set(public))
        result=post(client,'/api/orders',{'table':1,'name':'Teste','items':[{'id':p['id'],'qty':2,'options':['Aveia']}]})
        self.assertEqual(result.status_code,201,result.get_data(as_text=True))
        self.assertEqual(client.get('/api/tracking/'+result.json['tracking']).json['status'],'Novo')
        t=admin.get('/api/admin/state').json['tabs'][0]
        self.assertEqual(t['total'],2400)
        document=f"/balcao/comandas/{t['id']}"
        self.assertEqual(client.get(document+'/consumacao').status_code,401)
        self.assertIn('R$ 24,00',admin.get(document+'/consumacao').get_data(as_text=True))
        self.assertEqual(admin.get(document+'/recibo').status_code,409)
        self.assertEqual(post(admin,f"/api/admin/tabs/{t['id']}/close",{'payments':[{'method':'Pix','amount':1000}]}).json['balance'],1400)
        self.assertEqual(post(admin,f"/api/admin/tabs/{t['id']}/close",{'payments':[{'method':'Dinheiro','amount':1000},{'method':'Débito','amount':400}]}).json['balance'],0)
        self.assertTrue(client.get('/api/tracking/'+result.json['tracking']).json['paid'])
        receipt=admin.post(document+'/recibo',data={'payer':'Matera Engenharia','payer_id':'123'})
        self.assertEqual(receipt.status_code,200)
        self.assertIn('Matera Engenharia',receipt.get_data(as_text=True))
        self.assertIn('R$ 24,00',receipt.get_data(as_text=True))
        self.assertIn('Débito',receipt.get_data(as_text=True))
        self.assertEqual(admin.get('/api/admin/comandas/encerradas').json[0]['id'],t['id'])
        result=post(client,'/api/orders',{'table':2,'name':'Teste','items':[{'id':p['id'],'qty':1}]})
        self.assertEqual(admin.patch('/api/admin/orders/'+str(result.json['order_id']),json={'status':'Cancelado','reason':'Teste'}).status_code,200)
        self.assertEqual(post(admin,'/api/admin/members/1',{'pin':'5632'}).status_code,200)
        self.assertEqual(post(team,'/api/team/login',{'id':1,'pin':'5632'}).status_code,200)
        self.assertEqual(team.get('/api/team/products').json[0]['price'],600)
        self.assertEqual(post(team,'/api/team/consume',{'items':[{'id':p['id'],'qty':1}]}).status_code,200)
        self.assertEqual(team.get('/api/team/statement').json['balance'],600)
        self.assertEqual(post(admin,'/api/admin/members/1',{'payments':[{'method':'Pix','amount':300}]}).status_code,200)
        self.assertEqual(team.get('/api/team/statement').json['balance'],300)
        self.assertEqual(admin.get('/api/admin/state').json['products'][0]['stock'],2)
        self.assertEqual(post(client,'/api/alerts',{'table':3,'name':'Teste','kind':'Tatuagem'}).status_code,200)
        self.assertEqual(admin.get('/api/admin/state').json['alerts'][0]['kind'],'Tatuagem')
        self.assertEqual(post(admin,'/api/admin/staff',{'password':'Atendente123'}).status_code,200)
        staff=app.app.test_client()
        self.assertEqual(post(staff,'/api/login',{'password':'Atendente123'}).status_code,200)
        self.assertNotIn('products',staff.get('/api/admin/state').json)
        self.assertEqual(staff.get('/api/admin/report').status_code,403)
        self.assertEqual(admin.get('/api/admin/report').status_code,200)
        self.assertEqual(client.get('/balcao/etiquetas').status_code,401)
        label=dict(product='Quiche', prepared='2026-12-14', expires='2026-12-15', copies='2')
        self.assertEqual(staff.post('/balcao/etiquetas',data=label).get_data(as_text=True).count(
            '<h2>Quiche</h2>'), 2)
        self.assertEqual(staff.post('/balcao/etiquetas',data=dict(label,expires='2026-12-13')).status_code,400)
        path='/api/admin/cardapio/exportar'
        self.assertEqual(staff.get(path).status_code,403)
        with ZipFile(BytesIO(admin.get(path).data)) as archive:
            self.assertEqual(set(archive.namelist()),{'index.html','static/logo.jpg','static/style.css'})
            menu=archive.read('index.html').decode()
        self.assertIn('R$ 10,00',menu)
        self.assertIn('Aveia',menu)
        self.assertNotIn('/api/',menu)
        self.assertNotIn('team_price',menu)
        self.assertEqual(client.get('/cardapio').status_code,200)
        with app.db() as c:
            self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],3)
        self.assertTrue(list((Path(tmp.name)/'backups').glob('antes-v2-*.db')))

    def test_pagamento_individual_e_revisao_em_dois_paineis(self):
        first, second, guest = (app.app.test_client() for _ in range(3))
        for panel in (first, second):
            self.assertEqual(panel.post('/api/login', json={'password': 'TesteSeguro123'}).status_code, 200)

        for name in ('Ana', 'Beto'):
            result = guest.post('/api/orders', json={
                'table': 7, 'name': name, 'items': [{'id': 2, 'qty': 1}],
            })
            self.assertEqual(result.status_code, 201)

        state = first.get('/api/admin/state?operacao=1').json
        self.assertNotIn('products', state)
        table = next(tab for tab in state['tabs'] if tab['table_no'] == 7)
        ana = table['people'][0]
        path = f"/api/admin/tabs/{table['id']}/close"
        payment = {
            'customer': 'Ana', 'expected_balance': ana['total'], 'expected_received': 0,
            'payments': [{'method': 'Pix', 'amount': ana['total']}],
        }
        self.assertEqual(first.post(path, json=payment).status_code, 200)
        self.assertEqual(second.post(path, json=payment).status_code, 409)
        receipt = first.get(f"/balcao/comandas/{table['id']}/recibo?cliente=Ana")
        self.assertEqual(receipt.status_code, 200)
        self.assertNotIn('Beto', receipt.get_data(as_text=True))

        order = table['orders'][0]
        order_path = f"/api/admin/orders/{order['id']}"
        change = {'status': 'Em preparo', 'revision': order['revision'],
                  'item_id': order['items'][0]['id']}
        self.assertEqual(first.patch(order_path, json=change).status_code, 200)
        self.assertEqual(second.patch(order_path, json=change).status_code, 409)

if __name__=='__main__': unittest.main()
