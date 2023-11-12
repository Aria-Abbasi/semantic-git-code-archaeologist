"""Typed error hierarchy shared by the library, the HTTP service, and the CLI.

Every error carries a stable machine readable code and the HTTP status the
service should return, so callers never have to parse message text.
"""
from __future__ import annotations


class ArchaeologistError(Exception):
    """Base class for every error raised by this project."""

    code = "internal_error"
    status_code = 500

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail or ""

    def to_payload(self) -> dict[str, str]:
        payload = {"code": self.code, "message": self.message}
        if self.detail:
            payload["detail"] = self.detail
        return payload


class InvalidRepositoryPath(ArchaeologistError):
    """The supplied path is syntactically invalid or not a directory."""

    code = "invalid_repository_path"
    status_code = 400


class RepositoryNotFound(ArchaeologistError):
    """The supplied path does not exist on disk."""

    code = "repository_not_found"
    status_code = 404


class PathNotAllowed(ArchaeologistError):
    """The resolved path escapes the configured analysis root."""

    code = "path_not_allowed"
    status_code = 403


class NotAGitRepository(ArchaeologistError):
    """The path exists but is not the root of a non-bare git work tree."""

    code = "not_a_git_repository"
    status_code = 400


class NoHistoryError(ArchaeologistError):
    """The repository is valid git but contains no commits."""

    code = "empty_repository"
    status_code = 400


class GitCommandError(ArchaeologistError):
    """A git subprocess returned a non-zero exit status."""

    code = "git_command_failed"
    status_code = 502

    def __init__(self, message: str, *, command: str = "", stderr: str = "",
                 returncode: int | None = None) -> None:
        super().__init__(message, detail=stderr)
        self.command = command
        self.stderr = stderr
        self.returncode = returncode


class AnalysisNotFound(ArchaeologistError):
    """No stored analysis matches the requested identifier."""

    code = "analysis_not_found"
    status_code = 404


class AnalysisFailed(ArchaeologistError):
    """Analysis aborted because the repository could not be processed."""

    code = "analysis_failed"
    status_code = 500


class InvalidFileQuery(ArchaeologistError):
    """A file lookup used an absolute or traversing repository path."""

    code = "invalid_file_path"
    status_code = 400


class StoreError(ArchaeologistError):
    """The SQLite persistence layer could not complete an operation."""

    code = "store_error"
    status_code = 500


class ConfigurationError(ArchaeologistError):
    """An environment variable holds a value the service cannot use."""

    code = "configuration_error"
    status_code = 500
