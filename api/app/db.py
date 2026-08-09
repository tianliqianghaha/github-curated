"""PostgreSQL 连接池 + 迁移执行。"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterable

import asyncpg

from app.config import get_settings

log = logging.getLogger(__name__)

_pool: asyncpg.Pool | None = None


def _json_encode(value: Any) -> str:
    """jsonb 编码器。default=str 是为了容忍 datetime 这类不可序列化的值。"""
    return json.dumps(value, ensure_ascii=False, default=str)


async def _init_connection(conn: asyncpg.Connection) -> None:
    """让 asyncpg 直接吐 dict 而不是字符串，省掉调用方到处 json.loads。

    注意：注册了 encoder 之后，jsonb 列的参数必须传 Python 对象（dict/list），
    不能再自己 json.dumps —— 否则会存成 JSON 字符串而不是 JSON 对象。
    """
    await conn.set_type_codec(
        "jsonb", encoder=_json_encode, decoder=json.loads, schema="pg_catalog"
    )
    await conn.set_type_codec(
        "json", encoder=_json_encode, decoder=json.loads, schema="pg_catalog"
    )


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        settings = get_settings()
        _pool = await asyncpg.create_pool(
            settings.asyncpg_dsn,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            max_queries=settings.db_pool_max_queries,
            command_timeout=settings.db_pool_command_timeout,
            init=_init_connection,
        )
        log.info("postgres pool ready (min=%s max=%s)", settings.db_pool_min_size, settings.db_pool_max_size)
    return _pool


async def close_pool() -> None:
    """关闭连接池。

    必须在 finally 里清掉全局引用：如果 close() 抛异常（比如连接建在另一个
    已关闭的事件循环上）而 _pool 仍指向这个已死的池，后续所有查询都会报
    "pool is closed" 且永远无法恢复。
    """
    global _pool
    if _pool is None:
        return
    try:
        await _pool.close()
    except Exception as exc:  # noqa: BLE001
        log.warning("pool close failed, terminating: %s", exc)
        try:
            _pool.terminate()
        except Exception:  # noqa: BLE001
            pass
    finally:
        _pool = None


async def fetch(sql: str, *args: Any) -> list[asyncpg.Record]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await conn.fetch(sql, *args)


async def fetchrow(sql: str, *args: Any) -> asyncpg.Record | None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchrow(sql, *args)


async def fetchval(sql: str, *args: Any) -> Any:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(sql, *args)


async def execute(sql: str, *args: Any) -> str:
    pool = await get_pool()
    async with pool.acquire() as conn:
        return await conn.execute(sql, *args)


async def executemany(sql: str, rows: Iterable[tuple]) -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.executemany(sql, list(rows))


def migrations_dir() -> Path:
    for base in (Path.cwd(), Path(__file__).resolve().parents[2], Path("/app")):
        candidate = base / "db" / "migrations"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("db/migrations not found")


async def run_migrations() -> list[str]:
    """按文件名顺序执行迁移，已执行的跳过。幂等。"""
    pool = await get_pool()
    applied: list[str] = []
    async with pool.acquire() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename    VARCHAR(200) PRIMARY KEY,
                applied_at  TIMESTAMPTZ DEFAULT now()
            )
            """
        )
        done = {r["filename"] for r in await conn.fetch("SELECT filename FROM schema_migrations")}
        for sql_file in sorted(migrations_dir().glob("*.sql")):
            if sql_file.name in done:
                continue
            log.info("applying migration %s", sql_file.name)
            async with conn.transaction():
                await conn.execute(sql_file.read_text(encoding="utf-8"))
                await conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES ($1)", sql_file.name
                )
            applied.append(sql_file.name)
    return applied


async def log_change(
    repo_id: int | None,
    change_type: str,
    old_value: Any = None,
    new_value: Any = None,
    reason: str | None = None,
) -> None:
    """写审计日志（需求文档 8.2 /admin/change-log）。

    old_value/new_value 直接传 Python 对象：_init_connection 已给 jsonb 注册了
    json.dumps 编码器，这里再 dumps 一次会双重编码成 JSON 字符串，
    读出来就不是对象而是字符串了。
    """
    await execute(
        """
        INSERT INTO change_log (repo_id, change_type, old_value, new_value, reason)
        VALUES ($1, $2, $3, $4, $5)
        """,
        repo_id,
        change_type,
        old_value,
        new_value,
        reason,
    )
