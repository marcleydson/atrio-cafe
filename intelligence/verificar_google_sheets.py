"""Explicit end-to-end test with fictional SQLite records and a private TEST sheet."""
import argparse
from datetime import datetime
from atrio_intelligence import TZ, SCHEMA, publish
from test_atrio_intelligence import Fixture
from google.auth import default
from google.auth.transport.requests import AuthorizedSession

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheet-id", required=True)
    args = parser.parse_args()
    fixture = Fixture()
    try:
        fixture.setUp()
        tables = fixture.tables
        tables["Controle"][3][1] = "DEMONSTRACAO - dados ficticios"
        stamp = datetime.now(TZ).isoformat(timespec="seconds")
        tables["Controle"][4][1] = stamp
        creds, _ = default(scopes=["https://www.googleapis.com/auth/spreadsheets"])
        with AuthorizedSession(creds) as session:
            publish(tables, args.sheet_id, session)
            url = "https://sheets.googleapis.com/v4/spreadsheets/" + args.sheet_id
            response = session.get(url + "/values/Controle!A1:B5", timeout=20)
            response.raise_for_status()
            if response.json().get("values") != tables["Controle"][:5]:
                raise ValueError("Controle não confirmado na leitura")
            response = session.get(url + "/values/Diario!A1:K3", params={"valueRenderOption":"UNFORMATTED_VALUE"}, timeout=20)
            response.raise_for_status()
            rows = response.json()["values"]
            def trim(row):
                row = list(row)
                while row and row[-1] in (None, ""):
                    row.pop()
                return row
            if [trim(row) for row in rows] != [trim(row) for row in tables["Diario"]]:
                raise ValueError("Indicadores não correspondem ao teste")
        print("SUCESSO: dados ficticios enviados e conferidos na planilha TESTE.")
    except Exception as exc:
        # The response body or credentials are never printed.
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        print("FALHA:", type(exc).__name__, "HTTP", status or "n/a")
        raise SystemExit(1) from None
    finally:
        fixture.doCleanups()

if __name__ == "__main__":
    main()
