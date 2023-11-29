"""Hand-counted complexity fixtures and risk metric behaviour."""
from __future__ import annotations

import ast
import textwrap

import pytest

from archaeologist.ast_tracker import walk_history
from archaeologist.models import CommitInfo, FunctionLineage, FunctionRecord
from archaeologist.risk_metrics import (
    author_concentration,
    bug_fix_density,
    churn,
    cyclomatic_complexity,
    risk_score,
)

COMPLEXITY_CASES = [
    (
        "if_elif_else",
        """
        def choose(value):
            if value > 0:
                return 1
            elif value < 0:
                return -1
            else:
                return 0
        """,
        3,
    ),
    (
        "for_with_if",
        """
        def positive_total(rows):
            total = 0
            for row in rows:
                if row > 0:
                    total += row
            return total
        """,
        3,
    ),
    (
        "try_except_finally",
        """
        def parse(value):
            try:
                return int(value)
            except ValueError:
                return 0
            except TypeError:
                return -1
            finally:
                value = None
        """,
        3,
    ),
    (
        "boolean_operators",
        """
        def allowed(first, second, third):
            if first and second or third:
                return True
            return False
        """,
        4,
    ),
    (
        "nested_comprehension",
        """
        def flatten(matrix):
            return [[value for value in row if value] for row in matrix if row]
        """,
        3,
    ),
    (
        "match_case",
        """
        def command(name):
            match name:
                case "start":
                    return 1
                case "stop":
                    return 2
                case _:
                    return 0
        """,
        4,
    ),
]


@pytest.mark.parametrize(
    "label,source,expected",
    COMPLEXITY_CASES,
    ids=[case[0] for case in COMPLEXITY_CASES],
)
def test_cyclomatic_complexity_matches_hand_count(label: str, source: str, expected: int) -> None:
    node = ast.parse(textwrap.dedent(source)).body[0]
    assert cyclomatic_complexity(node) == expected
    assert label


def make_record(sha: str, added: int, deleted: int) -> FunctionRecord:
    return FunctionRecord(
        sha=sha,
        file="module.py",
        name="run",
        qualname="run",
        fingerprint="fingerprint",
        start_line=1,
        end_line=4,
        complexity=2,
        param_count=1,
        param_names=("value",),
        calls=(),
        source_lines=("def run(value):", "    return value"),
        lines_added=added,
        lines_deleted=deleted,
    )


def make_commit(
    sha: str,
    *,
    author: str = "ada@example.com",
    subject: str = "feat: work",
    merge: bool = False,
) -> CommitInfo:
    parents = ("p1", "p2") if merge else ("p1",)
    return CommitInfo(
        sha=sha,
        parents=parents,
        author_name=author.split("@")[0],
        author_email=author,
        authored_at="2023-11-01T10:00:00+00:00",
        subject=subject,
    )


def test_churn_aggregates_line_deltas_and_ignores_merges() -> None:
    lineage = FunctionLineage(
        id="lineage",
        origin_name="run",
        name="run",
        qualname="run",
        file="module.py",
        first_sha="a",
        records=[make_record("a", 2, 0), make_record("b", 3, 1), make_record("merge", 5, 5)],
    )
    commits = {
        "a": make_commit("a"),
        "b": make_commit("b"),
        "merge": make_commit("merge", merge=True),
    }
    stats = churn(lineage, commits)
    assert stats.touches == 2
    assert stats.lines_added == 5
    assert stats.lines_deleted == 1
    assert stats.rate == pytest.approx(3.0)


def test_bug_fix_density_and_author_concentration_on_real_history(git_repo) -> None:
    repo = git_repo()
    template = """def run(values):
    total = 0
    for value in values:
        total += value
    return {constant}
"""
    repo.write("core.py", template.format(constant=0))
    repo.commit("feat: add pipeline", author=("Ada Lovelace", "ada@example.com"))
    repo.write("core.py", template.format(constant=1))
    repo.commit("fix: correct off by one", author=("Grace Hopper", "grace@example.com"))
    repo.write("core.py", template.format(constant=2))
    repo.commit("refactor: rename accumulator", author=("Ada Lovelace", "ada@example.com"))
    repo.write("core.py", template.format(constant=3))
    repo.commit("fix: handle empty rows", author=("Grace Hopper", "grace@example.com"))
    repo.write("core.py", template.format(constant=4))
    repo.commit("docs: explain pipeline", author=("Ada Lovelace", "ada@example.com"))

    history = walk_history(repo.path)
    matching = [lineage for lineage in history.lineages if lineage.name == "run"]
    assert len(matching) == 1
    lineage = matching[0]
    commits = history.commits_by_sha

    assert churn(lineage, commits).touches == 5
    assert bug_fix_density(lineage, commits) == pytest.approx(0.4)

    touching = [commits[sha] for sha in lineage.commit_shas]
    concentration = author_concentration(touching)
    assert concentration.top_share == pytest.approx(0.6)
    assert concentration.bus_factor == 1
    assert concentration.herfindahl == pytest.approx(0.52)
    assert {author.email for author in concentration.authors} == {
        "ada@example.com",
        "grace@example.com",
    }


def test_author_concentration_handles_empty_and_single_author_inputs() -> None:
    empty = author_concentration([])
    assert empty.authors == ()
    assert empty.bus_factor == 0
    assert empty.top_share == 0.0

    single = author_concentration([make_commit("a"), make_commit("b")])
    assert single.top_share == 1.0
    assert single.herfindahl == 1.0
    assert single.entropy_norm == 0.0
    assert single.bus_factor == 1


def test_risk_score_is_bounded_and_combines_documented_weights() -> None:
    single_owner = author_concentration([make_commit("a")])
    minimal = risk_score(1, churn(FunctionLineage(
        id="l", origin_name="run", name="run", qualname="run", file="m.py", first_sha="a",
        records=[make_record("a", 0, 0)],
    ), {"a": make_commit("a")}), 0.0, single_owner)
    # One touch, no lines, one author: 15 concentration points plus 0.5 churn points.
    assert minimal.total == pytest.approx(15.5)
    assert minimal.complexity == 0.0
    assert minimal.bug_density == 0.0

    saturated_records = [make_record(f"s{index}", 100, 100) for index in range(20)]
    saturated_commits = {f"s{index}": make_commit(f"s{index}") for index in range(20)}
    saturated = risk_score(
        30,
        churn(
            FunctionLineage(
                id="l2",
                origin_name="run",
                name="run",
                qualname="run",
                file="m.py",
                first_sha="s0",
                records=saturated_records,
            ),
            saturated_commits,
        ),
        1.0,
        single_owner,
    )
    assert saturated.total == pytest.approx(100.0)
    assert saturated.complexity == 1.0
    assert saturated.bug_density == 1.0

    moderate = risk_score(
        15,
        churn(
            FunctionLineage(
                id="l3",
                origin_name="run",
                name="run",
                qualname="run",
                file="m.py",
                first_sha="a",
                records=[make_record("a", 100, 100)],
            ),
            {"a": make_commit("a")},
        ),
        0.5,
        single_owner,
    )
    assert 0.0 < moderate.total < 100.0
    assert moderate.total > minimal.total
