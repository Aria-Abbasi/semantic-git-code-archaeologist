"""Fingerprint, parsing, revision walk, and lineage linking tests."""
from __future__ import annotations

import ast
import textwrap

from archaeologist.ast_tracker import fingerprint, parse_module, walk_history


def parse_function(source: str) -> ast.FunctionDef:
    node = ast.parse(textwrap.dedent(source)).body[0]
    assert isinstance(node, ast.FunctionDef)
    return node


def test_fingerprint_ignores_renamed_locals_docstrings_and_annotations() -> None:
    before = parse_function(
        """
        def total(values, scale=1):
            result = 0
            for value in values:
                result += value
            return result * scale
        """
    )
    after = parse_function(
        '''
        def total(items, scale: int = 4) -> int:
            """Add every item and scale the result."""
            outcome = 0
            for item in items:
                outcome += item
            return outcome * scale
        '''
    )
    assert fingerprint(before) == fingerprint(after)


def test_fingerprint_tracks_structural_changes_not_literal_values() -> None:
    original = parse_function(
        """
        def total(values):
            return 1
        """
    )
    literal_edit = parse_function(
        """
        def total(values):
            return 12
        """
    )
    structural_edit = parse_function(
        """
        def total(values):
            if not values:
                return 0
            return len(values)
        """
    )
    assert fingerprint(original) == fingerprint(literal_edit)
    assert fingerprint(original) != fingerprint(structural_edit)


def test_parse_module_collects_nested_functions_imports_and_calls() -> None:
    source = textwrap.dedent(
        """
        import os

        from .core import helper


        class Box:
            def method(self, value):
                def inner(item):
                    return item
                return inner(value)
        """
    )
    module = parse_module(source, "pkg/box.py", "a" * 40)
    assert module.error == ""
    assert [record.qualname for record in module.functions] == [
        "Box.method",
        "Box.method.inner",
    ]
    assert {reference.module for reference in module.imports} == {"os", "core"}
    assert module.functions[0].calls == ("inner",)
    assert module.functions[0].param_count == 2


def test_parse_module_records_syntax_error_instead_of_raising() -> None:
    module = parse_module("def broken(:\n    return 1\n", "broken.py", "a" * 40)
    assert module.is_parsable is False
    assert module.error.startswith("SyntaxError")
    assert module.functions == ()


def test_walk_history_is_deterministic(git_repo) -> None:
    repo = git_repo()
    repo.write("core.py", "def alpha(value):\n    return value + 1\n")
    repo.commit("feat: add alpha")
    repo.write(
        "core.py",
        "def alpha(value):\n    return value + 1\n\n"
        "def beta(values):\n    return [value for value in values if value]\n",
    )
    repo.commit("feat: add beta")

    first = walk_history(repo.path)
    second = walk_history(repo.path)
    assert first.head_sha == second.head_sha
    assert [lineage.id for lineage in first.lineages] == [lineage.id for lineage in second.lineages]
    assert all(record.lineage_id for lineage in first.lineages for record in lineage.records)


def test_rename_and_move_preserves_one_lineage(git_repo) -> None:
    repo = git_repo()
    compute_body = textwrap.dedent(
        """
        def compute(values):
            total = 0
            for value in values:
                total += value
            return total
        """
    ).strip()
    repo.write("src/alpha.py", compute_body + "\n")
    repo.commit("feat: add compute")

    renamed = compute_body.replace("def compute", "def aggregate")
    repo.write("src/beta.py", renamed + "\n")
    repo.remove("src/alpha.py")
    repo.commit("refactor: rename compute to aggregate")

    report = textwrap.dedent(
        """

        def report(values):
            return "count=" + str(len(values))
        """
    )
    repo.write("src/gamma.py", renamed + report)
    repo.remove("src/beta.py")
    repo.commit("refactor: move aggregate beside report")

    history = walk_history(repo.path)
    matching = [lineage for lineage in history.lineages if lineage.origin_name == "compute"]
    assert len(matching) == 1
    lineage = matching[0]
    assert lineage.name == "aggregate"
    assert lineage.file == "src/gamma.py"
    assert len(lineage.records) == 3
    assert [event.after for event in lineage.renames] == ["aggregate"]
    assert [event.after for event in lineage.moves] == ["src/beta.py", "src/gamma.py"]
    unrelated = [lineage for lineage in history.lineages if lineage.name == "report"]
    assert len(unrelated) == 1
    assert unrelated[0].id != lineage.id
    assert len(unrelated[0].records) == 1


def test_signature_change_creates_a_new_lineage(git_repo) -> None:
    repo = git_repo()
    repo.write("core.py", "def compute(value):\n    return value * 2\n")
    repo.commit("feat: add compute")
    repo.write("core.py", "def compute(value, factor):\n    return value * factor\n")
    repo.commit("refactor: give compute an explicit factor")

    history = walk_history(repo.path)
    matching = [lineage for lineage in history.lineages if lineage.name == "compute"]
    assert len(matching) == 2
    assert {len(lineage.records) for lineage in matching} == {1}
    assert len({lineage.id for lineage in matching}) == 2


def test_docstring_only_change_keeps_lineage_and_records_churn(git_repo) -> None:
    repo = git_repo()
    repo.write("core.py", "def compute(value):\n    return value * 2\n")
    repo.commit("feat: add compute")
    repo.write(
        "core.py",
        'def compute(value):\n    """Double one value."""\n    return value * 2\n',
    )
    repo.commit("docs: describe compute")

    history = walk_history(repo.path)
    matching = [lineage for lineage in history.lineages if lineage.name == "compute"]
    assert len(matching) == 1
    lineage = matching[0]
    assert len(lineage.records) == 2
    assert lineage.records[1].lines_added == 1
    assert lineage.records[1].lines_deleted == 0
