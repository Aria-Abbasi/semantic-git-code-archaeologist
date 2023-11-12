"""End-to-end orchestration: walk history, score lineages, build the graph."""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .ast_tracker import MAX_FILE_BYTES, walk_history
from .graph import (
    DependencyGraph,
    GraphNode,
    NodeMetrics,
    RefactorCandidate,
    build_graph,
    hotspots,
    refactor_candidates,
)
from .models import FunctionLineage, History
from .risk_metrics import (
    AuthorConcentration,
    AuthorShare,
    ChurnStats,
    RiskScore,
    author_concentration,
    bug_fix_density,
    churn,
    risk_score,
    touching_commits,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_HISTORY_DEPTH = 500


@dataclass(frozen=True)
class LineageReport:
    """A lineage plus every risk component computed for it."""

    lineage: FunctionLineage
    complexity: int
    churn: ChurnStats
    bug_density: float
    concentration: AuthorConcentration
    risk: RiskScore
    active: bool


@dataclass(frozen=True)
class AnalysisResult:
    """Everything an analysis produces before it is persisted."""

    id: str
    repo_path: str
    head_sha: str
    created_at: str
    elapsed_ms: float
    max_commits: int | None
    history: History
    reports: tuple[LineageReport, ...]
    metrics: dict[str, NodeMetrics]
    graph: DependencyGraph
    hotspots: tuple[GraphNode, ...]
    refactor_candidates: tuple[RefactorCandidate, ...]
    authors: tuple[AuthorShare, ...]


def analyze_repository(
    repo_path: str | Path,
    *,
    max_commits: int | None = DEFAULT_HISTORY_DEPTH,
    top: int = 20,
    max_file_bytes: int = MAX_FILE_BYTES,
    workers: int = 4,
) -> AnalysisResult:
    """Run a complete analysis of one repository working tree."""

    started = time.perf_counter()
    history = walk_history(
        repo_path,
        max_commits=max_commits,
        max_file_bytes=max_file_bytes,
        workers=workers,
    )
    commits_by_sha = history.commits_by_sha
    reports: list[LineageReport] = []

    for lineage in history.lineages:
        committed = touching_commits(lineage, commits_by_sha)
        lineage_complexity = lineage.complexity
        churn_stats = churn(lineage, commits_by_sha)
        density = bug_fix_density(lineage, commits_by_sha)
        concentration = author_concentration(committed)
        risk = risk_score(lineage_complexity, churn_stats, density, concentration)
        reports.append(
            LineageReport(
                lineage=lineage,
                complexity=lineage_complexity,
                churn=churn_stats,
                bug_density=density,
                concentration=concentration,
                risk=risk,
                active=lineage.last_sha == history.head_sha,
            )
        )

    metrics: dict[str, NodeMetrics] = {}
    for report in reports:
        if not report.active:
            continue
        lineage = report.lineage
        metrics[lineage.id] = NodeMetrics(
            lineage_id=lineage.id,
            name=lineage.name,
            file=lineage.file,
            risk=report.risk.total,
            complexity=report.complexity,
            churn_lines=report.churn.lines_changed,
            churn_commits=report.churn.touches,
            bug_density=report.bug_density,
            author_risk=report.risk.concentration,
            bus_factor=report.concentration.bus_factor,
            top_author=report.concentration.top_author,
        )

    graph = build_graph(history, metrics)
    active_commits = [commit for commit in history.commits if not commit.is_merge]
    authors = author_concentration(active_commits).authors
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    result = AnalysisResult(
        id=uuid.uuid4().hex[:16],
        repo_path=str(history.repo),
        head_sha=history.head_sha,
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        elapsed_ms=elapsed_ms,
        max_commits=max_commits,
        history=history,
        reports=tuple(reports),
        metrics=metrics,
        graph=graph,
        hotspots=hotspots(graph, top),
        refactor_candidates=refactor_candidates(metrics),
        authors=authors,
    )
    LOGGER.info(
        "analysis_complete id=%s repo=%s commits=%d lineages=%d hotspots=%d elapsed_ms=%.1f",
        result.id,
        result.repo_path,
        len(history.commits),
        len(reports),
        len(result.hotspots),
        elapsed_ms,
    )
    return result
