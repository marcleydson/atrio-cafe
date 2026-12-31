"""Private, individual receipts; opt-in contacts and an asynchronous Gmail outbox.

The application's legacy monetary accounts are grouped by exact name within a
tab. A separate, explicit admin-confirmed binding to a stable contact ID is
required before any delivery. A name alone never authorizes an email.
"""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

from flask import jsonify, session

LOG = logging.getLogger('atrio.email')
SCOPE = 'https://www.googleapis.com/auth/gmail.send'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
SEND_URL = 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send'
SECRET_PATH = Path('/etc/secrets/atrio-gmail.json')
DIAG_KEY = 'gmail_diagnostic_v1'
DIAG_SUBJECT = 'Átrio Café — teste de configuração de e-mail'
DIAG_BODY = ('Olá! Este é um e-mail de teste do Átrio Gestão, enviado exclusivamente ao próprio Gmail configurado. '
             'Nenhuma venda, comanda, pagamento ou dado de cliente foi utilizado. '
             'Se você recebeu esta mensagem, o envio de e-mail está operacional. — Átrio Gestão')
STATUSES = {'pending','sending','sent','failed','uncertain','cancelled'}


def migrate(c):
    for statement in (
        """CREATE TABLE IF NOT EXISTS receipt_contacts(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('Equipe','Cliente')),
            email TEXT COLLATE NOCASE NOT NULL DEFAULT '', whatsapp TEXT NOT NULL DEFAULT '',
            preference TEXT NOT NULL CHECK(preference IN ('email','none')),
            consent INTEGER NOT NULL CHECK(consent IN (0,1)),
            updated_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS receipt_email_unique
            ON receipt_contacts(email) WHERE email<>''""",
        """CREATE TABLE IF NOT EXISTS receipt_bindings(
            tab_id INTEGER NOT NULL REFERENCES tabs(id), customer TEXT NOT NULL,
            contact_id INTEGER NOT NULL REFERENCES receipt_contacts(id),
            linked_at TEXT NOT NULL, PRIMARY KEY(tab_id,customer),
            UNIQUE(tab_id,contact_id))""",
        """CREATE TABLE IF NOT EXISTS receipt_outbox(
            id INTEGER PRIMARY KEY AUTOINCREMENT, tab_id INTEGER NOT NULL REFERENCES tabs(id),
            customer TEXT NOT NULL, contact_id INTEGER NOT NULL REFERENCES receipt_contacts(id),
            contact_revision INTEGER NOT NULL, fingerprint TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('receipt','summary')),
            automatic INTEGER NOT NULL CHECK(automatic IN (0,1)),
            request_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS receipt_auto_once
            ON receipt_outbox(tab_id,contact_id,fingerprint) WHERE automatic=1""",
        """CREATE INDEX IF NOT EXISTS receipt_delivery_queue
            ON receipt_outbox(status,id)""",
    ):
        c.execute(statement)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def enabled():
    return os.environ.get('ATRIO_GMAIL_ENABLED') == '1' and os.environ.get('ATRIO_TEST') != '1'


def configured():
    return enabled() and SECRET_PATH.is_file()


def valid_email(value):
    # Intentionally accept only a single conventional mailbox, never an email
    # header, display name, list, Unicode domain or injection character.
    return isinstance(value,str) and len(value)<=254 and bool(re.fullmatch(
        r"[A-Za-z0-9!#$%&'*+\-/=?^_`{|}~]+(?:\.[A-Za-z0-9!#$%&'*+\-/=?^_`{|}~]+)*@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}",value))


def normalized(name):
    return unicodedata.normalize('NFKC',name).casefold().strip()


def names(c, tid):
    return [r[0] for r in c.execute("""SELECT DISTINCT o.customer FROM orders o
        JOIN order_items i ON i.order_id=o.id
        WHERE o.tab_id=? AND o.status<>'Cancelado' AND i.qty>0""",(tid,))]


def unambiguous(c, tid, name):
    return [n for n in names(c,tid) if normalized(n)==normalized(name)] == [name]


def binding(c,tid,name):
    return c.execute("""SELECT x.*,b.linked_at FROM receipt_bindings b
        JOIN receipt_contacts x ON x.id=b.contact_id WHERE b.tab_id=? AND b.customer=?""",(tid,name)).fetchone()


