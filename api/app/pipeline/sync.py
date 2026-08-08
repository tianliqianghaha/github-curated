"""数据同步与更新流水线（需求文档第十章）。

    10.1 每日 02:00 UTC —— 增量拉取、重评分、状态流转、同步 Meili、刷 Redis
    10.2 每周日 04:00   —— 依赖数据、发现新候选、LLM 能力标注、全量重建索引、导出
    10.3 每月 1 日      —— 全量重评、AI 重扫描、观察池重评、能力标签重标注
    10.4 实时事件       —— 归档/废弃/暴跌触发立即重评
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from app import cache, db, search
from app.collectors.github import GitHubCollector, normalize_rest_repo
from app.config import get_rules, get_settings
from app.llm.embeddings import to_pgvector
from app.pipeline import capabilities as caps
from app.pipeline.classify import analyze_readme, detect_ai, detect_repo_kind
from app.pipeline.funnel import funnel_summary, run_funnel, transition_status

log = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════
# 任务运行记录（调度可观测性）
# ═══════════════════════════════════════════════════
async def start_job(job_name: str) -> int:
    return await db.fetchval(
        "INSERT INTO job_runs (job_name, status) VALUES ($1, 'running') RETURNING id", job_name
    )


async def finish_job(
    job_id: int, status: str, stats: Mapping[str, Any] | None = None, error: str | None = None
) -> None:
    await db.execute(
        "UPDATE job_runs SET status = $2, finished_at = now(), stats = $3, error = $4 WHERE id = $1",
        job_id,
        status,
        dict(stats or {}),
        error[:2000] if error else None,
    )


async def load_blacklist() -> set[int]:
    rows = await db.fetch("SELECT repo_id FROM blacklist")
    return {row["repo_id"] for row in rows}


async def load_whitelist() -> dict[int, set[str]]:
    rows = await db.fetch("SELECT repo_id, exempt_rules FROM whitelist")
    return {row["repo_id"]: set(row["exempt_rules"] or []) for row in rows}


# ═══════════════════════════════════════════════════
# 采集 → projects 表
# ═══════════════════════════════════════════════════
PROJECT_UPSERT = """
INSERT INTO projects (
    repo_id, full_name, url, homepage_url, description, language, topics,
    license_spdx_id, stars, forks, watchers, open_issues_count, contributors_count,
    created_at, pushed_at, archived, is_fork, last_commit_at, latest_release_at,
    latest_tag_at, release_count, commit_count_7d, commit_count_30d, commit_count_90d,
    commit_count_180d, commit_count_365d, readme_length, readme_has_usage,
    readme_has_code_examples, readme_has_api_or_config, has_deprecation_note,
    issues_created_90d, issues_responded_90d, prs_created_90d,
    repo_kind, repo_kind_confidence, is_ai_related, ai_category, ai_confidence,
    readme_text, dependencies, owner_login, last_synced_at
) VALUES (
    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,
    $21,$22,$23,$24,$25,$26,$27,$28,$29,$30,$31,$32,$33,$34,$35,$36,$37,$38,$39,
    $40,$41,$42, now()
)
ON CONFLICT (repo_id) DO UPDATE SET
    full_name = EXCLUDED.full_name,
    url = EXCLUDED.url,
    homepage_url = EXCLUDED.homepage_url,
    description = EXCLUDED.description,
    language = EXCLUDED.language,
    topics = EXCLUDED.topics,
    license_spdx_id = EXCLUDED.license_spdx_id,
    stars = EXCLUDED.stars,
    forks = EXCLUDED.forks,
    watchers = EXCLUDED.watchers,
    open_issues_count = EXCLUDED.open_issues_count,
    contributors_count = EXCLUDED.contributors_count,
    pushed_at = EXCLUDED.pushed_at,
    archived = EXCLUDED.archived,
    is_fork = EXCLUDED.is_fork,
    last_commit_at = COALESCE(EXCLUDED.last_commit_at, projects.last_commit_at),
    latest_release_at = COALESCE(EXCLUDED.latest_release_at, projects.latest_release_at),
    latest_tag_at = COALESCE(EXCLUDED.latest_tag_at, projects.latest_tag_at),
    release_count = EXCLUDED.release_count,
    commit_count_7d = EXCLUDED.commit_count_7d,
    commit_count_30d = EXCLUDED.commit_count_30d,
    commit_count_90d = EXCLUDED.commit_count_90d,
    commit_count_180d = EXCLUDED.commit_count_180d,
    commit_count_365d = EXCLUDED.commit_count_365d,
    readme_length = EXCLUDED.readme_length,
    readme_has_usage = EXCLUDED.readme_has_usage,
    readme_has_code_examples = EXCLUDED.readme_has_code_examples,
    readme_has_api_or_config = EXCLUDED.readme_has_api_or_config,
    has_deprecation_note = EXCLUDED.has_deprecation_note,
    issues_created_90d = EXCLUDED.issues_created_90d,
    issues_responded_90d = EXCLUDED.issues_responded_90d,
    prs_created_90d = EXCLUDED.prs_created_90d,
    repo_kind = EXCLUDED.repo_kind,
    repo_kind_confidence = EXCLUDED.repo_kind_confidence,
    is_ai_related = EXCLUDED.is_ai_related,
    ai_category = EXCLUDED.ai_category,
    ai_confidence = EXCLUDED.ai_confidence,
    readme_text = COALESCE(EXCLUDED.readme_text, projects.readme_text),
    dependencies = CASE WHEN cardinality(EXCLUDED.dependencies) > 0
                        THEN EXCLUDED.dependencies ELSE projects.dependencies END,
    owner_login = EXCLUDED.owner_login,
    last_synced_at = now()
