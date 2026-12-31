"""Atomic administrator-only corrections; no refunds or new receipts."""
import hashlib
import json

from flask import jsonify


def register_adjustments(app, db, protected, now, audit, payload, integer, error, tab_total, paid):
    def snapshot(c, tid):
        tab = c.execute(
            'SELECT id,table_no,studio_location,opened_at,closed_at,paid,payment,team_mode FROM tabs WHERE id=?',
            (tid,),
        ).fetchone()
        if not tab:
            return None
        items = [dict(i) for i in c.execute("""
            SELECT i.id,i.order_id,i.product_name,i.qty,i.unit_price,i.line_discount,
                   i.stock_used,i.customization,i.product_id,
                   COALESCE(i.prep_status,o.status) status,o.customer,o.revision,
                   p.stock AS current_stock
              FROM order_items i JOIN orders o ON o.id=i.order_id
              LEFT JOIN products p ON p.id=i.product_id
             WHERE o.tab_id=? AND o.status<>'Cancelado' AND i.qty>0
             ORDER BY o.id,i.id
        """, (tid,))]
        payments = [dict(p) for p in c.execute("""
            SELECT id,customer,method,amount,created_at,voided_at,void_reason
              FROM payments WHERE tab_id=? ORDER BY id
        """, (tid,))]
        result = dict(tab=dict(tab), items=items, payments=payments,
                      total=tab_total(c,tid), received=paid(c,tid))
        # Stock changes unrelated to this tab needn't invalidate an adjustment:
        # an actual stock change is checked under the same transaction as the write.
        stable = dict(result, items=[{k:v for k,v in i.items() if k!='current_stock'} for i in items])
        result['fingerprint'] = hashlib.sha256(json.dumps(stable, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return result

    @app.get('/api/admin/tabs/<int:tid>/adjust')
    @protected()
    def adjustment_details(tid):
        with db() as c:
            c.execute('BEGIN')
            data = snapshot(c,tid)
            if data is None:
                return error('Comanda não encontrada.',404)
            return jsonify(data)

    @app.post('/api/admin/tabs/<int:tid>/adjust')
    @protected()
    def adjust(tid):
        d = payload()
        reason = d.get('reason')
        edits, voids = d.get('items',[]), d.get('voids',[])
        if not isinstance(reason,str) or not 3<=len(reason.strip())<=300:
            return error('Informe uma justificativa entre 3 e 300 caracteres.')
        reason=reason.strip()
        if not isinstance(edits,list) or not isinstance(voids,list) or len(edits)>200 or len(voids)>200:
            return error('Confira as correções.')
        if not edits and not voids:
            return error('Nenhuma correção selecionada.')
        # An explicit assertion distinguishes an erroneous entry from a real refund.
        if voids and d.get('confirm_unreceived') is not True:
            return error('Confirme que o recebimento selecionado nunca ocorreu. Esta função não realiza estornos bancários.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            old=snapshot(c,tid)
            if old is None:
                return error('Comanda não encontrada.',404)
            if d.get('fingerprint')!=old['fingerprint']:
                return error('A comanda mudou. Abra a correção novamente.',409)
            closed=old['tab']['closed_at'] is not None
            if closed and (not old['tab']['paid'] or old['total']!=old['received']):
                return error('Comanda encerrada inconsistente. Solicite revisão administrativa.',409)
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pb_test'").fetchone():
                if c.execute('SELECT 1 FROM pb_test WHERE tid=?',(tid,)).fetchone():
                    return error('Esta comanda tem pagamento integrado; revise pelo adquirente antes de corrigir.',409)
            by_id={i['id']:i for i in old['items']}
            pay_by_id={p['id']:p for p in old['payments'] if not p['voided_at']}
            changes={}
            for e in edits:
                if not isinstance(e,dict):
                    raise ValueError('Correção de item inválida.')
                iid=integer(e.get('id'),1)
                i=by_id.get(iid)
                if i is None or iid in changes:
                    raise ValueError('Item não pertence à comanda ou está repetido.')
                qty=integer(e.get('qty'),0,i['qty'])
                discount=integer(e.get('discount'),0,qty*i['unit_price'])
                if (qty,discount)==(i['qty'],i['line_discount']):
                    raise ValueError('Item sem alteração.')
                disposition=e.get('stock')
                if qty<i['qty'] and i['stock_used']:
                    if disposition not in ('return','keep'):
                        raise ValueError('Informe se as unidades retiradas devem voltar ao estoque.')
                    if disposition=='return' and i['current_stock'] is None:
                        raise ValueError('O estoque do produto não está mais controlado.')
                elif disposition not in (None,'keep'):
                    raise ValueError('Não há unidades a repor.')
                changes[iid]=(qty,discount,disposition)
            void_ids=set()
            for vid in voids:
                vid=integer(vid,1)
                if vid not in pay_by_id or vid in void_ids:
                    raise ValueError('Recebimento não pertence à comanda, já foi anulado ou está repetido.')
                if pay_by_id[vid]['amount']<=0 or not pay_by_id[vid]['customer']:
                    raise ValueError('Recebimento antigo sem identificação. Solicite revisão administrativa.')
                void_ids.add(vid)
            # Reconcile each person, and the table, before changing a single row.
            # A legacy payment without a named customer makes allocations ambiguous.
            if any(not p['customer'] for p in pay_by_id.values()):
                return error('Há recebimento sem cliente identificado; solicite revisão administrativa.',409)
            totals={}
            for i in old['items']:
                qty,discount,_=changes.get(i['id'],(i['qty'],i['line_discount'],None))
                totals[i['customer']]=totals.get(i['customer'],0)+qty*i['unit_price']-discount
            receipts={}
            for p in pay_by_id.values():
                if p['id'] not in void_ids:
                    receipts[p['customer']]=receipts.get(p['customer'],0)+p['amount']
            if any(v>totals.get(name,0) for name,v in receipts.items()):
                return error('A correção deixaria um cliente com valor recebido superior ao consumo. Confira os itens e os lançamentos.',409)
            new_total,new_received=sum(totals.values()),sum(receipts.values())
            if new_received>new_total or (closed and new_received!=new_total):
                return error('Comanda encerrada deve continuar quitada com os recebimentos reais.',409)
            stamp=now()
            history=[]
            touched=set()
            for iid,(qty,discount,disposition) in changes.items():
                item=by_id[iid]
                returned=item['qty']-qty if disposition=='return' else 0
                if returned:
                    cur=c.execute('UPDATE products SET stock=stock+? WHERE id=? AND stock IS NOT NULL',(returned,item['product_id']))
                    if cur.rowcount!=1:
                        raise ValueError('Estoque mudou. Confira novamente.')
                c.execute('UPDATE order_items SET qty=?,line_discount=? WHERE id=?',(qty,discount,iid))
                touched.add(item['order_id'])
                history.append(dict(item=item['id'],pedido=item['order_id'],produto=item['product_name'],
                                    cliente=item['customer'],unitario=item['unit_price'],
                                    antes=dict(qtd=item['qty'],abatimento=item['line_discount']),
                                    depois=dict(qtd=qty,abatimento=discount),
                                    estoque=disposition,unidades_repostas=returned))
            for oid in touched:
                status=c.execute('SELECT status FROM orders WHERE id=?',(oid,)).fetchone()[0]
                statuses={r[0] or status for r in c.execute('SELECT prep_status FROM order_items WHERE order_id=? AND qty>0',(oid,))}
                if not statuses:
                    c.execute("UPDATE orders SET status='Cancelado',cancel_reason=?,revision=revision+1 WHERE id=?",(reason,oid))
                else:
                    if statuses=={'Entregue'}: status='Entregue'
                    elif statuses<={'Pronto','Entregue'}: status='Pronto'
                    elif status!='Novo': status='Em preparo'
                    c.execute('UPDATE orders SET status=?,revision=revision+1 WHERE id=?',(status,oid))
            for vid in sorted(void_ids):
                c.execute('UPDATE payments SET voided_at=?,void_reason=? WHERE id=?',(stamp,reason,vid))
            if closed:
                methods=sorted({p['method'] for pid,p in pay_by_id.items() if pid not in void_ids})
                c.execute('UPDATE tabs SET payment=? WHERE id=?',('Misto' if len(methods)>1 else methods[0] if methods else '',tid))
            if tab_total(c,tid)!=new_total or paid(c,tid)!=new_received:
                raise ValueError('Conciliação da correção não correspondeu à previsão.')
            audit(c,'correção de comanda',dict(comanda=tid,encerrada=closed,motivo=reason,
                  antes=dict(consumo=old['total'],recebido=old['received']),
                  depois=dict(consumo=new_total,recebido=new_received),
                  itens=history,recebimentos_anulados=[pay_by_id[vid] for vid in sorted(void_ids)]))
        return jsonify(ok=True,total=new_total,received=new_received,balance=new_total-new_received)
