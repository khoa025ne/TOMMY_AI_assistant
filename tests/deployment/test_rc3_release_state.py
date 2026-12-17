"""Local regression for release-state policy; Docker transport is tested separately by CI."""
import importlib.util
import json
import tempfile
from types import SimpleNamespace
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/deploy/release_control.py"


class PolicyRegression(unittest.TestCase):
    def setUp(self):
        self.a = "sha256:" + "a" * 64
        self.b = "sha256:" + "b" * 64
        self.c = "sha256:" + "c" * 64
        self.good = "registry/tommy@" + self.a
        self.prior = "registry/tommy@" + self.b
        self.bad = "registry/tommy@" + self.c
        self.state = {"deployment_status": "ACTIVE", "current_image": self.good,
                      "current_image_id": self.a, "current_schema_revision": "0002",
                      "previous_image": self.prior, "previous_image_id": self.b,
                      "previous_schema_revision": "0002"}
        self.probe = {"schema": "0002", "ledger": "hash"}
        # A baseline with no safe state policy must fail these regressions.
        spec = importlib.util.spec_from_file_location("release_control", SCRIPT)
        self.mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.mod
        spec.loader.exec_module(self.mod)

    def test_mismatch_fails_closed(self):
        with self.assertRaises(RuntimeError):
            self.mod.check_active(self.state, self.good, self.c, self.good, self.a, self.probe)

    def test_auto_rollback_keeps_only_known_good(self):
        out = self.mod.rollback_record(self.state, self.bad)
        self.assertEqual(out["previous_image"], self.prior)
        self.assertEqual(out["current_image"], self.good)
        self.assertEqual(out["failed_candidate"], self.bad)
        self.assertEqual(out["deployment_status"], "ROLLED_BACK")

    def test_migration_blocks_rollback(self):
        with self.assertRaises(RuntimeError):
            self.mod.require_unchanged(self.probe, {"schema": "0003", "ledger": "hash"})

    def test_ledger_change_blocks_rollback(self):
        with self.assertRaises(RuntimeError):
            self.mod.require_unchanged(self.probe, {"schema": "0002", "ledger": "changed"})

    def test_pending_requires_recovery(self):
        with self.assertRaises(RuntimeError):
            self.mod.check_active(dict(self.state, deployment_status="PENDING_UPDATE"),
                self.good, self.a, self.good, self.a, self.probe)


class FakeDocker:
    """Behavioral fake, never touches Docker or network."""
    def __init__(self, test, *, migration=False):
        self.t = test
        self.live = test.good
        self.running = True
        self.current_probe = dict(test.probe)
        self.migration = migration
        self.starts = []

    def container(self, ref, stopped=False):
        if not self.running and not stopped:
            raise RuntimeError("not running")
        return self.live.split("@")[1]

    def probe(self):
        return dict(self.current_probe)

    def image(self, ref):
        return ref.split("@")[1], "0002"

    def compose(self, ref, *args):
        pass

    def stop(self, ref):
        self.running = False

    def backup(self):
        return "/test/backup", "0002"

    def start_verify(self, ref, image_id, before):
        self.starts.append(ref)
        self.live = ref
        self.running = True
        if ref == self.t.bad:
            if self.migration:
                self.current_probe["schema"] = "0003"
            raise RuntimeError("candidate failure")
        self.t.mod.require_unchanged(before, self.probe())


class ControllerRegression(unittest.TestCase):
    def setUp(self):
        PolicyRegression.setUp(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "active-release.json"
        self.path.write_text(json.dumps(self.state))

    def args(self, **kwargs):
        return SimpleNamespace(**dict({"operation": "update", "recover": False, "target_image": self.bad,
            "expected_active": self.good, "backup_dir": "backup", "dry_run": False, "auto_rollback": True,
            "known_good_image": None, "force_schema_mismatch": False, "expected_alembic_version": None}, **kwargs))

    def test_actual_transition_failure_and_default_rollback(self):
        d = FakeDocker(self)
        with self.assertRaises(RuntimeError):
            self.mod.execute(self.args(), d, self.path)
        state = json.loads(self.path.read_text())
        self.assertEqual(state["deployment_status"], "ROLLED_BACK")
        self.assertEqual(state["previous_image"], self.prior)
        self.assertEqual(state["failed_candidate"], self.bad)
        self.assertEqual(d.live, self.good)
        self.mod.execute(self.args(operation="rollback"), d, self.path)
        self.assertEqual(d.live, self.prior)
        self.assertNotEqual(d.live, self.bad)

    def test_failure_after_migration_stops_without_downgrade(self):
        d = FakeDocker(self, migration=True)
        with self.assertRaises(RuntimeError):
            self.mod.execute(self.args(), d, self.path)
        self.assertFalse(d.running)
        self.assertEqual(d.starts, [self.bad])
        self.assertEqual(json.loads(self.path.read_text())["deployment_status"], "ROLLBACK_FAILED")

    def test_interrupted_pending_recovery(self):
        d = FakeDocker(self)
        pending = dict(self.state, deployment_status="PENDING_UPDATE", pending_update=self.bad,
                       pre_operation=self.state, pre_probe=self.probe)
        self.path.write_text(json.dumps(pending))
        d.live = self.bad
        self.mod.execute(self.args(operation="rollback", recover=True), d, self.path)
        self.assertEqual(d.live, self.good)
        self.assertEqual(json.loads(self.path.read_text())["deployment_status"], "ROLLED_BACK")


if __name__ == "__main__":
    unittest.main()