"""


def enrich(raw: Mapping[str, Any], readme: str | None, dependencies: Sequence[str]) -> dict[str, Any]:
    """第零层：类型/AI 标记 + README 质量分析。只标记不过滤。"""
    record = dict(raw)
    record["readme_text"] = readme
    record["dependencies"] = list(dependencies or [])
    record.update(analyze_readme(readme))

    kind, kind_confidence = detect_repo_kind(
        full_name=str(record.get("full_name") or ""),
        description=record.get("description"),
        topics=record.get("topics") or [],
        root_files=record.get("root_files"),
        language=record.get("language"),
        markdown_ratio=record.get("markdown_ratio"),
    )
    record["repo_kind"] = kind
    record["repo_kind_confidence"] = kind_confidence

    is_ai, ai_category, ai_confidence, _ = detect_ai(
        full_name=str(record.get("full_name") or ""),
        description=record.get("description"),
        topics=record.get("topics") or [],
        dependencies=record["dependencies"],
        readme_excerpt=readme,
    )
    record["is_ai_related"] = is_ai
    record["ai_category"] = ai_category
    record["ai_confidence"] = ai_confidence
    return record


async def upsert_project(record: Mapping[str, Any]) -> None:
    await db.execute(
        PROJECT_UPSERT,
        record["repo_id"], record.get("full_name"), record.get("url"),
        record.get("homepage_url"), record.get("description"), record.get("language"),
        record.get("topics") or [], record.get("license_spdx_id"),
        record.get("stars") or 0, record.get("forks") or 0, record.get("watchers") or 0,
        record.get("open_issues_count") or 0, record.get("contributors_count") or 0,
        record.get("created_at"), record.get("pushed_at"),
        bool(record.get("archived")), bool(record.get("is_fork")),
        record.get("last_commit_at"), record.get("latest_release_at"),
        record.get("latest_tag_at"), record.get("release_count") or 0,
        record.get("commit_count_7d") or 0, record.get("commit_count_30d") or 0,
        record.get("commit_count_90d") or 0, record.get("commit_count_180d") or 0,
        record.get("commit_count_365d") or 0,
        record.get("readme_length") or 0, bool(record.get("readme_has_usage")),
        bool(record.get("readme_has_code_examples")), bool(record.get("readme_has_api_or_config")),
        bool(record.get("has_deprecation_note")),
        record.get("issues_created_90d") or 0, record.get("issues_responded_90d") or 0,
        record.get("prs_created_90d") or 0,
        record.get("repo_kind") or "software", record.get("repo_kind_confidence") or 0,
        bool(record.get("is_ai_related")), record.get("ai_category"),
        record.get("ai_confidence") or 0,
        record.get("readme_text"), record.get("dependencies") or [],
        record.get("owner_login"),
    )


async def collect_repos(
    full_names: Sequence[str], *, with_readme: bool = True, with_dependencies: bool = True
) -> dict[str, Any]:
    """采集指定仓库并入库。"""
    stats: dict[str, Any] = {
        "requested": len(full_names), "fetched": 0, "upserted": 0,
        "readme_ok": 0, "deps_ok": 0, "contributors_calibrated": 0, "failed": 0,
    }
    if not full_names:
        return stats

    failures: list[str] = []
    async with GitHubCollector() as collector:
        stats["has_token"] = collector.has_token
        raw_records = await collector.fetch_repos(full_names)
        stats["fetched"] = len(raw_records)

        for raw in raw_records:
            if not raw.get("repo_id"):
                continue
            record = dict(raw)
            full_name = record.get("full_name")

            # 单个仓库处理失败不能拘累整批 —— 采集是批量作业，
            # 一个脏数据或一次网络抽动丢掉几百个已拉到的仓库是不可接受的
            try:
                readme = await collector.fetch_readme(full_name) if (with_readme and full_name) else None
                if readme:
                    stats["readme_ok"] += 1

                dependencies: list[str] = []
                if with_dependencies and full_name:
                    dependencies = await collector.fetch_dependencies(full_name)
                    if dependencies:
                        stats["deps_ok"] += 1

                # GraphQL 的 mentionableUsers 是偏大的近似值，用 REST 精确数校准
                if full_name and collector.has_token:
                    precise = await collector.fetch_contributors_count(full_name)
                    if precise is not None:
                        record["contributors_count"] = precise
                        stats["contributors_calibrated"] += 1

                await upsert_project(enrich(record, readme, dependencies))
                stats["upserted"] += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("collect failed for %s: %s", full_name, exc)
                stats["failed"] += 1
                failures.append(str(full_name))

        stats["rate_limit_remaining"] = collector.rate_limit_remaining

    if failures:
        stats["failed_repos"] = failures[:20]
    return stats


# ═══════════════════════════════════════════════════
# 候选发现 → 待采集队列
# ═══════════════════════════════════════════════════
async def _enqueue_candidate(
    record: Mapping[str, Any], *, now: datetime, floor_days: int, min_stars_floor: int
) -> str:
    """写入一个候选。返回 'queued' / 'floor_rejected'。

    Search 响应自带 stars/pushed_at/fork/archived，足够跑完第一层地板，
    所以明显不达标的在这里就直接定案，不占后续的 GraphQL/REST 配额。
    """
    repo_id = record["repo_id"]
    stars = record.get("stars") or 0
    pushed = record.get("pushed_at")
    stale = pushed is None or (now - pushed).days > floor_days

    if stars < min_stars_floor or record.get("is_fork") or record.get("archived") or stale:
        await db.execute(
            """
            INSERT INTO projects (repo_id, full_name, url, description, language,
                                  topics, license_spdx_id, stars, forks, archived,
                                  is_fork, created_at, pushed_at, status, reject_reason)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'rejected',$14)
            ON CONFLICT (repo_id) DO NOTHING
            """,
            repo_id, record.get("full_name"), record.get("url"),
            record.get("description"), record.get("language"),
            record.get("topics") or [], record.get("license_spdx_id"),
            stars, record.get("forks") or 0, bool(record.get("archived")),
            bool(record.get("is_fork")), record.get("created_at"), pushed,
            "发现阶段预筛：未过第一层地板",
        )
        return "floor_rejected"

    await db.execute(
        """
        INSERT INTO projects (repo_id, full_name, url, homepage_url, description,
                              language, topics, license_spdx_id, stars, forks,
                              watchers, open_issues_count, created_at, pushed_at,
                              archived, is_fork, last_commit_at, owner_login, status)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,'pending')
        ON CONFLICT (repo_id) DO NOTHING
        """,
        repo_id, record.get("full_name"), record.get("url"),
        record.get("homepage_url"), record.get("description"),
        record.get("language"), record.get("topics") or [],
        record.get("license_spdx_id"), stars, record.get("forks") or 0,
        record.get("watchers") or 0, record.get("open_issues_count") or 0,
        record.get("created_at"), pushed, bool(record.get("archived")),
        bool(record.get("is_fork")), record.get("last_commit_at"),
        record.get("owner_login"),
    )
    return "queued"


async def discover_and_enqueue(
    *, max_repos: int = 30000, min_stars: int | None = None
) -> dict[str, Any]:
    """递归分段发现候选，**边搜边写**进待采集队列（status='pending'）。

    为什么发现和采集要拆开：
    发现只用 Search API（30 次/分钟的独立配额），一轮就能枚举几万条；
    而采集每个仓库要 3 次 REST + ~2.3 个 GraphQL 点，2 万个就是 6 万次 REST，
    必须摊到多天。写进库当队列后，采集可以断点继续 —— 进程重启不丢进度。

    为什么要边搜边写（而不是搜完再写）：
    枚举 2 万个仓库要几十分钟。上一版全攒内存最后一次性写库，后果是
    进程一挂前面几十分钟全白跑，而且运维完全看不到进度。
    """
    job_id = await start_job("discover")
    stats: dict[str, Any] = {
        "discovered": 0, "queued": 0, "already_known": 0, "floor_rejected": 0, "batches": 0,
    }
    try:
        known = {r["repo_id"] for r in await db.fetch("SELECT repo_id FROM projects")}
        now = datetime.now(timezone.utc)
        floor_days = int(get_rules().get("floor.max_inactive_days") or 365)
        min_stars_floor = int(get_rules().get("floor.min_stars") or 0)

        async with GitHubCollector() as collector:
            if not collector.has_token:
                raise RuntimeError("discovery 需要 GITHUB_TOKEN（Search API 匿名配额太低）")

            async for batch in collector.iter_candidates(
                max_repos=max_repos, min_stars=min_stars
            ):
                stats["batches"] += 1
                for item in batch:
                    record = normalize_rest_repo(item)
                    repo_id = record.get("repo_id")
                    if not repo_id:
                        continue
                    stats["discovered"] += 1
                    if repo_id in known:
                        stats["already_known"] += 1
                        continue
                    known.add(repo_id)
                    outcome = await _enqueue_candidate(
                        record, now=now, floor_days=floor_days, min_stars_floor=min_stars_floor
                    )
                    stats["queued" if outcome == "queued" else "floor_rejected"] += 1

                # 每 20 批汇报一次，让长任务的进度在日志里可见
                if stats["batches"] % 20 == 0:
                    log.info(
                        "discovery progress: 发现 %d / 入队 %d / 预筛汰汰 %d / 已知 %d",
                        stats["discovered"], stats["queued"],
                        stats["floor_rejected"], stats["already_known"],
                    )

            stats["search_quota_left"] = collector.rate_limit_remaining

        stats["queue_depth"] = await db.fetchval(
            "SELECT count(*) FROM projects WHERE status = 'pending' AND last_synced_at IS NULL"
        )
        await finish_job(job_id, "success", stats)
        return stats
    except Exception as exc:  # noqa: BLE001
        log.exception("discover_and_enqueue failed")
        # 已入队的部分不会丢，把进度写进 job_runs 方便运维判断该不该重跑
        await finish_job(job_id, "failed", stats, str(exc))
        raise


async def backfill_pending(*, batch: int | None = None) -> dict[str, Any]:
    """从待采集队列取一批，做完整采集 + 评估 + 能力画像。高频调用、自限速。

    这是建池的主力任务。每次只处理一小批，由调度器高频触发，好处：
      ① 单次运行短，进程重启/重部不会丢进度
      ② 配额消耗均摄到全天，不会瞬时打满而影响用户请求和日常同步
      ③ 任何一次失败只影响这一批，下一轮自动重试
    按 stars 降序处理，保证重要项目先进池。
    """
    rules = get_rules()
    batch = batch or int(rules.get("collector.backfill_batch", 60))
    reserve = int(rules.get("collector.rate_limit_reserve", 100))

    rows = await db.fetch(
        """
        SELECT full_name FROM projects
        WHERE status = 'pending' AND last_synced_at IS NULL
        ORDER BY stars DESC
        LIMIT $1
        """,
        batch,
    )
    if not rows:
        return {"queue_depth": 0, "processed": 0, "note": "队列已空"}

    job_id = await start_job("backfill")
    stats: dict[str, Any] = {"batch": len(rows)}
    try:
        names = [r["full_name"] for r in rows]
        stats["collect"] = await collect_repos(names)

        remaining = stats["collect"].get("rate_limit_remaining")
        if remaining is not None and remaining < reserve:
            stats["paused"] = f"配额仅剩 {remaining}，本轮提前收工"

        repo_ids = [
            r["repo_id"]
            for r in await db.fetch(
                "SELECT repo_id FROM projects WHERE full_name = ANY($1)", names
            )
        ]
        if repo_ids:
            stats["evaluate"] = await evaluate_projects(repo_ids)
            # 只给过了筛选的项目花 LLM 钱，被淘汰的不做能力画像
            active_ids = [
                r["repo_id"]
                for r in await db.fetch(
                    "SELECT repo_id FROM projects WHERE repo_id = ANY($1) AND status IN ('active','watch')",
                    repo_ids,
                )
            ]
            if active_ids:
                stats["capabilities"] = await generate_capabilities(
                    active_ids, only_changed=False, use_llm=True
                )
                stats["search"] = await sync_search(repo_ids=active_ids)

        stats["queue_depth"] = await db.fetchval(
            "SELECT count(*) FROM projects WHERE status = 'pending' AND last_synced_at IS NULL"
        )
        await finish_job(job_id, "success", stats)
        return stats
    except Exception as exc:  # noqa: BLE001
        log.exception("backfill_pending failed")
        await finish_job(job_id, "failed", stats, str(exc))
        raise


# ═══════════════════════════════════════════════════
# 增长指标：由 growth_snapshots 差分计算
# ═══════════════════════════════════════════════════
async def snapshot_growth(target_date: date | None = None) -> int:
    """记录当日快照，并据历史快照回填 star_gain_7d/30d/90d 等增长字段。

    GitHub API 不提供历史 star 数，唯一可靠的增长口径就是自己每天存一份快照做差分。
    首次运行没有历史数据，增长字段会是 0 —— 这是事实而非 bug，
    评分侧的增长维度会因此偏低，需要连续跑满 30 天才有完整口径。

    注意日期运算用 `$1::date - 7` 而不是 `$1 - INTERVAL '7 days'`：
    后者的结果是 timestamp，无法与 date 列相等比较，而且会让 asyncpg 把 $1
    推断成 interval 类型，直接报 "operator does not exist: date = interval"。
    """
    target_date = target_date or datetime.now(timezone.utc).date()

    await db.execute(
        """
        INSERT INTO growth_snapshots (repo_id, snap_date, stars, forks,
                                      star_gain_7d, star_gain_30d, fork_gain_30d,
                                      commit_count_30d, star_net_change_90d)
        SELECT repo_id, $1, stars, forks, star_gain_7d, star_gain_30d,
               fork_gain_30d, commit_count_30d, star_net_change_90d
        FROM projects
        WHERE status <> 'removed'
        ON CONFLICT (repo_id, snap_date) DO UPDATE
            SET stars = EXCLUDED.stars, forks = EXCLUDED.forks
        """,
        target_date,
    )

    updated = await db.execute(
        """
        WITH deltas AS (
            SELECT p.repo_id,
                   p.stars - s7.stars   AS gain_7d,
                   p.stars - s30.stars  AS gain_30d,
                   p.stars - s90.stars  AS gain_90d,
                   p.forks - s30.forks  AS fork_gain_30d,
                   p.stars - s90.stars  AS net_90d
            FROM projects p
            LEFT JOIN growth_snapshots s7
                   ON s7.repo_id = p.repo_id AND s7.snap_date = $1::date - 7
            LEFT JOIN growth_snapshots s30
                   ON s30.repo_id = p.repo_id AND s30.snap_date = $1::date - 30
            LEFT JOIN growth_snapshots s90
                   ON s90.repo_id = p.repo_id AND s90.snap_date = $1::date - 90
            WHERE s7.repo_id IS NOT NULL OR s30.repo_id IS NOT NULL OR s90.repo_id IS NOT NULL
        )
        UPDATE projects p SET
            star_gain_7d        = COALESCE(d.gain_7d, p.star_gain_7d),
            star_gain_30d       = COALESCE(d.gain_30d, p.star_gain_30d),
            star_gain_90d       = COALESCE(d.gain_90d, p.star_gain_90d),
            fork_gain_30d       = COALESCE(d.fork_gain_30d, p.fork_gain_30d),
            star_net_change_90d = COALESCE(d.net_90d, p.star_net_change_90d)
        FROM deltas d
        WHERE d.repo_id = p.repo_id
        """,
        target_date,
    )
    return int(updated.split()[-1]) if updated.startswith("UPDATE") else 0


# ═══════════════════════════════════════════════════
# 评估：跑漏斗 + 写评分明细 + 状态流转
# ═══════════════════════════════════════════════════
EVAL_FIELDS = """
    repo_id, full_name, stars, forks, contributors_count, license_spdx_id,
    readme_length, readme_has_usage, readme_has_code_examples,
    readme_has_api_or_config, has_deprecation_note, last_commit_at, pushed_at,
    latest_release_at, latest_tag_at, release_count, commit_count_7d,
    commit_count_30d, commit_count_90d, commit_count_180d, commit_count_365d,
    star_gain_7d, star_gain_30d, fork_gain_30d, star_net_change_90d,
    depended_on_by_count, issues_created_90d, issues_responded_90d,
    prs_created_90d, is_fork, archived, language, status, watch_fail_count,
    repo_kind, first_qualified_at
