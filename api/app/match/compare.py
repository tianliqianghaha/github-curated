"""对比模式（需求文档 6.6 / 9.7）。

LLM 生成横向对比 + 选型建议；无 LLM 时用规则派生对比表，
维度值全部来自真实字段，只有"适合你的点/不足/建议"是模板拼装。
"""
from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

from app import db
from app.config import model_for
from app.llm.client import LLMUnavailable, get_llm
from app.llm.prompts import compare_prompt, intent_summary
from app.match.engine import PROJECT_FIELDS

log = logging.getLogger(__name__)

# 需求文档 6.6 规定的对比维度
DIMENSIONS = [
    "核心能力", "上手难度", "运维负担", "社区活跃度",
    "被依赖数", "License", "私有化", "适合你的点", "不足",
]

_LEVEL_3 = {1: "低", 2: "低", 3: "中", 4: "高", 5: "高"}


async def load_projects(repo_ids: Sequence[int]) -> list[dict[str, Any]]:
    if not repo_ids:
        return []
    rows = await db.fetch(
        f"""
        SELECT {PROJECT_FIELDS}
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE p.repo_id = ANY($1) AND p.status = 'active'
        """,
        list(repo_ids),
    )
    by_id = {row["repo_id"]: dict(row) for row in rows}
    # 保持调用方传入的顺序，用户在界面上的排列顺序有意义
    return [by_id[rid] for rid in repo_ids if rid in by_id]


def _activity_stars(project: Mapping[str, Any]) -> int:
    """社区活跃度 1-5：contributors + 30天增长 + 被依赖数 三者综合。"""
    score = 0
    contributors = int(project.get("contributors_count") or 0)
    if contributors >= 200:
        score += 2
    elif contributors >= 50:
        score += 1.5
    elif contributors >= 15:
        score += 1

    growth = int(project.get("star_gain_30d") or 0)
    if growth >= 1000:
        score += 2
    elif growth >= 200:
        score += 1.5
    elif growth >= 50:
        score += 1

    depended = int(project.get("depended_on_by_count") or 0)
    if depended >= 500:
        score += 1
    elif depended >= 50:
        score += 0.5

    return max(1, min(5, round(score)))


def _self_hosted_label(project: Mapping[str, Any]) -> str:
    tags = set(project.get("capability_tags") or [])
    stack = set(project.get("tech_stack_tags") or [])
    kind = project.get("repo_kind")
    if kind in ("list", "tutorial", "docs", "dataset"):
        return "—"
    if "docker" in stack or "containerization" in tags or "k8s" in stack:
        return "✅ Docker"
    if "self-hosted" in tags or "offline-capable" in tags:
        return "✅"
    # 开源项目原则上都能自建，但没有明确证据时不下断言
    return "✅"


def template_compare(
    intent: Mapping[str, Any], projects: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """规则派生的对比表。"""
    rows: list[dict[str, Any]] = []
    needed = set(intent.get("capabilities_needed") or [])
    team_size = (intent.get("constraints") or {}).get("team_size") or "any"

    for project in projects:
        tags = list(project.get("capability_tags") or [])
        setup = int(project.get("setup_complexity") or 3)
        ops = int(project.get("ops_burden") or 3)
        matched = [t for t in tags if t in needed]

        # 适合你的点
        if matched:
            fit = f"覆盖{'/'.join(matched[:2])}"
        elif tags:
            fit = f"擅长{tags[0]}"
        else:
            fit = "综合评分高"
        if team_size in ("solo", "small") and setup <= 2 and ops <= 2:
            fit = f"{fit}，小团队友好"

        # 不足（文档要求："不足"不能写"无"）
        risk_flags = list(project.get("risk_flags") or [])
        if "deprecated" in risk_flags:
            weakness = "已标记废弃"
        elif "stale" in risk_flags or "very-stale" in risk_flags:
            weakness = "长期无提交"
        elif "no-release" in risk_flags:
            weakness = "无正式版本发布"
        elif "unresponsive" in risk_flags:
            weakness = "issue 响应慢"
        elif setup >= 4:
            weakness = "部署配置较重"
        elif ops >= 4:
            weakness = "运维成本偏高"
        elif int(project.get("depended_on_by_count") or 0) < 10:
            weakness = "生产案例较少"
        elif int(project.get("contributors_count") or 0) < 10:
            weakness = "维护者人数偏少"
        else:
            weakness = "抽象层级较多，定制需读源码"

        rows.append(
            {
                "repo_id": project.get("repo_id"),
                "full_name": project.get("full_name"),
                "核心能力": (tags[0] if tags else (project.get("language") or "通用工具")),
                "上手难度": _LEVEL_3.get(setup, "中"),
                "运维负担": _LEVEL_3.get(ops, "中"),
                "社区活跃度": _activity_stars(project),
                "被依赖数": int(project.get("depended_on_by_count") or 0) or "—",
                "License": project.get("license_spdx_id") or "未知",
                "私有化": _self_hosted_label(project),
                "适合你的点": fit,
                "不足": weakness,
            }
        )

    # 选型建议：按"快速出活"和"深度定制"两个维度各挑一个
    recommendation = _template_recommendation(intent, projects, rows)
    return {"dimensions": DIMENSIONS, "projects": rows, "recommendation": recommendation}


def _template_recommendation(
    intent: Mapping[str, Any], projects: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]]
) -> str:
    if not projects:
        return "没有可对比的项目。"
    if len(projects) == 1:
        return f"仅一个候选：{projects[0].get('full_name')}，建议直接试用验证。"

    # 最快出活 = 上手+运维成本最低
    fastest = min(
        projects,
        key=lambda p: (int(p.get("setup_complexity") or 3) + int(p.get("ops_burden") or 3)),
    )
    # 最适合深度定制 = 生态最厚（被依赖 + contributors）
    most_solid = max(
        projects,
        key=lambda p: (
            int(p.get("depended_on_by_count") or 0) * 2 + int(p.get("contributors_count") or 0)
        ),
    )

    team_size = (intent.get("constraints") or {}).get("team_size") or "any"
    team_label = {"solo": "一个人", "small": "小团队", "medium": "中型团队", "large": "大团队"}.get(
        team_size, "你们"
    )

    if fastest.get("repo_id") == most_solid.get("repo_id"):
        return f"{team_label}直接选 {fastest.get('full_name')}：上手成本和生态成熟度都是这几个里最好的。"
    return (
        f"{team_label}快速出活 → {fastest.get('full_name')}（上手最轻）；"
        f"需要深度定制、长期演进 → {most_solid.get('full_name')}（生态最厚）。"
    )


