"""Meilisearch：自动补全 / 关键词搜索兜底 / 模糊匹配（需求文档 5.3）。

Meilisearch 挂掉时 /search 自动回退到 PostgreSQL trigram 模糊搜索，
所以这里所有失败都吞掉并返回 None/空，由调用方决定回退。
"""
from __future__ import annotations

import logging
from typing import Any

from meilisearch_python_sdk import AsyncClient

from app.config import get_settings

log = logging.getLogger(__name__)

INDEX_NAME = "projects_search"

# 需求文档 5.3 的索引定义
SEARCHABLE_ATTRIBUTES = [
    "full_name",
    "display_name",
    "description",
    "capability_summary",
    "topics",
    "language",
    "capability_tags",
    "use_cases",
]
FILTERABLE_ATTRIBUTES = [
    "status",
    "language",
    "repo_kind",
    "is_ai_related",
    "ai_category",
    "license_spdx_id",
    "stars",
    "total_score",
    "depended_on_by_count",
    "contributors_count",
    "category_slugs",
    "featured",
    "team_fit",
    "setup_complexity",
    "ops_burden",
]
SORTABLE_ATTRIBUTES = [
    "stars",
    "total_score",
    "depended_on_by_count",
    "star_gain_30d",
    "last_commit_at",
    "setup_complexity",
]

_client: AsyncClient | None = None


def get_client() -> AsyncClient | None:
    global _client
    if _client is None:
        settings = get_settings()
        if not settings.meilisearch_url:
            return None
        _client = AsyncClient(settings.meilisearch_url, settings.meili_master_key or None)
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception:  # noqa: BLE001
            pass
        _client = None


async def healthy() -> bool:
    client = get_client()
    if client is None:
        return False
    try:
        await client.health()
        return True
    except Exception:  # noqa: BLE001
        return False


async def ensure_index() -> bool:
    """创建索引并应用 5.3 的属性配置。幂等。"""
    client = get_client()
    if client is None:
        return False
    try:
        try:
            index = await client.get_index(INDEX_NAME)
        except Exception:  # noqa: BLE001 索引不存在
            index = await client.create_index(INDEX_NAME, primary_key="repo_id")

        await index.update_searchable_attributes(SEARCHABLE_ATTRIBUTES)
        await index.update_filterable_attributes(FILTERABLE_ATTRIBUTES)
        await index.update_sortable_attributes(SORTABLE_ATTRIBUTES)
        # 综合评分作为默认相关性兜底排序
        await index.update_ranking_rules(
            ["words", "typo", "proximity", "attribute", "sort", "exactness", "total_score:desc"]
        )
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("ensure_index failed: %s", exc)
        return False


async def upsert_documents(documents: list[dict[str, Any]]) -> bool:
    if not documents:
        return True
    client = get_client()
    if client is None:
        return False
    try:
        index = client.index(INDEX_NAME)
        await index.add_documents(documents, primary_key="repo_id")
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("upsert_documents failed: %s", exc)
        return False


async def delete_documents(repo_ids: list[int]) -> bool:
    if not repo_ids:
        return True
    client = get_client()
    if client is None:
        return False
    try:
        await client.index(INDEX_NAME).delete_documents([str(r) for r in repo_ids])
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("delete_documents failed: %s", exc)
        return False


async def rebuild_index(documents: list[dict[str, Any]]) -> bool:
    """每周全量重建（需求文档 10.2）：先清空再灌入。"""
    client = get_client()
    if client is None:
        return False
    try:
        await ensure_index()
        index = client.index(INDEX_NAME)
        await index.delete_all_documents()
        for i in range(0, len(documents), 1000):
            await index.add_documents(documents[i : i + 1000], primary_key="repo_id")
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("rebuild_index failed: %s", exc)
        return False


async def search(
    query: str,
    *,
    limit: int = 20,
    offset: int = 0,
    filters: str | None = None,
    sort: list[str] | None = None,
) -> dict[str, Any] | None:
    """返回 None 表示 Meilisearch 不可用，调用方应回退到 PG 搜索。"""
    client = get_client()
    if client is None:
        return None
    try:
        result = await client.index(INDEX_NAME).search(
            query,
            limit=limit,
            offset=offset,
            filter=filters,
            sort=sort,
            attributes_to_highlight=["full_name", "description", "capability_summary"],
        )
        return {
            "hits": result.hits,
            "estimated_total": result.estimated_total_hits or 0,
            "processing_time_ms": result.processing_time_ms,
        }
    except Exception as exc:  # noqa: BLE001
        log.warning("search failed: %s", exc)
        return None


async def document_count() -> int:
    client = get_client()
    if client is None:
        return 0
    try:
        stats = await client.index(INDEX_NAME).get_stats()
        return stats.number_of_documents
    except Exception:  # noqa: BLE001
        return 0