"""


async def evaluate_projects(
    repo_ids: Sequence[int] | None = None, *, only_status: Sequence[str] | None = None
) -> dict[str, Any]:
    """对指定项目（或全库）跑漏斗、写 score_details、执行状态流转。"""
    blacklist = await load_blacklist()
    whitelist = await load_whitelist()
    now = datetime.now(timezone.utc)
    eval_date = now.date()

    conditions: list[str] = []
    params: list[Any] = []
    if repo_ids:
        params.append(list(repo_ids))
        conditions.append(f"repo_id = ANY(${len(params)})")
    if only_status:
        params.append(list(only_status))
        conditions.append(f"status = ANY(${len(params)})")
    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    rows = await db.fetch(f"SELECT {EVAL_FIELDS} FROM projects {where_sql}", *params)

    decisions = []
    transitions: dict[str, int] = {}
    for row in rows:
        project = dict(row)
        decision = run_funnel(project, blacklist=blacklist, whitelist=whitelist, now=now)
        decisions.append(decision)

        new_status, fail_count, note = transition_status(
            project.get("status") or "pending", project.get("watch_fail_count") or 0, decision
        )
        old_status = project.get("status")

        result = decision.score
        if result is not None:
            await db.execute(
                """
                INSERT INTO score_details (
                    repo_id, eval_date, stars_score, recency_score, growth_score,
                    doc_score, collab_score, version_score, community_score, dep_score,
                    positive_total, penalty_total, penalty_detail, penalty_exempted,
                    exemption_reason, final_score, pass_auto_channel, auto_channel_type
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18)
                ON CONFLICT (repo_id, eval_date) DO UPDATE SET
                    stars_score = EXCLUDED.stars_score, recency_score = EXCLUDED.recency_score,
                    growth_score = EXCLUDED.growth_score, doc_score = EXCLUDED.doc_score,
                    collab_score = EXCLUDED.collab_score, version_score = EXCLUDED.version_score,
                    community_score = EXCLUDED.community_score, dep_score = EXCLUDED.dep_score,
                    positive_total = EXCLUDED.positive_total, penalty_total = EXCLUDED.penalty_total,
                    penalty_detail = EXCLUDED.penalty_detail,
                    penalty_exempted = EXCLUDED.penalty_exempted,
                    exemption_reason = EXCLUDED.exemption_reason,
                    final_score = EXCLUDED.final_score,
                    pass_auto_channel = EXCLUDED.pass_auto_channel,
                    auto_channel_type = EXCLUDED.auto_channel_type
                """,
                decision.repo_id, eval_date,
                result.stars_score, result.recency_score, result.growth_score,
                result.doc_score, result.collab_score, result.version_score,
                result.community_score, result.dep_score,
                result.positive_total, result.penalty_total,
                result.penalty_detail,
                result.penalty_exempted, result.exemption_reason,
                result.final_score, result.pass_auto_channel, result.auto_channel_type,
            )

        await db.execute(
            """
            UPDATE projects SET
                total_score = $2,
                risk_flags = $3,
                auto_qualified = $4,
                auto_channel_type = $5,
                status = $6::varchar,
                watch_fail_count = $7,
                reject_reason = $8,
                last_evaluated_at = now(),
                first_qualified_at = CASE
                    WHEN $6::varchar = 'active' AND first_qualified_at IS NULL THEN now()
                    ELSE first_qualified_at END
            WHERE repo_id = $1
            """,
            decision.repo_id,
            result.final_score if result else 0.0,
            result.risk_flags if result else [],
            bool(result.pass_auto_channel) if result else False,
            result.auto_channel_type if result else None,
            new_status,
            fail_count,
            None if new_status == "active" else decision.reason,
        )

        if note:
            transitions[f"{old_status}->{new_status}"] = transitions.get(f"{old_status}->{new_status}", 0) + 1
            await db.log_change(
                decision.repo_id, "status_change",
                {"status": old_status}, {"status": new_status, "score": result.final_score if result else 0},
                note,
            )

    summary = funnel_summary(decisions)
    summary["transitions"] = transitions
    return summary


# ═══════════════════════════════════════════════════
# 能力画像批量生成
# ═══════════════════════════════════════════════════
CAP_SOURCE_FIELDS = """
    p.repo_id, p.full_name, p.description, p.topics, p.dependencies, p.repo_kind,
    p.language, p.is_ai_related, p.ai_category, p.contributors_count, p.readme_text
