"""Check a lane from the immutable baseline, including both sides of renames."""

import argparse
import subprocess
import sys
from pathlib import PurePosixPath

import yaml

BASELINE = "tommy-local-baseline-v1"
RULES = "docs/ownership.yaml"


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.PIPE)


def matches(path, rule):
    if rule.endswith("/**"):
        return path.startswith(rule[:-2])
    if rule.endswith("*"):
        candidate = PurePosixPath(path)
        pattern = PurePosixPath(rule[:-1])
        return candidate.parent == pattern.parent and candidate.name.startswith(pattern.name)
    return path == rule


def nul_paths(data):
    return {name.decode("utf-8") for name in data.split(b"\x00") if name}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", help="Ownership key, e.g. 01-core")
    parser.add_argument("--head", help="Branch/commit to check instead of checked-out changes")
    args = parser.parse_args()
    try:
        baseline = git("rev-parse", "--verify", f"{BASELINE}^{{commit}}").decode().strip()
        policy = yaml.safe_load(git("show", f"{baseline}:{RULES}"))
        rules = policy["lanes"][args.lane]
        shared = set(policy["shared_exact"])
        head = git("rev-parse", "--verify", f"{args.head or 'HEAD'}^{{commit}}").decode().strip()
        git("merge-base", "--is-ancestor", baseline, head)
        refs = [baseline, head] if args.head else [baseline]
        paths = nul_paths(git("diff", "--no-renames", "--name-only", "-z", *refs, "--"))
        if not args.head:
            paths |= nul_paths(
                git("diff", "--cached", "--name-only", "--no-renames", "-z", baseline, "--")
            )
            paths |= nul_paths(git("diff", "--name-only", "--no-renames", "-z", "--"))
            paths |= nul_paths(git("ls-files", "--others", "--exclude-standard", "-z", "--"))
    except (KeyError, subprocess.CalledProcessError, UnicodeDecodeError) as exc:
        print(f"Scope check cannot establish baseline/ancestry/policy: {exc}", file=sys.stderr)
        return 2
    denied = sorted(p for p in paths if p in shared or not any(matches(p, rule) for rule in rules))
    for path in denied:
        print(f"OUT OF SCOPE [{args.lane}] {path}")
    if denied:
        return 1
    print(f"Scope OK [{args.lane}] — {len(paths)} changed path(s), baseline {baseline}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
