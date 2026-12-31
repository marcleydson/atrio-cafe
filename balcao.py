"""Cardápio público e documentos de balcão."""
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from flask import abort, make_response, render_template, request, send_file
from thermal_receipt import render as render_thermal_receipt, plain_text as plain_receipt_text


def money(cents):
    return 'R$ ' + f'{cents / 100:,.2f}'.translate(str.maketrans(',.', '.,'))


def timestamp(value):
    return datetime.fromisoformat(value).strftime('%d/%m/%Y às %H:%M')


def register_documents(app, db, protected, catalog):
    app.jinja_env.filters.update(brl=money, data_br=timestamp)

    @app.get('/cardapio')
    def public_menu():
        return render_template('public_menu.html', products=catalog())

    @app.get('/api/admin/cardapio/exportar')
    @protected('admin')
    def export_menu():
        output = BytesIO()
        assets = Path(app.static_folder)
        with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
            archive.writestr('index.html', render_template('public_menu.html', products=catalog(embedded=True)))
            for filename in ('logo.jpg', 'style.css'):
                archive.write(assets / filename, 'static/' + filename)
        output.seek(0)
        return send_file(output, mimetype='application/zip', as_attachment=True,
                         download_name='Cardapio-Publico-Atrio.zip', max_age=0)

    @app.get('/api/admin/comandas/encerradas')
    @protected()
    def closed_tabs():
        with db() as connection:
            records = [dict(row) for row in connection.execute("""
                SELECT t.id, t.table_no, t.closed_at, t.studio_location,
                    (SELECT customer FROM orders WHERE tab_id=t.id
                     AND status<>'Cancelado' ORDER BY id LIMIT 1) AS customer
                FROM tabs t WHERE t.paid=1 AND t.closed_at IS NOT NULL
                ORDER BY t.closed_at DESC, t.id DESC LIMIT 100
            """)]
            for record in records:
                record['customers'] = [dict(row) for row in connection.execute("""
                    SELECT DISTINCT o.customer FROM orders o JOIN payments p
                        ON p.tab_id=o.tab_id AND p.customer=o.customer
                    WHERE o.tab_id=? AND o.status<>'Cancelado' AND p.voided_at IS NULL
                    ORDER BY o.customer
                """, (record['id'],))]
            return records

    @app.route('/balcao/comandas/<int:tab_id>/<kind>', methods=['GET', 'POST'])
    @protected()
    def tab_document(tab_id, kind):
        if kind not in ('recibo', 'consumacao'):
            abort(404)
        with db() as connection:
            connection.execute('BEGIN')
            tab = connection.execute('SELECT * FROM tabs WHERE id=?', (tab_id,)).fetchone()
            if tab is None:
                abort(404)
            customer = request.args.get('cliente')
            args = (tab_id,)
            order_filter = ''
            payment_filter = ''
            if customer is not None:
                args += (customer,)
                order_filter = ' AND o.customer=?'
                payment_filter = ' AND customer=?'
            items = connection.execute(f"""
                SELECT i.product_name, i.customization, i.qty, i.unit_price, i.line_discount, o.customer
                FROM order_items i JOIN orders o ON o.id=i.order_id
                WHERE o.tab_id=? AND o.status<>'Cancelado' AND i.qty>0{order_filter} ORDER BY o.id, i.id
            """, args).fetchall()
            if customer is not None and not items:
                abort(404)
            payments = connection.execute(f"""
                SELECT method, SUM(amount) AS amount, MAX(created_at) AS last_payment
                FROM payments WHERE tab_id=? AND voided_at IS NULL{payment_filter} GROUP BY method ORDER BY MIN(id)
            """, args).fetchall()
            total = sum(i['qty'] * i['unit_price'] - i['line_discount'] for i in items)
            received = sum(p['amount'] for p in payments)
            if kind == 'recibo' and (received < total or received <= 0
                                     or (customer is None and not tab['paid'])):
                return 'Recibo disponível após a quitação do consumo.', 409
            document_date = max((p['last_payment'] for p in payments), default=tab['opened_at'])
        details = {key: request.form.get(key, default).strip()[:150]
                   for key, default in (
                       ('payer', items[0]['customer'] if items else ''),
                       ('payer_id', ''), ('issuer_id', ''),
                   )}
        try:
            thermal_pages=render_thermal_receipt(kind,tab,items,payments,total,received,details,customer,document_date,money,timestamp)
        except Exception:
            # Never include a receipt or customer data in logs.
            app.logger.warning('Impressão térmica indisponível; comprovante textual preservado.')
            thermal_pages=[]
        response = make_response(render_template('tab_document.html', kind=kind, tab=tab,
                                 items=items, payments=payments, total=total,
                                 received=received, details=details, customer=customer, document_date=document_date,
                                 thermal_pages=thermal_pages, plain_receipt=plain_receipt_text(kind,tab,items,payments,total,received,details,customer,document_date,money,timestamp)))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.route('/balcao/etiquetas', methods=['GET', 'POST'])
    @protected()
    def labels():
        data = None
        error = ''
        if request.method == 'POST':
            data = {key: request.form.get(key, '').strip()[:150]
                    for key in ('product', 'prepared', 'expires', 'batch', 'storage', 'copies')}
            try:
                prepared = date.fromisoformat(data['prepared'])
                expires = date.fromisoformat(data['expires'])
                copies = int(data['copies'])
                if not data['product'] or expires < prepared or not 1 <= copies <= 50:
                    raise ValueError
            except ValueError:
                error = 'Informe o produto, datas em ordem e uma quantidade de 1 a 50 etiquetas.'
            else:
                data.update(prepared_br=prepared.strftime('%d/%m/%Y'),
                            expires_br=expires.strftime('%d/%m/%Y'), count=copies)
        return render_template('labels.html', data=data, error=error), 400 if error else 200
