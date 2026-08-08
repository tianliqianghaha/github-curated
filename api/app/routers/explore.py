"""结构化筛选浏览 /v1/explore（需求文档 7.2 / 7.3 / 7.4）。"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from fastapi import APIRouter, Query

from app import cache, db
from app.match.engine import PROJECT_FIELDS
from app.pipeline.scoring import PERMISSIVE_LICENSES

router = APIRouter(tags=["explore"])

SORT_COLUMNS: dict[str, str] = {
    "total_score": "p.total_score",
    "stars": "p.stars",
    "depended": "p.depended_on_by_count",
    "growth": "p.star_gain_30d",
    "recent": "p.last_commit_at",
    "setup": "c.setup_complexity",
    "contributors": "p.contributors_count",
}


def _csv(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _build_filters(params: dict[str, Any]) -> tuple[str, list[Any]]:
    """把 7.2 的筛选维度翻译成 SQL。"""
    conditions = ["p.status = 'active'"]
    args: list[Any] = []

    def add(condition_template: str, value: Any) -> None:
        args.append(value)
        conditions.append(condition_template.format(i=len(args)))

    if kinds := _csv(params.get("repo_kind")):
        add("p.repo_kind = ANY(${i})", kinds)

    ai_filter = params.get("is_ai_related")
    if ai_filter is True:
        conditions.append("p.is_ai_related = TRUE")
    elif ai_filter is False:
        conditions.append("p.is_ai_related = FALSE")

    if categories := _csv(params.get("ai_category")):
        add("p.ai_category = ANY(${i})", categories)
    if languages := _csv(params.get("language")):
        add("p.language = ANY(${i})", languages)

    licenses = _csv(params.get("license"))
    if params.get("license_permissive"):
        licenses = sorted(set(licenses) | PERMISSIVE_LICENSES) if licenses else sorted(PERMISSIVE_LICENSES)
    if licenses:
        add("p.license_spdx_id = ANY(${i})", licenses)

    for key, column in (
        ("min_stars", "p.stars"), ("max_stars", "p.stars"),
        ("min_depended", "p.depended_on_by_count"), ("max_depended", "p.depended_on_by_count"),
        ("min_score", "p.total_score"), ("max_score", "p.total_score"),
        ("min_contributors", "p.contributors_count"), ("max_contributors", "p.contributors_count"),
    ):
        value = params.get(key)
        if value is not None:
            add(f"{column} {'>=' if key.startswith('min') else '<='} ${{i}}", value)

    if (active_days := params.get("active_within_days")) is not None:
        add("p.last_commit_at >= now() - (${i} || ' days')::interval", str(active_days))

    if complexity := params.get("setup_complexity"):
        add("c.setup_complexity = ANY(${i})", [int(v) for v in _csv(complexity)])
    if team_fits := _csv(params.get("team_fit")):
        # 前端传 small-team，DB 里也是 small-team；'any' 的项目对任何团队都合适
        add("(c.team_fit = ANY(${i}) OR c.team_fit = 'any')", team_fits)

    if tags := _csv(params.get("capability_tags")):
        mode = params.get("tags_mode") or "any"
        add("c.capability_tags @> ${i}" if mode == "all" else "c.capability_tags && ${i}", tags)
    if use_cases := _csv(params.get("use_cases")):
        add("c.use_cases && ${i}", use_cases)
    if stacks := _csv(params.get("tech_stack")):
        add("c.tech_stack_tags && ${i}", stacks)

    if params.get("hide_risky"):
        conditions.append("cardinality(p.risk_flags) = 0")
    if params.get("featured_only"):
        conditions.append("COALESCE(d.featured, FALSE) = TRUE")

    if category_slugs := _csv(params.get("category")):
        add(
            "EXISTS (SELECT 1 FROM project_categories pc JOIN categories cat "
            "ON cat.id = pc.category_id WHERE pc.repo_id = p.repo_id AND cat.slug = ANY(${i}))",
            category_slugs,
        )

    if keyword := (params.get("q") or "").strip():
        # 关键词兜底：Meilisearch 不可用或不需要时用 trigram + 数组包含
        add(
            "(p.full_name ILIKE '%' || ${i} || '%' OR p.description ILIKE '%' || ${i} || '%' "
            "OR c.capability_summary ILIKE '%' || ${i} || '%' OR ${i} = ANY(p.topics))",
            keyword,
        )

    return " AND ".join(conditions), args


def serialize_project(row: dict[str, Any]) -> dict[str, Any]:
    last_commit = row.get("last_commit_at")
    latest_release = row.get("latest_release_at")
    return {
        "repo_id": row["repo_id"],
        "full_name": row.get("full_name"),
        "url": row.get("url") or f"https://github.com/{row.get('full_name')}",
        "description": row.get("description"),
        "language": row.get("language"),
        "topics": list(row.get("topics") or []),
        "license": row.get("license_spdx_id"),
        "stars": row.get("stars") or 0,
        "forks": row.get("forks") or 0,
        "contributors_count": row.get("contributors_count") or 0,
        "depended_on_by_count": row.get("depended_on_by_count") or 0,
        "total_score": round(float(row.get("total_score") or 0), 1),
        "star_gain_30d": row.get("star_gain_30d") or 0,
        "last_commit_at": last_commit.isoformat() if last_commit else None,
        "latest_release_at": latest_release.isoformat() if latest_release else None,
        "release_count": row.get("release_count") or 0,
        "repo_kind": row.get("repo_kind"),
        "is_ai_related": bool(row.get("is_ai_related")),
        "ai_category": row.get("ai_category"),
        "risk_flags": list(row.get("risk_flags") or []),
        "capability_tags": list(row.get("capability_tags") or []),
        "use_cases": list(row.get("use_cases") or []),
        "tech_stack_tags": list(row.get("tech_stack_tags") or []),
        "capability_summary": row.get("capability_summary"),
        "team_fit": row.get("team_fit") or "any",
        "setup_complexity": row.get("setup_complexity") or 3,
        "ops_burden": row.get("ops_burden") or 3,
    }


@router.get("/explore")
async def explore(
    q: str | None = None,
    repo_kind: str | None = Query(None, description="逗号分隔：software,list,tutorial,docs,config,dataset"),
    is_ai_related: bool | None = Query(None, description="true=仅AI, false=排除AI, 省略=全部"),
    ai_category: str | None = None,
    language: str | None = None,
    license: str | None = None,
    license_permissive: bool = False,
    min_stars: int | None = Query(None, ge=0),
    max_stars: int | None = Query(None, ge=0),
    min_depended: int | None = Query(None, ge=0),
    max_depended: int | None = Query(None, ge=0),
    min_score: float | None = Query(None, ge=0, le=100),
    max_score: float | None = Query(None, ge=0, le=100),
    min_contributors: int | None = Query(None, ge=0),
    max_contributors: int | None = Query(None, ge=0),
    active_within_days: int | None = Query(None, ge=1, le=3650),
    setup_complexity: str | None = Query(None, description="逗号分隔：1,2,3,4,5"),
    team_fit: str | None = Query(None, description="逗号分隔：solo,small-team,any"),
    capability_tags: str | None = None,
    tags_mode: Literal["any", "all"] = "any",
    use_cases: str | None = None,
    tech_stack: str | None = None,
    category: str | None = None,
    hide_risky: bool = False,
    featured_only: bool = False,
    sort: str = Query("total_score", description="total_score/stars/depended/growth/recent/setup/contributors"),
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    params = {k: v for k, v in locals().items()}
    where_sql, args = _build_filters(params)

    cache_key = cache.CACHE_FILTER.format(
        hashlib.sha256(
            json.dumps({k: v for k, v in params.items() if v is not None}, sort_keys=True, default=str).encode()
        ).hexdigest()
    )
    if (cached := await cache.cache_get(cache_key)) is not None:
        cached["cached"] = True
        return cached

    sort_column = SORT_COLUMNS.get(sort, "p.total_score")
    direction = "ASC" if order == "asc" else "DESC"
    # 排序列有 NULL 时（如从未提交过的 last_commit_at）统一排最后，
    # 再用 repo_id 兜底保证分页稳定，否则同分项目在页间会重复或漏掉
    order_sql = f"{sort_column} {direction} NULLS LAST, p.repo_id ASC"

    total = await db.fetchval(
        f"""
        SELECT count(*) FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        LEFT JOIN project_display d ON d.repo_id = p.repo_id
        WHERE {where_sql}
        """,
        *args,
    )

    rows = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS}
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        LEFT JOIN project_display d ON d.repo_id = p.repo_id
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}
        """,
        *args,
        per_page,
        (page - 1) * per_page,
    )

    payload = {
        "total": total or 0,
        "page": page,
        "per_page": per_page,
        "total_pages": ((total or 0) + per_page - 1) // per_page,
        "sort": sort,
        "order": order,
        "results": [serialize_project(dict(row)) for row in rows],
        "cached": False,
    }
    await cache.cache_set(cache_key, payload, ttl_seconds=600)
    return payload


