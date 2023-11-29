"""Dependency graph, co-change, hotspot and refactor candidate tests."""
from __future__ import annotations

import textwrap

from archaeologist.analysis import analyze_repository
from archaeologist.graph import hotspots


def test_import_and_call_edges_resolve_for_head_modules(git_repo) -> None:
    repo = git_repo()
    repo.write("pkg/__init__.py", "")
    repo.write(
        "pkg/core.py",
        textwrap.dedent(
            """
            def helper(value):
                return value + 1


            def compute(values):
                total = 0
                for value in values:
                    total += helper(value)
                return total
            """
        ),
    )
    repo.write(
        "pkg/report.py",
        textwrap.dedent(
            """
            from pkg.core import compute


            def render(values):
                return str(compute(values))
            """
        ),
    )
    repo.commit("feat: add core and report modules")

    result = analyze_repository(repo.path)
    edges = {(edge.source, edge.target, edge.kind) for edge in result.graph.edges}
    assert ("module:pkg/report.py", "module:pkg/core.py", "import") in edges

    functions = {node.label: node for node in result.graph.nodes.values() if node.kind == "function"}
    compute = functions["compute"]
    helper = functions["helper"]
    assert (f"fn:{compute.lineage_id}", f"fn:{helper.lineage_id}", "call") in edges
    assert compute.degree >= 1
    assert helper.degree >= 1


def test_cochange_edge_appears_after_three_shared_commits(git_repo) -> None:
    repo = git_repo()
    core_template = "def alpha(value):\n    return value + {offset}\n"
    util_template = "def beta(value):\n    return value - {offset}\n"
    for offset in range(1, 4):
        repo.write("core.py", core_template.format(offset=offset))
        repo.write("util.py", util_template.format(offset=offset))
        repo.commit(f"fix: adjust both modules to {offset}")

    result = analyze_repository(repo.path)
    cochange = [edge for edge in result.graph.edges if edge.kind == "co-change"]
    assert len(cochange) == 1
    assert cochange[0].weight == 3
    assert {cochange[0].source, cochange[0].target} == {"module:core.py", "module:util.py"}


def test_cochange_edge_absent_below_threshold(git_repo) -> None:
    repo = git_repo()
    repo.write("core.py", "def alpha(value):\n    return value + 1\n")
    repo.write("util.py", "def beta(value):\n    return value - 1\n")
    repo.commit("feat: add both modules")
    repo.write("core.py", "def alpha(value):\n    return value + 2\n")
    repo.write("util.py", "def beta(value):\n    return value - 2\n")
    repo.commit("fix: adjust both modules")

    result = analyze_repository(repo.path)
    assert not [edge for edge in result.graph.edges if edge.kind == "co-change"]


def test_hotspot_ranking_places_churny_buggy_function_first(git_repo) -> None:
    repo = git_repo()
    repo.write(
        "core.py",
        textwrap.dedent(
            """
            def helper(value):
                return value + 1


            def stable(values):
                total = 0
                for value in values:
                    total += value
                return total


            def fragile(values):
                total = 0
                for value in values:
                    if value:
                        total += helper(value)
                return total
            """
        ),
    )
    repo.commit("feat: add helper, stable and fragile")
    for offset in range(1, 5):
        repo.write(
            "core.py",
            textwrap.dedent(
                f"""
                def helper(value):
                    return value + 1


                def stable(values):
                    total = 0
                    for value in values:
                        total += value
                    return total


                def fragile(values):
                    total = 0
                    for value in values:
                        if value:
                            total += helper(value)
                    return total + {offset}
                """
            ),
        )
        repo.commit(f"fix: correct fragile accumulation {offset}")

    result = analyze_repository(repo.path)
    assert result.hotspots[0].label == "fragile"
    assert result.hotspots[0].score > 0
    assert hotspots(result.graph, top=5) == result.hotspots
    experts = {node.label: node.risk for node in result.graph.nodes.values() if node.kind == "function"}
    assert experts["fragile"] > experts["stable"]

    fragile = next(report for report in result.reports if report.lineage.name == "fragile")
    stable = next(report for report in result.reports if report.lineage.name == "stable")
    assert fragile.churn.touches == 5
    assert stable.churn.touches == 1


def test_refactor_candidates_need_complexity_low_churn_and_one_owner(git_repo) -> None:
    repo = git_repo()
    gnarly = textwrap.dedent(
        """
        def gnarly(value, rows):
            total = 0
            if value and rows:
                total += 1
            if value or total:
                total += 2
            elif rows:
                total += 3
            else:
                total += 4
            for row in rows:
                if row:
                    total += len(row)
            return total
        """
    )
    churny = "def churny(value):\n    return value + {offset}\n"
    repo.write("core.py", gnarly + "\n" + churny.format(offset=1))
    repo.commit("feat: add gnarly and churny")
    for offset in range(2, 5):
        repo.write("core.py", gnarly + "\n" + churny.format(offset=offset))
        repo.commit(f"fix: adjust churny to {offset}")

    result = analyze_repository(repo.path)
    names = {candidate.name for candidate in result.refactor_candidates}
    assert "gnarly" in names
    assert "churny" not in names
    gnarly_report = next(report for report in result.reports if report.lineage.name == "gnarly")
    assert gnarly_report.complexity >= 8
    assert gnarly_report.concentration.bus_factor == 1
