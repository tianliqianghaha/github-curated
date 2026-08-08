"""采集器单测：GraphQL 归一化与容错（都是真实踩过的坑的回归测试）。

这些用例全部离线运行，不发任何网络请求 —— 用真实 GitHub 响应的结构做输入。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.collectors.github import (
    QueryTooHeavy,
    _build_batch_query,
    _count_issue_activity,
    _nodes,
    normalize_graphql_repo,
    normalize_rest_repo,
)


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 8, 8, 12, 0, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def graphql_node(now: datetime) -> dict[str, Any]:
    """仿真实 GraphQL 响应（结构照抄 gin-gonic/gin 的实际返回）。"""
    return {
        "databaseId": 15111821,
        "nameWithOwner": "gin-gonic/gin",
        "url": "https://github.com/gin-gonic/gin",
        "homepageUrl": "https://gin-gonic.com/",
        "description": "Gin is a HTTP web framework written in Go",
        "isArchived": False,
        "isFork": False,
        "isEmpty": False,
        "createdAt": iso(now - timedelta(days=3600)),
        "pushedAt": iso(now - timedelta(days=2)),
        "stargazerCount": 89069,
        "forkCount": 8200,
        "watchers": {"totalCount": 1300},
        "issues": {"totalCount": 700},
        "primaryLanguage": {"name": "Go"},
        "licenseInfo": {"spdxId": "MIT"},
        "repositoryTopics": {
            "nodes": [
                {"topic": {"name": "go"}},
                {"topic": {"name": "web-framework"}},
            ]
        },
        "mentionableUsers": {"totalCount": 512},
        "releases": {
            "totalCount": 29,
            "nodes": [{"publishedAt": iso(now - timedelta(days=160)), "createdAt": None, "tagName": "v1.12.0"}],
        },
        "refs": {"nodes": [{"target": {"committedDate": iso(now - timedelta(days=160))}}]},
        "defaultBranchRef": {
            "name": "master",
            "target": {
                "committedDate": iso(now - timedelta(days=43)),
                "c7": {"totalCount": 0},
                "c30": {"totalCount": 0},
                "c90": {"totalCount": 13},
                "c180": {"totalCount": 50},
                "c365": {"totalCount": 133},
            },
        },
        "recentIssues": {
            "nodes": [
                {"createdAt": iso(now - timedelta(days=10)), "comments": {"totalCount": 3}},
                {"createdAt": iso(now - timedelta(days=40)), "comments": {"totalCount": 0}},
                {"createdAt": iso(now - timedelta(days=200)), "comments": {"totalCount": 5}},
            ]
        },
        "recentPRs": {
            "nodes": [
                {"createdAt": iso(now - timedelta(days=5))},
                {"createdAt": iso(now - timedelta(days=120))},
            ]
        },
        "rootEntries": {
            "entries": [
                {"name": "go.mod", "type": "blob"},
                {"name": "README.md", "type": "blob"},
                {"name": "internal", "type": "tree"},
            ]
        },
    }


# ═══════════════════════════════════════════════════
# _nodes：GraphQL 的 nodes 数组里会混 null
# ═══════════════════════════════════════════════════


def test_nodes_filters_nulls() -> None:
    """回归：nodes 里的 null 元素曾导致 AttributeError，把整批 25 个仓库一起带崩。"""
    assert _nodes({"nodes": [{"a": 1}, None, {"b": 2}, None]}) == [{"a": 1}, {"b": 2}]


@pytest.mark.parametrize(
    "container",
    [None, {}, {"nodes": None}, {"nodes": "not-a-list"}, {"other": [{"a": 1}]}, "string"],
)
def test_nodes_handles_malformed_containers(container: Any) -> None:
    assert _nodes(container) == []


def test_nodes_custom_key() -> None:
    assert _nodes({"entries": [{"name": "a"}, None]}, "entries") == [{"name": "a"}]


def test_count_issue_activity_skips_broken_nodes(now: datetime) -> None:
    nodes = [
        {"createdAt": iso(now - timedelta(days=5)), "comments": {"totalCount": 2}},
        {"createdAt": None, "comments": {"totalCount": 9}},          # 时间缺失
        {"createdAt": iso(now - timedelta(days=5)), "comments": None},  # comments 为 null
        {"createdAt": "garbage", "comments": {"totalCount": 1}},      # 时间格式坏
    ]
    created, responded = _count_issue_activity(nodes, now)
    assert created == 2      # 两条时间有效且在 90 天内
    assert responded == 1    # 只有第一条真有回复


# ═══════════════════════════════════════════════════
# normalize_graphql_repo：字段映射正确性
# ═══════════════════════════════════════════════════


def test_normalize_graphql_maps_all_fields(graphql_node: dict[str, Any], now: datetime) -> None:
    r = normalize_graphql_repo(graphql_node, now=now)

    assert r["repo_id"] == 15111821
    assert r["full_name"] == "gin-gonic/gin"
    assert r["owner_login"] == "gin-gonic"
    assert r["language"] == "Go"
    assert r["license_spdx_id"] == "MIT"
    assert r["stars"] == 89069
    assert r["topics"] == ["go", "web-framework"]
    assert r["source"] == "graphql"

    # commit 统计是评分「近期活跃度」20 分的输入，映射错了整个评分就废了
    assert r["commit_count_7d"] == 0
    assert r["commit_count_30d"] == 0
    assert r["commit_count_90d"] == 13
    assert r["commit_count_180d"] == 50
    assert r["commit_count_365d"] == 133

    assert r["release_count"] == 29
    assert r["latest_release_at"] is not None
    assert r["latest_tag_at"] is not None
    assert r["last_commit_at"] is not None

    # 90 天窗口内：2 条 issue（其中 1 条有回复）、1 个 PR
    assert r["issues_created_90d"] == 2
    assert r["issues_responded_90d"] == 1
    assert r["prs_created_90d"] == 1

    # 只取 blob，不要 tree
    assert set(r["root_files"]) == {"go.mod", "README.md"}
    assert r["markdown_ratio"] == pytest.approx(0.5)


def test_normalize_graphql_survives_all_nulls(now: datetime) -> None:
    """字段全 null 时不能崩 —— 仓库刚建/空仓库/权限受限时就是这样。"""
    minimal = {
        "databaseId": 1,
        "nameWithOwner": "a/b",
        "defaultBranchRef": None,
        "releases": None,
        "refs": None,
        "repositoryTopics": None,
        "recentIssues": None,
        "recentPRs": None,
        "rootEntries": None,
        "primaryLanguage": None,
        "licenseInfo": None,
        "watchers": None,
        "issues": None,
        "mentionableUsers": None,
    }
    r = normalize_graphql_repo(minimal, now=now)
    assert r["repo_id"] == 1
    assert r["commit_count_365d"] == 0
    assert r["release_count"] == 0
    assert r["topics"] == []
    assert r["last_commit_at"] is None
    assert r["markdown_ratio"] is None


def test_normalize_graphql_topic_with_null_entry(now: datetime) -> None:
    node = {
        "databaseId": 1,
        "nameWithOwner": "a/b",
        "repositoryTopics": {"nodes": [{"topic": {"name": "rag"}}, None, {"topic": None}, {}]},
    }
    assert normalize_graphql_repo(node, now=now)["topics"] == ["rag"]


def test_normalize_graphql_release_falls_back_to_created_at(now: datetime) -> None:
    """publishedAt 为空时用 createdAt —— 草稿转正式的 Release 会这样。"""
    node = {
        "databaseId": 1,
        "nameWithOwner": "a/b",
        "releases": {"totalCount": 1, "nodes": [{"publishedAt": None, "createdAt": iso(now)}]},
    }
    assert normalize_graphql_repo(node, now=now)["latest_release_at"] is not None


def test_normalize_graphql_tag_via_tagger_date(now: datetime) -> None:
    """注解标签（annotated tag）走 tagger.date，轻量标签走 committedDate。"""
    node = {
        "databaseId": 1,
        "nameWithOwner": "a/b",
        "refs": {"nodes": [{"target": {"tagger": {"date": iso(now)}}}]},
    }
    assert normalize_graphql_repo(node, now=now)["latest_tag_at"] is not None


# ═══════════════════════════════════════════════════
# REST 降级路径
# ═══════════════════════════════════════════════════


def test_normalize_rest_repo() -> None:
    payload = {
        "id": 42,
        "full_name": "a/b",
        "owner": {"login": "a"},
        "html_url": "https://github.com/a/b",
        "description": "desc",
        "language": "Python",
        "topics": ["cli"],
        "license": {"spdx_id": "MIT"},
        "stargazers_count": 1234,
        "forks_count": 56,
        "subscribers_count": 78,
        "open_issues_count": 9,
        "created_at": "2020-01-01T00:00:00Z",
        "pushed_at": "2026-08-01T00:00:00Z",
        "archived": False,
        "fork": False,
        "size": 100,
    }
    r = normalize_rest_repo(payload)
    assert r["repo_id"] == 42
    assert r["stars"] == 1234
    assert r["license_spdx_id"] == "MIT"
    assert r["source"] == "rest"
    # REST 拿不到 commit 历史，用 pushed_at 近似最后提交时间
    assert r["last_commit_at"] == r["pushed_at"]


def test_normalize_rest_handles_missing_license_and_owner() -> None:
    r = normalize_rest_repo({"id": 1, "full_name": "a/b", "license": None, "owner": None})
    assert r["license_spdx_id"] is None
    assert r["owner_login"] is None


# ═══════════════════════════════════════════════════
# 批量查询构造
# ═══════════════════════════════════════════════════


@pytest.mark.parametrize("count", [1, 3, 10])
def test_build_batch_query_structure(count: int) -> None:
    query = _build_batch_query(count)
    for i in range(count):
        assert f"r{i}: repository(owner: $owner{i}, name: $name{i})" in query
        assert f"$owner{i}: String!" in query
    assert "fragment RepoFields on Repository" in query
    assert "rateLimit" in query
    # 5 个时间窗口变量都要声明，少一个 GraphQL 直接报错
    for var in ("since7", "since30", "since90", "since180", "since365"):
        assert f"${var}: GitTimestamp!" in query


def test_query_too_heavy_is_distinct_exception() -> None:
    """RESOURCE_LIMITS_EXCEEDED 必须能和普通失败区分开，否则无法触发拆分重试。

    背景：GitHub 资源超限时仍返回 HTTP 200，只在 errors 里塞
    RESOURCE_LIMITS_EXCEEDED 而把 data 的嵌套字段全设为 null。
    实测 batch=5 就会触发，batch=12 直接 504 —— 如果不识别，
    整库的 commit/release/issue 统计会静默写成 0。
    """
    assert issubclass(QueryTooHeavy, RuntimeError)
    assert not issubclass(QueryTooHeavy, ValueError)
