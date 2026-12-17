"""bros reap: the git-reaper survey. It deletes nothing, so every test only reads verdicts."""

import subprocess
import time
from pathlib import Path

import pytest

from bros import reap


def sh(cwd, *cmd):
    subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True)


def commit(cwd, name, text):
    (cwd / name).write_text(text)
    sh(cwd, "git", "add", name)
    sh(cwd, "git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", name)


def index(*prs):
    keys = ("number", "headRefName", "state", "headRefOid", "isCrossRepository")
    return reap.pr_index([dict(zip(keys, p)) for p in prs])


def verdict(name, idx, ahead=1, on_remote=False, upstream="", tip_in_pr=True, plus=5, minus=0):
    stat = {"same": plus == minus == 0, "+": plus, "-": minus}
    return reap.branch_verdict(name, upstream, idx, ahead, on_remote,
                               lambda oid: tip_in_pr, lambda: stat)


def test_branch_rules_in_order():
    idx = index((1, "feat", "MERGED", "a"), (2, "live", "OPEN", "b"),
                (7, "real-head", "MERGED", "c"))
    assert verdict("live", idx) == ("KEEP", "open PR")
    assert verdict("feat", idx)[0] == "REMOVE"
    assert verdict("worktree-agent-x", idx, upstream="real-head")[1].startswith("merged PR (up")
    assert verdict("pr7", idx) == ("REMOVE", "merged PR #7")
    assert verdict("pr-7", idx, tip_in_pr=False)[0] == "KEEP"  # commits added after the merge
    assert verdict("other", idx, ahead=0) == ("REMOVE", "nothing beyond base")
    assert verdict("other", idx, on_remote=True) == ("REMOVE", "tip is on origin")
    assert verdict("other", idx, plus=0, minus=0)[0] == "REMOVE"
    assert "adds only" in verdict("other", idx, minus=0)[1]


def test_a_name_match_needs_the_tip_inside_the_pr():
    idx = index((1, "fix-tests", "MERGED", "a"), (9, "main", "MERGED", "f", True))
    assert verdict("fix-tests", idx, tip_in_pr=False)[0] == "KEEP"  # reused name, new commits
    assert verdict("x", idx, upstream="main")[0] == "KEEP"  # a fork's PR from its own main


def test_a_deletion_only_branch_is_kept(repo):
    sh(repo, "git", "checkout", "-qb", "rm-dead")
    sh(repo, "git", "rm", "-q", "a.txt")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@example.com",
       "commit", "-qm", "drop a")
    sh(repo, "git", "checkout", "-q", "main")
    branches = {b["branch"]: b for b in reap.survey(repo, [], recent_minutes=0)["branches"]}
    assert branches["rm-dead"]["verdict"] == "KEEP"
    assert "removes only" in branches["rm-dead"]["reason"]


def test_lock_with_a_dead_pid_is_stale():
    assert reap.lock_state(None) == "none"
    assert reap.lock_state("claude agent x (pid 999999999 start 1)") == "stale"
    assert reap.lock_state("claude agent x (pid 1 start 1)") == "live"
    assert reap.lock_state("manual hold") == "live"


def test_recent_ignores_build_output(tmp_path):
    (tmp_path / "target").mkdir()
    (tmp_path / "target" / "fresh.o").write_text("x")
    assert not reap.recent(tmp_path, time.time() - 60)
    (tmp_path / "src.rs").write_text("x")
    assert reap.recent(tmp_path, time.time() - 60)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    main = tmp_path / "main"
    main.mkdir()
    sh(main, "git", "init", "-q", "-b", "main")
    commit(main, "a.txt", "one\n")
    sh(main, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    sh(main, "git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    for name in ("merged", "dirty", "unique"):
        sh(main, "git", "worktree", "add", "-q", "-b", name, str(tmp_path / name))
    commit(tmp_path / "merged", "m.txt", "squashed upstream\n")
    (tmp_path / "merged" / "pr-body.md").write_text("debris")
    (tmp_path / "dirty" / "a.txt").write_text("edited\n")
    commit(tmp_path / "unique", "u.txt", "only copy\n")
    sh(main, "git", "worktree", "remove", str(tmp_path / "unique"))
    (tmp_path / "linked").mkdir()
    (tmp_path / "merged" / "node_modules").symlink_to(tmp_path / "linked")
    monkeypatch.chdir(main)
    return main


def test_survey_end_to_end(repo):
    report = reap.survey(repo, [{"number": 3, "headRefName": "merged", "state": "MERGED"}],
                         recent_minutes=0)
    trees = {r["branch"]: r for r in report["worktrees"]}
    assert trees["main"]["reason"] == "main checkout"
    assert trees["merged"]["verdict"] == "REVIEW"  # pr-body.md could be state, a human looks
    assert "pr-body.md" in trees["merged"]["untracked"]
    assert trees["merged"]["links"] == ["node_modules"]
    assert trees["dirty"]["verdict"] == "KEEP"
    assert trees["dirty"]["reason"] == "uncommitted edits: a.txt"
    branches = {b["branch"]: b for b in report["branches"]}
    assert "dirty" not in branches  # its worktree is kept, so its branch is too
    assert "merged" not in branches  # its worktree is under review, so its branch waits
    assert branches["unique"]["verdict"] == "KEEP"
    assert "adds only" in branches["unique"]["reason"]
    assert "Nothing changed." in reap.render(report)


def test_worktree_remove_paths(repo, tmp_path):
    def add(name, *extra):
        sh(repo, "git", "worktree", "add", "-q", *extra, str(tmp_path / name))
        return tmp_path / name

    gutted = add("gutted", "-b", "gutted")
    (gutted / "a.txt").unlink()
    add("orphan", "--detach")
    commit(tmp_path / "orphan", "o.txt", "nobody has me\n")
    add("contained", "--detach")
    add("gone", "-b", "gone")
    sh(repo, "rm", "-rf", str(tmp_path / "gone"))
    add("stale", "-b", "stale")
    sh(repo, "git", "worktree", "lock", "--reason", "claude agent (pid 999999999 start 1)",
       str(tmp_path / "stale"))
    rows = {Path(r["path"]).name: r for r in reap.survey(repo, [], recent_minutes=0)["worktrees"]}
    assert rows["gutted"]["verdict"] == "REMOVE"
    assert rows["orphan"]["verdict"] == "KEEP"
    assert rows["contained"]["verdict"] == "REMOVE"
    assert rows["gone"]["verdict"] == "PRUNE"
    assert (rows["stale"]["verdict"], rows["stale"]["lock"]) == ("REMOVE", "stale")


def test_ignored_files_go_to_review(repo):
    wt = repo.parent / "merged"
    (wt / "pr-body.md").unlink()
    (wt / "node_modules").unlink()
    commit(wt, ".gitignore", ".env\ntarget/\n")
    (wt / ".env").write_text("TOKEN=only-copy")
    (wt / "target").mkdir()
    (wt / "target" / "out.o").write_text("x")
    rows = {r["branch"]: r for r in reap.survey(repo, [], recent_minutes=0)["worktrees"]}
    assert rows["merged"]["verdict"] == "REVIEW"
    assert rows["merged"]["untracked"] == [".env"]  # build output is not listed
