"""Run with python check_atendimento.py. Uses a temporary database only."""
import hashlib
import hmac
import os
import secrets
import tempfile


def check(folder):
    secret = secrets.token_hex(32)
    password = secrets.token_urlsafe(16)
    os.environ.update(DATABASE_PATH=os.path.join(folder, 'test.db'), ATRIO_TEST='1',
                      ATRIO_ONLINE='1', ADMIN_PASSWORD=password, SECRET_KEY=secret)
    from app import app, db
    app.testing = True
    admin, ana, bia = [app.test_client() for _ in range(3)]
    app.config['PREFERRED_URL_SCHEME'] = 'https'
    assert admin.post('/api/login', json={'password':password}).status_code == 200

    def code(n):
        return hmac.new(secret.encode(), f'atrio/mesa/{n}'.encode(), hashlib.sha256).hexdigest()

    def order(client, n, **extra):
        data = dict(name='Ana', table=n, table_code=code(n),
                    items=[dict(id=1, qty=1, options=['Extra'])])
        data.update(extra)
        return client.post('/api/orders', json=data)

    def tabs():
        return admin.get('/api/admin/state?operacao=1').json['tabs']

    def tracked(client, response):
        return client.get('/api/tracking/'+response.json['tracking']).json

    product = ana.get('/api/products').json[0]
    product.update(name='Café', price=600, cost=200, team_price=400, recipe='20 g', steps='Coar',
                   vessel='Xícara', options=[dict(name='Extra', price=100)])
    assert admin.patch('/api/admin/products/1',json=product).status_code == 200
    assert 'recipe' not in ana.get('/api/products').json[0]
    assert ana.get('/api/admin/recipe/1').status_code == 401
    assert admin.get('/api/admin/recipe/1').json['steps']=='Coar'
    assert admin.get('/api/admin/qr/8?base=https://example.org').mimetype=='image/svg+xml'
    assert ana.get('/estudio?qr='+code(1)).status_code==404
    assert ana.get('/estudio?qr='+code(8)).status_code==200
    assert order(ana,8,location='Maca',table_code=code(1)).status_code==403
    assert order(ana,8).status_code==400
    first=order(ana,8,location='Maca',bed=2)
    order(bia,8,location='Maca',bed=2)
    order(ana,8,location='Maca',bed=2,previous=first.json['tracking'])
    assert sorted(t['total'] for t in tabs())==[700,1400]
    assert all(t['table_no']<0 and t['studio_location']=='Maca 2' for t in tabs())
    a=order(ana,1)
    b=order(bia,1,name='Bia',items=[dict(id=1,qty=2)])
    assert tracked(ana,a)['total']==700 and tracked(bia,b)['total']==1200
    assert tracked(ana,a)['items'][0]['customization']=='Extra'
    assert ana.get('/api/tracking/unknown').status_code==404
    tab=tabs()[-1]
    path='/api/admin/tabs/'+str(tab['id'])
    def toggle(enabled,client=admin):
        ids=[i['id'] for o in tabs()[-1]['orders'] for i in o['items']]
        return client.post(path+'/team',json=dict(enabled=enabled,items=ids)).status_code
    assert toggle(True,ana)==401
    assert toggle(True)==200 and tracked(ana,a)['total']==500
    c=order(ana,1)
    assert tracked(ana,c)['total']==500
    assert toggle(False)==200 and tabs()[-1]['total']==2600
    assert toggle(True)==200 and tabs()[-1]['total']==1800
    with db() as conn:
        conn.execute("UPDATE orders SET status='Entregue' WHERE tab_id=?",(tab['id'],))
    def pay(amount):
        return admin.post(path+'/close',json=dict(payments=[dict(method='Pix',amount=amount)]))
    assert pay(100).status_code==200 and toggle(False)==409
    assert pay(1700).status_code==200
    assert 'items' not in tracked(ana,a) and 'items' not in tracked(bia,b)
    assert len(tabs())==2
    print('OK: QR, studio isolation, private recipe, tracking, prices, payments and closure')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        check(folder)
