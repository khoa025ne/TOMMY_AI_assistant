"""Fail-closed, same-schema release controller. Run only during maintenance."""
import argparse
from contextlib import contextmanager
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
HELPER = "python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
REF = re.compile(r"^[^\s]+@sha256:[a-f0-9]{64}$")
ID = re.compile(r"^sha256:[a-f0-9]{64}$")
STABLE = {"ACTIVE", "ROLLED_BACK"}

PROBE = r"""
import hashlib, json, pathlib, sqlite3
root = pathlib.Path("/data")
if (root/".tommy-restore-journal").exists() or any(root.glob(".restore_staging_*")):
    raise RuntimeError("unresolved restore")
schema = None
ledger = {}
for name in ("tommy.db", "xah-live-budget.db", "model-budget.db", "actor-quota.db"):
    p = root/name
    if not p.is_file():
        if name in ("tommy.db", "xah-live-budget.db"):
            raise RuntimeError("required database missing")
        ledger[name] = None
        continue
    if p.is_symlink():
        raise RuntimeError("unsafe database path")
    db = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10)
    try:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RuntimeError("database integrity failure")
        if name == "tommy.db":
            versions = db.execute("SELECT version_num FROM alembic_version").fetchall()
            if len(versions) != 1 or not versions[0][0]:
                raise RuntimeError("ambiguous schema")
            schema = versions[0][0]
        else:
            digest = hashlib.sha256()
            for line in db.iterdump():
                digest.update(line.encode()+b"\n")
            ledger[name] = digest.hexdigest()
    finally:
        db.close()
print(json.dumps({"schema":schema,"ledger":ledger}, sort_keys=True))
"""


def require_unchanged(before, after):
    if before != after:
        raise RuntimeError("schema or budget/quota changed; manual recovery required")


def check_active(state, expected, running_id, ref, resolved_id, probe):
    if state.get("deployment_status") not in STABLE:
        raise RuntimeError("interrupted/failed operation; explicit --recover required")
    if (not REF.fullmatch(ref) or not ID.fullmatch(running_id)
            or running_id != resolved_id or state.get("current_image_id") != running_id
            or state.get("current_image") != ref
            or expected not in (ref, running_id)
            or state.get("current_schema_revision") != probe["schema"]):
        raise RuntimeError("active release identity/schema mismatch")


def rollback_record(previous, failed):
    result = dict(previous, deployment_status="ROLLED_BACK", rollback_status="SUCCESS",
                  smoke_result="PASS_AFTER_ROLLBACK", pending_update=None, failed_candidate=failed)
    # Old states may already contain a failed previous_image. Retain only a
    # verified previous image+ID pair, never the newly failed candidate.
    if result.get("previous_image") == failed or not ID.fullmatch(result.get("previous_image_id") or ""):
        for key in ("previous_image", "previous_image_id", "previous_schema_revision"):
            result[key] = None
    for key in ("pre_operation", "pre_probe"):
        result.pop(key, None)
    return result


