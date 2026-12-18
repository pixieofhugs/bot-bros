"""Test a wave together: merge its PRs onto the base, in landing order, and run `bros check --all`.

Branches that pass alone can fail together. The stack lives in one persistent worktree,
`<repo>-stack` beside the checkout, reset to the base each run; ignored build caches survive.
Only our own PRs are stacked: running a branch's checks executes its code.

Exit codes: 0 the stack passed, 1 a merge conflicted, a PR is not ours, or a check failed.

Usage:
    bros stack <pr-number> [<pr-number> ...]
"""

import os
import subprocess
import sys

from bros import check
from bros import config as cfg
from bros.merge import guard

IDENTITY = ["-c", "user.name=bros stack", "-c", "user.email=bros-stack@example.invalid"]


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def strangers(numbers: list[str], root) -> list[str]:
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    found = []
    for number in numbers:
        pull_request, owner, _ = guard._fetch(number, root)
        if not pull_request.is_ours(owner):
            found.append(number)
    return found


def build(root, base: str, numbers: list[str]):
    """Reset the stack worktree to `base` and merge each PR head; `(path, conflict or None)`."""
    stack = root.parent / f"{root.name}-stack"
    remote, _, branch = base.partition("/")
    git(root, "fetch", "-q", remote, branch)
    if not (stack / ".git").exists():
        git(root, "worktree", "add", "-q", "--detach", str(stack), base)
    git(stack, "reset", "-q", "--hard")
    git(stack, "checkout", "-q", "--detach", "--force", base)
    git(stack, "clean", "-fdq")
    for number in numbers:
        git(stack, "fetch", "-q", remote, f"pull/{number}/head")
        merged = git(stack, *IDENTITY, "merge", "-q", "--no-edit", "FETCH_HEAD", check=False)
        if merged.returncode:
            git(stack, "merge", "--abort", check=False)
            return stack, f"#{number} conflicts with the PRs before it: {merged.stdout.strip()}"
    return stack, None


def main(args: list[str]) -> int:
    if not args or not all(a.lstrip("#").isdigit() for a in args):
        print(__doc__.rsplit("Usage:", 1)[1].strip(), file=sys.stderr)
        return 1
    numbers = [a.lstrip("#") for a in args]
    root = cfg.repo_root()
    base = cfg.load(root).get("base", "origin/main")
    try:
        refused = strangers(numbers, root)
    except Exception as error:  # noqa: BLE001 - anything unanswered is a refusal
        print(f"bros stack: FAIL -- could not check who wrote the PRs: {error}")
        return 1
    if refused:
        print(f"bros stack: FAIL -- not ours, not run: {' '.join('#' + n for n in refused)}")
        return 1
    stack, conflict = build(root, base, numbers)
    if conflict:
        print(f"bros stack: FAIL -- {conflict}")
        return 1
    os.chdir(stack)
    code = check.main(["--all"])
    wave = " ".join("#" + n for n in numbers)
    print(f"bros stack: {'PASS' if code == 0 else 'FAIL'} -- {wave} on {base} in {stack}")
    return code
