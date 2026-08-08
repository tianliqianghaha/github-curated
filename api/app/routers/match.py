"""AI 匹配 / 追问细化 / 对比 / 双向联动（需求文档 6.x / 8.3 / 9.10）。"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import cache, db
from app.config import get_rules
from app.llm.client import get_llm
from app.match import compare as compare_mod
from app.match.engine import run_match
from app.match.intent import (
    empty_intent,
    intent_hash,
    normalize_intent,
    parse_intent,
    refine_intent,
)
from app.match.reasons import attach_reasons, follow_up_suggestions
from app.routers.explore import serialize_project

log = logging.getLogger(__name__)
router = APIRouter(tags=["match"])


class MatchRequest(BaseModel):
    query: str = Field("", max_length=2000, description="自然语言需求")
    scenario_slug: str | None = Field(None, description="从场景模板发起时传 slug")
    intent: dict[str, Any] | None = Field(None, description="直接传结构化 intent（筛选页→AI 联动用）")
    session_id: str | None = None
    saved_stack: dict[str, Any] | None = Field(None, description="我的技术栈，自动叠加约束")
    limit: int | None = Field(None, ge=1, le=20)
    with_reasons: bool = True


class RefineRequest(BaseModel):
    session_id: str
    message: str = Field(..., min_length=1, max_length=1000)
    limit: int | None = Field(None, ge=1, le=20)
    with_reasons: bool = True


class CompareRequest(BaseModel):
    repo_ids: list[int] = Field(..., min_length=1, max_length=4)
    intent: dict[str, Any] | None = None
    session_id: str | None = None


def _result_payload(project: dict[str, Any]) -> dict[str, Any]:
    """8.3 规定的结果字段。"""
    base = serialize_project(project)
    return {
        "rank": project.get("rank"),
        "repo_id": base["repo_id"],
        "full_name": base["full_name"],
        "match_score": int(round(float(project.get("match_score") or 0))),
        "match_reason": project.get("match_reason"),
        "match_detail": project.get("match_detail") or {},
        "capability_summary": base["capability_summary"],
        "capability_tags": base["capability_tags"],
        "use_cases": base["use_cases"],
        "stars": base["stars"],
        "language": base["language"],
        "license": base["license"],
        "depended_on_by_count": base["depended_on_by_count"],
        "contributors_count": base["contributors_count"],
        "total_score": base["total_score"],
        "setup_complexity": base["setup_complexity"],
        "ops_burden": base["ops_burden"],
        "team_fit": base["team_fit"],
        "url": base["url"],
        "is_ai_related": base["is_ai_related"],
        "ai_category": base["ai_category"],
        "risk_flags": base["risk_flags"],
        "latest_release_at": base["latest_release_at"],
        "last_commit_at": base["last_commit_at"],
    }


async def _log_query(
    session_id: str,
    raw_query: str,
    intent: dict[str, Any],
    results: list[dict[str, Any]],
    latency_ms: int,
    degraded: bool,
) -> None:
    """写 query_log（第十二章数据飞轮）。失败不能影响主流程。

    results 可能来自实时匹配（带 match_score）或缓存（已序列化的 payload），
    两种形状都要能取到 repo_id 和分数。
    """
    try:
        await db.execute(
            """
            INSERT INTO query_log (session_id, raw_query, parsed_intent, result_ids,
                                   result_scores, latency_ms, degraded)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            session_id,
            raw_query,
            intent,
            [int(r["repo_id"]) for r in results],
            [float(r.get("match_score") or 0) for r in results],
            latency_ms,
            degraded,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("query_log insert failed: %s", exc)


