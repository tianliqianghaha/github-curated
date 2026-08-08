"""pytest 配置与共享 fixture。

测试分两类，用 marker 区分：
  无 marker  —— 纯逻辑单测，不需要任何外部服务，CI 里必须全绿
  integration —— 需要 PostgreSQL/Redis/Meilisearch，本地 docker compose 起来后跑
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_root_env() -> None:
    """把仓库根的 .env 载入环境变量。

    pydantic-settings 的 env_file 是相对 CWD 解析的，而 pytest 从 api/ 目录跑，
    找不到仓库根的 .env，会导致 ADMIN_TOKEN / 密码等全为空。
    已存在的环境变量优先，CI 里可以直接注入而不靠文件。
    """
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_root_env()

# 必须在导入 app.config 之前设好，否则 lru_cache 会缓存错误的路径
os.environ["RULES_PATH"] = str(REPO_ROOT / "config" / "rules.yaml")
# 单测默认不配 LLM，强制走降级路径；测 LLM 分支的用例自己 monkeypatch
os.environ["LLM_API_KEY"] = ""
os.environ.setdefault("LLM_ALLOW_DEGRADED", "true")
os.environ.setdefault("SCHEDULER_ENABLED", "false")


@pytest.fixture(autouse=True)
def _reset_connection_pools() -> Any:
    """每个用例跑完关掉连接池。

    db.py / cache.py 的连接池是模块级全局变量，而 pytest-asyncio 给每个用例
    新建事件循环。不重置的话，第二个用例会拿到绑在已关闭循环上的连接，
        RuntimeError: Event loop is closed
    这不是业务代码的问题，而是测试与全局单例的生命周期不匹配。
    """
    yield

    import asyncio

    async def _close() -> None:
        from app import cache, db, search
        from app.llm.client import close_llm

        await db.close_pool()
        await cache.close_client()
        await search.close_client()
        await close_llm()

    try:
        asyncio.run(_close())
    except Exception:  # noqa: BLE001 清理失败不应影响用例结果
        pass


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "integration: 需要 PostgreSQL/Redis/Meilisearch 才能运行")


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 8, 8, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def benchmark_project(now: datetime) -> dict[str, Any]:
    """行业标杆级项目：应命中自动通道。仿 ollama 的真实量级。"""
    return {
        "repo_id": 1,
        "full_name": "ollama/ollama",
        "stars": 178041,
        "forks": 15200,
        "contributors_count": 320,
        "license_spdx_id": "MIT",
        "readme_length": 19147,
        "readme_has_usage": True,
        "readme_has_code_examples": True,
        "readme_has_api_or_config": True,
        "has_deprecation_note": False,
        "last_commit_at": now - timedelta(days=1),
        "latest_release_at": now - timedelta(days=14),
        "latest_tag_at": now - timedelta(days=14),
        "release_count": 120,
        "commit_count_7d": 30,
        "commit_count_30d": 120,
        "commit_count_90d": 350,
        "commit_count_180d": 700,
        "commit_count_365d": 1400,
        "star_gain_7d": 800,
        "star_gain_30d": 3200,
        "fork_gain_30d": 200,
        "star_net_change_90d": 9000,
        "depended_on_by_count": 2300,
        "issues_created_90d": 400,
        "issues_responded_90d": 350,
        "prs_created_90d": 90,
        "is_fork": False,
        "archived": False,
        "language": "Go",
        "topics": ["llm", "llama", "go"],
        "repo_kind": "software",
    }


@pytest.fixture
def midtier_project(now: datetime) -> dict[str, Any]:
    """中等质量项目：过硬门槛但不该走自动通道。"""
    return {
        "repo_id": 2,
        "full_name": "someone/midproj",
        "stars": 2400,
        "forks": 180,
        "contributors_count": 8,
        "license_spdx_id": "Apache-2.0",
        "readme_length": 1800,
        "readme_has_usage": True,
        "readme_has_code_examples": True,
        "readme_has_api_or_config": False,
        "has_deprecation_note": False,
        "last_commit_at": now - timedelta(days=20),
        "latest_release_at": now - timedelta(days=100),
        "latest_tag_at": now - timedelta(days=100),
        "release_count": 8,
        "commit_count_7d": 2,
        "commit_count_30d": 12,
        "commit_count_90d": 40,
        "commit_count_180d": 90,
        "commit_count_365d": 180,
        "star_gain_7d": 20,
        "star_gain_30d": 90,
        "fork_gain_30d": 8,
        "star_net_change_90d": 250,
        "depended_on_by_count": 35,
        "issues_created_90d": 30,
        "issues_responded_90d": 22,
        "prs_created_90d": 10,
        "is_fork": False,
        "archived": False,
        "language": "Python",
        "topics": ["python", "cli"],
        "repo_kind": "software",
    }
