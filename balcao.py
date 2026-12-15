"""Cardápio público e documentos de balcão."""
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from flask import abort, make_response, render_template, request, send_file


def money(cents):
    return 'R$ ' + f'{cents / 100:,.2f}'.translate(str.maketrans(',.', '.,'))


def timestamp(value):
    return datetime.fromisoformat(value).strftime('%d/%m/%Y às %H:%M')


def register_documents(app, db, protected, catalog, tab_total, paid):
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
            archive.writestr('index.html', public_menu())
            for filename in ('logo.jpg', 'style.css'):
                archive.write(assets / filename, 'static/' + filename)
        output.seek(0)
        return send_file(output, mimetype='application/zip', as_attachment=True,
                         download_name='Cardapio-Publico-Atrio.zip', max_age=0)

    @app.get('/api/admin/comandas/encerradas')
    @protected()
    def closed_tabs():
        with db() as connection:
            return [dict(row) for row in connection.execute("""
                SELECT t.id, t.table_no, t.closed_at,
                    (SELECT customer FROM orders WHERE tab_id=t.id
                     AND status<>'Cancelado' ORDER BY id LIMIT 1) AS customer
                FROM tabs t WHERE t.paid=1 AND t.closed_at IS NOT NULL
                ORDER BY t.closed_at DESC, t.id DESC LIMIT 100
            """)]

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
            total = tab_total(connection, tab_id)
            received = paid(connection, tab_id)
            if kind == 'recibo' and (not tab['closed_at'] or not tab['paid']
                                     or received < total or received <= 0):
                return 'Recibo disponível após a quitação da comanda.', 409
            items = connection.execute("""
                SELECT i.product_name, i.customization, i.qty, i.unit_price, o.customer
                FROM order_items i JOIN orders o ON o.id=i.order_id
                WHERE o.tab_id=? AND o.status<>'Cancelado' ORDER BY o.id, i.id
            """, (tab_id,)).fetchall()
            payments = connection.execute("""
                SELECT method, SUM(amount) AS amount FROM payments
                WHERE tab_id=? GROUP BY method ORDER BY MIN(id)
            """, (tab_id,)).fetchall()
        details = {key: request.form.get(key, default).strip()[:150]
                   for key, default in (
                       ('payer', items[0]['customer'] if items else ''),
                       ('payer_id', ''), ('issuer_id', ''),
                   )}
        response = make_response(render_template('tab_document.html', kind=kind, tab=tab,
                                 items=items, payments=payments, total=total,
                                 received=received, details=details))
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
