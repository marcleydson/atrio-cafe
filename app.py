import os, sqlite3, json, secrets, time
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, render_template, session, redirect, url_for, abort

online = os.environ.get('ATRIO_ONLINE') == '1'
if online:
 if len(os.environ.get('SECRET_KEY', '')) < 32:
  raise RuntimeError('Configure SECRET_KEY com pelo menos 32 caracteres aleatórios.')
 if len(os.environ.get('ADMIN_PASSWORD', '')) < 8:
  raise RuntimeError('Configure ADMIN_PASSWORD com pelo menos 8 caracteres.')
 if not os.environ.get('DATABASE_PATH'):
  raise RuntimeError('Configure DATABASE_PATH em um volume persistente.')
app=Flask(__name__)
app.secret_key=os.environ.get('SECRET_KEY','') or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=online or os.environ.get('HTTPS_ONLY')=='1')
DB=os.environ.get('DATABASE_PATH',os.path.join(os.path.dirname(__file__),'atrio.db'))
ADMIN_PASSWORD=os.environ.get('ADMIN_PASSWORD','')
PRODUCTS=[('Cafés quentes','Espresso',600),('Cafés quentes','Espresso duplo',900),('Cafés quentes','Americano',700),('Cafés quentes','Cappuccino',1200),('Cafés quentes','Café com leite',900),('Cafés quentes','Latte',1200),('Cafés quentes','Macchiato',900),('Cafés quentes','Mocha',1400),('Cafés quentes','Chocolate quente',1200),('Cafés gelados','Iced latte',1400),('Cafés gelados','Café gelado',1200),('Cafés gelados','Iced mocha',1600),('Cafés gelados','Espresso tônica',1500),('Salgados','Pão de queijo',800),('Salgados','Quiche de carne',1400),('Salgados','Quiche de queijo',1400),('Doces','Bolo do dia',1000),('Doces','Torta (fatia)',1400)]
def db():
 c=sqlite3.connect(DB,timeout=20);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA busy_timeout=20000');return c
def init():
 os.makedirs(os.path.dirname(os.path.abspath(DB)),exist_ok=True)
 with db() as c:
  c.execute('PRAGMA journal_mode=WAL')
  c.executescript('''CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,category TEXT NOT NULL,name TEXT NOT NULL,price INTEGER NOT NULL,available INTEGER NOT NULL DEFAULT 1);CREATE TABLE IF NOT EXISTS tabs(id INTEGER PRIMARY KEY,table_no INTEGER NOT NULL,opened_at TEXT NOT NULL,closed_at TEXT,paid INTEGER NOT NULL DEFAULT 0);CREATE UNIQUE INDEX IF NOT EXISTS one_open_tab_per_table ON tabs(table_no) WHERE closed_at IS NULL;CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,tab_id INTEGER NOT NULL REFERENCES tabs(id),customer TEXT NOT NULL,note TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'Novo',created_at TEXT NOT NULL);CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY,order_id INTEGER NOT NULL REFERENCES orders(id),product_name TEXT NOT NULL,qty INTEGER NOT NULL,unit_price INTEGER NOT NULL);''')
  if not c.execute('SELECT 1 FROM products LIMIT 1').fetchone():c.executemany('INSERT INTO products(category,name,price) VALUES(?,?,?)',PRODUCTS)
init()
with db() as c:
 for table,cols in {'products':{'description':"TEXT NOT NULL DEFAULT ''",'image':"TEXT NOT NULL DEFAULT ''"},'orders':{'tracking':"TEXT NOT NULL DEFAULT ''"},'tabs':{'payment':"TEXT NOT NULL DEFAULT ''"}}.items():
  existing={r['name'] for r in c.execute('PRAGMA table_info('+table+')')}
  for col,typ in cols.items():
   if col not in existing:c.execute('ALTER TABLE '+table+' ADD COLUMN '+col+' '+typ)
def login_required(fn):
 @wraps(fn)
 def inner(*a,**kw):
  if not session.get('admin'):return jsonify(error='Acesso não autorizado'),401
  return fn(*a,**kw)
 return inner
def now():return datetime.now().astimezone().isoformat(timespec='seconds')
def get_products():
 with db() as c:return [dict(r) for r in c.execute('SELECT * FROM products ORDER BY id')]
@app.get('/')
def home():return render_template('index.html',table=None)
@app.get('/mesa/<int:table>')
def table_page(table):
 if not 1<=table<=7:abort(404)
 return render_template('index.html',table=table)
