"""数据分发：静态导出 / RSS / Newsletter / MCP Server（需求文档第十四章）。"""
from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from app import db
from app.config import get_settings
from app.match.engine import PROJECT_FIELDS
from app.routers.explore import serialize_project

log = logging.getLogger(__name__)
router = APIRouter(tags=["distribution"])


async def _active_projects(limit: int | None = None, ai_only: bool = False) -> list[dict[str, Any]]:
    conditions = ["p.status = 'active'"]
    if ai_only:
        conditions.append("p.is_ai_related")
    args: list[Any] = []
    limit_sql = ""
    if limit:
        args.append(limit)
        limit_sql = f"LIMIT ${len(args)}"
    rows = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS}
        FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE {' AND '.join(conditions)}
        ORDER BY p.total_score DESC, p.stars DESC
        {limit_sql}
        """,
        *args,
    )
    return [serialize_project(dict(row)) for row in rows]


# ═══════════════════════════════════════════════════
# 静态导出（JSON / CSV / Markdown）
# ═══════════════════════════════════════════════════
CSV_COLUMNS = [
    "repo_id", "full_name", "url", "description", "language", "license",
    "stars", "forks", "contributors_count", "depended_on_by_count", "total_score",
    "star_gain_30d", "repo_kind", "is_ai_related", "ai_category",
    "capability_summary", "capability_tags", "use_cases", "team_fit",
    "setup_complexity", "ops_burden", "last_commit_at",
]


def to_csv(projects: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for project in projects:
        row = dict(project)
        for key in ("capability_tags", "use_cases", "topics", "risk_flags", "tech_stack_tags"):
            if isinstance(row.get(key), list):
                row[key] = "|".join(str(v) for v in row[key])
        writer.writerow(row)
    return buffer.getvalue()


def to_markdown(projects: list[dict[str, Any]], title: str) -> str:
    settings = get_settings()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# {title}",
        "",
        f"> 共 **{len(projects)}** 个经过五层漏斗严选的生产可用项目 · 更新于 {generated}",
        f"> 在线匹配：{settings.site_url}",
        "",
        "## 按分类浏览",
        "",
    ]

    grouped: dict[str, list[dict[str, Any]]] = {}
    for project in projects:
        key = project.get("ai_category") if project.get("is_ai_related") else (project.get("language") or "其他")
        grouped.setdefault(str(key), []).append(project)

    for group in sorted(grouped, key=lambda k: -len(grouped[k])):
        items = grouped[group]
        lines.append(f"### {group} ({len(items)})")
        lines.append("")
        lines.append("| 项目 | ⭐ | 评分 | 被依赖 | License | 能做什么 |")
        lines.append("|---|---|---|---|---|---|")
        for project in items:
            summary = (project.get("capability_summary") or project.get("description") or "").replace("|", "\\|")[:100]
            lines.append(
                f"| [{project['full_name']}]({project['url']}) "
                f"| {project['stars']:,} | {project['total_score']} "
                f"| {project['depended_on_by_count']:,} | {project.get('license') or '—'} | {summary} |"
            )
        lines.append("")

    lines.extend([
        "---",
        "",
        "## 筛选方法",
        "",
        "1. **绝对地板**：≥1000⭐ + 365天内有提交 + 非 Fork/归档",
        "2. **有用性硬门槛**：OSI License + README≥500字含使用说明 + Contributors≥2（四条 AND）",
        "3. **自动通道**：万星/3000Fork/80人/1000被依赖/暴涨，且通过合规校验",
        "4. **积分评分**：8维100分制，≥82 入选，60-81 进观察池",
        "",
        "完整方法论与免责声明见站点 /about 页面。License 信息不构成法律建议，AI 能力标注仅供参考。",
    ])
    return "\n".join(lines)


@router.get("/export")
async def export(
    format: Literal["json", "csv", "markdown"] = "json",
    scope: Literal["all", "ai", "top100", "featured"] = "all",
    limit: int | None = Query(None, ge=1, le=20000),
) -> Response:
    if scope == "top100":
        projects = await _active_projects(limit=100)
        title = "GitHub 精品项目严选 · Top 100"
    elif scope == "ai":
        projects = await _active_projects(limit=limit, ai_only=True)
        title = "GitHub 精品项目严选 · AI 专区"
    elif scope == "featured":
        rows = await db.fetch(
            f"""
            SELECT {PROJECT_FIELDS} FROM projects p
            LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
            JOIN project_display d ON d.repo_id = p.repo_id
            WHERE p.status = 'active' AND d.featured
            ORDER BY d.featured_order NULLS LAST, p.total_score DESC
            """
        )
        projects = [serialize_project(dict(r)) for r in rows]
        title = "GitHub 精品项目严选 · 编辑精选"
    else:
        projects = await _active_projects(limit=limit)
        title = "GitHub 精品项目严选 · 全部"

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    if format == "csv":
        return Response(
            content=to_csv(projects),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="gh-curated-{scope}-{stamp}.csv"'},
        )
    if format == "markdown":
        return PlainTextResponse(
            content=to_markdown(projects, title),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="gh-curated-{scope}-{stamp}.md"'},
        )
    return Response(
        content=json.dumps(
            {
                "meta": {
                    "title": title,
                    "scope": scope,
                    "count": len(projects),
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "source": get_settings().site_url,
                },
                "projects": projects,
            },
            ensure_ascii=False,
            indent=2,
        ),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="gh-curated-{scope}-{stamp}.json"'},
    )


async def write_static_exports(output_dir: str | None = None) -> dict[str, Any]:
    """每周任务：把导出文件落盘，供 GitHub 仓库同步 / 对象存储上传（10.2）。"""
    settings = get_settings()
    directory = Path(output_dir or settings.export_dir)
    directory.mkdir(parents=True, exist_ok=True)

    all_projects = await _active_projects()
    ai_projects = [p for p in all_projects if p["is_ai_related"]]
    top100 = all_projects[:100]
    written: dict[str, Any] = {}

    def dump(name: str, content: str) -> None:
        path = directory / name
        path.write_text(content, encoding="utf-8")
        written[name] = path.stat().st_size

    payload = {
        "meta": {
            "count": len(all_projects),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": settings.site_url,
        },
        "projects": all_projects,
    }
    dump("projects.json", json.dumps(payload, ensure_ascii=False, indent=2))
    dump("projects.csv", to_csv(all_projects))
    dump("README.md", to_markdown(top100, "GitHub 精品项目严选 · Top 100"))
    dump("ALL.md", to_markdown(all_projects, "GitHub 精品项目严选 · 全部项目"))
    dump("AI.md", to_markdown(ai_projects, "GitHub 精品项目严选 · AI 专区"))
    dump("ai-projects.json", json.dumps({"projects": ai_projects}, ensure_ascii=False, indent=2))

    return {"directory": str(directory), "files": written, "total_projects": len(all_projects)}


# ═══════════════════════════════════════════════════
# RSS / Atom（每日新增/移除通知）
# ═══════════════════════════════════════════════════
def _rss_escape(text: str | None) -> str:
    if not text:
        return ""
    return (
        str(text)
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;")
    )


@router.get("/rss")
async def rss_feed(
    type: Literal["new", "removed", "trending"] = "new",
    days: int = Query(7, ge=1, le=30),
    limit: int = Query(30, ge=1, le=100),
) -> Response:
    settings = get_settings()

    if type == "removed":
        rows = await db.fetch(
            """
            SELECT cl.repo_id, p.full_name, p.description, cl.reason, cl.created_at
            FROM change_log cl JOIN projects p ON p.repo_id = cl.repo_id
            WHERE cl.change_type = 'status_change'
              AND cl.new_value->>'status' IN ('removed', 'watch')
              AND cl.created_at > now() - ($1 || ' days')::interval
            ORDER BY cl.created_at DESC LIMIT $2
            """,
            str(days), limit,
        )
        items = [
            {
                "title": f"移出精品池：{r['full_name']}",
                "link": f"{settings.site_url}/project/{r['full_name']}",
                "description": r["reason"] or r["description"] or "",
                "date": r["created_at"],
                "guid": f"removed-{r['repo_id']}-{int(r['created_at'].timestamp())}",
            }
            for r in rows
        ]
        title = f"{settings.site_name} · 移出通知"
    elif type == "trending":
        rows = await db.fetch(
            f"""
            SELECT p.repo_id, p.full_name, p.description, p.star_gain_30d, p.stars,
                   p.updated_ts, c.capability_summary
            FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE p.status = 'active' ORDER BY p.star_gain_30d DESC NULLS LAST LIMIT $1
            """,
            limit,
        )
        items = [
            {
                "title": f"{r['full_name']} · 30天 +{r['star_gain_30d'] or 0}⭐",
                "link": f"{settings.site_url}/project/{r['full_name']}",
                "description": r["capability_summary"] or r["description"] or "",
                "date": r["updated_ts"],
                "guid": f"trending-{r['repo_id']}-{r['star_gain_30d'] or 0}",
            }
            for r in rows
        ]
        title = f"{settings.site_name} · 增长榜"
    else:
        rows = await db.fetch(
            f"""
            SELECT p.repo_id, p.full_name, p.description, p.stars, p.language,
                   p.total_score, p.first_qualified_at, c.capability_summary
            FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE p.status = 'active'
              AND p.first_qualified_at > now() - ($1 || ' days')::interval
            ORDER BY p.first_qualified_at DESC LIMIT $2
            """,
            str(days), limit,
        )
        items = [
            {
                "title": f"新入选：{r['full_name']}（{r['language'] or '—'} · ⭐{r['stars']:,} · {round(float(r['total_score'] or 0))}分）",
                "link": f"{settings.site_url}/project/{r['full_name']}",
                "description": r["capability_summary"] or r["description"] or "",
                "date": r["first_qualified_at"],
                "guid": f"new-{r['repo_id']}",
            }
            for r in rows
        ]
        title = f"{settings.site_name} · 新入选项目"

    entries = []
    for item in items:
        pub_date = item["date"].strftime("%a, %d %b %Y %H:%M:%S +0000") if item["date"] else ""
        entries.append(
            f"""    <item>
      <title>{_rss_escape(item['title'])}</title>
      <link>{_rss_escape(item['link'])}</link>
      <description>{_rss_escape(item['description'])}</description>
      <guid isPermaLink="false">{_rss_escape(item['guid'])}</guid>
      <pubDate>{pub_date}</pubDate>
    </item>"""
        )

    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{_rss_escape(title)}</title>
    <link>{_rss_escape(settings.site_url)}</link>
    <description>从 GitHub 严选生产可用项目，AI 理解每个项目能解决什么问题</description>
    <language>zh-CN</language>
    <lastBuildDate>{datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S +0000')}</lastBuildDate>
    <atom:link href="{_rss_escape(settings.api_public_url)}/v1/rss?type={type}" rel="self" type="application/rss+xml"/>
{chr(10).join(entries)}
  </channel>
</rss>"""
    return Response(content=xml, media_type="application/rss+xml; charset=utf-8")


