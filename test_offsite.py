"""Tests only synthetic SQLite files and a fake private Drive."""
import copy
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,date,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from backup_offsite import encrypt, recover, sha256, run_backup, InvalidBackup, TAG
from backup_worker import scheduled_day, ZONE
from atrio2 import maintain_automatic_backup,offsite_local_limit,_backup_valid


class FakeDrive:
    def __init__(self, folder):
        self.folder=Path(folder)
        self.files={}
        self.downloaded=[]
        self.deleted=[]
        self.counter=0
        self.fail=False

    def list(self):return copy.deepcopy(list(self.files.values()))

    def upload(self,path,day,digest):
        self.counter+=1
        fid=str(self.counter)
        shutil.copyfile(path,self.folder/fid)
        f={'id':fid,'createdTime':f'{day}T20:40:00','appProperties':{'atrioBackup':TAG,'environment':'teste','day':day,'sha256':digest,'verified':'0'}}
        self.files[fid]=f
        return copy.deepcopy(f)

    def download(self,f,path):
        if self.fail:raise OSError('Drive unavailable')
        self.downloaded.append(f['id'])
        shutil.copyfile(self.folder/f['id'],path)

    def mark_verified(self,f):self.files[f['id']]['appProperties']['verified']='1'

    def delete(self,f):
        self.deleted.append(f['id'])
        self.files.pop(f['id'])
        (self.folder/f['id']).unlink()


class TestOffsite(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.db=self.root/'synthetic.db'
        self.state=self.root/'backups'/'offsite-status.json'
        self.state.parent.mkdir()
        with sqlite3.connect(self.db) as c:
            c.executescript('CREATE TABLE products(id INTEGER); CREATE TABLE tabs(id INTEGER); CREATE TABLE orders(id INTEGER); CREATE TABLE order_items(id INTEGER); CREATE TABLE payments(id INTEGER); INSERT INTO orders VALUES(42);')
        self.key=os.urandom(32)
        (self.root/'drive').mkdir()
        self.store=FakeDrive(self.root/'drive')

    def test_encrypt_restore_tamper_wrong_key_no_overwrite(self):
        encrypted=self.root/'backup.aes'
        restored=self.root/'restore.db'
        encrypt(self.db,encrypted,self.key)
        self.assertFalse(encrypted.read_bytes().startswith(b'SQLite format'))
        recover(encrypted,restored,self.key)
        with closing(sqlite3.connect(restored)) as c:
            self.assertEqual(c.execute('SELECT id FROM orders').fetchall(),[(42,)])
        with self.assertRaises(ValueError):
            recover(encrypted,restored,self.key)
        with self.assertRaises(InvalidBackup):
            recover(encrypted,self.root/'bad.db',os.urandom(32))
        self.assertFalse((self.root/'bad.db').exists())
        bad=bytearray(encrypted.read_bytes());bad[len(bad)//2]^=1;encrypted.write_bytes(bad)
        with self.assertRaises(InvalidBackup):
            recover(encrypted,self.root/'bad2.db',self.key)
        self.assertFalse((self.root/'bad2.db').exists())

    def test_daily_idempotency_and_successful_recovery(self):
        run_backup(self.db,self.state,self.store,self.key,'teste','2026-12-28')
        self.assertEqual(len(self.store.files),1)
        meta=json.loads(self.state.read_text())
        self.assertEqual(meta['day'],'2026-12-28')
        self.assertTrue(meta['weekly_verified_at'])
        self.assertEqual(meta['sha256'],sha256(self.store.folder/meta['file_id']))
        self.assertEqual(len(self.store.downloaded),2)
        run_backup(self.db,self.state,self.store,self.key,'teste','2026-12-28')
        self.assertEqual(len(self.store.files),1)

    def test_retention_only_after_verified_upload(self):
        start=date(2026,12,1)
        for n in range(15):
            run_backup(self.db,self.state,self.store,self.key,'teste',(start+timedelta(days=n)).isoformat())
        self.assertEqual(len(self.store.files),14)
        self.assertEqual(self.store.deleted,['1'])
        before=self.state.read_text()
        self.store.fail=True
        with self.assertRaises(OSError):
            run_backup(self.db,self.state,self.store,self.key,'teste','2026-12-16')
        self.assertEqual(self.state.read_text(),before)
        self.assertEqual(self.store.deleted,['1'])

    def test_weekly_download_older_copy(self):
        run_backup(self.db,self.state,self.store,self.key,'teste','2026-12-20')
        prev=json.loads(self.state.read_text())
        prev['weekly_verified_at']=(datetime.now(timezone.utc)-timedelta(days=8)).isoformat()
        self.state.write_text(json.dumps(prev))
        self.store.downloaded.clear()
        run_backup(self.db,self.state,self.store,self.key,'teste','2026-12-27')
        self.assertEqual(self.store.downloaded,['2','1'])

    def test_retain_two_only_if_production_remote_verified(self):
        with patch.dict(os.environ,{'ATRIO_OFFSITE_ENABLED':'1'}):
            self.assertEqual(offsite_local_limit(self.state.parent),24)
            stamp=datetime.now(timezone.utc)
            meta={'schema':TAG,'environment':'teste','verified_at':stamp.isoformat(),'file_id':'fake','sha256':'a'*64}
            self.state.write_text(json.dumps(meta))
            self.assertEqual(offsite_local_limit(self.state.parent),24)
            meta['environment']='producao';meta['verified_at']=(stamp-timedelta(hours=40)).isoformat()
            self.state.write_text(json.dumps(meta))
            self.assertEqual(offsite_local_limit(self.state.parent),24)
            meta['verified_at']=stamp.isoformat();self.state.write_text(json.dumps(meta))
            self.assertEqual(offsite_local_limit(self.state.parent),2)
            now=datetime(2026,12,28,20)
            for h in range(1,6):
                target=self.state.parent/('auto-'+(now-timedelta(hours=h)).strftime('%Y%m%d-%H')+'.db')
                shutil.copyfile(self.db,target)
            self.assertTrue(maintain_automatic_backup(lambda:sqlite3.connect(self.db),self.db,self.state.parent,clock=now))
            self.assertEqual(len([p for p in self.state.parent.glob('auto-*.db') if _backup_valid(p)]),2)

    def test_schedule_aracaju(self):
        self.assertEqual(scheduled_day(datetime(2026,12,28,20,29,tzinfo=ZONE)),'2026-12-27')
        self.assertEqual(scheduled_day(datetime(2026,12,28,20,30,tzinfo=ZONE)),'2026-12-28')


if __name__=='__main__':unittest.main()
