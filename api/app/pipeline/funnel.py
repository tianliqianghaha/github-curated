"""五层筛选漏斗 + 状态流转（需求文档 3.3 / 3.6）。

    第零层：黑名单拦截 + 类型/AI 标记（黑名单直接丢弃，其余只标记不过滤）
    第一层：绝对地板（≥1000⭐ + 365天内有Commit + 非Fork/归档）
    第二层：有用性硬门槛（四条 AND，资格制）
    第三层：自动通道（行业标杆保送，前置合规校验，不通过回退积分）
    第四层：积分评分（≥82 入选，60-81 观察池）
    持续维护：降级 + 观察池 + 移除
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from app.config import get_rules
from app.pipeline.scoring import ScoreResult, _days_since, decide_status, evaluate, is_osi_license

log = logging.getLogger(__name__)


@dataclass
class FunnelDecision:
    repo_id: int
    full_name: str
    passed: bool
    stage: str                      # 淘汰/入选发生在哪一层
    status: str                     # active/watch/removed/rejected
    reason: str = ""
    failed_gates: list[str] = field(default_factory=list)
    score: ScoreResult | None = None
    whitelisted: bool = False
    blacklisted: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "repo_id": self.repo_id,
            "full_name": self.full_name,
            "passed": self.passed,
            "stage": self.stage,
            "status": self.status,
            "reason": self.reason,
            "failed_gates": self.failed_gates,
            "whitelisted": self.whitelisted,
            "blacklisted": self.blacklisted,
            "score": self.score.as_dict() if self.score else None,
        }


# ═══════════════════════════════════════════════════
# 第零层：黑名单
# ═══════════════════════════════════════════════════
def layer0_blacklist(repo_id: int, blacklist: set[int]) -> bool:
    """True 表示被黑名单拦截，直接丢弃。"""
    if not get_rules().get("blacklist.enabled", True):
        return False
    return repo_id in blacklist


# ═══════════════════════════════════════════════════
# 第一层：绝对地板
# ═══════════════════════════════════════════════════
def layer1_floor(
    project: Mapping[str, Any], *, now: datetime | None = None
) -> tuple[bool, list[str]]:
    floor = get_rules().section("floor")
    failed: list[str] = []

    min_stars = int(floor.get("min_stars") or 0)
    if min_stars and (project.get("stars") or 0) < min_stars:
        failed.append(f"stars<{min_stars}")

    max_inactive = int(floor.get("max_inactive_days") or 0)
    if max_inactive:
        days = _days_since(project.get("last_commit_at"), now=now)
        if days is None:
            # 没采到 last_commit_at 时退回 pushed_at，两者都没有才判失败
            days = _days_since(project.get("pushed_at"), now=now)
        if days is None or days > max_inactive:
            failed.append(f"no_commit_within_{max_inactive}d")

    if floor.get("exclude_forks") and project.get("is_fork"):
        failed.append("is_fork")
    if floor.get("exclude_archived") and project.get("archived"):
        failed.append("archived")
    if floor.get("exclude_empty"):
        # 空仓库：没有 README 也没有语言，基本是占位仓库
        if not (project.get("readme_length") or 0) and not project.get("language"):
            failed.append("empty_repo")

    return not failed, failed


# ═══════════════════════════════════════════════════
# 第二层：有用性硬门槛（四条 AND）
# ═══════════════════════════════════════════════════
def layer2_utility_gate(
    project: Mapping[str, Any],
    *,
    whitelist_exempt_rules: set[str] | None = None,
    now: datetime | None = None,
) -> tuple[bool, list[str]]:
    """四条 AND：OSI License + README≥500字含使用说明 + Contributors≥2 + 365天内有Commit。

    白名单项目可豁免 rules.yaml 里 utility_gate.whitelist_exempt 列出的规则
    （默认只允许豁免 min_contributors —— 单人维护但确实好用的项目值得破例，
    但 License 和文档这两条是"有用性"的底线，不给豁免）。
    """
    gate = get_rules().section("utility_gate")
    allowed_exempt = set(gate.get("whitelist_exempt") or [])
    exempt = (whitelist_exempt_rules or set()) & allowed_exempt
    failed: list[str] = []

    if gate.get("require_osi_license") and "require_osi_license" not in exempt:
        if not is_osi_license(project.get("license_spdx_id")):
            failed.append("require_osi_license")

    min_len = int(gate.get("readme_min_length") or 0)
    if min_len and "readme_min_length" not in exempt:
        if (project.get("readme_length") or 0) < min_len:
            failed.append("readme_min_length")

    if gate.get("readme_require_usage") and "readme_require_usage" not in exempt:
        if not project.get("readme_has_usage"):
            failed.append("readme_require_usage")

    min_contributors = int(gate.get("min_contributors") or 0)
    if min_contributors and "min_contributors" not in exempt:
        if (project.get("contributors_count") or 0) < min_contributors:
            failed.append("min_contributors")

    within = int(gate.get("require_commit_within_days") or 0)
    if within and "require_commit_within_days" not in exempt:
        days = _days_since(project.get("last_commit_at"), now=now)
        if days is None or days > within:
            failed.append("require_commit_within_days")

    return not failed, failed


# ═══════════════════════════════════════════════════
# 漏斗主流程
# ═══════════════════════════════════════════════════
def run_funnel(
    project: Mapping[str, Any],
    *,
    blacklist: set[int] | None = None,
    whitelist: dict[int, set[str]] | None = None,
    now: datetime | None = None,
) -> FunnelDecision:
    """对单个项目跑完整漏斗。纯函数，不碰数据库，方便单测。"""
    repo_id = int(project["repo_id"])
    full_name = str(project.get("full_name") or repo_id)
    now = now or datetime.now(timezone.utc)

    blacklist = blacklist or set()
    whitelist = whitelist or {}
    is_whitelisted = repo_id in whitelist and get_rules().get("whitelist.enabled", True)

    # ── 第零层 ──
    if layer0_blacklist(repo_id, blacklist):
        return FunnelDecision(
            repo_id, full_name, False, "layer0_blacklist", "removed",
            reason="命中黑名单", blacklisted=True,
        )

    # ── 第一层：地板。白名单也不能豁免地板，否则池子会被垃圾仓库污染 ──
    ok, failed = layer1_floor(project, now=now)
    if not ok:
        return FunnelDecision(
            repo_id, full_name, False, "layer1_floor", "rejected",
            reason="未过绝对地板: " + ", ".join(failed),
            failed_gates=failed, whitelisted=is_whitelisted,
        )

    # ── 第二层：有用性硬门槛 ──
    ok, failed = layer2_utility_gate(
        project, whitelist_exempt_rules=whitelist.get(repo_id), now=now
    )
    if not ok:
        return FunnelDecision(
            repo_id, full_name, False, "layer2_utility_gate", "rejected",
            reason="未过有用性硬门槛: " + ", ".join(failed),
            failed_gates=failed, whitelisted=is_whitelisted,
        )

    # ── 第三层 + 第四层 ──
    result = evaluate(project, now=now)
    status = decide_status(result)

    if result.pass_auto_channel:
        return FunnelDecision(
            repo_id, full_name, True, "layer3_auto_channel", status,
            reason=f"自动通道入选（{result.auto_channel_type}）",
            score=result, whitelisted=is_whitelisted,
        )

    threshold_active = float(get_rules().get("scoring.threshold_active", 82))
    threshold_watch = float(get_rules().get("scoring.threshold_watch", 60))
    if status == "active":
        reason = f"积分入选（{result.final_score:.1f} ≥ {threshold_active}）"
        passed = True
    elif status == "watch":
        reason = f"进入观察池（{threshold_watch} ≤ {result.final_score:.1f} < {threshold_active}）"
        passed = False
    else:
        reason = f"分数不足（{result.final_score:.1f} < {threshold_watch}）"
        passed = False

    return FunnelDecision(
        repo_id, full_name, passed, "layer4_scoring", status,
        reason=reason, score=result, whitelisted=is_whitelisted,
    )


# ═══════════════════════════════════════════════════
# 3.6 状态流转
# ═══════════════════════════════════════════════════
def transition_status(
    current_status: str,
    current_watch_fail_count: int,
    decision: FunnelDecision,
) -> tuple[str, int, str | None]:
    """结合历史状态决定新状态。返回 (新状态, 新的连续失败次数, 变更说明)。

    观察池语义：连续 max_consecutive_failures 次重评都没回到 active 才移除，
    避免单次数据抓取抖动（比如 contributors 接口偶发超时返回 0）就把项目踢掉。
    """
    watch_rules = get_rules().section("watch_pool")
    max_failures = int(watch_rules.get("max_consecutive_failures") or 3)
    new_status = decision.status

    # 黑名单/未过地板/未过门槛：直接终态
    if decision.stage in ("layer0_blacklist", "layer1_floor", "layer2_utility_gate"):
        note = None if current_status == new_status else f"{current_status} → {new_status}：{decision.reason}"
        return new_status, 0, note

    if new_status == "active":
        note = None if current_status == "active" else f"{current_status} → active：{decision.reason}"
        return "active", 0, note

    if new_status == "watch":
        fail_count = current_watch_fail_count + 1 if current_status == "watch" else 1
        if fail_count >= max_failures:
            return "removed", fail_count, (
                f"watch → removed：连续 {fail_count} 次重评未达标（{decision.reason}）"
            )
        note = f"{current_status} → watch：{decision.reason}（连续第 {fail_count} 次）"
        return "watch", fail_count, note

    # removed：曾是 active 的先降级到 watch 缓冲一次，给项目一个恢复机会
    if current_status == "active":
        return "watch", 1, f"active → watch：{decision.reason}"

    fail_count = current_watch_fail_count + 1
    note = None if current_status == "removed" else f"{current_status} → removed：{decision.reason}"
    return "removed", fail_count, note


def funnel_summary(decisions: list[FunnelDecision]) -> dict[str, Any]:
    """漏斗各层统计，供 /about 页面和监控使用（9.9 数据可视化）。"""
    summary: dict[str, Any] = {
        "total": len(decisions),
        "by_stage": {},
        "by_status": {},
        "passed": 0,
        "auto_qualified": 0,
        "failed_gate_counts": {},
    }
    for d in decisions:
        summary["by_stage"][d.stage] = summary["by_stage"].get(d.stage, 0) + 1
        summary["by_status"][d.status] = summary["by_status"].get(d.status, 0) + 1
        if d.passed:
            summary["passed"] += 1
        if d.score and d.score.pass_auto_channel:
            summary["auto_qualified"] += 1
        for gate in d.failed_gates:
            summary["failed_gate_counts"][gate] = summary["failed_gate_counts"].get(gate, 0) + 1
    return summary
