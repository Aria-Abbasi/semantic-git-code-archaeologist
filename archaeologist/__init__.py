"""Structural history forensics for Python repositories."""

from .analysis import AnalysisResult, LineageReport, analyze_repository
from .ast_tracker import fingerprint, iter_revisions, token_jaccard, walk_history
from .errors import (
    AnalysisFailed,
    AnalysisNotFound,
    ArchaeologistError,
    ConfigurationError,
    GitCommandError,
    InvalidFileQuery,
    InvalidRepositoryPath,
    NoHistoryError,
    NotAGitRepository,
    PathNotAllowed,
    RepositoryNotFound,
    StoreError,
)
from .graph import DependencyGraph, GraphEdge, GraphNode, NodeMetrics, build_graph, hotspots
from .models import CommitInfo, FunctionLineage, FunctionRecord, History
from .risk_metrics import (
    AuthorConcentration,
    AuthorShare,
    ChurnStats,
    RiskScore,
    author_concentration,
    bug_fix_density,
    churn,
    cyclomatic_complexity,
    risk_score,
)
from .store import AnalysisStore

__version__ = "1.0.0"

__all__ = [
    "AnalysisFailed",
    "AnalysisNotFound",
    "AnalysisResult",
    "AnalysisStore",
    "ArchaeologistError",
    "AuthorConcentration",
    "AuthorShare",
    "ChurnStats",
    "CommitInfo",
    "ConfigurationError",
    "DependencyGraph",
    "FunctionLineage",
    "FunctionRecord",
    "GitCommandError",
    "GraphEdge",
    "GraphNode",
    "History",
    "InvalidFileQuery",
    "InvalidRepositoryPath",
    "LineageReport",
    "NoHistoryError",
    "NodeMetrics",
    "NotAGitRepository",
    "PathNotAllowed",
    "RepositoryNotFound",
    "RiskScore",
    "StoreError",
    "__version__",
    "analyze_repository",
    "author_concentration",
    "bug_fix_density",
    "build_graph",
    "churn",
    "cyclomatic_complexity",
    "fingerprint",
    "hotspots",
    "iter_revisions",
    "risk_score",
    "token_jaccard",
    "walk_history",
]
