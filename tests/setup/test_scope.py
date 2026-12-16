import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def check(repo, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_scope.py"), "01-core", *args],
        check=False,
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
    )


def test_scope_handles_worktree_index_untracked_renamed_and_committed_paths(tmp_path):
    git(tmp_path, "init", "--initial-branch=main")
    git(tmp_path, "config", "user.name", "Tommy fixture")
    git(tmp_path, "config", "user.email", "fixture@example.invalid")
    (tmp_path / "docs").mkdir()
    for path in ("docs/ownership.yaml", "AGENTS.md"):
        source = ROOT / path
        (tmp_path / path).write_bytes(source.read_bytes() if source.exists() else b"fixture\n")
    git(tmp_path, "add", "docs/ownership.yaml", "AGENTS.md")
    git(tmp_path, "commit", "-m", "fixture")
    git(tmp_path, "tag", "tommy-local-baseline-v1")
    folder = tmp_path / "src/tommy/core"
    folder.mkdir(parents=True)
    (folder / "example.py").write_text("fixture = True\n")
    assert check(tmp_path).returncode == 0
    (folder / "__init__.py").write_text("# shared\n")
    shared = check(tmp_path)
    assert shared.returncode == 1 and "core/__init__.py" in shared.stdout
    (folder / "__init__.py").unlink()
    git(tmp_path, "mv", "AGENTS.md", "src/tommy/core/moved.md")
    staged = check(tmp_path)
    assert staged.returncode == 1 and "AGENTS.md" in staged.stdout
    git(tmp_path, "commit", "-m", "foreign path rename")
    committed = check(tmp_path, "--head", "HEAD")
    assert committed.returncode == 1 and "AGENTS.md" in committed.stdout
    (tmp_path / "docs/ownership.yaml").write_text("lanes: {}\n")
    assert "docs/ownership.yaml" in check(tmp_path).stdout
