"""Persistence round trips and schema behaviour."""
from __future__ import annotations

import textwrap

import pytest

from archaeologist.analysis import analyze_repository
from archaeologist.errors import AnalysisNotFound
from archaeologist.store import AnalysisStore


def build_repository(git_repo):
    repo = git_repo()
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
    repo.write(
        "app.py",
        textwrap.dedent(
            """
            from core import compute


            def render(values):
                return str(compute(values))
            """
        ),
    )
    repo.commit("feat: add compute and render")
    repo.write(
        "core.py",
        textwrap.dedent(
            """
            def compute(values):
                total = 0
                for value in values:
                    total += value + 1
                return total
            """
        ),
    )
    repo.commit("fix: correct compute accumulation")
    repo.write(
        "app.py",
        textwrap.dedent(
            """
            from core import compute


            def render(values):
                return "values=" + str(compute(values))
            """
        ),
    )
    repo.commit("refactor: clarify render output")
    return repo


def test_save_and_load_analysis_round_trip(git_repo, tmp_path) -> None:
    repo = build_repository(git_repo)
    result = analyze_repository(repo.path)
    store = AnalysisStore(tmp_path / "analysis.db")

    store.save_analysis(result)
    summary = store.summary(result.id)
    detail = store.detail(result.id)

    assert summary["id"] == result.id
    assert summary["repo_path"] == str(repo.path)
    assert summary["stats"]["commits"] == 3
    assert summary["stats"]["functions"] == len(
        [node for node in result.graph.nodes.values() if node.kind == "function"]
    )
    assert detail["stats"] == summary["stats"]
    assert len(detail["timeline"]) == 3
    assert [entry["subject"] for entry in detail["timeline"]][-1] == "refactor: clarify render output"
    assert detail["authors"][0]["email"] == "ada@example.com"
    assert detail["authors"][0]["share"] == 1.0
    assert {node["kind"] for node in detail["nodes"]} <= {"module", "function"}
    assert detail["hotspots"]
    assert store.list_analyses(limit=5)[0]["id"] == result.id
    store.close()


def test_file_and_lineage_lookups(git_repo, tmp_path) -> None:
    repo = build_repository(git_repo)
    result = analyze_repository(repo.path)
    store = AnalysisStore(tmp_path / "lookups.db")
    store.save_analysis(result)

    functions = store.file_functions(result.id, "app.py")
    assert [item["name"] for item in functions] == ["render"]
    render = functions[0]
    assert render["risk"] >= 0
    assert render["top_author"] == "ada@example.com"

    lineage = store.lineage_detail(result.id, render["lineage_id"])
    assert lineage["name"] == "render"
    assert lineage["file"] == "app.py"
    # One record per commit while the function exists; only two commits changed it.
    assert len(lineage["records"]) == 3
    assert [record["ordinal"] for record in lineage["records"]] == [0, 1, 2]
    assert lineage["metrics"]["touches"] == 2
    assert lineage["events"] == []

    with pytest.raises(AnalysisNotFound):
        store.detail("0000000000000000")
    with pytest.raises(AnalysisNotFound):
        store.lineage_detail(result.id, "missing-lineage")
    with pytest.raises(AnalysisNotFound):
        store.file_functions("0000000000000000", "app.py")
    store.close()


def test_schema_initialisation_is_idempotent_and_versioned(tmp_path) -> None:
    path = tmp_path / "schema.db"
    first = AnalysisStore(path)
    assert first.schema_version == 1
    first.close()

    second = AnalysisStore(path)
    assert second.schema_version == 1
    tables = {
        row[0]
        for row in second._connection.execute(  # noqa: SLF001 - schema assertion
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {"analyses", "commits", "lineages", "records", "nodes", "edges"} <= tables
    second.close()

    memory = AnalysisStore(":memory:")
    assert memory.schema_version == 1
    memory.close()
