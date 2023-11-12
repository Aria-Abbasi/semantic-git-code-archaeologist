"""Module and function dependency graph with hotspot ranking.

Nodes are modules (Python files) and function lineages. Edges carry the
dependency kind so the UI can explain why two nodes are connected:

* import - a module imports another module in the repository;
* call   - a function calls a function resolved by name in the repository;
* co-change - two modules changed in the same commit at least three times.
"""
from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from .models import FunctionLineage, History, ImportRef

LOGGER = logging.getLogger(__name__)

COCHANGE_MIN_SHARED = 3
COCHANGE_FILE_LIMIT = 60
REFACTOR_MIN_COMPLEXITY = 8
REFACTOR_MAX_TOUCHES = 2


@dataclass(frozen=True)
class NodeMetrics:
    """Per-lineage numbers needed by the graph and the refactor ranking."""

    lineage_id: str
    name: str
    file: str
    risk: float
    complexity: int
    churn_lines: int
    churn_commits: int
    bug_density: float
    author_risk: float
    bus_factor: int
    top_author: str


@dataclass
class GraphNode:
    """One drawable node in the dependency graph."""

    id: str
    kind: str
    label: str
    file: str
    lineage_id: str
    risk: float = 0.0
    degree: int = 0
    score: float = 0.0
    complexity: int = 0
    churn_lines: int = 0
    churn_commits: int = 0
    bug_density: float = 0.0
    author_risk: float = 0.0


@dataclass(frozen=True)
class GraphEdge:
    source: str
    target: str
    kind: str
    weight: int


@dataclass(frozen=True)
class RefactorCandidate:
    """High complexity, low churn, single owner: safe to simplify."""

    lineage_id: str
    name: str
    file: str
    complexity: int
    touches: int
    author: str
    risk: float


@dataclass
class DependencyGraph:
    nodes: dict[str, GraphNode]
    edges: tuple[GraphEdge, ...]
    adjacency: dict[str, tuple[str, ...]]

    def degree(self, node_id: str) -> int:
        return len(self.adjacency.get(node_id, ()))

    @property
    def function_nodes(self) -> tuple[GraphNode, ...]:
        return tuple(node for node in self.nodes.values() if node.kind == "function")


def _module_candidates(parts: list[str]) -> tuple[str, str]:
    joined = "/".join(part for part in parts if part)
    return f"{joined}.py", f"{joined}/__init__.py"


def resolve_import(importer: str, ref: ImportRef, known_modules: set[str]) -> tuple[str, ...]:
    """Resolve one import reference to zero or more repository module paths."""

    base: list[str] = []
    if ref.level:
        base = list(PurePosixPath(importer).parts[:-1])
        drop = ref.level - 1
        base = base[: max(0, len(base) - drop)]
    module_parts = [segment for segment in ref.module.split(".") if segment]
    parts = base + module_parts
    resolved: list[str] = []

    if parts:
        for candidate in _module_candidates(parts):
            if candidate in known_modules:
                resolved.append(candidate)
    for name in ref.names:
        extended = parts + [name]
        for candidate in _module_candidates(extended):
            if candidate in known_modules and candidate not in resolved:
                resolved.append(candidate)
    return tuple(resolved)


def _latest_by_lineage(lines: list[FunctionLineage]) -> dict[str, FunctionLineage]:
    return {lineage.id: lineage for lineage in lines}


