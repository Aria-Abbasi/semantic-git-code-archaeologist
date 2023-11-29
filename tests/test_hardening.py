"""Regression tests for the hardening findings from the security review."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from archaeologist.ast_tracker import ensure_repository, walk_history
from archaeologist.errors import InvalidRepositoryPath
from archaeologist.risk_metrics import cyclomatic_complexity

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "author@example.test",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "author@example.test",
}


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env={**GIT_ENV, "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(repo.parent)},
    )
    return completed.stdout


def _make_repo(path: Path, filename: str = "module.py") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    (path / filename).write_text("def handler(value):\n    return value\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "initial commit")
    return path


def test_repository_local_config_cannot_run_a_signature_program(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "hostile")
    marker = tmp_path / "pwned"
    helper = tmp_path / "gpg-helper.sh"
    helper.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    helper.chmod(0o755)
    _git(repo, "config", "log.showSignature", "true")
    _git(repo, "config", "gpg.program", str(helper))

    commits = walk_history(repo, max_commits=5)

    assert commits
    assert not marker.exists(), "repository local config must not be able to execute a program"


def test_filesystem_monitor_hook_cannot_run_during_history_walk(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "fsmonitor")
    marker = tmp_path / "fsmonitor-ran"
    hook = tmp_path / "fsmonitor.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    hook.chmod(0o755)
    _git(repo, "config", "core.fsmonitor", str(hook))

    commits = walk_history(repo, max_commits=5)

    assert commits
    assert not marker.exists(), "core.fsmonitor must not run while walking history"


def test_repository_whose_gitdir_points_outside_is_rejected(tmp_path: Path) -> None:
    outside = _make_repo(tmp_path / "outside")
    impostor = tmp_path / "impostor"
    impostor.mkdir()
    (impostor / "module.py").write_text("def local():\n    return 1\n", encoding="utf-8")
    (impostor / ".git").write_text(f"gitdir: {outside / '.git'}\n", encoding="utf-8")

    with pytest.raises(InvalidRepositoryPath):
        ensure_repository(impostor)


def test_subdirectory_of_a_work_tree_is_rejected(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "outer")
    nested = repo / "pkg"
    nested.mkdir()
    (nested / "inner.py").write_text("X = 1\n", encoding="utf-8")

    with pytest.raises(InvalidRepositoryPath):
        ensure_repository(nested)


def test_complexity_ignores_decorators_defaults_and_lambdas() -> None:
    module = ast.parse(
        "def outer(value=(a and b), other=(c or d)):\n"
        "    handler = lambda item: (item and True)\n"
        "    if value:\n"
        "        return handler(value)\n"
        "    return other\n"
    )
    function = module.body[0]
    # one if -> 1 + 1 decision; the BoolOps in the default arguments and the lambda body do not count
    assert cyclomatic_complexity(function) == 2


def test_complexity_still_counts_nested_branches() -> None:
    module = ast.parse(
        "def outer(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item and total:\n"
        "            total += 1\n"
        "    return total\n"
    )
    # for + if + one extra boolean operand
    assert cyclomatic_complexity(module.body[0]) == 4
