"""Homologation with synthetic database and synthetic images only."""
import os, tempfile, unittest, base64, secrets
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
from PIL import Image
temp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_PATH=str(Path(temp.name)/'review.db'),ADMIN_PASSWORD='SyntheticOnly123',ATRIO_TEST='1',ATRIO_ONLINE='1',SECRET_KEY='x'*64)
from app import app, db
from review_catalog import corrected, apply_once
from catalog_media import version

def img(color):
    out=BytesIO()
    Image.new('RGB',(1000,750),color).save(out,'JPEG',quality=95)
    return 'data:image/jpeg;base64,'+base64.b64encode(out.getvalue()).decode()

class Review(unittest.TestCase):
    def setUp(self):
        self.admin=app.test_client();self.visitor=app.test_client()
        self.assertEqual(self.admin.post('/api/login',json={'password':'SyntheticOnly123'}).status_code,200)
    def test_images_cache_export_and_headers(self):
        p=self.admin.get('/api/admin/state').json['products'][0]
        p.update(image=img('brown'),photos=[img('brown'),img('beige')],stock=5,options=[])
        self.assertEqual(self.admin.patch('/api/admin/products/'+str(p['id']),json=p).status_code,200)
        r=self.visitor.get('/api/products')
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.headers['Cache-Control'],'public, no-cache')
        self.assertTrue(r.headers['ETag'])
        self.assertEqual(self.visitor.get('/api/products',headers={'If-None-Match':r.headers['ETag']}).status_code,304)
        d=next(x for x in r.json if x['id']==p['id'])
        self.assertNotIn('data:image',r.get_data(as_text=True))
        self.assertIn('/api/catalog/cover/',d['image'])
        self.assertEqual(self.visitor.get(d['image']).mimetype,'image/webp')
        self.assertEqual(Image.open(BytesIO(self.visitor.get(d['image']).data)).size,(480,360))
        full=self.visitor.get(d['image_full'])
        self.assertEqual(Image.open(BytesIO(full.data)).size,(1000,750))
        self.assertIn('immutable',full.headers['Cache-Control'])
        self.assertEqual(self.visitor.get(d['gallery'][0]).mimetype,'image/webp')
        self.assertEqual(self.visitor.get(d['gallery_thumbs'][0]).mimetype,'image/webp')
        for path in ('/','/cardapio','/painel','/api/products'):
            v=self.visitor.get(path)
            self.assertEqual(v.headers['X-Frame-Options'],'DENY')
            self.assertEqual(v.headers['X-Content-Type-Options'],'nosniff')
            self.assertEqual(v.headers['Strict-Transport-Security'],'max-age=86400')
            self.assertIn("script-src 'self'",v.headers['Content-Security-Policy-Report-Only'])
            self.assertIn("frame-ancestors 'none'",v.headers['Content-Security-Policy'])
        self.assertIn(d['image'],self.visitor.get('/cardapio').get_data(as_text=True))
        with ZipFile(BytesIO(self.admin.get('/api/admin/cardapio/exportar').data)) as z:
            self.assertIn('data:image/jpeg;base64,',z.read('index.html').decode())
            self.assertNotIn('/api/catalog/',z.read('index.html').decode())
        updated=self.admin.get('/api/admin/state').json['products'][0]
        updated['image']=img('black');updated['options']=[]
        updated.pop('photos',None)
        self.assertEqual(self.admin.patch('/api/admin/products/'+str(p['id']),json=updated).status_code,200)
        self.assertEqual(self.visitor.get(d['image']).status_code,404)
    def test_order_retry_no_duplicate_stock_and_fingerprint(self):
        p=self.admin.get('/api/admin/state').json['products'][1];p.update(stock=3,options=[])
        self.assertEqual(self.admin.patch('/api/admin/products/'+str(p['id']),json=p).status_code,200)
        from hmac import new
        import hashlib
        code=new(app.secret_key.encode(),b'atrio/mesa/4',hashlib.sha256).hexdigest()
        data=dict(table=4,table_code=code,name='Fictício',items=[dict(id=p['id'],qty=1)],request_key=secrets.token_hex(16))
        a=self.visitor.post('/api/orders',json=data)
        self.assertEqual(a.status_code,201,a.get_data(as_text=True))
        b=self.visitor.post('/api/orders',json=data)
        self.assertEqual(b.status_code,200);self.assertEqual(a.json['tracking'],b.json['tracking'])
        self.assertTrue(b.json['duplicate'])
        found=self.visitor.post('/api/orders/recover',json={k:data[k] for k in ('table','table_code','request_key')})
        self.assertEqual(found.json['tracking'],a.json['tracking'])
        self.assertEqual(self.visitor.post('/api/orders/recover',json={'table':4,'request_key':data['request_key']}).status_code,403)
        self.assertEqual(self.visitor.post('/api/orders',json=dict(data,items=[dict(id=p['id'],qty=2)])).status_code,409)
        with db() as c:
            self.assertEqual(c.execute('SELECT stock FROM products WHERE id=?',(p['id'],)).fetchone()[0],2)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM orders WHERE request_key=?',(data['request_key'],)).fetchone()[0],1)
    def test_alert_limit_by_table_not_just_ip(self):
        from hmac import new
        import hashlib
        code=new(app.secret_key.encode(),b'atrio/mesa/3',hashlib.sha256).hexdigest()
        for i in range(12):
            r=self.visitor.post('/api/alerts',json={'table':3,'table_code':code,'name':'Fictício','kind':'Conta'},environ_overrides={'REMOTE_ADDR':'192.0.2.'+str(i+1)})
            self.assertEqual(r.status_code,200)
        self.assertEqual(self.visitor.post('/api/alerts',json={'table':3,'table_code':code,'name':'Fictício','kind':'Conta'},environ_overrides={'REMOTE_ADDR':'192.0.2.20'}).status_code,429)
    def test_orthography(self):
        self.assertEqual(corrected('Café 100% Árabe, torra media. Maracuja Rosè'),'Café 100% arábica, torra média. Maracujá Rosé')
        with db() as c:
            c.execute("DELETE FROM settings WHERE key='catalog_ortografia_20261228'")
            c.execute("UPDATE products SET name='Maracuja',description='torra media' WHERE id=3")
            before=c.execute('SELECT price,stock,allergens FROM products WHERE id=3').fetchone()
            history=list(c.execute('SELECT * FROM order_items'))
            self.assertEqual(apply_once(c,'2026-12-28T23:00:00-03:00'),1)
            self.assertEqual(tuple(c.execute('SELECT name,description FROM products WHERE id=3').fetchone()),('Maracujá','torra média'))
            self.assertEqual(tuple(c.execute('SELECT price,stock,allergens FROM products WHERE id=3').fetchone()),tuple(before))
            self.assertEqual(list(c.execute('SELECT * FROM order_items')),history)
            self.assertEqual(apply_once(c,'2026-12-29T00:00:00-03:00'),0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM audit WHERE action='revisão ortográfica'").fetchone()[0],1)
if __name__=='__main__':unittest.main()
