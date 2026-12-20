"""Piloto isolado do Checkout PagBank. Nunca usa o banco operacional."""
import os, re, json, secrets, sqlite3
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

SCHEMA = """CREATE TABLE IF NOT EXISTS pb_test(
 ref TEXT PRIMARY KEY, tid INTEGER NOT NULL, amount INTEGER NOT NULL,
 until_ts INTEGER NOT NULL, state TEXT NOT NULL, link TEXT, charge TEXT UNIQUE
);
CREATE UNIQUE INDEX IF NOT EXISTS pb_active ON pb_test(tid)
 WHERE state IN ('creating','pending','review');"""

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def bank(path, body=None):
    req=Request('https://sandbox.api.pagseguro.com/'+path,
        data=json.dumps(body).encode() if body else None,
        headers={'Content-Type':'application/json','Accept':'application/json',
                 'Authorization':'Bearer '+os.environ['PAGBANK_SANDBOX_TOKEN']})
    with build_opener(NoRedirect()).open(req,timeout=10) as f:
        return json.load(f)

def snapshot(c,tid):
    tab=c.execute('SELECT * FROM tabs WHERE id=? AND closed_at IS NULL',(tid,)).fetchone()
    if not tab:return None
    if c.execute("SELECT 1 FROM orders WHERE tab_id=? AND status NOT IN ('Entregue','Cancelado')",(tid,)).fetchone():return None
    total=c.execute("""SELECT COALESCE(SUM(qty*unit_price),0) FROM orders o
      JOIN order_items i ON i.order_id=o.id WHERE tab_id=? AND o.status='Entregue'""",(tid,)).fetchone()[0]
    paid=c.execute('SELECT COALESCE(SUM(amount),0) FROM payments WHERE tab_id=?',(tid,)).fetchone()[0]
    return dict(table=tab['table_no'],amount=total-paid,total=total,received=paid)

def active(c,tid):
    return c.execute("SELECT * FROM pb_test WHERE tid=? AND state IN ('creating','pending','review')",(tid,)).fetchone()

def reserve(c,tid,expected,ts):
    c.execute('BEGIN IMMEDIATE')
    info=snapshot(c,tid)
    if not info or info['amount']<=0 or info['amount']!=expected:
        raise ValueError('Confira o saldo atualizado da mesa.')
    row=active(c,tid)
    if row:
        if row['state']=='pending' and ts<row['until_ts'] and row['amount']==expected:
            return row['ref'],row['link']
        raise ValueError('Pagamento em conferência. Não pague novamente.')
    ref=secrets.token_hex(16)
    c.execute("INSERT INTO pb_test(ref,tid,amount,until_ts,state) VALUES(?,?,?,?,'creating')",(ref,tid,expected,ts+900))
    return ref,None

def checkout(ref,value,origin,ts,table):
    end=datetime.fromtimestamp(ts+900,timezone(timedelta(hours=-3)))
    result=bank('checkouts',dict(reference_id=ref,expiration_date=end.isoformat(),
        items=[dict(name='Átrio Café - Mesa '+str(table),quantity=1,unit_amount=value)],
        payment_methods=[dict(type='PIX'),dict(type='CREDIT_CARD')],
        payment_notification_urls=[origin+'/pb/evento'],
        redirect_url=origin+'/pb/retorno'))
    link=next(x['href'] for x in result['links'] if x['rel']=='PAY')
    u=urlsplit(link)
    if u.scheme!='https' or not u.hostname or not u.hostname.endswith(('.pagbank.com.br','.pagseguro.com','.pagseguro.uol.com.br')):
        raise ValueError('Link inválido')
    return link

def confirm(c,ref,order,stamp):
    # order é obtido exclusivamente pela consulta autenticada ao PagBank.
    if order.get('reference_id')!=ref:return 'ignored'
    charges=[x for x in order.get('charges',[]) if x.get('status')=='PAID']
    if not charges:return 'waiting'
    c.execute('BEGIN IMMEDIATE')
    row=c.execute('SELECT * FROM pb_test WHERE ref=?',(ref,)).fetchone()
    if not row:return 'ignored'
    ch=charges[0]
    if row['charge']==ch.get('id') and row['charge'] and len(charges)==1:return 'duplicate'
    tid=row['tid']
    snap=snapshot(c,tid)
    method={'PIX':'Pix','CREDIT_CARD':'Crédito'}.get(ch.get('payment_method',{}).get('type'))
    amount=ch.get('amount',{})
    if (row['state'] not in ('pending','creating') or len(charges)!=1 or not method
        or not snap or snap['amount']!=row['amount'] or amount.get('currency')!='BRL'
        or amount.get('value')!=row['amount'] or amount.get('summary',{}).get('refunded',0)
        or not re.fullmatch('CHAR_[a-zA-Z0-9-]+',ch.get('id',''))):
        c.execute("UPDATE pb_test SET state='review' WHERE ref=?",(ref,))
        return 'review'
    c.execute("UPDATE pb_test SET state='paid',charge=? WHERE ref=?",(ch['id'],ref))
    c.execute('INSERT INTO payments(tab_id,method,amount,created_at) VALUES(?,?,?,?)',(tid,method,row['amount'],stamp))
    methods=c.execute('SELECT DISTINCT method FROM payments WHERE tab_id=?',(tid,)).fetchall()
    c.execute('UPDATE tabs SET paid=1,closed_at=?,payment=? WHERE id=?',(stamp,method if len(methods)==1 else 'Misto',tid))
    c.execute('INSERT INTO audit(actor,action,details,created_at) VALUES(?,?,?,?)',
              ('PagBank Sandbox','pagamento de teste',json.dumps(dict(id=tid,ref=ref)),stamp))
    return 'paid'

