"""Optional Render worker: isolated subprocess, single instance, fail closed."""
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

INTERVAL_SECONDS = 30 * 60
STARTUP_SECONDS = 60
JOB_TIMEOUT_SECONDS = 120
LOCK_PATH = "/tmp/atrio-intelligence-worker.lock"
SCRIPT = Path(__file__).with_name("atrio_intelligence.py").resolve()
RENDER_PYTHON = Path("/opt/atrio-intelligence/bin/python")
LOG = logging.getLogger("atrio.intelligence")
_start_lock = threading.Lock()
_thread = None


@dataclass(frozen=True)
class Config:
    db: Path
    environment: str
    sheet_id: str
    credentials: Path

    @classmethod
    def from_env(cls, env):
        if env.get("ATRIO_INTELLIGENCE_ENABLED") != "1":
            return None
        environment = env.get("ATRIO_INTELLIGENCE_ENVIRONMENT")
        sheet = env.get("ATRIO_INTELLIGENCE_SHEET_ID", "")
        if environment not in {"teste", "producao"}:
            raise ValueError("Ambiente obrigatório")
        if not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", sheet):
            raise ValueError("Destino obrigatório")
        db = Path(env["ATRIO_INTELLIGENCE_DB_PATH"]).resolve(strict=True)
        operational = Path(env["DATABASE_PATH"]).resolve(strict=True)
        if not db.is_file() or not operational.is_file():
            raise ValueError("Banco obrigatório")
        # A test must use a different physical file, including symlinks/hardlinks.
        same = db.samefile(operational)
        if same != (environment == "producao"):
            raise ValueError("Origem incompatível com ambiente")
        credentials = Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).resolve(strict=True)
        # Never deploy personal ADC from a desktop login. Require a dedicated
        # service identity or federated configuration explicitly mounted.
        with credentials.open(encoding="utf-8") as file:
            if json.load(file).get("type") not in {"service_account", "external_account"}:
                raise ValueError("Identidade de serviço obrigatória")
        return cls(db, environment, sheet, credentials)

    def child_env(self):
        # No inherited app secrets (PagBank, passwords, Flask session, etc.).
        return {
            "PATH": os.defpath,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            "GOOGLE_APPLICATION_CREDENTIALS": str(self.credentials),
            "ATRIO_INTELLIGENCE_ENABLED": "1",
            "ATRIO_INTELLIGENCE_SHEET_ID": self.sheet_id,
        }


def run_once(config, lock_fd):
    python = str(RENDER_PYTHON) if RENDER_PYTHON.is_file() else sys.executable
    cmd = [python, str(SCRIPT), "--db", str(config.db),
           "--environment", config.environment, "--days", "90", "--publish"]
    try:
        result = subprocess.run(
            cmd, env=config.child_env(), cwd=SCRIPT.parent,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=JOB_TIMEOUT_SECONDS,
            pass_fds=(lock_fd,), check=False,
        )
        if result.returncode == 0:
            LOG.warning("Átrio Intelligence: sincronização concluída.")
        else:
            LOG.warning("Átrio Intelligence: falha; verificar atualização da planilha.")
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        LOG.warning("Átrio Intelligence: tempo limite; verificar atualização da planilha.")
    except Exception:
        LOG.warning("Átrio Intelligence: executor indisponível.")
    return False


def loop(config, stop):
    # Render runs Linux. Kernel releases this lock even after process failure.
    # Child inherits the lock fd, preventing overlap if the parent exits early.
    import fcntl
    fd = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.warning("Átrio Intelligence: já existe um executor; ignorando.")
            return
        if stop.wait(STARTUP_SECONDS):
            return
        while not stop.is_set():
            started = time.monotonic()
            run_once(config, fd)
            if stop.wait(max(0, INTERVAL_SECONDS - (time.monotonic() - started))):
                return
    finally:
        os.close(fd)


def _background(stop):
    try:
        config = Config.from_env(os.environ)
        if config is not None:
            loop(config, stop)
    except Exception:
        LOG.warning("Átrio Intelligence: configuração inválida ou executor indisponível; desativado.")


def start():
    """Return immediately; the web server never awaits credentials, DB or network."""
    global _thread
    if os.environ.get("ATRIO_INTELLIGENCE_ENABLED") != "1":
        return False
    with _start_lock:
        if _thread is not None and _thread.is_alive():
            return False
        _thread = threading.Thread(
            target=_background, args=(threading.Event(),),
            daemon=True, name="atrio-intelligence",
        )
        _thread.start()
        return True
