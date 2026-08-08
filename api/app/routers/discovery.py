"""搜索 / 分类 / 排行榜 / 统计 / 场景模板（需求文档 8.1）。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query

from app import cache, db, search
from app.match.engine import PROJECT_FIELDS
from app.routers.explore import serialize_project

router = APIRouter(tags=["discovery"])


# ═══════════════════════════════════════════════════
# /search —— Meilisearch 优先，失败回退 PostgreSQL
# ═══════════════════════════════════════════════════
@router.get("/search")
async def search_projects(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    language: str | None = None,
    repo_kind: str | None = None,
    is_ai_related: bool | None = None,
) -> dict[str, Any]:
    filters = ["status = 'active'"]
    if language:
        filters.append("(" + " OR ".join(f'language = "{lang.strip()}"' for lang in language.split(",") if lang.strip()) + ")")
    if repo_kind:
        filters.append("(" + " OR ".join(f'repo_kind = "{k.strip()}"' for k in repo_kind.split(",") if k.strip()) + ")")
    if is_ai_related is not None:
        filters.append(f"is_ai_related = {str(is_ai_related).lower()}")

    result = await search.search(q, limit=limit, offset=offset, filters=" AND ".join(filters))
    if result is not None:
        return {
            "query": q,
            "engine": "meilisearch",
            "total": result["estimated_total"],
            "took_ms": result["processing_time_ms"],
            "results": result["hits"],
        }

    # 回退：trigram 相似度 + 精确前缀优先
    rows = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS},
               GREATEST(
                   similarity(p.full_name, $1),
                   similarity(COALESCE(p.description, ''), $1) * 0.7
               ) AS rank
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE p.status = 'active'
          AND (p.full_name ILIKE '%' || $1 || '%'
               OR p.description ILIKE '%' || $1 || '%'
               OR c.capability_summary ILIKE '%' || $1 || '%'
               OR $1 = ANY(p.topics)
               OR $1 = ANY(c.capability_tags))
        ORDER BY (p.full_name ILIKE $1 || '%') DESC, rank DESC, p.total_score DESC
        LIMIT $2 OFFSET $3
        """,
        q,
        limit,
        offset,
    )
    return {
        "query": q,
        "engine": "postgres-fallback",
        "total": len(rows),
        "took_ms": None,
        "results": [serialize_project(dict(row)) for row in rows],
    }


@router.get("/autocomplete")
async def autocomplete(q: str = Query(..., min_length=1, max_length=100), limit: int = Query(8, ge=1, le=20)) -> dict[str, Any]:
    """搜索框自动补全（5.3 用途）。"""
    result = await search.search(q, limit=limit, filters="status = 'active'")
    if result is not None:
        return {
            "suggestions": [
                {
                    "repo_id": hit.get("repo_id"),
                    "full_name": hit.get("full_name"),
                    "description": hit.get("description"),
                    "stars": hit.get("stars"),
                    "language": hit.get("language"),
                }
                for hit in result["hits"]
            ]
        }
    rows = await db.fetch(
        """
        SELECT repo_id, full_name, description, stars, language
        FROM projects WHERE status = 'active' AND full_name ILIKE '%' || $1 || '%'
        ORDER BY (full_name ILIKE $1 || '%') DESC, stars DESC LIMIT $2
        """,
        q,
        limit,
    )
    return {"suggestions": [dict(r) for r in rows]}


