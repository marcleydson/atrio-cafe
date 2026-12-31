"""Átrio 2.0: additive migration and transactional business rules."""
import os, secrets, sqlite3, json, threading, time
import base64
import hashlib
import hmac
import re, shutil
from contextlib import closing
from pathlib import Path
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import request, jsonify, session, render_template, abort, make_response
from catalog_media import cover_urls, version as photo_version, webp
from review_catalog import apply_once as reviewed_spellings

# Keep automatic copies bounded in count and by the free space on their disk.
# Manual and pre-migration snapshots are deliberately outside this policy.
_AUTO_NAME = re.compile(r'auto-[0-9]{8}-[0-9]{2}[.]db')
_AUTO_LIMIT = 24
_AUTO_MIN_VALID = 2
_MIB = 1024 * 1024


def offsite_local_limit(backups, *, now=None):
    # Until an actual encrypted Drive file has been downloaded and restored,
    # retain the existing policy; a stale/failing copy returns to the safe cap.
    if os.environ.get('ATRIO_OFFSITE_ENABLED') != '1':
        return _AUTO_LIMIT
    try:
        state=json.loads((Path(backups)/'offsite-status.json').read_text())
        if state.get('schema')!='atrio-backup-v1' or state.get('environment')!='producao':
            return _AUTO_LIMIT
        at=datetime.fromisoformat(state['verified_at'])
        age=(now or datetime.now(timezone.utc))-at
        if timedelta(0)<=age<=timedelta(hours=36) and re.fullmatch(r'[a-f0-9]{64}',state.get('sha256','')) and state.get('file_id'):
            return 2
    except (OSError,ValueError,TypeError,KeyError):
        pass
    return _AUTO_LIMIT


