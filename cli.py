"""Command line interface: analyze, export, serve."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from archaeologist.analysis import DEFAULT_HISTORY_DEPTH, analyze_repository
from archaeologist.config import Settings
from archaeologist.errors import ArchaeologistError
from archaeologist.store import AnalysisStore

app = typer.Typer(add_completion=False, no_args_is_help=True)
console = Console()


def _configure_logging(level: str) -> None:
    if logging.getLogger().handlers:
        logging.getLogger().setLevel(level)
        return
    logging.basicConfig(level=level, format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s")


def _run(repo: Path, db: Path, max_commits: int, workers: int, max_file_bytes: int):
    settings = Settings.from_env()
    _configure_logging(settings.log_level)
    store = AnalysisStore(db)
    result = analyze_repository(
        repo,
        max_commits=max_commits,
        workers=workers,
        max_file_bytes=max_file_bytes,
    )
    store.save_analysis(result)
    return store, result


@app.command()
def analyze(
    repo: Path = typer.Argument(..., exists=True, file_okay=False, help="Repository working tree to analyse"),
    max_commits: int = typer.Option(
        DEFAULT_HISTORY_DEPTH, "--max-commits", min=1, help="Newest commits to walk"
    ),
    db: Path = typer.Option(Path("archaeologist.db"), "--db", help="SQLite database path"),
    top: int = typer.Option(10, "--top", min=1, max=100, help="Hotspots to print"),
    workers: int = typer.Option(4, "--workers", min=1, max=32, help="Blob reader threads"),
    as_json: bool = typer.Option(False, "--json", help="Print the full analysis payload as JSON"),
) -> None:
    """Walk a repository and store its function lineage analysis."""

    try:
        store, result = _run(repo, db, max_commits, workers, Settings.from_env().max_file_bytes)
        try:
            if as_json:
                typer.echo(json.dumps(store.detail(result.id), indent=2))
                return
            payload = store.detail(result.id)
        finally:
            store.close()
    except ArchaeologistError as exc:
        console.print(f"[red]{exc.code}[/red]: {exc.message}")
        raise typer.Exit(code=1) from exc

    stats = payload["stats"]
    console.print(
        f"[bold]Analysis {payload['id']}[/bold]  head={payload['head_sha'][:12]}  "
        f"commits={stats['commits']}  functions={stats['functions']}  "
        f"modules={stats['modules']}  edges={stats['edges']}"
    )
    table = Table(title=f"Top {min(top, len(payload['hotspots']))} hotspots", show_lines=False)
    table.add_column("score", justify="right")
    table.add_column("risk", justify="right")
    table.add_column("degree", justify="right")
    table.add_column("function")
    table.add_column("file")
    for hotspot in payload["hotspots"][:top]:
        table.add_row(
            f"{hotspot['score']:.2f}",
            f"{hotspot['risk']:.2f}",
            str(hotspot["degree"]),
            hotspot["label"],
            hotspot["file"],
        )
    console.print(table)
    if payload["authors"]:
        owners = ", ".join(f"{author['name']} ({author['share']:.0%})" for author in payload["authors"][:5])
        console.print(f"Authors: {owners}")


@app.command("export")
def export(
    repo: Path = typer.Argument(..., exists=True, file_okay=False, help="Repository working tree to analyse"),
    output: Path = typer.Option(Path("analysis.json"), "--output", "-o", help="Destination JSON file"),
    max_commits: int = typer.Option(DEFAULT_HISTORY_DEPTH, "--max-commits", min=1),
    db: Path = typer.Option(Path("archaeologist.db"), "--db", help="SQLite database path"),
    workers: int = typer.Option(4, "--workers", min=1, max=32),
) -> None:
    """Analyse a repository and write the complete JSON payload."""

    try:
        store, result = _run(repo, db, max_commits, workers, Settings.from_env().max_file_bytes)
        try:
            payload = store.detail(result.id)
        finally:
            store.close()
    except ArchaeologistError as exc:
        console.print(f"[red]{exc.code}[/red]: {exc.message}")
        raise typer.Exit(code=1) from exc

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    console.print(f"Wrote {output} ({len(payload['nodes'])} nodes, {len(payload['edges'])} edges)")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port", min=1, max=65535),
    db: Path = typer.Option(Path("archaeologist.db"), "--db", help="SQLite database path"),
    root: Path = typer.Option(
        Path("."), "--root", help="Only repositories under this directory are analysed"
    ),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Start the HTTP API with the built web client when present."""

    import uvicorn

    from server.app import create_app

    settings = Settings.from_env()
    settings = settings.with_overrides(
        database_path=db,
        analysis_root=root.resolve(),
        log_level=log_level.upper(),
    )
    console.print(f"Serving api at http://{host}:{port}  root={settings.analysis_root}")
    uvicorn.run(create_app(settings), host=host, port=port)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
