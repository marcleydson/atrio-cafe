"""Independent, read-only business snapshot. Never import the operational Flask app."""
import argparse
import json
import os
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Maceio")
SCHEMA = "atrio-intelligence-v1"
MAX_DAYS = 90
MAX_ROWS = 25000
PAY_METHODS = {"Pix", "Dinheiro", "Crédito", "Débito", "Não informado"}
HEADERS = {
    "Controle": ["campo", "valor"],
    "Diario": ["data", "vendas_centavos", "recebimentos_centavos", "pedidos_validos",
               "pedidos_cancelados", "comandas_encerradas", "total_comandas_encerradas_centavos",
               "ticket_medio_comanda_centavos", "custo_conhecido_centavos", "unidades_sem_custo",
               "margem_bruta_estimada_centavos"],
    "Produtos": ["data", "produto", "unidades", "vendas_centavos", "custo_conhecido_centavos",
                 "unidades_sem_custo", "margem_bruta_estimada_centavos"],
    "Pagamentos": ["data", "metodo", "recebimentos_centavos"],
    "Estoque": ["produto", "disponivel", "estoque_unidades", "estado"],
    "Horarios": ["data", "hora_local", "pedidos_validos", "vendas_centavos"],
}


def connect_readonly(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Banco inválido")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=250")
        # Bound read transactions so an overloaded database fails closed.
        deadline = time.monotonic() + 3
        conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        conn.execute("BEGIN")
        return conn
    except Exception:
        conn.close()
        raise


def local_stamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timestamp operacional sem fuso; revisar origem antes de publicar")
    return parsed.astimezone(TZ)


def cents(n):
    if not isinstance(n, int) or n < 0:
        raise ValueError("Valor monetário inválido; revisar origem")
    return n


def round_average(total, count):
    return (total * 2 + count) // (2 * count) if count else None


