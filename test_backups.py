"""Automatic backup retention and restore tests. Only temporary synthetic DBs."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from atrio2 import maintain_automatic_backup, _backup_valid, _MIB

NOW = datetime(2026, 12, 28, 20)


class Backups(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = self.root / 'test.db'
        self.dir = self.root / 'backups'
        self.dir.mkdir()
        with closing(self.db()) as c:
            c.executescript('CREATE TABLE products(id INTEGER); CREATE TABLE tabs(id INTEGER); '
                            'CREATE TABLE orders(id INTEGER); INSERT INTO orders VALUES(123);')
            c.commit()
        self.manual = self.dir / 'antes-v2-retain.db'
        self.manual.write_bytes(b'manual snapshot is outside retention')

    def db(self):
        return sqlite3.connect(self.db_path)

    def path(self, when):
        return self.dir / ('auto-'+when.strftime('%Y%m%d-%H')+'.db')

    def seed(self, hours):
        for h in range(1, hours+1):
            with closing(self.db()) as src, closing(sqlite3.connect(self.path(NOW-timedelta(hours=h)))) as dst:
                src.backup(dst)

    def run_backup(self, db=None):
        return maintain_automatic_backup(db or self.db, self.db_path, self.dir, clock=NOW)

    def valid(self):
        return [p for p in self.dir.glob('auto-*.db') if _backup_valid(p)]

    def test_retention_restore_and_idempotence(self):
        self.seed(32)
        self.assertTrue(self.run_backup())
        self.assertEqual(len(self.valid()), 24)
        self.assertTrue(self.manual.exists())
        newest = self.path(NOW)
        with closing(sqlite3.connect(newest)) as src, closing(sqlite3.connect(':memory:')) as dst:
            src.backup(dst)
            self.assertEqual(dst.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            self.assertEqual(dst.execute('SELECT id FROM orders').fetchall(), [(123,)])
        before = newest.stat().st_mtime_ns
        self.assertFalse(self.run_backup())
        self.assertEqual(newest.stat().st_mtime_ns, before)

    def test_retries_incomplete_same_hour_and_stale_partial(self):
        self.seed(3)
        invalid = self.path(NOW)
        invalid.touch()
        journal = Path(str(invalid)+'-journal')
        journal.write_bytes(b'failed attempt')
        partial = Path(str(invalid)+'.partial')
        partial.write_bytes(b'interrupted attempt')
        self.assertTrue(self.run_backup())
        self.assertTrue(_backup_valid(invalid))
        self.assertFalse(journal.exists())
        self.assertFalse(partial.exists())

    def test_prunes_before_attempt_at_capacity(self):
        self.seed(7)
        capacity = 100*_MIB
        # Simulate a full disk: retaining two copies frees enough virtual space.
        def usage(_):
            count = len(list(self.dir.glob('auto-*.db')))
            return SimpleNamespace(total=capacity, free=max(0, capacity-count*12*_MIB))
        with patch('atrio2.shutil.disk_usage', side_effect=usage):
            self.assertTrue(self.run_backup())
        self.assertTrue(_backup_valid(self.path(NOW)))
        self.assertLess(len(self.valid()), 8)
        self.assertTrue(self.manual.exists())

    def test_preserves_two_when_space_cannot_be_recovered(self):
        self.seed(5)
        with patch('atrio2.shutil.disk_usage', return_value=SimpleNamespace(total=100*_MIB, free=0)):
            with self.assertRaises(OSError):
                self.run_backup()
        self.assertEqual(len(self.valid()), 2)
        self.assertTrue(self.manual.exists())
        self.assertFalse(self.path(NOW).exists())

    def test_failed_write_leaves_no_completed_or_partial_file(self):
        self.seed(3)
        class Failing:
            def backup(self, dst):
                dst.execute('CREATE TABLE incomplete(id INTEGER)')
                dst.commit()
                raise sqlite3.OperationalError('database or disk is full')
            def close(self):
                pass
        with self.assertRaises(sqlite3.OperationalError):
            self.run_backup(db=Failing)
        self.assertFalse(self.path(NOW).exists())
        self.assertFalse(Path(str(self.path(NOW))+'.partial').exists())
        self.assertEqual(len(self.valid()), 3)
        self.assertTrue(self.run_backup())

    def test_does_not_touch_unrelated_auto_prefix(self):
        self.seed(2)
        unrelated = self.dir / 'auto-manual.db'
        unrelated.write_bytes(b'retain')
        self.assertTrue(self.run_backup())
        self.assertEqual(unrelated.read_bytes(), b'retain')


if __name__ == '__main__':
    unittest.main()