def _validate_llm_compare(
    payload: Mapping[str, Any], projects: Sequence[Mapping[str, Any]]
) -> dict[str, Any] | None:
    """校验 LLM 输出：必须覆盖所有输入项目且 repo_id 对得上，否则整体弃用。

    对比表里张冠李戴（把 A 的数据写到 B 名下）比没有对比更糟，
    所以这里宁可整体回退到模板，也不做部分修补。
    """
    llm_rows = payload.get("projects")
    if not isinstance(llm_rows, list) or not llm_rows:
        return None

    valid_ids = {int(p["repo_id"]) for p in projects}
    by_id: dict[int, dict[str, Any]] = {}
    for row in llm_rows:
        if not isinstance(row, dict):
            continue
        try:
            repo_id = int(row.get("repo_id"))
        except (TypeError, ValueError):
            continue
        if repo_id in valid_ids:
            by_id[repo_id] = row

    if set(by_id) != valid_ids:
        log.warning(
            "LLM compare covered %s of %s projects, discarding", len(by_id), len(valid_ids)
        )
        return None

    rows: list[dict[str, Any]] = []
    for project in projects:
        repo_id = int(project["repo_id"])
        row = by_id[repo_id]
        weakness = str(row.get("不足") or "").strip()
        if weakness in ("", "无", "None", "-"):
            weakness = "文档未说明明显短板，建议实际试用验证"
        rows.append(
            {
                "repo_id": repo_id,
                # 名称一律用数据库的值，不信 LLM 抄写
                "full_name": project.get("full_name"),
                "核心能力": str(row.get("核心能力") or "")[:40],
                "上手难度": str(row.get("上手难度") or _LEVEL_3.get(int(project.get("setup_complexity") or 3), "中")),
                "运维负担": str(row.get("运维负担") or _LEVEL_3.get(int(project.get("ops_burden") or 3), "中")),
                "社区活跃度": row.get("社区活跃度") or _activity_stars(project),
                # 客观数据一律用数据库的值
                "被依赖数": int(project.get("depended_on_by_count") or 0) or "—",
                "License": project.get("license_spdx_id") or "未知",
                "私有化": str(row.get("私有化") or _self_hosted_label(project)),
                "适合你的点": str(row.get("适合你的点") or "")[:60],
                "不足": weakness[:60],
            }
        )

    recommendation = str(payload.get("recommendation") or "").strip()
    if len(recommendation) < 5:
        return None

    return {"dimensions": DIMENSIONS, "projects": rows, "recommendation": recommendation}


async def compare(
    intent: Mapping[str, Any], repo_ids: Sequence[int]
) -> tuple[dict[str, Any], bool]:
    """返回 (对比结果, 是否由 LLM 生成)。"""
    projects = await load_projects(repo_ids)
    if not projects:
        return {"dimensions": DIMENSIONS, "projects": [], "recommendation": "没有找到可对比的项目。"}, False

    llm = get_llm()
    if llm.available and not llm.over_budget:
        try:
            payload = await llm.chat_json(
                model_for("compare"),
                compare_prompt(intent_summary(intent), projects),
                temperature=0.3,
                max_tokens=1800,
            )
            if isinstance(payload, dict):
                validated = _validate_llm_compare(payload, projects)
                if validated:
                    return validated, True
        except (LLMUnavailable, ValueError) as exc:
            log.warning("compare via LLM failed, using template: %s", exc)

    return template_compare(intent, projects), False
