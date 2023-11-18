"""FastAPI analysis service."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from archaeologist import __version__
from archaeologist.analysis import analyze_repository
from archaeologist.config import Settings
from archaeologist.errors import AnalysisNotFound, ArchaeologistError
from archaeologist.store import AnalysisStore

from .security import resolve_repo_path, validate_file_path

LOGGER = logging.getLogger(__name__)
ANALYSIS_ID_PATTERN = "^[0-9a-f]{8,32}$"


def configure_logging(level: str) -> None:
    if logging.getLogger().handlers:
        logging.getLogger().setLevel(level)
        return
    logging.basicConfig(
        level=level,
        format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s",
    )


class AnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = Field(
        min_length=1,
        max_length=4096,
        description="Repository path inside the analysis root",
    )
    max_commits: int | None = Field(
        default=None, ge=1, le=20000, description="Newest commits to walk; defaults to server configuration"
    )


class StatsModel(BaseModel):
    commits: int
    functions: int
    modules: int
    lineages: int
    edges: int
    unparsable: int
    elapsed_ms: float
    max_commits: int | None


class AnalyzeResponse(BaseModel):
    id: str
    repo_path: str
    head_sha: str
    created_at: str
    stats: StatsModel


class AnalysisListResponse(BaseModel):
    count: int
    analyses: list[AnalyzeResponse]


class TimelineEntry(BaseModel):
    sha: str
    parents: list[str]
    author: str
    email: str
    authored_at: str
    subject: str
    is_merge: bool
    files_changed: int
    functions_touched: int


class AuthorEntry(BaseModel):
    email: str
    name: str
    commits: int
    share: float


class NodeEntry(BaseModel):
    id: str
    kind: str
    label: str
    file: str
    lineage_id: str
    risk: float
    degree: int


class EdgeEntry(BaseModel):
    source: str
    target: str
    kind: str
    weight: int


class HotspotEntry(BaseModel):
    node_id: str
    kind: str
    label: str
    file: str
    lineage_id: str
    risk: float
    degree: int
    score: float
    complexity: int
    churn_lines: int
    churn_commits: int
    bug_density: float
    author_risk: float


class RefactorEntry(BaseModel):
    lineage_id: str
    name: str
    file: str
    complexity: int
    touches: int
    author: str
    risk: float


class UnparsableEntry(BaseModel):
    sha: str
    file: str
    reason: str


class AnalysisDetailResponse(AnalyzeResponse):
    timeline: list[TimelineEntry]
    authors: list[AuthorEntry]
    nodes: list[NodeEntry]
    edges: list[EdgeEntry]
    hotspots: list[HotspotEntry]
    refactor_candidates: list[RefactorEntry]
    unparsable: list[UnparsableEntry]


class FileFunction(BaseModel):
    lineage_id: str
    name: str
    qualname: str
    file: str
    start_line: int
    end_line: int
    complexity: int
    risk: float
    touches: int
    top_author: str
    active: bool


class FileResponse(BaseModel):
    analysis_id: str
    path: str
    functions: list[FileFunction]


class LineageRecord(BaseModel):
    ordinal: int
    sha: str
    file: str
    name: str
    qualname: str
    fingerprint: str
    start_line: int
    end_line: int
    complexity: int
    param_count: int
    calls: list[str]
    lines_added: int
    lines_deleted: int


class LineageEvent(BaseModel):
    sha: str
    kind: str
    before: str
    after: str


class LineageMetrics(BaseModel):
    complexity: int
    touches: int
    lines_added: int
    lines_deleted: int
    churn_rate: float
    bug_density: float
    top_author: str
    top_share: float
    herfindahl: float
    bus_factor: int
    entropy_norm: float
    risk: float


class LineageResponse(BaseModel):
    analysis_id: str
    lineage_id: str
    origin_name: str
    name: str
    qualname: str
    file: str
    first_sha: str
    last_sha: str
    active: bool
    metrics: LineageMetrics
    events: list[LineageEvent]
    records: list[LineageRecord]


class HealthResponse(BaseModel):
    status: str
    version: str
    database: str


def create_app(settings: Settings | None = None) -> FastAPI:
    active = settings or Settings.from_env()
    configure_logging(active.log_level)
    store = AnalysisStore(active.database_path)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        LOGGER.info("service_start database=%s root=%s", active.database_path, active.analysis_root)
        try:
            yield
        finally:
            store.close()
            LOGGER.info("service_stop database=%s", active.database_path)

    app = FastAPI(
        title="Semantic Git Code Archaeologist",
        version=__version__,
        description="AST and commit-graph forensics for Python function origin, ownership, and risk.",
        lifespan=lifespan,
    )
    app.state.settings = active
    app.state.store = store
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(active.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - started) * 1000.0
        LOGGER.info(
            "request method=%s path=%s status=%d duration_ms=%.1f",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    @app.exception_handler(ArchaeologistError)
    async def handle_archaeologist_error(_request: Request, exc: ArchaeologistError) -> JSONResponse:
        LOGGER.warning("api_error code=%s message=%s", exc.code, exc.message)
        return JSONResponse(status_code=exc.status_code, content={"error": exc.to_payload()})

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "invalid_request",
                    "message": "request validation failed",
                    "detail": str(exc.errors()[:5]),
                }
            },
        )

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "database": str(active.database_path)}

    @app.get("/api/analyses", response_model=AnalysisListResponse)
    async def list_analyses(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, object]:
        analyses = await asyncio.to_thread(store.list_analyses, limit)
        return {"count": len(analyses), "analyses": analyses}

    @app.post("/api/analyze", response_model=AnalyzeResponse, status_code=201)
    async def analyze(payload: AnalyzeRequest) -> dict[str, object]:
        repo = resolve_repo_path(payload.repo_path, active.analysis_root)
        depth = payload.max_commits if payload.max_commits is not None else active.max_commits
        result = await asyncio.to_thread(
            analyze_repository,
            repo,
            max_commits=depth,
            max_file_bytes=active.max_file_bytes,
            workers=active.workers,
        )
        await asyncio.to_thread(store.save_analysis, result)
        return store.summary(result.id)

    @app.get("/api/analysis/{analysis_id}", response_model=AnalysisDetailResponse)
    async def get_analysis(analysis_id: str) -> dict[str, object]:
        if not re.match(ANALYSIS_ID_PATTERN, analysis_id):
            raise AnalysisNotFound(f"analysis {analysis_id} does not exist")
        return await asyncio.to_thread(store.detail, analysis_id)

    @app.get("/api/analysis/{analysis_id}/file", response_model=FileResponse)
    async def get_file(
        analysis_id: str,
        path: str = Query(min_length=1, max_length=1024),
    ) -> dict[str, object]:
        if not re.match(ANALYSIS_ID_PATTERN, analysis_id):
            raise AnalysisNotFound(f"analysis {analysis_id} does not exist")
        safe_path = validate_file_path(path)
        functions = await asyncio.to_thread(store.file_functions, analysis_id, safe_path)
        return {"analysis_id": analysis_id, "path": safe_path, "functions": functions}

    @app.get("/api/analysis/{analysis_id}/lineage/{lineage_id}", response_model=LineageResponse)
    async def get_lineage(analysis_id: str, lineage_id: str) -> dict[str, object]:
        if not re.match(ANALYSIS_ID_PATTERN, analysis_id):
            raise AnalysisNotFound(f"analysis {analysis_id} does not exist")
        return await asyncio.to_thread(store.lineage_detail, analysis_id, lineage_id)

    web_root = Path(__file__).resolve().parent.parent / "web" / "dist"
    if web_root.is_dir():
        app.mount("/", StaticFiles(directory=str(web_root), html=True), name="ui")

    return app