# ═══════════════════════════════════════════════════
# /categories
# ═══════════════════════════════════════════════════
@router.get("/categories")
async def categories() -> dict[str, Any]:
    if (cached := await cache.cache_get("cache:categories")) is not None:
        return cached

    rows = await db.fetch(
        """
        SELECT c.id, c.slug, c.name, c.parent_id, c.sort_order,
               (SELECT count(*) FROM project_categories pc
                JOIN projects p ON p.repo_id = pc.repo_id
                WHERE pc.category_id = c.id AND p.status = 'active') AS project_count
        FROM categories c ORDER BY c.parent_id NULLS FIRST, c.sort_order
        """
    )
    nodes = {r["id"]: {**dict(r), "children": []} for r in rows}
    roots: list[dict[str, Any]] = []
    for node in nodes.values():
        parent_id = node.pop("parent_id")
        if parent_id and parent_id in nodes:
            nodes[parent_id]["children"].append(node)
        else:
            roots.append(node)

    payload = {"categories": roots}
    await cache.cache_set("cache:categories", payload, ttl_seconds=1800)
    return payload


# ═══════════════════════════════════════════════════
# /leaderboard
# ═══════════════════════════════════════════════════
LEADERBOARD_COLUMNS = {
    "stars": "p.stars",
    "score": "p.total_score",
    "depended": "p.depended_on_by_count",
    "growth30": "p.star_gain_30d",
    "growth7": "p.star_gain_7d",
    "ai": "p.total_score",
    "newest": "p.first_qualified_at",
}


@router.get("/leaderboard")
async def leaderboard(
    type: str = Query("score", description="stars/score/depended/growth30/growth7/ai/newest"),
    limit: int = Query(20, ge=1, le=100),
    language: str | None = None,
) -> dict[str, Any]:
    column = LEADERBOARD_COLUMNS.get(type, "p.total_score")
    conditions = ["p.status = 'active'"]
    args: list[Any] = []
    if type == "ai":
        conditions.append("p.is_ai_related = TRUE")
    if language:
        args.append([lang.strip() for lang in language.split(",") if lang.strip()])
        conditions.append(f"p.language = ANY(${len(args)})")

    args.append(limit)
    rows = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS}
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE {' AND '.join(conditions)}
        ORDER BY {column} DESC NULLS LAST, p.repo_id
        LIMIT ${len(args)}
        """,
        *args,
    )
    return {
        "type": type,
        "results": [
            {**serialize_project(dict(row)), "rank": i} for i, row in enumerate(rows, start=1)
        ],
    }


@router.get("/newly-added")
async def newly_added(days: int = Query(7, ge=1, le=90), limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    """本周新入选（9.3 首页"🔥 本周新入选"）。"""
    rows = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS}, p.first_qualified_at
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE p.status = 'active'
          AND p.first_qualified_at >= now() - ($1 || ' days')::interval
        ORDER BY p.first_qualified_at DESC
        LIMIT $2
        """,
        str(days),
        limit,
    )
    return {
        "days": days,
        "count": len(rows),
        "results": [
            {
                **serialize_project(dict(row)),
                "first_qualified_at": row["first_qualified_at"].isoformat()
                if row["first_qualified_at"] else None,
            }
            for row in rows
        ],
    }


