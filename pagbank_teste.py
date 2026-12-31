"""Piloto isolado do Checkout PagBank. Nunca usa o banco operacional."""
import os, re, json, secrets, sqlite3
from urllib.error import HTTPError, URLError

class CheckoutError(Exception):
    pass

def http_diagnostic(e):
    """Return only allowlisted indicators, never a raw body, URL, token or header."""
    result={'http_status':int(e.code),'format':'outro','indicator':'nao_identificado'}
    headers=e.headers or {}
    mime=str(headers.get('Content-Type','')).lower().split(';',1)[0].strip()
    if mime in ('application/json','application/problem+json'):
        result['format']='json'
    elif mime in ('text/html','application/xhtml+xml'):
        result['format']='html'
    ray=str(headers.get('CF-Ray',''))
    if re.fullmatch(r'[a-fA-F0-9]{8,32}-[A-Z]{3}',ray):
        result['correlation']=ray
    try:raw=e.read(32768)
    except Exception:return result
    # Recognize specific markers, not arbitrary external strings.
    lower=raw.lower()
    if b'browser_signature_banned' in lower or re.search(rb'error\s+1010\b',lower):
        result['indicator']='bloqueio_seguranca_1010'
    else:
        try:
            data=json.loads(raw)
            errors=data.get('error_messages',[]) if isinstance(data,dict) else []
            known={'allowlist_access_required','whitelist_access_required','access_denied',
                   'invalid_token','unauthorized','forbidden','invalid_value','required_parameter'}
            if isinstance(errors,list):
                codes=[]
                for err in errors[:3]:
                    if not isinstance(err,dict):continue
                    for key in ('error','code'):
                        code=str(err.get(key,'')).lower()
                        if code in known or re.fullmatch(r'[0-9]{1,8}',code):
                            if code not in codes:codes.append(code)
                if codes:
                    result['codes']=codes
                    if any(x in codes for x in ('allowlist_access_required','whitelist_access_required')):
                        result['indicator']='allowlist'
                    elif any(x in codes for x in ('access_denied','forbidden')):
                        result['indicator']='acesso_negado'
                    elif 'invalid_token' in codes or 'unauthorized' in codes:
                        result['indicator']='credencial'
                    else:result['indicator']='erro_json'
        except (ValueError,TypeError,UnicodeError):
            if result['format']=='html' and e.code==403:
                result['indicator']='bloqueio_html_403'
    return result

def diagnose(e):
    if isinstance(e, HTTPError):
        safe=http_diagnostic(e)
        return 'HTTP '+str(safe['http_status'])+' '+safe['indicator']+(' '+','.join(safe.get('codes',[])) if safe.get('codes') else '')
    if isinstance(e,CheckoutError):return str(e)
    if isinstance(e,TimeoutError):return 'TEMPO_ESGOTADO'
    if isinstance(e,URLError):return 'CONEXAO'
    if isinstance(e,(UnicodeError,json.JSONDecodeError)):return 'RESPOSTA_INVALIDA'
    return 'ERRO_INTERNO'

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

def bank(path, body=None, *, include_status=False):
    token=os.environ['PAGBANK_SANDBOX_TOKEN'].strip()
    if token.lower().startswith('bearer '):token=token[7:].strip()
    if not token or not token.isascii() or not token.isprintable() or ' ' in token:
        raise CheckoutError('FORMATO_TOKEN')
    req=Request('https://sandbox.api.pagseguro.com/'+path,
        data=json.dumps(body).encode() if body else None,
        headers={'Content-Type':'application/json','Accept':'application/json',
                 'Authorization':'Bearer '+token})
    with build_opener(NoRedirect()).open(req,timeout=10) as f:
        data=json.load(f)
        return (data,int(f.status)) if include_status else data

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

def checkout_payload(ref,value,origin,ts,table):
    end=datetime.fromtimestamp(ts+900,timezone(timedelta(hours=-3)))
    return dict(reference_id=ref,expiration_date=end.isoformat(),
        items=[dict(reference_id=ref,name='Átrio Café - Mesa '+str(table),quantity=1,unit_amount=value)],
        payment_methods=[dict(type='PIX'),dict(type='CREDIT_CARD')],
        payment_notification_urls=[origin+'/pb/evento'],
        redirect_url=origin+'/pb/retorno')

