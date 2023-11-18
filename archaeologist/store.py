"""SQLite persistence for analyses, lineages, records, nodes, and edges.

The schema is intentionally normalised enough to answer the three read
endpoints without recomputing history: lineage history comes from the records
table, file lookups from records joined to lineages, and the graph from the
nodes and edges tables.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import AnalysisNotFound, StoreError

if TYPE_CHECKING:
    from .analysis import AnalysisResult

LOGGER = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS analyses (
    id TEXT PRIMARY KEY,
    repo_path TEXT NOT NULL,
    head_sha TEXT NOT NULL,
    created_at TEXT NOT NULL,
    elapsed_ms REAL NOT NULL,
    max_commits INTEGER,
    commit_count INTEGER NOT NULL,
    function_count INTEGER NOT NULL,
    module_count INTEGER NOT NULL,
    lineage_count INTEGER NOT NULL,
    edge_count INTEGER NOT NULL,
    unparsable_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS commits (
    analysis_id TEXT NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    sha TEXT NOT NULL,
    parents TEXT NOT NULL,
    author_name TEXT NOT NULL,
    author_email TEXT NOT NULL,
    authored_at TEXT NOT NULL,
    subject TEXT NOT NULL,
    is_merge INTEGER NOT NULL,
    files_changed INTEGER NOT NULL,
    functions_touched INTEGER NOT NULL,
    PRIMARY KEY (analysis_id, sha)
);

CREATE TABLE IF NOT EXISTS lineages (
    analysis_id TEXT NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
    lineage_id TEXT NOT NULL,
    origin_name TEXT NOT NULL,
    name TEXT NOT NULL,
    qualname TEXT NOT NULL,
    file TEXT NOT NULL,
    first_sha TEXT NOT NULL,
    last_sha TEXT NOT NULL,
    active INTEGER NOT NULL,
    complexity INTEGER NOT NULL,
    touches INTEGER NOT NULL,
    lines_added INTEGER NOT NULL,
    lines_deleted INTEGER NOT NULL,
    churn_rate REAL NOT NULL,
    bug_density REAL NOT NULL,
    top_author TEXT NOT NULL,
    top_share REAL NOT NULL,
    herfindahl REAL NOT NULL,
    bus_factor INTEGER NOT NULL,
    entropy_norm REAL NOT NULL,
    risk REAL NOT NULL,
    PRIMARY KEY (analysis_id, lineage_id)
);

CREATE TABLE IF NOT EXISTS records (
    analysis_id TEXT NOT NULL,
    lineage_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    sha TEXT NOT NULL,
    file TEXT NOT NULL,
    name TEXT NOT NULL,
    qualname TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    complexity INTEGER NOT NULL,
    param_count INTEGER NOT NULL,
    calls TEXT NOT NULL,
    lines_added INTEGER NOT NULL,
    lines_deleted INTEGER NOT NULL,
    PRIMARY KEY (analysis_id, lineage_id, ordinal)
);

CREATE TABLE IF NOT EXISTS nodes (
    analysis_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    file TEXT NOT NULL,
    lineage_id TEXT NOT NULL DEFAULT '',
    risk REAL NOT NULL,
    degree INTEGER NOT NULL,
    score REAL NOT NULL,
    complexity INTEGER NOT NULL,
    churn_lines INTEGER NOT NULL,
    churn_commits INTEGER NOT NULL,
    bug_density REAL NOT NULL,
    author_risk REAL NOT NULL,
    PRIMARY KEY (analysis_id, node_id)
);

CREATE TABLE IF NOT EXISTS edges (
    analysis_id TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    kind TEXT NOT NULL,
    weight INTEGER NOT NULL,
    PRIMARY KEY (analysis_id, source, target, kind)
);

CREATE TABLE IF NOT EXISTS refactor_candidates (
    analysis_id TEXT NOT NULL,
    lineage_id TEXT NOT NULL,
    name TEXT NOT NULL,
    file TEXT NOT NULL,
    complexity INTEGER NOT NULL,
    touches INTEGER NOT NULL,
    author TEXT NOT NULL,
    risk REAL NOT NULL,
    PRIMARY KEY (analysis_id, lineage_id)
);

CREATE TABLE IF NOT EXISTS unparsable (
    analysis_id TEXT NOT NULL,
    sha TEXT NOT NULL,
    file TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (analysis_id, sha, file)
);

CREATE TABLE IF NOT EXISTS authors (
    analysis_id TEXT NOT NULL,
    email TEXT NOT NULL,
    name TEXT NOT NULL,
    commits INTEGER NOT NULL,
    share REAL NOT NULL,
    PRIMARY KEY (analysis_id, email)
);

CREATE INDEX IF NOT EXISTS idx_records_file ON records (analysis_id, file, sha);
CREATE INDEX IF NOT EXISTS idx_nodes_score ON nodes (analysis_id, score);
"""