# ═══════════════════════════════════════════════════
# /stats —— 池子统计 + 漏斗可视化（9.9 /about）
# ═══════════════════════════════════════════════════
@router.get("/stats")
async def stats() -> dict[str, Any]:
    if (cached := await cache.cache_get("cache:stats")) is not None:
        cached["cached"] = True
        return cached

    totals = await db.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status = 'active')   AS active,
               count(*) FILTER (WHERE status = 'watch')    AS watch,
               count(*) FILTER (WHERE status = 'removed')  AS removed,
               count(*) FILTER (WHERE status = 'rejected') AS rejected,
               count(*) FILTER (WHERE status = 'active' AND is_ai_related) AS ai_active,
               count(*) FILTER (WHERE status = 'active' AND auto_qualified) AS auto_qualified,
               count(*) AS total_scanned,
               avg(total_score) FILTER (WHERE status = 'active') AS avg_score,
               sum(stars) FILTER (WHERE status = 'active') AS total_stars
        FROM projects
        """
    )

    async def group(column: str, extra: str = "", limit: int = 30) -> list[dict[str, Any]]:
        rows = await db.fetch(
            f"""
            SELECT COALESCE({column}::text, 'unknown') AS value, count(*) AS count
            FROM projects WHERE status = 'active' {extra}
            GROUP BY 1 ORDER BY count DESC LIMIT {limit}
            """
        )
        return [{"value": r["value"], "count": r["count"]} for r in rows]

    payload = {
        "totals": {
            "active": totals["active"], "watch": totals["watch"],
            "removed": totals["removed"], "rejected": totals["rejected"],
            "ai_active": totals["ai_active"], "auto_qualified": totals["auto_qualified"],
            "total_scanned": totals["total_scanned"],
            "avg_score": round(float(totals["avg_score"] or 0), 1),
            "total_stars": int(totals["total_stars"] or 0),
        },
        "by_language": await group("language"),
        "by_kind": await group("repo_kind", limit=10),
        "by_ai_category": await group("ai_category", "AND is_ai_related", 20),
        "by_license": await group("license_spdx_id", limit=20),
        "score_distribution": [
            {"bucket": r["bucket"], "count": r["count"]}
            for r in await db.fetch(
                """
                SELECT width_bucket(total_score, 0, 100, 10) * 10 AS bucket, count(*) AS count
                FROM projects WHERE status = 'active' GROUP BY 1 ORDER BY 1
                """
            )
        ],
        # 漏斗各层（9.9 数据可视化：4亿 → 8万 → 4万 → 1万）
        "funnel": {
            "github_total_estimate": 400_000_000,
            "scanned": totals["total_scanned"],
            "rejected_floor_or_gate": totals["rejected"],
            "auto_qualified": totals["auto_qualified"],
            "watch_pool": totals["watch"],
            "active_pool": totals["active"],
        },
        "cached": False,
    }
    await cache.cache_set("cache:stats", payload, ttl_seconds=600)
    return payload


# ═══════════════════════════════════════════════════
# /scenarios —— 场景模板（9.3 首页卡片）
# ═══════════════════════════════════════════════════
@router.get("/scenarios")
async def scenarios() -> dict[str, Any]:
    rows = await db.fetch(
        """
        SELECT slug, name, description, icon, preset_intent, sort_order
        FROM scenario_templates WHERE is_active ORDER BY sort_order, id
        """
    )
    return {
        "scenarios": [
            {
                "slug": r["slug"], "name": r["name"], "description": r["description"],
                "icon": r["icon"], "preset_intent": r["preset_intent"],
            }
            for r in rows
        ]
    }


# ═══════════════════════════════════════════════════
# /ai —— AI 专区聚合（9.8）
# ═══════════════════════════════════════════════════
@router.get("/ai/overview")
async def ai_overview() -> dict[str, Any]:
    total = await db.fetchval("SELECT count(*) FROM projects WHERE status='active' AND is_ai_related")
    rows = await db.fetch(
        """
        SELECT ai_category AS value, count(*) AS count
        FROM projects WHERE status = 'active' AND is_ai_related AND ai_category IS NOT NULL
        GROUP BY 1 ORDER BY count DESC
        """
    )
    trending = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS}
        FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE p.status = 'active' AND p.is_ai_related
        ORDER BY p.star_gain_30d DESC NULLS LAST LIMIT 5
        """
    )
    labels = {
        "llm": "LLM", "agent": "Agent", "rag": "RAG", "generative": "生成式",
        "training": "训练", "inference": "推理", "mlops": "MLOps", "cv": "CV",
        "nlp": "NLP", "speech": "语音", "multimodal": "多模态",
        "ml-framework": "ML框架", "ai-tool": "AI工具",
    }
    return {
        "total": total or 0,
        "categories": [
            {"slug": r["value"], "name": labels.get(r["value"], r["value"]), "count": r["count"]}
            for r in rows
        ],
        "trending": [serialize_project(dict(r)) for r in trending],
    }
