"""FastAPI 应用入口。"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import cache, db, search
from app.config import get_rules, get_settings
from app.llm.client import USAGE, close_llm, get_llm
from app.routers import admin, discovery, distribution, explore, match, projects
from app.scheduler import shutdown_scheduler, start_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    log.info("starting %s", settings.site_name)

    applied = await db.run_migrations()
    if applied:
        log.info("applied migrations: %s", applied)

    # 上一个进程被杀/崩溃时，job_runs 会残留 status='running' 的僵尸行，
    # 让运维面板永远显示"任务运行中"。启动时统一标为中断。
    stale = await db.execute(
        """
        UPDATE job_runs SET status = 'failed', finished_at = now(),
               error = COALESCE(error, '') || '进程重启前未完成，状态由启动流程修正'
        WHERE status = 'running'
        """
    )
    if not stale.endswith(" 0"):
        log.warning("marked interrupted jobs as failed: %s", stale)

    await cache.get_client()
    await search.ensure_index()

    llm = get_llm()
    log.info(
        "llm=%s embedding=%s github_tokens=%d",
        "enabled" if llm.available else "DEGRADED (no LLM_API_KEY)",
        settings.llm_embedding_model if llm.available else "local-hash-fallback",
        len(settings.github_token_list),
    )

    if settings.scheduler_enabled:
        start_scheduler()

    yield

    shutdown_scheduler()
    await close_llm()
    await cache.close_client()
    await search.close_client()
    await db.close_pool()
    log.info("shutdown complete")


app = FastAPI(
    title="GitHub 精品项目严选 API",
    description=(
        "从 GitHub 严选 ≤1 万个生产可用项目，用 AI 理解每个项目能解决什么问题。\n\n"
        "两条路径：`POST /v1/match`（AI 对话匹配）· `GET /v1/explore`（结构化筛选）"
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    # 前端与 API 同源部署（web 容器反代 /api），跨域只为方便第三方集成公开只读接口
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_timing_header(request: Request, call_next: Any) -> Any:
    """记录耗时，超过监控阈值时打 warning（13.2 API P99 延迟）。"""
    started = time.monotonic()
    response = await call_next(request)
    elapsed_ms = (time.monotonic() - started) * 1000
    response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
    # API 版本化：客户端和第三方集成按此头判断响应结构是否兼容，
    # 后续引入 breaking change 时新端点统一走 v2 并在这里带出版本号
    response.headers["X-API-Version"] = app.version

    monitoring = get_rules().section("monitoring")
    threshold = float(
        monitoring.get("match_p99_ms", 3000)
        if request.url.path.startswith("/v1/match")
        else monitoring.get("api_p99_ms", 500)
    )
    if elapsed_ms > threshold:
        log.warning("slow request %s %s took %.0fms", request.method, request.url.path, elapsed_ms)
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """兜底：不把内部堆栈泄漏给调用方，但要完整记进日志。"""
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "internal server error", "path": request.url.path},
    )


# ── 路由注册。projects 必须在 explore 之后、且其内部子路径先注册 ──
app.include_router(explore.router, prefix="/v1")
app.include_router(discovery.router, prefix="/v1")
app.include_router(match.router, prefix="/v1")
app.include_router(distribution.router, prefix="/v1")
app.include_router(admin.router, prefix="/v1")
app.include_router(projects.router, prefix="/v1")


@app.get("/health", tags=["ops"])
async def health() -> dict[str, Any]:
    """健康检查。DB 不可用返回 degraded —— 容器编排据此重启。"""
    checks: dict[str, Any] = {}
    healthy = True

    try:
        checks["postgres"] = await db.fetchval("SELECT 1") == 1
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = False
        checks["postgres_error"] = str(exc)[:200]
        healthy = False

    # Redis / Meilisearch 挂了站点仍可用（有降级路径），只标记不判死
    checks["redis"] = await cache.healthy()
    checks["meilisearch"] = await search.healthy()
    checks["llm_configured"] = get_llm().available

    return {
        "status": "ok" if healthy else "degraded",
        "checks": checks,
        "version": app.version,
    }


@app.get("/v1/meta", tags=["ops"])
async def meta() -> dict[str, Any]:
    """站点元信息 + 方法论数据（供 /about 页面渲染，9.9）。"""
    settings = get_settings()
    rules = get_rules()
    llm = get_llm()

    pool = await db.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status='active') AS active,
               count(*) FILTER (WHERE status='watch') AS watch,
               count(*) FILTER (WHERE status='active' AND is_ai_related) AS ai,
               count(*) AS scanned,
               max(last_evaluated_at) AS last_evaluated
        FROM projects
        """
    )
    return {
        "site_name": settings.site_name,
        "version": app.version,
        "pool": {
            "active": pool["active"], "watch": pool["watch"], "ai": pool["ai"],
            "scanned": pool["scanned"],
            "last_evaluated": pool["last_evaluated"].isoformat() if pool["last_evaluated"] else None,
        },
        # 完整公开筛选规则（9.9 信任基石）
        "methodology": {
            "floor": rules.section("floor"),
            "utility_gate": rules.section("utility_gate"),
            "auto_qualify": rules.section("auto_qualify"),
            "scoring": rules.section("scoring"),
            "penalties": rules.section("penalties"),
            "watch_pool": rules.section("watch_pool"),
            "repo_kind": rules.section("repo_kind"),
            "ai_detection": {
                k: v for k, v in rules.section("ai_detection").items() if k != "categories"
            },
            "ai_categories": rules.get("ai_detection.categories") or [],
            "schedule": rules.section("schedule"),
        },
        "ai_layer": {
            "llm_enabled": llm.available,
            "capability_model": rules.get("capability_generation.llm_model") if llm.available else "rule-based only",
            "embedding_model": settings.llm_embedding_model if llm.available else "local hash fallback (1536d)",
            "embedding_dims": rules.get("capability_generation.embedding_dims"),
            "note": (
                "AI 能力标注由规则层 + LLM 层叠加生成，Top 200 由人工校准。"
                if llm.available
                else "当前未配置 LLM API Key，能力标注仅使用规则层，语义向量为本地降级实现，匹配精度低于完整模式。"
            ),
        },
        "disclaimer": [
            "License 信息来自 GitHub API，不构成法律建议，商用前请自行核实许可条款。",
            "AI 能力标注和推荐理由由模型生成，仅供选型参考，不保证准确。",
            "评分反映的是可维护性与生产可用性信号，不代表项目质量的绝对排序。",
        ],
        "llm_usage": USAGE.as_dict(),
    }