class AnalysisStore:
    """Thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._connection = sqlite3.connect(self.path, check_same_thread=False)
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error as exc:
            raise StoreError(f"could not open database at {self.path}") from exc
        self._initialize()

    def _initialize(self) -> None:
        with self._lock, self._connection:
            try:
                self._connection.executescript(SCHEMA)
                row = self._connection.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
                if row is None:
                    self._connection.execute(
                        "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
                    )
            except sqlite3.Error as exc:
                raise StoreError("could not initialise the database schema") from exc

    @property
    def schema_version(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        return int(row["version"]) if row is not None else 0

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> AnalysisStore:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def save_analysis(self, result: AnalysisResult) -> None:
        """Persist one complete analysis in a single transaction."""

        history = result.history
        commits = history.commits
        nodes = result.graph.nodes
        module_count = sum(1 for node in nodes.values() if node.kind == "module")
        function_count = sum(1 for node in nodes.values() if node.kind == "function")
        author_counts = Counter(commit.author_email for commit in commits if not commit.is_merge)
        author_names = {commit.author_email: commit.author_name for commit in commits}
        total_author_commits = max(1, sum(author_counts.values()))

        with self._lock, self._connection:
            try:
                self._connection.execute(
                    """
                    INSERT INTO analyses (
                        id, repo_path, head_sha, created_at, elapsed_ms, max_commits,
                        commit_count, function_count, module_count, lineage_count,
                        edge_count, unparsable_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.id,
                        result.repo_path,
                        result.head_sha,
                        result.created_at,
                        result.elapsed_ms,
                        result.max_commits,
                        len(commits),
                        function_count,
                        module_count,
                        len(result.reports),
                        len(result.graph.edges),
                        len(history.unparsable),
                    ),
                )
                self._connection.executemany(
                    """
                    INSERT INTO commits (
                        analysis_id, ordinal, sha, parents, author_name, author_email,
                        authored_at, subject, is_merge, files_changed, functions_touched
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            result.id,
                            ordinal,
                            commit.sha,
                            " ".join(commit.parents),
                            commit.author_name,
                            commit.author_email,
                            commit.authored_at,
                            commit.subject,
                            int(commit.is_merge),
                            len(history.changed_files.get(commit.sha, ())),
                            len(history.records_by_sha.get(commit.sha, ())),
                        )
                        for ordinal, commit in enumerate(commits)
                    ],
                )
                self._connection.executemany(
                    """
                    INSERT INTO lineages (
                        analysis_id, lineage_id, origin_name, name, qualname, file,
                        first_sha, last_sha, active, complexity, touches, lines_added,
                        lines_deleted, churn_rate, bug_density, top_author, top_share,
                        herfindahl, bus_factor, entropy_norm, risk
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            result.id,
                            report.lineage.id,
                            report.lineage.origin_name,
                            report.lineage.name,
                            report.lineage.qualname,
                            report.lineage.file,
                            report.lineage.first_sha,
                            report.lineage.last_sha,
                            int(report.active),
                            report.complexity,
                            report.churn.touches,
                            report.churn.lines_added,
                            report.churn.lines_deleted,
                            round(report.churn.rate, 4),
                            round(report.bug_density, 4),
                            report.concentration.top_author,
                            round(report.concentration.top_share, 4),
                            round(report.concentration.herfindahl, 4),
                            report.concentration.bus_factor,
                            round(report.concentration.entropy_norm, 4),
                            report.risk.total,
                        )
                        for report in result.reports
                    ],
                )
                record_rows = []
                for report in result.reports:
                    for ordinal, record in enumerate(report.lineage.records):
                        record_rows.append(
                            (
                                result.id,
                                report.lineage.id,
                                ordinal,
                                record.sha,
                                record.file,
                                record.name,
                                record.qualname,
                                record.fingerprint,
                                record.start_line,
                                record.end_line,
                                record.complexity,
                                record.param_count,
                                json.dumps(list(record.calls)),
                                record.lines_added,
                                record.lines_deleted,
                            )
                        )
                self._connection.executemany(
                    """
                    INSERT INTO records (
                        analysis_id, lineage_id, ordinal, sha, file, name, qualname,
                        fingerprint, start_line, end_line, complexity, param_count,
                        calls, lines_added, lines_deleted
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    record_rows,
                )
                self._connection.executemany(
                    """
                    INSERT INTO nodes (
                        analysis_id, node_id, kind, label, file, lineage_id, risk,
                        degree, score, complexity, churn_lines, churn_commits,
                        bug_density, author_risk
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            result.id,
                            node.id,
                            node.kind,
                            node.label,
                            node.file,
                            node.lineage_id,
                            node.risk,
                            node.degree,
                            node.score,
                            node.complexity,
                            node.churn_lines,
                            node.churn_commits,
                            round(node.bug_density, 4),
                            round(node.author_risk, 4),
                        )
                        for node in nodes.values()
                    ],
                )
                self._connection.executemany(
                    """
                    INSERT INTO edges (analysis_id, source, target, kind, weight)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (result.id, edge.source, edge.target, edge.kind, edge.weight)
                        for edge in result.graph.edges
                    ],
                )
                self._connection.executemany(
                    """
                    INSERT INTO refactor_candidates (
                        analysis_id, lineage_id, name, file, complexity, touches, author, risk
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            result.id,
                            candidate.lineage_id,
                            candidate.name,
                            candidate.file,
                            candidate.complexity,
                            candidate.touches,
                            candidate.author,
                            candidate.risk,
                        )
                        for candidate in result.refactor_candidates
                    ],
                )
                self._connection.executemany(
                    """
                    INSERT INTO unparsable (analysis_id, sha, file, reason)
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        (result.id, item.sha, item.file, item.reason)
                        for item in history.unparsable
                    ],
                )
                self._connection.executemany(
                    """
                    INSERT INTO authors (analysis_id, email, name, commits, share)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            result.id,
                            email,
                            author_names.get(email, email),
                            count,
                            round(count / total_author_commits, 4),
                        )
                        for email, count in sorted(
                            author_counts.items(), key=lambda item: (-item[1], item[0])
                        )
                    ],
                )
            except sqlite3.Error as exc:
                raise StoreError("could not persist analysis", detail=str(exc)) from exc
        LOGGER.info("analysis_saved id=%s path=%s", result.id, self.path)

    def _analysis_row(self, analysis_id: str) -> sqlite3.Row:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM analyses WHERE id = ?", (analysis_id,)
            ).fetchone()
        if row is None:
            raise AnalysisNotFound(f"analysis {analysis_id} does not exist")
        return row

    @staticmethod
    def _stats(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "commits": row["commit_count"],
            "functions": row["function_count"],
            "modules": row["module_count"],
            "lineages": row["lineage_count"],
            "edges": row["edge_count"],
            "unparsable": row["unparsable_count"],
            "elapsed_ms": row["elapsed_ms"],
            "max_commits": row["max_commits"],
        }

    @staticmethod
    def _summary_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "repo_path": row["repo_path"],
            "head_sha": row["head_sha"],
            "created_at": row["created_at"],
            "stats": AnalysisStore._stats(row),
        }

    def summary(self, analysis_id: str) -> dict[str, Any]:
        return self._summary_row(self._analysis_row(analysis_id))

    def list_analyses(self, limit: int = 20) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM analyses ORDER BY created_at DESC, id DESC LIMIT ?", (bounded,)
            ).fetchall()
        return [self._summary_row(row) for row in rows]

    def detail(self, analysis_id: str) -> dict[str, Any]:
        row = self._analysis_row(analysis_id)
        with self._lock:
            timeline = self._connection.execute(
                "SELECT * FROM commits WHERE analysis_id = ? ORDER BY ordinal", (analysis_id,)
            ).fetchall()
            node_rows = self._connection.execute(
                "SELECT * FROM nodes WHERE analysis_id = ? ORDER BY node_id", (analysis_id,)
            ).fetchall()
            edge_rows = self._connection.execute(
                "SELECT * FROM edges WHERE analysis_id = ? ORDER BY source, target, kind",
                (analysis_id,),
            ).fetchall()
            hotspot_rows = self._connection.execute(
                """
                SELECT * FROM nodes
                WHERE analysis_id = ? AND risk > 0
                ORDER BY score DESC, risk DESC, label ASC
                LIMIT 20
                """,
                (analysis_id,),
            ).fetchall()
            candidate_rows = self._connection.execute(
                "SELECT * FROM refactor_candidates WHERE analysis_id = ? "
                "ORDER BY complexity DESC, file, name",
                (analysis_id,),
            ).fetchall()
            unparsable_rows = self._connection.execute(
                "SELECT sha, file, reason FROM unparsable WHERE analysis_id = ? ORDER BY file, sha",
                (analysis_id,),
            ).fetchall()
            author_rows = self._connection.execute(
                "SELECT email, name, commits, share FROM authors WHERE analysis_id = ? "
                "ORDER BY commits DESC, email",
                (analysis_id,),
            ).fetchall()

        payload = self._summary_row(row)
        payload.update(
            {
                "timeline": [
                    {
                        "sha": item["sha"],
                        "parents": item["parents"].split() if item["parents"] else [],
                        "author": item["author_name"],
                        "email": item["author_email"],
                        "authored_at": item["authored_at"],
                        "subject": item["subject"],
                        "is_merge": bool(item["is_merge"]),
                        "files_changed": item["files_changed"],
                        "functions_touched": item["functions_touched"],
                    }
                    for item in timeline
                ],
                "authors": [
                    {
                        "email": item["email"],
                        "name": item["name"],
                        "commits": item["commits"],
                        "share": item["share"],
                    }
                    for item in author_rows
                ],
                "nodes": [
                    {
                        "id": item["node_id"],
                        "kind": item["kind"],
                        "label": item["label"],
                        "file": item["file"],
                        "lineage_id": item["lineage_id"],
                        "risk": item["risk"],
                        "degree": item["degree"],
                    }
                    for item in node_rows
                ],
                "edges": [
                    {
                        "source": item["source"],
                        "target": item["target"],
                        "kind": item["kind"],
                        "weight": item["weight"],
                    }
                    for item in edge_rows
                ],
                "hotspots": [
                    {
                        "node_id": item["node_id"],
                        "kind": item["kind"],
                        "label": item["label"],
                        "file": item["file"],
                        "lineage_id": item["lineage_id"],
                        "risk": item["risk"],
                        "degree": item["degree"],
                        "score": item["score"],
                        "complexity": item["complexity"],
                        "churn_lines": item["churn_lines"],
                        "churn_commits": item["churn_commits"],
                        "bug_density": item["bug_density"],
                        "author_risk": item["author_risk"],
                    }
                    for item in hotspot_rows
                ],
                "refactor_candidates": [
                    {
                        "lineage_id": item["lineage_id"],
                        "name": item["name"],
                        "file": item["file"],
                        "complexity": item["complexity"],
                        "touches": item["touches"],
                        "author": item["author"],
                        "risk": item["risk"],
                    }
                    for item in candidate_rows
                ],
                "unparsable": [
                    {"sha": item["sha"], "file": item["file"], "reason": item["reason"]}
                    for item in unparsable_rows
                ],
            }
        )
        return payload

    def file_functions(self, analysis_id: str, path: str) -> list[dict[str, Any]]:
        row = self._analysis_row(analysis_id)
        head_sha = row["head_sha"]
        with self._lock:
            records = self._connection.execute(
                """
                SELECT r.lineage_id, r.name, r.qualname, r.file, r.start_line,
                       r.end_line, r.complexity, r.sha, r.lines_added, r.lines_deleted,
                       l.risk, l.touches, l.top_author, l.active
                FROM records r
                JOIN lineages l
                  ON l.analysis_id = r.analysis_id AND l.lineage_id = r.lineage_id
                WHERE r.analysis_id = ? AND r.file = ? AND r.sha = ?
                ORDER BY r.start_line, r.name
                """,
                (analysis_id, path, head_sha),
            ).fetchall()
        return [
            {
                "lineage_id": item["lineage_id"],
                "name": item["name"],
                "qualname": item["qualname"],
                "file": item["file"],
                "start_line": item["start_line"],
                "end_line": item["end_line"],
                "complexity": item["complexity"],
                "risk": item["risk"],
                "touches": item["touches"],
                "top_author": item["top_author"],
                "active": bool(item["active"]),
            }
            for item in records
        ]

    def lineage_detail(self, analysis_id: str, lineage_id: str) -> dict[str, Any]:
        self._analysis_row(analysis_id)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM lineages WHERE analysis_id = ? AND lineage_id = ?",
                (analysis_id, lineage_id),
            ).fetchone()
            records = self._connection.execute(
                """
                SELECT ordinal, sha, file, name, qualname, fingerprint, start_line,
                       end_line, complexity, param_count, calls, lines_added, lines_deleted
                FROM records
                WHERE analysis_id = ? AND lineage_id = ?
                ORDER BY ordinal
                """,
                (analysis_id, lineage_id),
            ).fetchall()
        if row is None:
            raise AnalysisNotFound(f"lineage {lineage_id} does not exist in analysis {analysis_id}")

        history = [
            {
                "ordinal": item["ordinal"],
                "sha": item["sha"],
                "file": item["file"],
                "name": item["name"],
                "qualname": item["qualname"],
                "fingerprint": item["fingerprint"],
                "start_line": item["start_line"],
                "end_line": item["end_line"],
                "complexity": item["complexity"],
                "param_count": item["param_count"],
                "calls": json.loads(item["calls"]),
                "lines_added": item["lines_added"],
                "lines_deleted": item["lines_deleted"],
            }
            for item in records
        ]
        events: list[dict[str, str]] = []
        previous: dict[str, Any] | None = None
        for record in history:
            if previous is not None:
                if record["name"] != previous["name"]:
                    events.append(
                        {
                            "sha": record["sha"],
                            "kind": "rename",
                            "before": previous["name"],
                            "after": record["name"],
                        }
                    )
                if record["file"] != previous["file"]:
                    events.append(
                        {
                            "sha": record["sha"],
                            "kind": "move",
                            "before": previous["file"],
                            "after": record["file"],
                        }
                    )
            previous = record

        return {
            "analysis_id": analysis_id,
            "lineage_id": row["lineage_id"],
            "origin_name": row["origin_name"],
            "name": row["name"],
            "qualname": row["qualname"],
            "file": row["file"],
            "first_sha": row["first_sha"],
            "last_sha": row["last_sha"],
            "active": bool(row["active"]),
            "metrics": {
                "complexity": row["complexity"],
                "touches": row["touches"],
                "lines_added": row["lines_added"],
                "lines_deleted": row["lines_deleted"],
                "churn_rate": row["churn_rate"],
                "bug_density": row["bug_density"],
                "top_author": row["top_author"],
                "top_share": row["top_share"],
                "herfindahl": row["herfindahl"],
                "bus_factor": row["bus_factor"],
                "entropy_norm": row["entropy_norm"],
                "risk": row["risk"],
            },
            "events": events,
            "records": history,
        }
