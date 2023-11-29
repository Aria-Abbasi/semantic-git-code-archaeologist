"""Real git repositories for the test suite.

Every fixture initialises git, commits with a fixed clock and a fixed identity,
and never touches the network or the host git configuration.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

Ada = ("Ada Lovelace", "ada@example.com")
Grace = ("Grace Hopper", "grace@example.com")

STARTING_CLOCK = 1_700_000_000


def git_environment(author: tuple[str, str], timestamp: int) -> dict[str, str]:
    name, email = author
    environment = dict(os.environ)
    environment.pop("GIT_DIR", None)
    environment.pop("GIT_WORK_TREE", None)
    environment.update(
        {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
            "GIT_AUTHOR_DATE": f"{timestamp} +0000",
            "GIT_COMMITTER_DATE": f"{timestamp} +0000",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
    )
    return environment


class GitFixture:
    """Small helper around a real repository on disk."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.clock = STARTING_CLOCK

    def run(
        self,
        *args: str,
        author: tuple[str, str] = Ada,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            ["git", "-C", str(self.path), *args],
            capture_output=True,
            text=True,
            env=git_environment(author, self.clock),
            check=False,
        )
        if check and completed.returncode != 0:
            raise AssertionError(
                f"git {' '.join(args)} failed: {completed.stderr.strip()}"
            )
        return completed

    def write(self, relative: str, content: str) -> Path:
        destination = self.path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        return destination

    def remove(self, relative: str) -> None:
        (self.path / relative).unlink()

    def commit(self, message: str, author: tuple[str, str] = Ada) -> str:
        self.clock += 3600
        self.run("add", "-A")
        self.run("commit", "-q", "-m", message, author=author)
        return self.sha()

    def sha(self) -> str:
        return self.run("rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def git_repo(tmp_path: Path):
    """Factory creating an initialised repository under tmp_path."""

    def build(name: str = "repo") -> GitFixture:
        path = tmp_path / name
        path.mkdir(parents=True)
        fixture = GitFixture(path)
        fixture.run("init", "-q", "-b", "main")
        fixture.run("config", "commit.gpgsign", "false")
        fixture.run("config", "core.autocrlf", "false")
        return fixture

    return build
