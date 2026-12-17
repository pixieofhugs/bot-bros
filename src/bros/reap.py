"""bros reap: classify every worktree and local branch as REMOVE or KEEP. Changes nothing.

The git-reaper skill's survey, as one command. A signal that failed to measure is a KEEP
with the reason, never a silent "clean".

    bros reap [--json] [--recent-minutes N]
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from bros import config as cfg

PRUNE = {".git", "target", "node_modules"}
PR_BRANCH = re.compile(r"pr-?(\d+)")
LOCK_PID = re.compile(r"pid (\d+)")


class Failed(Exception):
    pass


def git(*args, cwd=None) -> str:
    out = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace"
    )
    if out.returncode:
        raise Failed(f"git {' '.join(args)}: {out.stderr.strip()[:200]}")
    return out.stdout.rstrip()  # porcelain status lines start with a meaningful space


def base_ref(root: Path) -> str:
    try:
        return cfg.load(root).get("base", "origin/main")
    except SystemExit:
        return git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=root)


def parse_worktrees(porcelain: str) -> list[dict]:
    trees, cur = [], {}
    for line in porcelain.splitlines() + [""]:
        if not line:
            if cur:
                trees.append(cur)
            cur = {}
            continue
        key, _, value = line.partition(" ")
        cur[key] = value
    for t in trees:
        t["branch"] = t.get("branch", "").removeprefix("refs/heads/")
    return trees


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_state(reason: str | None) -> str:
    """`none`, `stale` (its pid is gone: remove with -f -f), or `live`."""
    if reason is None:
        return "none"
    pid = LOCK_PID.search(reason)
    return "stale" if pid and not pid_alive(int(pid[1])) else "live"


def recent(path: Path, since: float) -> bool:
    """File mtimes only: `git status` rewrites the index, so the index lies about activity."""
    for top, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in PRUNE]
        for name in files:
            try:
                if os.lstat(os.path.join(top, name)).st_mtime > since:
                    return True
            except OSError:
                pass
    return False


def dir_links(path: Path, depth: int = 3) -> list[str]:
    """Symlinked directories: `worktree remove` and `rm -rf` empty their targets."""
    found = []
    for top, dirs, _ in os.walk(path):
        rel = Path(top).relative_to(path)
        if len(rel.parts) >= depth:
            dirs[:] = []
        for d in list(dirs):
            if os.path.islink(os.path.join(top, d)):
                found.append(str(rel / d))
                dirs.remove(d)
        dirs[:] = [d for d in dirs if d != ".git"]
    return found


def pr_index(prs: list[dict]) -> dict:
    by_head: dict[str, set] = {}
    for p in prs:
        by_head.setdefault(p["headRefName"], set()).add(p["state"])
    return {"by_head": by_head, "by_number": {str(p["number"]): p for p in prs}}


def merged_pr(name: str, upstream: str, index: dict, tip_in_pr) -> str | None:
    """Reason the branch belongs to a merged PR, or None."""
    if "MERGED" in index["by_head"].get(name, ()):
        return "merged PR"
    if upstream and "MERGED" in index["by_head"].get(upstream, ()):
        return f"merged PR (upstream {upstream})"
    m = PR_BRANCH.fullmatch(name)
    pr = index["by_number"].get(m[1]) if m else None
    # A `gh pr checkout` copy may carry commits added after the merge: prove the tip is the PR's.
    if pr and pr["state"] == "MERGED" and tip_in_pr(pr.get("headRefOid", "")):
        return f"merged PR #{pr['number']}"
    return None


def branch_verdict(
    name, upstream, index, ahead, on_remote, tip_in_pr, added, removed
) -> tuple[str, str]:
    if "OPEN" in index["by_head"].get(name, ()) or "OPEN" in index["by_head"].get(upstream, ()):
        return "KEEP", "open PR"
    if reason := merged_pr(name, upstream, index, tip_in_pr):
        return "REMOVE", reason
    if ahead == 0:
        return "REMOVE", "nothing beyond base"
    if on_remote:
        return "REMOVE", "tip is on origin"
    if added() == 0:
        return "REMOVE", "superseded: base has everything the branch adds"
    plus, minus = added(), removed()
    shape = "adds only" if minus == 0 else "differs"
    return "KEEP", f"local-only, {ahead} ahead, +{plus}/-{minus} ({shape}): read it"


def classify_branches(root: Path, base: str, index: dict, checked_out: set) -> list[dict]:
    rows = []
    for name in git("branch", "--format=%(refname:short)", cwd=root).splitlines():
        if name in checked_out:
            continue
        row = {"branch": name}
        try:
            tip = git("rev-parse", name, cwd=root)
            upstream = subprocess.run(
                ["git", "config", f"branch.{name}.merge"], cwd=root,
                capture_output=True, text=True,
            ).stdout.strip().removeprefix("refs/heads/")
            ahead = int(git("rev-list", "--count", f"{base}..{name}", cwd=root))
            remote = subprocess.run(
                ["git", "rev-parse", "-q", "--verify", f"refs/remotes/origin/{name}"],
                cwd=root, capture_output=True, text=True,
            ).stdout.strip()
            on_remote = bool(remote) and is_ancestor(root, tip, remote)
            stat = {}

            def numstat():
                if not stat:
                    mb = git("merge-base", base, name, cwd=root)
                    files = git("diff", "--name-only", f"{mb}..{name}", cwd=root).split("\n")
                    out = git("diff", "--numstat", base, name, "--", *filter(None, files), cwd=root)
                    pairs = [ln.split("\t")[:2] for ln in out.splitlines()]
                    stat["+"] = sum(int(a) if a != "-" else 1 for a, _ in pairs)
                    stat["-"] = sum(int(r) if r != "-" else 1 for _, r in pairs)
                return stat

            row["sha"] = tip
            row["verdict"], row["reason"] = branch_verdict(
                name, upstream, index, ahead, on_remote,
                lambda oid: bool(oid) and is_ancestor(root, tip, oid),
                lambda: numstat()["+"], lambda: numstat()["-"],
            )
        except Failed as err:
            row["verdict"], row["reason"] = "KEEP", f"could not measure: {err}"
        rows.append(row)
    return rows


def is_ancestor(root: Path, a: str, b: str) -> bool:
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", a, b], cwd=root, capture_output=True
    ).returncode == 0


def classify_worktree(t: dict, root: Path, base: str, index: dict, since: float) -> dict:
    path = Path(t["worktree"])
    row = {"path": str(path), "branch": t["branch"] or "(detached)"}
    lock = lock_state(t.get("locked"))
    row["lock"] = lock

    def keep(reason):
        row["verdict"], row["reason"] = "KEEP", reason
        return row

    if not path.is_dir():
        row["verdict"], row["reason"] = "PRUNE", "directory is gone: `git worktree prune`"
        return row
    try:
        head = git("rev-parse", "HEAD", cwd=path)
        status = git("status", "--porcelain", cwd=path).splitlines()
    except Failed as err:
        return keep(f"broken, rebuild its metadata before deciding: {err}")
    tracked = [s for s in status if not s.startswith("??")]
    row["untracked"] = [s[3:] for s in status if s.startswith("??")]
    row["links"] = dir_links(path)
    if lock == "live":
        return keep("locked by a live process")
    if tracked:
        if all(s.startswith(" D") for s in tracked) and not row["untracked"]:
            row["verdict"], row["reason"] = "REMOVE", "gutted: tracked files deleted, no work"
            return row
        return keep(f"uncommitted edits: {', '.join(s[3:] for s in tracked[:3])}")
    if recent(path, since):
        return keep("files changed recently: a live session may own it")
    if row["untracked"]:
        row["verdict"], row["reason"] = "REVIEW", "clean except untracked files: debris or state?"
        return row
    states = index["by_head"].get(t["branch"], ())
    if "OPEN" in states:
        return keep("open PR")
    if not t["branch"]:
        contained = git("branch", "--contains", head, cwd=root) or git(
            "branch", "-r", "--contains", head, cwd=root
        )
        if not contained:
            return keep("detached HEAD no branch contains: branch it first")
    row["verdict"] = "REMOVE"
    row["reason"] = "clean" + (f"; branch {t['branch']} judged separately" if t["branch"] else "")
    return row


def survey(root: Path, prs: list[dict], recent_minutes: int = 60) -> dict:
    base = base_ref(root)
    index = pr_index(prs)
    since = time.time() - recent_minutes * 60
    trees = parse_worktrees(git("worktree", "list", "--porcelain", cwd=root))
    here = git("rev-parse", "--show-toplevel")
    rows = []
    for i, t in enumerate(trees):
        if i == 0 or Path(t["worktree"]) == Path(here):
            rows.append({"path": t["worktree"], "branch": t["branch"], "verdict": "KEEP",
                         "reason": "main checkout" if i == 0 else "this session's worktree"})
            continue
        rows.append(classify_worktree(t, root, base, index, since))
    kept_branches = {r["branch"] for r in rows if r["verdict"] != "REMOVE"}
    branches = classify_branches(root, base, index, kept_branches | {base.split("/")[-1]})
    return {"base": base, "worktrees": rows, "branches": branches}


def render(report: dict) -> str:
    lines = [f"base: {report['base']}", "", "## worktrees"]
    for r in report["worktrees"]:
        extra = ""
        if r.get("lock") == "stale":
            extra += " [stale lock: remove -f -f]"
        if r.get("links"):
            extra += f" [unlink first: {', '.join(r['links'])}]"
        if r.get("untracked"):
            extra += f" [untracked: {', '.join(r['untracked'][:3])}]"
        lines.append(f"{r['verdict']:6} {r['path']} ({r['branch']}) — {r['reason']}{extra}")
    lines += ["", "## branches"]
    lines += [f"{b['verdict']:6} {b['branch']} — {b['reason']}" for b in report["branches"]]
    count = {v: sum(r["verdict"] == v for r in report["worktrees"])
             for v in ("REMOVE", "REVIEW", "KEEP")}
    bcount = {v: sum(b["verdict"] == v for b in report["branches"]) for v in ("REMOVE", "KEEP")}
    lines += ["", f"bros reap: worktrees {count['REMOVE']} remove / {count['REVIEW']} review / "
              f"{count['KEEP']} keep; "
              f"branches {bcount['REMOVE']} remove / {bcount['KEEP']} keep. Nothing changed."]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bros reap", description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--recent-minutes", type=int, default=60)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = cfg.repo_root()
    gh = subprocess.run(
        ["gh", "pr", "list", "--state", "all", "--limit", "5000",
         "--json", "number,headRefName,headRefOid,state"],
        cwd=root, capture_output=True, text=True,
    )
    if gh.returncode:
        print(f"REFUSING TO CLASSIFY: the PR list failed: {gh.stderr.strip()}", file=sys.stderr)
        return 1
    report = survey(root, json.loads(gh.stdout), args.recent_minutes)
    print(json.dumps(report, indent=1) if args.json else render(report))
    return 0
