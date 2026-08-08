"""Step 6 推荐理由生成（需求文档 6.4）+ 无 LLM 时的模板降级（11.3）。

模板降级不是敷衍：它拼的每一句话都来自真实字段（能力标签、License、被依赖数、
上手难度），说的都是事实，只是不如 LLM 那样贴合用户的具体措辞。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Mapping, Sequence

from app.config import get_settings, model_for
from app.llm.client import LLMUnavailable, get_llm
from app.llm.prompts import intent_summary, reason_prompt

log = logging.getLogger(__name__)

_SETUP_LABEL = {1: "极简", 2: "简单", 3: "中等", 4: "偏复杂", 5: "复杂"}
_OPS_LABEL = {1: "极低", 2: "低", 3: "中等", 4: "较高", 5: "高"}


def template_reason(intent: Mapping[str, Any], project: Mapping[str, Any]) -> str:
    """规则模板理由。只陈述字段事实，不做 LLM 那样的语义推断。"""
    parts: list[str] = []

    summary = (project.get("capability_summary") or "").strip()
    if summary:
        parts.append(summary.rstrip("。.") + "。")
    elif project.get("description"):
        parts.append(str(project["description"]).strip().rstrip("。.")[:120] + "。")

    # 命中的能力点
    needed = set(intent.get("capabilities_needed") or [])
    tags = list(project.get("capability_tags") or [])
    matched = [t for t in tags if t in needed]
    if matched:
        parts.append(f"直接覆盖你要的 {'、'.join(matched[:4])} 能力。")
    elif tags:
        parts.append(f"核心能力：{'、'.join(tags[:4])}。")

    # 与约束的匹配
    constraints = intent.get("constraints") or {}
    facts: list[str] = []
    language = project.get("language")
    if language and language in (constraints.get("language") or []):
        facts.append(f"{language} 栈契合")
    license_id = project.get("license_spdx_id")
    if license_id and constraints.get("license_preference") == "permissive":
        facts.append(f"{license_id} 协议商用无顾虑")
    elif license_id:
        facts.append(f"{license_id} 协议")

    depended = int(project.get("depended_on_by_count") or 0)
    if depended >= 50:
        facts.append(f"已被 {depended} 个仓库依赖")
    contributors = int(project.get("contributors_count") or 0)
    if contributors >= 10:
        facts.append(f"{contributors} 人在维护")

    setup = int(project.get("setup_complexity") or 3)
    ops = int(project.get("ops_burden") or 3)
    if constraints.get("team_size") in ("solo", "small"):
        facts.append(f"上手{_SETUP_LABEL.get(setup, '中等')}、运维负担{_OPS_LABEL.get(ops, '中等')}，小团队扛得住")
    if facts:
        parts.append("、".join(facts) + "。")

    # 诚实指出不足
    shortcomings: list[str] = []
    risk_flags = list(project.get("risk_flags") or [])
    if "deprecated" in risk_flags:
        shortcomings.append("项目已标记废弃，谨慎选用")
    if "stale" in risk_flags or "very-stale" in risk_flags:
        shortcomings.append("最近半年以上没有提交")
    if "no-release" in risk_flags:
        shortcomings.append("没有正式 Release，需自行锁定 commit")
    if "unresponsive" in risk_flags:
        shortcomings.append("近 90 天 issue 无人回复")
    if setup >= 4 and constraints.get("team_size") in ("solo", "small"):
        shortcomings.append("部署较重，小团队要预留搭建时间")
    if not shortcomings and depended < 10 and contributors < 10:
        shortcomings.append("生产环境验证案例还不多")
    if shortcomings:
        parts.append("不足：" + "；".join(shortcomings[:2]) + "。")

    return " ".join(parts).strip()


async def generate_reason(intent: Mapping[str, Any], project: Mapping[str, Any]) -> tuple[str, bool]:
    """返回 (理由文本, 是否由 LLM 生成)。"""
    llm = get_llm()
    if not llm.available:
        return template_reason(intent, project), False

    # 成本刹车：超预算时关闭理由生成，保留匹配排序（11.3）
    if llm.over_budget:
        log.warning("LLM budget exceeded, falling back to template reasons")
        return template_reason(intent, project), False

    messages = reason_prompt(
        intent_summary=intent_summary(intent),
        project_name=str(project.get("full_name") or ""),
        capability_summary=str(project.get("capability_summary") or project.get("description") or ""),
        stars=int(project.get("stars") or 0),
        language=str(project.get("language") or ""),
        license_id=str(project.get("license_spdx_id") or ""),
        depended=int(project.get("depended_on_by_count") or 0),
        contributors=int(project.get("contributors_count") or 0),
        setup_complexity=int(project.get("setup_complexity") or 3),
        ops_burden=int(project.get("ops_burden") or 3),
    )
    try:
        text = await llm.chat(model_for("reason"), messages, temperature=0.5, max_tokens=300)
        cleaned = (text or "").strip().strip('"').strip()
        if len(cleaned) < 10:
            raise LLMUnavailable("reason too short")
        return cleaned, True
    except (LLMUnavailable, Exception) as exc:  # noqa: BLE001
        log.warning("reason generation failed for %s: %s", project.get("full_name"), exc)
        return template_reason(intent, project), False


async def attach_reasons(
    intent: Mapping[str, Any], projects: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """给 Top N 并发生成理由。返回统计信息（用于监控 13.1 理由生成失败率）。"""
    if not projects:
        return {"total": 0, "llm": 0, "template": 0}

    results = await asyncio.gather(
        *(generate_reason(intent, project) for project in projects), return_exceptions=True
    )

    llm_count = 0
    for project, outcome in zip(projects, results):
        if isinstance(outcome, BaseException):
            log.warning("reason task crashed for %s: %s", project.get("full_name"), outcome)
            project["match_reason"] = template_reason(intent, project)
            continue
        reason, by_llm = outcome
        project["match_reason"] = reason
        if by_llm:
            llm_count += 1

    return {
        "total": len(projects),
        "llm": llm_count,
        "template": len(projects) - llm_count,
    }


def follow_up_suggestions(
    intent: Mapping[str, Any], results: Sequence[Mapping[str, Any]], more_count: int
) -> list[str]:
    """需求文档 8.3 的 follow_up_suggestions。按当前上下文动态生成。"""
    suggestions: list[str] = []

    if results and "easy-to-setup" not in (intent.get("soft_preferences") or []):
        if any(int(r.get("setup_complexity") or 3) >= 3 for r in results):
            suggestions.append("要更轻量的方案？")
    if len(results) >= 2:
        suggestions.append(f"对比这{min(len(results), 3)}个？")
    if results:
        suggestions.append("看部署教程？")
    if more_count > 0:
        suggestions.append(f"看更多同类({more_count}个)")
    if (intent.get("constraints") or {}).get("team_size") == "any":
        suggestions.append("告诉我团队规模，推荐更准")
    if not (intent.get("constraints") or {}).get("language"):
        suggestions.append("限定编程语言？")

    return suggestions[:4]
