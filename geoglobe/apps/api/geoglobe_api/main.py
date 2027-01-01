"""FastAPI app exposing the internal Data Service API (ARCHITECTURE §4)."""

from __future__ import annotations

import asyncio
import threading

from fastapi import Depends, FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .agent.action import ActionConfig
from .agent.gateway import build_gateway
from .agent.llm import LLMClient
from .agent.mcp import MCPConnection
from .agent.orchestrator import AgentEvent, Orchestrator
from .cache import CacheBackend, build_cache, cache_key
from .config import VERSION, Settings, get_settings
from .models import (
    Catalog,
    GeoQueryRequest,
    GeoQueryResponse,
    RagHitModel,
    RagSearchRequest,
    RagSearchResponse,
    SqlQueryRequest,
    SqlQueryResponse,
)
from .quota import QuotaCounter, build_quota, check_question_quota
from .rag import RagService, RagUnavailable, build_rag_service
from .repository import (
    DataRepository,
    InMemoryRepository,
    SqlUnavailable,
    UnsupportedOperation,
)
from .security import (
    AuthContext,
    AuthUnavailable,
    JwtError,
    authenticate_ws,
    require_auth,
    require_scope,
)
from .sql_guard import SqlNotAllowed, validate_read_only_sql
from .tiles import InvalidTile, validate_tile
from .tracing import TraceRecorder, TraceStore, build_trace_store

_rag_singleton: RagService | None = None
_trace_store: TraceStore | None = None
_cache: CacheBackend | None = None
_quota: QuotaCounter | None = None


def get_cache() -> CacheBackend:
    global _cache
    if _cache is None:
        _cache = build_cache(get_settings().redis_url)
    return _cache


def get_quota() -> QuotaCounter:
    global _quota
    if _quota is None:
        _quota = build_quota(get_settings().redis_url)
    return _quota


def get_rag() -> RagService:
    global _rag_singleton
    if _rag_singleton is None:
        _rag_singleton = build_rag_service(get_settings())
    return _rag_singleton


def get_trace_store() -> TraceStore:
    global _trace_store
    if _trace_store is None:
        settings = get_settings()
        _trace_store = build_trace_store(settings.redis_url, settings.trace_buffer_size)
    return _trace_store


_repo_singleton: DataRepository | None = None
_mcp_connections: list[MCPConnection] | None = None


def get_mcp_connections() -> list[MCPConnection]:
    """One connection object per configured MCP server, shared across sessions so the
    tool-list cache is too."""
    global _mcp_connections
    if _mcp_connections is None:
        from .agent.mcp import HttpMCPConnection

        _mcp_connections = [
            HttpMCPConnection(name=s.name, url=s.url, headers=s.headers, timeout_s=s.timeout_s)
            for s in get_settings().mcp_servers
        ]
    return _mcp_connections


def build_repository(settings: Settings) -> DataRepository:
    if settings.database_url:
        from .postgis import PostgisRepository  # imported lazily so tests need no DB driver

        return PostgisRepository()
    return InMemoryRepository()


def get_repository() -> DataRepository:
    global _repo_singleton
    if _repo_singleton is None:
        _repo_singleton = build_repository(get_settings())
    return _repo_singleton


def build_llm(settings: Settings) -> LLMClient:
    if settings.agent_llm == "demo":
        from .agent.demo import DemoLLMClient

        return DemoLLMClient()
    from .agent.llm import AnthropicLLMClient

    return AnthropicLLMClient(
        api_key=settings.anthropic_api_key,
        max_tokens=settings.agent_max_tokens,
        effort=settings.agent_effort,
        refusal_fallbacks=settings.agent_refusal_fallbacks,
        progress_updates=settings.agent_progress_updates,
    )


