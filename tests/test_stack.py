"""bros stack: two PRs that pass alone fail together, and the stack worktree is reused."""

import subprocess

import pytest

from bros import stack

CONFIG = """base = "origin/main"

[[check]]
name = "at most two notes"
run = "test $(ls *.txt | wc -l) -le 2"
"""


def sh(cwd, *cmd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True).stdout


def commit(cwd, name, text):
    (cwd / name).write_text(text)
    sh(cwd, "git", "add", name)
    sh(cwd, "git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", name)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    origin, main = tmp_path / "origin.git", tmp_path / "main"
    sh(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(origin))
    sh(tmp_path, "git", "clone", "-q", str(origin), str(main))
    commit(main, ".bros.toml", CONFIG)
    commit(main, "base.txt", "base\n")
    sh(main, "git", "push", "-q", "origin", "HEAD:main")
    for number, name in ((1, "a.txt"), (2, "b.txt"), (3, "base.txt"), (4, "base.txt")):
        sh(main, "git", "checkout", "-q", "-b", f"pr{number}", "origin/main")
        commit(main, name, f"pr {number}\n")
        sh(main, "git", "push", "-q", "origin", f"HEAD:refs/pull/{number}/head")
    sh(main, "git", "checkout", "-q", "main")
    monkeypatch.chdir(main)
    monkeypatch.setattr(stack, "strangers", lambda numbers, root: [])
    return main


def test_each_pr_passes_alone_and_the_pair_fails(repo, capsys):
    assert stack.main(["1"]) == 0
    assert stack.main(["#2"]) == 0
    assert stack.main(["1", "2"]) == 1
    assert capsys.readouterr().out.splitlines()[-1].startswith("bros stack: FAIL -- #1 #2")
    assert (repo.parent / "main-stack" / "a.txt").exists()


def test_a_conflict_fails_and_the_next_run_starts_clean(repo, capsys):
    assert stack.main(["3", "4"]) == 1
    assert "#4 conflicts" in capsys.readouterr().out
    (repo.parent / "main-stack" / "stray.txt").write_text("left over\n")
    assert stack.main(["2"]) == 0  # stray.txt cleaned, or three notes would fail
    assert stack.main(["3", "1"]) == 0


def test_a_strangers_pr_is_never_checked_out(repo, monkeypatch, capsys):
    monkeypatch.setattr(stack, "strangers", lambda numbers, root: ["2"])
    assert stack.main(["1", "2"]) == 1
    assert "not ours" in capsys.readouterr().out
    assert not (repo.parent / "main-stack").exists()
