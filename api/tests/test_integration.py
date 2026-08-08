"""集成 / E2E 测试：需要 PostgreSQL + Redis + Meilisearch 真实运行。

    运行前先起基础设施：docker compose up -d postgres redis meilisearch
    然后：pytest -m integration

这些用例走完整链路（入库 → 漏斗评估 → 能力画像 → 索引同步 → 筛选/匹配 API），
用固定的假数据，不消耗 GitHub 配额，跑完自动清理。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

import pytest
import pytest_asyncio

pytestmark = pytest.mark.integration

# 用独立的 repo_id 段，避免和真实采集的数据撞车
TEST_ID_BASE = 990_000_001
TEST_IDS = [TEST_ID_BASE + i for i in range(5)]


def _dsn() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    # 从 .env 拼本机连接串，方便直接 pytest 而不用手动导环境变量
    from pathlib import Path

    env_path = Path(__file__).resolve().parents[2] / ".env"
    values: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"')
    password = values.get("POSTGRES_PASSWORD", "postgres")
    user = values.get("POSTGRES_USER", "postgres")
    database = values.get("POSTGRES_DB", "gh_curated")
    return f"postgresql://{user}:{password}@localhost:5432/{database}"


os.environ.setdefault("DATABASE_URL", _dsn())
os.environ.setdefault("MEILISEARCH_URL", "http://localhost:7700")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fixture_projects() -> list[dict[str, Any]]:
    """5 个覆盖不同判定路径的假项目。"""
    now = _now()
    common = {
        "is_fork": False,
        "archived": False,
        "has_deprecation_note": False,
        "readme_has_code_examples": True,
        "readme_has_api_or_config": True,
        "created_at": now - timedelta(days=900),
        "pushed_at": now - timedelta(days=1),
    }
    return [
        {   # 0) 自动通道保送：万星 RAG 框架
            **common, "repo_id": TEST_IDS[0], "full_name": "itest/rag-framework",
            "description": "A production RAG framework for building knowledge bases over private documents",
            "language": "Python", "topics": ["rag", "llm", "vector-database"],
            "license_spdx_id": "MIT", "stars": 32100, "forks": 4200,
            "contributors_count": 480, "readme_length": 9000, "readme_has_usage": True,
            "last_commit_at": now - timedelta(days=1), "latest_release_at": now - timedelta(days=10),
            "latest_tag_at": now - timedelta(days=10), "release_count": 210,
            "commit_count_7d": 25, "commit_count_30d": 110, "commit_count_90d": 300,
            "commit_count_180d": 600, "commit_count_365d": 1200,
            "star_gain_7d": 300, "star_gain_30d": 1200, "fork_gain_30d": 90,
            "star_net_change_90d": 3000, "depended_on_by_count": 890,
            "issues_created_90d": 200, "issues_responded_90d": 180, "prs_created_90d": 60,
            "dependencies": ["openai", "chromadb"],
        },
        {   # 1) 自动通道保送：Go 网关
            **common, "repo_id": TEST_IDS[1], "full_name": "itest/go-gateway",
            "description": "High performance API gateway with rate limiting and authentication",
            "language": "Go", "topics": ["api-gateway", "reverse-proxy", "authentication"],
            "license_spdx_id": "Apache-2.0", "stars": 18000, "forks": 2100,
            "contributors_count": 150, "readme_length": 7000, "readme_has_usage": True,
            "last_commit_at": now - timedelta(days=3), "latest_release_at": now - timedelta(days=30),
            "latest_tag_at": now - timedelta(days=30), "release_count": 90,
            "commit_count_7d": 10, "commit_count_30d": 50, "commit_count_90d": 150,
            "commit_count_180d": 300, "commit_count_365d": 600,
            "star_gain_7d": 100, "star_gain_30d": 400, "fork_gain_30d": 30,
            "star_net_change_90d": 1200, "depended_on_by_count": 450,
            "issues_created_90d": 80, "issues_responded_90d": 70, "prs_created_90d": 25,
            "dependencies": [],
        },
        {   # 2) 无 OSI License：第二层淘汰
            **common, "repo_id": TEST_IDS[2], "full_name": "itest/no-license",
            "description": "Some tool without a proper license",
            "language": "Rust", "topics": ["cli"],
            "license_spdx_id": "NOASSERTION", "stars": 5000, "forks": 300,
            "contributors_count": 20, "readme_length": 3000, "readme_has_usage": True,
            "last_commit_at": now - timedelta(days=5), "latest_release_at": now - timedelta(days=60),
            "latest_tag_at": now - timedelta(days=60), "release_count": 20,
            "commit_count_7d": 5, "commit_count_30d": 20, "commit_count_90d": 60,
            "commit_count_180d": 120, "commit_count_365d": 240,
            "star_gain_7d": 20, "star_gain_30d": 80, "fork_gain_30d": 5,
            "star_net_change_90d": 200, "depended_on_by_count": 30,
            "issues_created_90d": 10, "issues_responded_90d": 8, "prs_created_90d": 4,
            "dependencies": [],
        },
        {   # 3) 未过地板：星数不够
            **common, "repo_id": TEST_IDS[3], "full_name": "itest/too-small",
            "description": "A tiny project", "language": "Python", "topics": ["cli"],
            "license_spdx_id": "MIT", "stars": 300, "forks": 10,
            "contributors_count": 3, "readme_length": 2000, "readme_has_usage": True,
            "last_commit_at": now - timedelta(days=2), "latest_release_at": None,
            "latest_tag_at": None, "release_count": 0,
            "commit_count_7d": 2, "commit_count_30d": 8, "commit_count_90d": 20,
            "commit_count_180d": 40, "commit_count_365d": 80,
            "star_gain_7d": 2, "star_gain_30d": 10, "fork_gain_30d": 1,
            "star_net_change_90d": 30, "depended_on_by_count": 1,
            "issues_created_90d": 2, "issues_responded_90d": 1, "prs_created_90d": 1,
            "dependencies": [],
        },
        {   # 4) 已废弃：过得了地板和硬门槛（365 天内有提交），但应被打上 deprecated 风险标记
            # 并因不合规而无法走自动通道。注意不能把 last_commit_at 设到 365 天以外，
            # 那样会在第一层地板就被刷掉，根本跑不到评分和风险标记那一步
            **common, "repo_id": TEST_IDS[4], "full_name": "itest/abandoned",
            "description": "An observability tool that is no longer maintained",
            "language": "TypeScript", "topics": ["monitoring", "observability"],
            "license_spdx_id": "MIT", "stars": 12000, "forks": 900,
            "contributors_count": 60, "readme_length": 4000, "readme_has_usage": True,
            "has_deprecation_note": True,
            "last_commit_at": now - timedelta(days=200), "latest_release_at": now - timedelta(days=300),
            "latest_tag_at": now - timedelta(days=300), "release_count": 30,
            "commit_count_7d": 0, "commit_count_30d": 0, "commit_count_90d": 0,
            "commit_count_180d": 0, "commit_count_365d": 5,
            "star_gain_7d": 0, "star_gain_30d": 0, "fork_gain_30d": 0,
            "star_net_change_90d": -200, "depended_on_by_count": 10,
            "issues_created_90d": 20, "issues_responded_90d": 0, "prs_created_90d": 0,
            "dependencies": [],
        },
    ]


@pytest_asyncio.fixture
async def seeded() -> AsyncIterator[list[int]]:
    """灌入测试数据 → 跑完整流水线 → 用完清理。"""
    from app import db
    from app.pipeline import sync

    try:
        await db.fetchval("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable: {exc}")

    await db.run_migrations()
    await db.execute("DELETE FROM projects WHERE repo_id = ANY($1)", TEST_IDS)

    for project in _fixture_projects():
        record = sync.enrich(project, project.get("readme_text"), project["dependencies"])
        # enrich 会用 analyze_readme 覆盖 README 字段，但这里的 fixture 没有真实
        # README 正文，所以把显式设定的质量字段还原回去
        for key in (
            "readme_length", "readme_has_usage", "readme_has_code_examples",
            "readme_has_api_or_config", "has_deprecation_note",
        ):
            record[key] = project[key]
        await sync.upsert_project(record)

    await sync.evaluate_projects(TEST_IDS)
    await sync.generate_capabilities(TEST_IDS, only_changed=False, use_llm=False)
    await sync.sync_search(repo_ids=TEST_IDS)

    yield TEST_IDS

    await db.execute("DELETE FROM projects WHERE repo_id = ANY($1)", TEST_IDS)
    from app import search as search_mod

    await search_mod.delete_documents(TEST_IDS)


# ═══════════════════════════════════════════════════
# 入库 + 漏斗
# ═══════════════════════════════════════════════════


async def test_migrations_are_idempotent() -> None:
    from app import db

    try:
        await db.fetchval("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable: {exc}")

    await db.run_migrations()
    assert await db.run_migrations() == []


async def test_pgvector_and_trgm_installed() -> None:
    from app import db

    try:
        rows = await db.fetch(
            "SELECT extname FROM pg_extension WHERE extname IN ('vector','pg_trgm')"
        )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    assert {r["extname"] for r in rows} == {"vector", "pg_trgm"}


async def test_funnel_assigns_expected_statuses(seeded: list[int]) -> None:
    from app import db

    rows = await db.fetch(
        "SELECT repo_id, full_name, status, total_score, auto_qualified, risk_flags "
        "FROM projects WHERE repo_id = ANY($1)",
        seeded,
    )
    by_name = {r["full_name"]: r for r in rows}

    assert by_name["itest/rag-framework"]["status"] == "active"
    assert by_name["itest/rag-framework"]["auto_qualified"]
    assert by_name["itest/go-gateway"]["status"] == "active"

    # NOASSERTION 不是 OSI License → 第二层淘汰
    assert by_name["itest/no-license"]["status"] == "rejected"
    # 300 星未过地板
    assert by_name["itest/too-small"]["status"] == "rejected"
    # 废弃项目必须带风险标记，且不能靠万星自动通道保送（合规校验拦下）
    abandoned = by_name["itest/abandoned"]
    assert "deprecated" in (abandoned["risk_flags"] or [])
    assert not abandoned["auto_qualified"]


async def test_score_details_written(seeded: list[int]) -> None:
    from app import db

    row = await db.fetchrow(
        "SELECT * FROM score_details WHERE repo_id = $1 ORDER BY eval_date DESC LIMIT 1",
        seeded[0],
    )
    assert row is not None
    assert row["final_score"] > 0
    # 8 个维度都要落盘，前端雷达图依赖它
    for field in (
        "stars_score", "recency_score", "growth_score", "doc_score",
        "collab_score", "version_score", "community_score", "dep_score",
    ):
        assert row[field] is not None, field


async def test_change_log_records_transitions(seeded: list[int]) -> None:
    from app import db

    count = await db.fetchval(
        "SELECT count(*) FROM change_log WHERE repo_id = ANY($1) AND change_type = 'status_change'",
        seeded,
    )
    assert count > 0


# ═══════════════════════════════════════════════════
# 能力画像 + 向量
# ═══════════════════════════════════════════════════


async def test_capabilities_and_embeddings_written(seeded: list[int]) -> None:
    from app import db
    from app.config import embedding_dims

    rows = await db.fetch(
        """
        SELECT c.repo_id, p.full_name, c.capability_tags, c.use_cases,
               c.setup_complexity, c.ops_burden, c.team_fit,
               vector_dims(c.embedding) AS dims
        FROM project_capabilities c JOIN projects p ON p.repo_id = c.repo_id
        WHERE c.repo_id = ANY($1) AND p.status = 'active'
        """,
        seeded,
    )
    assert rows
    for row in rows:
        assert row["capability_tags"], row["full_name"]
        assert row["dims"] == embedding_dims()
        assert 1 <= row["setup_complexity"] <= 5
        assert 1 <= row["ops_burden"] <= 5
        assert row["team_fit"] in ("solo", "small-team", "any")

    rag = next(r for r in rows if r["full_name"] == "itest/rag-framework")
    assert "rag" in rag["capability_tags"]


async def test_vector_similarity_search_works(seeded: list[int]) -> None:
    """pgvector cosine 算子必须能对我们写入的向量正常排序。"""
    from app import db
    from app.llm.embeddings import local_embedding, to_pgvector

    query = to_pgvector(local_embedding("rag knowledge base vector search documents"))
    rows = await db.fetch(
        """
        SELECT p.full_name, 1 - (c.embedding <=> $1::vector) AS sim
        FROM project_capabilities c JOIN projects p ON p.repo_id = c.repo_id
        WHERE c.repo_id = ANY($2) AND c.embedding IS NOT NULL
        ORDER BY c.embedding <=> $1::vector
        """,
        query,
        seeded,
    )
    assert rows
    assert all(-1.01 <= float(r["sim"]) <= 1.01 for r in rows)


async def test_rebuild_vector_index_is_safe_on_small_data() -> None:
    from app.pipeline import sync

    try:
        result = await sync.rebuild_vector_index()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    assert "rebuilt" in result or "skipped" in result


# ═══════════════════════════════════════════════════
# API：筛选 / 详情 / 搜索
# ═══════════════════════════════════════════════════


@pytest_asyncio.fixture
async def client() -> AsyncIterator[Any]:
    import httpx
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


async def test_health_endpoint(client: Any) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] in ("ok", "degraded")
    assert "postgres" in body["checks"]


async def test_explore_only_returns_active(client: Any, seeded: list[int]) -> None:
    response = await client.get("/v1/explore?per_page=100")
    assert response.status_code == 200
    names = {r["full_name"] for r in response.json()["results"]}
    assert "itest/rag-framework" in names
    # 被淘汰的项目绝不能出现在公开接口里
    assert "itest/no-license" not in names
    assert "itest/too-small" not in names


async def test_explore_filters(client: Any, seeded: list[int]) -> None:
    by_language = await client.get("/v1/explore?language=Go&per_page=50")
    names = {r["full_name"] for r in by_language.json()["results"]}
    assert "itest/go-gateway" in names
    assert "itest/rag-framework" not in names

    by_tag = await client.get("/v1/explore?capability_tags=rag&per_page=50")
    assert "itest/rag-framework" in {r["full_name"] for r in by_tag.json()["results"]}

    hide_risky = await client.get("/v1/explore?hide_risky=true&per_page=100")
    assert "itest/abandoned" not in {r["full_name"] for r in hide_risky.json()["results"]}


async def test_explore_pagination_is_stable(client: Any, seeded: list[int]) -> None:
    first = await client.get("/v1/explore?per_page=1&page=1&sort=stars")
    second = await client.get("/v1/explore?per_page=1&page=2&sort=stars")
    assert first.json()["results"][0]["repo_id"] != second.json()["results"][0]["repo_id"]


async def test_explore_sort_directions(client: Any, seeded: list[int]) -> None:
    asc = await client.get("/v1/explore?sort=stars&order=asc&per_page=50")
    stars = [r["stars"] for r in asc.json()["results"]]
    assert stars == sorted(stars)


async def test_project_detail_and_score(client: Any, seeded: list[int]) -> None:
    detail = await client.get(f"/v1/projects/{seeded[0]}")
    assert detail.status_code == 200
    assert detail.json()["full_name"] == "itest/rag-framework"

    by_name = await client.get("/v1/projects/itest/rag-framework")
    assert by_name.status_code == 200
    assert by_name.json()["repo_id"] == seeded[0]

    score = await client.get(f"/v1/projects/{seeded[0]}/score")
    assert score.status_code == 200
    radar = score.json()["radar"]
    assert len(radar) == 8
    assert sum(item["max"] for item in radar) == 100


async def test_rejected_project_detail_is_404(client: Any, seeded: list[int]) -> None:
    response = await client.get(f"/v1/projects/{seeded[3]}")
    assert response.status_code == 404


async def test_similar_projects(client: Any, seeded: list[int]) -> None:
    response = await client.get(f"/v1/projects/{seeded[0]}/similar")
    assert response.status_code == 200
    assert seeded[0] not in {r["repo_id"] for r in response.json()["results"]}


async def test_search_endpoint(client: Any, seeded: list[int]) -> None:
    response = await client.get("/v1/search?q=gateway")
    assert response.status_code == 200
    body = response.json()
    assert body["engine"] in ("meilisearch", "postgres-fallback")


async def test_stats_and_facets(client: Any, seeded: list[int]) -> None:
    stats = await client.get("/v1/stats")
    assert stats.status_code == 200
    assert stats.json()["totals"]["active"] >= 2

    facets = await client.get("/v1/explore/facets")
    assert facets.status_code == 200
    assert facets.json()["languages"]


async def test_scenarios_and_categories(client: Any) -> None:
    scenarios = await client.get("/v1/scenarios")
    assert len(scenarios.json()["scenarios"]) >= 8

    categories = await client.get("/v1/categories")
    assert categories.json()["categories"]


async def test_leaderboard(client: Any, seeded: list[int]) -> None:
    for board in ("score", "stars", "depended", "growth30"):
        response = await client.get(f"/v1/leaderboard?type={board}&limit=5")
        assert response.status_code == 200
        results = response.json()["results"]
        if results:
            assert results[0]["rank"] == 1


async def test_meta_exposes_full_methodology(client: Any) -> None:
    """9.9 信任基石：筛选规则必须完整公开。"""
    response = await client.get("/v1/meta")
    assert response.status_code == 200
    methodology = response.json()["methodology"]
    for section in ("floor", "utility_gate", "auto_qualify", "scoring", "penalties"):
        assert methodology[section], section
    assert response.json()["disclaimer"]


# ═══════════════════════════════════════════════════
# API：AI 匹配全链路
# ═══════════════════════════════════════════════════


async def test_match_end_to_end(client: Any, seeded: list[int]) -> None:
    response = await client.post(
        "/v1/match", json={"query": "给公司搭内部知识库，私有化，RAG，2个后端，Python栈"}
    )
    assert response.status_code == 200
    body = response.json()

    assert body["session_id"]
    assert body["intent"]["domain"] == "knowledge-base"
    assert body["results"], "匹配必须返回结果"

    top = body["results"][0]
    assert top["rank"] == 1
    assert top["match_reason"], "每条推荐都要有理由"
    assert 0 <= top["match_score"] <= 100
    # 淘汰的项目不能被推荐
    assert all(r["full_name"] not in ("itest/no-license", "itest/too-small") for r in body["results"])
    assert body["follow_up_suggestions"]


async def test_match_ranks_relevant_project_first(client: Any, seeded: list[int]) -> None:
    """Go 网关需求下，Go 网关项目必须排在 RAG 框架前面。"""
    response = await client.post(
        "/v1/match", json={"query": "找一个 Go 写的 API 网关，要限流和认证，生产环境"}
    )
    names = [r["full_name"] for r in response.json()["results"]]
    assert names, "应该有结果"
    assert names[0] == "itest/go-gateway", names


async def test_match_respects_language_constraint(client: Any, seeded: list[int]) -> None:
    response = await client.post("/v1/match", json={"query": "要 Go 写的项目"})
    for result in response.json()["results"]:
        assert result["language"] == "Go"


async def test_match_by_scenario_template(client: Any, seeded: list[int]) -> None:
    response = await client.post("/v1/match", json={"scenario_slug": "ai-app"})
    assert response.status_code == 200
    assert response.json()["intent"]["domain"] == "ai-application"


async def test_match_with_structured_intent(client: Any, seeded: list[int]) -> None:
    response = await client.post(
        "/v1/match",
        json={
            "intent": {
                "goal": "build",
                "capabilities_needed": ["rag"],
                "constraints": {"language": ["Python"], "team_size": "small"},
            }
        },
    )
    assert response.status_code == 200
    assert response.json()["results"]


async def test_match_requires_some_input(client: Any) -> None:
    assert (await client.post("/v1/match", json={})).status_code == 400


async def test_match_refine_multi_turn(client: Any, seeded: list[int]) -> None:
    first = await client.post("/v1/match", json={"query": "搭知识库，RAG，Python"})
    session_id = first.json()["session_id"]

    refined = await client.post(
        "/v1/match/refine", json={"session_id": session_id, "message": "太复杂了，要更轻量的"}
    )
    assert refined.status_code == 200
    assert "easy-to-setup" in refined.json()["intent"]["soft_preferences"]


async def test_refine_with_unknown_session_is_404(client: Any) -> None:
    response = await client.post(
        "/v1/match/refine", json={"session_id": "does-not-exist-xyz", "message": "更轻量"}
    )
    assert response.status_code == 404


async def test_match_cache_hit(client: Any, seeded: list[int]) -> None:
    from app import cache, db
    from app.match.intent import intent_hash, parse_intent_degraded

    payload = {"query": "搭一个 RAG 知识库，Python，小团队"}
    # 清掉上一轮测试遗留的缓存，否则第一次请求就会命中
    key = intent_hash(parse_intent_degraded(payload["query"]))
    await db.execute("DELETE FROM recommendation_cache WHERE intent_hash = $1", key)
    await cache.cache_delete_prefix(cache.CACHE_MATCH.format(key))

    first = await client.post("/v1/match", json=payload)
    second = await client.post("/v1/match", json=payload)
    assert first.json()["cached"] is False
    assert second.json()["cached"] is True
    # 命中缓存时也要保留结果与会话，否则追问会断链
    assert second.json()["results"]
    assert second.json()["session_id"]


async def test_query_log_written(client: Any, seeded: list[int]) -> None:
    from app import db

    before = await db.fetchval("SELECT count(*) FROM query_log")
    await client.post("/v1/match", json={"query": "找个消息队列，Go，生产环境用"})
    after = await db.fetchval("SELECT count(*) FROM query_log")
    assert after > before


async def test_feedback_recorded(client: Any, seeded: list[int]) -> None:
    from app import db

    match = await client.post("/v1/match", json={"query": "找个 Go 网关做限流"})
    session_id = match.json()["session_id"]
    results = match.json()["results"]
    if not results:
        pytest.skip("no results to give feedback on")

    response = await client.post(
        "/v1/feedback",
        json={"session_id": session_id, "clicked_id": results[0]["repo_id"], "feedback": 1},
    )
    assert response.json()["recorded"]
    row = await db.fetchrow(
        "SELECT clicked_id, feedback FROM query_log WHERE session_id = $1 ORDER BY created_at DESC LIMIT 1",
        session_id,
    )
    assert row["feedback"] == 1


# ═══════════════════════════════════════════════════
# API：对比 + 双向联动
# ═══════════════════════════════════════════════════


async def test_compare_endpoint(client: Any, seeded: list[int]) -> None:
    response = await client.post(
        "/v1/compare",
        json={
            "repo_ids": [seeded[0], seeded[1]],
            "intent": {"capabilities_needed": ["rag"], "constraints": {"team_size": "small"}},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert len(body["projects"]) == 2
    assert body["recommendation"]
    for row in body["projects"]:
        assert row["不足"] not in ("", "无")


async def test_compare_with_only_invalid_ids_is_404(client: Any) -> None:
    response = await client.post("/v1/compare", json={"repo_ids": [123456789]})
    assert response.status_code == 404


async def test_filters_to_intent_and_back(client: Any) -> None:
    to_intent = await client.post(
        "/v1/intent/from-filters",
        json={"filters": {"capability_tags": "rag,vector-search", "language": "Python",
                          "team_fit": ["small-team"], "setup_complexity": "1,2"}},
    )
    intent = to_intent.json()["intent"]
    assert "rag" in intent["capabilities_needed"]
    assert intent["constraints"]["team_size"] == "small"

    to_filters = await client.post("/v1/filters/from-intent", json={"intent": intent})
    filters = to_filters.json()["filters"]
    assert "rag" in filters["capability_tags"]
    assert "Python" in filters["language"]


async def test_find_similar_via_filters(client: Any, seeded: list[int]) -> None:
    """详情页「找同类」：用项目的能力标签预填筛选条件。"""
    response = await client.post("/v1/filters/from-intent", json={"repo_id": seeded[0]})
    assert response.status_code == 200
    assert "rag" in response.json()["filters"]["capability_tags"]


async def test_my_stack_roundtrip(client: Any) -> None:
    session_id = "itest-stack-session"
    stack = {"language": ["Go"], "deployment": "self-hosted", "capability_tags": ["kubernetes"]}
    saved = await client.put("/v1/my-stack", json={"session_id": session_id, "stack": stack})
    assert saved.json()["saved"]

    loaded = await client.get(f"/v1/my-stack/{session_id}")
    assert loaded.json()["found"]
    assert loaded.json()["stack"]["language"] == ["Go"]


# ═══════════════════════════════════════════════════
# API：分发（导出 / RSS / MCP）
# ═══════════════════════════════════════════════════


async def test_export_formats(client: Any, seeded: list[int]) -> None:
    for fmt, content_type in (
        ("json", "application/json"), ("csv", "text/csv"), ("markdown", "text/markdown"),
    ):
        response = await client.get(f"/v1/export?format={fmt}&scope=all")
        assert response.status_code == 200
        assert content_type in response.headers["content-type"]
        assert len(response.content) > 50


async def test_export_markdown_contains_methodology(client: Any, seeded: list[int]) -> None:
    response = await client.get("/v1/export?format=markdown&scope=top100")
    assert "筛选方法" in response.text
    assert "绝对地板" in response.text


async def test_rss_feeds_are_valid_xml(client: Any, seeded: list[int]) -> None:
    import xml.etree.ElementTree as ET

    for feed_type in ("new", "removed", "trending"):
        response = await client.get(f"/v1/rss?type={feed_type}")
        assert response.status_code == 200
        root = ET.fromstring(response.text)
        assert root.tag == "rss"
        assert root.find("./channel/title") is not None


async def test_newsletter_preview(client: Any, seeded: list[int]) -> None:
    response = await client.get("/v1/newsletter/preview")
    assert response.status_code == 200
    assert response.json()["subject"]
    assert "增长" in response.json()["markdown"]


async def test_mcp_tools_and_call(client: Any, seeded: list[int]) -> None:
    import json as json_mod

    tools = await client.get("/v1/mcp/tools")
    names = {t["name"] for t in tools.json()["tools"]}
    assert {"find_github_projects", "compare_projects", "get_project_details"} <= names

    call = await client.post(
        "/v1/mcp/call",
        json={"name": "find_github_projects", "arguments": {"query": "RAG 知识库", "max_results": 3}},
    )
    assert call.status_code == 200
    assert not call.json()["isError"]
    payload = json_mod.loads(call.json()["content"][0]["text"])
    assert payload["results"]


async def test_mcp_unknown_tool_returns_error(client: Any) -> None:
    response = await client.post("/v1/mcp/call", json={"name": "nope", "arguments": {}})
    assert response.json()["isError"]


async def test_mcp_get_project_details(client: Any, seeded: list[int]) -> None:
    import json as json_mod

    response = await client.post(
        "/v1/mcp/call",
        json={"name": "get_project_details", "arguments": {"repo_name": "itest/rag-framework"}},
    )
    payload = json_mod.loads(response.json()["content"][0]["text"])
    assert payload["full_name"] == "itest/rag-framework"
    assert payload["score_breakdown"]


# ═══════════════════════════════════════════════════
# API：管理鉴权
# ═══════════════════════════════════════════════════


async def test_admin_requires_token(client: Any) -> None:
    assert (await client.get("/v1/admin/dashboard")).status_code == 422  # 缺 header
    assert (
        await client.get("/v1/admin/dashboard", headers={"X-Admin-Token": "wrong"})
    ).status_code == 401


async def test_admin_dashboard_with_token(client: Any, seeded: list[int]) -> None:
    from app.config import get_settings

    token = get_settings().admin_token
    if not token:
        pytest.skip("ADMIN_TOKEN not configured")

    response = await client.get("/v1/admin/dashboard", headers={"X-Admin-Token": token})
    assert response.status_code == 200
    body = response.json()
    assert "pool" in body and "alerts" in body


async def test_blacklist_removes_from_pool_immediately(client: Any, seeded: list[int]) -> None:
    from app import db
    from app.config import get_settings

    token = get_settings().admin_token
    if not token:
        pytest.skip("ADMIN_TOKEN not configured")
    headers = {"X-Admin-Token": token}
    target = seeded[1]

    try:
        response = await client.post(
            "/v1/admin/blacklist",
            headers=headers,
            json={"repo_id": target, "reason": "集成测试", "added_by": "itest"},
        )
        assert response.json()["removed_from_pool"]
        status = await db.fetchval("SELECT status FROM projects WHERE repo_id = $1", target)
        assert status == "removed"

        listing = await client.get("/v1/explore?per_page=100")
        assert target not in {r["repo_id"] for r in listing.json()["results"]}
    finally:
        await client.delete(f"/v1/admin/blacklist/{target}", headers=headers)
        await db.execute("DELETE FROM blacklist WHERE repo_id = $1", target)


async def test_whitelist_rejects_disallowed_exemption(client: Any, seeded: list[int]) -> None:
    """rules.yaml 只允许豁免 min_contributors，License 豁免必须被拒。"""
    from app.config import get_settings

    token = get_settings().admin_token
    if not token:
        pytest.skip("ADMIN_TOKEN not configured")

    response = await client.post(
        "/v1/admin/whitelist",
        headers={"X-Admin-Token": token},
        json={"repo_id": seeded[0], "reason": "test", "exempt_rules": ["require_osi_license"]},
    )
    assert response.status_code == 400


async def test_admin_capability_edit_marks_reviewed(client: Any, seeded: list[int]) -> None:
    """4.3 第三层人工校准：编辑后 reviewed=true，自动流程不再覆盖。"""
    from app import db
    from app.config import get_settings
    from app.pipeline import sync

    token = get_settings().admin_token
    if not token:
        pytest.skip("ADMIN_TOKEN not configured")

    response = await client.put(
        f"/v1/admin/capabilities/{seeded[0]}",
        headers={"X-Admin-Token": token},
        json={"capability_summary": "人工校准后的摘要", "mark_reviewed": True},
    )
    assert response.status_code == 200
    assert response.json()["updated"]["reviewed"]

    # 再跑自动标注，已审核的记录不能被改掉
    await sync.generate_capabilities([seeded[0]], only_changed=False, use_llm=False)
    summary = await db.fetchval(
        "SELECT capability_summary FROM project_capabilities WHERE repo_id = $1", seeded[0]
    )
    assert summary == "人工校准后的摘要"

    await db.execute(
        "UPDATE project_capabilities SET reviewed = FALSE WHERE repo_id = $1", seeded[0]
    )


async def test_query_log_analysis(client: Any, seeded: list[int]) -> None:
    from app.config import get_settings

    token = get_settings().admin_token
    if not token:
        pytest.skip("ADMIN_TOKEN not configured")

    response = await client.get(
        "/v1/admin/query-log/analysis?days=7", headers={"X-Admin-Token": token}
    )
    assert response.status_code == 200
    body = response.json()
    for key in ("top_domains", "low_match_queries", "negative_feedback", "demanded_but_missing_tags"):
        assert key in body


# ═══════════════════════════════════════════════════
# Redis / Meilisearch
# ═══════════════════════════════════════════════════


async def test_redis_leaderboards_and_stats(seeded: list[int]) -> None:
    from app import cache
    from app.pipeline import sync

    if not await cache.healthy():
        pytest.skip("Redis unavailable")

    await sync.refresh_redis()
    top = await cache.leaderboard_top("score", limit=5)
    assert top
    assert await cache.get_stats("stats:total")


async def test_meilisearch_indexes_only_active(seeded: list[int]) -> None:
    from app import search as search_mod

    if not await search_mod.healthy():
        pytest.skip("Meilisearch unavailable")

    result = await search_mod.search("", limit=100, filters="status = 'active'")
    assert result is not None
    names = {hit.get("full_name") for hit in result["hits"]}
    assert "itest/no-license" not in names


async def test_growth_snapshot_and_diff(seeded: list[int]) -> None:
    """快照写入 + 差分计算。

    回归：差分 SQL 曾用 `$1 - INTERVAL \'7 days\'`，结果是 timestamp 无法与 date 列
    比较，且 asyncpg 把 $1 推断成 interval，直接报
        operator does not exist: date = interval
    这个错误让增长字段（评分里占 15 分）永远算不出来。
    """
    from datetime import date, timedelta

    from app import db
    from app.pipeline import sync

    today = date.today()
    # 先写今天的快照（不应抛异常）
    await sync.snapshot_growth(today)
    count = await db.fetchval(
        "SELECT count(*) FROM growth_snapshots WHERE repo_id = ANY($1) AND snap_date = $2",
        seeded, today,
    )
    assert count > 0, "当天快照必须落盘"

    # 造一条 30 天前的快照，验证差分真的算出增长（而不是静默返回 0）
    target = seeded[0]
    base_stars = await db.fetchval("SELECT stars FROM projects WHERE repo_id = $1", target)
    await db.execute(
        """
        INSERT INTO growth_snapshots (repo_id, snap_date, stars, forks)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (repo_id, snap_date) DO UPDATE SET stars = EXCLUDED.stars
        """,
        target, today - timedelta(days=30), base_stars - 1234, 0,
    )
    await sync.snapshot_growth(today)
    gain = await db.fetchval("SELECT star_gain_30d FROM projects WHERE repo_id = $1", target)
    assert gain == 1234, f"30天增长应为 1234，实际 {gain}"

    await db.execute(
        "DELETE FROM growth_snapshots WHERE repo_id = $1 AND snap_date = $2",
        target, today - timedelta(days=30),
    )


async def test_static_export_writes_files(seeded: list[int], tmp_path: Any) -> None:
    from app.routers.distribution import write_static_exports

    result = await write_static_exports(str(tmp_path))
    assert result["files"]
    for name in ("projects.json", "projects.csv", "README.md"):
        assert name in result["files"]
        assert (tmp_path / name).stat().st_size > 0