def snapshot(path, *, days=90, now=None, environment="teste"):
    if not 1 <= days <= MAX_DAYS or environment not in {"teste", "producao"}:
        raise ValueError("Configuração inválida")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Data de referência sem fuso")
    today = now.astimezone(TZ).date()
    start = today - timedelta(days=days - 1)
    end = today + timedelta(days=1)
    # The actual system records ISO timestamps with explicit offsets. Validate the
    # timestamp format and use SQLite's UTC normalization for indexed period filtering.
    time_filter = "datetime({}) >= datetime(?) AND datetime({}) < datetime(?)"
    params = (start.isoformat() + "T00:00:00-03:00", end.isoformat() + "T00:00:00-03:00")
    daily = {start + timedelta(days=i): [0] * 8 for i in range(days)}
    products = defaultdict(lambda: [0, 0, 0, 0])
    methods = defaultdict(int)
    hours = defaultdict(lambda: [0, 0])
    stock = []

    with closing(connect_readonly(path)) as c:
        # Support older read-only snapshots awaiting the operational migration.
        discount = "i.line_discount" if "line_discount" in {row[1] for row in c.execute("PRAGMA table_info(order_items)")} else "0"
        active_payment = "voided_at IS NULL AND " if "voided_at" in {row[1] for row in c.execute("PRAGMA table_info(payments)")} else ""
        # Separate order, item and ledger queries; joining payments to items multiplies
        # receipts when there are split or partial payments.
        for stamp, status, total in c.execute(
            f"SELECT o.created_at,o.status,COALESCE(SUM(i.qty*i.unit_price-{discount}),0) "
            "FROM orders o LEFT JOIN order_items i ON i.order_id=o.id WHERE " +
            time_filter.format("o.created_at", "o.created_at") + " GROUP BY o.id", params
        ):
            stamp = local_stamp(stamp)
            d = daily[stamp.date()]
            if status == "Cancelado":
                d[3] += 1
            else:
                d[2] += 1
                hours[(stamp.date(), stamp.hour)][0] += 1
                hours[(stamp.date(), stamp.hour)][1] += cents(total)
        for stamp, name, qty, price, cost, reduction in c.execute(
            f"SELECT o.created_at,i.product_name,i.qty,i.unit_price,i.unit_cost,{discount} "
            "FROM order_items i JOIN orders o ON o.id=i.order_id "
            "WHERE o.status<>'Cancelado' AND i.qty<>0 AND " + time_filter.format("o.created_at", "o.created_at"), params
        ):
            day = local_stamp(stamp).date()
            if not isinstance(qty, int) or qty <= 0:
                raise ValueError("Quantidade de venda inválida")
            revenue = cents(price) * qty - cents(reduction)
            if revenue < 0:
                raise ValueError("Abatimento excede valor do item")
            known_cost = cents(cost) * qty if cost is not None else 0
            unknown = qty if cost is None or cost == 0 else 0
            d = daily[day]
            d[0] += revenue
            d[6] += known_cost
            d[7] += unknown
            p = products[(day, name)]
            p[0] += qty
            p[1] += revenue
            p[2] += known_cost
            p[3] += unknown
        for stamp, method, amount in c.execute(
            "SELECT created_at,method,amount FROM payments WHERE " + active_payment +
            time_filter.format("created_at", "created_at"), params
        ):
            day = local_stamp(stamp).date()
            # Unknown method names are not exported as free text.
            method = method if method in PAY_METHODS else "Outro / revisar"
            daily[day][1] += cents(amount)
            methods[(day, method)] += amount
        for stamp, total in c.execute(
            "SELECT t.closed_at,COALESCE(SUM(CASE WHEN o.status<>'Cancelado' "
            f"THEN i.qty*i.unit_price-{discount} ELSE 0 END),0) FROM tabs t "
            "LEFT JOIN orders o ON o.tab_id=t.id LEFT JOIN order_items i ON i.order_id=o.id "
            "WHERE t.paid=1 AND " + time_filter.format("t.closed_at", "t.closed_at") +
            " GROUP BY t.id", params
        ):
            d = daily[local_stamp(stamp).date()]
            d[4] += 1
            d[5] += cents(total)
        for name, available, units in c.execute(
            "SELECT name,available,stock FROM products ORDER BY name,id"
        ):
            state = "Nao controlado" if units is None else "Esgotado" if units == 0 else "Revisar" if units < 0 else "Controlado"
            stock.append([name, bool(available), units, state])
        # Malformed or timezone-less timestamps cannot silently vanish from reports.
        for table, field, extra in [
            ("orders", "created_at", ""), ("payments", "created_at", ""),
            ("tabs", "closed_at", " AND paid=1"),
        ]:
            invalid = c.execute(
                f"SELECT 1 FROM {table} WHERE ({field} IS NULL OR "
                f"datetime({field}) IS NULL OR NOT (substr({field},-1)='Z' OR "
                f"substr({field},-6,1) IN ('+','-'))){extra} LIMIT 1"
            ).fetchone()
            if invalid:
                raise ValueError("Timestamp operacional ausente ou inválido; revisar origem")

    tables = {name: [header] for name, header in HEADERS.items()}
    tables["Controle"] += [
        ["schema", SCHEMA], ["ambiente", environment], ["status", "OK"],
        ["atualizado_em", now.astimezone(TZ).isoformat(timespec="seconds")],
        ["periodo_inicio", start.isoformat()], ["periodo_fim", today.isoformat()],
        ["fuso", str(TZ)], ["moeda", "BRL (centavos inteiros)"],
        ["criterio_vendas", "Data do pedido; nao cancelado; inclui comandas abertas e abatimentos"],
        ["criterio_recebimentos", "Data do lancamento em payments; inclui parciais e exclui lancamentos anulados"],
        ["criterio_ticket", "Valor das comandas quitadas e encerradas / numero de comandas"],
        ["criterio_margem", "Receita menos custo historico registrado; vazio se custo ausente ou zero"],
        ["limites", "Sem taxas bancarias, despesas operacionais, estornos ou lucro liquido verificados"],
    ]
    for day, d in sorted(daily.items()):
        tables["Diario"].append([day.isoformat(), *d[:6], round_average(d[5], d[4]), d[6], d[7],
                                 d[0] - d[6] if not d[7] else None])
    for (day, name), p in sorted(products.items()):
        tables["Produtos"].append([day.isoformat(), name, *p, p[1] - p[2] if not p[3] else None])
    tables["Pagamentos"] += [[day.isoformat(), method, value] for (day, method), value in sorted(methods.items())]
    tables["Estoque"] += stock
    tables["Horarios"] += [[day.isoformat(), hour, *v] for (day, hour), v in sorted(hours.items())]
    if any(len(rows) > MAX_ROWS for rows in tables.values()):
        raise ValueError("Limite de linhas excedido; reduza o periodo sem truncar dados")
    return tables