@app.get('/painel')
def panel():return render_template('panel.html')
@app.get('/api/products')
def products():return jsonify(get_products())
# Restrict untrusted client order volume to reduce accidental/automated floods.
recent={}
@app.post('/api/orders')
def create_order():
 data=request.get_json(silent=True) or {}
 try: table=int(data.get('table',0))
 except (ValueError,TypeError):return jsonify(error='Mesa inválida'),400
 name=str(data.get('name','')).strip()[:60];note=str(data.get('note','')).strip()[:300]
 items=data.get('items',[])
 if not 1<=table<=7 or not 1<=len(name)<=60 or not isinstance(items,list) or not 1<=len(items)<=25:return jsonify(error='Confira a mesa, o nome e os produtos'),400
 ip=request.remote_addr or 'unknown';t=time.time();recent[ip]=[x for x in recent.get(ip,[]) if t-x<60]
 if len(recent[ip])>=12:return jsonify(error='Aguarde um minuto antes de enviar mais pedidos'),429
 normalized=[]
 try:
  for item in items:
   pid=int(item['id']);qty=int(item['qty'])
   if qty<1 or qty>20:raise ValueError()
   normalized.append((pid,qty))
 except (ValueError,TypeError,KeyError):return jsonify(error='Produto ou quantidade inválida'),400
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  selected={r['id']:r for r in c.execute('SELECT * FROM products WHERE available=1')}
  if any(pid not in selected for pid,q in normalized):return jsonify(error='Algum produto está indisponível; atualize o cardápio'),409
  tab=c.execute('SELECT id FROM tabs WHERE table_no=? AND closed_at IS NULL',(table,)).fetchone()
  if tab is None:
   tab_id=c.execute('INSERT INTO tabs(table_no,opened_at) VALUES(?,?)',(table,now())).lastrowid
  else:tab_id=tab['id']
  token=secrets.token_urlsafe(24)
  order_id=c.execute('INSERT INTO orders(tab_id,customer,note,created_at,tracking) VALUES(?,?,?,?,?)',(tab_id,name,note,now(),token)).lastrowid
  for pid,qty in normalized:
   p=selected[pid];c.execute('INSERT INTO order_items(order_id,product_name,qty,unit_price) VALUES(?,?,?,?)',(order_id,p['name'],qty,p['price']))
 recent[ip].append(t)
 return jsonify(ok=True,order_id=order_id,tracking=token),201
@app.post('/api/login')
def login():
 if not ADMIN_PASSWORD:return jsonify(error='Configure ADMIN_PASSWORD no servidor'),503
 pwd=str((request.get_json(silent=True) or {}).get('password',''))
 if secrets.compare_digest(pwd,ADMIN_PASSWORD):session['admin']=True;return jsonify(ok=True)
 return jsonify(error='Senha incorreta'),401
@app.post('/api/logout')
def logout():session.clear();return jsonify(ok=True)
@app.get('/api/admin/state')
@login_required
def state():
 with db() as c:
  tabs=[dict(r) for r in c.execute('SELECT * FROM tabs WHERE closed_at IS NULL ORDER BY table_no')]
  for tab in tabs:
   orders=[dict(r) for r in c.execute('SELECT * FROM orders WHERE tab_id=? ORDER BY id',(tab['id'],))]
   for o in orders:o['items']=[dict(r) for r in c.execute('SELECT product_name,qty,unit_price FROM order_items WHERE order_id=?',(o['id'],))]
   tab['orders']=orders;tab['total']=sum(i['qty']*i['unit_price'] for o in orders for i in o['items'])
  return jsonify(tabs=tabs,products=get_products())
@app.patch('/api/admin/orders/<int:oid>')
@login_required
def update_order(oid):
 status=(request.get_json(silent=True) or {}).get('status')
 if status not in ('Novo','Em preparo','Pronto','Entregue'):return jsonify(error='Status inválido'),400
 with db() as c:
  row=c.execute('SELECT orders.id FROM orders JOIN tabs ON tabs.id=orders.tab_id WHERE orders.id=? AND tabs.closed_at IS NULL',(oid,)).fetchone()
  if not row:return jsonify(error='Pedido não encontrado em comanda aberta'),404
  c.execute('UPDATE orders SET status=? WHERE id=?',(status,oid))
 return jsonify(ok=True)
@app.post('/api/admin/tabs/<int:tid>/close')
@login_required
def close_tab(tid):
 with db() as c:
  row=c.execute('SELECT id FROM tabs WHERE id=? AND closed_at IS NULL',(tid,)).fetchone()
  if not row:return jsonify(error='Comanda não encontrada'),404
  payment=(request.get_json(silent=True) or {}).get('payment')
  if payment not in ('Pix','Dinheiro','Crédito','Débito'):return jsonify(error='Selecione a forma de pagamento'),400
  c.execute('UPDATE tabs SET closed_at=?,paid=1,payment=? WHERE id=?',(now(),payment,tid))
 return jsonify(ok=True)