"""


async def generate_capabilities(
    repo_ids: Sequence[int] | None = None,
    *,
    only_missing: bool = False,
    only_changed: bool = True,
    use_llm: bool = True,
    batch_size: int = 20,
    limit: int | None = None,
) -> dict[str, Any]:
    """批量生成能力画像 + Embedding。

    only_changed：内容指纹未变则跳过 LLM（11.2"能力标注增量，只标注新增/变更项目"）。
    已人工审核（reviewed=true）的项目永不被自动覆盖（4.3 第三层人工校准）。
    """
    conditions = ["p.status IN ('active', 'watch')"]
    params: list[Any] = []
    if repo_ids:
        params.append(list(repo_ids))
        conditions.append(f"p.repo_id = ANY(${len(params)})")
    if only_missing:
        conditions.append("c.repo_id IS NULL")

    limit_sql = ""
    if limit:
        params.append(limit)
        limit_sql = f"LIMIT ${len(params)}"

    rows = await db.fetch(
        f"""
        SELECT {CAP_SOURCE_FIELDS}, c.source_fingerprint, c.reviewed
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        WHERE {' AND '.join(conditions)}
        ORDER BY p.total_score DESC
        {limit_sql}
        """,
        *params,
    )

    stats: dict[str, Any] = {
        "candidates": len(rows), "processed": 0, "skipped_unchanged": 0,
        "skipped_reviewed": 0, "llm_used": 0, "embedding_mode": None,
    }

    pending: list[dict[str, Any]] = []
    for row in rows:
        project = dict(row)
        if project.get("reviewed"):
            stats["skipped_reviewed"] += 1
            continue
        fingerprint = caps.source_fingerprint(project)
        if only_changed and project.get("source_fingerprint") == fingerprint:
            stats["skipped_unchanged"] += 1
            continue
        project["_fingerprint"] = fingerprint
        pending.append(project)

    for start in range(0, len(pending), batch_size):
        chunk = pending[start : start + batch_size]
        profiles = await caps.build_profiles(chunk, use_llm=use_llm, with_embedding=True)
        for project, profile in zip(chunk, profiles):
            if profile.generated_by in ("llm", "hybrid"):
                stats["llm_used"] += 1
            stats["embedding_mode"] = profile.embedding_mode
            await db.execute(
                """
                INSERT INTO project_capabilities (
                    repo_id, capability_tags, use_cases, tech_stack_tags,
                    capability_summary, team_fit, setup_complexity, ops_burden,
                    embedding, generated_by, generated_at, confidence, source_fingerprint
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::vector,$10, now(), $11, $12)
                ON CONFLICT (repo_id) DO UPDATE SET
                    capability_tags = EXCLUDED.capability_tags,
                    use_cases = EXCLUDED.use_cases,
                    tech_stack_tags = EXCLUDED.tech_stack_tags,
                    capability_summary = EXCLUDED.capability_summary,
                    team_fit = EXCLUDED.team_fit,
                    setup_complexity = EXCLUDED.setup_complexity,
                    ops_burden = EXCLUDED.ops_burden,
                    embedding = EXCLUDED.embedding,
                    generated_by = EXCLUDED.generated_by,
                    generated_at = now(),
                    confidence = EXCLUDED.confidence,
                    source_fingerprint = EXCLUDED.source_fingerprint
                WHERE project_capabilities.reviewed = FALSE
                """,
                profile.repo_id, profile.capability_tags, profile.use_cases,
                profile.tech_stack_tags, profile.capability_summary, profile.team_fit,
                profile.setup_complexity, profile.ops_burden,
                to_pgvector(profile.embedding) if profile.embedding else None,
                profile.generated_by, profile.confidence, project["_fingerprint"],
            )
            stats["processed"] += 1

    return stats


async def rebuild_vector_index() -> str:
    return await db.fetchval("SELECT rebuild_vector_index()")


# ═══════════════════════════════════════════════════
# Meilisearch 同步
# ═══════════════════════════════════════════════════
SEARCH_DOC_FIELDS = """
    p.repo_id, p.full_name, p.description, p.language, p.topics,
    p.license_spdx_id, p.stars, p.total_score, p.depended_on_by_count,
    p.contributors_count, p.star_gain_30d, p.last_commit_at, p.status,
    p.repo_kind, p.is_ai_related, p.ai_category,
    c.capability_tags, c.use_cases, c.capability_summary, c.team_fit,
    c.setup_complexity, c.ops_burden,
    d.display_name, d.featured,
    COALESCE(ARRAY(SELECT cat.slug FROM project_categories pc
                   JOIN categories cat ON cat.id = pc.category_id
                   WHERE pc.repo_id = p.repo_id), '{}') AS category_slugs
