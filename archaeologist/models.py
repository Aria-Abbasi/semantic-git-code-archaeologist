"""Value objects shared by the tracker, metrics, graph builder, and store.

Records are intentionally plain dataclasses: they are created thousands of
times per analysis and are converted to database rows at the boundary.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class CommitInfo:
    """One commit from git log with the fields the metrics need."""

    sha: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: str
    subject: str

    @property
    def is_merge(self) -> bool:
        return len(self.parents) > 1


@dataclass(frozen=True)
class ImportRef:
    """A module level import, kept unresolved until graph construction."""

    module: str
    level: int = 0
    names: tuple[str, ...] = ()

    @property
    def dotted(self) -> str:
        return "." * self.level + self.module


@dataclass
class FunctionRecord:
    """A function as it existed in exactly one revision of one file."""

    sha: str
    file: str
    name: str
    qualname: str
    fingerprint: str
    start_line: int
    end_line: int
    complexity: int
    param_count: int
    param_names: tuple[str, ...]
    calls: tuple[str, ...]
    source_lines: tuple[str, ...] = ()
    tokens: tuple[str, ...] = ()
    lines_added: int = 0
    lines_deleted: int = 0
    lineage_id: str = ""

    @property
    def line_count(self) -> int:
        return self.end_line - self.start_line + 1

    @property
    def key(self) -> str:
        return f"{self.sha}:{self.file}:{self.qualname}:{self.start_line}"


@dataclass(frozen=True)
class ParsedModule:
    """The functions and imports recovered from one file at one commit."""

    sha: str
    path: str
    imports: tuple[ImportRef, ...]
    functions: tuple[FunctionRecord, ...]
    error: str = ""

    @property
    def is_parsable(self) -> bool:
        return not self.error


@dataclass(frozen=True)
class UnparsableFile:
    """A Python file that could not be parsed, recorded instead of crashing."""

    sha: str
    file: str
    reason: str


@dataclass(frozen=True)
class LineageEvent:
    """A rename or file move observed while following one function."""

    sha: str
    field: str
    before: str
    after: str


@dataclass
class FunctionLineage:
    """Every revision of one function identity, oldest first."""

    id: str
    origin_name: str
    name: str
    qualname: str
    file: str
    first_sha: str
    records: list[FunctionRecord] = field(default_factory=list)
    renames: list[LineageEvent] = field(default_factory=list)
    moves: list[LineageEvent] = field(default_factory=list)

    @property
    def last_record(self) -> FunctionRecord:
        return self.records[-1]

    @property
    def last_sha(self) -> str:
        return self.records[-1].sha

    @property
    def complexity(self) -> int:
        return max((record.complexity for record in self.records), default=0)

    @property
    def commit_shas(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(record.sha for record in self.records))

    def extend(self, record: FunctionRecord) -> None:
        self.records.append(record)
        self.name = record.name
        self.qualname = record.qualname
        self.file = record.file


@dataclass(frozen=True)
class Revision:
    """One commit plus the parsed Python files and diff metadata it produced."""

    commit: CommitInfo
    changed: tuple[str, ...]
    renames: dict[str, str]
    modules: tuple[ParsedModule, ...]
    unparsable: tuple[UnparsableFile, ...]


@dataclass
class History:
    """Complete walk result for a bounded window of the commit graph."""

    repo: Path
    head_sha: str
    commits: tuple[CommitInfo, ...]
    modules_by_sha: dict[str, tuple[ParsedModule, ...]]
    records_by_sha: dict[str, tuple[FunctionRecord, ...]]
    lineages: tuple[FunctionLineage, ...]
    unparsable: tuple[UnparsableFile, ...]
    changed_files: dict[str, tuple[str, ...]]

    @property
    def commits_by_sha(self) -> dict[str, CommitInfo]:
        return {commit.sha: commit for commit in self.commits}

    @property
    def head_modules(self) -> tuple[ParsedModule, ...]:
        return self.modules_by_sha.get(self.head_sha, ())

    @property
    def head_records(self) -> tuple[FunctionRecord, ...]:
        return self.records_by_sha.get(self.head_sha, ())
