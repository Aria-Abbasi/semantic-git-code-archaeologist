"""CLI command tests using the real typer application."""
from __future__ import annotations

import json
import textwrap

from typer.testing import CliRunner

import cli


def build_repository(git_repo):
    repo = git_repo("cli_repo")
    repo.write(
        "core.py",
        textwrap.dedent(
            """
            def compute(values):
                total = 0
                for value in values:
                    total += value
                return total
            """
        ),
    )
    repo.commit("feat: add compute")
    repo.write(
        "core.py",
        textwrap.dedent(
            """
            def compute(values):
                total = 0
                for value in values:
                    total += value
                return total + 1
            """
        ),
    )
    repo.commit("fix: correct compute total")
    return repo


def test_analyze_command_prints_hotspots(git_repo, tmp_path) -> None:
    repo = build_repository(git_repo)
    database = tmp_path / "cli.db"
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        ["analyze", str(repo.path), "--db", str(database), "--max-commits", "20", "--top", "3"],
    )
    assert result.exit_code == 0, result.output
    assert "Analysis" in result.output
    assert "commits=2" in result.output
    assert "compute" in result.output
    assert database.is_file()


def test_export_command_writes_complete_json(git_repo, tmp_path) -> None:
    repo = build_repository(git_repo)
    output = tmp_path / "exports" / "analysis.json"
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        [
            "export",
            str(repo.path),
            "--output",
            str(output),
            "--db",
            str(tmp_path / "export.db"),
            "--max-commits",
            "20",
        ],
    )
    assert result.exit_code == 0, result.output
    assert output.is_file()
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["stats"]["commits"] == 2
    assert payload["timeline"][0]["subject"] == "feat: add compute"
    assert payload["nodes"]
    assert payload["hotspots"]


def test_serve_builds_settings_and_invokes_uvicorn(git_repo, tmp_path, monkeypatch) -> None:
    repo = build_repository(git_repo)
    captured: dict[str, object] = {}

    def fake_run(application, **kwargs) -> None:
        captured["app"] = application
        captured["kwargs"] = kwargs

    monkeypatch.setattr("uvicorn.run", fake_run)
    database = tmp_path / "serve.db"
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        ["serve", "--db", str(database), "--root", str(repo.path.parent), "--port", "8123"],
    )
    assert result.exit_code == 0, result.output
    assert captured["kwargs"] == {"host": "127.0.0.1", "port": 8123}
    application = captured["app"]
    assert application.state.settings.database_path == database
    assert application.state.settings.analysis_root == repo.path.parent.resolve()
    application.state.store.close()
