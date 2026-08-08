"""GitHub 采集器：GraphQL 增量 + REST 兜底 + 候选发现（需求文档 3.1 / 3.2 / 10.1）。

三个能力：
1. discover_candidates —— 按 stars 分段搜索发现候选（规避 Search API 1000 条上限）
2. fetch_repos —— GraphQL 批量拉取完整元数据（一次 25 个仓库）
3. 无 token 时自动降级到匿名 REST（60次/小时，只能拉基础字段）
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Callable, Iterable, Sequence

import httpx

from app.config import get_rules, get_settings
from app.pipeline.classify import BUILD_FILES

log = logging.getLogger(__name__)

GRAPHQL_URL = "https://api.github.com/graphql"
REST_BASE = "https://api.github.com"


class RateLimited(RuntimeError):
    """配额耗尽，调用方应停止本轮采集。"""


class QueryTooHeavy(RuntimeError):
    """GraphQL 查询超出 GitHub 的资源预算，应拆小批量重试。

    GitHub 对单个 GraphQL 查询有资源上限。超限时它**还是返回 HTTP 200**，
    只在 errors 里塑 RESOURCE_LIMITS_EXCEEDED，而 data 里的嵌套字段全是 null。
    如果不单独识别这种情况，会把一库的 0 当成"这些项目真的没活动"写进去。
    """


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# ═══════════════════════════════════════════════════
# GraphQL 查询：一次拿到 3.2 节要求的几乎所有字段
# ═══════════════════════════════════════════════════
# 说明：
# - commit_count_*d 用 5 个不同 since 的 history(totalCount) 别名一次查完，
#   避免为每个时间窗口单独发请求
# - contributors 数量 GraphQL 拿不到，用 mentionableUsers.totalCount 近似，
#   再由 REST /contributors 校准（见 fetch_contributors_count）
REPO_FRAGMENT = """
fragment RepoFields on Repository {
  databaseId
  nameWithOwner
  url
  homepageUrl
  description
  isArchived
  isFork
  isEmpty
  createdAt
  pushedAt
  stargazerCount
  forkCount
  watchers { totalCount }
  issues(states: OPEN) { totalCount }
  primaryLanguage { name }
  licenseInfo { spdxId }
  repositoryTopics(first: 25) { nodes { topic { name } } }
  mentionableUsers { totalCount }
  releases(first: 1, orderBy: {field: CREATED_AT, direction: DESC}) {
    totalCount
    nodes { publishedAt createdAt tagName }
  }
  refs(refPrefix: "refs/tags/", first: 1, orderBy: {field: TAG_COMMIT_DATE, direction: DESC}) {
    nodes { target { ... on Commit { committedDate } ... on Tag { tagger { date } } } }
  }
  defaultBranchRef {
    name
    target {
      ... on Commit {
        committedDate
        c7:   history(since: $since7)   { totalCount }
        c30:  history(since: $since30)  { totalCount }
        c90:  history(since: $since90)  { totalCount }
        c180: history(since: $since180) { totalCount }
        c365: history(since: $since365) { totalCount }
      }
    }
  }
  recentIssues: issues(first: 100, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { createdAt comments { totalCount } }
  }
  recentPRs: pullRequests(first: 100, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { createdAt }
  }
  rootEntries: object(expression: "HEAD:") {
    ... on Tree { entries { name type } }
  }
}
"""


def _build_batch_query(count: int) -> str:
    aliases = "\n".join(
        f'  r{i}: repository(owner: $owner{i}, name: $name{i}) {{ ...RepoFields }}'
        for i in range(count)
    )
    var_defs = " ".join(f"$owner{i}: String!, $name{i}: String!" for i in range(count))
    return f"""