def create_app(repository: DataRepository | None = None) -> FastAPI:
    app = FastAPI(title="GeoGlobe Data Service", version=VERSION)
    settings = get_settings()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    if repository is not None:
        global _repo_singleton, _cache
        _repo_singleton = repository
        _cache = None  # cached results belong to the previous repository

    @app.get("/health")
    def health() -> dict[str, str]:
        """Liveness: the process is up. Cheap; never touches dependencies."""
        return {"status": "ok", "version": VERSION, "environment": settings.environment}

    @app.get("/ready")
    def ready(response: Response) -> dict[str, str]:
        """Readiness: the repository answers (DB reachable, schema present)."""
        try:
            get_repository().catalog()
        except Exception as exc:  # any dependency failure → not ready
            response.status_code = 503
            return {"status": "unavailable", "detail": type(exc).__name__}
        return {"status": "ready"}

    @app.get("/auth/config")
    def auth_config(cfg: Settings = Depends(get_settings)) -> dict:
        """Public sign-in settings for the web app, read at runtime so one web image
        works with any identity provider. Contains no secrets."""
        oidc = None
        if cfg.oidc_issuer and cfg.oidc_client_id:
            oidc = {
                "issuer": cfg.oidc_issuer,
                "client_id": cfg.oidc_client_id,
                "audience": cfg.oidc_audience,
                "scopes": cfg.oidc_scopes,
                "token": cfg.oidc_token,
            }
        return {"auth_required": cfg.auth_required, "oidc": oidc}

    # Every data endpoint needs a signed-in caller with the matching scope (the same
    # scopes the agent's tools check); with auth disabled, everyone has them all.
    @app.get("/layers/catalog", response_model=Catalog)
    def catalog(
        repo: DataRepository = Depends(get_repository),
        _auth: AuthContext = Depends(require_scope("data")),
    ) -> Catalog:
        return Catalog(datasets=repo.catalog())

    @app.post("/query/geo", response_model=GeoQueryResponse)
    def query_geo(
        req: GeoQueryRequest,
        repo: DataRepository = Depends(get_repository),
        settings: Settings = Depends(get_settings),
        _auth: AuthContext = Depends(require_scope("data")),
    ) -> GeoQueryResponse:
        if req.limit > settings.max_rows:
            req.limit = settings.max_rows
        cache = get_cache()
        key = cache_key("geo", req.model_dump())
        cached = cache.get(key)
        if cached is not None:
            return GeoQueryResponse.model_validate_json(cached)
        try:
            resp = repo.query_geo(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        cache.set(key, resp.model_dump_json(), settings.query_cache_ttl_s)
        return resp

    @app.post("/query/sql", response_model=SqlQueryResponse)
    def query_sql(
        req: SqlQueryRequest,
        repo: DataRepository = Depends(get_repository),
        _auth: AuthContext = Depends(require_scope("data")),
    ) -> SqlQueryResponse:
        try:
            validate_read_only_sql(req.sql)  # reject early with a clear 400
        except SqlNotAllowed as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            cols, rows = repo.query_sql(req.sql, req.limit)
        except UnsupportedOperation as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        except SqlUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return SqlQueryResponse(columns=cols, rows=rows)

    @app.get("/tiles/{layer}/{z}/{x}/{y}.mvt")
    def tiles(
        layer: str,
        z: int,
        x: int,
        y: int,
        repo: DataRepository = Depends(get_repository),
        _auth: AuthContext = Depends(require_scope("data")),
    ) -> Response:
        try:
            validate_tile(z, x, y)  # reject bad coordinates before touching the repo
            data = repo.mvt_tile(layer, z, x, y)
        except InvalidTile as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UnsupportedOperation as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        return Response(content=data, media_type="application/vnd.mapbox-vector-tile")

    @app.post("/rag/search", response_model=RagSearchResponse)
    def rag_search(
        req: RagSearchRequest,
        rag: RagService = Depends(get_rag),
        _auth: AuthContext = Depends(require_scope("rag")),
    ) -> RagSearchResponse:
        try:
            hits = rag.search(req.query, bbox=req.bbox, k=req.k)
        except RagUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return RagSearchResponse(
            hits=[
                RagHitModel(
                    doc_id=h.doc_id,
                    title=h.title,
                    text=h.text,
                    longitude=h.longitude,
                    latitude=h.latitude,
                    score=h.score,
                )
                for h in hits
            ]
        )

    def _may_read(trace: dict, auth: AuthContext) -> bool:
        # A trace holds the user's question and tool inputs: only its owner, or an
        # operator with the `traces` scope, may read it.
        return "traces" in auth.scopes or trace.get("subject") == auth.subject

    @app.get("/traces")
    def list_traces(auth: AuthContext = Depends(require_auth)) -> list[dict]:
        """Recent NL-query traces: tool calls, patches, spans, tokens, cost. Replayable.
        Your own, or everyone's with the `traces` scope."""
        return [t for t in get_trace_store().list() if _may_read(t, auth)]

    @app.get("/traces/{trace_id}")
    def get_trace(trace_id: str, auth: AuthContext = Depends(require_auth)) -> dict:
        trace = get_trace_store().get(trace_id)
        if trace is None or not _may_read(trace, auth):  # 404 either way: no probing
            raise HTTPException(status_code=404, detail="trace not found")
        return trace

    @app.websocket("/ws/agent")
    async def agent_ws(ws: WebSocket) -> None:
        """One agent conversation per socket. Receive {query, scene?} (or {type: "reset"})
        and stream text_delta/text/tool_use/patch/notice/usage/done events."""
        settings = get_settings()
        # Accept first: the token arrives in the first message (see authenticate_ws), and
        # an accepted socket can tell the client *why* it is being closed.
        await ws.accept()
        try:
            auth = await authenticate_ws(ws, settings)
        except JwtError as exc:
            status = 503 if isinstance(exc, AuthUnavailable) else 401
            await ws.send_json(
                {"type": "error", "data": {"message": f"unauthorized: {exc}", "status": status}}
            )
            await ws.close(code=1008 if status == 401 else 1011)
            return
        if settings.auth_required:
            await ws.send_json({"type": "ready", "data": {"subject": auth.subject}})
        repo = get_repository()
        try:
            llm = build_llm(settings)
        except Exception as exc:  # SDK missing or no credentials
            await ws.send_json({"type": "error", "data": {"message": f"agent unavailable: {exc}"}})
            await ws.close()
            return

        # The gateway enforces this session's scopes on every tool call. Building it lists
        # the MCP servers' tools (network calls), so it runs off the event loop.
        gateway = await asyncio.to_thread(
            build_gateway,
            repo,
            rag=get_rag(),
            mcp_connections=get_mcp_connections(),
            action_config=ActionConfig(
                allowed_domains=[d.lower().strip(".") for d in settings.action_allowed_domains]
            ),
            granted_scopes=auth.scopes,
        )
        orchestrator = Orchestrator(
            llm=llm,
            gateway=gateway,
            planner_model=settings.agent_planner_model,
            fast_model=settings.agent_fast_model,
            max_turns=settings.agent_max_turns,
        )
        stop = threading.Event()
        try:
            while True:
                payload = await ws.receive_json()
                if payload.get("type") == "reset":
                    orchestrator.reset()  # the socket is one conversation; start over
                    await ws.send_json({"type": "reset", "data": {}})
                    continue
                query = payload.get("query", "")
                if not isinstance(query, str) or not query:
                    continue
                if len(query) > settings.agent_max_question_chars:
                    # Each question is sent to the model: a huge one costs real money.
                    await ws.send_json(
                        {
                            "type": "error",
                            "data": {
                                "message": "Question too long (limit "
                                f"{settings.agent_max_question_chars} characters).",
                                "status": 413,
                            },
                        }
                    )
                    continue
                if auth.expired():
                    # The socket outlives the token it was opened with; stop at expiry.
                    await ws.send_json(
                        {
                            "type": "error",
                            "data": {"message": "session expired: sign in again", "status": 401},
                        }
                    )
                    await ws.close(code=1008)
                    return
                limited = await asyncio.to_thread(
                    check_question_quota,
                    get_quota(),
                    auth.subject,
                    settings.agent_questions_per_minute,
                    settings.agent_questions_per_day,
                )
                if limited:
                    await ws.send_json({"type": "error", "data": {"message": limited, "status": 429}})
                    continue
                scene = payload.get("scene")
                await _stream_agent_run(
                    ws,
                    orchestrator,
                    query,
                    stop,
                    scene if isinstance(scene, dict) else None,
                    subject=auth.subject,
                )
        except WebSocketDisconnect:
            stop.set()  # a run still in its worker thread ends at its next step
            return
        except Exception as exc:
            stop.set()
            await ws.send_json({"type": "error", "data": {"message": str(exc)}})

    return app


async def _stream_agent_run(
    ws: WebSocket,
    orchestrator: Orchestrator,
    query: str,
    stop: threading.Event,
    scene: dict | None = None,
    subject: str | None = None,
) -> None:
    """Run one agent query in a worker thread and forward its events to the socket.

    The orchestrator is synchronous (blocking model calls, database queries, HTTP tool
    calls), so running it on the event loop would stall every other request on this
    worker for the whole run. Events cross back to the loop through a queue; streamed
    text deltas travel the same way, so they keep their order relative to other events.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue()

    def emit(event: AgentEvent | None) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, event)

    def work() -> None:
        recorder = TraceRecorder(query, subject=subject)
        try:
            for event in orchestrator.run(
                query,
                recorder=recorder,
                on_text_delta=lambda text: emit(AgentEvent("text_delta", {"text": text})),
                stop=stop,
                scene=scene,
            ):
                emit(event)
            get_trace_store().add(recorder.finish())
        finally:
            emit(None)

    worker = asyncio.ensure_future(asyncio.to_thread(work))
    try:
        while (event := await queue.get()) is not None:
            await ws.send_json({"type": event.type, "data": event.data})
    except BaseException:
        stop.set()
        raise
    await worker  # re-raise anything the run raised


app = create_app()
