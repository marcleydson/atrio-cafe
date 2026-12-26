"""Offline homologation: only fictional data, no Google credentials or app import."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import worker
from test_atrio_intelligence import Fixture


def check():
    fixture = Fixture()
    try:
        fixture.setUp()
        before = hashlib.sha256(fixture.db.read_bytes()).hexdigest()
        fixture.test_exact_daily_sales_and_payment_totals()
        fixture.test_readonly_and_no_personal_data()
        fixture.test_publisher_dest_marker_and_environment()
        result = subprocess.run(
            [sys.executable, str(worker.SCRIPT), "--db", str(fixture.db),
             "--environment", "teste", "--days", "90"],
            env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True, timeout=20, check=True,
        )
        if b"nenhum dado enviado" not in result.stdout:
            raise RuntimeError("Dry run not confirmed")
        if hashlib.sha256(fixture.db.read_bytes()).hexdigest() != before:
            raise RuntimeError("Fictional database changed")

        # Run an actual subprocess through the worker, with fake credentials and
        # a fake export entrypoint; no network calls or real credentials.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            operational = root / "fictional-other.db"
            operational.touch()
            creds = root / "fake.json"
            creds.write_text(json.dumps({"type": "external_account"}))
            script = root / "fake_export.py"
            script.write_text(
                'import os, sys\n'
                'assert "--publish" in sys.argv\n'
                'assert os.environ["ATRIO_INTELLIGENCE_ENABLED"] == "1"\n'
                'assert "PAGBANK_TOKEN" not in os.environ\n'
                'assert "ADMIN_PASSWORD" not in os.environ\n'
            )
            config = worker.Config.from_env({
                "ATRIO_INTELLIGENCE_ENABLED": "1",
                "ATRIO_INTELLIGENCE_ENVIRONMENT": "teste",
                "ATRIO_INTELLIGENCE_SHEET_ID": "fictional-sheet-123",
                "ATRIO_INTELLIGENCE_DB_PATH": str(fixture.db),
                "DATABASE_PATH": str(operational),
                "GOOGLE_APPLICATION_CREDENTIALS": str(creds),
            })
            with (root / "lock").open("w") as lock, \
                    patch.object(worker, "SCRIPT", script), \
                    patch.dict(os.environ, {"PAGBANK_TOKEN": "FAKE", "ADMIN_PASSWORD": "FAKE"}):
                if not worker.run_once(config, lock.fileno()):
                    raise RuntimeError("Subprocess isolation failed")
                script.write_text("raise SystemExit(1)\n")
                if worker.run_once(config, lock.fileno()):
                    raise RuntimeError("Failure not detected")
        print("HOMOLOGACAO OFFLINE OK: dados ficticios; nenhuma chamada Google/PagBank.", flush=True)
    finally:
        fixture.doCleanups()


def check_google():
    """Optional remote test: only a dedicated TEST sheet and fictional fixture."""
    if os.environ.get("ATRIO_INTELLIGENCE_HOMOLOGAR_GOOGLE") != "1":
        return
    sheet = os.environ.get("ATRIO_INTELLIGENCE_TEST_SHEET_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", sheet):
        raise RuntimeError("Planilha TESTE obrigatória")
    stage = "arquivo de credenciais"
    try:
        credentials = Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]).resolve(strict=True)
        stage = "formato da credencial"
        with credentials.open(encoding="utf-8") as f:
            if json.load(f).get("type") not in {"service_account", "external_account"}:
                raise ValueError("Identidade de serviço obrigatória")
        stage = "API Google"
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("verificar_google_sheets.py")),
             "--sheet-id", sheet],
            env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1",
                 "GOOGLE_APPLICATION_CREDENTIALS": str(credentials)},
            capture_output=True, timeout=120, check=False,
        )
        if result.returncode != 0 or b"SUCESSO: dados ficticios enviados" not in result.stdout:
            # Report only a strictly validated HTTP status and error category.
            diagnostic = re.search(rb"FALHA: ([A-Za-z]{1,60}) HTTP (\d{3}|n/a)", result.stdout)
            kind = diagnostic.group(1).decode() if diagnostic else "SubprocessError"
            status = diagnostic.group(2).decode() if diagnostic else "n/a"
            print(f"HOMOLOGACAO GOOGLE FALHOU: API Google; {kind}; HTTP {status}.", flush=True)
            return False
    except (FileNotFoundError, KeyError, PermissionError):
        print(f"HOMOLOGACAO GOOGLE FALHOU: {stage} indisponível.", flush=True)
        return False
    except (ValueError, AttributeError):
        print(f"HOMOLOGACAO GOOGLE FALHOU: {stage} inválido.", flush=True)
        return False
    except subprocess.TimeoutExpired:
        print("HOMOLOGACAO GOOGLE FALHOU: tempo limite.", flush=True)
        return False
    except Exception:
        print(f"HOMOLOGACAO GOOGLE FALHOU: {stage}; erro genérico.", flush=True)
        return False
    print("HOMOLOGACAO GOOGLE OK: dados ficticios enviados e conferidos.", flush=True)
    return True


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"OK - homologacao offline\n" if self.path == "/healthz" else b"Not found\n"
        self.send_response(200 if self.path == "/healthz" else 404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    check()
    if not args.check_only:
        check_google()
        ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8080"))), Health).serve_forever()
