"""History walking, structural fingerprints, and function lineage linking.

The tracker never imports, compiles, or executes code from the analysed
repository. Python sources are read through git show and parsed with
ast.parse, so a hostile repository can at worst waste CPU.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import logging
import os
import re
import subprocess
from collections import Counter
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .errors import (
    GitCommandError,
    InvalidRepositoryPath,
    NoHistoryError,
    NotAGitRepository,
    RepositoryNotFound,
)
from .models import (
    CommitInfo,
    FunctionLineage,
    FunctionRecord,
    History,
    ImportRef,
    LineageEvent,
    ParsedModule,
    Revision,
    UnparsableFile,
)
from .risk_metrics import cyclomatic_complexity

LOGGER = logging.getLogger(__name__)

MAX_FILE_BYTES = 512 * 1024
PYTHON_SUFFIX = ".py"
SHA_PATTERN = re.compile(r"^[0-9a-f]{7,64}$")
FIELD_SEPARATOR = "\x1f"
LOG_FORMAT = FIELD_SEPARATOR.join(["%H", "%P", "%an", "%ae", "%aI", "%s"])

_IGNORED_FIELDS = {
    "lineno",
    "col_offset",
    "end_lineno",
    "end_col_offset",
    "ctx",
    "type_comment",
    "type_ignores",
    "type_params",
}
_DROPPED_FIELDS = {"annotation", "returns", "default", "defaults", "kw_defaults"}


@dataclass(frozen=True)
class CommitChange:
    """Changed paths and git-detected renames for one commit."""

    changed: tuple[str, ...]
    renames: dict[str, str]


def _git_environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment.setdefault("LC_ALL", "C")
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    environment["GIT_PAGER"] = "cat"
    return environment


def run_git(repo: Path, *args: str, timeout: float = 180.0) -> str:
    """Run one git command with argument vector isolation (no shell)."""

    command = [
        "git",
        "-C",
        str(repo),
        "--no-pager",
        "-c",
        "log.showSignature=false",
        "-c",
        "core.pager=cat",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "diff.external=",
        "-c",
        "core.alternateRefsCommand=",
        *args,
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_git_environment(),
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitCommandError("git executable was not found on PATH", command="git") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitCommandError(
            f"git {' '.join(args)} exceeded {timeout:.0f}s",
            command=" ".join(command),
        ) from exc
    if completed.returncode != 0:
        stderr = completed.stderr.strip()[:800]
        raise GitCommandError(
            f"git {args[0]} failed with exit code {completed.returncode}",
            command=" ".join(command),
            stderr=stderr,
            returncode=completed.returncode,
        )
    return completed.stdout


def ensure_repository(path: str | Path) -> Path:
    """Validate the path and return the canonical work tree root."""

    candidate = Path(path).expanduser()
    if not candidate.exists():
        raise RepositoryNotFound(f"repository path does not exist: {candidate}")
    if not candidate.is_dir():
        raise InvalidRepositoryPath(f"repository path is not a directory: {candidate}")
    try:
        inside = run_git(candidate, "rev-parse", "--is-inside-work-tree").strip()
        top = run_git(candidate, "rev-parse", "--show-toplevel").strip()
    except GitCommandError as exc:
        raise NotAGitRepository(f"{candidate} is not a git work tree") from exc
    if inside != "true" or not top:
        raise NotAGitRepository(f"{candidate} is not a git work tree")
    resolved = candidate.resolve()
    work_tree = Path(top).resolve()
    if work_tree != resolved:
        raise InvalidRepositoryPath(
            f"{resolved} is inside the work tree {work_tree}; analyse the repository root instead"
        )
    try:
        git_dir = Path(run_git(resolved, "rev-parse", "--absolute-git-dir").strip()).resolve()
    except GitCommandError as exc:
        raise NotAGitRepository(f"{resolved} has no readable git directory") from exc
    if git_dir != resolved and resolved not in git_dir.parents:
        # A .git file pointing at an external directory (or a core.worktree override) would make
        # the walker read history from outside the analysis root.
        raise InvalidRepositoryPath(
            "repository git directory lies outside the work tree; external gitdir is not supported"
        )
    return resolved


def _commit_log(repo: Path, max_commits: int | None) -> tuple[CommitInfo, ...]:
    args = [
        "log",
        "--all",
        "--no-color",
        "--no-decorate",
        "--no-show-signature",
        f"--format={LOG_FORMAT}",
    ]
    if max_commits is not None:
        args.extend(["-n", str(max(1, max_commits))])
    output = run_git(repo, *args)
    commits: list[CommitInfo] = []
    for raw in output.splitlines():
        if not raw.strip():
            continue
        fields = raw.split(FIELD_SEPARATOR, 5)
        if len(fields) != 6:
            continue
        sha, parents, author_name, author_email, authored_at, subject = fields
        if not SHA_PATTERN.match(sha):
            continue
        commits.append(
            CommitInfo(
                sha=sha,
                parents=tuple(parents.split()) if parents.strip() else (),
                author_name=author_name,
                author_email=author_email,
                authored_at=authored_at,
                subject=subject,
            )
        )
    commits.reverse()
    return tuple(commits)


def _parse_name_status(output: str) -> CommitChange:
    tokens = [token for token in output.split("\0") if token]
    changed: list[str] = []
    renames: dict[str, str] = {}
    index = 0
    while index < len(tokens):
        status = tokens[index]
        index += 1
        if status.startswith(("R", "C")):
            if index + 1 >= len(tokens):
                break
            old_path, new_path = tokens[index], tokens[index + 1]
            index += 2
            changed.append(new_path)
            if status.startswith("R"):
                renames[old_path] = new_path
        else:
            if index >= len(tokens):
                break
            changed.append(tokens[index])
            index += 1
    return CommitChange(changed=tuple(changed), renames=renames)


def _diff_commit(repo: Path, commit: CommitInfo) -> CommitChange:
    if commit.parents:
        args = [
            "diff",
            "--name-status",
            "-M",
            "--no-ext-diff",
            "--no-color",
            "-z",
            commit.parents[0],
            commit.sha,
            "--",
        ]
    else:
        args = [
            "diff-tree",
            "--root",
            "--no-commit-id",
            "-r",
            "-M",
            "--no-ext-diff",
            "--no-color",
            "-z",
            commit.sha,
        ]
    return _parse_name_status(run_git(repo, *args))


def _list_python_files(repo: Path, sha: str, max_file_bytes: int) -> tuple[tuple[str, int], ...]:
    output = run_git(repo, "ls-tree", "-r", "-l", "-z", "--full-name", sha)
    entries: list[tuple[str, int]] = []
    for chunk in output.split("\0"):
        if not chunk:
            continue
        meta, _, path = chunk.partition("\t")
        fields = meta.split()
        if len(fields) < 4 or fields[1] != "blob":
            continue
        if not path.endswith(PYTHON_SUFFIX):
            continue
        try:
            size = int(fields[3])
        except ValueError:
            continue
        if size > max_file_bytes:
            continue
        entries.append((path, size))
    entries.sort()
    return tuple(entries)


def _read_blob(repo: Path, sha: str, path: str) -> str:
    if not SHA_PATTERN.match(sha):
        raise GitCommandError(f"refusing to read from suspicious revision {sha!r}", command="git show")
    if "\n" in path or "\r" in path:
        raise GitCommandError("refusing to read a path containing a newline", command="git show")
    return run_git(repo, "show", f"{sha}:{path}")


def _read_blobs(
    repo: Path,
    sha: str,
    paths: Sequence[str],
    workers: int,
) -> dict[str, str | None]:
    if not paths:
        return {}
    bounded = max(1, min(workers, len(paths)))
    results: dict[str, str | None] = {}

    def read(path: str) -> tuple[str, str | None]:
        try:
            return path, _read_blob(repo, sha, path)
        except GitCommandError as exc:
            LOGGER.warning("blob_read_failed sha=%s path=%s error=%s", sha, path, exc.message)
            return path, None

    with ThreadPoolExecutor(max_workers=bounded, thread_name_prefix="archaeologist-blob") as pool:
        for path, text in pool.map(read, paths):
            results[path] = text
    return results


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if isinstance(body[0].value.value, str):
            return body[1:]
    return body


def _arg_shape(arguments: ast.arguments) -> list[object]:
    return [
        "args",
        len(arguments.posonlyargs),
        len(arguments.args),
        len(arguments.kwonlyargs),
        arguments.vararg is not None,
        arguments.kwarg is not None,
    ]


def _function_structure(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[object]:
    return [
        "async_def" if isinstance(node, ast.AsyncFunctionDef) else "def",
        _arg_shape(node.args),
        [_structure(decorator) for decorator in node.decorator_list],
        [_structure(statement) for statement in _strip_docstring(node.body)],
    ]


def _structure(node: ast.AST) -> object:
    """Canonical, name-free rendering of one AST node.

    Identifiers of local names, literal values, type annotations, argument
    defaults and docstrings are dropped. Node classes, attribute names, call
    names and structural arity are kept.
    """

    if isinstance(node, ast.arguments):
        return _arg_shape(node)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return _function_structure(node)
    if isinstance(node, ast.Lambda):
        return ["lambda", _arg_shape(node.args), _structure(node.body)]
    if isinstance(node, ast.Name):
        return ["name"]
    if isinstance(node, ast.arg):
        return ["arg"]
    if isinstance(node, ast.Constant):
        return ["const"]
    if isinstance(node, ast.alias):
        return ["alias", node.name, node.asname]
    if isinstance(node, ast.Import):
        return ["import", sorted(alias.name for alias in node.names)]
    if isinstance(node, ast.ImportFrom):
        return ["from", node.level, sorted(alias.name for alias in node.names)]
    if isinstance(node, ast.Global):
        return ["global", len(node.names)]
    if isinstance(node, ast.Nonlocal):
        return ["nonlocal", len(node.names)]

    rendered: list[object] = [type(node).__name__]
    for field_name, value in ast.iter_fields(node):
        if field_name in _IGNORED_FIELDS or field_name in _DROPPED_FIELDS:
            continue
        if isinstance(value, ast.AST):
            rendered.append([field_name, _structure(value)])
        elif isinstance(value, list):
            rendered.append([field_name, [_structure(item) for item in value if isinstance(item, ast.AST)]])
        elif isinstance(value, (str, int, float, bool)) or value is None:
            rendered.append([field_name, value])
    return rendered


def fingerprint(node: ast.AST) -> str:
    """First 16 bytes of SHA-256 over the canonical structural rendering."""

    payload = json.dumps(_structure(node), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _iter_function_nodes(body: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(body)
    while stack:
        current = stack.pop()
        yield current
        for child in ast.iter_child_nodes(current):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            stack.append(child)


def _function_tokens(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    tokens: list[str] = []
    for current in _iter_function_nodes(_strip_docstring(node.body)):
        tokens.append(type(current).__name__)
        if isinstance(current, ast.Call):
            target = current.func
            if isinstance(target, ast.Name):
                tokens.append(f"call:{target.id}")
            elif isinstance(target, ast.Attribute):
                tokens.append(f"attr:{target.attr}")
        elif isinstance(current, ast.Attribute):
            tokens.append(f"attr:{current.attr}")
    return tuple(sorted(tokens))


def token_jaccard(left: Sequence[str], right: Sequence[str]) -> float:
    """Multiset Jaccard similarity over two token sequences."""

    if not left and not right:
        return 0.0
    left_counts = Counter(left)
    right_counts = Counter(right)
    intersection = sum((left_counts & right_counts).values())
    union = sum((left_counts | right_counts).values())
    return intersection / union if union else 0.0


def _parameter_names(arguments: ast.arguments) -> tuple[str, ...]:
    names = [argument.arg for argument in arguments.posonlyargs]
    names.extend(argument.arg for argument in arguments.args)
    if arguments.vararg is not None:
        names.append(arguments.vararg.arg)
    names.extend(argument.arg for argument in arguments.kwonlyargs)
    if arguments.kwarg is not None:
        names.append(arguments.kwarg.arg)
    return tuple(names)


def _call_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    names: set[str] = set()
    for current in _iter_function_nodes(_strip_docstring(node.body)):
        if not isinstance(current, ast.Call):
            continue
        target = current.func
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return tuple(sorted(names))


def _build_record(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    sha: str,
    path: str,
    qualname: str,
    source: str,
) -> FunctionRecord:
    body_lines = source.splitlines()
    start = max(1, node.lineno)
    end = max(start, node.end_lineno or start)
    lines = tuple(body_lines[start - 1:end])
    names = _parameter_names(node.args)
    return FunctionRecord(
        sha=sha,
        file=path,
        name=node.name,
        qualname=qualname,
        fingerprint=fingerprint(node),
        start_line=start,
        end_line=end,
        complexity=cyclomatic_complexity(node),
        param_count=len(names),
        param_names=names,
        calls=_call_names(node),
        source_lines=lines,
        tokens=_function_tokens(node),
    )


class _ModuleScanner(ast.NodeVisitor):
    """Collect functions (with dotted qualnames) and imports from a module."""

    def __init__(self, sha: str, path: str, source: str) -> None:
        self.sha = sha
        self.path = path
        self.source = source
        self.functions: list[FunctionRecord] = []
        self.imports: dict[tuple[str, int], set[str]] = {}
        self.stack: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.setdefault((alias.name, 0), set())

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        key = (node.module or "", node.level or 0)
        bucket = self.imports.setdefault(key, set())
        for alias in node.names:
            bucket.add(alias.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.stack.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._add(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._add(node)

    def _add(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        qualname = ".".join([*self.stack, node.name])
        self.functions.append(
            _build_record(node, sha=self.sha, path=self.path, qualname=qualname, source=self.source)
        )
        self.stack.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.stack.pop()


def parse_module(source: str, path: str, sha: str) -> ParsedModule:
    """Parse one file revision. Syntax errors become an unparsable module."""

    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as exc:
        reason = f"{type(exc).__name__}: {exc}"
        return ParsedModule(sha=sha, path=path, imports=(), functions=(), error=reason)
    scanner = _ModuleScanner(sha=sha, path=path, source=source)
    for statement in tree.body:
        scanner.visit(statement)
    imports = tuple(
        ImportRef(module=module, level=level, names=tuple(sorted(names)))
        for (module, level), names in sorted(scanner.imports.items())
    )
    return ParsedModule(
        sha=sha,
        path=path,
        imports=imports,
        functions=tuple(scanner.functions),
    )


def _parse_commit(
    repo: Path,
    sha: str,
    max_file_bytes: int,
    workers: int,
) -> tuple[tuple[ParsedModule, ...], tuple[UnparsableFile, ...]]:
    files = _list_python_files(repo, sha, max_file_bytes)
    paths = [path for path, _size in files]
    blobs = _read_blobs(repo, sha, paths, workers)
    modules: list[ParsedModule] = []
    unparsable: list[UnparsableFile] = []
    for path in paths:
        source = blobs.get(path)
        if source is None:
            reason = "blob could not be read from git"
            modules.append(ParsedModule(sha=sha, path=path, imports=(), functions=(), error=reason))
            unparsable.append(UnparsableFile(sha=sha, file=path, reason=reason))
            continue
        module = parse_module(source, path, sha)
        modules.append(module)
        if not module.is_parsable:
            unparsable.append(UnparsableFile(sha=sha, file=path, reason=module.error))
            LOGGER.info("unparsable_file sha=%s path=%s reason=%s", sha, path, module.error)
    return tuple(modules), tuple(unparsable)


def iter_revisions(
    repo: str | Path,
    max_commits: int | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    workers: int = 4,
) -> Iterator[Revision]:
    """Yield revisions oldest first, each with parsed modules and diff data."""

    root = ensure_repository(repo)
    commits = _commit_log(root, max_commits)
    for commit in commits:
        change = _diff_commit(root, commit)
        modules, unparsable = _parse_commit(root, commit.sha, max_file_bytes, workers)
        yield Revision(
            commit=commit,
            changed=change.changed,
            renames=change.renames,
            modules=modules,
            unparsable=unparsable,
        )


def _lineage_id(record: FunctionRecord) -> str:
    payload = "|".join([record.sha, record.file, record.qualname, record.fingerprint])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _line_diff(old_lines: Sequence[str], new_lines: Sequence[str]) -> tuple[int, int]:
    added = 0
    deleted = 0
    matcher = difflib.SequenceMatcher(a=list(old_lines), b=list(new_lines), autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            added += j2 - j1
        if tag in ("replace", "delete"):
            deleted += i2 - i1
    return added, deleted


def _ordered(indices: Sequence[int], records: Sequence[FunctionRecord]) -> list[int]:
    return sorted(indices, key=lambda index: (records[index].start_line, records[index].name))


def _pair_by_name(
    parent_indices: Sequence[int],
    child_indices: Sequence[int],
    parent_records: Sequence[FunctionRecord],
    child_records: Sequence[FunctionRecord],
) -> dict[int, int]:
    """Pair children to parents preferring identical names, then line order."""

    pairs: dict[int, int] = {}
    by_name: dict[str, list[int]] = {}
    for child_index in _ordered(child_indices, child_records):
        by_name.setdefault(child_records[child_index].name, []).append(child_index)
    remaining_parents: list[int] = []
    for parent_index in _ordered(parent_indices, parent_records):
        candidates = by_name.get(parent_records[parent_index].name)
        if candidates:
            pairs[candidates.pop(0)] = parent_index
        else:
            remaining_parents.append(parent_index)
    remaining_children = [index for index in _ordered(child_indices, child_records) if index not in pairs]
    for parent_index, child_index in zip(remaining_parents, remaining_children, strict=False):
        pairs[child_index] = parent_index
    return pairs


def _group(
    records: Sequence[FunctionRecord],
    indices: Sequence[int],
    key,
) -> dict[object, list[int]]:
    grouped: dict[object, list[int]] = {}
    for index in indices:
        grouped.setdefault(key(records[index]), []).append(index)
    return grouped


def _similarity_pairs(
    parent_records: Sequence[FunctionRecord],
    child_records: Sequence[FunctionRecord],
    parent_indices: Sequence[int],
    child_indices: Sequence[int],
    *,
    threshold: float,
    require_same_name: bool,
) -> list[tuple[float, int, int]]:
    candidates: list[tuple[float, int, int]] = []
    for parent_index in parent_indices:
        parent = parent_records[parent_index]
        for child_index in child_indices:
            child = child_records[child_index]
            if parent.param_count != child.param_count:
                continue
            if require_same_name and parent.name != child.name:
                continue
            score = token_jaccard(parent.tokens, child.tokens)
            if score >= threshold:
                candidates.append((score, parent_index, child_index))
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    return candidates


def _match_records(
    parent_records: Sequence[FunctionRecord],
    child_records: Sequence[FunctionRecord],
    renames: dict[str, str],
) -> dict[int, FunctionRecord]:
    """Match child functions to parent functions using four ordered heuristics.

    1. identical fingerprint in the same file (pure refactor, docstring edit);
    2. identical fingerprint across a git-detected file rename;
    3. globally unique fingerprint (a pure move between existing files);
    4. token Jaccard 0.8 with an unchanged signature and name in one file,
       then Jaccard 0.6 with an unchanged signature for rename plus edit.
    """

    matches: dict[int, FunctionRecord] = {}
    used_parents: set[int] = set()

    def assign(pairs: dict[int, int]) -> None:
        for child_index, source_index in pairs.items():
            if child_index in matches or source_index in used_parents:
                continue
            matches[child_index] = parent_records[source_index]
            used_parents.add(source_index)

    all_parents = list(range(len(parent_records)))
    all_children = list(range(len(child_records)))
    by_file_parent = _group(parent_records, all_parents, lambda record: record.file)
    by_file_child = _group(child_records, all_children, lambda record: record.file)

    # 1. Same file, identical fingerprint.
    for file_name in sorted(set(by_file_parent) & set(by_file_child)):
        parent_groups = _group(parent_records, by_file_parent[file_name], lambda record: record.fingerprint)
        child_groups = _group(child_records, by_file_child[file_name], lambda record: record.fingerprint)
        for value in sorted(set(parent_groups) & set(child_groups)):
            assign(_pair_by_name(parent_groups[value], child_groups[value], parent_records, child_records))

    # 2. Declared file rename, identical fingerprint.
    for old_path, new_path in sorted(renames.items()):
        if old_path not in by_file_parent or new_path not in by_file_child:
            continue
        parent_indices = [index for index in by_file_parent[old_path] if index not in used_parents]
        child_indices = [index for index in by_file_child[new_path] if index not in matches]
        parent_groups = _group(parent_records, parent_indices, lambda record: record.fingerprint)
        child_groups = _group(child_records, child_indices, lambda record: record.fingerprint)
        for value in sorted(set(parent_groups) & set(child_groups)):
            assign(_pair_by_name(parent_groups[value], child_groups[value], parent_records, child_records))

    # 3. Globally unique fingerprint: a pure move between existing files.
    free_parent_list = [index for index in all_parents if index not in used_parents]
    free_child_list = [index for index in all_children if index not in matches]
    parent_counts = Counter(parent_records[i].fingerprint for i in free_parent_list)
    child_counts = Counter(child_records[i].fingerprint for i in free_child_list)
    unique_parent = {
        parent_records[i].fingerprint: i
        for i in free_parent_list
        if parent_counts[parent_records[i].fingerprint] == 1
    }
    for child_index in free_child_list:
        child = child_records[child_index]
        if child_counts[child.fingerprint] != 1:
            continue
        source_index = unique_parent.get(child.fingerprint)
        if source_index is None or source_index in used_parents:
            continue
        assign({child_index: source_index})

    # 4a. Same file or renamed file, unchanged signature, high similarity.
    scopes: list[tuple[str, str]] = []
    for file_name in sorted(set(by_file_parent) & set(by_file_child)):
        scopes.append((file_name, file_name))
    for old_path, new_path in sorted(renames.items()):
        if old_path in by_file_parent and new_path in by_file_child and (old_path, new_path) not in scopes:
            scopes.append((old_path, new_path))
    for old_path, new_path in scopes:
        candidates = _similarity_pairs(
            parent_records,
            child_records,
            [index for index in by_file_parent.get(old_path, []) if index not in used_parents],
            [index for index in by_file_child.get(new_path, []) if index not in matches],
            threshold=0.8,
            require_same_name=True,
        )
        for _score, source_index, child_index in candidates:
            assign({child_index: source_index})

    # 4b. Renamed and edited in the same commit: signature must be unchanged.
    for old_path, new_path in scopes:
        candidates = _similarity_pairs(
            parent_records,
            child_records,
            [index for index in by_file_parent.get(old_path, []) if index not in used_parents],
            [index for index in by_file_child.get(new_path, []) if index not in matches],
            threshold=0.6,
            require_same_name=False,
        )
        for _score, source_index, child_index in candidates:
            parent = parent_records[source_index]
            child = child_records[child_index]
            if parent.param_names != child.param_names:
                continue
            assign({child_index: source_index})

    LOGGER.debug(
        "linked_revision parents=%d children=%d matched=%d",
        len(parent_records),
        len(child_records),
        len(matches),
    )
    return matches


def link_revision(
    parent_records: Sequence[FunctionRecord],
    child_records: Sequence[FunctionRecord],
    renames: dict[str, str],
    sha: str,
    lineages: dict[str, FunctionLineage],
) -> None:
    """Attach every child record to an existing or brand new lineage."""

    matches = _match_records(parent_records, child_records, renames)
    for index, record in enumerate(child_records):
        parent = matches.get(index)
        if parent is None:
            lineage = FunctionLineage(
                id=_lineage_id(record),
                origin_name=record.name,
                name=record.name,
                qualname=record.qualname,
                file=record.file,
                first_sha=record.sha,
                records=[record],
            )
            record.lineage_id = lineage.id
            record.lines_added = len(record.source_lines)
            record.lines_deleted = 0
            lineages[lineage.id] = lineage
            LOGGER.debug("lineage_start id=%s name=%s sha=%s", lineage.id, record.name, sha)
            continue

        lineage = lineages[parent.lineage_id]
        if record.name != parent.name:
            lineage.renames.append(
                LineageEvent(sha=sha, field="name", before=parent.name, after=record.name)
            )
        if record.file != parent.file:
            lineage.moves.append(
                LineageEvent(sha=sha, field="file", before=parent.file, after=record.file)
            )
        added, deleted = _line_diff(parent.source_lines, record.source_lines)
        record.lines_added = added
        record.lines_deleted = deleted
        record.lineage_id = lineage.id
        lineage.extend(record)


def walk_history(
    repo: str | Path,
    max_commits: int | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    workers: int = 4,
) -> History:
    """Walk history oldest first and link every function identity."""

    root = ensure_repository(repo)
    revisions = list(
        iter_revisions(root, max_commits=max_commits, max_file_bytes=max_file_bytes, workers=workers)
    )
    if not revisions:
        raise NoHistoryError(f"{root} has no commits in the selected window")

    lineages: dict[str, FunctionLineage] = {}
    records_by_sha: dict[str, tuple[FunctionRecord, ...]] = {}
    modules_by_sha: dict[str, tuple[ParsedModule, ...]] = {}
    changed_files: dict[str, tuple[str, ...]] = {}
    unparsable: list[UnparsableFile] = []

    for revision in revisions:
        parent_records: tuple[FunctionRecord, ...] = ()
        if revision.commit.parents:
            parent_records = records_by_sha.get(revision.commit.parents[0], ())
        child_records = tuple(record for module in revision.modules for record in module.functions)
        link_revision(
            parent_records,
            child_records,
            revision.renames,
            revision.commit.sha,
            lineages,
        )
        records_by_sha[revision.commit.sha] = child_records
        modules_by_sha[revision.commit.sha] = revision.modules
        changed_files[revision.commit.sha] = tuple(
            path for path in revision.changed if path.endswith(PYTHON_SUFFIX)
        )
        unparsable.extend(revision.unparsable)

    ordered_lineages = tuple(sorted(lineages.values(), key=lambda item: (item.file, item.qualname, item.id)))
    head_sha = revisions[-1].commit.sha
    LOGGER.info(
        "history_walked repo=%s commits=%d lineages=%d unparsable=%d",
        root,
        len(revisions),
        len(ordered_lineages),
        len(unparsable),
    )
    return History(
        repo=root,
        head_sha=head_sha,
        commits=tuple(revision.commit for revision in revisions),
        modules_by_sha=modules_by_sha,
        records_by_sha=records_by_sha,
        lineages=ordered_lineages,
        unparsable=tuple(unparsable),
        changed_files=changed_files,
    )