def checkout(ref,value,origin,ts,table):
    result=bank('checkouts',checkout_payload(ref,value,origin,ts,table))
    links=result.get('links') if isinstance(result,dict) else None
    if not isinstance(links,list):raise CheckoutError('SEM_LINKS')
    link=next((x.get('href') for x in links if isinstance(x,dict) and x.get('rel')=='PAY'),None)
    if not isinstance(link,str) or not link:raise CheckoutError('SEM_PAY')
    u=urlsplit(link)
    if u.username is not None or u.scheme!='https' or not u.hostname or not u.hostname.endswith(('.pagbank.com.br','.pagseguro.com','.pagseguro.uol.com.br')):
        raise CheckoutError('LINK_RECUSADO')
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

    # A single explicitly authorized probe, completely separate from orders and payments.
    # Never call it at startup and never retry automatically after a failure.
    from flask import session, render_template_string, redirect
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS pb_diagnostic_once(
            id INTEGER PRIMARY KEY CHECK(id=1), result TEXT NOT NULL)""")
    @app.route('/pb/diagnostico', methods=['GET','POST'])
    def diagnostic():
        if session.get('role')!='admin':abort(401)
        if os.environ.get('ATRIO_TEST')!='1' or origin!='https://atrio-cafe-testes.onrender.com':
            # Local tests explicitly mock the external call; only the intended hosted
            # Sandbox can run this administrative route.
            abort(403)
        if request.method=='POST':
            nonce=request.form.get('nonce','')
            expected=session.pop('pb_diagnostic_nonce','')
            if not nonce or not expected or not secrets.compare_digest(nonce,expected):
                abort(403)
            stamp=datetime.now(timezone.utc).isoformat(timespec='seconds')
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                prior=c.execute('SELECT 1 FROM pb_diagnostic_once WHERE id=1').fetchone()
                if prior:return redirect('/pb/diagnostico',303)
                c.execute('INSERT INTO pb_diagnostic_once VALUES(1,?)',(json.dumps({'started_utc':stamp,'indicator':'em_execucao'}),))
            # A fictitious checkout of R$1,00; no order, payment, or payment URL used.
            ref=secrets.token_hex(16)
            try:
                response,status=bank('checkouts',checkout_payload(ref,100,origin,int(time()),'DIAGNOSTICO'),include_status=True)
                result={'http_status':status,'indicator':'checkout_criado','response_json':isinstance(response,dict),
                        'pay_link_present':any(isinstance(x,dict) and x.get('rel')=='PAY' for x in (response.get('links',[]) if isinstance(response,dict) and isinstance(response.get('links'),list) else []))}
            except HTTPError as e:
                result=http_diagnostic(e)
            except Exception as e:
                result={'indicator':diagnose(e)}
            result.update(started_utc=stamp,reference=ref,environment='Sandbox',endpoint='POST /checkouts')
            with db() as c:
                c.execute('UPDATE pb_diagnostic_once SET result=? WHERE id=1',(json.dumps(result),))
            app.logger.warning('PB_SANDBOX DIAGNOSTICO %s',json.dumps(result,separators=(',',':')))
            return redirect('/pb/diagnostico',303)
        with db() as c:
            row=c.execute('SELECT result FROM pb_diagnostic_once WHERE id=1').fetchone()
        nonce=secrets.token_urlsafe(32)
        session['pb_diagnostic_nonce']=nonce
        page=render_template_string("""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
          <title>Diagnóstico Sandbox PagBank</title><link rel="stylesheet" href="/static/style.css">
          <body><main><div class="card"><h1>Diagnóstico Sandbox PagBank</h1>
          <p>Uma única requisição de checkout fictício de R$ 1,00. Não recebe pagamento, nem cria comanda. Nenhum dado real será utilizado.</p>
          {% if result %}<h2>Resultado seguro</h2><pre id="result">{{ result }}</pre>
          <p>O diagnóstico não será repetido automaticamente.</p>
          {% else %}<form method="post"><input type="hidden" name="nonce" value="{{ nonce }}">
          <button type="submit">Executar teste único no Sandbox</button></form>{% endif %}
          <p><a href="/painel">Voltar ao painel de testes</a></p></div></main></body></html>""",
          nonce=nonce,result=json.dumps(json.loads(row['result']),ensure_ascii=False,indent=2) if row else None)
        from flask import make_response
        response=make_response(page)
        response.headers['Cache-Control']='no-store'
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
            if 'amount' not in d:
                current=active(c,tid)
                if current and (current['state']!='pending' or current['until_ts']<=ts):
                    return jsonify(error='Comanda em conferência. Não repita a cobrança. Consulte o Sandbox.'),409
                return jsonify(info)
            ref,link=reserve(c,tid,d['amount'],ts)
        if not link:
            try:
                link=checkout(ref,info['amount'],origin,ts,info['table'])
            except Exception as exc:
                reason=diagnose(exc)
                app.logger.warning('PB_SANDBOX /checkouts %s',reason)
                with db() as c:c.execute("UPDATE pb_test SET state='review' WHERE ref=? AND state='creating'",(ref,))
                return jsonify(error='Simulação · '+reason+'. Confira o Sandbox antes de tentar novamente.'),502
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
