"""定时任务调度（需求文档第十章 + 动态纳入/汰除方案）。

任务分工设计：

    backfill          每 10 分钟   从待采集队列小批量建池（断点可继续）
    daily_sync        每日 02:00   刷最久未同步的存量项目 + 快照 + 重评 + 状态流转
    capability_batch  每日 03:00   给新增/内容变更的项目补能力画像（指纹未变则跳过）
    weekly_discovery  周日 04:00   递归分段发现新候选 → 进队列（动态纳入）
    weekly_full       周日 05:00   依赖数更新 + 全量重评 + 索引重建 + 静态导出
    monthly_reeval    1日 06:00    全量重分类 + 能力标签重标注 + 观察池重评
    detect_risks      每小时 :30   归档/废弃/Star暴跌 → 立即重评降级（动态汰除）

为什么 backfill 要独立且高频，而不是塞进 weekly_full：
2 万个项目 × 3 次 REST = 6 万次请求，远超单小时 5000 的配额，必须摊到多天。
拆成高频小批量后，进程重启不丢进度、配额消耗平稳、单批失败不影响整体。
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import get_rules
from app.pipeline import sync
from app.routers.distribution import write_static_exports

log = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


async def _weekly_with_exports() -> None:
    """每周任务跑完后生成静态导出（10.2 最后几步）。"""
    await sync.weekly_full()
    result = await write_static_exports()
    log.info("static exports written: %s", result.get("files"))


async def _capability_increment() -> None:
    """每日能力画像增量：只处理内容指纹变化的项目，控制单次任务规模。"""
    limit = int(get_rules().get("capability_generation.batch_limit") or 400)
    stats = await sync.generate_capabilities(only_changed=True, use_llm=True, limit=limit)
    log.info("capability increment: %s", stats)


def start_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler

    schedule = get_rules().section("schedule")
    scheduler = AsyncIOScheduler(timezone="UTC")

    # (job_id, cron 配置键, 默认 cron, 协程, 允许补跑的宽限秒数)
    jobs: list[tuple[str, str, str, object, int]] = [
        ("backfill", "backfill", "*/10 * * * *", sync.backfill_pending, 300),
        ("daily_sync", "daily_sync", "0 2 * * *", sync.daily_sync, 3600),
        ("capability_batch", "capability_batch", "0 3 * * *", _capability_increment, 3600),
        ("weekly_discovery", "weekly_discovery", "0 4 * * 0", sync.discover_and_enqueue, 7200),
        ("weekly_full", "weekly_full", "0 5 * * 0", _weekly_with_exports, 7200),
        ("monthly_reeval", "monthly_reeval", "0 6 1 * *", sync.monthly_reeval, 7200),
        ("detect_risks", "detect_risks", "30 * * * *", sync.detect_realtime_risks, 600),
    ]

    for job_id, key, default_cron, func, grace in jobs:
        cron = schedule.get(key, default_cron)
        try:
            scheduler.add_job(
                func,
                CronTrigger.from_crontab(cron, timezone="UTC"),
                id=job_id,
                name=job_id,
                # 服务重启导致错过的任务在宽限期内还允许补跑；同一任务绝不并发，
                # 否则两轮 backfill 会抢同一批队列项目、白烧配额
                misfire_grace_time=grace,
                coalesce=True,
                max_instances=1,
            )
            log.info("scheduled %-16s at '%s' UTC", job_id, cron)
        except ValueError as exc:
            log.error("invalid cron '%s' for job %s: %s", cron, job_id, exc)

    scheduler.start()
    _scheduler = scheduler
    return scheduler


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def scheduler_jobs() -> list[dict[str, str | None]]:
    if _scheduler is None:
        return []
    return [
        {
            "id": job.id,
            "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
        }
        for job in _scheduler.get_jobs()
    ]