def check_manual_new_name(c,tid,name,contact_id):
    # A new manual order must never turn a pre-existing name-based account
    # into an opted-in contact. The operator must first review its entire
    # individual consumption and explicitly link it in Cadastro / e-mail.
    active=c.execute("""SELECT DISTINCT customer FROM orders
        WHERE tab_id=? AND status<>'Cancelado'""",(tid,))
    if any(normalized(r[0])==normalized(name) for r in active):
        if contact_id is not None:
            return ('Este nome já possui consumo na comanda. Revise a conta individual em '
                    'Cadastro / e-mail antes de vincular; selecione o cliente existente para adicionar.')
        return 'Este nome já está na comanda. Selecione o cliente existente na lista.'
    # A binding can survive cancellation of every item. Retain its identity
    # protection even if no active order currently appears in the panel.
    for linked in c.execute('SELECT customer,contact_id FROM receipt_bindings WHERE tab_id=?',(tid,)):
        if normalized(linked['customer'])==normalized(name):
            if linked['customer']!=name or linked['contact_id']!=contact_id:
                return 'Este nome está vinculado a outro lançamento. Escolha o cadastro correto antes de adicionar.'
        elif contact_id is not None and linked['contact_id']==contact_id:
            return 'Este cadastro já está vinculado nesta comanda. Confira a conta individual antes de adicionar.'
    return None


def guard_public_name(c,tid,name,previous):
    # Do not let a new anonymous QR guest append orders under the name of an
    # account which is to be emailed. A valid prior tracking secret is required.
    rows=c.execute('SELECT customer FROM receipt_bindings WHERE tab_id=?',(tid,))
    if not any(normalized(r[0])==normalized(name) for r in rows):
        return
    if not isinstance(previous,str) or not previous or not c.execute(
        """SELECT 1 FROM orders WHERE tab_id=? AND customer=? AND tracking=?
        AND tracking<>'' AND status<>'Cancelado'""",(tid,name,previous)).fetchone():
        raise ValueError('Este nome está vinculado a um cadastro nesta mesa. Solicite o lançamento no balcão.')


def snapshot(c,tid,name):
    if not unambiguous(c,tid,name):
        return None
    # Unidentified legacy receipts cannot be assigned to an individual.
    if c.execute("""SELECT 1 FROM payments WHERE tab_id=? AND voided_at IS NULL
                    AND (customer IS NULL OR customer='')""",(tid,)).fetchone():
        return None
    tab=c.execute('SELECT opened_at FROM tabs WHERE id=?',(tid,)).fetchone()
    if not tab:
        return None
    items=[dict(r) for r in c.execute("""SELECT i.id,i.product_name,i.qty,i.unit_price,i.line_discount,
        i.customization FROM order_items i JOIN orders o ON o.id=i.order_id
        WHERE o.tab_id=? AND o.customer=? AND o.status<>'Cancelado' AND i.qty>0
        ORDER BY i.id""",(tid,name))]
    if not items:
        return None
    payments=[dict(r) for r in c.execute("""SELECT id,method,amount,created_at FROM payments
        WHERE tab_id=? AND customer=? AND voided_at IS NULL ORDER BY id""",(tid,name))]
    total=sum(i['qty']*i['unit_price']-i['line_discount'] for i in items)
    paid=sum(p['amount'] for p in payments)
    if paid<0 or paid>total:
        return None
    result=dict(tab_id=tid,customer=name,opened_at=tab['opened_at'],items=items,payments=payments,
                total=total,paid=paid,balance=total-paid)
    result['fingerprint']=hashlib.sha256(json.dumps(result,ensure_ascii=False,sort_keys=True,
                                                 separators=(',',':')).encode()).hexdigest()
    return result


def eligible(contact):
    return bool(contact and contact['consent'] and contact['preference']=='email' and valid_email(contact['email']))


def is_receipt(data):
    return data is not None and data['paid']>0 and data['balance']==0