@app.patch('/api/admin/products/<int:pid>')
@login_required
def edit_product(pid):
 data=request.get_json(silent=True) or {};name=str(data.get('name','')).strip()[:100];category=str(data.get('category','')).strip()[:70]
 try:price=int(data.get('price'))
 except (TypeError,ValueError):return jsonify(error='Preço inválido'),400
 if not name or not category or price<0 or price>1000000:return jsonify(error='Dados inválidos'),400
 available=1 if data.get('available') else 0
 with db() as c:
  cur=c.execute('UPDATE products SET name=?,category=?,price=?,available=?,description=?,image=? WHERE id=?',(name,category,price,available,str(data.get('description',''))[:1500],valid_image(data.get('image','')),pid))
  if not cur.rowcount:return jsonify(error='Produto não encontrado'),404
 return jsonify(ok=True)
@app.post('/api/admin/products')
@login_required
def add_product():
 data=request.get_json(silent=True) or {};name=str(data.get('name','')).strip()[:100];category=str(data.get('category','')).strip()[:70]
 try:price=int(data.get('price'))
 except (TypeError,ValueError):return jsonify(error='Preço inválido'),400
 if not name or not category or not 0<=price<=1000000:return jsonify(error='Dados inválidos'),400
 with db() as c:c.execute('INSERT INTO products(category,name,price,description,image) VALUES(?,?,?,?,?)',(category,name,price,str(data.get('description',''))[:1500],valid_image(data.get('image',''))))
 return jsonify(ok=True),201
def valid_image(value):
 value=str(value)
 return value if len(value)<1500000 and value.startswith(('data:image/jpeg;base64,','data:image/png;base64,','data:image/webp;base64,')) else ''
@app.get('/api/tracking/<token>')
def tracking(token):
 with db() as c:
  c.execute('BEGIN')
  order=c.execute("""SELECT o.id,o.status,t.paid FROM orders o JOIN tabs t ON t.id=o.tab_id
                     WHERE o.tracking=? AND o.tracking<>''""",(token,)).fetchone()
  if not order:return jsonify(error='Pedido não encontrado'),404
  data=dict(order)
  if not order['paid']:
   def details(record):
    record['items']=[dict(row) for row in c.execute('''
        SELECT retail,product_id,product_name,qty,customization,unit_price,line_discount FROM order_items
        WHERE order_id=? AND qty>0 ORDER BY id''',(record['id'],))]
    record['total']=0 if record['status']=='Cancelado' else sum(i['qty']*i['unit_price']-i['line_discount'] for i in record['items'])
    return record
   details(data)
   data['additions']=[details(dict(row)) for row in c.execute('''
       SELECT id,status FROM orders WHERE panel_parent=? ORDER BY id''',(order['id'],))]
  response=jsonify(data)
  response.headers['Cache-Control']='no-store'
  return response
@app.get('/api/admin/report')
@login_required
def report():
 day=request.args.get('day',now()[:10])
 with db() as c:
  rows=[dict(r) for r in c.execute('SELECT tabs.id,table_no,payment,closed_at,SUM(qty*unit_price) total FROM tabs JOIN orders ON orders.tab_id=tabs.id JOIN order_items ON order_items.order_id=orders.id WHERE paid=1 AND substr(closed_at,1,10)=? GROUP BY tabs.id',(day,))]
  items=[dict(r) for r in c.execute('SELECT product_name,SUM(qty) qty,SUM(qty*unit_price) total FROM tabs JOIN orders ON orders.tab_id=tabs.id JOIN order_items ON order_items.order_id=orders.id WHERE paid=1 AND substr(closed_at,1,10)=? GROUP BY product_name',(day,))]
  return jsonify(rows=rows,items=items)
from atrio2 import upgrade
upgrade(app, db, DB, now, ADMIN_PASSWORD, valid_image, online=online)
if __name__=='__main__':
 if not ADMIN_PASSWORD:print('ATENÇÃO: configure ADMIN_PASSWORD para acessar o painel')
 # Optional analytics: never block or prevent the existing web server startup.
 if os.environ.get('ATRIO_INTELLIGENCE_ENABLED')=='1':
  try:
   from intelligence.worker import start
   start()
  except Exception:
   print('Átrio Intelligence: inicialização indisponível; caixa preservado')
 if os.environ.get('ATRIO_OFFSITE_ENABLED')=='1':
  try:
   from backup_worker import start
   start()
  except Exception:
   print('Átrio Backup: inicialização indisponível; caixa preservado')
 try:
  from email_receipts import start as start_receipts
  start_receipts(db)
 except Exception:
  print('Átrio E-mail: inicialização indisponível; caixa preservado')
 from waitress import serve
 serve(app,host='0.0.0.0',port=int(os.environ.get('PORT',5000)))
