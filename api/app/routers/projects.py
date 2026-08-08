"""项目详情相关端点（需求文档 8.1）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app import cache, db
from app.match.engine import PROJECT_FIELDS, find_similar
from app.routers.explore import serialize_project

router = APIRouter(tags=["projects"])


async def _load(identifier: str) -> dict[str, Any]:
    """支持 repo_id 或 owner/repo 两种寻址方式 —— 前端路由是 /project/:owner/:repo，
    而 API 内部用 repo_id，两种都得能查。"""
    if identifier.isdigit():
        condition, value = "p.repo_id = $1", int(identifier)
    else:
        condition, value = "lower(p.full_name) = lower($1)", identifier

    row = await db.fetchrow(
        f"""
        SELECT {PROJECT_FIELDS},
               p.watchers, p.open_issues_count, p.created_at, p.pushed_at,
               p.commit_count_30d, p.commit_count_90d, p.commit_count_365d,
               p.readme_length, p.readme_has_usage, p.readme_has_code_examples,
               p.readme_has_api_or_config, p.has_deprecation_note,
               p.issues_created_90d, p.issues_responded_90d, p.prs_created_90d,
               p.auto_qualified, p.auto_channel_type, p.first_qualified_at,
               p.last_evaluated_at, p.homepage_url, p.latest_tag_at,
               p.repo_kind_confidence, p.ai_confidence,
               c.generated_by, c.confidence AS capability_confidence, c.reviewed,
               d.display_name, d.short_desc, d.long_desc, d.logo_url,
               d.website_url, d.doc_url, d.featured, d.screenshot_urls
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        LEFT JOIN project_display d ON d.repo_id = p.repo_id
        WHERE {condition} AND p.status = 'active'
        """,
        value,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="project not found or not in active pool")
    return dict(row)


@router.get("/projects/{identifier:path}/score")
async def project_score(identifier: str) -> dict[str, Any]:
    """评分明细 + 雷达图数据（9.6 评分卡片）。"""
    project = await _load(identifier)
    repo_id = project["repo_id"]

    row = await db.fetchrow(
        """
        SELECT * FROM score_details WHERE repo_id = $1 ORDER BY eval_date DESC LIMIT 1
        """,
        repo_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="no score details yet; run evaluation first")

    detail = dict(row)
    # 需求文档 3.4 的维度满分，前端雷达图需要用它归一化
    maxes = {
        "stars_score": 12, "recency_score": 20, "growth_score": 15, "doc_score": 18,
        "collab_score": 12, "version_score": 5, "community_score": 5, "dep_score": 13,
    }
    labels = {
        "stars_score": "Stars 总量", "recency_score": "近期活跃度", "growth_score": "增长势能",
        "doc_score": "文档质量", "collab_score": "协作规模", "version_score": "版本管理",
        "community_score": "社区互动", "dep_score": "被依赖数",
    }

    return {
        "repo_id": repo_id,
        "full_name": project["full_name"],
        "eval_date": detail["eval_date"].isoformat() if detail.get("eval_date") else None,
        "final_score": round(float(detail.get("final_score") or 0), 1),
        "positive_total": round(float(detail.get("positive_total") or 0), 1),
        "penalty_total": round(float(detail.get("penalty_total") or 0), 1),
        "penalty_detail": detail.get("penalty_detail") or {},
        "penalty_exempted": detail.get("penalty_exempted"),
        "exemption_reason": detail.get("exemption_reason"),
        "pass_auto_channel": detail.get("pass_auto_channel"),
        "auto_channel_type": detail.get("auto_channel_type"),
        "risk_flags": list(project.get("risk_flags") or []),
        "radar": [
            {
                "key": key,
                "label": labels[key],
                "score": round(float(detail.get(key) or 0), 2),
                "max": max_value,
                "ratio": round(float(detail.get(key) or 0) / max_value, 3),
            }
            for key, max_value in maxes.items()
        ],
    }


@router.get("/projects/{identifier:path}/history")
async def project_history(identifier: str, days: int = Query(365, ge=7, le=1825)) -> dict[str, Any]:
    """增长历史（9.6 折线图）。"""
    project = await _load(identifier)
    rows = await db.fetch(
        """
        SELECT snap_date, stars, forks, star_gain_7d, star_gain_30d,
               fork_gain_30d, commit_count_30d
        FROM growth_snapshots
        WHERE repo_id = $1 AND snap_date >= current_date - ($2 || ' days')::interval
        ORDER BY snap_date ASC
        """,
        project["repo_id"],
        str(days),
    )
    score_rows = await db.fetch(
        """
        SELECT eval_date, final_score FROM score_details
        WHERE repo_id = $1 AND eval_date >= current_date - ($2 || ' days')::interval
        ORDER BY eval_date ASC
        """,
        project["repo_id"],
        str(days),
    )
    return {
        "repo_id": project["repo_id"],
        "full_name": project["full_name"],
        "snapshots": [
            {
                "date": r["snap_date"].isoformat(),
                "stars": r["stars"], "forks": r["forks"],
                "star_gain_7d": r["star_gain_7d"], "star_gain_30d": r["star_gain_30d"],
                "fork_gain_30d": r["fork_gain_30d"], "commit_count_30d": r["commit_count_30d"],
            }
            for r in rows
        ],
        "scores": [
            {"date": r["eval_date"].isoformat(), "score": round(float(r["final_score"] or 0), 1)}
            for r in score_rows
        ],
    }


@router.get("/projects/{identifier:path}/similar")
async def project_similar(identifier: str, limit: int = Query(6, ge=1, le=20)) -> dict[str, Any]:
    project = await _load(identifier)
    rows = await find_similar(project["repo_id"], limit=limit)
    return {
        "repo_id": project["repo_id"],
        "results": [serialize_project(row) for row in rows],
    }


@router.get("/projects/{identifier:path}/readme")
async def project_readme(identifier: str, max_chars: int = Query(40000, ge=1000, le=200000)) -> dict[str, Any]:
    """README 原文（9.6 README 预览）。前端自己渲染 Markdown。"""
    if identifier.isdigit():
        condition, value = "repo_id = $1", int(identifier)
    else:
        condition, value = "lower(full_name) = lower($1)", identifier
    row = await db.fetchrow(
        f"SELECT repo_id, full_name, readme_text, readme_length FROM projects "
        f"WHERE {condition} AND status = 'active'",
        value,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="project not found")
    text = row["readme_text"] or ""
    return {
        "repo_id": row["repo_id"],
        "full_name": row["full_name"],
        "readme": text[:max_chars],
        "truncated": len(text) > max_chars,
        "length": row["readme_length"] or len(text),
    }


@router.get("/projects/{identifier:path}")
async def project_detail(identifier: str) -> dict[str, Any]:
    """项目详情（9.6）。放在最后注册，否则 /score /history 等子路径会被它吞掉。"""
    cache_key = cache.CACHE_DETAIL.format(identifier.lower())
    if (cached := await cache.cache_get(cache_key)) is not None:
        cached["cached"] = True
        return cached

    project = await _load(identifier)
    payload = serialize_project(project)

    created = project.get("created_at")
    pushed = project.get("pushed_at")
    first_qualified = project.get("first_qualified_at")
    payload.update(
        {
            "watchers": project.get("watchers") or 0,
            "open_issues_count": project.get("open_issues_count") or 0,
            "created_at": created.isoformat() if created else None,
            "pushed_at": pushed.isoformat() if pushed else None,
            "commit_count_30d": project.get("commit_count_30d") or 0,
            "commit_count_90d": project.get("commit_count_90d") or 0,
            "commit_count_365d": project.get("commit_count_365d") or 0,
            "readme_length": project.get("readme_length") or 0,
            "readme_has_usage": bool(project.get("readme_has_usage")),
            "readme_has_code_examples": bool(project.get("readme_has_code_examples")),
            "readme_has_api_or_config": bool(project.get("readme_has_api_or_config")),
            "has_deprecation_note": bool(project.get("has_deprecation_note")),
            "issues_created_90d": project.get("issues_created_90d") or 0,
            "issues_responded_90d": project.get("issues_responded_90d") or 0,
            "prs_created_90d": project.get("prs_created_90d") or 0,
            "auto_qualified": bool(project.get("auto_qualified")),
            "auto_channel_type": project.get("auto_channel_type"),
            "first_qualified_at": first_qualified.isoformat() if first_qualified else None,
            "repo_kind_confidence": round(float(project.get("repo_kind_confidence") or 0), 2),
            "ai_confidence": round(float(project.get("ai_confidence") or 0), 2),
            "capability_meta": {
                "generated_by": project.get("generated_by") or "none",
                "confidence": round(float(project.get("capability_confidence") or 0), 2),
                "reviewed": bool(project.get("reviewed")),
            },
            "display": {
                "display_name": project.get("display_name"),
                "short_desc": project.get("short_desc"),
                "long_desc": project.get("long_desc"),
                "logo_url": project.get("logo_url"),
                "website_url": project.get("website_url") or project.get("homepage_url"),
                "doc_url": project.get("doc_url"),
                "featured": bool(project.get("featured")),
                "screenshot_urls": project.get("screenshot_urls") or [],
            },
            "cached": False,
        }
    )
    await cache.cache_set(cache_key, payload, ttl_seconds=600)
    return payload
