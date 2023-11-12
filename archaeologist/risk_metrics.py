"""Risk scoring for persisted function lineages.

The four components are intentionally simple and auditable. Each one is
normalised into 0..1 before weighting, so the final score is bounded by
0..100 regardless of repository size. See README for a worked example.
"""
from __future__ import annotations

import ast
import math
import re
from collections import Counter
from dataclasses import dataclass

from .models import CommitInfo, FunctionLineage, FunctionRecord

COMPLEXITY_WEIGHT = 40.0
CHURN_WEIGHT = 25.0
BUG_WEIGHT = 20.0
CONCENTRATION_WEIGHT = 15.0

#: Complexity at or above this value is treated as maximally risky.
COMPLEXITY_CEILING = 30.0
#: Changed lines at or above this value are treated as maximally churny.
CHURN_LINE_CEILING = 1000.0
#: Commit touches at or above this value are treated as maximally churny.
CHURN_COMMIT_CEILING = 20.0

BUG_FIX_PATTERN = re.compile(r"\b(fix|bug|hotfix|revert|regression|patch)\b", re.IGNORECASE)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def cyclomatic_complexity(node: ast.AST) -> int:
    """Count 1 + decision points inside one function body.

    Counted: if, for, async for, while, every except handler, every extra
    operand of a boolean operator, every comprehension if clause and every
    match case. Assertions, with blocks and try/finally do not add a decision
    point. Nested function and class bodies are not attributed to the parent.
    """

    total = 1
    body = getattr(node, "body", None)
    stack: list[ast.AST] = list(body) if isinstance(body, list) else list(ast.iter_child_nodes(node))
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(current, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
            total += 1
        elif isinstance(current, ast.BoolOp):
            total += max(0, len(current.values) - 1)
        elif isinstance(current, ast.comprehension):
            total += len(current.ifs)
        elif isinstance(current, ast.Match):
            total += len(current.cases)
        stack.extend(ast.iter_child_nodes(current))
    return total


@dataclass(frozen=True)
class ChurnStats:
    """How often and how heavily a function changed."""

    touches: int
    lines_added: int
    lines_deleted: int
    rate: float

    @property
    def lines_changed(self) -> int:
        return self.lines_added + self.lines_deleted


@dataclass(frozen=True)
class AuthorShare:
    """One author contribution to a function lineage."""

    email: str
    name: str
    touches: int
    share: float


@dataclass(frozen=True)
class AuthorConcentration:
    """Ownership statistics over the commits that touched a lineage."""

    authors: tuple[AuthorShare, ...]
    top_author: str
    top_share: float
    herfindahl: float
    bus_factor: int
    entropy_norm: float


@dataclass(frozen=True)
class RiskScore:
    """Weighted risk with every component kept for explanation."""

    total: float
    complexity: float
    churn: float
    bug_density: float
    concentration: float


def changing_records(lineage: FunctionLineage) -> list[FunctionRecord]:
    """Revisions that created, edited, renamed or moved the function.

    A lineage has one record per walked commit while the function exists. A
    revision whose body is byte-identical to its predecessor is not a touch:
    counting it would make an untouched helper look as churny as its caller.
    """

    changed: list[FunctionRecord] = []
    previous: FunctionRecord | None = None
    for record in lineage.records:
        if previous is None:
            changed.append(record)
        elif (
            record.lines_added
            or record.lines_deleted
            or record.file != previous.file
            or record.name != previous.name
        ):
            changed.append(record)
        previous = record
    return changed


def touching_commits(
    lineage: FunctionLineage,
    commits_by_sha: dict[str, CommitInfo],
    *,
    include_merges: bool = False,
) -> list[CommitInfo]:
    """Commits that actually edited the lineage, merge commits excluded by default."""

    seen: list[CommitInfo] = []
    for record in changing_records(lineage):
        commit = commits_by_sha.get(record.sha)
        if commit is None:
            continue
        if commit.is_merge and not include_merges:
            continue
        if commit not in seen:
            seen.append(commit)
    return seen


def churn(
    lineage: FunctionLineage,
    commits_by_sha: dict[str, CommitInfo],
    *,
    include_merges: bool = False,
) -> ChurnStats:
    """Aggregate per-revision line deltas into churn statistics.

    The line counts come from a line level diff of the function body between
    consecutive revisions. Git numstat is file granular, so this is the finest
    granularity available for a single function.
    """

    touches = 0
    added = 0
    deleted = 0
    for record in lineage.records:
        commit = commits_by_sha.get(record.sha)
        if commit is None or (commit.is_merge and not include_merges):
            continue
        added += record.lines_added
        deleted += record.lines_deleted
    for _commit in touching_commits(lineage, commits_by_sha, include_merges=include_merges):
        touches += 1
    rate = (added + deleted) / touches if touches else 0.0
    return ChurnStats(touches=touches, lines_added=added, lines_deleted=deleted, rate=rate)


def bug_fix_density(
    lineage: FunctionLineage,
    commits_by_sha: dict[str, CommitInfo],
) -> float:
    """Fraction of non-merge touching commits whose subject names a defect."""

    commits = touching_commits(lineage, commits_by_sha)
    if not commits:
        return 0.0
    hits = sum(1 for commit in commits if BUG_FIX_PATTERN.search(commit.subject))
    return hits / len(commits)


def author_concentration(commits: list[CommitInfo]) -> AuthorConcentration:
    """Ownership shape over a set of commits: shares, HHI, entropy, bus factor."""

    if not commits:
        return AuthorConcentration(
            authors=(),
            top_author="",
            top_share=0.0,
            herfindahl=0.0,
            bus_factor=0,
            entropy_norm=0.0,
        )

    counts: Counter[str] = Counter(commit.author_email for commit in commits)
    names: dict[str, str] = {}
    for commit in commits:
        names.setdefault(commit.author_email, commit.author_name)

    total = len(commits)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    authors = tuple(
        AuthorShare(email=email, name=names[email], touches=count, share=count / total)
        for email, count in ordered
    )
    shares = [count / total for count in counts.values()]
    top_author = ordered[0][0]
    top_share = ordered[0][1] / total
    herfindahl = sum(share * share for share in shares)
    entropy = -sum(share * math.log(share) for share in shares if share > 0)
    entropy_norm = entropy / math.log(len(shares)) if len(shares) > 1 else 0.0

    covered = 0.0
    bus_factor = 0
    for _email, count in ordered:
        covered += count / total
        bus_factor += 1
        if covered >= 0.5:
            break

    return AuthorConcentration(
        authors=authors,
        top_author=top_author,
        top_share=top_share,
        herfindahl=herfindahl,
        bus_factor=bus_factor,
        entropy_norm=entropy_norm,
    )


def risk_score(
    complexity: int,
    churn_stats: ChurnStats,
    bug_density: float,
    concentration: AuthorConcentration,
) -> RiskScore:
    """Weighted, documented risk in 0..100.

    complexity_norm saturates at cyclomatic complexity 30. churn_norm mixes
    changed lines (60 percent, saturating at 1000) with commit touches
    (40 percent, saturating at 20). Author concentration contributes the share
    of risk not explained by diversity: 1 - normalised Shannon entropy.
    """

    complexity_norm = _clamp((max(complexity, 1) - 1.0) / (COMPLEXITY_CEILING - 1.0))
    line_norm = _clamp(math.log1p(churn_stats.lines_changed) / math.log1p(CHURN_LINE_CEILING))
    commit_norm = _clamp(churn_stats.touches / CHURN_COMMIT_CEILING)
    churn_norm = 0.6 * line_norm + 0.4 * commit_norm
    density = _clamp(bug_density)
    concentration_risk = _clamp(1.0 - concentration.entropy_norm)

    total = (
        COMPLEXITY_WEIGHT * complexity_norm
        + CHURN_WEIGHT * churn_norm
        + BUG_WEIGHT * density
        + CONCENTRATION_WEIGHT * concentration_risk
    )
    return RiskScore(
        total=round(_clamp(total, 0.0, 100.0), 2),
        complexity=round(complexity_norm, 4),
        churn=round(churn_norm, 4),
        bug_density=round(density, 4),
        concentration=round(concentration_risk, 4),
    )
