"""管理 API（需求文档 8.2）。全部需要 X-Admin-Token 鉴权。"""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app import cache, db, search
from app.config import get_rules, get_settings, reload_rules
from app.llm.client import USAGE, get_llm
from app.pipeline import sync

router = APIRouter(tags=["admin"], prefix="/admin")


async def require_admin(x_admin_token: str = Header(..., alias="X-Admin-Token")) -> None:
    expected = get_settings().admin_token
    if not expected:
        raise HTTPException(status_code=503, detail="ADMIN_TOKEN not configured on server")
    # 常量时间比较，避免通过响应时间侧信道逐字符猜 token
    import hmac

    if not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(status_code=401, detail="invalid admin token")


ADMIN = [Depends(require_admin)]


# ═══════════════════════════════════════════════════
# 运营面板
# ═══════════════════════════════════════════════════
@router.get("/dashboard", dependencies=ADMIN)
async def dashboard() -> dict[str, Any]:
    pool = await db.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status='active')   AS active,
               count(*) FILTER (WHERE status='watch')    AS watch,
               count(*) FILTER (WHERE status='removed')  AS removed,
               count(*) FILTER (WHERE status='rejected') AS rejected,
               count(*) FILTER (WHERE status='pending')  AS pending,
               count(*) AS total,
               avg(total_score) FILTER (WHERE status='active') AS avg_score,
               count(*) FILTER (WHERE status='active' AND cardinality(risk_flags) > 0) AS risky
        FROM projects
        """
    )
    caps = await db.fetchrow(
        """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE embedding IS NOT NULL) AS with_embedding,
               count(*) FILTER (WHERE generated_by IN ('llm','hybrid')) AS by_llm,
               count(*) FILTER (WHERE reviewed) AS reviewed
        FROM project_capabilities
        """
    )
    queries = await db.fetchrow(
        """
        SELECT count(*) AS total_7d,
               count(*) FILTER (WHERE result_ids = '{}' OR result_ids IS NULL) AS zero_result,
               count(*) FILTER (WHERE clicked_id IS NOT NULL) AS clicked,
               count(*) FILTER (WHERE feedback = 0) AS negative,
               count(*) FILTER (WHERE degraded) AS degraded,
               avg(latency_ms) AS avg_latency_ms,
               avg(CASE WHEN cardinality(result_scores) > 0 THEN result_scores[1] END) AS avg_top_score
        FROM query_log WHERE created_at > now() - interval '7 days'
        """
    )
    jobs = await db.fetch(
        """
        SELECT DISTINCT ON (job_name) job_name, status, started_at, finished_at, error
        FROM job_runs ORDER BY job_name, started_at DESC
        """
    )
    daily_changes = await db.fetch(
        """
        SELECT change_type, count(*) AS count FROM change_log
        WHERE created_at > now() - interval '1 day' GROUP BY 1 ORDER BY 2 DESC
        """
    )

    # 监控阈值告警（13.1 / 13.2）
    monitoring = get_rules().section("monitoring")
    alerts: list[dict[str, str]] = []
    active = pool["active"] or 0
    if active < int(monitoring.get("active_pool_min", 8000)):
        alerts.append({"level": "warning", "metric": "active_pool", "message": f"精品池仅 {active} 个，低于下限 {monitoring.get('active_pool_min')}"})
    elif active > int(monitoring.get("active_pool_max", 12000)):
        alerts.append({"level": "warning", "metric": "active_pool", "message": f"精品池 {active} 个，超过上限 {monitoring.get('active_pool_max')}"})

    total_7d = queries["total_7d"] or 0
    if total_7d:
        zero_rate = (queries["zero_result"] or 0) / total_7d
        if zero_rate > float(monitoring.get("zero_result_rate_max", 0.10)):
            alerts.append({"level": "warning", "metric": "zero_result_rate", "message": f"无结果率 {zero_rate:.1%} 超阈值"})
        avg_top = float(queries["avg_top_score"] or 0)
        if avg_top and avg_top < float(monitoring.get("match_avg_score_min", 60)):
            alerts.append({"level": "warning", "metric": "match_avg_score", "message": f"平均首位匹配分 {avg_top:.1f} 低于 {monitoring.get('match_avg_score_min')}"})

    removed_today = next((r["count"] for r in daily_changes if r["change_type"] == "status_change"), 0)
    if removed_today > int(monitoring.get("daily_removed_max", 50)):
        alerts.append({"level": "warning", "metric": "daily_changes", "message": f"单日状态变更 {removed_today} 次，规则可能异常"})

    for job in jobs:
        if job["status"] == "failed":
            alerts.append({"level": "error", "metric": "job", "message": f"任务 {job['job_name']} 最近一次执行失败"})

    queue_depth = await db.fetchval(
        "SELECT count(*) FROM projects WHERE status = 'pending' AND last_synced_at IS NULL"
    )
    oldest_sync = await db.fetchval(
        "SELECT min(last_synced_at) FROM projects WHERE status IN ('active','watch')"
    )

    from app.scheduler import scheduler_jobs

    return {
        "pool": {**dict(pool), "avg_score": round(float(pool["avg_score"] or 0), 1)},
        "build_queue": {
            "pending": queue_depth or 0,
            "oldest_synced_at": oldest_sync.isoformat() if oldest_sync else None,
        },
        "scheduler": scheduler_jobs(),
        "capabilities": dict(caps),
        "queries_7d": {
            **{k: v for k, v in dict(queries).items() if k not in ("avg_latency_ms", "avg_top_score")},
            "avg_latency_ms": int(queries["avg_latency_ms"] or 0),
            "avg_top_score": round(float(queries["avg_top_score"] or 0), 1),
        },
        "jobs": [
            {
                "job_name": j["job_name"], "status": j["status"],
                "started_at": j["started_at"].isoformat() if j["started_at"] else None,
                "finished_at": j["finished_at"].isoformat() if j["finished_at"] else None,
                "error": j["error"],
            }
            for j in jobs
        ],
        "changes_1d": [dict(c) for c in daily_changes],
        "llm_usage": USAGE.as_dict(),
        "llm_available": get_llm().available,
        "meilisearch": {"healthy": await search.healthy(), "documents": await search.document_count()},
        "redis_healthy": await cache.healthy(),
        "alerts": alerts,
    }


# ═══════════════════════════════════════════════════
# 观察池 / 项目管理
# ═══════════════════════════════════════════════════
# order_by 会拼进 SQL 的 ORDER BY。请求层有 Literal 校验，但 SQL 拼接的安全
# 不能只依赖框架行为 —— 任何绕过路由层的内部分支都会直接命中 f-string，
# 这里做一层应用侧显式白名单（纵深防御），非法值一律 400。
ALLOWED_ADMIN_ORDER_BY = frozenset({"total_score", "stars", "last_evaluated_at"})


def checked_order_by(order_by: str) -> str:
    if order_by not in ALLOWED_ADMIN_ORDER_BY:
        raise ValueError(f"invalid order_by: {order_by!r}")
    return order_by


@router.get("/projects", dependencies=ADMIN)
async def admin_projects(
    status: str = Query("watch", description="active/watch/removed/rejected/pending"),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
    order_by: Literal["total_score", "stars", "last_evaluated_at"] = "total_score",
) -> dict[str, Any]:
    try:
        checked_order_by(order_by)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    total = await db.fetchval("SELECT count(*) FROM projects WHERE status = $1", status)
    rows = await db.fetch(
        f"""
        SELECT repo_id, full_name, language, stars, total_score, status,
               watch_fail_count, risk_flags, reject_reason, last_evaluated_at,
               auto_qualified, auto_channel_type, depended_on_by_count, contributors_count
        FROM projects WHERE status = $1
        ORDER BY {order_by} DESC NULLS LAST LIMIT $2 OFFSET $3
        """,
        status,
        per_page,
        (page - 1) * per_page,
    )
    return {
        "status": status, "total": total or 0, "page": page, "per_page": per_page,
        "results": [
            {
                **dict(r),
                "total_score": round(float(r["total_score"] or 0), 1),
                "last_evaluated_at": r["last_evaluated_at"].isoformat() if r["last_evaluated_at"] else None,
            }
            for r in rows
        ],
    }


@router.post("/re-evaluate/{repo_id}", dependencies=ADMIN)
async def re_evaluate(repo_id: int, refetch: bool = Query(False, description="是否先重新采集")) -> dict[str, Any]:
    row = await db.fetchrow("SELECT full_name FROM projects WHERE repo_id = $1", repo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="project not found")

    collected = None
    if refetch:
        collected = await sync.collect_repos([row["full_name"]])
    summary = await sync.evaluate_projects([repo_id])
    await sync.generate_capabilities([repo_id], only_changed=False)
    await sync.sync_search(repo_ids=[repo_id])
    await cache.invalidate_project_caches(repo_id)

    after = await db.fetchrow(
        "SELECT status, total_score, risk_flags, reject_reason FROM projects WHERE repo_id = $1", repo_id
    )
    return {
        "repo_id": repo_id, "full_name": row["full_name"],
        "collected": collected, "summary": summary,
        "result": {**dict(after), "total_score": round(float(after["total_score"] or 0), 1)},
    }


# ═══════════════════════════════════════════════════
# 黑白名单
# ═══════════════════════════════════════════════════
class ListEntry(BaseModel):
    repo_id: int
    full_name: str | None = None
    reason: str = Field(..., min_length=1, max_length=500)
    exempt_rules: list[str] = Field(default_factory=list)
    added_by: str = "admin"


@router.get("/blacklist", dependencies=ADMIN)
async def get_blacklist() -> dict[str, Any]:
    rows = await db.fetch("SELECT * FROM blacklist ORDER BY added_at DESC")
    return {"total": len(rows), "items": [
        {**dict(r), "added_at": r["added_at"].isoformat() if r["added_at"] else None} for r in rows
    ]}


@router.post("/blacklist", dependencies=ADMIN)
async def add_blacklist(entry: ListEntry) -> dict[str, Any]:
    await db.execute(
        """
        INSERT INTO blacklist (repo_id, full_name, reason, added_by) VALUES ($1,$2,$3,$4)
        ON CONFLICT (repo_id) DO UPDATE SET reason = EXCLUDED.reason, added_by = EXCLUDED.added_by
        """,
        entry.repo_id, entry.full_name, entry.reason, entry.added_by,
    )
    # 黑名单是"立即生效"的语义，必须马上下架而不是等下次定时任务
    await db.execute(
        "UPDATE projects SET status = 'removed', reject_reason = $2 WHERE repo_id = $1",
        entry.repo_id, f"黑名单：{entry.reason}",
    )
    await search.delete_documents([entry.repo_id])
    await cache.invalidate_project_caches(entry.repo_id)
    await db.log_change(entry.repo_id, "blacklist_add", None, entry.model_dump(), entry.reason)
    return {"repo_id": entry.repo_id, "blacklisted": True, "removed_from_pool": True}


@router.delete("/blacklist/{repo_id}", dependencies=ADMIN)
async def remove_blacklist(repo_id: int) -> dict[str, Any]:
    result = await db.execute("DELETE FROM blacklist WHERE repo_id = $1", repo_id)
    if result.endswith("0"):
        raise HTTPException(status_code=404, detail="not in blacklist")
    await db.log_change(repo_id, "blacklist_remove", None, None, "移出黑名单，下次评估时重新参与筛选")
    return {"repo_id": repo_id, "blacklisted": False}


@router.get("/whitelist", dependencies=ADMIN)
async def get_whitelist() -> dict[str, Any]:
    rows = await db.fetch("SELECT * FROM whitelist ORDER BY added_at DESC")
    return {"total": len(rows), "items": [
        {**dict(r), "added_at": r["added_at"].isoformat() if r["added_at"] else None} for r in rows
    ]}


@router.post("/whitelist", dependencies=ADMIN)
async def add_whitelist(entry: ListEntry) -> dict[str, Any]:
    allowed = set(get_rules().get("utility_gate.whitelist_exempt") or [])
    invalid = set(entry.exempt_rules) - allowed
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"exempt_rules {sorted(invalid)} not allowed; rules.yaml permits only {sorted(allowed)}",
        )
    await db.execute(
        """
        INSERT INTO whitelist (repo_id, full_name, reason, exempt_rules, added_by)
        VALUES ($1,$2,$3,$4,$5)
        ON CONFLICT (repo_id) DO UPDATE SET reason = EXCLUDED.reason,
            exempt_rules = EXCLUDED.exempt_rules, added_by = EXCLUDED.added_by
        """,
        entry.repo_id, entry.full_name, entry.reason, entry.exempt_rules, entry.added_by,
    )
    await db.log_change(entry.repo_id, "whitelist_add", None, entry.model_dump(), entry.reason)
    return {"repo_id": entry.repo_id, "whitelisted": True, "exempt_rules": entry.exempt_rules}


@router.delete("/whitelist/{repo_id}", dependencies=ADMIN)
async def remove_whitelist(repo_id: int) -> dict[str, Any]:
    result = await db.execute("DELETE FROM whitelist WHERE repo_id = $1", repo_id)
    if result.endswith("0"):
        raise HTTPException(status_code=404, detail="not in whitelist")
    await db.log_change(repo_id, "whitelist_remove", None, None, "移出白名单")
    return {"repo_id": repo_id, "whitelisted": False}


# ═══════════════════════════════════════════════════
# 能力标签人工校准（4.3 第三层）
# ═══════════════════════════════════════════════════
class CapabilityEdit(BaseModel):
    capability_tags: list[str] | None = None
    use_cases: list[str] | None = None
    tech_stack_tags: list[str] | None = None
    capability_summary: str | None = Field(None, max_length=500)
    team_fit: Literal["solo", "small-team", "any"] | None = None
    setup_complexity: int | None = Field(None, ge=1, le=5)
    ops_burden: int | None = Field(None, ge=1, le=5)
    mark_reviewed: bool = True
    regenerate_embedding: bool = True


@router.put("/capabilities/{repo_id}", dependencies=ADMIN)
async def edit_capabilities(repo_id: int, edit: CapabilityEdit) -> dict[str, Any]:
    before = await db.fetchrow("SELECT * FROM project_capabilities WHERE repo_id = $1", repo_id)
    if before is None:
        raise HTTPException(status_code=404, detail="no capability profile; generate it first")

    updates = edit.model_dump(exclude_none=True, exclude={"mark_reviewed", "regenerate_embedding"})
    if not updates and not edit.mark_reviewed:
        raise HTTPException(status_code=400, detail="nothing to update")

    fields, values = [], []
    for i, (key, value) in enumerate(updates.items(), start=2):
        fields.append(f"{key} = ${i}")
        values.append(value)
    fields.append("generated_by = 'manual'")
    fields.append(f"reviewed = {'TRUE' if edit.mark_reviewed else 'FALSE'}")
    fields.append("confidence = 1.0")
    fields.append("generated_at = now()")

    await db.execute(
        f"UPDATE project_capabilities SET {', '.join(fields)} WHERE repo_id = $1", repo_id, *values
    )

    # 摘要/标签改了，向量必须跟着重算，否则语义检索仍用旧内容
    if edit.regenerate_embedding:
        from app.llm.embeddings import build_embedding_text, embed_one, to_pgvector

        row = await db.fetchrow(
            """
            SELECT c.capability_summary, c.capability_tags, c.use_cases, p.description
            FROM project_capabilities c JOIN projects p ON p.repo_id = c.repo_id
            WHERE c.repo_id = $1
            """,
            repo_id,
        )
        vector, mode = await embed_one(
            build_embedding_text(
                row["capability_summary"], row["capability_tags"], row["use_cases"], row["description"]
            )
        )
        await db.execute(
            "UPDATE project_capabilities SET embedding = $2::vector WHERE repo_id = $1",
            repo_id, to_pgvector(vector),
        )

    await sync.sync_search(repo_ids=[repo_id])
    await cache.invalidate_project_caches(repo_id)
    await db.log_change(
        repo_id, "capability_edit",
        {k: before[k] for k in updates if k in before}, updates, "人工校准能力标签",
    )
    after = await db.fetchrow(
        """
        SELECT capability_tags, use_cases, tech_stack_tags, capability_summary,
               team_fit, setup_complexity, ops_burden, generated_by, reviewed
        FROM project_capabilities WHERE repo_id = $1
        """,
        repo_id,
    )
    return {"repo_id": repo_id, "updated": dict(after)}


# ═══════════════════════════════════════════════════
# 展示信息 / Featured
# ═══════════════════════════════════════════════════
class DisplayEdit(BaseModel):
    display_name: str | None = None
    short_desc: str | None = Field(None, max_length=300)
    long_desc: str | None = None
    logo_url: str | None = None
    website_url: str | None = None
    doc_url: str | None = None
    category_tags: list[str] | None = None
    featured: bool | None = None
    featured_order: int | None = None


@router.put("/display/{repo_id}", dependencies=ADMIN)
async def edit_display(repo_id: int, edit: DisplayEdit) -> dict[str, Any]:
    exists = await db.fetchval("SELECT 1 FROM projects WHERE repo_id = $1", repo_id)
    if not exists:
        raise HTTPException(status_code=404, detail="project not found")

    payload = edit.model_dump(exclude_none=True)
    if not payload:
        raise HTTPException(status_code=400, detail="nothing to update")

    columns = list(payload)
    placeholders = ", ".join(f"${i}" for i in range(2, len(columns) + 2))
    conflict_updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns)
    await db.execute(
        f"""
        INSERT INTO project_display (repo_id, {', '.join(columns)})
        VALUES ($1, {placeholders})
        ON CONFLICT (repo_id) DO UPDATE SET {conflict_updates}, updated_at = now()
        """,
        repo_id, *[payload[c] for c in columns],
    )
    await sync.sync_search(repo_ids=[repo_id])
    await cache.invalidate_project_caches(repo_id)
    await db.log_change(repo_id, "display_edit", None, payload, "编辑展示信息")
    return {"repo_id": repo_id, "updated": payload}


# ═══════════════════════════════════════════════════
# 审计日志 / 查询日志分析（12.2）
# ═══════════════════════════════════════════════════
@router.get("/change-log", dependencies=ADMIN)
async def change_log(
    repo_id: int | None = None,
    change_type: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    conditions, args = ["1=1"], []
    if repo_id:
        args.append(repo_id)
        conditions.append(f"repo_id = ${len(args)}")
    if change_type:
        args.append(change_type)
        conditions.append(f"change_type = ${len(args)}")
    args.append(limit)
    rows = await db.fetch(
        f"""
        SELECT id, repo_id, change_type, old_value, new_value, reason, created_at
        FROM change_log WHERE {' AND '.join(conditions)}
        ORDER BY created_at DESC LIMIT ${len(args)}
        """,
        *args,
    )
    return {"items": [
        {**dict(r), "created_at": r["created_at"].isoformat() if r["created_at"] else None} for r in rows
    ]}


@router.get("/query-log/analysis", dependencies=ADMIN)
async def query_log_analysis(days: int = Query(7, ge=1, le=90)) -> dict[str, Any]:
    """12.2 周度分析的四条 SQL。

    用 make_interval(days => $1) 而不是 ($1)::interval：后者会让 asyncpg 把参数
    推断成 interval 类型并要求传 timedelta，传字符串直接报 DataError。
    """
    top_domains = await db.fetch(
        """
        SELECT parsed_intent->>'domain' AS domain, count(*) AS cnt
        FROM query_log
        WHERE created_at > now() - make_interval(days => $1)
          AND COALESCE(parsed_intent->>'domain', '') <> ''
        GROUP BY 1 ORDER BY cnt DESC LIMIT 50
        """,
        days,
    )
    low_match = await db.fetch(
        """
        SELECT raw_query, parsed_intent, result_scores[1] AS top_score, created_at
        FROM query_log
        WHERE created_at > now() - make_interval(days => $1)
          AND cardinality(result_scores) > 0 AND result_scores[1] < 60
        ORDER BY created_at DESC LIMIT 100
        """,
        days,
    )
    high_impression_low_click = await db.fetch(
        """
        SELECT result_ids[1] AS repo_id, count(*) AS impressions
        FROM query_log
        WHERE clicked_id IS NULL AND created_at > now() - make_interval(days => $1)
          AND cardinality(result_ids) > 0
        GROUP BY 1 HAVING count(*) > 20 ORDER BY impressions DESC LIMIT 50
        """,
        days,
    )
    negative = await db.fetch(
        """
        SELECT raw_query, parsed_intent, result_ids, created_at
        FROM query_log
        WHERE feedback = 0 AND created_at > now() - make_interval(days => $1)
        ORDER BY created_at DESC LIMIT 100
        """,
        days,
    )
    missing_tags = await db.fetch(
        """
        SELECT tag, count(*) AS demand
        FROM query_log q
        CROSS JOIN LATERAL jsonb_array_elements_text(
            COALESCE(q.parsed_intent->'capabilities_needed', '[]'::jsonb)) AS tag
        WHERE q.created_at > now() - make_interval(days => $1)
          AND NOT EXISTS (
              SELECT 1 FROM project_capabilities c
              JOIN projects p ON p.repo_id = c.repo_id
              WHERE p.status = 'active' AND tag = ANY(c.capability_tags)
          )
        GROUP BY 1 ORDER BY demand DESC LIMIT 30
        """,
        days,
    )

    return {
        "days": days,
        "top_domains": [dict(r) for r in top_domains],
        "low_match_queries": [
            {
                "raw_query": r["raw_query"], "top_score": round(float(r["top_score"] or 0), 1),
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in low_match
        ],
        "high_impression_low_click": [dict(r) for r in high_impression_low_click],
        "negative_feedback": [
            {
                "raw_query": r["raw_query"], "result_ids": r["result_ids"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in negative
        ],
        # 12.3："某类查询匹配度持续<60 → 检查能力标签是否缺失"
        "demanded_but_missing_tags": [dict(r) for r in missing_tags],
    }


# ═══════════════════════════════════════════════════
# 任务手动触发
# ═══════════════════════════════════════════════════
@router.post("/jobs/{job_name}", dependencies=ADMIN)
async def trigger_job(
    job_name: Literal[
        "discover", "backfill", "daily_sync", "weekly_full", "monthly_reeval",
        "evaluate", "capabilities", "sync_search", "refresh_redis",
        "snapshot_growth", "reclassify", "dependents", "detect_risks",
        "rebuild_vector_index",
    ],
    limit: int | None = Query(None, ge=1, le=50000),
    use_llm: bool = True,
    full: bool = False,
) -> dict[str, Any]:
    """手动触发流水线任务。同步执行 —— 运维需要看到结果而不是"已提交"。

    discover 会跑几分钟（Search API 30次/分钟限速），backfill 单批约 1-3 分钟。
    """
    handlers = {
        "discover": lambda: sync.discover_and_enqueue(max_repos=limit or 30000),
        "backfill": lambda: sync.backfill_pending(batch=limit),
        "daily_sync": lambda: sync.daily_sync(max_repos=limit),
        "weekly_full": lambda: sync.weekly_full(discover_limit=limit or 300),
        "monthly_reeval": sync.monthly_reeval,
        "evaluate": sync.evaluate_projects,
        "capabilities": lambda: sync.generate_capabilities(
            only_changed=not full, use_llm=use_llm, limit=limit
        ),
        "sync_search": lambda: sync.sync_search(full=full),
        "refresh_redis": sync.refresh_redis,
        "snapshot_growth": sync.snapshot_growth,
        "reclassify": sync.reclassify_all,
        "dependents": lambda: sync.refresh_dependents(limit=limit or 200),
        "detect_risks": sync.detect_realtime_risks,
        "rebuild_vector_index": sync.rebuild_vector_index,
    }
    result = await handlers[job_name]()
    return {"job": job_name, "result": result}


class CollectRequest(BaseModel):
    full_names: list[str] = Field(..., min_length=1, max_length=200)
    evaluate: bool = True
    generate_capabilities: bool = True


@router.post("/collect", dependencies=ADMIN)
async def collect(request: CollectRequest) -> dict[str, Any]:
    """手动采集指定仓库（"建议新项目"入口的后端）。"""
    result: dict[str, Any] = {"collect": await sync.collect_repos(request.full_names)}
    repo_ids = [
        r["repo_id"]
        for r in await db.fetch(
            "SELECT repo_id FROM projects WHERE full_name = ANY($1)", request.full_names
        )
    ]
    if request.evaluate and repo_ids:
        result["evaluate"] = await sync.evaluate_projects(repo_ids)
    if request.generate_capabilities and repo_ids:
        result["capabilities"] = await sync.generate_capabilities(repo_ids, only_changed=False)
        result["vector_index"] = await sync.rebuild_vector_index()
    if repo_ids:
        result["search"] = await sync.sync_search(repo_ids=repo_ids)
        result["redis"] = await sync.refresh_redis()
    return result


@router.post("/rules/reload", dependencies=ADMIN)
async def rules_reload() -> dict[str, Any]:
    """热加载 rules.yaml（5.1 配置在 Git，改完不必重启容器）。"""
    rules = reload_rules()
    return {"reloaded": True, "sections": sorted(rules.raw.keys())}


@router.get("/rules", dependencies=ADMIN)
async def get_current_rules() -> dict[str, Any]:
    return get_rules().raw
