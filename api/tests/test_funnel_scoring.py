"""五层漏斗与评分引擎单测（对应需求文档 3.3 / 3.4 / 3.5 / 3.6）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.pipeline.funnel import (
    layer1_floor,
    layer2_utility_gate,
    run_funnel,
    transition_status,
)
from app.pipeline.scoring import (
    _curve,
    check_auto_channel,
    check_compliance,
    compute_penalties,
    decide_status,
    evaluate,
    is_osi_license,
)

# ═══════════════════════════════════════════════════
# 第一层：绝对地板
# ═══════════════════════════════════════════════════


@pytest.mark.parametrize(
    "override, expected_gate",
    [
        ({"stars": 999}, "stars<1000"),
        ({"is_fork": True}, "is_fork"),
        ({"archived": True}, "archived"),
    ],
)
def test_floor_rejects(midtier_project: dict[str, Any], now: datetime, override: dict, expected_gate: str) -> None:
    project = {**midtier_project, **override}
    ok, failed = layer1_floor(project, now=now)
    assert not ok
    assert expected_gate in failed


def test_floor_rejects_stale_commit(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "last_commit_at": now - timedelta(days=400), "pushed_at": None}
    ok, failed = layer1_floor(project, now=now)
    assert not ok
    assert "no_commit_within_365d" in failed


def test_floor_falls_back_to_pushed_at(midtier_project: dict[str, Any], now: datetime) -> None:
    """last_commit_at 采集失败时应回退 pushed_at，而不是直接判死。"""
    project = {**midtier_project, "last_commit_at": None, "pushed_at": now - timedelta(days=10)}
    ok, failed = layer1_floor(project, now=now)
    assert ok, failed


def test_floor_accepts_healthy(benchmark_project: dict[str, Any], now: datetime) -> None:
    ok, failed = layer1_floor(benchmark_project, now=now)
    assert ok, failed


# ═══════════════════════════════════════════════════
# 第二层：有用性硬门槛（四条 AND）
# ═══════════════════════════════════════════════════


@pytest.mark.parametrize(
    "override, expected_gate",
    [
        ({"license_spdx_id": None}, "require_osi_license"),
        ({"license_spdx_id": "NOASSERTION"}, "require_osi_license"),
        ({"license_spdx_id": "CC0-1.0"}, "require_osi_license"),
        ({"readme_length": 400}, "readme_min_length"),
        ({"readme_has_usage": False}, "readme_require_usage"),
        ({"contributors_count": 1}, "min_contributors"),
    ],
)
def test_utility_gate_rejects(
    midtier_project: dict[str, Any], now: datetime, override: dict, expected_gate: str
) -> None:
    project = {**midtier_project, **override}
    ok, failed = layer2_utility_gate(project, now=now)
    assert not ok
    assert expected_gate in failed


def test_whitelist_can_exempt_min_contributors(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "contributors_count": 1}
    ok, failed = layer2_utility_gate(
        project, whitelist_exempt_rules={"min_contributors"}, now=now
    )
    assert ok, failed


def test_whitelist_cannot_exempt_license(midtier_project: dict[str, Any], now: datetime) -> None:
    """License 和文档是"有用性"底线，rules.yaml 不允许白名单豁免。"""
    project = {**midtier_project, "license_spdx_id": None}
    ok, failed = layer2_utility_gate(
        project, whitelist_exempt_rules={"require_osi_license"}, now=now
    )
    assert not ok
    assert "require_osi_license" in failed


def test_osi_license_recognition() -> None:
    for lic in ("MIT", "Apache-2.0", "GPL-3.0", "BSD-3-Clause", "MPL-2.0", "AGPL-3.0", "ISC"):
        assert is_osi_license(lic), lic
    for lic in (None, "", "NOASSERTION", "CC0-1.0", "CC-BY-4.0", "Proprietary", "WTFPL"):
        assert not is_osi_license(lic), lic


# ═══════════════════════════════════════════════════
# 第三层：自动通道
# ═══════════════════════════════════════════════════


def test_auto_channel_stars(benchmark_project: dict[str, Any], now: datetime) -> None:
    passed, channel, failed = check_auto_channel(benchmark_project, now=now)
    assert passed and channel == "stars" and not failed


def test_auto_channel_requires_compliance(benchmark_project: dict[str, Any], now: datetime) -> None:
    """命中通道但 deprecated → 不入选，回退积分制。"""
    project = {**benchmark_project, "has_deprecation_note": True}
    passed, channel, failed = check_auto_channel(project, now=now)
    assert channel == "stars"
    assert not passed
    assert "deprecated" in failed


def test_auto_channel_by_depended_on(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "depended_on_by_count": 1500}
    passed, channel, _ = check_auto_channel(project, now=now)
    assert passed and channel == "depended_on"


def test_surge_channel_blocked_without_extra_requirements(
    midtier_project: dict[str, Any], now: datetime
) -> None:
    """7天暴涨但人少提交少 → 防刷星条件不满足，不给保送。"""
    project = {**midtier_project, "star_gain_7d": 2000, "contributors_count": 3, "commit_count_30d": 5}
    passed, channel, _ = check_auto_channel(project, now=now)
    assert channel is None and not passed


def test_surge_channel_passes_with_extra_requirements(
    midtier_project: dict[str, Any], now: datetime
) -> None:
    project = {**midtier_project, "star_gain_7d": 2000, "contributors_count": 10, "commit_count_30d": 30}
    passed, channel, _ = check_auto_channel(project, now=now)
    assert channel == "surge_7d" and passed


def test_compliance_check_detects_all_violations(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {
        **midtier_project,
        "has_deprecation_note": True,
        "readme_length": 100,
        "readme_has_usage": False,
        "license_spdx_id": None,
        "last_commit_at": now - timedelta(days=500),
    }
    ok, failed = check_compliance(project, now=now)
    assert not ok
    assert set(failed) == {
        "deprecated", "readme_min_length", "readme_require_usage",
        "require_commit_within_days", "require_osi_license",
    }


# ═══════════════════════════════════════════════════
# 第四层：8 维评分
# ═══════════════════════════════════════════════════

DIMENSION_MAXES = {
    "stars_score": 12, "recency_score": 20, "growth_score": 15, "doc_score": 18,
    "collab_score": 12, "version_score": 5, "community_score": 5, "dep_score": 13,
}


def test_no_dimension_exceeds_its_weight(benchmark_project: dict[str, Any], now: datetime) -> None:
    """每个维度都不能超过 3.4 节规定的满分，否则总分就不是 100 制了。"""
    result = evaluate(benchmark_project, now=now)
    for field, maximum in DIMENSION_MAXES.items():
        value = getattr(result, field)
        assert 0 <= value <= maximum + 1e-6, f"{field}={value} exceeds max {maximum}"


def test_total_weights_sum_to_100() -> None:
    assert sum(DIMENSION_MAXES.values()) == 100


def test_benchmark_scores_high(benchmark_project: dict[str, Any], now: datetime) -> None:
    result = evaluate(benchmark_project, now=now)
    assert result.final_score >= 90, result.as_dict()
    assert result.pass_auto_channel
    assert decide_status(result) == "active"


def test_midtier_below_active_threshold(midtier_project: dict[str, Any], now: datetime) -> None:
    result = evaluate(midtier_project, now=now)
    assert not result.pass_auto_channel
    assert result.final_score < 82


def test_documentation_weight_rewards_usable_docs(midtier_project: dict[str, Any], now: datetime) -> None:
    """文档权重 18 是核心：有使用说明和示例的项目文档分必须显著更高。"""
    rich = evaluate(midtier_project, now=now).doc_score
    poor = evaluate(
        {
            **midtier_project,
            "readme_has_usage": False,
            "readme_has_code_examples": False,
            "readme_has_api_or_config": False,
        },
        now=now,
    ).doc_score
    assert rich > poor * 1.5


def test_depended_on_weight_matters(midtier_project: dict[str, Any], now: datetime) -> None:
    low = evaluate({**midtier_project, "depended_on_by_count": 0}, now=now).dep_score
    high = evaluate({**midtier_project, "depended_on_by_count": 3000}, now=now).dep_score
    assert high > low
    assert high <= 13 + 1e-6


# ═══════════════════════════════════════════════════
# 3.5 衰减惩罚
# ═══════════════════════════════════════════════════


def test_penalty_inactive_180_365(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "last_commit_at": now - timedelta(days=250)}
    total, detail, exempted, _, flags = compute_penalties(project, now=now)
    assert detail["inactive_180_365d"] == -8
    assert not exempted
    assert "stale" in flags


def test_penalty_inactive_exempted_by_high_dependents(midtier_project: dict[str, Any], now: datetime) -> None:
    """被依赖 ≥200 豁免不活跃惩罚（3.5）。"""
    project = {**midtier_project, "last_commit_at": now - timedelta(days=250), "depended_on_by_count": 500}
    total, detail, exempted, reason, _ = compute_penalties(project, now=now)
    assert exempted and reason
    assert "inactive_180_365d" not in detail


def test_penalty_deprecated_has_no_exemption(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "has_deprecation_note": True, "depended_on_by_count": 100000}
    _, detail, _, _, flags = compute_penalties(project, now=now)
    assert detail["deprecated"] == -20
    assert "deprecated" in flags


def test_penalty_star_decline(midtier_project: dict[str, Any], now: datetime) -> None:
    _, detail, _, _, flags = compute_penalties({**midtier_project, "star_net_change_90d": -100}, now=now)
    assert detail["star_decline_90d"] == -8
    assert "star-decline" in flags


def test_penalty_surge_low_contributors(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "star_gain_7d": 2000, "contributors_count": 3}
    _, detail, _, _, flags = compute_penalties(project, now=now)
    assert detail["surge_low_contributors"] == -8
    assert "suspicious-surge" in flags


def test_penalty_no_release_ever(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "release_count": 0, "latest_tag_at": None}
    _, detail, _, _, flags = compute_penalties(project, now=now)
    assert detail["no_release_ever"] == -5
    assert "no-release" in flags


def test_penalty_issues_no_response(midtier_project: dict[str, Any], now: datetime) -> None:
    project = {**midtier_project, "issues_created_90d": 40, "issues_responded_90d": 0}
    _, detail, _, _, flags = compute_penalties(project, now=now)
    assert detail["issues_no_response_90d"] == -5
    assert "unresponsive" in flags


def test_auto_channel_skips_penalties(benchmark_project: dict[str, Any], now: datetime) -> None:
    """rules.yaml 里 auto_qualify.apply_penalty=false：保送项目不扣分，但风险标记要留。"""
    project = {**benchmark_project, "star_net_change_90d": -100}
    result = evaluate(project, now=now)
    assert result.pass_auto_channel
    assert result.penalty_total == 0
    assert "star-decline" in result.risk_flags


def test_score_never_negative(midtier_project: dict[str, Any], now: datetime) -> None:
    """惩罚叠加不能把分数打成负数。"""
    project = {
        **midtier_project,
        "stars": 1000, "contributors_count": 2, "readme_length": 500,
        "has_deprecation_note": True,
        "last_commit_at": now - timedelta(days=700),
        "star_net_change_90d": -500,
        "release_count": 0, "latest_tag_at": None, "latest_release_at": None,
        "issues_created_90d": 10, "issues_responded_90d": 0,
        "commit_count_7d": 0, "commit_count_30d": 0, "commit_count_90d": 0,
        "star_gain_30d": 0, "fork_gain_30d": 0, "depended_on_by_count": 0,
    }
    result = evaluate(project, now=now)
    assert result.final_score >= 0


# ═══════════════════════════════════════════════════
# 漏斗整体 + 3.6 状态流转
# ═══════════════════════════════════════════════════


def test_funnel_blacklist_wins(benchmark_project: dict[str, Any], now: datetime) -> None:
    decision = run_funnel(benchmark_project, blacklist={1}, now=now)
    assert decision.blacklisted
    assert decision.status == "removed"
    assert decision.stage == "layer0_blacklist"


def test_funnel_layer_order(midtier_project: dict[str, Any], now: datetime) -> None:
    """地板不过就不该继续算门槛 —— 淘汰原因必须指向最早失败的那一层。"""
    project = {**midtier_project, "stars": 500, "license_spdx_id": None}
    decision = run_funnel(project, now=now)
    assert decision.stage == "layer1_floor"


def test_funnel_benchmark_active(benchmark_project: dict[str, Any], now: datetime) -> None:
    decision = run_funnel(benchmark_project, now=now)
    assert decision.passed
    assert decision.status == "active"
    assert decision.stage == "layer3_auto_channel"


def test_watch_pool_removes_after_consecutive_failures(midtier_project: dict[str, Any], now: datetime) -> None:
    """连续 3 次未达标才移除（rules.yaml max_consecutive_failures=3）。"""
    decision = run_funnel({**midtier_project, "stars": 1200}, now=now)
    # 构造一个落在 watch 区间的判定
    decision.status = "watch"

    status, count, _ = transition_status("watch", 1, decision)
    assert status == "watch" and count == 2
    status, count, note = transition_status("watch", 2, decision)
    assert status == "removed" and count == 3 and note


def test_active_degrades_to_watch_first(midtier_project: dict[str, Any], now: datetime) -> None:
    """曾是 active 的项目即使算出 removed，也先降到 watch 缓冲一次。"""
    decision = run_funnel(midtier_project, now=now)
    decision.status = "removed"
    status, count, note = transition_status("active", 0, decision)
    assert status == "watch" and count == 1 and note


def test_active_resets_fail_count(benchmark_project: dict[str, Any], now: datetime) -> None:
    decision = run_funnel(benchmark_project, now=now)
    status, count, _ = transition_status("watch", 2, decision)
    assert status == "active" and count == 0


# ═══════════════════════════════════════════════════
# _curve：分段线性插值（全部评分曲线的公共原语）
# ═══════════════════════════════════════════════════
POINTS = [(0, 0.0), (10, 5.0), (30, 9.0)]


def test_curve_clamps_below_first_point() -> None:
    assert _curve(-100, POINTS) == 0.0
    assert _curve(0, POINTS) == 0.0


def test_curve_clamps_above_last_point() -> None:
    assert _curve(999, POINTS) == 9.0
    assert _curve(30, POINTS) == 9.0


def test_curve_linear_interpolation() -> None:
    # 第一段中点：0 -> 2.5；第二段中点：5 -> 7
    assert _curve(5, POINTS) == pytest.approx(2.5)
    assert _curve(20, POINTS) == pytest.approx(7.0)


def test_curve_exact_knot_values() -> None:
    for x, y in POINTS:
        assert _curve(x, POINTS) == pytest.approx(y)


def test_curve_empty_points_returns_zero() -> None:
    assert _curve(100, []) == 0.0


def test_curve_handles_zero_width_segment() -> None:
    # 中间出现零宽段 [(5,2.0),(5,9.0)]。由于 value <= x1 的捕获语义，
    # value=5 会先落在前一区间 (0,1.0)→(5,2.0) 的端点，零宽段本身不可达
    # —— 防御分支保证不除零即可；其后区间 (5,9.0)→(10,10.0) 插值不受影响。
    points = [(0, 1.0), (5, 2.0), (5, 9.0), (10, 10.0)]
    assert _curve(5, points) == pytest.approx(2.0)
    assert _curve(7.5, points) == pytest.approx(9.5)
