"""评分引擎：8维100分制 + 衰减惩罚 + 自动通道（需求文档 3.3 / 3.4 / 3.5）。

需求文档给出了每个维度的满分和设计理由，但没有规定分数曲线。这里的曲线全部
用分段线性插值（_curve）实现，每档阈值都写在常量里可直接调，理由随注释说明。
统一原则：地板已保证 ≥1000⭐/365天内有commit，所以曲线起点不从 0 给分，
而是从"刚过地板"给基础分，把分辨率留给真正拉开差距的区间。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from app.config import get_rules


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _days_since(value: datetime | None, *, now: datetime | None = None) -> float | None:
    if value is None:
        return None
    now = now or _now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return (now - value).total_seconds() / 86400.0


def _curve(value: float, points: Sequence[tuple[float, float]]) -> float:
    """分段线性插值。points 必须按 x 升序，返回值裁剪在首尾 y 之间。"""
    if not points:
        return 0.0
    if value <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if value <= x1:
            if x1 == x0:
                return y1
            ratio = (value - x0) / (x1 - x0)
            return y0 + ratio * (y1 - y0)
    return points[-1][1]


# ═══════════════════════════════════════════════════
# 各维度分数曲线
# ═══════════════════════════════════════════════════

# ① Stars 总量（满分 12）：地板已保证≥1000，不需重奖 → 曲线压得很平
STARS_CURVE = [(1000, 3.0), (2500, 5.0), (5000, 7.0), (10000, 8.5), (30000, 10.5), (100000, 12.0)]

# ② 近期活跃度（满分 20）：核心指标，用 7/30/90/365 天 commit 数分层
COMMIT_7D_CURVE = [(0, 0.0), (1, 2.0), (5, 4.0), (15, 5.5), (40, 6.0)]
COMMIT_30D_CURVE = [(0, 0.0), (1, 2.0), (10, 4.5), (30, 6.0), (100, 7.0)]
COMMIT_90D_CURVE = [(0, 0.0), (5, 1.5), (30, 3.0), (100, 4.0)]
# 最后一次 commit 距今天数：越近越好
LAST_COMMIT_CURVE = [(0, 3.0), (7, 3.0), (30, 2.4), (90, 1.6), (180, 0.8), (365, 0.0)]

# ③ 增长势能 30 天（满分 15）
GROWTH_30D_CURVE = [(0, 0.0), (20, 3.0), (100, 6.5), (400, 9.5), (1500, 12.5), (4000, 15.0)]
# fork 增长作为"真用了"的辅证，占增长维度里的一小部分
FORK_GAIN_CURVE = [(0, 0.0), (5, 0.8), (30, 1.6), (150, 2.5)]

# ④ 文档质量（满分 18）："有用"=能看懂能用，权重最高之一
README_LENGTH_CURVE = [(500, 2.0), (1500, 4.0), (4000, 6.0), (10000, 7.0)]

# ⑤ 协作规模（满分 12）：多人维护 = 可持续
CONTRIBUTORS_CURVE = [(2, 2.0), (5, 4.0), (10, 6.0), (25, 8.5), (80, 10.5), (300, 12.0)]

# ⑥ 版本管理（满分 5）：有版本 = 成熟
RELEASE_COUNT_CURVE = [(0, 0.0), (1, 1.2), (5, 2.0), (20, 2.8), (60, 3.0)]
LATEST_RELEASE_CURVE = [(0, 2.0), (90, 2.0), (180, 1.4), (365, 0.8), (730, 0.0)]

# ⑦ 社区互动（满分 5）：有人回应 = 活的
PR_ACTIVITY_CURVE = [(0, 0.0), (3, 0.8), (15, 1.5), (60, 2.0)]

# ⑧ 被依赖数（满分 13）：被依赖 = 真实生产有用
DEPENDED_CURVE = [(0, 0.0), (10, 2.5), (50, 5.0), (200, 7.5), (1000, 10.5), (5000, 13.0)]


@dataclass
class ScoreResult:
    stars_score: float = 0.0
    recency_score: float = 0.0
    growth_score: float = 0.0
    doc_score: float = 0.0
    collab_score: float = 0.0
    version_score: float = 0.0
    community_score: float = 0.0
    dep_score: float = 0.0
    positive_total: float = 0.0
    penalty_total: float = 0.0
    penalty_detail: dict[str, float] = field(default_factory=dict)
    penalty_exempted: bool = False
    exemption_reason: str | None = None
    final_score: float = 0.0
    pass_auto_channel: bool = False
    auto_channel_type: str | None = None
    risk_flags: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "stars_score": round(self.stars_score, 2),
            "recency_score": round(self.recency_score, 2),
            "growth_score": round(self.growth_score, 2),
            "doc_score": round(self.doc_score, 2),
            "collab_score": round(self.collab_score, 2),
            "version_score": round(self.version_score, 2),
            "community_score": round(self.community_score, 2),
            "dep_score": round(self.dep_score, 2),
            "positive_total": round(self.positive_total, 2),
            "penalty_total": round(self.penalty_total, 2),
            "penalty_detail": self.penalty_detail,
            "penalty_exempted": self.penalty_exempted,
            "exemption_reason": self.exemption_reason,
            "final_score": round(self.final_score, 2),
            "pass_auto_channel": self.pass_auto_channel,
            "auto_channel_type": self.auto_channel_type,
            "risk_flags": self.risk_flags,
        }


def _scale(raw: float, raw_max: float, weight: float) -> float:
    """把子项累加值按维度满分归一化，便于单独调曲线不破坏总分 100 制。"""
    if raw_max <= 0:
        return 0.0
    return max(0.0, min(raw / raw_max, 1.0)) * weight


def _g(project: Mapping[str, Any], key: str, default: Any = 0) -> Any:
    value = project.get(key)
    return default if value is None else value


# ═══════════════════════════════════════════════════
# 正向 8 维
# ═══════════════════════════════════════════════════
def score_stars(project: Mapping[str, Any], weight: float) -> float:
    return _scale(_curve(_g(project, "stars"), STARS_CURVE), STARS_CURVE[-1][1], weight)


def score_recency(project: Mapping[str, Any], weight: float, *, now: datetime | None = None) -> float:
    """近期活跃度。commit 数为主，最后提交时间为辅。

    recency_release_floor：只有 Release 很新但 commit 统计缺失/为空时给的保底分，
    对应"发版了就说明还活着"，避免把 commit 采集失败误判成不活跃。
    """
    rules = get_rules()
    raw = (
        _curve(_g(project, "commit_count_7d"), COMMIT_7D_CURVE)
        + _curve(_g(project, "commit_count_30d"), COMMIT_30D_CURVE)
        + _curve(_g(project, "commit_count_90d"), COMMIT_90D_CURVE)
    )
    days = _days_since(project.get("last_commit_at"), now=now)
    if days is not None:
        raw += _curve(days, LAST_COMMIT_CURVE)

    raw_max = (
        COMMIT_7D_CURVE[-1][1]
        + COMMIT_30D_CURVE[-1][1]
        + COMMIT_90D_CURVE[-1][1]
        + LAST_COMMIT_CURVE[0][1]
    )
    score = _scale(raw, raw_max, weight)

    release_floor = float(rules.get("scoring.recency_release_floor") or 0)
    release_days = _days_since(project.get("latest_release_at"), now=now)
    if release_floor and release_days is not None and release_days <= 365:
        score = max(score, release_floor)
    return score


def score_growth(project: Mapping[str, Any], weight: float) -> float:
    raw = _curve(_g(project, "star_gain_30d"), GROWTH_30D_CURVE) + _curve(
        _g(project, "fork_gain_30d"), FORK_GAIN_CURVE
    )
    return _scale(raw, GROWTH_30D_CURVE[-1][1] + FORK_GAIN_CURVE[-1][1], weight)


def score_documentation(project: Mapping[str, Any], weight: float) -> float:
    """长度只占约 40%，剩下看"有没有使用说明/代码示例/API说明"——
    一万字没有一行示例代码的 README 对选型者是没用的。"""
    raw = _curve(_g(project, "readme_length"), README_LENGTH_CURVE)
    if _g(project, "readme_has_usage", False):
        raw += 4.5
    if _g(project, "readme_has_code_examples", False):
        raw += 3.5
    if _g(project, "readme_has_api_or_config", False):
        raw += 2.5
    raw_max = README_LENGTH_CURVE[-1][1] + 4.5 + 3.5 + 2.5
    return _scale(raw, raw_max, weight)


def score_collaboration(project: Mapping[str, Any], weight: float) -> float:
    return _scale(
        _curve(_g(project, "contributors_count"), CONTRIBUTORS_CURVE),
        CONTRIBUTORS_CURVE[-1][1],
        weight,
    )


def score_versioning(project: Mapping[str, Any], weight: float, *, now: datetime | None = None) -> float:
    raw = _curve(_g(project, "release_count"), RELEASE_COUNT_CURVE)
    days = _days_since(project.get("latest_release_at"), now=now)
    if days is not None:
        raw += _curve(days, LATEST_RELEASE_CURVE)
    elif project.get("latest_tag_at") is not None:
        # 只打 tag 不发 Release 也算有版本意识，给一半
        raw += LATEST_RELEASE_CURVE[0][1] * 0.5
    return _scale(raw, RELEASE_COUNT_CURVE[-1][1] + LATEST_RELEASE_CURVE[0][1], weight)


def score_community(project: Mapping[str, Any], weight: float) -> float:
    """核心是"有人回应"：响应率比 issue 绝对数量更能说明社区是活的。"""
    created = _g(project, "issues_created_90d")
    responded = _g(project, "issues_responded_90d")
    if created > 0:
        response_ratio = min(responded / created, 1.0)
        raw = 3.0 * response_ratio
    elif responded > 0:
        raw = 3.0
    else:
        # 90 天零 issue：可能是没人用，也可能是太稳定没 bug，给中性分
        raw = 1.2
    raw += _curve(_g(project, "prs_created_90d"), PR_ACTIVITY_CURVE)
    return _scale(raw, 3.0 + PR_ACTIVITY_CURVE[-1][1], weight)


def score_depended(project: Mapping[str, Any], weight: float) -> float:
    return _scale(
        _curve(_g(project, "depended_on_by_count"), DEPENDED_CURVE), DEPENDED_CURVE[-1][1], weight
    )


# ═══════════════════════════════════════════════════
# 3.5 衰减惩罚
# ═══════════════════════════════════════════════════
def compute_penalties(
    project: Mapping[str, Any], *, now: datetime | None = None
) -> tuple[float, dict[str, float], bool, str | None, list[str]]:
    """返回 (惩罚总和(负数), 明细, 是否触发豁免, 豁免原因, 风险标记)。"""
    rules = get_rules()
    p = rules.section("penalties")
    detail: dict[str, float] = {}
    risk_flags: list[str] = []
    exempted = False
    exemption_reason: str | None = None

    depended = _g(project, "depended_on_by_count")
    exempt_threshold = int(p.get("inactive_penalty_exempt_depended_on") or 0)

    # 不活跃惩罚（被依赖≥阈值可豁免）
    days = _days_since(project.get("last_commit_at"), now=now)
    if days is not None:
        inactive_penalty = 0.0
        inactive_key = ""
        if 180 <= days < 365:
            inactive_penalty = float(p.get("inactive_180_365d") or 0)
            inactive_key = "inactive_180_365d"
        elif 365 <= days < 730:
            inactive_penalty = float(p.get("inactive_365_730d") or 0)
            inactive_key = "inactive_365_730d"
        elif days >= 730:
            # 文档只定义到 730 天，更久的按最重档处理并标风险
            inactive_penalty = float(p.get("inactive_365_730d") or 0)
            inactive_key = "inactive_over_730d"

        if inactive_penalty:
            if exempt_threshold and depended >= exempt_threshold:
                exempted = True
                exemption_reason = f"被 {depended} 个仓库依赖（≥{exempt_threshold}），豁免不活跃惩罚"
            else:
                detail[inactive_key] = inactive_penalty
            risk_flags.append("stale" if days < 730 else "very-stale")

    # 标记 deprecated：无豁免
    if _g(project, "has_deprecation_note", False):
        detail["deprecated"] = float(p.get("deprecated") or 0)
        risk_flags.append("deprecated")

    # 近90天 Star 净减少
    if _g(project, "star_net_change_90d") < 0:
        detail["star_decline_90d"] = float(p.get("star_decline_90d") or 0)
        risk_flags.append("star-decline")

    # 7天暴涨但 Contributors ≤4：典型的刷星/一次性热点
    if _g(project, "star_gain_7d") >= 1500 and _g(project, "contributors_count") <= 4:
        detail["surge_low_contributors"] = float(p.get("surge_low_contributors") or 0)
        risk_flags.append("suspicious-surge")

    # 从未有 Release 且无 Tag
    if _g(project, "release_count") == 0 and project.get("latest_tag_at") is None:
        detail["no_release_ever"] = float(p.get("no_release_ever") or 0)
        risk_flags.append("no-release")

    # 90天有 Issue 但零回复
    if _g(project, "issues_created_90d") > 0 and _g(project, "issues_responded_90d") == 0:
        detail["issues_no_response_90d"] = float(p.get("issues_no_response_90d") or 0)
        risk_flags.append("unresponsive")

    return sum(detail.values()), detail, exempted, exemption_reason, risk_flags


# ═══════════════════════════════════════════════════
# 3.3 第三层：自动通道
# ═══════════════════════════════════════════════════
OSI_LICENSES = frozenset(
    {
        "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BSD-3-Clause-Clear",
        "GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "AGPL-3.0", "MPL-2.0",
        "EPL-1.0", "EPL-2.0", "ISC", "Unlicense", "Zlib", "BSL-1.0",
        "CDDL-1.0", "Artistic-2.0", "PostgreSQL", "OSL-3.0", "NCSA", "0BSD",
        "MIT-0", "AFL-3.0", "EUPL-1.2", "CECILL-2.1", "MS-PL", "Apache-1.1",
    }
)
PERMISSIVE_LICENSES = frozenset(
    {"MIT", "MIT-0", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BSD-3-Clause-Clear",
     "ISC", "Unlicense", "Zlib", "BSL-1.0", "0BSD", "PostgreSQL", "NCSA", "MS-PL"}
)


def is_osi_license(license_spdx_id: str | None) -> bool:
    if not license_spdx_id:
        return False
    normalized = license_spdx_id.strip()
    if normalized.upper() in {"NOASSERTION", "NONE", "OTHER", ""}:
        return False
    return normalized in OSI_LICENSES or normalized.replace(".0", "") in {
        lic.replace(".0", "") for lic in OSI_LICENSES
    }


def check_compliance(project: Mapping[str, Any], *, now: datetime | None = None) -> tuple[bool, list[str]]:
    """自动通道的前置合规校验（3.3）。返回 (是否通过, 未通过项)。"""
    checks = get_rules().section("auto_qualify").get("compliance_check", {}) or {}
    failed: list[str] = []

    if checks.get("no_deprecated") and _g(project, "has_deprecation_note", False):
        failed.append("deprecated")
    min_len = int(checks.get("readme_min_length") or 0)
    if min_len and _g(project, "readme_length") < min_len:
        failed.append("readme_min_length")
    if checks.get("readme_require_usage") and not _g(project, "readme_has_usage", False):
        failed.append("readme_require_usage")
    within = int(checks.get("require_commit_within_days") or 0)
    if within:
        days = _days_since(project.get("last_commit_at"), now=now)
        if days is None or days > within:
            failed.append("require_commit_within_days")
    if checks.get("require_osi_license") and not is_osi_license(project.get("license_spdx_id")):
        failed.append("require_osi_license")

    return not failed, failed


def check_auto_channel(
    project: Mapping[str, Any], *, now: datetime | None = None
) -> tuple[bool, str | None, list[str]]:
    """检查是否命中自动通道。返回 (是否入选, 通道类型, 合规未通过项)。

    命中通道但合规不通过时返回 (False, 通道名, 未通过项)——调用方据此回退积分制，
    这正是需求文档"不通过 → 回退积分"的语义。
    """
    section = get_rules().section("auto_qualify")
    channels = section.get("channels", {}) or {}
    surge_extra = section.get("surge_extra_requirement", {}) or {}

    hit: str | None = None
    if channels.get("stars_min") and _g(project, "stars") >= int(channels["stars_min"]):
        hit = "stars"
    elif channels.get("forks_min") and _g(project, "forks") >= int(channels["forks_min"]):
        hit = "forks"
    elif channels.get("contributors_min") and _g(project, "contributors_count") >= int(
        channels["contributors_min"]
    ):
        hit = "contributors"
    elif channels.get("depended_on_min") and _g(project, "depended_on_by_count") >= int(
        channels["depended_on_min"]
    ):
        hit = "depended_on"
    else:
        # 暴涨通道需要额外满足防刷星条件
        surge_7d = channels.get("star_gain_7d_min")
        surge_30d = channels.get("star_gain_30d_min")
        surge_hit = None
        if surge_7d and _g(project, "star_gain_7d") >= int(surge_7d):
            surge_hit = "surge_7d"
        elif surge_30d and _g(project, "star_gain_30d") >= int(surge_30d):
            surge_hit = "surge_30d"

        if surge_hit:
            min_contrib = int(surge_extra.get("min_contributors") or 0)
            min_commits = int(surge_extra.get("min_commits_30d") or 0)
            conditions = [
                _g(project, "contributors_count") >= min_contrib,
                _g(project, "commit_count_30d") >= min_commits,
            ]
            logic = str(surge_extra.get("logic") or "AND").upper()
            if (logic == "AND" and all(conditions)) or (logic == "OR" and any(conditions)):
                hit = surge_hit

    if not hit:
        return False, None, []

    compliant, failed = check_compliance(project, now=now)
    return compliant, hit, failed


# ═══════════════════════════════════════════════════
# 主入口
# ═══════════════════════════════════════════════════
def evaluate(project: Mapping[str, Any], *, now: datetime | None = None) -> ScoreResult:
    """对单个项目跑完第三层 + 第四层，得出最终分数与自动通道结论。"""
    rules = get_rules()
    weights = rules.section("scoring").get("weights", {}) or {}
    result = ScoreResult()

    result.stars_score = score_stars(project, float(weights.get("stars_total", 12)))
    result.recency_score = score_recency(project, float(weights.get("recency", 20)), now=now)
    result.growth_score = score_growth(project, float(weights.get("growth_30d", 15)))
    result.doc_score = score_documentation(project, float(weights.get("documentation", 18)))
    result.collab_score = score_collaboration(project, float(weights.get("collaboration", 12)))
    result.version_score = score_versioning(project, float(weights.get("versioning", 5)), now=now)
    result.community_score = score_community(project, float(weights.get("community", 5)))
    result.dep_score = score_depended(project, float(weights.get("depended_on", 13)))

    result.positive_total = (
        result.stars_score
        + result.recency_score
        + result.growth_score
        + result.doc_score
        + result.collab_score
        + result.version_score
        + result.community_score
        + result.dep_score
    )

    penalty_total, detail, exempted, reason, risk_flags = compute_penalties(project, now=now)
    result.penalty_detail = {k: round(v, 2) for k, v in detail.items()}
    result.penalty_exempted = exempted
    result.exemption_reason = reason
    result.risk_flags = risk_flags

    auto_pass, channel, _failed = check_auto_channel(project, now=now)
    result.pass_auto_channel = auto_pass
    result.auto_channel_type = channel if auto_pass else None

    apply_penalty_to_auto = bool(rules.section("auto_qualify").get("apply_penalty", False))
    if auto_pass and not apply_penalty_to_auto:
        # 自动通道保送：不扣分，但风险标记照常记录以便前端展示
        result.penalty_total = 0.0
        result.final_score = min(result.positive_total, 100.0)
    else:
        result.penalty_total = penalty_total
        result.final_score = max(0.0, min(result.positive_total + penalty_total, 100.0))

    return result


def decide_status(result: ScoreResult) -> str:
    """第四层阈值 → 状态（3.6）。自动通道保送直接 active。"""
    scoring = get_rules().section("scoring")
    threshold_active = float(scoring.get("threshold_active", 82))
    threshold_watch = float(scoring.get("threshold_watch", 60))

    if result.pass_auto_channel:
        return "active"
    if result.final_score >= threshold_active:
        return "active"
    if result.final_score >= threshold_watch:
        return "watch"
    return "removed"
