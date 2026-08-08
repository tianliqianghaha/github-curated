"""Redis：排行榜 / 统计 / 缓存 / 会话（需求文档 5.4）。

Redis 不可用时全部降级为空操作，不阻塞主流程 —— 缓存层挂了站点应该还能用。
"""
from __future__ import annotations

import json
import logging
from typing import Any

import redis.asyncio as aioredis

from app.config import get_settings

log = logging.getLogger(__name__)

_client: aioredis.Redis | None = None

# ── key 规范（5.4）──────────────────────────────────
LB_KEYS = {
    "stars": "lb:stars",
    "score": "lb:score",
    "depended": "lb:depended",
    "growth30": "lb:growth30",
    "ai": "lb:ai",
}
STATS_KEYS = ("stats:language", "stats:kind", "stats:ai_category", "stats:total")

CACHE_MATCH = "cache:match:{}"
CACHE_DETAIL = "cache:detail:{}"
CACHE_FILTER = "cache:filter:{}"
SESSION_KEY = "session:{}"


async def get_client() -> aioredis.Redis | None:
    global _client
    if _client is None:
        try:
            _client = aioredis.from_url(
                get_settings().redis_url, decode_responses=True, socket_timeout=3
            )
            await _client.ping()
        except Exception as exc:  # noqa: BLE001
            log.warning("redis unavailable, running without cache: %s", exc)
            _client = None
    return _client


async def invalidate_project_caches(repo_id: int | None = None) -> int:
    """项目数据/状态变更后清掉所有可能含它的缓存。

    必须连筛选结果缓存一起清：只清详情缓存的话，一个刚拉黑的项目会继续
    出现在列表页和匹配结果里直到 TTL 过期——黑名单是"立即生效"的语义。
    """
    removed = 0
    if repo_id is not None:
        removed += await cache_delete_prefix(CACHE_DETAIL.format(repo_id))
    removed += await cache_delete_prefix("cache:filter:")
    removed += await cache_delete_prefix("cache:match:")
    removed += await cache_delete_prefix("cache:stats")
    removed += await cache_delete_prefix("cache:facets")
    return removed


async def close_client() -> None:
    """关闭 Redis 客户端。

    和 db.close_pool() 同理：aclose() 抛异常时必须仍然清掉全局引用，
    否则下次 get_client() 会直接返回这个已死的客户端，会话/缓存永久失效。
    """
    global _client
    if _client is None:
        return
    try:
        await _client.aclose()
    except Exception as exc:  # noqa: BLE001
        log.debug("redis close failed: %s", exc)
    finally:
        _client = None


async def healthy() -> bool:
    client = await get_client()
    if client is None:
        return False
    try:
        await client.ping()
        return True
    except Exception:  # noqa: BLE001
        return False


# ── 通用缓存 ────────────────────────────────────────
async def cache_get(key: str) -> Any | None:
    client = await get_client()
    if client is None:
        return None
    try:
        raw = await client.get(key)
        return json.loads(raw) if raw else None
    except Exception as exc:  # noqa: BLE001
        log.debug("cache_get failed %s: %s", key, exc)
        return None


async def cache_set(key: str, value: Any, ttl_seconds: int = 600) -> None:
    client = await get_client()
    if client is None:
        return
    try:
        await client.set(key, json.dumps(value, ensure_ascii=False, default=str), ex=ttl_seconds)
    except Exception as exc:  # noqa: BLE001
        log.debug("cache_set failed %s: %s", key, exc)


async def cache_delete_prefix(prefix: str) -> int:
    client = await get_client()
    if client is None:
        return 0
    removed = 0
    try:
        async for key in client.scan_iter(match=f"{prefix}*", count=500):
            await client.delete(key)
            removed += 1
    except Exception as exc:  # noqa: BLE001
        log.debug("cache_delete_prefix failed %s: %s", prefix, exc)
    return removed


# ── 排行榜（ZSET）────────────────────────────────────
async def refresh_leaderboard(name: str, entries: list[tuple[int, float]]) -> None:
    """entries: [(repo_id, score), ...]，整榜替换避免残留已下架项目。"""
    client = await get_client()
    if client is None or name not in LB_KEYS:
        return
    key = LB_KEYS[name]
    try:
        async with client.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            if entries:
                pipe.zadd(key, {str(rid): float(score) for rid, score in entries})
            await pipe.execute()
    except Exception as exc:  # noqa: BLE001
        log.warning("refresh_leaderboard %s failed: %s", name, exc)


async def leaderboard_top(name: str, limit: int = 20) -> list[tuple[int, float]]:
    client = await get_client()
    if client is None or name not in LB_KEYS:
        return []
    try:
        rows = await client.zrevrange(LB_KEYS[name], 0, limit - 1, withscores=True)
        return [(int(member), score) for member, score in rows]
    except Exception as exc:  # noqa: BLE001
        log.debug("leaderboard_top %s failed: %s", name, exc)
        return []


# ── 统计（HASH）──────────────────────────────────────
async def set_stats(key: str, mapping: dict[str, Any]) -> None:
    client = await get_client()
    if client is None or not mapping:
        return
    try:
        await client.delete(key)
        await client.hset(key, mapping={k: str(v) for k, v in mapping.items()})
    except Exception as exc:  # noqa: BLE001
        log.debug("set_stats %s failed: %s", key, exc)


async def get_stats(key: str) -> dict[str, str]:
    client = await get_client()
    if client is None:
        return {}
    try:
        return await client.hgetall(key)
    except Exception:  # noqa: BLE001
        return {}


# ── 会话（HASH，TTL 2h）─────────────────────────────
async def session_save(session_id: str, data: dict[str, Any], ttl_seconds: int) -> None:
    client = await get_client()
    if client is None:
        return
    key = SESSION_KEY.format(session_id)
    try:
        await client.set(key, json.dumps(data, ensure_ascii=False, default=str), ex=ttl_seconds)
    except Exception as exc:  # noqa: BLE001
        log.debug("session_save failed: %s", exc)


async def session_load(session_id: str) -> dict[str, Any] | None:
    return await cache_get(SESSION_KEY.format(session_id))


# ── 限流（API 保护）─────────────────────────────────
async def rate_limit_hit(bucket: str, limit: int, window_seconds: int) -> bool:
    """返回 True 表示已超限。Redis 不可用时不限流（可用性优先）。"""
    client = await get_client()
    if client is None:
        return False
    key = f"rl:{bucket}"
    try:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, window_seconds)
        return count > limit
    except Exception:  # noqa: BLE001
        return False