# ═══════════════════════════════════════════════════
# Newsletter（每周增长 Top10 + 趋势洞察）
# ═══════════════════════════════════════════════════
@router.get("/newsletter/preview")
async def newsletter_preview(days: int = Query(7, ge=1, le=30)) -> dict[str, Any]:
    settings = get_settings()

    growth = await db.fetch(
        """
        SELECT p.full_name, p.description, p.stars, p.star_gain_30d, p.language,
               p.total_score, c.capability_summary
        FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE p.status = 'active' ORDER BY p.star_gain_30d DESC NULLS LAST LIMIT 10
        """
    )
    newly = await db.fetch(
        """
        SELECT p.full_name, p.stars, p.language, p.total_score, c.capability_summary
        FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE p.status = 'active' AND p.first_qualified_at > now() - ($1 || ' days')::interval
        ORDER BY p.total_score DESC LIMIT 10
        """,
        str(days),
    )
    totals = await db.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status='active') AS active,
               count(*) FILTER (WHERE status='active' AND is_ai_related) AS ai
        FROM projects
        """
    )
    hot_domains = await db.fetch(
        """
        SELECT parsed_intent->>'domain' AS domain, count(*) AS cnt
        FROM query_log
        WHERE created_at > now() - ($1 || ' days')::interval
          AND COALESCE(parsed_intent->>'domain', '') <> ''
        GROUP BY 1 ORDER BY cnt DESC LIMIT 5
        """,
        str(days),
    )

    subject = f"{settings.site_name} · 本周精选（{datetime.now(timezone.utc).strftime('%Y-%m-%d')}）"
    lines = [
        f"# {subject}",
        "",
        f"精品池当前 **{totals['active']}** 个项目，其中 AI 相关 **{totals['ai']}** 个。",
        "",
        "## 📈 30天增长 Top 10",
        "",
    ]
    for i, r in enumerate(growth, 1):
        lines.append(
            f"{i}. **{r['full_name']}** (+{r['star_gain_30d'] or 0}⭐, 共 {r['stars']:,}⭐)  \n"
            f"   {r['capability_summary'] or r['description'] or ''}"
        )
    lines.extend(["", f"## 🆕 近 {days} 天新入选（{len(newly)}）", ""])
    for r in newly:
        lines.append(
            f"- **{r['full_name']}** · {r['language'] or '—'} · {round(float(r['total_score'] or 0))}分  \n"
            f"  {r['capability_summary'] or ''}"
        )
    if hot_domains:
        lines.extend(["", "## 🔍 本周用户最关注", ""])
        for r in hot_domains:
            lines.append(f"- {r['domain']}（{r['cnt']} 次查询）")
    lines.extend(["", "---", f"[在线匹配]({settings.site_url}) · [全部项目]({settings.site_url}/explore)"])

    return {"subject": subject, "markdown": "\n".join(lines), "growth_count": len(growth), "new_count": len(newly)}


# ═══════════════════════════════════════════════════
# MCP Server（第十四章：让 AI Agent 直接调用）
# ═══════════════════════════════════════════════════
MCP_TOOLS = [
    {
        "name": "find_github_projects",
        "description": "根据自然语言需求查找匹配的 GitHub 精品项目。返回带推荐理由的 Top N。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "自然语言需求，如'搭建企业知识库，Python栈，2人团队'"},
                "language": {"type": "array", "items": {"type": "string"}, "description": "限定编程语言，如 ['Python','Go']"},
                "max_results": {"type": "number", "description": "返回数量，默认 5，最大 10"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "compare_projects",
        "description": "横向对比多个 GitHub 项目，给出维度对比表和选型建议。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_names": {"type": "array", "items": {"type": "string"}, "description": "如 ['run-llama/llama_index','deepset-ai/haystack']"},
                "use_case": {"type": "string", "description": "使用场景描述，用于生成针对性建议"},
            },
            "required": ["repo_names"],
        },
    },
    {
        "name": "get_project_details",
        "description": "获取单个 GitHub 项目的详细信息：能力画像、评分明细、风险标记。",
        "inputSchema": {
            "type": "object",
            "properties": {"repo_name": {"type": "string", "description": "如 'ollama/ollama'"}},
            "required": ["repo_name"],
        },
    },
]


@router.get("/mcp/tools")
async def mcp_tools() -> dict[str, Any]:
    return {"tools": MCP_TOOLS}


class MCPCallRequest(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


@router.post("/mcp/call")
async def mcp_call(request: MCPCallRequest) -> dict[str, Any]:
    """MCP tools/call。返回 MCP 规范的 content 数组，文本用 JSON 便于 Agent 解析。"""
    from app.match.compare import compare as run_compare
    from app.match.intent import empty_intent, parse_intent
    from app.match.reasons import attach_reasons
    from app.match.engine import run_match

    def wrap(payload: Any, is_error: bool = False) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2, default=str)}],
            "isError": is_error,
        }

    args = request.arguments
    if request.name == "find_github_projects":
        query = str(args.get("query") or "").strip()
        if not query:
            return wrap({"error": "query is required"}, is_error=True)
        intent = await parse_intent(query)
        if languages := args.get("language"):
            for lang in languages:
                if lang not in intent["constraints"]["language"]:
                    intent["constraints"]["language"].append(str(lang))
        limit = min(int(args.get("max_results") or 5), 10)
        results, _diag = await run_match(intent, limit=limit)
        await attach_reasons(intent, results)
        return wrap(
            {
                "intent": {
                    "domain": intent.get("domain"),
                    "capabilities_needed": intent.get("capabilities_needed"),
                    "constraints": intent.get("constraints"),
                },
                "results": [
                    {
                        "rank": r.get("rank"),
                        "full_name": r.get("full_name"),
                        "url": r.get("url") or f"https://github.com/{r.get('full_name')}",
                        "match_score": r.get("match_score"),
                        "why": r.get("match_reason"),
                        "stars": r.get("stars"),
                        "language": r.get("language"),
                        "license": r.get("license_spdx_id"),
                        "capability_summary": r.get("capability_summary"),
                        "setup_complexity": r.get("setup_complexity"),
                        "risk_flags": list(r.get("risk_flags") or []),
                    }
                    for r in results
                ],
            }
        )

    if request.name == "compare_projects":
        names = [str(n) for n in (args.get("repo_names") or [])]
        if len(names) < 2:
            return wrap({"error": "at least 2 repo_names required"}, is_error=True)
        rows = await db.fetch(
            "SELECT repo_id, full_name FROM projects WHERE lower(full_name) = ANY($1) AND status='active'",
            [n.lower() for n in names],
        )
        if not rows:
            return wrap({"error": "none of the given repos are in the active pool", "requested": names}, is_error=True)
        intent = await parse_intent(str(args.get("use_case") or "")) if args.get("use_case") else empty_intent()
        result, _ = await run_compare(intent, [r["repo_id"] for r in rows])
        missing = set(n.lower() for n in names) - {r["full_name"].lower() for r in rows}
        return wrap({**result, "not_found": sorted(missing)})

    if request.name == "get_project_details":
        name = str(args.get("repo_name") or "").strip()
        row = await db.fetchrow(
            f"""
            SELECT {PROJECT_FIELDS}, p.auto_qualified, p.auto_channel_type
            FROM projects p LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE lower(p.full_name) = lower($1) AND p.status = 'active'
            """,
            name,
        )
        if row is None:
            return wrap({"error": f"{name} not found in active pool"}, is_error=True)
        project = serialize_project(dict(row))
        score_row = await db.fetchrow(
            "SELECT * FROM score_details WHERE repo_id = $1 ORDER BY eval_date DESC LIMIT 1",
            row["repo_id"],
        )
        return wrap(
            {
                **project,
                "auto_qualified": bool(row["auto_qualified"]),
                "auto_channel_type": row["auto_channel_type"],
                "score_breakdown": {
                    k: v for k, v in dict(score_row or {}).items()
                    if k.endswith("_score") or k in ("penalty_detail", "final_score")
                },
            }
        )

    return wrap({"error": f"unknown tool: {request.name}", "available": [t["name"] for t in MCP_TOOLS]}, is_error=True)
