"""Encrypted, application-consistent SQLite backup to a private Google Drive folder.

The worker uses a dedicated drive.file OAuth credential. No live DB or secret is
ever uploaded unencrypted, printed, included in Git, or used as a restore target.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import zlib
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b'ATRIO-BACKUP-V1\x00'
BLOCK = 1024 * 1024
SCOPE = 'https://www.googleapis.com/auth/drive.file'
TAG = 'atrio-backup-v1'
FILE_RE = re.compile(r'atrio-([0-9]{4}-[0-9]{2}-[0-9]{2})\.db\.gz\.aes')
HEX = re.compile(r'[a-f0-9]{64}')
REQUIRED = {'products', 'orders', 'order_items', 'tabs', 'payments'}


class InvalidBackup(ValueError):
    pass


def verify_sqlite(path):
    path = Path(path).resolve(strict=True)
    if path.stat().st_size < 100:
        raise InvalidBackup('Banco vazio')
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as c:
            if c.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise InvalidBackup('Falha de integridade')
            if not REQUIRED <= {row[0] for row in c.execute('SELECT name FROM sqlite_master WHERE type="table"')}:
                raise InvalidBackup('Estrutura de banco inesperada')
    except sqlite3.Error as exc:
        raise InvalidBackup('Banco inválido') from exc


def snapshot(source, dest):
    source, dest = Path(source).resolve(strict=True), Path(dest)
    if dest.exists():
        raise ValueError('Destino já existe')
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True, timeout=20)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
    verify_sqlite(dest)


def encrypt(source, dest, key):
    if len(key) != 32:
        raise ValueError('Chave de recuperação inválida')
    nonce = os.urandom(12)
    header = MAGIC + nonce
    enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(header)
    compressor = zlib.compressobj(level=6, wbits=31)
    with Path(source).open('rb') as inp, Path(dest).open('xb') as out:
        out.write(header)
        while chunk := inp.read(BLOCK):
            out.write(enc.update(compressor.compress(chunk)))
        out.write(enc.update(compressor.flush()))
        out.write(enc.finalize())
        out.write(enc.tag)
        out.flush()
        os.fsync(out.fileno())


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as file:
        while chunk := file.read(BLOCK):
            digest.update(chunk)
    return digest.hexdigest()


def recover(encrypted, dest, key):
    """Authenticate first, then decompress into a new path and validate SQLite.
    No existing file is overwritten; unauthenticated bytes never become a DB.
    """
    encrypted, dest = Path(encrypted), Path(dest)
    if dest.exists() or dest.is_symlink():
        raise ValueError('Recuperação exige um arquivo novo')
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.atrio-restore-') as folder:
        compressed = Path(folder)/'authenticated.gz'
        db = Path(folder)/'verified.db'
        try:
            with encrypted.open('rb') as inp, compressed.open('xb') as out:
                header = inp.read(len(MAGIC)+12)
                if len(header) != len(MAGIC)+12 or not header.startswith(MAGIC):
                    raise InvalidBackup('Formato inválido')
                inp.seek(0, os.SEEK_END)
                ciphertext_length = inp.tell()-len(header)-16
                if ciphertext_length <= 0:
                    raise InvalidBackup('Backup incompleto')
                inp.seek(-16, os.SEEK_END)
                tag = inp.read(16)
                inp.seek(len(header))
                dec = Cipher(algorithms.AES(key), modes.GCM(header[-12:], tag)).decryptor()
                dec.authenticate_additional_data(header)
                remaining = ciphertext_length
                while remaining:
                    chunk = inp.read(min(BLOCK, remaining))
                    if not chunk:
                        raise InvalidBackup('Backup truncado')
                    remaining -= len(chunk)
                    out.write(dec.update(chunk))
                out.write(dec.finalize())
            # gzip decompression happens only after GCM authentication passes.
            import gzip
            with gzip.open(compressed,'rb') as inp, db.open('xb') as out:
                while chunk := inp.read(BLOCK):
                    out.write(chunk)
            verify_sqlite(db)
            if dest.exists() or dest.is_symlink():
                raise ValueError('Destino já existe')
            # Link rather than replace: atomic publication without overwriting.
            os.link(db, dest)
        except (InvalidTag, EOFError, zlib.error) as exc:
            raise InvalidBackup('Arquivo ou chave inválida') from exc


def load_config(path, environment):
    with Path(path).open(encoding='utf-8') as file:
        data = json.load(file)
    if data.get('environment') != environment or environment not in {'teste','producao'}:
        raise ValueError('Ambiente de backup incompatível')
    credentials = data.get('credentials', {})
    if credentials.get('type') != 'authorized_user' or credentials.get('scopes') != [SCOPE]:
        raise ValueError('Use credencial OAuth dedicada com drive.file')
    key = base64.b64decode(data['recovery_key'],validate=True)
    if len(key) != 32:
        raise ValueError('Chave de recuperação inválida')
    folder = data.get('folder_id','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{10,128}',folder):
        raise ValueError('Pasta privada obrigatória')
    return credentials, folder, key


class DriveStore:
    def __init__(self, credentials, folder, environment):
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        self.api = build('drive','v3',credentials=Credentials.from_authorized_user_info(credentials,scopes=[SCOPE]),cache_discovery=False)
        self.folder = folder
        self.environment = environment
        meta = self.api.files().get(fileId=folder,fields='id,mimeType,trashed,ownedByMe,appProperties,permissions(role,type)',supportsAllDrives=False).execute(num_retries=1)
        if (meta.get('mimeType')!='application/vnd.google-apps.folder' or meta.get('trashed') or not meta.get('ownedByMe')
                or meta.get('appProperties',{}).get('atrioBackup')!=TAG
                or meta.get('appProperties',{}).get('environment')!=environment
                or any(p.get('type')!='user' or p.get('role')!='owner' for p in meta.get('permissions',[]))
                or not meta.get('permissions')):
            raise ValueError('Pasta não é exclusiva, privada e pertencente à conta autorizada')

    def list(self):
        q = f"'{self.folder}' in parents and trashed=false and appProperties has {{key='atrioBackup' and value='{TAG}'}}"
        files, token = [], None
        while True:
            result = self.api.files().list(q=q,fields='nextPageToken,files(id,name,createdTime,size,appProperties,ownedByMe,parents)',pageSize=100,pageToken=token).execute(num_retries=1)
            files.extend(result.get('files',[]))
            token = result.get('nextPageToken')
            if not token:
                break
        return [f for f in files if self.matches(f)]

    def matches(self,f):
        props=f.get('appProperties',{})
        match=FILE_RE.fullmatch(f.get('name',''))
        return bool(match and f.get('ownedByMe') and f.get('parents')==[self.folder] and
                    props.get('atrioBackup')==TAG and props.get('environment')==self.environment and
                    props.get('day')==match[1] and HEX.fullmatch(props.get('sha256','')))

    def upload(self,path,day,digest):
        from googleapiclient.http import MediaFileUpload
        body={'name':f'atrio-{day}.db.gz.aes','parents':[self.folder],'appProperties':{
            'atrioBackup':TAG,'environment':self.environment,'day':day,'sha256':digest,'verified':'0'}}
        media=MediaFileUpload(str(path),mimetype='application/octet-stream',resumable=True,chunksize=4*BLOCK)
        result=self.api.files().create(body=body,media_body=media,fields='id,name,createdTime,size,appProperties,ownedByMe,parents').execute(num_retries=2)
        if not self.matches(result):
            raise ValueError('Arquivo criado fora do escopo esperado')
        return result

    def download(self,f,path):
        from googleapiclient.http import MediaIoBaseDownload
        if not self.matches(f):
            raise ValueError('Arquivo fora do escopo')
        request=self.api.files().get_media(fileId=f['id'])
        with Path(path).open('xb') as out:
            dl=MediaIoBaseDownload(out,request,chunksize=4*BLOCK)
            done=False
            while not done:
                _,done=dl.next_chunk(num_retries=2)

    def mark_verified(self,f):
        if not self.matches(f):
            raise ValueError('Arquivo fora do escopo')
        props=dict(f['appProperties'],verified='1')
        self.api.files().update(fileId=f['id'],body={'appProperties':props}).execute(num_retries=1)

    def delete(self,f):
        # Refresh exact metadata just before deletion; a moved/unrelated file is never deleted.
        if not self.matches(f):
            raise ValueError('Arquivo fora do escopo')
        current=self.api.files().get(fileId=f['id'],fields='id,name,createdTime,size,appProperties,ownedByMe,parents,trashed').execute(num_retries=1)
        if not self.matches(current) or current.get('trashed'):
            raise ValueError('Arquivo movido ou alterado; retenção interrompida')
        self.api.files().delete(fileId=f['id']).execute(num_retries=1)


def read_state(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return {}


def save_state(path, data):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,prefix='.offsite-',delete=False,encoding='utf-8') as file:
        tmp=Path(file.name)
        json.dump(data,file)
        file.flush()
        os.fsync(file.fileno())
    try:
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def verify_remote(store,f,key,tmp):
    with tempfile.TemporaryDirectory(dir=tmp,prefix='download-') as folder:
        encrypted=Path(folder)/'download.aes'
        restored=Path(folder)/'restored.db'
        store.download(f,encrypted)
        if sha256(encrypted)!=f['appProperties']['sha256']:
            raise InvalidBackup('Hash remoto não confere')
        recover(encrypted,restored,key)
    store.mark_verified(f)


def retention(store, files, current, keep=14):
    # Keep the newest 14 verified daily recovery points, and never delete
    # within that set unless the duplicate is a verified copy of today's file.
    verified=[f for f in files if f.get('appProperties',{}).get('verified')=='1']
    days=sorted({f['appProperties']['day'] for f in verified},reverse=True)
    if current['appProperties']['day'] not in days:
        raise ValueError('Backup atual não confirmado no Drive')
    keep_days=set(days[:keep])
    for f in verified:
        if f['appProperties']['day'] not in keep_days:
            store.delete(f)


def run_backup(source,state_path,store,key,environment,day):
    """Daily idempotent backup. Current local retention changes only if this succeeds."""
    date.fromisoformat(day)
    old=read_state(state_path)
    with tempfile.TemporaryDirectory(prefix='atrio-offsite-') as tmp:
        tmp=Path(tmp)
        files=store.list()
        candidates=sorted((f for f in files if f['appProperties']['day']==day),key=lambda f:f.get('createdTime',''),reverse=True)
        chosen=None
        for f in candidates:
            try:
                verify_remote(store,f,key,tmp)
                chosen=f
                break
            except InvalidBackup:
                continue
        if chosen is None:
            plain=tmp/'snapshot.db'
            encrypted=tmp/'snapshot.aes'
            snapshot(source,plain)
            encrypt(plain,encrypted,key)
            chosen=store.upload(encrypted,day,sha256(encrypted))
            verify_remote(store,chosen,key,tmp)
        # Weekly independent download and restore of an older verified point.
        now=datetime.now(timezone.utc)
        previous=old.get('weekly_verified_at')
        try:
            weekly_due=not previous or now-datetime.fromisoformat(previous)>timedelta(days=7)
        except (ValueError,TypeError):
            weekly_due=True
        if weekly_due:
            older=sorted((f for f in store.list() if f['id']!=chosen['id'] and f['appProperties'].get('verified')=='1'),
                         key=lambda f:f['appProperties']['day'],reverse=True)
            verify_remote(store,older[min(6,len(older)-1)] if older else chosen,key,tmp)
            previous=now.isoformat()
            print('Átrio Backup: restauração semanal verificada.',flush=True)
        retention(store,store.list(),chosen)
        save_state(state_path,{'schema':TAG,'environment':environment,'day':day,'verified_at':now.isoformat(),
                              'weekly_verified_at':previous,'sha256':chosen['appProperties']['sha256'],
                              'file_id':chosen['id']})
    print('Átrio Backup: cópia externa criptografada, baixada e restaurada com sucesso.',flush=True)


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='command',required=True)
    daily=sub.add_parser('backup')
    daily.add_argument('--config',required=True,type=Path)
    daily.add_argument('--db',required=True,type=Path)
    daily.add_argument('--state',required=True,type=Path)
    daily.add_argument('--day',required=True)
    daily.add_argument('--environment',required=True,choices=['teste','producao'])
    restore=sub.add_parser('restore')
    restore.add_argument('--file',required=True,type=Path)
    restore.add_argument('--key-file',required=True,type=Path)
    restore.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    if args.command=='restore':
        key=base64.b64decode(args.key_file.read_text().strip(),validate=True)
        recover(args.file,args.output,key)
        print('Restauração verificada em arquivo novo.')
        return
    source=args.db.resolve(strict=True)
    prod=Path('/data/atrio.db')
    is_prod=prod.exists() and source.samefile(prod)
    if is_prod!=(args.environment=='producao'):
        raise ValueError('Banco e ambiente incompatíveis')
    if is_prod and args.state.resolve()!=source.parent/'backups'/'offsite-status.json':
        raise ValueError('Destino de controle inesperado')
    credentials,folder,key=load_config(args.config,args.environment)
    run_backup(source,args.state,DriveStore(credentials,folder,args.environment),key,args.environment,args.day)


if __name__=='__main__':
    try:
        main()
    except Exception:
        # Never leak OAuth values, request headers, filename contents or sales rows.
        print('Átrio Backup: falha na cópia externa ou verificação; retenção local protegida.',flush=True)
        raise SystemExit(1)
