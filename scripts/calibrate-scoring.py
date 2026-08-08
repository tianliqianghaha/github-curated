#!/usr/bin/env python3
"""评分标定工具。

需求文档 3.3 给出了每层的预期规模（4亿 → 6-10万 → 3-5万 → 0.3-0.6万），
以及 3.4 每个维度的满分，但没有规定分数曲线。曲线是实现时设计的，
必须用真实数据验证：如果 82 分阈值实际只放过 50 个项目，或放过 5 万个，
说明曲线的分布中心偏了，需要调 config/rules.yaml 的阈值或曲线常量。

用法：
    ./scripts/calibrate-scoring.py                # 看当前分布
    ./scripts/calibrate-scoring.py --target 10000 # 反推达到目标池子大小的阈值
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "api"))
os.environ.setdefault("RULES_PATH", str(REPO_ROOT / "config" / "rules.yaml"))


def load_env() -> None:
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()
if not os.getenv("DATABASE_URL"):
    os.environ["DATABASE_URL"] = (
        f"postgresql://{os.getenv('POSTGRES_USER', 'postgres')}:"
        f"{os.getenv('POSTGRES_PASSWORD', 'postgres')}@localhost:5432/"
        f"{os.getenv('POSTGRES_DB', 'gh_curated')}"
    )

from app import db  # noqa: E402
from app.config import get_rules  # noqa: E402

DIMENSIONS = {
    "stars_score": ("Stars 总量", 12),
    "recency_score": ("近期活跃度", 20),
    "growth_score": ("增长势能", 15),
    "doc_score": ("文档质量", 18),
    "collab_score": ("协作规模", 12),
    "version_score": ("版本管理", 5),
    "community_score": ("社区互动", 5),
    "dep_score": ("被依赖数", 13),
}


def bar(ratio: float, width: int = 30) -> str:
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


async def main() -> int:
    parser = argparse.ArgumentParser(description="评分标定：分数分布与阈值反推")
    parser.add_argument("--target", type=int, default=10000, help="目标精品池大小（默认 1 万）")
    args = parser.parse_args()

    rules = get_rules()
    threshold_active = float(rules.get("scoring.threshold_active", 82))
    threshold_watch = float(rules.get("scoring.threshold_watch", 60))

    total = await db.fetchval("SELECT count(*) FROM projects")
    if not total:
        print("数据库里还没有项目。先跑 ./scripts/bootstrap-data.sh")
        return 1

    print("═" * 62)
    print("评分标定报告")
    print("═" * 62)

    # ── 漏斗各层 ──
    funnel = await db.fetchrow(
        """
        SELECT count(*) AS scanned,
               count(*) FILTER (WHERE status = 'rejected') AS rejected,
               count(*) FILTER (WHERE status = 'active')   AS active,
               count(*) FILTER (WHERE status = 'watch')    AS watch,
               count(*) FILTER (WHERE status = 'removed')  AS removed,
               count(*) FILTER (WHERE auto_qualified)      AS auto_qualified,
               count(*) FILTER (WHERE status = 'active' AND NOT auto_qualified) AS by_score
        FROM projects
        """
    )
    print(f"\n【漏斗现状】（文档预期：地板后 6-10万 → 门槛后 3-5万 → 入选 ≤1万）")
    print(f"  已扫描入库          {funnel['scanned']:>8,}")
    print(f"  第1/2层淘汰         {funnel['rejected']:>8,}")
    print(f"  自动通道保送        {funnel['auto_qualified']:>8,}   文档预期 0.5-1万")
    print(f"  积分入选            {funnel['by_score']:>8,}   文档预期 0.3-0.6万")
    print(f"  观察池              {funnel['watch']:>8,}")
    print(f"  已移除              {funnel['removed']:>8,}")
    print(f"  ── 精品池合计       {funnel['active']:>8,}   目标 ≤ {args.target:,}", end="")
    if funnel["active"] > args.target:
        print(f"  ⚠ 超出 {funnel['active'] - args.target:,}")
    else:
        print("  ✓")

    # ── 淘汰原因分布：判断门槛是否有某一条过严 ──
    gates = await db.fetch(
        """
        SELECT reject_reason, count(*) AS cnt FROM projects
        WHERE status = 'rejected' AND reject_reason IS NOT NULL
        GROUP BY 1 ORDER BY cnt DESC LIMIT 12
        """
    )
    if gates:
        print("\n【淘汰原因 Top】")
        for row in gates:
            print(f"  {row['cnt']:>6,}  {row['reject_reason'][:80]}")

    # ── 分数分布 ──
    buckets = await db.fetch(
        """
        SELECT (floor(final_score / 5) * 5)::int AS bucket, count(*) AS cnt
        FROM score_details sd
        WHERE sd.eval_date = (SELECT max(eval_date) FROM score_details)
        GROUP BY 1 ORDER BY 1
        """
    )
    if buckets:
        peak = max(row["cnt"] for row in buckets)
        print("\n【分数分布】（最近一次评估，每 5 分一档）")
        for row in buckets:
            low = row["bucket"]
            marker = ""
            if low <= threshold_active < low + 5:
                marker = f"  ← 入选线 {threshold_active:.0f}"
            elif low <= threshold_watch < low + 5:
                marker = f"  ← 观察线 {threshold_watch:.0f}"
            print(f"  {low:>3}-{low + 4:<3} {bar(row['cnt'] / peak)} {row['cnt']:>6,}{marker}")

    # ── 各维度得分率：找出"所有项目都拿不到分"的维度 ──
    dims = await db.fetchrow(
        f"""
        SELECT {', '.join(f'avg({key}) AS {key}' for key in DIMENSIONS)}
        FROM score_details
        WHERE eval_date = (SELECT max(eval_date) FROM score_details)
        """
    )
    if dims:
        print("\n【各维度平均得分率】")
        for key, (label, maximum) in DIMENSIONS.items():
            value = float(dims[key] or 0)
            ratio = value / maximum if maximum else 0
            flag = ""
            if ratio < 0.15:
                flag = "  ⚠ 几乎拿不到分，检查数据是否缺失或曲线过严"
            elif ratio > 0.85:
                flag = "  ⚠ 几乎满分，这个维度没有区分度"
            print(f"  {label:<10} {bar(ratio)} {value:>5.2f}/{maximum:<3} ({ratio * 100:>4.0f}%){flag}")

    # ── 阈值反推 ──
    print(f"\n【阈值反推】达到目标池子 {args.target:,} 需要的入选线")
    rows = await db.fetch(
        """
        SELECT final_score FROM score_details
        WHERE eval_date = (SELECT max(eval_date) FROM score_details)
        ORDER BY final_score DESC
        """
    )
    scores = [float(r["final_score"] or 0) for r in rows]
    auto_count = funnel["auto_qualified"] or 0
    # 自动通道不受阈值影响，目标里要先扣掉它们
    remaining = max(0, args.target - auto_count)
    if remaining and len(scores) > remaining:
        suggested = scores[remaining - 1]
        print(f"  自动通道已占 {auto_count:,}，积分制还能放 {remaining:,} 个")
        print(f"  → 建议 threshold_active ≈ {suggested:.1f}（当前 {threshold_active:.0f}）")
        if abs(suggested - threshold_active) > 3:
            print(f"  ⚠ 与当前阈值相差 {abs(suggested - threshold_active):.1f} 分，建议调整 config/rules.yaml")
    else:
        print(f"  当前数据量（{len(scores):,} 条评分）还不足以反推阈值，先扩大采集规模")

    for candidate in (70, 75, 78, 80, 82, 85, 88, 90):
        count = sum(1 for s in scores if s >= candidate) + auto_count
        mark = "  ← 当前" if candidate == int(threshold_active) else ""
        print(f"  阈值 {candidate:>3} → 精品池 {count:>7,}{mark}")

    # ── 数据完整性：缺失字段会系统性压低分数 ──
    quality = await db.fetchrow(
        """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE contributors_count = 0) AS no_contributors,
               count(*) FILTER (WHERE commit_count_30d = 0 AND commit_count_365d = 0) AS no_commits,
               count(*) FILTER (WHERE depended_on_by_count = 0) AS no_dependents,
               count(*) FILTER (WHERE star_gain_30d = 0) AS no_growth,
               count(*) FILTER (WHERE readme_length = 0) AS no_readme
        FROM projects WHERE status IN ('active', 'watch')
        """
    )
    if quality and quality["total"]:
        print("\n【数据完整性】缺失字段会系统性压低分数，先补数据再调阈值")
        total_rows = quality["total"]
        for key, label in (
            ("no_contributors", "contributors 为 0"),
            ("no_commits", "commit 统计全为 0"),
            ("no_dependents", "被依赖数为 0"),
            ("no_growth", "30天增长为 0"),
            ("no_readme", "无 README"),
        ):
            count = quality[key] or 0
            ratio = count / total_rows
            flag = "  ⚠ 采集不完整（无 token 或 GraphQL 失败？）" if ratio > 0.5 else ""
            print(f"  {label:<20} {count:>6,} / {total_rows:,} ({ratio * 100:>4.0f}%){flag}")

    print("\n" + "═" * 62)
    await db.close_pool()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