def setup():
    from pathlib import Path
    from flask import request, jsonify, abort
    from time import time
    origin=os.environ['PAGBANK_TEST_ORIGIN'].rstrip('/')
    if not re.fullmatch(r'https://[a-zA-Z0-9.-]+',origin) or not os.environ.get('PAGBANK_SANDBOX_TOKEN'):
        raise RuntimeError('Defina a origem HTTPS de teste e o token Sandbox.')
    folder=Path(__file__).resolve().parent/'simulacao'
    folder.mkdir(exist_ok=True)
    os.environ.update(ATRIO_TEST='1',ATRIO_ONLINE='1',DATABASE_PATH=str(folder/'sandbox.sqlite'))
    from app import app,db,now
    if Path(app.root_path).resolve()!=folder.parent:raise RuntimeError('Use uma cópia isolada.')
    with db() as c:c.executescript(SCHEMA)
    @app.before_request
    def sandbox_only():
        if request.method in ('PATCH','POST','PUT','DELETE') and request.path.startswith(('/api/admin/','/api/orders')):
            with db() as c:
                if c.execute("SELECT 1 FROM pb_test WHERE state IN ('creating','pending','review')").fetchone():
                    return jsonify(error='Teste de pagamento em curso. Aguarde a conferência.'),409

    @app.after_request
    def preview(response):
        if response.mimetype=='text/html' and not response.direct_passthrough:
            html=response.get_data(as_text=True)
            banner='<div style="background:#ffd98b;color:#24170f;text-align:center;padding:12px">SIMULAÇÃO PAGBANK · Sem valor real</div>'
            html=re.sub(r'<body[^>]*>',lambda m:m.group()+banner,html,count=1)
            if 'id="tracking-status"' in html:
                html=html.replace('</body>','<script src="/static/pagbank_teste.js"></script></body>')
            response.set_data(html)
        return response

    @app.post('/pb/mesa')
    def mesa():
        d=request.get_json()
        token=d.get('token') if isinstance(d,dict) else None
        if not isinstance(token,str) or not token:abort(403)
        ts=int(time())
        with db() as c:
            o=c.execute("SELECT tab_id FROM orders WHERE tracking=? AND status!='Cancelado'",(token,)).fetchone()
            if not o:abort(403)
            tid=o[0]
            info=snapshot(c,tid)
            if not info:return jsonify(error='Aguarde a entrega de todos os pedidos ou confira se a mesa já foi encerrada.'),409
            if 'amount' not in d:return jsonify(info)
            ref,link=reserve(c,tid,d['amount'],ts)
        if not link:
            try:
                link=checkout(ref,info['amount'],origin,ts,info['table'])
            except Exception:
                with db() as c:c.execute("UPDATE pb_test SET state='review' WHERE ref=? AND state='creating'",(ref,))
                return jsonify(error='Não foi possível confirmar a criação. Confira no Sandbox.'),502
            with db() as c:
                if not c.execute("UPDATE pb_test SET state='pending',link=? WHERE ref=? AND state='creating'",(link,ref)).rowcount:abort(409)
        return jsonify(link=link)

    @app.post('/pb/evento')
    def evento():
        d=request.get_json()
        if not isinstance(d,dict):abort(400)
        ref,oid=d.get('reference_id'),d.get('id')
        if not re.fullmatch('[0-9a-f]{32}',str(ref)) or not re.fullmatch('ORDE_[a-zA-Z0-9-]{1,80}',str(oid)):abort(400)
        with db() as c:
            if not c.execute('SELECT 1 FROM pb_test WHERE ref=?',(ref,)).fetchone():abort(404)
        try:order=bank('orders/'+oid)
        except Exception:abort(503)
        if order.get('id')!=oid or order.get('reference_id')!=ref:abort(409)
        with db() as c:confirm(c,ref,order,now())
        return '',204

    @app.get('/pb/retorno')
    def retorno():
        return '<body><p>Volte à aba da mesa e confira a confirmação do pagamento. Não repita a cobrança.</p></body>'
    return app

if __name__=='__main__':
    from waitress import serve
    serve(setup(),host='0.0.0.0',port=int(os.getenv('PORT','5000')))