def write_state(path, state):
    data = dict(state, timestamp_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Docker:
    def __init__(self, args):
        self.a = args
        self.prefix = ["docker", "compose", "-p", args.project, "--env-file", args.env_file,
                       "-f", args.compose_file]

    def run(self, cmd, *, env=None, stdin=None):
        return subprocess.run(cmd, env=env, input=stdin, text=True, check=True,
                              stdout=subprocess.PIPE).stdout.strip()

    def compose(self, ref, *args):
        return self.run(self.prefix + list(args), env={**os.environ, self.a.image_var: ref})

    def container(self, ref, *, stopped=False):
        ids = self.compose(ref, "ps", *(["-a"] if stopped else []), "-q", "tommy-api").splitlines()
        if len(ids) != 1:
            raise RuntimeError("expected exactly one service container")
        obj = json.loads(self.run(["docker", "inspect", ids[0]]))[0]
        if not stopped and not obj["State"]["Running"]:
            raise RuntimeError("container is not running")
        mounts = [m["Name"] for m in obj["Mounts"] if m["Destination"] == "/data" and m["Type"] == "volume"]
        if len(mounts) != 1 or (self.a.volume and self.a.volume != mounts[0]):
            raise RuntimeError("persistent volume mismatch")
        self.a.volume = mounts[0]
        image_id = obj["Image"]
        if not ID.fullmatch(image_id):
            raise RuntimeError("invalid running ImageID")
        return image_id

    def image(self, ref):
        if not REF.fullmatch(ref):
            raise RuntimeError("immutable image digest required")
        image = json.loads(self.run(["docker", "image", "inspect", ref]))[0]
        if ref not in (image.get("RepoDigests") or []) or not ID.fullmatch(image["Id"]):
            raise RuntimeError("image digest identity not verified")
        return image["Id"], (image["Config"].get("Labels") or {}).get("org.opencontainers.image.tommy.schema")

    def bootstrap_ref(self, running_id, expected, target):
        if expected not in (running_id, target):
            raise RuntimeError("no active state: only same-image bootstrap permitted")
        if self.image(target)[0] != running_id:
            raise RuntimeError("bootstrap must reference currently running image")
        return target

    def probe(self):
        if not self.a.volume:
            raise RuntimeError("no volume binding")
        return json.loads(self.run(["docker", "run", "--rm", "-i", "--network", "none",
            "-v", f"{self.a.volume}:/data:rw", HELPER, "python", "-"], stdin=PROBE))

    def stop(self, ref):
        self.compose(ref, "stop", "tommy-api")
        # Verify that no other running container still has this volume mounted.
        if self.run(["docker", "ps", "--filter", f"volume={self.a.volume}", "-q"]):
            raise RuntimeError("volume is still mounted by active container")

    def backup(self):
        output = self.run(["bash", str(ROOT / "backup.sh"), "--project", self.a.project,
            "--volume", self.a.volume, "--out-dir", self.a.backup_dir, "--state-dir", self.a.state_dir],
            env={**os.environ, "TOMMY_DEPLOY_LOCK_HELD": "1"})
        paths = [x.removeprefix("Backup completed: ") for x in output.splitlines()
                 if x.startswith("Backup completed: ")]
        if len(paths) != 1:
            raise RuntimeError("backup path missing")
        manifest = json.loads((Path(paths[0]) / "manifest.json").read_text())
        if manifest.get("complete") is not True:
            raise RuntimeError("backup incomplete")
        return paths[0], manifest["alembic_version"]

    def start_verify(self, ref, expected_id, before):
        self.compose(ref, "up", "-d", "tommy-api")
        deadline = time.monotonic() + self.a.ready_timeout
        while time.monotonic() <= deadline:
            try:
                for endpoint in ("healthz", "readyz"):
                    self.run(["curl", "-fsS", "--max-time", "2", self.a.base_url + "/" + endpoint])
                break
            except subprocess.CalledProcessError:
                time.sleep(.5)
        else:
            raise RuntimeError("readiness timeout")
        self.run(["bash", str(ROOT / "smoke-test.sh"), "--base-url", self.a.base_url])
        if self.container(ref) != expected_id:
            raise RuntimeError("running image differs from verified candidate")
        require_unchanged(before, self.probe())


def execute(a, d, state_path):
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if a.recover:
        if a.operation != "rollback" or state.get("deployment_status") in STABLE:
            raise RuntimeError("no interrupted release to recover")
        previous = state["pre_operation"]
        before = state["pre_probe"]
        ref = previous["current_image"]
        image_id, schema = d.image(ref)
        if image_id != previous["current_image_id"] or schema != before["schema"]:
            raise RuntimeError("known-good identity/schema mismatch")
        d.container(ref, stopped=True)
        d.stop(ref)
        require_unchanged(before, d.probe())
        try:
            d.start_verify(ref, image_id, before)
            write_state(state_path, rollback_record(previous, state.get("pending_update")))
        except Exception:
            d.stop(ref)
            raise
        return
    if a.operation == "update":
        target = a.target_image
        if not target or not REF.fullmatch(target) or not a.expected_active or not a.backup_dir:
            raise RuntimeError("update requires expected-active, immutable target and backup-dir")
    else:
        target = a.known_good_image or state.get("previous_image")
        if not target or not REF.fullmatch(target):
            raise RuntimeError("no immutable known-good rollback target")
        if target == state.get("failed_candidate"):
            raise RuntimeError("failed candidate is not an allowed rollback target")
        if a.force_schema_mismatch:
            raise RuntimeError("schema mismatch override is no longer supported")
    current = state.get("current_image") or target
    running = d.container(current)
    before = d.probe()
    if not state:
        if a.operation != "update":
            raise RuntimeError("rollback requires verified active state")
        current = d.bootstrap_ref(running, a.expected_active, target)
        state = {"deployment_status": "ACTIVE", "current_image": current, "current_image_id": running,
                 "current_schema_revision": before["schema"]}
    current_id, current_schema = d.image(current)
    expected = a.expected_active if a.operation == "update" else current
    check_active(state, expected, running, current, current_id, before)
    if current_schema != before["schema"]:
        raise RuntimeError("known-good image has no matching schema label")
    # Pull the immutable candidate before changing state; validate its actual image identity.
    if a.dry_run:
        print("Active identity and actual schema verified; dry-run did not change service.")
        return
    d.compose(target, "pull", "tommy-api")
    target_id, target_schema = d.image(target)
    if target_schema != before["schema"] or (a.expected_alembic_version and a.expected_alembic_version != before["schema"]):
        raise RuntimeError("candidate schema incompatible: separate reviewed migration required")
    if a.operation == "rollback":
        if (target != state.get("previous_image") or target_id != state.get("previous_image_id")
                or target_schema != state.get("previous_schema_revision")):
            raise RuntimeError("rollback target not a verified previous successful release")
    pending = dict(state, deployment_status="PENDING_UPDATE", pending_update=target,
                   pre_operation=state, pre_probe=before, rollback_status="NONE")
    write_state(state_path, pending)
    try:
        d.stop(current)
        require_unchanged(before, d.probe())
        if a.operation == "update":
            backup, schema = d.backup()
            if schema != before["schema"]:
                raise RuntimeError("backup schema mismatch")
            pending["backup_dir"] = backup
            write_state(state_path, pending)
        d.start_verify(target, target_id, before)
        final = dict(state, current_image=target, current_image_id=target_id,
                     current_schema_revision=target_schema, previous_image=current,
                     previous_image_id=current_id, previous_schema_revision=current_schema,
                     pending_update=None, deployment_status="ACTIVE" if a.operation == "update" else "ROLLED_BACK",
                     rollback_status="NONE" if a.operation == "update" else "SUCCESS", smoke_result="PASS",
                     backup_dir=pending.get("backup_dir"))
        # During same-image enrollment, do not falsely claim a distinct previous release.
        if target == current:
            for key in ("previous_image", "previous_image_id", "previous_schema_revision"):
                final[key] = state.get(key)
        write_state(state_path, final)
    except Exception:
        pending["deployment_status"] = "UPDATE_FAILED"
        pending["failed_candidate"] = target
        write_state(state_path, pending)
        try:
            d.stop(target)
            require_unchanged(before, d.probe())
            if a.auto_rollback and a.operation == "update":
                d.start_verify(current, current_id, before)
                write_state(state_path, rollback_record(dict(state, backup_dir=pending.get("backup_dir")), target))
            else:
                raise RuntimeError("automatic rollback not authorized")
        except Exception:
            # Never start an old image on changed data; preserve journal and backup.
            try:
                d.stop(target)
            finally:
                pending["deployment_status"] = "ROLLBACK_FAILED"
                pending["rollback_status"] = "FAILED"
                write_state(state_path, pending)
        raise


def main():
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=["update", "rollback"])
    p.add_argument("--expected-active")
    p.add_argument("--target-image")
    p.add_argument("--known-good-image")
    p.add_argument("--project", default="tommy")
    p.add_argument("--compose-file", default="deploy/server/compose.yaml")
    p.add_argument("--env-file", default="deploy/server/server.env")
    p.add_argument("--backup-dir")
    p.add_argument("--state-dir", default="./state")
    p.add_argument("--volume")
    p.add_argument("--base-url", default="http://127.0.0.1:18010")
    p.add_argument("--image-var", default="TOMMY_IMAGE")
    p.add_argument("--ready-timeout", type=int, default=30)
    p.add_argument("--expected-alembic-version")
    for flag in ("auto-rollback", "dry-run", "force-schema-mismatch", "recover"):
        p.add_argument("--" + flag, action="store_true")
    a = p.parse_args()
    state_path = Path(a.state_dir) / "active-release.json"
    try:
        with lock(state_path.parent / "tommy-deploy.lock"):
            execute(a, Docker(a), state_path)
    except Exception as exc:
        print("Release operation blocked:", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