def enqueue(c, data, contact, kind, *, automatic=False, request_key=None):
    key=request_key or secrets.token_hex(20)
    t=stamp()
    cur=c.execute("""INSERT OR IGNORE INTO receipt_outbox(
        tab_id,customer,contact_id,contact_revision,fingerprint,kind,automatic,request_key,status,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(data['tab_id'],data['customer'],contact['id'],contact['revision'],
            data['fingerprint'],kind,int(automatic),key,'pending',t,t))
    return cur.lastrowid if cur.rowcount else None


def enqueue_after_payment(c,tid,changed_customers):
    # A savepoint preserves the actual transaction even if receipt preparation
    # fails. This function is called only on the live payment path, not history.
    if not configured():
        return
    c.execute('SAVEPOINT email_outbox')
    try:
        for name in sorted(n for n in changed_customers if n is not None):
            contact=binding(c,tid,name)
            if not eligible(contact):
                continue
            data=snapshot(c,tid,name)
            if is_receipt(data):
                # Never enqueue an automatic second "receipt" for the same
                # exact statement (including one sent manually).
                prior=c.execute("""SELECT 1 FROM receipt_outbox WHERE tab_id=? AND contact_id=?
                    AND fingerprint=? AND kind='receipt' AND status IN ('pending','sending','sent','uncertain')""",
                    (tid,contact['id'],data['fingerprint'])).fetchone()
                if not prior:
                    enqueue(c,data,contact,'receipt',automatic=True)
        c.execute('RELEASE email_outbox')
    except Exception:
        c.execute('ROLLBACK TO email_outbox')
        c.execute('RELEASE email_outbox')
        LOG.warning('Átrio E-mail: fila indisponível; recebimento preservado.')


def bind(c,tid,name,cid):
    row=c.execute('SELECT id FROM receipt_contacts WHERE id=?',(cid,)).fetchone()
    if not row or not snapshot(c,tid,name):
        raise ValueError('Cadastro ou consumo individual não confirmado.')
    # The confirmed ID is immutable per tab/person. Correcting a bad link is a
    # deliberate unlink action, not a silent replacement by name.
    previous=binding(c,tid,name)
    if previous and previous['id']==cid:
        return
    if previous:
        raise ValueError('Desvincule o cadastro anterior antes de escolher outro.')
    c.execute("""INSERT INTO receipt_bindings(tab_id,customer,contact_id,linked_at)
                 VALUES(?,?,?,?)""",(tid,name,cid,stamp()))


def receipt_text(data,kind):
    from balcao import money
    title='Recibo de consumo' if kind=='receipt' else 'Comprovante de consumo'
    lines=['ÁTRIO CAFÉ',title+' individual (documento não fiscal)',
           'Comanda #'+str(data['tab_id']), 'Cliente: '+data['customer'],
           'Data de abertura: '+data['opened_at'][:10], '']
    for i in data['items']:
        lines.append(f"{i['qty']} × {i['product_name']} · {money(i['unit_price'])}/un.")
        if i['customization']:
            lines.append('  '+i['customization'])
        if i['line_discount']:
            lines.append('  Abatimento: '+money(i['line_discount']))
        lines.append('  Total: '+money(i['qty']*i['unit_price']-i['line_discount']))
    lines += ['', 'Consumo: '+money(data['total']), 'Pago: '+money(data['paid']),
              'Saldo: '+money(data['balance']), '']
    for p in data['payments']:
        lines.append(p['method']+': '+money(p['amount']))
    lines += ['', 'Obrigado pela visita!']
    return title+' · Átrio Café · #'+str(data['tab_id']), '\n'.join(lines)


def read_credentials():
    config=json.loads(SECRET_PATH.read_text(encoding='utf-8'))
    if config.get('schema')!='atrio-gmail-v1' or config.get('scopes')!=[SCOPE] or not valid_email(config.get('sender')):
        raise ValueError('Configuração inválida.')
    if not all(isinstance(config.get(k),str) and config[k] for k in ('client_id','client_secret','refresh_token')):
        raise ValueError('Configuração incompleta.')
    return config


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def request_json(url,body,headers):
    request=urllib.request.Request(url,data=body,headers=headers,method='POST')
    with urllib.request.build_opener(NoRedirect()).open(request,timeout=15) as result:
        return json.loads(result.read(65536))


def token(config):
    body=urllib.parse.urlencode(dict(client_id=config['client_id'],client_secret=config['client_secret'],
        refresh_token=config['refresh_token'],grant_type='refresh_token')).encode()
    result=request_json(TOKEN_URL,body,{'Content-Type':'application/x-www-form-urlencoded'})
    if result.get('scope') and result['scope'].split()!=[SCOPE]:
        raise ValueError('Escopo inesperado.')
    return result['access_token']


def send(config, access, address, subject, body, message_key):
    message=EmailMessage()
    message['From']=formataddr(('Átrio Café',config['sender']))
    message['To']=address
    message['Subject']=subject
    message['Message-ID']='<atrio-'+message_key+'@'+config['sender'].rsplit('@',1)[1]+'>'
    message.set_content(body)
    raw=base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')
    return request_json(SEND_URL,json.dumps({'raw':raw}).encode(),
                        {'Content-Type':'application/json','Authorization':'Bearer '+access})


def claim(db):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        # Process terminated after claim: outcome may be uncertain, never
        # automatically retry because Gmail offers no idempotent send endpoint.
        c.execute("""UPDATE receipt_outbox SET status='uncertain',updated_at=?
                    WHERE status='sending' AND datetime(updated_at)<datetime('now','-2 minutes')""",(stamp(),))
        row=c.execute("SELECT * FROM receipt_outbox WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        contact=binding(c,row['tab_id'],row['customer'])
        data=snapshot(c,row['tab_id'],row['customer'])
        if (not eligible(contact) or contact['id']!=row['contact_id'] or
            contact['revision']!=row['contact_revision'] or not data or
            data['fingerprint']!=row['fingerprint'] or (row['kind']=='receipt' and not is_receipt(data))):
            c.execute("UPDATE receipt_outbox SET status='cancelled',updated_at=? WHERE id=?",(stamp(),row['id']))
            return False
        c.execute("UPDATE receipt_outbox SET status='sending',updated_at=? WHERE id=?",(stamp(),row['id']))
        return dict(row),dict(contact),data


def deliver_one(db):
    item=claim(db)
    if not item:
        return item is not None
    row,contact,data=item
    status='failed'
    try:
        config=read_credentials()
        access=token(config)
    except Exception:
        LOG.warning('Átrio E-mail: autorização indisponível; nenhum envio iniciado.')
    else:
        # Recheck after refreshing the access token; never send a known stale
        # receipt. No network request begins inside a write transaction.
        with db() as c:
            current=binding(c,row['tab_id'],row['customer'])
            current_data=snapshot(c,row['tab_id'],row['customer'])
            valid=eligible(current) and current['id']==row['contact_id'] and current['revision']==row['contact_revision'] and current_data and current_data['fingerprint']==row['fingerprint']
        if not valid:
            status='cancelled'
        else:
            subject,body=receipt_text(data,row['kind'])
            try:
                result=send(config,access,contact['email'],subject,body,row['request_key'])
                status='sent' if isinstance(result,dict) and bool(result.get('id')) else 'uncertain'
            except urllib.error.HTTPError as exc:
                # 4xx clearly declined; 5xx/timeouts may occur after acceptance.
                status='failed' if 400<=exc.code<500 and exc.code!=408 else 'uncertain'
            except Exception:
                status='uncertain'
    with db() as c:
        c.execute("UPDATE receipt_outbox SET status=?,updated_at=? WHERE id=? AND status='sending'",(status,stamp(),row['id']))
    if status != 'sent':
        LOG.warning('Átrio E-mail: envio não confirmado; confira a fila.')
    return True


def start(db):
    if not configured():
        return
    def worker():
        while True:
            try:
                more=deliver_one(db)
                time.sleep(1 if more else 10)
            except Exception:
                LOG.warning('Átrio E-mail: fila temporariamente indisponível.')
                time.sleep(30)
    threading.Thread(target=worker,daemon=True,name='atrio-receipts').start()


def diagnostic_available():
    # Diagnostic is separate from receipt dispatch and never available with
    # the production receipt feature enabled.
    return os.environ.get('ATRIO_GMAIL_ENABLED')!='1' and SECRET_PATH.is_file()


def diagnostic_status(c):
    row=c.execute('SELECT value FROM settings WHERE key=?',(DIAG_KEY,)).fetchone()
    if not row:
        return 'not_started'
    try:
        detail=json.loads(row[0])
        status=detail['status']
        if status=='sending':
            started=datetime.fromisoformat(detail['started_at'])
            if (datetime.now(timezone.utc)-started).total_seconds()>60:
                return 'uncertain'
            return 'sending'
        return status if status in ('accepted','failed','uncertain') else 'uncertain'
    except (ValueError,TypeError,KeyError):
        return 'uncertain'


def run_diagnostic(db):
    # Claim is durable before ANY network I/O. No repeat even after a process
    # crash, network ambiguity, or a second authenticated administrator click.
    started=stamp()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        cur=c.execute('INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)',
                      (DIAG_KEY,json.dumps(dict(status='sending',started_at=started))))
        if not cur.rowcount:
            return None
    status='failed'
    try:
        config=read_credentials()
        access=token(config)
    except Exception:
        pass  # Credential / token request failed before an email could start.
    else:
        try:
            # Only this fixed synthetic body, exclusively the configured
            # sender. The request cannot supply a recipient, subject or body.
            result=send(config,access,config['sender'],DIAG_SUBJECT,DIAG_BODY,secrets.token_hex(20))
            status='accepted' if isinstance(result,dict) and bool(result.get('id')) else 'uncertain'
        except urllib.error.HTTPError as exc:
            status='failed' if 400<=exc.code<500 and exc.code!=408 else 'uncertain'
        except Exception:
            status='uncertain'
    with db() as c:
        c.execute('UPDATE settings SET value=? WHERE key=?',
                  (json.dumps(dict(status=status,started_at=started,updated_at=stamp())),DIAG_KEY))
    return status


def register(app,db,protected,payload,integer,error,audit):
    @app.get('/api/admin/email-diagnostic')
    @protected()
    def get_email_diagnostic():
        with db() as c:
            status=diagnostic_status(c)
        available=diagnostic_available()
        nonce=None
        if available and status=='not_started':
            nonce=session.get('gmail_diagnostic_nonce')
            if not nonce:
                nonce=secrets.token_hex(24)
                session['gmail_diagnostic_nonce']=nonce
        return jsonify(available=available,status=status,nonce=nonce)

    @app.post('/api/admin/email-diagnostic')
    @protected()
    def post_email_diagnostic():
        d=payload()
        nonce=d.get('nonce')
        expected=session.get('gmail_diagnostic_nonce')
        if (set(d)!= {'nonce','confirmed'} or d.get('confirmed') is not True or
            not isinstance(nonce,str) or not re.fullmatch('[a-f0-9]{48}',nonce) or
            not isinstance(expected,str) or not secrets.compare_digest(nonce,expected)):
            return error('Confirmação de teste inválida. Abra novamente a janela.',403)
        if not diagnostic_available():
            return error('O teste exige a credencial instalada e os envios automáticos desligados.',409)
        status=run_diagnostic(db)
        if status is None:
            return error('O teste já foi solicitado. Atualize a situação; não envie novamente.',409)
        return jsonify(ok=True,status=status)

    @app.get('/api/admin/receipt-contacts')
    @protected()
    def contacts():
        with db() as c:
            return jsonify(enabled=configured(),contacts=[dict(r) for r in c.execute(
                'SELECT * FROM receipt_contacts ORDER BY name COLLATE NOCASE,id')])

    @app.post('/api/admin/receipt-contacts')
    @protected()
    def save_contact():
        d=payload()
        cid=d.get('id')
        name=d.get('name','')
        kind=d.get('kind')
        email=d.get('email','')
        phone=d.get('whatsapp','')
        preference=d.get('preference')
        consent=d.get('consent')
        if (not isinstance(name,str) or not 1<=len(name.strip())<=60 or
            not isinstance(email,str) or (email and not valid_email(email.strip())) or
            not isinstance(phone,str) or (phone and not re.fullmatch('[0-9]+',phone)) or len(phone)>15 or
            kind not in ('Equipe','Cliente') or preference not in ('none','email') or type(consent) is not bool or
            (preference=='email' and (not consent or not email))):
            return error('Confira nome, contato e autorização de recebimento.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            fields=(name.strip(),kind,email.strip().lower(),phone,preference,int(consent),stamp())
            if cid is None:
                cid=c.execute("""INSERT INTO receipt_contacts(name,kind,email,whatsapp,preference,consent,updated_at)
                                VALUES(?,?,?,?,?,?,?)""",fields).lastrowid
            else:
                cid=integer(cid,1)
                revision=integer(d.get('revision'),1)
                cur=c.execute("""UPDATE receipt_contacts SET name=?,kind=?,email=?,whatsapp=?,preference=?,
                    consent=?,updated_at=?,revision=revision+1 WHERE id=? AND revision=?""",(*fields,cid,revision))
                if not cur.rowcount:
                    return error('O cadastro mudou. Abra-o novamente.',409)
            # Pendente uses a snapshot: changes to the address/consent invalidate
            # queued jobs, never silently forward a historical receipt.
            c.execute("UPDATE receipt_outbox SET status='cancelled',updated_at=? WHERE contact_id=? AND status='pending'",(stamp(),cid))
            audit(c,'cadastro de recebimento',dict(cadastro=cid))
        return jsonify(ok=True,id=cid)

    @app.post('/api/admin/tabs/<int:tid>/receipt-contact')
    @protected()
    def account(tid):
        d=payload()
        name=d.get('customer')
        if not isinstance(name,str) or not 1<=len(name)<=60:
            return error('Informe o cliente.')
        action=d.get('action','view')
        with db() as c:
            c.execute('BEGIN IMMEDIATE' if action!='view' else 'BEGIN')
            data=snapshot(c,tid,name)
            if not data:
                return error('Consumo individual ambíguo ou inexistente. Confira no caixa.',409)
            old=binding(c,tid,name)
            if action in ('link','unlink'):
                if d.get('fingerprint')!=data['fingerprint']:
                    return error('O consumo mudou. Abra novamente.',409)
                if d.get('confirmed') is not True:
                    return error('Confirme a identidade e os pedidos antes de vincular.')
                if action=='link':
                    bind(c,tid,name,integer(d.get('contact_id'),1))
                else:
                    if c.execute("""SELECT 1 FROM receipt_outbox WHERE tab_id=? AND customer=?
                                    AND status IN ('sending','sent','uncertain')""",(tid,name)).fetchone():
                        return error('Já houve tentativa de envio. Revise administrativamente antes de desvincular.',409)
                    c.execute('DELETE FROM receipt_bindings WHERE tab_id=? AND customer=?',(tid,name))
                    c.execute("""UPDATE receipt_outbox SET status='cancelled',updated_at=?
                        WHERE tab_id=? AND customer=? AND status='pending'""",(stamp(),tid,name))
                audit(c,'vínculo de recebimento',dict(comanda=tid,cadastro=d.get('contact_id'),acao=action))
            elif action=='send':
                if not configured():
                    return error('O envio Gmail ainda não está configurado.',409)
                if not eligible(old) or d.get('contact_id')!=old['id'] or d.get('revision')!=old['revision']:
                    return error('Confira contato e consentimento atualizado.',409)
                if d.get('fingerprint')!=data['fingerprint']:
                    return error('O consumo mudou. Confira antes de enviar.',409)
                key=d.get('key')
                if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{40}',key):
                    return error('Identificador inválido.')
                prior=c.execute('SELECT * FROM receipt_outbox WHERE request_key=?',(key,)).fetchone()
                if prior:
                    if (prior['tab_id'],prior['customer'],prior['contact_id'],prior['fingerprint'])!=(tid,name,old['id'],data['fingerprint']):
                        return error('Identificador já utilizado.',409)
                    return jsonify(ok=True,duplicate=True)
                kind='receipt' if is_receipt(data) else 'summary'
                same=c.execute("""SELECT status FROM receipt_outbox WHERE tab_id=? AND customer=?
                    AND fingerprint=? AND kind=? AND contact_id=? ORDER BY id DESC LIMIT 1""",
                    (tid,name,data['fingerprint'],kind,old['id'])).fetchone()
                if same and same['status'] in ('pending','sending'):
                    return error('Já existe um envio em andamento.',409)
                if same and same['status'] in ('sent','uncertain') and d.get('confirm_resend') is not True:
                    return error('Já houve envio ou tentativa inconclusiva. Confirme antes de reenviar.',409)
                enqueue(c,data,old,kind,request_key=key)
                audit(c,'solicitação de e-mail',dict(comanda=tid,cadastro=old['id']))
                return jsonify(ok=True)
            elif action!='view':
                return error('Ação inválida.')
            link=binding(c,tid,name)
            history=[dict(r) for r in c.execute("""SELECT kind,status,created_at,updated_at,fingerprint
                FROM receipt_outbox WHERE tab_id=? AND customer=? ORDER BY id DESC LIMIT 10""",(tid,name))]
            for row in history:
                row['current']=row.pop('fingerprint')==data['fingerprint']
            return jsonify(data=data,contact=dict(link) if link else None,enabled=configured(),
                           key=secrets.token_hex(20),history=history)
