"""候选发现算法单测：递归分段是否真的能枚举完全。

完全离线：用假的 Search 响应驱动，不发任何网络请求、不消耗配额。
这些用例锁定的是一个曾经真实发生的缺陷 —— 入口用开口区间 stars:>=1000 时，
超限分支因为 hi is None 直接跳去按年份切分，星级二分根本没生效，
导致每个年份仍超 1000 条硬上限而静默漏采。
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from app.collectors.github import GitHubCollector

SEARCH_CAP = 1000  # GitHub Search API 每个查询的硬上限


class FakeGitHub:
    """模拟 GitHub Search：给定一个「星数 → 仓库数」的分布，按查询条件作答。

    忠实复现两个关键行为：
      1. total_count 报告的是真实匹配总数（可以远大于 1000）
      2. 但实际可翻页取到的结果最多 1000 条
    """

    def __init__(self, distribution: dict[int, int]):
        self.distribution = distribution
        self.queries: list[str] = []
        # 给每个 (star, 序号) 造一个稳定的 repo id
        self._ids: dict[tuple[int, int], int] = {}
        next_id = 1
        for star in sorted(distribution):
            for i in range(distribution[star]):
                self._ids[(star, i)] = next_id
                next_id += 1

    def _matching(self, query: str) -> list[tuple[int, int]]:
        match = re.search(r"stars:(\d+)\.\.(\d+)", query)
        if not match:
            raise AssertionError(f"查询缺少有限星级区间，无法二分: {query!r}")
        lo, hi = int(match.group(1)), int(match.group(2))

        keys = [
            (star, i)
            for star in sorted(self.distribution, reverse=True)
            if lo <= star <= hi
            for i in range(self.distribution[star])
        ]

        # created 过滤：把仓库按序号轮转分配到各年份/月份。
        # 必须同时解析区间两端才能区分“整年”和“单月”：
        #   整年 created:2008-01-01..2008-12-31
        #   单月 created:2008-03-01..2008-03-31
        # 只看起始端的月份会把整年查询误当成12月份中的 1 月，把结果集错误地又缩小 12 倍。
        created = re.search(
            r"created:(\d{4})-(\d{2})-\d{2}\.\.(\d{4})-(\d{2})-\d{2}", query
        )
        if created:
            y1, m1, y2, m2 = (int(created.group(i)) for i in (1, 2, 3, 4))
            keys = [k for k in keys if 2008 + (k[1] % 16) == y1]
            if y1 == y2 and m1 == m2:      # 单月查询才再按月筛
                keys = [k for k in keys if 1 + ((k[1] // 16) % 12) == m1]

        return keys

    async def search_page(self, query: str, page: int, per_page: int) -> tuple[int, list[dict[str, Any]]]:
        self.queries.append(query)
        keys = self._matching(query)
        total = len(keys)
        reachable = keys[:SEARCH_CAP]          # 超过 1000 的部分取不到
        start = (page - 1) * per_page
        window = reachable[start : start + per_page]
        items = [
            {"id": self._ids[k], "full_name": f"o{self._ids[k]}/r{self._ids[k]}", "stargazers_count": k[0]}
            for k in window
        ]
        return total, items


async def collect_all(distribution: dict[int, int], max_repos: int = 100_000) -> tuple[list[int], FakeGitHub]:
    fake = FakeGitHub(distribution)
    collector = GitHubCollector(tokens=["fake-token"])
    collector._search_page = fake.search_page          # type: ignore[method-assign]
    collector._search_interval = 0                      # 测试里不要真 sleep

    ids: list[int] = []
    async for batch in collector.iter_candidates(min_stars=1000, max_repos=max_repos):
        ids.extend(item["id"] for item in batch)
    return ids, fake


# ═══════════════════════════════════════════════════
# 核心：能否枚举完全
# ═══════════════════════════════════════════════════


async def test_small_distribution_fully_enumerated() -> None:
    """总量不超上限时应一条不漏。"""
    distribution = {1000: 120, 1500: 80, 5000: 30, 60000: 5}
    ids, _ = await collect_all(distribution)
    assert len(ids) == sum(distribution.values())
    assert len(set(ids)) == len(ids), "不能有重复"


async def test_overflowing_band_is_split_until_complete() -> None:
    """回归：低星段远超 1000 条时，必须靠星级二分拆到每段都取得完整。

    构造 1000~1199 每个星数 60 个仓库 = 12,000 个，单查询上限 1000。
    旧实现（开口区间 + 只按年份切）在这里会大量漏采。
    """
    distribution = {star: 60 for star in range(1000, 1200)}
    total = sum(distribution.values())
    ids, fake = await collect_all(distribution)

    assert len(set(ids)) == total, f"应枚举全部 {total} 个，实际只有 {len(set(ids))} 个"
    # 必须真的发生了拆分（查询数远多于朴素的 total/100 页数）
    assert len(fake.queries) > total / 100


async def test_every_query_uses_finite_star_range() -> None:
    """所有查询都必须带有限星级区间 —— 开口区间会让二分失效。

    FakeGitHub._matching 在遇到没有 `stars:lo..hi` 的查询时直接断言失败，
    所以这个用例只要跑通，就说明入口没有再用 stars:>=N 这种开口写法。
    """
    distribution = {star: 30 for star in range(1000, 1100)}
    _ids, fake = await collect_all(distribution)
    assert fake.queries
    for query in fake.queries:
        assert re.search(r"stars:\d+\.\.\d+", query), f"发现开口区间查询: {query}"


async def test_single_star_overflow_falls_back_to_date_split() -> None:
    """单一星数就超 1000 条时，星级已无法再分，必须换时间维度继续切。"""
    distribution = {1000: 3000}
    ids, fake = await collect_all(distribution)

    assert any("created:" in q for q in fake.queries), "应触发按创建时间切分"
    # 分布按 16 个年份轮转，每年约 187 个，都在上限内 → 应能全取到
    assert len(set(ids)) == 3000


async def test_extreme_single_star_overflow_uses_month_split() -> None:
    """连年份都超 1000 时还要能降到月份粒度。"""
    distribution = {1000: 40000}   # 每年约 2500，超过上限 → 必须按月再切
    ids, fake = await collect_all(distribution)

    assert any(re.search(r"created:\d{4}-\d{2}-", q) for q in fake.queries), "应触发按月切分"
    # 每月约 208 个，都在上限内
    assert len(set(ids)) == 40000


# ═══════════════════════════════════════════════════
# 效率与约束
# ═══════════════════════════════════════════════════


async def test_high_stars_processed_first() -> None:
    """按 stars 降序处理，保证重要项目先进队列（配额中断时先拿到的是好项目）。"""
    distribution = {1000: 50, 50000: 5}
    ids, fake = await collect_all(distribution)
    # 种子分段从 (50000, MAX) 开始，所以高星仓库的 id 应出现在前面
    high_star_ids = {i for (star, _), i in fake._ids.items() if star == 50000}
    assert set(ids[:5]) == high_star_ids


async def test_respects_max_repos_budget() -> None:
    """max_repos 是硬预算，不能失控超支。

    按批产出（每批最多 100 条），所以最后一批会至多越界一个 per_page。
    关键是越界量有界，而不是把剩下几千个都拉完。
    """
    distribution = {star: 60 for star in range(1000, 1200)}
    ids, _ = await collect_all(distribution, max_repos=500)
    assert 500 <= len(ids) <= 500 + 200, f"超支过多: {len(ids)}"


async def test_no_duplicate_across_split_boundaries() -> None:
    """拆分出的子区间互不重叠，同一仓库不能被重复入队。"""
    distribution = {star: 40 for star in range(1000, 1150)}
    ids, _ = await collect_all(distribution)
    assert len(ids) == len(set(ids))


async def test_does_not_drain_ten_pages_for_small_bands() -> None:
    """小区间只翻实际需要的页数，不无脑打满 10 页浪费 Search 配额。"""
    distribution = {5000: 150}   # 150 条 → 只需 2 页
    _ids, fake = await collect_all(distribution)
    pages_for_5000 = [q for q in fake.queries if "5000" in q or "..9999" in q]
    # 种子分段会探测多个区间，但命中 5000 的那段不该翻到第 3 页以上
    assert len(pages_for_5000) <= 6, f"翻页过多: {len(pages_for_5000)}"


async def test_empty_result_terminates_quickly() -> None:
    """完全没有匹配时应尽快收敛，不做无意义的深度递归。"""
    ids, fake = await collect_all({})
    assert ids == []
    # 9 个种子分段各探一次即可判定为空
    assert len(fake.queries) <= 12
