"""Run with python check_atendimento.py. Uses a temporary database only."""
import hashlib
import json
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
    alice=order(ana,3)
    bob=order(bia,3,name='Bia')
    tab=tabs()[-1]
    add='/api/admin/tabs/'+str(tab['id'])+'/add'
    assert ana.get('/api/admin/additions').status_code==401
    def new_key():
        return admin.get('/api/admin/additions').json['key']
    def stock():
        with db() as conn:
            return conn.execute('SELECT stock FROM products WHERE id=1').fetchone()[0]
    with db() as conn:
        conn.execute('UPDATE products SET stock=2 WHERE id=1')
    body=dict(key=new_key(),parent=alice.json['order_id'],team=False,delivered=True,
              item=dict(id=1,qty=1,options=['Extra']),total=700)
    assert ana.post(add,json=body).status_code==401
    assert admin.post(path+'/add',json=body).status_code==409
    assert admin.post(add,json=dict(body,parent=first.json['order_id'])).status_code==409
    assert admin.post(add,json=dict(body,total=10)).status_code==400
    assert stock()==2
    assert admin.post(add,json=body).status_code==201
    assert admin.post(add,json=body).json['duplicate']
    assert stock()==1 and tracked(bia,bob)['additions']==[]
    extra=tracked(ana,alice)['additions']
    assert len(extra)==1 and extra[0]['status']=='Entregue' and extra[0]['total']==700
    path=add.removesuffix('/add')
    assert toggle(True)==200
    body.update(key=new_key(),delivered=False,team=True,total=500)
    assert admin.post(add,json=body).status_code==201
    assert tracked(ana,alice)['additions'][-1]['status']=='Novo'
    assert stock()==0 and tabs()[-1]['total']==2000
    assert admin.post(add,json=dict(body,key=new_key())).status_code==400
    assert stock()==0 and tabs()[-1]['total']==2000
    print('OK: panel additions, access, stock, duplicate, customer, team, closed tab')
    def save_product(pid, **changes):
        current=next(p for p in admin.get('/api/admin/state').json['products'] if p['id']==pid)
        current['options']=json.loads(current['options'])
        current.update(changes)
        return admin.patch('/api/admin/products/'+str(pid),json=current)
    assert save_product(2,featured=True,house=2,pairing=True).status_code==200
    assert save_product(3,featured=True,house=2).status_code==200
    assert save_product(4,house=2,name='Must roll back').status_code==400
    assert save_product(5,house=1,stock=0).status_code==200
    assert save_product(6,house=1,available=False).status_code==200
    visible={p['id']:p for p in ana.get('/api/products').json}
    assert visible[2]['pairing'] and not visible[2]['featured']
    assert visible[3]['featured'] and visible[4]['name']!='Must roll back'
    assert 5 not in visible and 6 not in visible
    assert save_product(3,house=1).status_code==200
    assert save_product(4,house=2).status_code==200
    print('OK: showcase placement, availability, stock and rollback')
    shop='Arte e Marcenaria'
    assert save_product(7,category=shop,name='Quadro',price=25000,stock=1).status_code==200
    def piece():
        return next((p for p in ana.get('/api/products').json if p['id']==7),None)
    assert piece()['retail']
    photo='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
    assert save_product(7,photos=[photo]*6).status_code==200
    links=piece()['gallery']
    assert len(links)==5 and ana.get(links[0]).mimetype=='image/webp'
    admin_links=next(p for p in admin.get('/api/admin/state').json['products'] if p['id']==7)['gallery']
    assert admin.get(admin_links[0]).mimetype=='image/png'
    assert save_product(7,photos=[photo]*7,name='Invalid').status_code==400
    assert save_product(2,photos=[admin_links[0]]).status_code==400
    assert piece()['name']=='Quadro' and piece()['gallery']==links
    assert save_product(7,photos=[admin_links[1],photo]).status_code==200
    link=piece()['gallery'][0]
    assert piece()['image'].startswith('/api/catalog/cover/') and ana.get(links[0]).status_code==404
    new_admin_link=next(p for p in admin.get('/api/admin/state').json['products'] if p['id']==7)['gallery'][0]
    art=[dict(id=7,qty=1)]
    a=order(ana,4,items=art)
    assert a.status_code==201 and not piece()
    assert ana.get(link).status_code==404 and admin.get(new_admin_link).status_code==200
    assert admin.get(link).status_code==404
    assert tracked(ana,a)['items'][0]['retail']==1
    assert order(bia,4,items=art).status_code==400
    def update(r,**data):
        return admin.patch('/api/admin/orders/'+str(r.json['order_id']),json=data)
    assert update(a,status='Cancelado',reason='Teste').status_code==200 and piece()
    mixed=order(ana,4,items=art+[dict(id=2,qty=1)])
    assert mixed.status_code==201
    assert update(mixed,status='Em preparo',acknowledge=True).status_code==200
    tab=tabs()[-1]
    craft,coffee=tab['orders'][-1]['items']
    assert craft['retail'] and not coffee['retail'] and tab['total']==25000+coffee['unit_price']
    assert update(mixed,status='Pronto',item_id=craft['id']).status_code==200
    for state in ('Em preparo','Pronto'):
        assert update(mixed,status=state,item_id=coffee['id']).status_code==200
    assert tracked(ana,mixed)['status']=='Pronto'
    assert update(mixed,status='Entregue').status_code==200
    print('OK: studio shop, single stock, cancellation and mixed order')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        check(folder)