"""


def to_search_document(row: Mapping[str, Any]) -> dict[str, Any]:
    last_commit = row.get("last_commit_at")
    return {
        "repo_id": row["repo_id"],
        "full_name": row.get("full_name"),
        "display_name": row.get("display_name") or (row.get("full_name") or "").split("/")[-1],
        "description": row.get("description"),
        "language": row.get("language"),
        "topics": list(row.get("topics") or []),
        "license_spdx_id": row.get("license_spdx_id"),
        "stars": row.get("stars") or 0,
        "total_score": float(row.get("total_score") or 0),
        "depended_on_by_count": row.get("depended_on_by_count") or 0,
        "contributors_count": row.get("contributors_count") or 0,
        "star_gain_30d": row.get("star_gain_30d") or 0,
        # Meilisearch 只能对数值排序，时间戳转 epoch 秒
        "last_commit_at": int(last_commit.timestamp()) if last_commit else 0,
        "status": row.get("status"),
        "repo_kind": row.get("repo_kind"),
        "is_ai_related": bool(row.get("is_ai_related")),
        "ai_category": row.get("ai_category"),
        "capability_tags": list(row.get("capability_tags") or []),
        "use_cases": list(row.get("use_cases") or []),
        "capability_summary": row.get("capability_summary"),
        "team_fit": row.get("team_fit") or "any",
        "setup_complexity": row.get("setup_complexity") or 3,
        "ops_burden": row.get("ops_burden") or 3,
        "category_slugs": list(row.get("category_slugs") or []),
        "featured": bool(row.get("featured")),
    }


async def sync_search(*, full: bool = False, repo_ids: Sequence[int] | None = None) -> dict[str, Any]:
    """同步到 Meilisearch。只索引 active（8.1"公开 API 仅返回 status=active"）。"""
    await search.ensure_index()

    conditions = ["p.status = 'active'"]
    params: list[Any] = []
    if repo_ids and not full:
        params.append(list(repo_ids))
        conditions.append(f"p.repo_id = ANY(${len(params)})")

    rows = await db.fetch(
        f"""
        SELECT {SEARCH_DOC_FIELDS}
        FROM projects p
        LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
        LEFT JOIN project_display d ON d.repo_id = p.repo_id
        WHERE {' AND '.join(conditions)}
        """,
        *params,
    )
    documents = [to_search_document(row) for row in rows]

    if full:
        ok = await search.rebuild_index(documents)
    else:
        ok = await search.upsert_documents(documents)
        # 增量同步时把已下架的项目从索引里删掉，否则搜索结果会出现幽灵条目
        stale_conditions = ["p.status <> 'active'"]
        stale_params: list[Any] = []
        if repo_ids:
            stale_params.append(list(repo_ids))
            stale_conditions.append(f"p.repo_id = ANY(${len(stale_params)})")
        stale = await db.fetch(
            f"SELECT p.repo_id FROM projects p WHERE {' AND '.join(stale_conditions)}", *stale_params
        )
        if stale:
            await search.delete_documents([r["repo_id"] for r in stale])

    return {"documents": len(documents), "ok": ok, "mode": "full" if full else "incremental"}


# ═══════════════════════════════════════════════════
# Redis 排行榜 + 统计（5.4）
# ═══════════════════════════════════════════════════
async def refresh_redis() -> dict[str, Any]:
    stats: dict[str, Any] = {}

    boards = {
        "stars": "stars",
        "score": "total_score",
        "depended": "depended_on_by_count",
        "growth30": "star_gain_30d",
    }
    for name, column in boards.items():
        rows = await db.fetch(
            f"""
            SELECT repo_id, {column} AS value FROM projects
            WHERE status = 'active' ORDER BY {column} DESC NULLS LAST LIMIT 200
            """
        )
        await cache.refresh_leaderboard(name, [(r["repo_id"], float(r["value"] or 0)) for r in rows])
        stats[f"lb:{name}"] = len(rows)

    ai_rows = await db.fetch(
        """
        SELECT repo_id, total_score AS value FROM projects
        WHERE status = 'active' AND is_ai_related
        ORDER BY total_score DESC LIMIT 200
        """
    )
    await cache.refresh_leaderboard("ai", [(r["repo_id"], float(r["value"] or 0)) for r in ai_rows])
    stats["lb:ai"] = len(ai_rows)

    for key, column in (
        ("stats:language", "language"),
        ("stats:kind", "repo_kind"),
        ("stats:ai_category", "ai_category"),
    ):
        rows = await db.fetch(
            f"""
            SELECT COALESCE({column}, 'unknown') AS k, count(*) AS n
            FROM projects WHERE status = 'active'
            GROUP BY 1 ORDER BY n DESC LIMIT 60
            """
        )
        await cache.set_stats(key, {r["k"]: r["n"] for r in rows})
        stats[key] = len(rows)

    totals = await db.fetchrow(
        """
        SELECT count(*) FILTER (WHERE status = 'active')  AS active,
               count(*) FILTER (WHERE status = 'watch')   AS watch,
               count(*) FILTER (WHERE status = 'removed') AS removed,
               count(*) FILTER (WHERE status = 'active' AND is_ai_related) AS ai,
               count(*) AS total
        FROM projects
        """
    )
    await cache.set_stats("stats:total", dict(totals))
    stats["stats:total"] = dict(totals)

    # 数据变了，之前的筛选/详情/匹配缓存全部作废
    stats["cache_cleared"] = await cache.invalidate_project_caches()
    stats["cache_cleared"] += await cache.cache_delete_prefix("cache:detail:")
    return stats


# ═══════════════════════════════════════════════════
# 10.1 每日任务
# ═══════════════════════════════════════════════════
async def daily_sync(*, max_repos: int | None = None) -> dict[str, Any]:
    job_id = await start_job("daily_sync")
    stats: dict[str, Any] = {}
    try:
        # 1) 增量刷新：按 last_synced_at 升序取最久未同步的。
        #    2 万个项目全量日刷需要 6 万次 REST，占掉半天配额；改成每天刷一部分，
        #    池子约 7 天轮完一轮。紧急降级（归档/废弃/暑跌）由每小时的
        #    detect_realtime_risks 兑底，不依赖这里的刷新频率。
        limit = max_repos or int(get_rules().get("collector.daily_refresh_limit") or 3000)
        rows = await db.fetch(
            """
            SELECT full_name FROM projects
            WHERE status IN ('active', 'watch')
            ORDER BY last_synced_at ASC NULLS FIRST
            LIMIT $1
            """,
            limit,
        )
        stats["collect"] = await collect_repos([r["full_name"] for r in rows])

        # 2) 增长快照 + 差分
        stats["growth_updated"] = await snapshot_growth()

        # 3) 重新评分 + 状态流转（动态汰除就发生在这里）
        stats["evaluate"] = await evaluate_projects(only_status=["active", "watch"])

        # 4) 能力画像增量（只补变更的）
        stats["capabilities"] = await generate_capabilities(
            only_changed=True,
            limit=int(get_rules().get("capability_generation.batch_limit") or 400),
        )

        # 5) 同步 Meilisearch（增量）
        stats["search"] = await sync_search(full=False)

        # 6) 刷新 Redis
        stats["redis"] = await refresh_redis()

        # 7) 清理过期推荐缓存
        cleaned = await db.execute("DELETE FROM recommendation_cache WHERE expires_at < now()")
        stats["cache_rows_cleaned"] = cleaned

        stats["queue_depth"] = await db.fetchval(
            "SELECT count(*) FROM projects WHERE status = 'pending' AND last_synced_at IS NULL"
        )

        await finish_job(job_id, "success", stats)
        return stats
    except Exception as exc:  # noqa: BLE001
        log.exception("daily_sync failed")
        await finish_job(job_id, "failed", stats, str(exc))
        raise


# ═══════════════════════════════════════════════════
# 10.2 每周任务
# ═══════════════════════════════════════════════════
async def weekly_full(*, discover_limit: int = 300) -> dict[str, Any]:
    job_id = await start_job("weekly_full")
    stats: dict[str, Any] = {}
    try:
        # 1) 依赖数更新（被依赖占评分 13 分）
        stats["dependents"] = await refresh_dependents(
            limit=int(get_rules().get("collector.daily_refresh_limit") or 3000)
        )

        # 2) LLM 能力标注 + Embedding（变更增量）
        stats["capabilities"] = await generate_capabilities(
            only_changed=True,
            use_llm=True,
            limit=int(get_rules().get("capability_generation.batch_limit") or 400),
        )
        stats["vector_index"] = await rebuild_vector_index()

        # 3) 全量重评
        stats["evaluate"] = await evaluate_projects()

        # 4) Meilisearch 全量重建
        stats["search"] = await sync_search(full=True)
        stats["redis"] = await refresh_redis()

        stats["queue_depth"] = await db.fetchval(
            "SELECT count(*) FROM projects WHERE status = 'pending' AND last_synced_at IS NULL"
        )

        await finish_job(job_id, "success", stats)
        return stats
    except Exception as exc:  # noqa: BLE001
        log.exception("weekly_full failed")
        await finish_job(job_id, "failed", stats, str(exc))
        raise


# ═══════════════════════════════════════════════════
# 10.3 每月任务
# ═══════════════════════════════════════════════════
async def monthly_reeval() -> dict[str, Any]:
    job_id = await start_job("monthly_reeval")
    stats: dict[str, Any] = {}
    try:
        # 1) AI 标记 + repo_kind 全量重扫描（规则可能已更新）
        stats["reclassified"] = await reclassify_all()

        # 2) 观察池批量重评（3.6：30 天后重评）
        re_eval_days = int(get_rules().get("watch_pool.re_eval_days") or 30)
        watch_rows = await db.fetch(
            """
            SELECT repo_id FROM projects
            WHERE status = 'watch'
              AND (last_evaluated_at IS NULL
                   OR last_evaluated_at < now() - ($1 || ' days')::interval)
            """,
            str(re_eval_days),
        )
        stats["watch_reeval"] = await evaluate_projects([r["repo_id"] for r in watch_rows])

        # 3) 能力标签全量重标注（漂移校正）
        stats["capabilities"] = await generate_capabilities(only_changed=False, use_llm=True)
        stats["vector_index"] = await rebuild_vector_index()

        # 4) 全量重评分
        stats["evaluate"] = await evaluate_projects()
        stats["search"] = await sync_search(full=True)
        stats["redis"] = await refresh_redis()

        await finish_job(job_id, "success", stats)
        return stats
    except Exception as exc:  # noqa: BLE001
        log.exception("monthly_reeval failed")
        await finish_job(job_id, "failed", stats, str(exc))
        raise


async def reclassify_all() -> int:
    """按当前规则重算 repo_kind / AI 标记 / README 质量字段（10.3）。

    README 特征也要重算：readme_text 已存库，而识别正则会随着发现新的 README 写法
    （如 emoji 装饰的标题）不断修正。不重算的话，老数据会永远带着旧规则的误判。
    """
    rows = await db.fetch(
        """
        SELECT repo_id, full_name, description, topics, dependencies,
               language, readme_text
        FROM projects WHERE status <> 'removed'
        """
    )
    updated = 0
    for row in rows:
        project = dict(row)
        kind, kind_confidence = detect_repo_kind(
            full_name=project["full_name"],
            description=project.get("description"),
            topics=project.get("topics") or [],
            root_files=None,
            language=project.get("language"),
            markdown_ratio=None,
        )
        is_ai, ai_category, ai_confidence, _ = detect_ai(
            full_name=project["full_name"],
            description=project.get("description"),
            topics=project.get("topics") or [],
            dependencies=project.get("dependencies") or [],
            readme_excerpt=project.get("readme_text"),
        )
        readme_features = analyze_readme(project.get("readme_text"))
        await db.execute(
            """
            UPDATE projects SET repo_kind = $2, repo_kind_confidence = $3,
                   is_ai_related = $4, ai_category = $5, ai_confidence = $6,
                   readme_length = $7, readme_has_usage = $8,
                   readme_has_code_examples = $9, readme_has_api_or_config = $10,
                   has_deprecation_note = $11
            WHERE repo_id = $1
            """,
            project["repo_id"], kind, kind_confidence, is_ai, ai_category, ai_confidence,
            readme_features["readme_length"], readme_features["readme_has_usage"],
            readme_features["readme_has_code_examples"],
            readme_features["readme_has_api_or_config"],
            readme_features["has_deprecation_note"],
        )
        updated += 1
    return updated


# ═══════════════════════════════════════════════════
# 被依赖数（3.1 BigQuery / 降级方案）
# ═══════════════════════════════════════════════════
async def refresh_dependents(*, limit: int = 200) -> dict[str, Any]:
    """更新 depended_on_by_count。

    需求文档指定用 BigQuery 的 GitHub Dependency Graph。BigQuery 需要 GCP 账号
    和信用卡，未配置时降级为抓取 GitHub 的 dependents 网页（非官方 API，
    可能随页面改版失效），所以这里把两条路都留着，并在返回值里说明用了哪条。
    """
    if get_settings().bigquery_enabled:
        return await _refresh_dependents_bigquery(limit=limit)
    return await _refresh_dependents_scrape(limit=limit)


async def _refresh_dependents_bigquery(*, limit: int) -> dict[str, Any]:
    # BigQuery 客户端为可选依赖，未安装时明确报回来而不是静默失败
    try:
        from google.cloud import bigquery  # type: ignore
    except ImportError:
        return {"source": "bigquery", "ok": False, "error": "google-cloud-bigquery not installed"}
    return {"source": "bigquery", "ok": False, "error": "BigQuery query not configured yet"}


async def _refresh_dependents_scrape(*, limit: int) -> dict[str, Any]:
    """从 github.com/{repo}/network/dependents 抓取被依赖数。"""
    import re

    import httpx

    rows = await db.fetch(
        """
        SELECT repo_id, full_name FROM projects
        WHERE status IN ('active', 'watch')
        ORDER BY depended_on_by_count ASC NULLS FIRST, total_score DESC
        LIMIT $1
        """,
        limit,
    )
    stats = {"source": "scrape", "attempted": len(rows), "updated": 0, "failed": 0}
    if not rows:
        return stats

    pattern = re.compile(r"([\d,]+)\s*\n?\s*Repositories", re.I)
    async with httpx.AsyncClient(
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (compatible; gh-curated/1.0)"},
    ) as client:
        for row in rows:
            try:
                response = await client.get(
                    f"https://github.com/{row['full_name']}/network/dependents"
                )
                if response.status_code != 200:
                    stats["failed"] += 1
                    continue
                match = pattern.search(response.text)
                if not match:
                    stats["failed"] += 1
                    continue
                count = int(match.group(1).replace(",", ""))
                await db.execute(
                    "UPDATE projects SET depended_on_by_count = $2 WHERE repo_id = $1",
                    row["repo_id"], count,
                )
                stats["updated"] += 1
            except Exception as exc:  # noqa: BLE001
                log.debug("dependents scrape failed for %s: %s", row["full_name"], exc)
                stats["failed"] += 1
    return stats


# ═══════════════════════════════════════════════════
# 10.4 实时事件驱动
# ═══════════════════════════════════════════════════
async def handle_repo_event(repo_id: int, event: str) -> dict[str, Any]:
    """归档 / deprecated / Star 暴跌 → 立即重评。"""
    row = await db.fetchrow("SELECT full_name, status FROM projects WHERE repo_id = $1", repo_id)
    if row is None:
        return {"repo_id": repo_id, "found": False}

    await collect_repos([row["full_name"]])
    summary = await evaluate_projects([repo_id])
    await sync_search(repo_ids=[repo_id])
    await db.log_change(repo_id, "realtime_event", None, {"event": event}, f"实时事件触发重评：{event}")
    return {"repo_id": repo_id, "found": True, "event": event, "summary": summary}


async def detect_realtime_risks() -> dict[str, Any]:
    """扫描需要立即重评的项目（归档 / 废弃 / 90 天净减 > 50）。"""
    rows = await db.fetch(
        """
        SELECT repo_id, full_name, archived, has_deprecation_note, star_net_change_90d
        FROM projects
        WHERE status = 'active'
          AND (archived = TRUE OR has_deprecation_note = TRUE OR star_net_change_90d < -50)
        """
    )
    handled = []
    for row in rows:
        event = (
            "archived" if row["archived"]
            else "deprecated" if row["has_deprecation_note"]
            else "star_decline"
        )
        await evaluate_projects([row["repo_id"]])
        handled.append({"repo_id": row["repo_id"], "full_name": row["full_name"], "event": event})
    if handled:
        await sync_search(repo_ids=[h["repo_id"] for h in handled])
    return {"detected": len(handled), "items": handled[:50]}