async def _execute(
    intent: dict[str, Any], *, session_id: str, limit: int | None, with_reasons: bool
) -> dict[str, Any]:
    """Step 2-6 + 缓存 + 日志。"""
    rules = get_rules()
    started = time.monotonic()
    cache_ttl_hours = int(rules.get("matching.cache_ttl_hours") or 24)
    key = intent_hash(intent)

    # 推荐缓存（11.2）：只在需要理由时用缓存，避免 with_reasons 差异污染
    if with_reasons:
        cached = await cache.cache_get(cache.CACHE_MATCH.format(key))
        if cached is None:
            row = await db.fetchrow(
                "SELECT results FROM recommendation_cache WHERE intent_hash = $1 AND expires_at > now()",
                key,
            )
            cached = row["results"] if row else None
        # 缓存是外部输入：跨版本部署时可能残留旧格式（例如曾被双重编码成
        # JSON 字符串的旧数据）。形状不对就当未命中重跑，绝不能因为脘缓存
        # 把整个匹配接口 500 掉
        if cached is not None and not isinstance(cached, dict):
            log.warning("discarding malformed cache entry for intent_hash=%s", key)
            cached = None
        if cached:
            cached = dict(cached)
            cached["session_id"] = session_id
            cached["cached"] = True
            # 命中缓存也必须写 query_log 和会话：
            # 12.1 要求"每次用户交互都记录"，否则高频查询（恰好是最容易命中缓存的）
            # 会在数据飞轮里集体消失，且后续的追问/反馈接口会因找不到会话而 404
            cached_results = cached.get("results") or []
            await cache.session_save(
                session_id,
                {"intent": intent, "last_results": [r["repo_id"] for r in cached_results]},
                ttl_seconds=int(rules.get("matching.session_ttl_hours") or 2) * 3600,
            )
            await _log_query(
                session_id,
                intent.get("raw_query") or "",
                intent,
                cached_results,
                int((time.monotonic() - started) * 1000),
                bool((cached.get("diagnostics") or {}).get("degraded")),
            )
            return cached

    results, diagnostics = await run_match(intent, limit=limit)

    reason_stats = {"total": len(results), "llm": 0, "template": len(results)}
    if with_reasons and results:
        reason_stats = await attach_reasons(intent, results)

    latency_ms = int((time.monotonic() - started) * 1000)
    payload = {
        "session_id": session_id,
        "intent": intent,
        "results": [_result_payload(r) for r in results],
        "follow_up_suggestions": follow_up_suggestions(
            intent, results, diagnostics.get("more_similar_count", 0)
        ),
        "need_clarification": intent.get("need_clarification") or None,
        "diagnostics": {
            **diagnostics,
            "latency_ms": latency_ms,
            "llm_available": get_llm().available,
            "reasons_by_llm": reason_stats["llm"],
            "reasons_by_template": reason_stats["template"],
            "degraded": bool(intent.get("degraded")) or diagnostics.get("embedding_mode") == "local",
        },
        "cached": False,
    }

    # 会话上下文存 Redis，TTL 2h（6.5）
    await cache.session_save(
        session_id,
        {"intent": intent, "last_results": [r["repo_id"] for r in results]},
        ttl_seconds=int(rules.get("matching.session_ttl_hours") or 2) * 3600,
    )

    if with_reasons and results:
        await cache.cache_set(cache.CACHE_MATCH.format(key), payload, ttl_seconds=cache_ttl_hours * 3600)
        try:
            await db.execute(
                """
                INSERT INTO recommendation_cache (intent_hash, parsed_intent, results, expires_at)
                VALUES ($1, $2, $3, now() + ($4 || ' hours')::interval)
                ON CONFLICT (intent_hash) DO UPDATE
                    SET results = EXCLUDED.results, parsed_intent = EXCLUDED.parsed_intent,
                        created_at = now(), expires_at = EXCLUDED.expires_at
                """,
                key,
                intent,
                payload,
                str(cache_ttl_hours),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("recommendation_cache write failed: %s", exc)

    await _log_query(
        session_id, intent.get("raw_query") or "", intent,
        results, latency_ms, payload["diagnostics"]["degraded"],
    )
    return payload


@router.post("/match")
async def match(request: MatchRequest, http_request: Request) -> dict[str, Any]:
    """自然语言 / 场景 / 结构化 intent → 推荐（8.1 /match）。"""
    if await cache.rate_limit_hit(f"match:{http_request.client.host if http_request.client else 'unknown'}", 60, 60):
        raise HTTPException(status_code=429, detail="too many requests, slow down")

    session_id = request.session_id or uuid.uuid4().hex[:16]

    if request.scenario_slug:
        row = await db.fetchrow(
            "SELECT name, preset_intent FROM scenario_templates WHERE slug = $1 AND is_active",
            request.scenario_slug,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="scenario not found")
        intent = normalize_intent(row["preset_intent"], request.query or row["name"])
        # 场景模板 + 用户补充说明时，把用户的话也解析一遍叠加上去
        if request.query:
            extra = await parse_intent(request.query, request.saved_stack)
            for tag in extra.get("capabilities_needed") or []:
                if tag not in intent["capabilities_needed"]:
                    intent["capabilities_needed"].append(tag)
            for lang in (extra.get("constraints") or {}).get("language") or []:
                if lang not in intent["constraints"]["language"]:
                    intent["constraints"]["language"].append(lang)
    elif request.intent:
        intent = normalize_intent(request.intent, request.query or request.intent.get("raw_query") or "")
    elif request.query.strip():
        intent = await parse_intent(request.query, request.saved_stack)
    else:
        raise HTTPException(status_code=400, detail="one of query / scenario_slug / intent is required")

    # 叠加"我的技术栈"（7.5 场景3）
    if request.saved_stack:
        for lang in request.saved_stack.get("language") or []:
            if lang not in intent["constraints"]["language"]:
                intent["constraints"]["language"].append(lang)
        if request.saved_stack.get("deployment") and intent["constraints"]["deployment"] == "any":
            intent["constraints"]["deployment"] = request.saved_stack["deployment"]

    return await _execute(
        intent, session_id=session_id, limit=request.limit, with_reasons=request.with_reasons
    )


@router.post("/match/refine")
async def match_refine(request: RefineRequest) -> dict[str, Any]:
    """追问细化（6.5）。从 Redis 取上一轮 intent，合并后重跑 Step 2-6。"""
    session = await cache.session_load(request.session_id)
    if not session or not session.get("intent"):
        raise HTTPException(
            status_code=404,
            detail="session expired or not found; start a new /match request",
        )

    intent = await refine_intent(session["intent"], request.message)
    return await _execute(
        intent, session_id=request.session_id, limit=request.limit, with_reasons=request.with_reasons
    )


@router.post("/compare")
async def compare_projects(request: CompareRequest) -> dict[str, Any]:
    """项目对比（6.6 / 9.7）。"""
    intent = request.intent
    if intent is None and request.session_id:
        session = await cache.session_load(request.session_id)
        intent = (session or {}).get("intent")
    intent = normalize_intent(intent, "") if intent else empty_intent()

    result, by_llm = await compare_mod.compare(intent, request.repo_ids)
    if not result["projects"]:
        raise HTTPException(status_code=404, detail="none of the given repo_ids are in the active pool")

    session_id = request.session_id or uuid.uuid4().hex[:16]
    try:
        await db.execute(
            """
            INSERT INTO compare_sessions (session_id, repo_ids, intent, result)
            VALUES ($1, $2, $3, $4)
            """,
            session_id,
            request.repo_ids,
            intent,
            result,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("compare_sessions insert failed: %s", exc)

    return {
        "session_id": session_id,
        "intent": intent,
        **result,
        "generated_by": "llm" if by_llm else "template",
    }


# ═══════════════════════════════════════════════════
# 9.10 双向联动
# ═══════════════════════════════════════════════════
class FiltersToIntentRequest(BaseModel):
    filters: dict[str, Any]


@router.post("/intent/from-filters")
async def intent_from_filters(request: FiltersToIntentRequest) -> dict[str, Any]:
    """筛选条件 → intent（「🤖 帮我精选」按钮）。"""
    filters = request.filters
    intent = empty_intent(raw_query="（来自筛选条件）")

    def as_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        return [v.strip() for v in str(value or "").split(",") if v.strip()]

    intent["capabilities_needed"] = (as_list(filters.get("capability_tags")) + as_list(filters.get("use_cases")))[:10]
    intent["constraints"]["language"] = as_list(filters.get("language"))[:6]

    licenses = as_list(filters.get("license"))
    from app.pipeline.scoring import PERMISSIVE_LICENSES

    if licenses and set(licenses) <= PERMISSIVE_LICENSES:
        intent["constraints"]["license_preference"] = "permissive"

    team_fits = as_list(filters.get("team_fit"))
    if "solo" in team_fits:
        intent["constraints"]["team_size"] = "solo"
    elif "small-team" in team_fits:
        intent["constraints"]["team_size"] = "small"

    complexities = [int(v) for v in as_list(filters.get("setup_complexity")) if v.isdigit()]
    if complexities and max(complexities) <= 2:
        intent["soft_preferences"].append("easy-to-setup")

    min_score = filters.get("min_score")
    min_depended = filters.get("min_depended")
    if (min_score and float(min_score) >= 90) or (min_depended and int(min_depended) >= 200):
        intent["constraints"]["maturity"] = "enterprise"

    if filters.get("is_ai_related") is True:
        intent["domain"] = "ai-application"
    if ai_categories := as_list(filters.get("ai_category")):
        for category in ai_categories:
            if category not in intent["capabilities_needed"]:
                intent["capabilities_needed"].append(category)

    # 筛选条件是用户明确指定的，置信度按定义就是满的
    intent["confidence"] = 1.0
    return {"intent": intent}


class IntentToFiltersRequest(BaseModel):
    intent: dict[str, Any] | None = None
    session_id: str | None = None
    repo_id: int | None = Field(None, description="传 repo_id 则用该项目的能力标签预填（详情页「找同类」）")


@router.post("/filters/from-intent")
async def filters_from_intent(request: IntentToFiltersRequest) -> dict[str, Any]:
    """intent 或某个项目 → 筛选条件（「切换列表视图」/「看更多同类」/「找同类」）。"""
    if request.repo_id:
        row = await db.fetchrow(
            """
            SELECT p.language, c.capability_tags, c.use_cases, c.team_fit, c.setup_complexity
            FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE p.repo_id = $1 AND p.status = 'active'
            """,
            request.repo_id,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="project not found")
        return {
            "filters": {
                "capability_tags": ",".join((row["capability_tags"] or [])[:5]),
                "use_cases": ",".join((row["use_cases"] or [])[:3]),
                "language": row["language"] or "",
                "sort": "total_score",
                "order": "desc",
            }
        }

    intent = request.intent
    if intent is None and request.session_id:
        session = await cache.session_load(request.session_id)
        intent = (session or {}).get("intent")
    if not intent:
        raise HTTPException(status_code=400, detail="intent or session_id or repo_id is required")

    constraints = intent.get("constraints") or {}
    filters: dict[str, Any] = {
        "capability_tags": ",".join((intent.get("capabilities_needed") or [])[:6]),
        "language": ",".join(constraints.get("language") or []),
        "sort": "total_score",
        "order": "desc",
    }
    if constraints.get("license_preference") == "permissive":
        filters["license_permissive"] = True
    if constraints.get("team_size") in ("solo", "small"):
        filters["team_fit"] = "solo,small-team"
        filters["setup_complexity"] = "1,2,3"
    if constraints.get("maturity") == "enterprise":
        filters["min_depended"] = 200
        filters["min_score"] = 88
    elif constraints.get("maturity") == "production":
        filters["min_contributors"] = 10
    if intent.get("goal") == "learn":
        filters["repo_kind"] = "tutorial,list,docs"
    if "easy-to-setup" in (intent.get("soft_preferences") or []):
        filters["setup_complexity"] = "1,2"

    return {"filters": filters}


# ═══════════════════════════════════════════════════
# 我的技术栈（7.5 场景3 / 9.10）
# ═══════════════════════════════════════════════════
class StackRequest(BaseModel):
    session_id: str = Field(..., min_length=4, max_length=64)
    stack: dict[str, Any]


@router.put("/my-stack")
async def save_stack(request: StackRequest) -> dict[str, Any]:
    await db.execute(
        """
        INSERT INTO user_stacks (session_id, stack, updated_at) VALUES ($1, $2, now())
        ON CONFLICT (session_id) DO UPDATE SET stack = EXCLUDED.stack, updated_at = now()
        """,
        request.session_id,
        request.stack,
    )
    return {"session_id": request.session_id, "stack": request.stack, "saved": True}


@router.get("/my-stack/{session_id}")
async def get_stack(session_id: str) -> dict[str, Any]:
    row = await db.fetchrow("SELECT stack, updated_at FROM user_stacks WHERE session_id = $1", session_id)
    if row is None:
        return {"session_id": session_id, "stack": {}, "found": False}
    return {
        "session_id": session_id,
        "stack": row["stack"],
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
        "found": True,
    }


# ═══════════════════════════════════════════════════
# 反馈（12.1 数据飞轮）
# ═══════════════════════════════════════════════════
class FeedbackRequest(BaseModel):
    session_id: str
    clicked_id: int | None = None
    feedback: int | None = Field(None, ge=0, le=1, description="1=有用 0=无用")


@router.post("/feedback")
async def feedback(request: FeedbackRequest) -> dict[str, Any]:
    updated = await db.execute(
        """
        UPDATE query_log SET
            clicked_id = COALESCE($2, clicked_id),
            feedback = COALESCE($3, feedback)
        WHERE id = (SELECT id FROM query_log WHERE session_id = $1 ORDER BY created_at DESC LIMIT 1)
        """,
        request.session_id,
        request.clicked_id,
        request.feedback,
    )
    return {"recorded": updated.endswith("1")}
