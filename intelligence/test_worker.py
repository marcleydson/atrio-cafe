import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import worker


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.db = root / "fixture.sqlite"
        self.operational = root / "operational.sqlite"
        self.db.touch()
        self.operational.touch()
        self.credentials = root / "configuration.json"
        self.credentials.write_text(json.dumps({"type": "external_account"}))
        self.env = {
            "ATRIO_INTELLIGENCE_ENABLED": "1",
            "ATRIO_INTELLIGENCE_ENVIRONMENT": "teste",
            "ATRIO_INTELLIGENCE_SHEET_ID": "fixture-sheet-123",
            "ATRIO_INTELLIGENCE_DB_PATH": str(self.db),
            "DATABASE_PATH": str(self.operational),
            "GOOGLE_APPLICATION_CREDENTIALS": str(self.credentials),
        }

    def test_disabled_without_flag(self):
        self.assertIsNone(worker.Config.from_env({}))
        with patch.dict(os.environ, {}, clear=True), patch.object(worker.threading, "Thread") as thread:
            self.assertFalse(worker.start())
            thread.assert_not_called()

    def test_reject_incomplete_or_invalid_environment(self):
        for key in self.env:
            if key == "ATRIO_INTELLIGENCE_ENABLED":
                continue
            with self.subTest(key=key), self.assertRaises((KeyError, ValueError)):
                worker.Config.from_env({k: v for k, v in self.env.items() if k != key})

    def test_test_cannot_read_operational_database(self):
        alias = self.db.with_name("alias.sqlite")
        os.link(self.operational, alias)
        for db in (self.operational, alias):
            with self.subTest(db=db), self.assertRaises(ValueError):
                worker.Config.from_env(dict(self.env, ATRIO_INTELLIGENCE_DB_PATH=str(db)))

    def test_production_requires_operational_database(self):
        env = dict(self.env, ATRIO_INTELLIGENCE_ENVIRONMENT="producao")
        with self.assertRaises(ValueError):
            worker.Config.from_env(env)
        env["ATRIO_INTELLIGENCE_DB_PATH"] = str(self.operational)
        self.assertEqual(worker.Config.from_env(env).db, self.operational)

    def test_reject_personal_adc(self):
        self.credentials.write_text(json.dumps({"type": "authorized_user"}))
        with self.assertRaises(ValueError):
            worker.Config.from_env(self.env)

    def test_child_leaks_no_app_credentials_and_has_timeout(self):
        config = worker.Config.from_env(self.env)
        with patch.dict(os.environ, {"PAGBANK_TOKEN": "fake", "ADMIN_PASSWORD": "fake"}), \
                patch.object(worker.subprocess, "run", return_value=Mock(returncode=0)) as run:
            self.assertTrue(worker.run_once(config, 7))
        args, kwargs = run.call_args
        self.assertIn("--publish", args[0])
        self.assertNotIn("PAGBANK_TOKEN", kwargs["env"])
        self.assertNotIn("ADMIN_PASSWORD", kwargs["env"])
        self.assertEqual(kwargs["timeout"], 120)
        self.assertEqual(kwargs["pass_fds"], (7,))
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

    def test_failed_job_and_timeout_are_nonfatal(self):
        config = worker.Config.from_env(self.env)
        for result in [Mock(returncode=1), subprocess.TimeoutExpired("fixture", 120), OSError()]:
            kwargs = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with patch.object(worker.subprocess, "run", **kwargs):
                self.assertFalse(worker.run_once(config, 7))

    @unittest.skipUnless(os.name == "posix", "Trava do Render requer Linux/POSIX")
    def test_interval_and_single_executor(self):
        import fcntl
        config = worker.Config.from_env(self.env)
        stop = Mock()
        stop.wait.side_effect = [False, True]
        stop.is_set.return_value = False
        lock = str(self.db.with_name("worker.lock"))
        with patch.object(worker, "LOCK_PATH", lock), patch.object(worker, "run_once") as run, \
                patch.object(worker.time, "monotonic", side_effect=[100, 105]):
            worker.loop(config, stop)
            run.assert_called_once()
            self.assertEqual([c.args[0] for c in stop.wait.call_args_list], [60, 1795])
            with open(lock, "r+") as owner:
                fcntl.flock(owner.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                worker.loop(config, Mock())
                run.assert_called_once()

    def test_start_is_nonblocking_and_idempotent(self):
        with patch.dict(os.environ, self.env, clear=True), patch.object(worker, "_thread", None), \
                patch.object(worker.threading, "Thread") as thread:
            thread.return_value.is_alive.return_value = True
            self.assertTrue(worker.start())
            self.assertFalse(worker.start())
            thread.return_value.start.assert_called_once()
            self.assertTrue(thread.call_args.kwargs["daemon"])


if __name__ == "__main__":
    unittest.main()