@router.get("/explore/facets")
async def explore_facets() -> dict[str, Any]:
    """筛选面板的可选值 + 计数（9.5 左侧面板）。"""
    if (cached := await cache.cache_get("cache:facets")) is not None:
        return cached

    async def group(column: str, limit: int = 40) -> list[dict[str, Any]]:
        rows = await db.fetch(
            f"""
            SELECT {column} AS value, count(*) AS count
            FROM projects p WHERE status = 'active' AND {column} IS NOT NULL
            GROUP BY 1 ORDER BY count DESC LIMIT {limit}
            """
        )
        return [{"value": r["value"], "count": r["count"]} for r in rows]

    async def array_group(table_column: str, limit: int = 60) -> list[dict[str, Any]]:
        rows = await db.fetch(
            f"""
            SELECT tag AS value, count(*) AS count
            FROM projects p
            JOIN project_capabilities c ON c.repo_id = p.repo_id
            CROSS JOIN LATERAL unnest(c.{table_column}) AS tag
            WHERE p.status = 'active'
            GROUP BY 1 ORDER BY count DESC LIMIT {limit}
            """
        )
        return [{"value": r["value"], "count": r["count"]} for r in rows]

    ranges = await db.fetchrow(
        """
        SELECT min(stars) AS min_stars, max(stars) AS max_stars,
               min(depended_on_by_count) AS min_depended, max(depended_on_by_count) AS max_depended,
               min(total_score) AS min_score, max(total_score) AS max_score,
               min(contributors_count) AS min_contributors, max(contributors_count) AS max_contributors
        FROM projects WHERE status = 'active'
        """
    )

    payload = {
        "languages": await group("language"),
        "licenses": await group("license_spdx_id"),
        "repo_kinds": await group("repo_kind", 10),
        "ai_categories": await group("ai_category", 20),
        "capability_tags": await array_group("capability_tags"),
        "use_cases": await array_group("use_cases"),
        "tech_stack_tags": await array_group("tech_stack_tags"),
        "team_fits": [
            {"value": r["value"], "count": r["count"]}
            for r in await db.fetch(
                """
                SELECT c.team_fit AS value, count(*) AS count
                FROM projects p JOIN project_capabilities c ON c.repo_id = p.repo_id
                WHERE p.status = 'active' GROUP BY 1 ORDER BY count DESC
                """
            )
        ],
        "setup_complexity": [
            {"value": r["value"], "count": r["count"]}
            for r in await db.fetch(
                """
                SELECT c.setup_complexity AS value, count(*) AS count
                FROM projects p JOIN project_capabilities c ON c.repo_id = p.repo_id
                WHERE p.status = 'active' GROUP BY 1 ORDER BY 1
                """
            )
        ],
        "ranges": {k: (float(v) if isinstance(v, float) else v) for k, v in dict(ranges or {}).items()},
    }
    await cache.cache_set("cache:facets", payload, ttl_seconds=900)
    return payload