def _backup_valid(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
        return False
    if any(Path(str(path)+suffix).exists() for suffix in ('-journal', '-wal', '-shm')):
        return False
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as c:
            return (c.execute('PRAGMA quick_check').fetchall() == [('ok',)] and
                    {'products', 'tabs', 'orders'} <=
                    {row[0] for row in c.execute('SELECT name FROM sqlite_master')})
    except sqlite3.Error:
        return False


def _discard_auto(path):
    # Only callers that have already selected an exact automatic name use this helper.
    path.unlink(missing_ok=True)
    for suffix in ('-journal', '-wal', '-shm'):
        sidecar = Path(str(path)+suffix)
        if sidecar.is_file() and not sidecar.is_symlink():
            sidecar.unlink()


def maintain_automatic_backup(db, database_path, backups, *, clock=None, validated=None):
    """One maintenance pass. Stage/verify before publishing; never touch the live DB."""
    backups = Path(backups).resolve()
    database_path = Path(database_path).resolve()
    stamp = (clock or datetime.now()).strftime('%Y%m%d-%H')
    target = backups / ('auto-'+stamp+'.db')
    cache = validated if validated is not None else {}

    # Only our own unpublished files from previous interrupted attempts.
    for p in backups.iterdir():
        if p.name.endswith('.partial') and _AUTO_NAME.fullmatch(p.name[:-8]) and p.is_file() and not p.is_symlink():
            _discard_auto(p)
    paths = sorted((p for p in backups.iterdir()
                    if _AUTO_NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()),
                   reverse=True)
    valid, invalid = [], []
    for p in paths:
        st = p.stat()
        key = (st.st_ino, st.st_size, st.st_mtime_ns)
        # Journal sidecars can invalidate a cached check.
        checked = cache.get(p) == key and not any(
            Path(str(p)+suffix).exists() for suffix in ('-journal', '-wal', '-shm'))
        if checked or _backup_valid(p):
            valid.append(p)
            cache[p] = key
        else:
            invalid.append(p)
            cache.pop(p, None)
    for p in list(cache):
        if p not in valid:
            cache.pop(p, None)

    # A successful, verified file for this hour is the only reason to skip a copy.
    needs_copy = target not in valid
    if len(valid) >= _AUTO_MIN_VALID:
        for p in invalid:
            _discard_auto(p)

    # Allow room for the live database/WAL and an additional staged snapshot.
    usage = shutil.disk_usage(backups)
    reserve = max(64*_MIB, min(256*_MIB, usage.total//5))
    wal = Path(str(database_path)+'-wal')
    try:
        wal_size = wal.stat().st_size
    except FileNotFoundError:
        wal_size = 0
    estimate = max(database_path.stat().st_size + wal_size,
                   max((p.stat().st_size for p in valid), default=0))
    required = reserve + (estimate if needs_copy else 0)
    max_copies = offsite_local_limit(backups)
    limit = max_copies - int(needs_copy)
    while len(valid) > _AUTO_MIN_VALID and (
            len(valid) > limit or shutil.disk_usage(backups).free < required):
        oldest = valid.pop()
        _discard_auto(oldest)
        cache.pop(oldest, None)
    if shutil.disk_usage(backups).free < required:
        raise OSError('Espaço insuficiente para backup seguro; cópias válidas preservadas')
    if not needs_copy:
        return False

    # The temporary path is never mistaken for a completed backup. A retry in the
    # same hour can replace an old zero-byte or corrupt file, only after validation.
    partial = Path(str(target)+'.partial')
    if partial.exists() or partial.is_symlink() or target.is_symlink():
        raise OSError('Caminho de backup inesperado')
    try:
        with closing(db()) as src, closing(sqlite3.connect(partial)) as dst:
            src.backup(dst)
        if not _backup_valid(partial):
            raise RuntimeError('Backup automático falhou na verificação de integridade')
        if target.exists():
            # An invalid old file may still exist if fewer than two valid copies
            # were available. No successful target is removed.
            if _backup_valid(target):
                return False
            _discard_auto(target)
        os.replace(partial, target)
        # With a two-copy policy, temporarily preserve both prior good copies
        # until the replacement is verified and published; then retain two.
        if max_copies == 2:
            survivors=sorted(valid+[target],reverse=True)
            for old in survivors[max_copies:]:
                _discard_auto(old)
                cache.pop(old,None)
        return True
    finally:
        if partial.is_file() and not partial.is_symlink():
            _discard_auto(partial)


METHODS = ('Pix','Dinheiro','Crédito','Débito')

def effective_team_price(regular, team):
    # An unspecified, zero or higher team price means the regular price.
    return team if type(team) is int and 0 < team <= regular else regular


def recorded_prices(item):
    # A legacy item without a captured list price keeps the amount originally
    # charged. Do not derive a historical discount from today's catalog.
    regular = item['list_unit']
    if regular is None or regular < 0:
        return item['unit_price'], item['unit_price']
    return regular, effective_team_price(regular, item['team_unit'])

def upgrade(app, db, DB, now, admin_password, valid_image, *, online=False):
    app.config['MAX_CONTENT_LENGTH'] = 2_000_000
    root = Path(DB).resolve().parent
    backups = root / 'backups'
    backups.mkdir(exist_ok=True)
    def backup(name):
        target = backups / (name+'.db')
        with db() as src, sqlite3.connect(target) as dst:
            src.backup(dst)
        return target
    with db() as c:
        version = c.execute('PRAGMA user_version').fetchone()[0]
        needs_snapshot = version >= 3 and ('team_mode' not in {
            row['name'] for row in c.execute('PRAGMA table_info(tabs)')} or 'line_discount' not in {
            row['name'] for row in c.execute('PRAGMA table_info(order_items)')} or 'voided_at' not in {
            row['name'] for row in c.execute('PRAGMA table_info(payments)')})
    if version >= 3:
        with db() as c:
            needs_snapshot = needs_snapshot or not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipt_contacts'").fetchone()
    if needs_snapshot:
        snapshot = backup('antes-ajuste-comandas-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        with sqlite3.connect(snapshot) as check:
            if check.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('Falha na verificação do backup anterior ao Átrio 3.0')
        app.logger.warning('Átrio 3.0: backup pré-migração verificado')
    if version < 2:
        backup('antes-v2-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    if version == 2 and not (backups / 'pre-v23.db').exists():
        backup('pre-v23')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        fields = {
            'products':{'cost':'INTEGER NOT NULL DEFAULT 0','team_price':'INTEGER NOT NULL DEFAULT 0','stock':'INTEGER','ingredients':"TEXT NOT NULL DEFAULT ''",'volume':"TEXT NOT NULL DEFAULT ''",'allergens':"TEXT NOT NULL DEFAULT ''",'flavor':"TEXT NOT NULL DEFAULT ''",'options':"TEXT NOT NULL DEFAULT '[]'",'commission':'INTEGER NOT NULL DEFAULT 0'},
            'orders':{'cancel_reason':"TEXT NOT NULL DEFAULT ''"},
            'order_items':{'product_id':'INTEGER','unit_cost':'INTEGER NOT NULL DEFAULT 0','commission':'INTEGER NOT NULL DEFAULT 0','customization':"TEXT NOT NULL DEFAULT ''",'stock_used':'INTEGER NOT NULL DEFAULT 0'}
        }
        fields['products'].update(prep_minutes='INTEGER NOT NULL DEFAULT 0',
                                  equipment="TEXT NOT NULL DEFAULT ''")
        fields['orders']['revision'] = 'INTEGER NOT NULL DEFAULT 0'
        fields['order_items']['retail']='INTEGER NOT NULL DEFAULT 0'
        fields['order_items'].update(prep_minutes='INTEGER NOT NULL DEFAULT 0',
                                     equipment="TEXT NOT NULL DEFAULT ''",
                                     prep_status='TEXT', prep_started='TEXT')
        fields['orders'].update(panel_parent='INTEGER', panel_key='TEXT', request_key='TEXT', request_hash='TEXT')
        fields['tabs'] = {'studio_location': 'TEXT', 'team_mode': 'INTEGER NOT NULL DEFAULT 0'}
        fields['products'].update(featured='INTEGER NOT NULL DEFAULT 0',
                                  house='INTEGER NOT NULL DEFAULT 0',
                                  pairing='INTEGER NOT NULL DEFAULT 0')
        fields['products'].update(recipe='TEXT', steps='TEXT', vessel='TEXT')
        fields['order_items'].update(list_unit='INTEGER', team_unit='INTEGER', line_discount='INTEGER NOT NULL DEFAULT 0')
        for table, cols in fields.items():
            have = {r['name'] for r in c.execute('PRAGMA table_info('+table+')')}
            for col, typ in cols.items():
                if col not in have:
                    c.execute(f'ALTER TABLE {table} ADD COLUMN {col} {typ}')
                    if col=='team_price': c.execute('UPDATE products SET team_price=price')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS panel_once ON orders(panel_key) WHERE panel_key IS NOT NULL')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS customer_order_once ON orders(request_key) WHERE request_key IS NOT NULL')
        c.execute('CREATE INDEX IF NOT EXISTS panel_links ON orders(panel_parent) WHERE panel_parent IS NOT NULL')
        for sql in [
            'CREATE TABLE IF NOT EXISTS categories(name TEXT PRIMARY KEY, position INTEGER NOT NULL DEFAULT 0)',
            'CREATE TABLE IF NOT EXISTS members(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,pin TEXT NOT NULL DEFAULT "")',
            'CREATE TABLE IF NOT EXISTS consumption(id INTEGER PRIMARY KEY,member_id INTEGER NOT NULL,product_id INTEGER,name TEXT,qty INTEGER,unit_price INTEGER,unit_cost INTEGER,customization TEXT,created_at TEXT)',
            'CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY,tab_id INTEGER,member_id INTEGER,method TEXT NOT NULL,amount INTEGER NOT NULL,created_at TEXT NOT NULL)',
            'CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY,table_no INTEGER,customer TEXT,kind TEXT,message TEXT,created_at TEXT,resolved INTEGER DEFAULT 0)',
            'CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,actor TEXT,action TEXT,details TEXT,created_at TEXT)',
            'CREATE TABLE IF NOT EXISTS cash_closings(id INTEGER PRIMARY KEY,day TEXT UNIQUE,expected INTEGER,counted INTEGER,note TEXT,created_at TEXT)',
            'CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)'
        ]: c.execute(sql)
        c.execute('INSERT OR IGNORE INTO categories(name,position) SELECT category,MIN(id) FROM products GROUP BY category')
        c.execute('''CREATE TABLE IF NOT EXISTS product_photos(
            token TEXT PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            position INTEGER NOT NULL, image TEXT NOT NULL, UNIQUE(product_id,position))''')
        # Seed once. A later rename or deletion belongs to the administrator.
        if not c.execute("SELECT 1 FROM settings WHERE key='studio_shop'").fetchone():
            shop='Arte e Marcenaria'
            position=c.execute('SELECT MIN(10000,COALESCE(MAX(position),0)+1) FROM categories').fetchone()[0]
            c.execute('INSERT OR IGNORE INTO categories(name,position) VALUES(?,?)',(shop,position))
            c.execute("INSERT INTO settings(key,value) VALUES('studio_shop',?)",(shop,))
        if version<2:
            c.execute("""INSERT INTO payments(tab_id,method,amount,created_at)
                SELECT t.id,COALESCE(NULLIF(t.payment,''),'Não informado'),COALESCE(SUM(i.qty*i.unit_price-i.line_discount),0),t.closed_at
                FROM tabs t LEFT JOIN orders o ON o.tab_id=t.id LEFT JOIN order_items i ON i.order_id=o.id
                WHERE t.paid=1 AND t.closed_at IS NOT NULL GROUP BY t.id""")
        if 'customer' not in {r['name'] for r in c.execute('PRAGMA table_info(payments)')}:
            c.execute('ALTER TABLE payments ADD COLUMN customer TEXT')
        payment_cols={r['name'] for r in c.execute('PRAGMA table_info(payments)')}
        for name in ('voided_at','void_reason'):
            if name not in payment_cols:
                c.execute('ALTER TABLE payments ADD COLUMN '+name+' TEXT')
        if version < 3:
            c.execute('PRAGMA user_version=3')
        from email_receipts import migrate as migrate_receipts
        migrate_receipts(c)
        corrected_count=reviewed_spellings(c,now())
        if corrected_count:app.logger.info('Revisão ortográfica do cardápio: %d produtos corrigidos.',corrected_count)
    def automatic():
        validated = {}
        first_pass = True
        while True:
            try:
                created = maintain_automatic_backup(db, DB, backups, validated=validated)
                if created or first_pass:
                    app.logger.warning('Backup automático verificado (%s); até %d cópias; %d MiB livres',
                                       'nova cópia' if created else 'cópia existente',
                                       offsite_local_limit(backups), shutil.disk_usage(backups).free//_MIB)
                    first_pass = False
            except Exception: app.logger.exception('Falha no backup')
            time.sleep(600)
    if not os.environ.get('ATRIO_TEST'): threading.Thread(target=automatic,daemon=True).start()
    def rows(c, sql, params=()): return [dict(r) for r in c.execute(sql,params)]
    def payload():
        d=request.get_json(silent=True)
        if not isinstance(d,dict):raise ValueError('Dados inválidos')
        return d
    def error(msg,code=400): return jsonify(error=msg),code
    def integer(x, low=0, high=100000000):
        if isinstance(x,bool) or not isinstance(x,int) or not low<=x<=high: raise ValueError('Valor inválido')
        return x
    def audit(c,action,details):
        actor=session.get('role') or ('Equipe '+str(session['member']) if session.get('member') else 'Cliente')
        c.execute('INSERT INTO audit(actor,action,details,created_at) VALUES(?,?,?,?)',(actor,action,json.dumps(details,ensure_ascii=False),now()))
    def protected(role='admin'):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a,**kw):
                r=session.get('role')
                if r!='admin': return error('Acesso não autorizado',401)
                return fn(*a,**kw)
            return wrapper
        return deco
    def replace(endpoint, fn): app.view_functions[endpoint]=fn
    def table_code(table):
        return hmac.new(app.secret_key.encode('utf-8'),
                        f'atrio/mesa/{table}'.encode('ascii'), hashlib.sha256).hexdigest()

    def valid_table_code(table, code):
        return isinstance(code, str) and code.isascii() and secrets.compare_digest(code, table_code(table))

    def online_table_page(table):
        code = request.args.get('qr', '')
        if not 1 <= table <= 7 or not valid_table_code(table, code):
            abort(404)
        response = make_response(render_template('index.html', table=table, table_code=code))
        response.headers.update({'Cache-Control':'no-store', 'Referrer-Policy':'no-referrer',
                                 'X-Robots-Tag':'noindex'})
        return response

    if online:
        replace('table_page', online_table_page)

    @app.after_request
    def security_and_cache(response):
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
        response.headers.setdefault('Referrer-Policy','no-referrer')
        if online:
            # Short initial HSTS rollout; no includeSubDomains or preload.
            response.headers['Strict-Transport-Security']='max-age=86400'
        # Observe CSP violations before enforcement: current inline UI needs review.
        response.headers['Content-Security-Policy']="frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
        response.headers['Content-Security-Policy-Report-Only']=(
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self'; font-src 'self' data:; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        if request.path.startswith('/api/catalog/') and response.status_code in (200,304) and response.headers.get('Cache-Control','').startswith('public,'):
            return response
        if request.path not in ('/', '/cardapio', '/api/products') and not request.path.startswith('/static/'):
            response.headers['Cache-Control']='no-store'
        return response

    @app.before_request
    def protect_writes():
        if request.method in ('POST','PATCH','DELETE','PUT') and request.path.startswith('/api/'):
            if not request.is_json: return error('Envie JSON',415)
            if request.headers.get('Sec-Fetch-Site')=='cross-site': return error('Origem inválida',403)
    @app.errorhandler(ValueError)
    def invalid(e): return error(str(e))
    @app.errorhandler(sqlite3.IntegrityError)
    def conflict(e): return error('Operação conflitante ou duplicada',409)
    attempts={}
    public_events={}
    event_lock=threading.Lock()
    def allow_event(kind, table):
        t=time.monotonic()
        keys=((kind,'ip',request.remote_addr),(kind,'table',table))
        with event_lock:
            for key in list(public_events):
                public_events[key]=[x for x in public_events[key] if t-x<60]
                if not public_events[key]:del public_events[key]
            if any(len(public_events.get(key,[]))>=limit for key,limit in zip(keys,(20,20 if kind=='order' else 12))):
                return False
            for key in keys:public_events.setdefault(key,[]).append(t)
            return True
    def allow_login(key):
        t=time.monotonic()
        a=[x for x in attempts.get(key,[]) if t-x<300]
        attempts[key]=a
        if len(a)>=8:return False
        a.append(t);return True
    def login():
        if not allow_login(('panel',request.remote_addr)):return error('Tente novamente em cinco minutos',429)
        pwd=str(payload().get('password',''))
        if admin_password and secrets.compare_digest(pwd.encode('utf-8'),admin_password.encode('utf-8')): role='admin'
        elif not admin_password:return error('Servidor iniciado sem senha administrativa. Encerre o servidor e abra INICIAR.bat.',503)
        else:return error('Senha incorreta',401)
        attempts.pop(('panel',request.remote_addr),None)
        session.clear();session['role']=role
        return jsonify(ok=True,role=role)
    replace('login',login)
    replace('panel',lambda:render_template('panel2.html'))
    def shop_category(c):
        return c.execute("SELECT value FROM settings WHERE key='studio_shop'").fetchone()[0]

    def attach_photos(c, products):
        by_id={p['id']:p for p in products}
        for pid,token in c.execute('SELECT product_id,token FROM product_photos ORDER BY product_id,position'):
            if pid in by_id:
                by_id[pid].setdefault('gallery',[]).append('/api/photos/'+token)

    @app.get('/api/photos/<token>')
    def product_photo(token):
        with db() as c:
            row=c.execute("""SELECT g.image FROM product_photos g JOIN products p ON p.id=g.product_id
                WHERE g.token=? AND (? OR (p.available=1 AND (p.stock IS NULL OR p.stock>0)))""",
                (token,session.get('role')=='admin')).fetchone()
        if not row:abort(404)
        prefix,data=row[0].split(',',1)
        return base64.b64decode(data),200,{'Content-Type':prefix[5:-7],'X-Content-Type-Options':'nosniff'}

    def public_media(value,size):
        try:
            data=webp(value,size)
        except ValueError:
            abort(404)
        response=make_response(data)
        response.mimetype='image/webp'
        response.headers['Cache-Control']='public, max-age=31536000, immutable'
        response.set_etag(hashlib.sha256(data).hexdigest())
        return response.make_conditional(request)

    @app.get('/api/catalog/cover/<int:pid>/<revision>/<size>')
    def public_cover(pid,revision,size):
        with db() as c:
            row=c.execute("SELECT image FROM products WHERE id=? AND available=1 AND (stock IS NULL OR stock>0)",(pid,)).fetchone()
        if not row or not row[0] or photo_version(row[0])!=revision:abort(404)
        return public_media(row[0],size)

    @app.get('/api/catalog/gallery/<token>/<size>')
    def public_gallery(token,size):
        with db() as c:
            row=c.execute("SELECT g.image FROM product_photos g JOIN products p ON p.id=g.product_id WHERE g.token=? AND p.available=1 AND (p.stock IS NULL OR p.stock>0)",(token,)).fetchone()
        if not row:abort(404)
        return public_media(row[0],size)

    def save_photos(c,pid,photos):
        if not isinstance(photos,list) or len(photos)>6:
            raise ValueError('Escolha até 6 fotos.')
        existing={'/api/photos/'+token:image for token,image in c.execute(
            'SELECT token,image FROM product_photos WHERE product_id=? ORDER BY position',(pid,))}
        images=[]
        for value in photos:
            if not isinstance(value,str):raise ValueError('Foto inválida.')
            image=existing.get(value) or valid_image(value)
            if not image:raise ValueError('Confira as fotos ou recarregue o cadastro.')
            prefix,data=image.split(',',1)
            raw=base64.b64decode(data,validate=True)
            if not ((prefix=='data:image/jpeg;base64' and raw.startswith(b'\xff\xd8\xff')) or
                    (prefix=='data:image/png;base64' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or
                    (prefix=='data:image/webp;base64' and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP')):
                raise ValueError('Formato de foto inválido.')
            images.append(image)
        c.execute('UPDATE products SET image=? WHERE id=?',(images[0] if images else '',pid))
        if images[1:]==list(existing.values()):return
        c.execute('DELETE FROM product_photos WHERE product_id=?',(pid,))
        c.executemany('INSERT INTO product_photos VALUES(?,?,?,?)',
            [(secrets.token_hex(16),pid,i,img) for i,img in enumerate(images[1:])])

    def catalog(team=False, embedded=False):
        with db() as c:
            shop=shop_category(c)
            result=rows(c,'''SELECT p.id,p.featured,p.house,p.pairing,p.category,p.name,p.description,p.image,p.ingredients,p.volume,p.allergens,p.flavor,p.options,p.available,
              '''+('CASE WHEN p.team_price>0 AND p.team_price<=p.price THEN p.team_price ELSE p.price END' if team else 'p.price')+''' price FROM products p JOIN categories c ON c.name=p.category
              WHERE p.available=1 AND (p.stock IS NULL OR p.stock>0) ORDER BY c.position,c.name,p.id''')
            attach_photos(c,result)
        for p in result:
            p['options']=json.loads(p['options'])
            p['retail']=p['category']==shop
            if not embedded:
                cover_urls(p)
                p['gallery_thumbs']=[url.replace('/api/photos/','/api/catalog/gallery/')+'/thumb' for url in p.get('gallery',[])]
                p['gallery']=[url.replace('/api/photos/','/api/catalog/gallery/')+'/full' for url in p.get('gallery',[])]
        return result
    def menu(team=False):
        response=jsonify(catalog(team))
        if not team:
            response.headers['Cache-Control']='public, no-cache'
            response.add_etag()
            response.make_conditional(request)
        return response
    replace('products',lambda:menu())
    def selection(c,items,team=False):
        if not isinstance(items,list) or not 1<=len(items)<=25:raise ValueError('Escolha produtos')
        result=[]
        for i in items:
            if not isinstance(i,dict):raise ValueError('Item inválido')
            pid=integer(i.get('id'),1);qty=integer(i.get('qty'),1,20)
            p=c.execute('SELECT * FROM products WHERE id=? AND available=1',(pid,)).fetchone()
            if not p:raise ValueError('Produto indisponível')
            chosen=i.get('options',[])
            if not isinstance(chosen,list) or any(not isinstance(x,str) for x in chosen) or len(chosen)!=len(set(chosen)):raise ValueError('Adicionais inválidos')
            opts={x['name']:x for x in json.loads(p['options'])}
            if any(x not in opts for x in chosen):raise ValueError('Adicional indisponível')
            if sum(opts[x].get('group')=='leite' for x in chosen)>1:raise ValueError('Escolha apenas um leite')
            unit=(effective_team_price(p['price'],p['team_price']) if team else p['price'])+sum(opts[x]['price'] for x in chosen)
            if p['stock'] is not None:
                if p['stock']<qty:raise ValueError('Estoque insuficiente: '+p['name'])
                c.execute('UPDATE products SET stock=stock-? WHERE id=?',(qty,pid))
            result.append((p,qty,unit,', '.join(chosen)))
        return result
    STUDIO = 8  # Public QR identifier only. Each studio tab has its own negative slot.

    @app.get('/estudio')
    def studio_page():
        code = request.args.get('qr', '')
        if online and not valid_table_code(STUDIO, code):
            abort(404)
        response = make_response(render_template('index.html', table=STUDIO, table_code=code))
        response.headers.update({'Cache-Control':'no-store', 'Referrer-Policy':'no-referrer',
                                 'X-Robots-Tag':'noindex'})
        return response

    def location(d):
        place = d.get('location')
        if place not in ('Recepção','Espera','Maca'):
            raise ValueError('Escolha onde você está no estúdio.')
        if place == 'Maca':
            number = str(d.get('bed','')).strip()
            if number and (not number.isdecimal() or len(number)>2):
                raise ValueError('Confira o número da maca.')
            if number:
                place += ' ' + number
        return place

    def open_tab(c, table, name, d):
        if table == STUDIO:
            place = location(d)
            # A name alone must never grant access to another studio tab.
            prior = d.get('previous')
            if isinstance(prior,str) and prior:
                tab = c.execute("""SELECT t.id,t.team_mode FROM tabs t JOIN orders o ON o.tab_id=t.id
                    WHERE t.closed_at IS NULL AND t.studio_location=? AND o.customer=?
                    AND o.tracking=?""",(place,name,prior)).fetchone()
                if tab:
                    return tab
            table = c.execute('SELECT -COALESCE(MAX(id),0)-1 FROM tabs').fetchone()[0]
        else:
            place = None
            tab = c.execute('SELECT id,team_mode FROM tabs WHERE table_no=? AND closed_at IS NULL',(table,)).fetchone()
            if tab:
                return tab
        tid = c.execute('INSERT INTO tabs(table_no,opened_at,studio_location) VALUES(?,?,?)',
                        (table,now(),place)).lastrowid
        return tid, False

    def insert_items(c,oid,selected,team):
        shop=shop_category(c)
        for p,q,price,custom in selected:
            # Add-ons keep their registered price, regardless of team discount.
            team_price = effective_team_price(p['price'],p['team_price']) + price - p['price']
            c.execute('INSERT INTO order_items(order_id,product_name,qty,unit_price,product_id,unit_cost,commission,customization,stock_used,prep_minutes,equipment,list_unit,team_unit,retail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(oid,p['name']+(' — '+p['flavor'] if p['flavor'] else ''),q,team_price if team else price,p['id'],p['cost'],0,custom,int(p['stock'] is not None),p['prep_minutes'],p['equipment'],price,team_price,p['category']==shop))

    @app.get('/api/admin/additions')
    @protected()
    def additions():
        with db() as c:
            products=rows(c,"""SELECT id,name,category,flavor,price,team_price,options,stock
                FROM products WHERE available=1 AND (stock IS NULL OR stock>0)
                ORDER BY category,name""")
            shop=shop_category(c)
            for product in products:
                product['retail']=product['category']==shop
                product['options']=json.loads(product['options'])
                product['team_price']=effective_team_price(product['price'],product['team_price'])
            return jsonify(products=products,key=secrets.token_hex(20))

    @app.post('/api/admin/tabs/<int:tid>/add')
    @protected()
    def add_to_tab(tid):
        d=payload()
        parent=integer(d.get('parent'),1)
        key=d.get('key')
        delivered=d.get('delivered')
        if not isinstance(key,str) or len(key)!=40 or type(delivered) is not bool:
            return error('Confira o lançamento.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            existing=c.execute('SELECT id,tab_id,panel_parent FROM orders WHERE panel_key=?',(key,)).fetchone()
            if existing:
                if existing['tab_id']!=tid or existing['panel_parent']!=parent:
                    return error('Confira os lançamentos antes de tentar novamente.',409)
                return jsonify(ok=True,order_id=existing['id'],duplicate=True)
            target=c.execute("""SELECT t.team_mode,o.customer FROM tabs t JOIN orders o ON o.tab_id=t.id
                WHERE t.id=? AND t.closed_at IS NULL AND o.id=? AND o.panel_parent IS NULL""",
                (tid,parent)).fetchone()
            if not target:
                return error('A comanda foi encerrada ou o pedido pertence a outra comanda.',409)
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pb_test'").fetchone():
                if c.execute("SELECT 1 FROM pb_test WHERE tid=? AND state IN ('creating','pending','review')",(tid,)).fetchone():
                    return error('Há um pagamento em andamento.',409)
            selected=selection(c,[d.get('item')])
            status='Entregue' if delivered else 'Novo'
            oid=c.execute("""INSERT INTO orders(tab_id,customer,note,created_at,status,panel_parent,panel_key)
                          VALUES(?,?,?,?,?,?,?)""",(tid,target['customer'],str(d.get('note',''))[:300],
                          now(),status,parent,key)).lastrowid
            insert_items(c,oid,selected,target['team_mode'])
            total=c.execute('SELECT qty*unit_price FROM order_items WHERE order_id=?',(oid,)).fetchone()[0]
            if total!=d.get('total') or bool(target['team_mode'])!=d.get('team'):
                raise ValueError('O preço mudou. Feche e abra novamente para conferir o valor.')
            audit(c,'item pelo painel',dict(comanda=tid,pedido=oid,origem=parent,status=status,total=total))
        return jsonify(ok=True,order_id=oid),201

    @app.post('/api/admin/orders/manual')
    @protected()
    def manual_order():
        """Launch a first order or a new customer in an open tab from the panel."""
        d=payload()
        key=d.get('key')
        name=d.get('name')
        delivered=d.get('delivered')
        team=d.get('team')
        if not isinstance(key,str) or not re.fullmatch(r'[a-f0-9]{40}',key):
            return error('Confira o identificador do lançamento.')
        if not isinstance(name,str) or not name.strip() or len(name.strip())>60:
            return error('Informe o nome do cliente (até 60 caracteres).')
        name=name.strip()
        if type(delivered) is not bool or type(team) is not bool:
            return error('Confira os dados do lançamento.')
        expected_total=integer(d.get('total'),0)
        target=d.get('tab_id')
        fingerprint=hashlib.sha256(json.dumps(d,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            existing=c.execute('SELECT id,tab_id,panel_parent,request_hash FROM orders WHERE panel_key=?',(key,)).fetchone()
            if existing:
                if existing['panel_parent'] is not None or not secrets.compare_digest(existing['request_hash'] or '',fingerprint):
                    return error('Confira os lançamentos anteriores antes de tentar novamente.',409)
                return jsonify(ok=True,order_id=existing['id'],tab_id=existing['tab_id'],duplicate=True)
            if target is not None:
                tid=integer(target,1)
                tab=c.execute('SELECT team_mode FROM tabs WHERE id=? AND closed_at IS NULL',(tid,)).fetchone()
                if not tab:
                    return error('A comanda foi encerrada. Atualize o painel.',409)
                actual_team=bool(tab['team_mode'])
                from email_receipts import check_manual_new_name
                conflict=check_manual_new_name(c,tid,name,d.get('contact_id'))
                if conflict:
                    return error(conflict,409)
            else:
                table=integer(d.get('table'),1,STUDIO)
                if table!=STUDIO and c.execute('SELECT 1 FROM tabs WHERE table_no=? AND closed_at IS NULL',(table,)).fetchone():
                    return error('A mesa já recebeu um pedido. Atualize e selecione a comanda aberta.',409)
                tid,actual_team=open_tab(c,table,name,{'location':d.get('location'),'bed':d.get('bed','')})
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pb_test'").fetchone():
                if c.execute("SELECT 1 FROM pb_test WHERE tid=? AND state IN ('creating','pending','review')",(tid,)).fetchone():
                    return error('Há um pagamento em andamento.',409)
            selected=selection(c,[d.get('item')])
            status='Entregue' if delivered else 'Novo'
            oid=c.execute("""INSERT INTO orders(tab_id,customer,note,created_at,status,panel_key,request_hash)
                VALUES(?,?,?,?,?,?,?)""",(tid,name,str(d.get('note',''))[:300],now(),status,key,fingerprint)).lastrowid
            insert_items(c,oid,selected,actual_team)
            total=c.execute('SELECT qty*unit_price FROM order_items WHERE order_id=?',(oid,)).fetchone()[0]
            if total!=expected_total or bool(actual_team)!=team:
                # Raise to roll back the tab, item, order and stock together.
                raise ValueError('O preço mudou. Feche e abra novamente para conferir o valor.')
            if d.get('contact_id') is not None:
                from email_receipts import bind
                contact_id=integer(d['contact_id'],1)
                contact=c.execute('SELECT name FROM receipt_contacts WHERE id=?',(contact_id,)).fetchone()
                if not contact or contact['name']!=name:
                    raise ValueError('O cadastro mudou. Escolha novamente.')
                bind(c,tid,name,contact_id)
            audit(c,'pedido pelo painel',dict(comanda=tid,pedido=oid,status=status,total=total))
        return jsonify(ok=True,order_id=oid,tab_id=tid),201

    def place():
        d=payload(); table=integer(d.get('table'),1,STUDIO);name=str(d.get('name','')).strip()[:60]
        if online and not valid_table_code(table, d.get('table_code')):
            return error('Escaneie o QR Code da mesa para fazer o pedido.', 403)
        if not name:return error('Informe seu nome')
        key=d.get('request_key')
        if key is not None and (not isinstance(key,str) or not re.fullmatch(r'[a-f0-9]{32}',key)):
            return error('Identificador do pedido inválido')
        fingerprint=hashlib.sha256(json.dumps({k:v for k,v in d.items() if k!='request_key'},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest() if key else None
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if key:
                previous=c.execute('SELECT id,tracking,request_hash FROM orders WHERE request_key=?',(key,)).fetchone()
                if previous:
                    if not secrets.compare_digest(previous['request_hash'] or '',fingerprint):
                        return error('O pedido anterior precisa ser conferido no balcão antes de alterar os itens.',409)
                    return jsonify(ok=True,order_id=previous['id'],tracking=previous['tracking'],duplicate=True),200
            if not allow_event('order',table):return error('Aguarde antes de enviar outro pedido',429)
            selected=selection(c,d.get('items'))
            tid, team = open_tab(c, table, name, d)
            from email_receipts import guard_public_name
            guard_public_name(c,tid,name,d.get('previous'))
            token=secrets.token_urlsafe(24)
            oid=c.execute('INSERT INTO orders(tab_id,customer,note,created_at,tracking,request_key,request_hash) VALUES(?,?,?,?,?,?,?)',(tid,name,str(d.get('note',''))[:300],now(),token,key,fingerprint)).lastrowid
            insert_items(c,oid,selected,team)
            audit(c,'pedido',{'id':oid,'mesa':table})
        return jsonify(ok=True,order_id=oid,tracking=token),201
    replace('create_order',place)

    @app.post('/api/orders/recover')
    def recover_order():
        d=payload();table=integer(d.get('table'),1,STUDIO);key=d.get('request_key')
        if online and not valid_table_code(table,d.get('table_code')):return error('Escaneie o QR Code da mesa.',403)
        if not isinstance(key,str) or not re.fullmatch(r'[a-f0-9]{32}',key):return error('Identificador inválido')
        with db() as c:
            row=c.execute("SELECT o.id,o.tracking,CASE WHEN t.studio_location IS NOT NULL THEN 8 ELSE t.table_no END AS place FROM orders o JOIN tabs t ON t.id=o.tab_id WHERE o.request_key=?", (key,)).fetchone()
        if not row or row['place']!=table:return error('Pedido não localizado',404)
        return jsonify(ok=True,order_id=row['id'],tracking=row['tracking'])
    def tab_total(c,tid):
        return c.execute("SELECT COALESCE(SUM(qty*unit_price-line_discount),0) FROM orders JOIN order_items ON orders.id=order_id WHERE tab_id=? AND status<>'Cancelado'",(tid,)).fetchone()[0]
    def paid(c,tid):return c.execute('SELECT COALESCE(SUM(amount),0) FROM payments WHERE tab_id=? AND voided_at IS NULL',(tid,)).fetchone()[0]
    @app.post('/api/admin/tabs/<int:tid>/team')
    @protected()
    def set_team(tid):
        d = payload()
        enabled = d.get('enabled')
        if type(enabled) is not bool:
            return error('Escolha a tabela de preços.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            tab = c.execute('SELECT team_mode FROM tabs WHERE id=? AND closed_at IS NULL',(tid,)).fetchone()
            if not tab or paid(c,tid) or bool(tab[0]) == enabled:
                return error('Confira a comanda. Só é possível alterar antes de receber.',409)
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pb_test'").fetchone():
                if c.execute("SELECT 1 FROM pb_test WHERE tid=? AND state IN ('creating','pending','review')",(tid,)).fetchone():
                    return error('Há um pagamento em andamento.',409)
            items = rows(c, """SELECT i.id,qty,list_unit,team_unit,unit_price FROM order_items i
                JOIN orders o ON o.id=i.order_id WHERE o.tab_id=? AND o.status<>'Cancelado' AND i.qty>0
                ORDER BY i.id""",(tid,))
            if c.execute('SELECT 1 FROM order_items i JOIN orders o ON o.id=i.order_id WHERE o.tab_id=? AND i.line_discount>0 AND o.status<>?',(tid,'Cancelado')).fetchone():
                return error('Ajuste o abatimento registrado antes de mudar o preço de equipe.',409)
            if not items or d.get('items') != [i['id'] for i in items]:
                return error('A comanda mudou. Confira os itens.',409)
            prices = [recorded_prices(i) for i in items]
            c.executemany('UPDATE order_items SET unit_price=?,list_unit=?,team_unit=? WHERE id=?',
                          [(team_price if enabled else regular,regular,team_price,i['id'])
                           for i,(regular,team_price) in zip(items,prices)])
            c.execute('UPDATE tabs SET team_mode=? WHERE id=?',(enabled,tid))
            original = sum(i['qty']*regular for i,(regular,_) in zip(items,prices))
            audit(c,'preço de equipe',dict(comanda=tid,ativo=enabled,original=original,
                                          desconto=original-tab_total(c,tid)))
        return jsonify(ok=True)

    @app.get('/api/admin/recipe/<int:pid>')
    @protected()
    def recipe(pid):
        with db() as c:
            row = c.execute("""SELECT image,recipe,steps,vessel,ingredients,volume,equipment,
                                prep_minutes FROM products WHERE id=?""",(pid,)).fetchone()
            if not row:
                return error('Produto indisponível.',404)
            return jsonify(dict(row))

    def customer_accounts(c, tid):
        return rows(c, '''
            SELECT o.customer, SUM(i.qty*i.unit_price-i.line_discount) AS total,
                   COALESCE((SELECT SUM(p.amount) FROM payments p
                             WHERE p.tab_id=o.tab_id AND p.customer=o.customer AND p.voided_at IS NULL),0) AS received
            FROM orders o JOIN order_items i ON i.order_id=o.id
            WHERE o.tab_id=? AND o.status<>'Cancelado'
            GROUP BY o.customer ORDER BY MIN(o.id)
        ''', (tid,))

    @protected()
    def state():
        with db() as c:
            c.execute('BEGIN')
            tabs=rows(c,'SELECT * FROM tabs WHERE closed_at IS NULL ORDER BY table_no')
            for t in tabs:
                t['orders']=rows(c,'SELECT id,panel_parent,customer,note,status,created_at,cancel_reason,revision FROM orders WHERE tab_id=? ORDER BY id',(t['id'],))
                for o in t['orders']:o['items']=rows(c,'SELECT id,retail,product_id,list_unit,team_unit,product_name,qty,unit_price,line_discount,customization,prep_minutes,equipment,prep_started,COALESCE(prep_status,?) AS status FROM order_items WHERE order_id=? AND qty>0 ORDER BY id',(o['status'],o['id']))
                t['people']=customer_accounts(c,t['id'])
                t['total']=tab_total(c,t['id']);t['received']=paid(c,t['id']);t['balance']=t['total']-t['received']
                t['unassigned']=t['received']-sum(p['received'] for p in t['people'])
            data=dict(tabs=tabs,alerts=rows(c,'SELECT * FROM alerts WHERE resolved=0 ORDER BY id'),role=session['role'])
            if os.environ.get('ATRIO_TEST')=='1' and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pb_test'").fetchone():
                data['sandbox']=rows(c,"SELECT t.table_no, p.state FROM pb_test p JOIN tabs t ON t.id=p.tid WHERE p.state IN ('creating','pending','review')")
            if session['role']=='admin' and request.args.get('operacao')!='1':
                data['shop_category']=shop_category(c)
                data['products']=rows(c,'SELECT * FROM products ORDER BY id');data['categories']=rows(c,'SELECT * FROM categories ORDER BY position,name')
                attach_photos(c,data['products'])
        return jsonify(data)
    replace('state',state)
    stages = ('Novo', 'Em preparo', 'Pronto', 'Entregue')

    def update_items(c, oid, status, item_id=None):
        condition = 'order_id=? AND qty>0'
        args = (oid,)
        if item_id is not None:
            condition += ' AND id=?'
            args += (item_id,)
        c.execute(f'''UPDATE order_items SET prep_status=?,
            prep_started=CASE WHEN ?='Novo' THEN NULL WHEN ?='Em preparo'
                         THEN COALESCE(prep_started,?) ELSE prep_started END
            WHERE {condition}''', (status,status,status,now(),*args))

    @protected()
    def update_order(oid):
        d=payload();status=d.get('status');reason=str(d.get('reason','')).strip()[:300]
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            o=c.execute('SELECT o.* FROM orders o JOIN tabs t ON t.id=o.tab_id WHERE o.id=? AND t.closed_at IS NULL',(oid,)).fetchone()
            if not o:return error('Pedido não encontrado',404)
            if o['status']=='Cancelado':return error('Pedido já cancelado')
            if d.get('revision',o['revision']) != o['revision']:
                return error('O pedido mudou em outro dispositivo. Confira a fila.',409)
            item_id=d.get('item_id')
            if item_id is not None:
                item_id=integer(item_id,1)
                item=c.execute('SELECT * FROM order_items WHERE id=? AND order_id=? AND qty>0',(item_id,oid)).fetchone()
                if not item:return error('Item não encontrado',404)
                current=item['prep_status'] or o['status']
                if item['retail']:
                    if (current,status) not in (('Novo','Pronto'),('Em preparo','Pronto'),('Pronto','Entregue')):
                        return error('Confira a etapa de entrega da peça.',409)
                elif status not in stages or stages.index(status)!=stages.index(current)+1:
                    return error('Etapa inválida para o item',409)
                c.execute('UPDATE order_items SET prep_status=? WHERE order_id=? AND prep_status IS NULL',
                          (o['status'],oid))
                update_items(c,oid,status,item_id)
                statuses={r[0] for r in c.execute('SELECT prep_status FROM order_items WHERE order_id=? AND qty>0',(oid,))}
                if statuses=={'Entregue'}:
                    status='Entregue'
                elif statuses <= {'Pronto','Entregue'}:
                    status='Pronto'
                else:
                    status='Em preparo'
            elif status=='Cancelado':
                if not reason:return error('Informe a justificativa')
                value=c.execute('SELECT COALESCE(SUM(qty*unit_price-line_discount),0) FROM order_items WHERE order_id=?',(oid,)).fetchone()[0]
                if paid(c,o['tab_id'])>tab_total(c,o['tab_id'])-value:return error('Há pagamento registrado; cancelamento excede saldo')
                account=next((p for p in customer_accounts(c,o['tab_id']) if p['customer']==o['customer']),None)
                if account and account['received']>account['total']-value:
                    return error('Este cliente já pagou parte deste consumo',409)
                for i in c.execute('SELECT * FROM order_items WHERE order_id=? AND stock_used=1 AND qty>0',(oid,)):
                    c.execute('UPDATE products SET stock=stock+? WHERE id=?',(i['qty'],i['product_id']))
            elif status not in stages:return error('Status inválido')
            if item_id is None:
                if d.get('acknowledge') and status=='Em preparo' and o['status']=='Novo':
                    c.execute("UPDATE order_items SET prep_status='Novo' WHERE order_id=? AND prep_status IS NULL",(oid,))
                else:
                    update_items(c,oid,status)
            c.execute('UPDATE orders SET status=?,cancel_reason=?,revision=revision+1 WHERE id=?',(status,reason,oid));audit(c,'status',{'pedido':oid,'status':status,'motivo':reason})
        return jsonify(ok=True)
    replace('update_order',update_order)
    def payments(d):
        entries=d.get('payments')
        if not isinstance(entries,list) or not 1<=len(entries)<=20:raise ValueError('Informe pagamento')
        result=[]
        for p in entries:
            if not isinstance(p,dict):raise ValueError('Pagamento inválido')
            if p.get('method') not in METHODS:raise ValueError('Forma inválida')
            result.append((p['method'],integer(p.get('amount'),1)))
        return result
    @protected()
    def close_tab(tid):
        d=payload()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM tabs WHERE id=? AND closed_at IS NULL',(tid,)).fetchone():return error('Comanda não encontrada',404)
            received=paid(c,tid)
            balance=tab_total(c,tid)-received
            accounts=customer_accounts(c,tid)
            customer=d.get('customer')
            unassigned=received-sum(p['received'] for p in accounts)
            target=balance
            if customer is not None:
                account=next((p for p in accounts if p['customer']==customer),None)
                if not account:return error('Cliente não encontrado',404)
                if unassigned:return error('Há pagamento anterior sem cliente identificado. Use o recebimento da mesa.',409)
                target=account['total']-account['received']
                if target<=0:return error('O cliente já quitou o consumo',409)
            if d.get('expected_balance',target)!=target or d.get('expected_received',received)!=received:
                return error('A comanda mudou em outro dispositivo. Confira os valores.',409)
            entries=payments(d) if target else []
            amount=sum(value for _,value in entries)
            if amount>target:return error('Pagamento excede saldo')
            allocations=[(p['customer'],p['total']-p['received']) for p in accounts
                         if p['total']>p['received'] and (customer is None or p['customer']==customer)]
            if unassigned:
                allocations=[(None,balance)]
            paid_customers=set()
            for method,value in entries:
                while value:
                    name, pending=allocations[0]
                    part=min(value,pending)
                    c.execute('INSERT INTO payments(tab_id,method,amount,created_at,customer) VALUES(?,?,?,?,?)',
                              (tid,method,part,now(),name))
                    paid_customers.add(name)
                    value-=part
                    if part==pending:
                        allocations.pop(0)
                    else:
                        allocations[0]=(name,pending-part)
            active=c.execute("SELECT 1 FROM orders WHERE tab_id=? AND status NOT IN ('Entregue','Cancelado')",(tid,)).fetchone()
            keep_open=d.get('keep_open') or (active and 'expected_balance' in d)
            if amount==balance and customer is None and not keep_open:
                methods=[r[0] for r in c.execute('SELECT DISTINCT method FROM payments WHERE tab_id=? AND voided_at IS NULL',(tid,))]
                c.execute('UPDATE tabs SET paid=1,closed_at=?,payment=? WHERE id=?',
                          (now(),'Misto' if len(methods)>1 else (methods[0] if methods else ''),tid))
            audit(c,'pagamento comanda',{'id':tid,'valor':amount,'cliente':customer})
            from email_receipts import enqueue_after_payment
            enqueue_after_payment(c,tid,paid_customers)
        return jsonify(ok=True,balance=balance-amount)
    replace('close_tab',close_tab)
    from cash_adjustments import register_adjustments
    register_adjustments(app, db, protected, now, audit, payload, integer, error, tab_total, paid)
    from email_receipts import register as register_receipts
    register_receipts(app,db,protected,payload,integer,error,audit)
    from balcao import register_documents
    register_documents(app, db, protected, catalog)
    replace('home', app.view_functions['public_menu'])

    @protected('admin')
    def product(pid=None):
        request.max_content_length=9_100_000
        d=payload();name=str(d.get('name','')).strip()[:100];category=str(d.get('category','')).strip()
        if not name:return error('Informe nome')
        opts=d.get('options',[])
        if not isinstance(opts,list):return error('Opções inválidas')
        clean=[]
        for o in opts:
            if not isinstance(o,dict):return error('Opção inválida')
            n=str(o.get('name','')).strip()[:80]
            if not n or n in [x['name'] for x in clean]:return error('Nome de adicional vazio ou duplicado')
            clean.append(dict(name=n,price=integer(o.get('price')),group='leite' if o.get('group')=='leite' else 'extra'))
        regular=integer(d.get('price'))
        special=d.get('team_price',regular)
        if special is None or special=='':special=regular
        special=effective_team_price(regular,integer(special))
        vals=(name,category,regular,special,integer(d.get('cost')),None if d.get('stock') is None else integer(d['stock']),int(bool(d.get('available'))),str(d.get('description',''))[:1500],valid_image(d.get('image','')),str(d.get('ingredients',''))[:1000],str(d.get('volume',''))[:100],str(d.get('allergens',''))[:500],str(d.get('flavor',''))[:100],json.dumps(clean,ensure_ascii=False),0)
        vals+= (integer(d.get('prep_minutes',0),0,240),str(d.get('equipment','')).strip()[:60])
        cols='name,category,price,team_price,cost,stock,available,description,image,ingredients,volume,allergens,flavor,options,commission,prep_minutes,equipment'
        with db() as c:
            if not c.execute('SELECT 1 FROM categories WHERE name=?',(category,)).fetchone():return error('Selecione uma categoria existente')
            old=None
            if pid is None:pid=c.execute('INSERT INTO products('+cols+') VALUES('+','.join('?' for _ in vals)+')',vals).lastrowid
            else:
                row=c.execute('SELECT * FROM products WHERE id=?',(pid,)).fetchone()
                if row:old={k:row[k] for k in row.keys() if k!='image'}
                if not c.execute('UPDATE products SET '+','.join(x+'=?' for x in cols.split(','))+' WHERE id=?',(*vals,pid)).rowcount:return error('Produto não encontrado',404)
            if 'photos' in d:
                save_photos(c,pid,d['photos'])
            # The product write above holds the SQLite write lock. Invalid
            # placements must roll back that write together with the flags.
            if 'house' in d:
                mode=integer(d['house'],0,2)
                if mode==2 and c.execute('SELECT COUNT(*) FROM products WHERE house=2 AND id<>?',(pid,)).fetchone()[0]>=2:
                    raise ValueError('Já há dois produtos fixos em Da casa. Libere uma vaga antes de fixar outro.')
                c.execute('UPDATE products SET house=? WHERE id=?',(mode,pid))
            for flag in ('featured','pairing'):
                if flag not in d:continue
                if type(d[flag]) not in (bool,int) or d[flag] not in (0,1):
                    raise ValueError('Confira as opções da vitrine.')
                if flag=='featured' and d[flag]:
                    c.execute('UPDATE products SET featured=0 WHERE featured=1 AND id<>?',(pid,))
                c.execute('UPDATE products SET '+flag+'=? WHERE id=?',(d[flag],pid))
            for field in ('recipe','steps','vessel'):
                if field in d:
                    value = str(d[field]).strip()
                    if len(value)>5000:
                        raise ValueError('Reduza o texto da ficha para 5.000 caracteres por campo.')
                    c.execute('UPDATE products SET '+field+'=? WHERE id=?',(value,pid))
            new={k:v for k,v in zip(cols.split(','),vals) if k!='image'}
            new.update({k:d[k] for k in ('recipe','steps','vessel','house','featured','pairing') if k in d})
            audit(c,'produto',{'id':pid,'before':old,'after':new,'photo':bool(d.get('photos',d.get('image')))})
        return jsonify(ok=True,id=pid)
    replace('edit_product',product);replace('add_product',product)
    @app.post('/api/admin/categories')
    @protected('admin')
    def category():
        d=payload();name=str(d.get('name','')).strip()[:70];old=d.get('old');pos=integer(d.get('position',0),0,10000)
        if not name:return error('Informe categoria')
        with db() as c:
            if d.get('delete'):
                if c.execute('SELECT 1 FROM products WHERE category=?',(old,)).fetchone():return error('Categoria possui produtos')
                c.execute('DELETE FROM categories WHERE name=?',(old,))
            elif old:
                c.execute('UPDATE categories SET name=?,position=? WHERE name=?',(name,pos,old));c.execute('UPDATE products SET category=? WHERE category=?',(name,old))
            else:c.execute('INSERT INTO categories VALUES(?,?)',(name,pos))
            if old and old==shop_category(c):
                c.execute("UPDATE settings SET value=? WHERE key='studio_shop'",('' if d.get('delete') else name,))
            audit(c,'categoria',d)
        return jsonify(ok=True)
    @app.post('/api/alerts')
    def alert():
        d=payload();table=integer(d.get('table'),1,STUDIO);name=str(d.get('name','')).strip()[:60];kind=d.get('kind')
        if online and not valid_table_code(table, d.get('table_code')):
            return error('Escaneie o QR Code da mesa para chamar o balcão.', 403)
        if not name or kind not in ('Atendente','Conta','Tatuagem','Piercing'):return error('Informe nome e solicitação')
        if not allow_event('alert',table):return error('Aguarde antes de enviar outra solicitação',429)
        with db() as c:
            if table == STUDIO:
                name = location(d) + ' · ' + name
            c.execute('INSERT INTO alerts(table_no,customer,kind,message,created_at) VALUES(?,?,?,?,?)',(table,name,kind,str(d.get('message',''))[:500],now()))
        return jsonify(ok=True)
    @app.post('/api/admin/alerts/<int:aid>')
    @protected()
    def resolve(aid):
        with db() as c:c.execute('UPDATE alerts SET resolved=1 WHERE id=?',(aid,));audit(c,'alerta resolvido',{'id':aid})
        return jsonify(ok=True)
    @protected('admin')
    def report():
        period=request.args.get('day',now()[:10])
        if len(period) not in (7,10):return error('Data inválida')
        with db() as c:
            c.execute('BEGIN')
            pay=rows(c,"SELECT method,SUM(amount) total FROM payments WHERE voided_at IS NULL AND substr(datetime(created_at,'-3 hours'),1,?)=? GROUP BY method ORDER BY total DESC",(len(period),period))
            items=rows(c,"""SELECT product_name,SUM(qty) qty,SUM(qty*unit_price-line_discount) total,SUM(qty*COALESCE(list_unit,unit_price)) original,SUM(line_discount) abatimento,SUM(qty*unit_cost) cost FROM order_items i JOIN orders o ON o.id=i.order_id JOIN tabs t ON t.id=o.tab_id WHERE o.status<>'Cancelado' AND i.qty>0 AND substr(datetime(o.created_at,'-3 hours'),1,?)=? GROUP BY product_name""",(len(period),period))
            cash=rows(c,"""SELECT cc.*,COALESCE((SELECT SUM(p.amount) FROM payments p
                WHERE p.method='Dinheiro' AND p.voided_at IS NULL AND date(p.created_at,'-3 hours')=cc.day),0) AS expected_current
                FROM cash_closings cc WHERE substr(cc.day,1,?)=?""",(len(period),period))
            return jsonify(payments=pay,items=items,cash=cash)
    replace('report',report)
    @app.post('/api/admin/cash')
    @protected('admin')
    def cash():
        d=payload();day=str(d.get('day',''));datetime.strptime(day,'%Y-%m-%d')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            expected=c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE voided_at IS NULL AND method='Dinheiro' AND date(created_at,'-3 hours')=?",(day,)).fetchone()[0]
            c.execute('INSERT INTO cash_closings(day,expected,counted,note,created_at) VALUES(?,?,?,?,?)',(day,expected,integer(d.get('counted')),str(d.get('note',''))[:500],now()))
            audit(c,'fechamento caixa',{'dia':day})
        return jsonify(ok=True)
    @app.get('/api/admin/audit')
    @protected('admin')
    def history():
        with db() as c:return jsonify(rows(c,'SELECT * FROM audit ORDER BY id DESC LIMIT 200'))
    @app.get('/qrcodes')
    def qr_page():
        if session.get('role')!='admin':return error('Acesso não autorizado',401)
        return render_template('qr.html', online=online)
    @app.get('/api/admin/qr/<int:table>')
    @protected('admin')
    def qr_svg(table):
        import qrcode
        from qrcode.image.svg import SvgPathImage
        from flask import Response
        from urllib.parse import urlsplit
        base=request.args.get('base','').rstrip('/')
        u=urlsplit(base)
        if not 1<=table<=STUDIO or u.scheme not in ('http','https') or not u.netloc or u.path or u.query or u.fragment:return error('Endereço inválido')
        if online and u.scheme != 'https':
            return error('Use o endereço HTTPS do sistema online.')
        link = base + ('/estudio' if table == STUDIO else '/mesa/' + str(table))
        if online:
            link += '?qr=' + table_code(table)
        return Response(qrcode.make(link,image_factory=SvgPathImage).to_string(),
                        mimetype='image/svg+xml', headers={'Cache-Control':'no-store'})

