"""Optional isolated daily backup worker. Never blocks serving requests."""
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
from datetime import datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

LOG=logging.getLogger('atrio.backup')
SCRIPT=Path(__file__).with_name('backup_offsite.py').resolve()
PYTHON=Path('/opt/atrio-backup/bin/python')
LOCK='/tmp/atrio-offsite.lock'
ZONE=ZoneInfo('America/Maceio')
CHECK=15*60
_thread=None
_lock=threading.Lock()


def scheduled_day(now):
    return (now.date() if (now.hour,now.minute)>=(20,30) else now.date()-timedelta(days=1)).isoformat()


def loop(stop):
    import fcntl
    db=Path(os.environ['DATABASE_PATH']).resolve(strict=True)
    if db!=Path('/data/atrio.db') or os.environ.get('ATRIO_ONLINE')!='1':
        LOG.warning('Átrio Backup: ambiente de produção não confirmado; desativado.')
        return
    state=db.parent/'backups'/'offsite-status.json'
    secret=Path('/etc/secrets/atrio-offsite.json')
    if not secret.is_file():
        LOG.warning('Átrio Backup: configuração dedicada ainda não disponível.')
        return
    fd=os.open(LOCK,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        while not stop.is_set():
            day=scheduled_day(datetime.now(ZONE))
            try:
                old=json.loads(state.read_text())
            except (OSError,ValueError):
                old={}
            if old.get('schema')!='atrio-backup-v1' or old.get('environment')!='producao' or old.get('day')!=day:
                try:
                    # Parent also cleans the ephemeral staging area on child
                    # failure/timeout, so plaintext never accumulates.
                    with tempfile.TemporaryDirectory(prefix='atrio-backup-job-') as work:
                        result=subprocess.run([str(PYTHON if PYTHON.is_file() else Path(sys.executable)),str(SCRIPT),'backup',
                            '--config',str(secret),'--db',str(db),'--state',str(state),'--day',day,'--environment','producao'],
                            env={'PATH':os.defpath,'PYTHONUNBUFFERED':'1','PYTHONDONTWRITEBYTECODE':'1','TMPDIR':work},
                            stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=600,pass_fds=(fd,),check=False)
                    if result.returncode:
                        LOG.warning('Átrio Backup: cópia externa falhou; próxima tentativa agendada.')
                except Exception:
                    LOG.warning('Átrio Backup: executor indisponível; próxima tentativa agendada.')
            stop.wait(CHECK)
    finally:
        os.close(fd)


def start():
    global _thread
    if os.environ.get('ATRIO_OFFSITE_ENABLED')!='1':
        return
    with _lock:
        if _thread and _thread.is_alive():
            return
        _thread=threading.Thread(target=loop,args=(threading.Event(),),daemon=True,name='atrio-backup')
        _thread.start()
