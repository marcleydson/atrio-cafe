"""Offline homologation: only fictional data, no Google credentials or app import."""
import argparse
import hashlib
import json
import os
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
        ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8080"))), Health).serve_forever()