def build_graph(
    history: History,
    metrics: dict[str, NodeMetrics],
) -> DependencyGraph:
    """Construct the dependency graph for the repository state at HEAD."""

    module_paths = {module.path for module in history.head_modules if module.is_parsable}
    nodes: dict[str, GraphNode] = {}

    function_nodes: dict[str, GraphNode] = {}
    for lineage_id, node_metrics in metrics.items():
        if node_metrics.file not in module_paths:
            continue
        node = GraphNode(
            id=f"fn:{lineage_id}",
            kind="function",
            label=node_metrics.name,
            file=node_metrics.file,
            lineage_id=lineage_id,
            risk=node_metrics.risk,
            complexity=node_metrics.complexity,
            churn_lines=node_metrics.churn_lines,
            churn_commits=node_metrics.churn_commits,
            bug_density=node_metrics.bug_density,
            author_risk=node_metrics.author_risk,
        )
        nodes[node.id] = node
        function_nodes[lineage_id] = node

    module_metrics: dict[str, list[NodeMetrics]] = defaultdict(list)
    for node_metrics in metrics.values():
        module_metrics[node_metrics.file].append(node_metrics)

    for path in sorted(module_paths):
        owned = module_metrics.get(path, [])
        nodes[f"module:{path}"] = GraphNode(
            id=f"module:{path}",
            kind="module",
            label=path,
            file=path,
            lineage_id="",
            risk=max((item.risk for item in owned), default=0.0),
            complexity=max((item.complexity for item in owned), default=0),
            churn_lines=sum(item.churn_lines for item in owned),
            churn_commits=sum(item.churn_commits for item in owned),
            bug_density=max((item.bug_density for item in owned), default=0.0),
            author_risk=max((item.author_risk for item in owned), default=0.0),
        )

    edge_weights: Counter[tuple[str, str, str]] = Counter()

    for module in history.head_modules:
        if not module.is_parsable:
            continue
        source_id = f"module:{module.path}"
        for ref in module.imports:
            for target_path in resolve_import(module.path, ref, module_paths):
                if target_path == module.path:
                    continue
                edge_weights[(source_id, f"module:{target_path}", "import")] += 1

    by_name: dict[str, list[GraphNode]] = defaultdict(list)
    for node in function_nodes.values():
        by_name[node.label].append(node)
    for candidates in by_name.values():
        candidates.sort(key=lambda item: (item.file, item.id))

    for record in history.head_records:
        source = nodes.get(f"fn:{record.lineage_id}")
        if source is None:
            continue
        for call in record.calls:
            candidates = [node for node in by_name.get(call, []) if node.id != source.id]
            if not candidates:
                continue
            same_file = [node for node in candidates if node.file == record.file]
            target = same_file[0] if same_file else (candidates[0] if len(candidates) == 1 else None)
            if target is None:
                continue
            edge_weights[(source.id, target.id, "call")] += 1

    cochange: Counter[tuple[str, str]] = Counter()
    for commit in history.commits:
        if commit.is_merge:
            continue
        changed = sorted({path for path in history.changed_files.get(commit.sha, ()) if path in module_paths})
        if len(changed) < 2 or len(changed) > COCHANGE_FILE_LIMIT:
            continue
        for left in range(len(changed)):
            for right in range(left + 1, len(changed)):
                cochange[(changed[left], changed[right])] += 1
    for (left, right), count in sorted(cochange.items()):
        if count < COCHANGE_MIN_SHARED:
            continue
        edge_weights[(f"module:{left}", f"module:{right}", "co-change")] += count

    edges = tuple(
        GraphEdge(source=source, target=target, kind=kind, weight=weight)
        for (source, target, kind), weight in sorted(edge_weights.items())
        if source in nodes and target in nodes
    )

    adjacency: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        adjacency[edge.source].add(edge.target)
        adjacency[edge.target].add(edge.source)
    for node in nodes.values():
        node.degree = len(adjacency.get(node.id, ()))
        node.score = round(node.risk * math.log1p(node.degree), 2)

    graph = DependencyGraph(
        nodes=nodes,
        edges=edges,
        adjacency={node_id: tuple(sorted(neighbours)) for node_id, neighbours in adjacency.items()},
    )
    LOGGER.info(
        "graph_built modules=%d functions=%d edges=%d",
        sum(1 for node in nodes.values() if node.kind == "module"),
        sum(1 for node in nodes.values() if node.kind == "function"),
        len(edges),
    )
    return graph


def hotspots(graph: DependencyGraph, top: int = 20) -> tuple[GraphNode, ...]:
    """Rank nodes by risk weighted by connectivity: risk * log1p(degree)."""

    ranked = sorted(
        graph.nodes.values(),
        key=lambda node: (-node.score, -node.risk, node.kind, node.label, node.id),
    )
    return tuple(ranked[: max(0, top)])


def refactor_candidates(
    metrics: dict[str, NodeMetrics],
    *,
    min_complexity: int = REFACTOR_MIN_COMPLEXITY,
    max_touches: int = REFACTOR_MAX_TOUCHES,
) -> tuple[RefactorCandidate, ...]:
    """High complexity, low churn and a single owner: cheap to simplify safely."""

    candidates = [
        RefactorCandidate(
            lineage_id=item.lineage_id,
            name=item.name,
            file=item.file,
            complexity=item.complexity,
            touches=item.churn_commits,
            author=item.top_author,
            risk=item.risk,
        )
        for item in metrics.values()
        if item.complexity >= min_complexity
        and item.churn_commits <= max_touches
        and item.bus_factor == 1
        and bool(item.top_author)
    ]
    candidates.sort(key=lambda item: (-item.complexity, item.file, item.name))
    return tuple(candidates)
