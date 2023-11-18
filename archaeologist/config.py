"""Environment driven configuration for the service and the CLI."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .errors import ConfigurationError

DEFAULT_MAX_COMMITS = 500
DEFAULT_MAX_FILE_BYTES = 512 * 1024
DEFAULT_WORKERS = 4
DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
DEFAULT_LOG_LEVEL = "INFO"
LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
MAX_WORKERS = 32


def _integer(env: Mapping[str, str], name: str, fallback: int, *, low: int, high: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return fallback
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if not low <= value <= high:
        raise ConfigurationError(f"{name} must be between {low} and {high}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    """Resolved runtime configuration."""

    analysis_root: Path = Path(".")
    database_path: Path = Path("archaeologist.db")
    max_commits: int = DEFAULT_MAX_COMMITS
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    workers: int = DEFAULT_WORKERS
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    log_level: str = DEFAULT_LOG_LEVEL

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = dict(os.environ if environ is None else environ)
        root = Path(env.get("ARCHAEOLOGIST_ANALYSIS_ROOT", ".") or ".").expanduser()
        database = Path(env.get("ARCHAEOLOGIST_DB", "archaeologist.db") or "archaeologist.db").expanduser()
        origins = tuple(
            origin.strip()
            for origin in env.get("ARCHAEOLOGIST_CORS_ORIGINS", ",".join(DEFAULT_CORS_ORIGINS)).split(",")
            if origin.strip()
        )
        log_level = (env.get("ARCHAEOLOGIST_LOG_LEVEL", DEFAULT_LOG_LEVEL) or DEFAULT_LOG_LEVEL).upper()
        if log_level not in LOG_LEVELS:
            raise ConfigurationError(f"ARCHAEOLOGIST_LOG_LEVEL must be one of {sorted(LOG_LEVELS)}")
        return cls(
            analysis_root=root.resolve(),
            database_path=database,
            max_commits=_integer(env, "ARCHAEOLOGIST_MAX_COMMITS", DEFAULT_MAX_COMMITS, low=1, high=20000),
            max_file_bytes=_integer(
                env, "ARCHAEOLOGIST_MAX_FILE_BYTES", DEFAULT_MAX_FILE_BYTES, low=1024, high=64 * 1024 * 1024
            ),
            workers=_integer(env, "ARCHAEOLOGIST_WORKERS", DEFAULT_WORKERS, low=1, high=MAX_WORKERS),
            cors_origins=origins or DEFAULT_CORS_ORIGINS,
            log_level=log_level,
        )

    def with_overrides(self, **changes: object) -> Settings:
        return replace(self, **changes)