def cell(value):
    # UpdateCells stringValue is literal even for labels starting with '='.
    if value is None:
        return {}
    if isinstance(value, bool):
        return {"userEnteredValue": {"boolValue": value}}
    if isinstance(value, (int, float)):
        return {"userEnteredValue": {"numberValue": value}}
    return {"userEnteredValue": {"stringValue": str(value)}}


def batch_requests(metadata, tables):
    """Atomic replacement of ONLY dedicated tabs; no append duplicates or stale rows."""
    by_name = {s["properties"]["title"]: s["properties"] for s in metadata["sheets"]}
    if set(by_name) != set(HEADERS):
        raise ValueError("Destino não corresponde às seis abas exclusivas do Átrio Intelligence")
    requests = []
    for name, rows in tables.items():
        p = by_name[name]
        sheet_id = p["sheetId"]
        grid = p["gridProperties"]
        row_count, col_count = max(grid["rowCount"], len(rows)), max(grid["columnCount"], len(HEADERS[name]))
        if row_count != grid["rowCount"] or col_count != grid["columnCount"]:
            requests.append({"updateSheetProperties": {"properties": {"sheetId": sheet_id,
                "gridProperties": {"rowCount": row_count, "columnCount": col_count}},
                "fields": "gridProperties.rowCount,gridProperties.columnCount"}})
        requests.append({"updateCells": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": row_count,
                      "startColumnIndex": 0, "endColumnIndex": len(HEADERS[name])},
            "rows": [{"values": [cell(v) for v in row]} for row in rows],
            "fields": "userEnteredValue"}})
    return requests


def publish(tables, spreadsheet_id, session):
    """Authenticated Google Sheets API. Caller owns the private dedicated workbook."""
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", spreadsheet_id):
        raise ValueError("ID de planilha inválido")
    url = "https://sheets.googleapis.com/v4/spreadsheets/" + spreadsheet_id
    def check(response):
        response.raise_for_status()
        return response.json()
    marker = check(session.get(url + "/values/Controle!A1:B3", timeout=20))
    expected = [["campo", "valor"], ["schema", SCHEMA], ["ambiente", tables["Controle"][2][1]]]
    if marker.get("values") != expected:
        raise ValueError("Marcador ou ambiente do destino incorreto; sincronização bloqueada")
    meta = check(session.get(url, params={"fields": "sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)))"}, timeout=20))
    requests = batch_requests(meta, tables)
    check(session.post(url + ":batchUpdate", json={"requests": requests}, timeout=60))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=os.environ.get("DATABASE_PATH"))
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--environment", choices=["teste", "producao"], default="teste")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if not args.db:
        parser.error("Informe --db ou DATABASE_PATH")
    if args.publish and os.environ.get("ATRIO_INTELLIGENCE_ENABLED") != "1":
        parser.error("Publicação desabilitada")
    tables = snapshot(args.db, days=args.days, environment=args.environment)
    if args.publish:
        from google.auth import default
        from google.auth.transport.requests import AuthorizedSession
        creds, _ = default(scopes=["https://www.googleapis.com/auth/spreadsheets"])
        try:
            publish(tables, os.environ["ATRIO_INTELLIGENCE_SHEET_ID"], AuthorizedSession(creds))
        except Exception:
            # Do not print HTTP errors, credentials, data or destination IDs in logs.
            raise SystemExit("Sincronização falhou; último snapshot permanece como referência")
        print("Snapshot sincronizado.")
    else:
        print("Snapshot validado localmente; nenhum dado enviado.")


if __name__ == "__main__":
    main()
