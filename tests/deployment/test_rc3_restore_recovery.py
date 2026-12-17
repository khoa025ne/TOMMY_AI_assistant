"""Regression tests execute restore.sh's real Python payload, no Docker or provider needed."""
import hashlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class RestoreRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.b = Path(self.tmp.name) / "backup"
        self.t = Path(self.tmp.name) / "target"
        self.b.mkdir()
        self.t.mkdir()
        self.names = ["tommy.db", "xah-live-budget.db", "actor-quota.db", "live-history.db"]
        for directory, marker, spend in [(self.t, 1, 123), (self.b, 2, 123)]:
            with sqlite3.connect(directory / "tommy.db") as db:
                db.execute("CREATE TABLE alembic_version(version_num TEXT)")
                db.execute("INSERT INTO alembic_version VALUES ('0002_integration')")
                db.execute("CREATE TABLE probe(value INTEGER)")
                db.execute("INSERT INTO probe VALUES (?)", (marker,))
            with sqlite3.connect(directory / "xah-live-budget.db") as db:
                db.execute("CREATE TABLE xah_live_spend(vnd INTEGER)")
                if spend:
                    db.execute("INSERT INTO xah_live_spend VALUES (?)", (spend,))
            for name in self.names[2:]:
                with sqlite3.connect(directory / name) as db:
                    db.execute("CREATE TABLE probe(value INTEGER)")
                    db.execute("INSERT INTO probe VALUES (123)")
        self.manifest()

    def manifest(self):
        (self.b / "manifest.json").write_text(json.dumps({
            "format_version": 2, "complete": True, "alembic_version": "0002_integration",
            "databases": [{"file": n, "bytes": (self.b / n).stat().st_size,
                           "sha256": hashlib.sha256((self.b / n).read_bytes()).hexdigest()}
                          for n in self.names], "extra_files": [],
        }))

    def run_restore(self, fault="", recover=False):
        code = re.search(r"<<'PY'\n(.*?)\nPY", (ROOT / "scripts/deploy/restore.sh").read_text(), re.S)[1]
        code = code.replace('pathlib.Path("/backup")', f"Path({str(self.b)!r})").replace(
            'pathlib.Path("/target")', f"Path({str(self.t)!r})").replace("10001, 10001", f"{os.getuid()}, {os.getgid()}")
        code = "from pathlib import Path\n" + code
        if fault:
            # Exit at the second live-file replacement, not while preparing the journal.
            code = code.replace("import os\n", "import os\n_real_replace = os.replace\ndef _fail(src, dst):\n"
                f"    if Path(dst) == Path({str(self.t / self.names[1])!r}):\n"
                + ("        os._exit(97)\n" if fault == "crash" else "        raise OSError('injected I/O failure')\n")
                + "    return _real_replace(src, dst)\nos.replace = _fail\n", 1)
        return subprocess.run([sys.executable, "-c", code], env={**os.environ,
            "ALLOW_OVERWRITE": "1", "EXPECTED_ALEMBIC": "0002_integration", "RECOVER_ONLY": "1" if recover else "0"},
            capture_output=True, text=True, check=False)

    def values(self):
        with sqlite3.connect(self.t / self.names[0]) as db:
            marker = db.execute("SELECT value FROM probe").fetchone()[0]
        with sqlite3.connect(self.t / self.names[1]) as db:
            spend = db.execute("SELECT COALESCE(SUM(vnd),0) FROM xah_live_spend").fetchone()[0]
        return marker, spend

    def test_older_ledger_rejected(self):
        with sqlite3.connect(self.b / self.names[1]) as db:
            db.execute("DELETE FROM xah_live_spend")
        self.manifest()
        result = self.run_restore()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.values(), (1, 123))

    def test_interrupted_swap_recovers(self):
        result = self.run_restore("crash")
        self.assertEqual(result.returncode, 97)
        self.assertTrue((self.t / ".tommy-restore-journal").is_dir())
        result = self.run_restore(recover=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(), (1, 123))
        self.assertFalse((self.t / ".tommy-restore-journal").exists())

    def test_io_failure_retains_recovery(self):
        result = self.run_restore("io")
        self.assertNotEqual(result.returncode, 0)
        result = self.run_restore(recover=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(), (1, 123))

    def test_success_with_equal_ledger(self):
        result = self.run_restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(), (2, 123))

    def test_required_runtime_database_missing(self):
        self.names.remove("actor-quota.db")
        self.manifest()
        result = self.run_restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("required runtime database", result.stderr)
        self.assertEqual(self.values(), (1, 123))

    def test_active_server_storage_lock_blocks_restore(self):
        with (self.t / ".tommy-storage.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            self.assertNotEqual(self.run_restore().returncode, 0)
            self.assertEqual(self.values(), (1, 123))

    def test_server_guard_blocks_interrupted_restore(self):
        self.assertEqual(self.run_restore("crash").returncode, 97)
        spec = importlib.util.spec_from_file_location("storage_guard", ROOT / "src/tommy/storage_guard.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with self.assertRaises(RuntimeError):
            with module.server_storage_guard(self.t):
                self.fail("unsafe startup")
        self.assertEqual(self.run_restore(recover=True).returncode, 0)
        with module.server_storage_guard(self.t):
            self.assertEqual(self.values(), (1, 123))

    def test_schema_must_originate_in_tommy(self):
        with sqlite3.connect(self.b / self.names[0]) as db:
            db.execute("UPDATE alembic_version SET version_num='wrong'")
        with sqlite3.connect(self.b / self.names[1]) as db:
            db.execute("CREATE TABLE alembic_version(version_num TEXT)")
            db.execute("INSERT INTO alembic_version VALUES ('0002_integration')")
        self.manifest()
        result = self.run_restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.values(), (1, 123))


if __name__ == "__main__":
    unittest.main()
