"""Path validation for HTTP requests.

The repository path is the main attack surface: a request must resolve inside
the configured analysis root after symlinks are followed, and a file lookup
must be a relative Python path without traversal segments.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath

from archaeologist.errors import (
    InvalidFileQuery,
    InvalidRepositoryPath,
    PathNotAllowed,
    RepositoryNotFound,
)


def resolve_repo_path(raw: str, root: Path) -> Path:
    """Resolve a requested repository path and enforce the analysis root."""

    if "\x00" in raw or not raw.strip():
        raise InvalidRepositoryPath("repository path is empty or contains a NUL byte")
    candidate = Path(raw.strip()).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=False)
        resolved_root = root.resolve(strict=False)
    except OSError as exc:
        raise InvalidRepositoryPath(f"repository path cannot be resolved: {raw}") from exc
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise PathNotAllowed(f"repository path escapes the analysis root: {raw}")
    if not resolved.exists():
        raise RepositoryNotFound(f"repository path does not exist: {raw}")
    if not resolved.is_dir():
        raise InvalidRepositoryPath(f"repository path is not a directory: {raw}")
    return resolved


def validate_file_path(raw: str) -> str:
    """Normalise a repository relative Python path, rejecting traversal."""

    if not raw or "\x00" in raw or "\\" in raw:
        raise InvalidFileQuery("file path must be a relative POSIX path")
    if raw.startswith("/"):
        raise InvalidFileQuery("file path must be relative to the repository root")
    parts = PurePosixPath(raw).parts
    if not parts or any(part in {"..", "."} for part in parts):
        raise InvalidFileQuery("file path must not contain traversal segments")
    if not raw.endswith(".py"):
        raise InvalidFileQuery("file path must end with .py")
    return "/".join(parts)