query BatchRepos({var_defs}, $since7: GitTimestamp!, $since30: GitTimestamp!,
                 $since90: GitTimestamp!, $since180: GitTimestamp!, $since365: GitTimestamp!) {{
{aliases}
  rateLimit {{ remaining cost resetAt }}
}}
{REPO_FRAGMENT}
"""


class GitHubCollector:
    def __init__(self, tokens: Sequence[str] | None = None) -> None:
        settings = get_settings()
        rules = get_rules()
        self._tokens = list(tokens if tokens is not None else settings.github_token_list)
        self._token_cycle = itertools.cycle(self._tokens) if self._tokens else None
        self._timeout = float(rules.get("collector.request_timeout_sec", 30))
        self._max_retries = int(rules.get("collector.max_retries", 4))
        self._backoff = float(rules.get("collector.retry_backoff_sec", 2))
        self._reserve = int(rules.get("collector.rate_limit_reserve", 100))
        # Search API 是 30 次/分钟的独立配额，必须按分钟限速而不是小时
        self._search_interval = float(rules.get("collector.search_interval_sec", 2.2))
        self._client: httpx.AsyncClient | None = None
        self.rate_limit_remaining: int | None = None
        self.resource_limit_hits = 0
        self.batch_splits = 0

    @property
    def has_token(self) -> bool:
        return bool(self._tokens)

    def _next_token(self) -> str | None:
        return next(self._token_cycle) if self._token_cycle else None

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, connect=10.0),
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "User-Agent": "gh-curated-collector/1.0",
                },
                follow_redirects=True,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> GitHubCollector:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    # ── 底层请求 ────────────────────────────────────
    async def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict | None = None,
        params: dict | None = None,
        max_retries: int | None = None,
    ) -> httpx.Response:
        client = await self._http()
        last_error: Exception | None = None
        attempts = max_retries if max_retries is not None else self._max_retries

        for attempt in range(attempts):
            headers: dict[str, str] = {}
            token = self._next_token()
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                response = await client.request(
                    method, url, json=json_body, params=params, headers=headers
                )
                remaining = response.headers.get("x-ratelimit-remaining")
                if remaining is not None:
                    self.rate_limit_remaining = int(remaining)

                # 触发二级限流：GitHub 要求按 Retry-After 等待
                if response.status_code in (403, 429):
                    retry_after = response.headers.get("retry-after")
                    if retry_after or "rate limit" in response.text.lower():
                        wait = float(retry_after) if retry_after else self._backoff * (2**attempt)
                        if self.rate_limit_remaining == 0 and not retry_after:
                            reset = response.headers.get("x-ratelimit-reset")
                            if reset:
                                wait = max(
                                    0.0,
                                    int(reset) - datetime.now(timezone.utc).timestamp(),
                                )
                                raise RateLimited(f"rate limit exhausted, resets in {wait:.0f}s")
                        log.warning("github rate limited, sleeping %.1fs", wait)
                        await asyncio.sleep(min(wait, 120))
                        continue

                if response.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"server error {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                return response
            except RateLimited:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(self._backoff * (2**attempt))

        raise RuntimeError(f"github request failed after {attempts} attempts: {last_error}")

    async def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if not self.has_token:
            raise RateLimited("GraphQL requires a GITHUB_TOKEN")
        response = await self._request(
            "POST", GRAPHQL_URL, json_body={"query": query, "variables": variables}
        )
        # 查询太重时 GitHub 会回 502/504，_request 已重试过仍失败则会抛异常；
        # 这里另外处理“200 但资源超限”这种更阴的情况
        if response.status_code in (502, 504):
            raise QueryTooHeavy(f"graphql gateway error {response.status_code}")
        response.raise_for_status()
        payload = response.json()

        rate = (payload.get("data") or {}).get("rateLimit") or {}
        if rate.get("remaining") is not None:
            self.rate_limit_remaining = int(rate["remaining"])
            if self.rate_limit_remaining < self._reserve:
                log.warning("graphql quota low: %s remaining", self.rate_limit_remaining)

        errors = payload.get("errors") or []
        if errors:
            types = {e.get("type") for e in errors if isinstance(e, dict)}
            if "RESOURCE_LIMITS_EXCEEDED" in types:
                self.resource_limit_hits += 1
                raise QueryTooHeavy(
                    f"resource limits exceeded ({len(errors)} field errors)"
                )
            # NOT_FOUND / FORBIDDEN 是单仓库问题（已删除/转移/私有），不影响其他仓库
            benign = {"NOT_FOUND", "FORBIDDEN"}
            unexpected = [e for e in errors if isinstance(e, dict) and e.get("type") not in benign]
            if unexpected:
                # 不能再吞成 debug：静默的 GraphQL 错误会直接变成数据质量事故
                log.warning(
                    "graphql returned %d unexpected errors, first: type=%s msg=%s",
                    len(unexpected),
                    unexpected[0].get("type"),
                    str(unexpected[0].get("message"))[:200],
                )
            if not payload.get("data"):
                raise RuntimeError(f"graphql error with no data: {errors[:2]}")

        return payload.get("data") or {}

    # ── 候选发现 ────────────────────────────────────
    async def _search_page(
        self, query: str, page: int, per_page: int
    ) -> tuple[int, list[dict[str, Any]]]:
        """打一页 Search。返回 (total_count, items)。

        Search API 限速是 30 次/**分钟**（认证后），和 REST 的 5000/小时是两套独立预算。
        这里主动 sleep 把速率压到 ~28 次/分，避免被二级限流拉入黑名单。
        """
        response = await self._request(
            "GET",
            f"{REST_BASE}/search/repositories",
            params={"q": query, "sort": "stars", "order": "desc",
                    "per_page": per_page, "page": page},
        )
        await asyncio.sleep(self._search_interval)
        if response.status_code != 200:
            log.warning("search failed q=%r page=%s: %s", query[:80], page, response.text[:160])
            return 0, []
        payload = response.json()
        return int(payload.get("total_count") or 0), (payload.get("items") or [])

    async def _drain_query(
        self,
        query: str,
        per_page: int,
        total: int,
        seen: set[int],
        stop: Callable[[], bool] | None = None,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """把一个已知不超限的查询剩余页翻完（第 1 页由调用方已探过）。

        只翻到 ceil(total/per_page) 页，不无脑死磕 10 页 —— 一个只有 150 条结果的
        区间没必要浪费 8 次 Search 配额。

        stop 是预算谓词：翻页中途也要检查，否则一个整段能直接超支 1000 条。
        """
        last_page = min(10, -(-total // per_page))
        for page in range(2, last_page + 1):
            if stop is not None and stop():
                return
            _t, items = await self._search_page(query, page, per_page)
            if not items:
                return
            batch = [i for i in items if i.get("id") and i["id"] not in seen]
            for item in batch:
                seen.add(item["id"])
            if batch:
                yield batch
            if len(items) < per_page:
                return

    async def iter_candidates(
        self,
        *,
        min_stars: int | None = None,
        max_repos: int = 30000,
        languages: Sequence[str] | None = None,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """递归自适应分段枚举候选，**边搜边吐**每批结果。

        为什么是生成器而不是返回完整列表：
        枚举 2 万个仓库要几十分钟（Search API 30 次/分钟限速）。全部攒在内存里
        最后一次性写库的后果是：进程一挂前面几十分钟全白跑、运维也看不到进度。
        改成边搜边写后，随时中断都不丢已收集的部分。

        分段算法：
        Search API 每个查询硬上限 1000 条，而 1000~1500 星区间的仓库远超 1000 个。
        所以：先用第 1 页探 total_count，≤上限就翻完；超了就星级对半拆分递归，
        拆到单一星数仍超限时再按 created 年份、进而按月份切。

        关键：入口必须给**有限上界**。上轮跑的版本用 stars:>=1000 开口区间，
        遇到超限时因为 hi is None 直接跳去按年切分，**星级二分根本没生效**，
        每个年份仍超 1000 条（实测 2013 年 1585 条）而静默漏采。
        """
        rules = get_rules()
        min_stars = min_stars or int(rules.get("collector.discovery_min_stars", 1000))
        per_page = int(rules.get("collector.rest_per_page", 100))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=365)).date().isoformat()

        base_parts = [f"pushed:>={cutoff}", "fork:false", "archived:false"]
        if languages:
            base_parts.extend(f"language:{lang}" for lang in languages)
        base = " ".join(base_parts)

        seen: set[int] = set()
        stats = {"queries": 0, "overflow_bands": 0, "unsplittable": 0}

        def budget_reached() -> bool:
            return len(seen) >= max_repos

        def absorb(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            batch = [i for i in items if i.get("id") and i["id"] not in seen]
            for item in batch:
                seen.add(item["id"])
            return batch

        async def probe(query: str) -> tuple[int, list[dict[str, Any]]]:
            """打第 1 页，拿到 total_count 同时不浪费这一页的 100 条结果。"""
            stats["queries"] += 1
            total, items = await self._search_page(query, 1, per_page)
            return total, absorb(items)

        async def by_month(
            star_clause: str, year: int
        ) -> AsyncIterator[list[dict[str, Any]]]:
            """年份仍超限时的最后一道切分。"""
            for month in range(1, 13):
                if len(seen) >= max_repos:
                    return
                last_day = 31 if month in (1, 3, 5, 7, 8, 10, 12) else (
                    30 if month != 2 else 29
                )
                query = (
                    f"stars:{star_clause} "
                    f"created:{year}-{month:02d}-01..{year}-{month:02d}-{last_day} {base}"
                )
                total, batch = await probe(query)
                if batch:
                    yield batch
                if total > 1000:
                    stats["unsplittable"] += 1
                    log.warning(
                        "star %s %s-%02d still has %d (>1000 hard cap), ~%d repos unreachable",
                        star_clause, year, month, total, total - 1000,
                    )
                async for extra in self._drain_query(
                    query, per_page, min(total, 1000), seen, budget_reached
                ):
                    yield extra

        async def by_year(star_clause: str) -> AsyncIterator[list[dict[str, Any]]]:
            """单一星数区间超限时，按创建年份切分。"""
            year_now = datetime.now(timezone.utc).year
            for year in range(2008, year_now + 1):
                if len(seen) >= max_repos:
                    return
                query = f"stars:{star_clause} created:{year}-01-01..{year}-12-31 {base}"
                total, batch = await probe(query)
                if batch:
                    yield batch
                if total > 1000:
                    async for extra in by_month(star_clause, year):
                        yield extra
                else:
                    async for extra in self._drain_query(
                        query, per_page, total, seen, budget_reached
                    ):
                        yield extra

        async def walk(lo: int, hi: int, depth: int = 0) -> AsyncIterator[list[dict[str, Any]]]:
            if len(seen) >= max_repos or lo > hi:
                return

            star_clause = f"{lo}..{hi}"
            query = f"stars:{star_clause} {base}"
            total, batch = await probe(query)
            if batch:
                yield batch

            if total <= 1000:
                async for extra in self._drain_query(
                    query, per_page, total, seen, budget_reached
                ):
                    yield extra
                return

            stats["overflow_bands"] += 1

            if lo >= hi:
                # 单一星数仍超 1000，星级已无法再分 → 换时间维度
                async for extra in by_year(star_clause):
                    yield extra
                return
            if depth >= 32:
                log.warning("band %s hit max depth, ~%d repos missed", star_clause, total - 1000)
                return

            mid = lo + (hi - lo) // 2
            async for extra in walk(mid + 1, hi, depth + 1):   # 先高星，重要项目优先进队
                yield extra
            async for extra in walk(lo, mid, depth + 1):
                yield extra

        # 种子分段：高星区间仓库极少、低星区间密集，先给一个粗分减少无效探测。
        # 上界取 2,000,000（远高于现存最高星仓库），保证区间**有限**从而二分可行。
        MAX_STARS = 2_000_000
        seeds: list[tuple[int, int]] = [
            (50_000, MAX_STARS), (20_000, 49_999), (10_000, 19_999),
            (5_000, 9_999), (3_000, 4_999), (2_000, 2_999),
            (1_500, 1_999), (1_200, 1_499), (1_000, 1_199),
        ]
        seeds = [(max(lo, min_stars), hi) for lo, hi in seeds if hi >= min_stars]

        for lo, hi in seeds:
            if len(seen) >= max_repos:
                break
            async for batch in walk(lo, hi):
                yield batch

        log.info(
            "discovery done: %d unique repos, %d search queries, %d bands overflowed, "
            "%d segments hit the hard cap",
            len(seen), stats["queries"], stats["overflow_bands"], stats["unsplittable"],
        )

    async def discover_candidates(
        self,
        *,
        min_stars: int | None = None,
        max_repos: int = 1000,
        languages: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """iter_candidates 的一次性封装，供测试和小规模调用使用。"""
        out: list[dict[str, Any]] = []
        async for batch in self.iter_candidates(
            min_stars=min_stars, max_repos=max_repos, languages=languages
        ):
            out.extend(batch)
        return out[:max_repos]

    # ── 批量拉取完整元数据 ───────────────────────────
    async def fetch_repos(self, full_names: Sequence[str]) -> list[dict[str, Any]]:
        """GraphQL 批量拉取。无 token 时逐个走 REST 降级。"""
        if not full_names:
            return []
        if not self.has_token:
            return await self._fetch_repos_rest(full_names)

        batch_size = int(get_rules().get("collector.graphql_batch_size", 3))
        results: list[dict[str, Any]] = []
        for start in range(0, len(full_names), batch_size):
            chunk = list(full_names[start : start + batch_size])
            try:
                results.extend(await self._fetch_graphql_chunk(chunk))
            except RateLimited:
                log.warning("fetch_repos stopped at %d/%d: rate limited", start, len(full_names))
                break
        return results

    async def _fetch_graphql_chunk(self, chunk: list[str]) -> list[dict[str, Any]]:
        """拉一批。遇资源超限就对半拆分递归重试。

        为什么要自适应拆分而不是写死一个小 batch：
        查询的资源消耗取决于仓库自身体量（issue/PR/提交历史规模）。
        kubernetes 这种超大仓库可能单个就接近上限，而小仓库 10 个一批也没事。
        写死批量只能取最保守值、白白浪费请求数；自适应拆分才能兼顾吞吐与鲁棒。
        """
        now = datetime.now(timezone.utc)
        variables: dict[str, Any] = {
            "since7": (now - timedelta(days=7)).isoformat(),
            "since30": (now - timedelta(days=30)).isoformat(),
            "since90": (now - timedelta(days=90)).isoformat(),
            "since180": (now - timedelta(days=180)).isoformat(),
            "since365": (now - timedelta(days=365)).isoformat(),
        }
        for i, name in enumerate(chunk):
            owner, _, repo = name.partition("/")
            variables[f"owner{i}"] = owner
            variables[f"name{i}"] = repo

        try:
            data = await self.graphql(_build_batch_query(len(chunk)), variables)
        except QueryTooHeavy as exc:
            if len(chunk) > 1:
                self.batch_splits += 1
                mid = len(chunk) // 2
                log.info(
                    "graphql chunk of %d too heavy (%s), splitting into %d + %d",
                    len(chunk), exc, mid, len(chunk) - mid,
                )
                left = await self._fetch_graphql_chunk(chunk[:mid])
                right = await self._fetch_graphql_chunk(chunk[mid:])
                return left + right
            # 单个仓库都过重（超大仓库）：降级走 REST 拿基础字段，好过完全丢掉它
            log.warning("single repo %s too heavy for graphql, falling back to REST", chunk[0])
            return await self._fetch_repos_rest(chunk)
        except RateLimited:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("graphql chunk failed (%s), falling back to REST: %s", chunk[:2], exc)
            return await self._fetch_repos_rest(chunk)

        out: list[dict[str, Any]] = []
        for i in range(len(chunk)):
            node = data.get(f"r{i}")
            if node:
                out.append(normalize_graphql_repo(node, now=now))
            else:
                log.debug("graphql returned no node for %s", chunk[i])
        return out

    async def _fetch_repos_rest(self, full_names: Sequence[str]) -> list[dict[str, Any]]:
        """匿名/降级路径：REST 只能拿到基础字段，commit 统计留空由评分侧兜底。"""
        results: list[dict[str, Any]] = []
        for name in full_names:
            try:
                response = await self._request("GET", f"{REST_BASE}/repos/{name}")
            except RateLimited:
                log.warning("rest fetch stopped: rate limit exhausted")
                break
            if response.status_code != 200:
                log.debug("rest fetch %s failed: %s", name, response.status_code)
                continue
            results.append(normalize_rest_repo(response.json()))
            if not self.has_token:
                await asyncio.sleep(1.0)
        return results

    # ── 精确 contributors 数 ─────────────────────────
    async def fetch_contributors_count(self, full_name: str) -> int | None:
        """REST /contributors 的分页 Link 头里带最后一页页码，per_page=1 时就是总数。

        这是拿精确 contributors 数唯一不用翻完所有页的办法。
        """
        try:
            response = await self._request(
                "GET",
                f"{REST_BASE}/repos/{full_name}/contributors",
                params={"per_page": 1, "anon": "false"},
            )
        except (RateLimited, RuntimeError) as exc:
            log.debug("contributors fetch failed for %s: %s", full_name, exc)
            return None
        if response.status_code != 200:
            return None

        link = response.headers.get("link") or ""
        if 'rel="last"' in link:
            for part in link.split(","):
                if 'rel="last"' in part:
                    segment = part[part.find("<") + 1 : part.find(">")]
                    for kv in segment.split("?")[-1].split("&"):
                        if kv.startswith("page="):
                            try:
                                return int(kv[5:])
                            except ValueError:
                                return None
        items = response.json()
        return len(items) if isinstance(items, list) else None

    # ── README ──────────────────────────────────────
    async def fetch_readme(self, full_name: str) -> str | None:
        try:
            response = await self._request("GET", f"{REST_BASE}/repos/{full_name}/readme")
        except (RateLimited, RuntimeError) as exc:
            log.debug("readme fetch failed for %s: %s", full_name, exc)
            return None
        if response.status_code != 200:
            return None
        payload = response.json()
        content = payload.get("content")
        if not content:
            return None
        try:
            return base64.b64decode(content).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return None

    # ── 依赖列表（用于 AI 识别 + 能力推断）───────────
    async def fetch_dependencies(self, full_name: str) -> list[str]:
        """从 SBOM 接口拿依赖名。GitHub 会自动解析各语言的锁文件。

        这个接口对部分仓库会稳定返回 500（依赖图未生成/仓库过大），属于常态而非异常。
        依赖只是 AI 识别和能力推断的辅助信号，拿不到就返回空 —— 绝不能因为它
        让整批采集失败。
        """
        try:
            response = await self._request(
                "GET", f"{REST_BASE}/repos/{full_name}/dependency-graph/sbom", max_retries=1
            )
        except (RateLimited, RuntimeError) as exc:
            log.debug("sbom fetch failed for %s: %s", full_name, exc)
            return []
        if response.status_code != 200:
            return []
        packages = ((response.json().get("sbom") or {}).get("packages") or [])
        deps: list[str] = []
        for pkg in packages:
            name = pkg.get("name") or ""
            # 格式形如 "pip:torch" / "npm:react"
            if ":" in name:
                name = name.split(":", 1)[1]
            name = name.strip().lower()
            if name and name not in deps:
                deps.append(name)
        return deps[:200]


# ═══════════════════════════════════════════════════
# 归一化：GraphQL / REST → projects 表字段
# ═══════════════════════════════════════════════════
def _nodes(container: Any, key: str = "nodes") -> list[dict[str, Any]]:
    """安全取 GraphQL 的 node 列表。

    GitHub GraphQL 的 nodes 数组里会出现 null 元素（单条记录不可访问、已删除、
    或部分字段报错时）。直接 for 循环并调 .get() 会抛
        AttributeError: 'NoneType' object has no attribute 'get'
    而且这个崩溃会把整批 25 个仓库的采集一起带掉。
    """
    if not isinstance(container, dict):
        return []
    raw = container.get(key)
    if not isinstance(raw, list):
        return []
    return [node for node in raw if isinstance(node, dict)]


def _count_issue_activity(nodes: list[dict[str, Any]], now: datetime) -> tuple[int, int]:
    """近 90 天创建的 issue 数，以及其中有回复的数量。"""
    cutoff = now - timedelta(days=90)
    created = responded = 0
    for node in nodes:
        dt = _parse_dt(node.get("createdAt"))
        if dt and dt >= cutoff:
            created += 1
            comments = node.get("comments")
            if isinstance(comments, dict) and (comments.get("totalCount") or 0) > 0:
                responded += 1
    return created, responded


def normalize_graphql_repo(node: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    branch_ref = node.get("defaultBranchRef")
    branch_target = (branch_ref or {}).get("target") or {}
    releases = node.get("releases") or {}
    release_nodes = _nodes(releases)
    latest_release = release_nodes[0] if release_nodes else {}

    tag_nodes = _nodes(node.get("refs"))
    latest_tag_at = None
    if tag_nodes:
        target = tag_nodes[0].get("target") or {}
        tagger = target.get("tagger") if isinstance(target, dict) else None
        latest_tag_at = _parse_dt(target.get("committedDate")) or _parse_dt(
            (tagger or {}).get("date")
        )

    root_entries = _nodes(node.get("rootEntries"), "entries")
    root_files = [e["name"] for e in root_entries if e.get("type") == "blob" and e.get("name")]
    md_files = [f for f in root_files if f.lower().endswith((".md", ".mdx", ".rst"))]
    markdown_ratio = len(md_files) / len(root_files) if root_files else None

    issues_created_90d, issues_responded_90d = _count_issue_activity(
        _nodes(node.get("recentIssues")), now
    )
    pr_cutoff = now - timedelta(days=90)
    prs_created_90d = sum(
        1
        for n in _nodes(node.get("recentPRs"))
        if (_parse_dt(n.get("createdAt")) or now) >= pr_cutoff
    )

    topics = [
        t["topic"]["name"]
        for t in _nodes(node.get("repositoryTopics"))
        if isinstance(t.get("topic"), dict) and t["topic"].get("name")
    ]

    return {
        "repo_id": node.get("databaseId"),
        "full_name": node.get("nameWithOwner"),
        "owner_login": (node.get("nameWithOwner") or "").split("/")[0],
        "url": node.get("url"),
        "homepage_url": node.get("homepageUrl"),
        "description": node.get("description"),
        "language": (node.get("primaryLanguage") or {}).get("name"),
        "topics": topics,
        "license_spdx_id": (node.get("licenseInfo") or {}).get("spdxId"),
        "stars": node.get("stargazerCount") or 0,
        "forks": node.get("forkCount") or 0,
        "watchers": (node.get("watchers") or {}).get("totalCount") or 0,
        "open_issues_count": (node.get("issues") or {}).get("totalCount") or 0,
        # mentionableUsers 是上限偏大的近似值，后续由 REST /contributors 校准
        "contributors_count": (node.get("mentionableUsers") or {}).get("totalCount") or 0,
        "created_at": _parse_dt(node.get("createdAt")),
        "pushed_at": _parse_dt(node.get("pushedAt")),
        "archived": bool(node.get("isArchived")),
        "is_fork": bool(node.get("isFork")),
        "is_empty": bool(node.get("isEmpty")),
        "last_commit_at": _parse_dt(branch_target.get("committedDate")),
        "latest_release_at": _parse_dt(latest_release.get("publishedAt"))
        or _parse_dt(latest_release.get("createdAt")),
        "latest_tag_at": latest_tag_at,
        "release_count": releases.get("totalCount") or 0,
        "commit_count_7d": (branch_target.get("c7") or {}).get("totalCount") or 0,
        "commit_count_30d": (branch_target.get("c30") or {}).get("totalCount") or 0,
        "commit_count_90d": (branch_target.get("c90") or {}).get("totalCount") or 0,
        "commit_count_180d": (branch_target.get("c180") or {}).get("totalCount") or 0,
        "commit_count_365d": (branch_target.get("c365") or {}).get("totalCount") or 0,
        "issues_created_90d": issues_created_90d,
        "issues_responded_90d": issues_responded_90d,
        "prs_created_90d": prs_created_90d,
        "root_files": root_files,
        "markdown_ratio": markdown_ratio,
        "source": "graphql",
    }


def normalize_rest_repo(payload: dict[str, Any]) -> dict[str, Any]:
    """REST 降级路径：拿不到 commit 统计和 issue 活跃度，字段留 None 而非 0，
    这样评分侧能区分"确实没有活动"和"没采到数据"。"""
    return {
        "repo_id": payload.get("id"),
        "full_name": payload.get("full_name"),
        "owner_login": (payload.get("owner") or {}).get("login"),
        "url": payload.get("html_url"),
        "homepage_url": payload.get("homepage"),
        "description": payload.get("description"),
        "language": payload.get("language"),
        "topics": payload.get("topics") or [],
        "license_spdx_id": (payload.get("license") or {}).get("spdx_id"),
        "stars": payload.get("stargazers_count") or 0,
        "forks": payload.get("forks_count") or 0,
        "watchers": payload.get("subscribers_count") or payload.get("watchers_count") or 0,
        "open_issues_count": payload.get("open_issues_count") or 0,
        "created_at": _parse_dt(payload.get("created_at")),
        "pushed_at": _parse_dt(payload.get("pushed_at")),
        "archived": bool(payload.get("archived")),
        "is_fork": bool(payload.get("fork")),
        "is_empty": (payload.get("size") or 0) == 0,
        # REST 单仓库接口不提供 commit 历史，用 pushed_at 近似最后提交时间
        "last_commit_at": _parse_dt(payload.get("pushed_at")),
        "source": "rest",
    }
