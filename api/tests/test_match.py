"""意图解析 / 匹配评分 / 多样性 / LLM 降级 单测（需求文档 6.x / 11.3）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.llm.client import parse_json_response
from app.llm.embeddings import build_embedding_text, cosine, local_embedding, to_pgvector
from app.llm.prompts import intent_summary
from app.match.compare import template_compare
from app.match.engine import build_hard_filter, diversify, match_score
from app.match.intent import (
    empty_intent,
    intent_hash,
    normalize_intent,
    parse_intent_degraded,
    refine_intent_degraded,
)
from app.match.reasons import follow_up_suggestions, template_reason

# ═══════════════════════════════════════════════════
# 6.2 意图解析（降级路径）
# ═══════════════════════════════════════════════════


def test_intent_knowledge_base_chinese() -> None:
    intent = parse_intent_degraded("给公司搭内部知识库，私有化，RAG，2个后端，Python栈")
    assert intent["domain"] == "knowledge-base"
    assert "rag" in intent["capabilities_needed"]
    assert "vector-search" in intent["capabilities_needed"]
    assert intent["constraints"]["language"] == ["Python"]
    assert intent["constraints"]["deployment"] == "self-hosted"
    assert intent["constraints"]["team_size"] == "small"
    assert intent["constraints"]["maturity"] == "production"


def test_intent_api_gateway_go() -> None:
    intent = parse_intent_degraded("我要给团队找一个 Go 写的 API 网关，要支持限流和认证，生产环境用")
    assert intent["domain"] == "api-gateway"
    assert "api-gateway" in intent["capabilities_needed"]
    assert "rate-limiting" in intent["capabilities_needed"]
    assert "authentication" in intent["capabilities_needed"]
    assert intent["constraints"]["language"] == ["Go"]
    assert intent["constraints"]["license_preference"] == "permissive"


def test_intent_learning_goal() -> None:
    intent = parse_intent_degraded("想学习 Kubernetes，有什么好教程")
    assert intent["goal"] == "learn"
    assert "kubernetes" in intent["capabilities_needed"]
    assert intent["constraints"]["maturity"] == "experimental"
    assert "good-docs" in intent["soft_preferences"]


def test_intent_solo_experimental() -> None:
    intent = parse_intent_degraded("一个人做的小项目，要个轻量的数据库，随便玩玩")
    assert intent["constraints"]["team_size"] == "solo"
    assert intent["constraints"]["maturity"] == "experimental"
    assert "easy-to-setup" in intent["soft_preferences"]
    assert "database" in intent["capabilities_needed"]


def test_intent_enterprise_logging() -> None:
    intent = parse_intent_degraded("企业级的日志监控告警方案，大团队，要合规")
    assert intent["constraints"]["maturity"] == "enterprise"
    assert intent["constraints"]["team_size"] == "large"
    assert "logging" in intent["capabilities_needed"]
    assert "monitoring" in intent["capabilities_needed"]


def test_intent_compare_goal() -> None:
    assert parse_intent_degraded("LlamaIndex 和 Haystack 哪个好")["goal"] == "compare"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("用 Python 写的", ["Python"]),
        ("Go 语言实现", ["Go"]),
        ("TypeScript 前端", ["TypeScript"]),
        ("rust 后端", ["Rust"]),
        ("要 C++ 的", ["C++"]),
    ],
)
def test_language_extraction(text: str, expected: list[str]) -> None:
    assert parse_intent_degraded(text)["constraints"]["language"] == expected


def test_language_extraction_avoids_false_positives() -> None:
    """"google" 不该被识别成 Go，"javascript" 不该同时命中 Java。"""
    assert "Go" not in parse_intent_degraded("google 的开源项目")["constraints"]["language"]
    langs = parse_intent_degraded("javascript 项目")["constraints"]["language"]
    assert langs == ["JavaScript"]


def test_intent_team_size_from_number() -> None:
    assert parse_intent_degraded("我们团队只有3个人")["constraints"]["team_size"] == "small"
    assert parse_intent_degraded("50人的开发团队")["constraints"]["team_size"] == "large"
    assert parse_intent_degraded("2个后端")["constraints"]["team_size"] == "small"
    assert parse_intent_degraded("10人团队")["constraints"]["team_size"] == "medium"


def test_saved_stack_is_merged() -> None:
    """7.5 场景3：我的技术栈自动叠加到约束上。"""
    intent = parse_intent_degraded("要个消息队列", saved_stack={"language": ["Go"], "deployment": "self-hosted"})
    assert "Go" in intent["constraints"]["language"]
    assert intent["constraints"]["deployment"] == "self-hosted"


def test_low_confidence_asks_for_clarification() -> None:
    intent = parse_intent_degraded("帮我找点东西")
    assert intent["confidence"] < 0.7
    assert intent["need_clarification"]


def test_degraded_flag_is_set() -> None:
    assert parse_intent_degraded("搭知识库")["degraded"] is True


# ═══════════════════════════════════════════════════
# 6.5 追问细化
# ═══════════════════════════════════════════════════


def test_refine_lighter() -> None:
    base = parse_intent_degraded("给公司搭知识库，RAG，Python")
    refined = refine_intent_degraded(base, "太复杂了，要更轻量的")
    assert "easy-to-setup" in refined["soft_preferences"]
    assert refined["constraints"]["team_size"] == "small"


def test_refine_exclude() -> None:
    base = parse_intent_degraded("搭知识库")
    refined = refine_intent_degraded(base, "排除 Dify")
    assert any("dify" in e.lower() for e in refined["exclude"])


def test_refine_adds_constraints() -> None:
    base = parse_intent_degraded("要个数据库")
    refined = refine_intent_degraded(base, "必须是 Rust 写的，私有化部署")
    assert "Rust" in refined["constraints"]["language"]
    assert refined["constraints"]["deployment"] == "self-hosted"


def test_refine_preserves_prior_query() -> None:
    base = parse_intent_degraded("搭知识库")
    refined = refine_intent_degraded(base, "要轻量的")
    assert "搭知识库" in refined["raw_query"]


# ═══════════════════════════════════════════════════
# intent 规范化（LLM 输出不可信任）
# ═══════════════════════════════════════════════════


def test_normalize_rejects_invalid_enums() -> None:
    intent = normalize_intent(
        {
            "goal": "conquer-the-world",
            "constraints": {
                "deployment": "mars", "team_size": "gigantic",
                "license_preference": "whatever", "maturity": "legendary",
                "language": ["py", "golang", "ts"],
            },
            "capabilities_needed": ["RAG", "Vector Search", "!!!", "a" * 100],
            "confidence": 42,
        },
        "原始查询",
    )
    assert intent["goal"] == "build"
    assert intent["constraints"]["deployment"] == "any"
    assert intent["constraints"]["team_size"] == "any"
    assert intent["constraints"]["license_preference"] == "any"
    assert intent["constraints"]["maturity"] == "production"
    # 语言别名归一化
    assert intent["constraints"]["language"] == ["Python", "Go", "TypeScript"]
    # 标签小写连字符化，空标签被丢掉
    assert "rag" in intent["capabilities_needed"]
    assert "vector-search" in intent["capabilities_needed"]
    assert "!!!" not in intent["capabilities_needed"]
    assert 0 <= intent["confidence"] <= 1


def test_normalize_maps_small_team() -> None:
    intent = normalize_intent({"constraints": {"team_size": "small-team"}}, "")
    assert intent["constraints"]["team_size"] == "small"


# ═══════════════════════════════════════════════════
# 推荐缓存 key
# ═══════════════════════════════════════════════════


def test_intent_hash_stable() -> None:
    a = parse_intent_degraded("给公司搭内部知识库，RAG，Python")
    b = parse_intent_degraded("给公司搭内部知识库，RAG，Python")
    assert intent_hash(a) == intent_hash(b)


def test_intent_hash_ignores_irrelevant_fields() -> None:
    """raw_query/confidence 不参与哈希：换个说法不该穿透缓存。"""
    base = parse_intent_degraded("搭知识库，RAG，Python")
    variant = dict(base)
    variant["raw_query"] = "完全不同的措辞"
    variant["confidence"] = 0.1
    assert intent_hash(base) == intent_hash(variant)


def test_intent_hash_changes_with_constraints() -> None:
    base = parse_intent_degraded("搭知识库，RAG，Python")
    other = dict(base)
    other["constraints"] = {**base["constraints"], "language": ["Go"]}
    assert intent_hash(base) != intent_hash(other)


def test_intent_hash_order_insensitive() -> None:
    a = {**empty_intent(), "capabilities_needed": ["rag", "vector-search"]}
    b = {**empty_intent(), "capabilities_needed": ["vector-search", "rag"]}
    assert intent_hash(a) == intent_hash(b)


# ═══════════════════════════════════════════════════
# Step 2 硬约束 SQL
# ═══════════════════════════════════════════════════


def test_hard_filter_always_limits_to_active() -> None:
    """公开 API 只能返回 active（8.1）—— 这是不可绕过的。"""
    where, _ = build_hard_filter(empty_intent())
    assert "p.status = 'active'" in where


def test_hard_filter_language_and_license() -> None:
    intent = {
        **empty_intent(),
        "constraints": {**empty_intent()["constraints"], "language": ["Go"], "license_preference": "permissive"},
    }
    where, params = build_hard_filter(intent)
    assert "p.language = ANY(" in where
    assert ["Go"] in params
    assert any(isinstance(p, list) and "MIT" in p for p in params)


def test_hard_filter_learn_goal_targets_learning_repos() -> None:
    intent = {**empty_intent(), "goal": "learn"}
    where, params = build_hard_filter(intent)
    assert "p.repo_kind = ANY(" in where
    assert ["tutorial", "list", "docs"] in params


def test_hard_filter_excludes_dataset_for_build() -> None:
    where, params = build_hard_filter(empty_intent())
    assert "p.repo_kind <> ALL(" in where
    assert ["dataset", "config"] in params


def test_hard_filter_enterprise_rejects_deprecated() -> None:
    intent = {**empty_intent(), "constraints": {**empty_intent()["constraints"], "maturity": "enterprise"}}
    where, _ = build_hard_filter(intent)
    assert "deprecated" in where


def test_hard_filter_exclude_list() -> None:
    intent = {**empty_intent(), "exclude": ["Dify"]}
    where, params = build_hard_filter(intent)
    assert "NOT (lower(p.full_name) LIKE ANY(" in where
    assert ["%dify%"] in params


# ═══════════════════════════════════════════════════
# 6.3 匹配评分
# ═══════════════════════════════════════════════════


def _project(**overrides: Any) -> dict[str, Any]:
    base = {
        "repo_id": 1,
        "full_name": "run-llama/llama_index",
        "capability_tags": ["rag", "vector-search", "llm"],
        "use_cases": ["enterprise-knowledge-base", "document-search"],
        "capability_summary": "开箱即用的 RAG 框架",
        "language": "Python",
        "license_spdx_id": "MIT",
        "stars": 51450,
        "contributors_count": 480,
        "depended_on_by_count": 890,
        "total_score": 93,
        "star_gain_30d": 400,
        "latest_release_at": datetime.now(timezone.utc) - timedelta(days=14),
        "release_count": 200,
        "setup_complexity": 2,
        "ops_burden": 2,
        "team_fit": "small-team",
        "semantic_sim": 0.8,
        "risk_flags": [],
    }
    return {**base, **overrides}


def test_match_score_within_bounds() -> None:
    intent = parse_intent_degraded("给公司搭内部知识库，RAG，Python，2个后端")
    score, detail = match_score(intent, _project())
    assert 0 <= score <= 100
    assert set(detail) >= {"capability", "maturity", "team_fit", "preferences", "quality"}


def test_capability_component_capped_at_40() -> None:
    intent = {**empty_intent(), "capabilities_needed": ["rag"]}
    _, detail = match_score(intent, _project(semantic_sim=1.0))
    assert detail["capability"] <= 40 + 1e-6


def test_tag_overlap_raises_score() -> None:
    intent = parse_intent_degraded("搭知识库，RAG，Python")
    matched = match_score(intent, _project())[0]
    unmatched = match_score(intent, _project(capability_tags=["game-engine"], use_cases=["gaming"], semantic_sim=0.1))[0]
    assert matched > unmatched


def test_solo_prefers_low_setup() -> None:
    intent = parse_intent_degraded("一个人用，要轻量的 RAG 方案")
    easy = match_score(intent, _project(setup_complexity=1, ops_burden=1))[0]
    hard = match_score(intent, _project(setup_complexity=5, ops_burden=5))[0]
    assert easy > hard


def test_enterprise_prefers_high_dependents() -> None:
    intent = {
        **empty_intent(),
        "capabilities_needed": ["rag"],
        "constraints": {**empty_intent()["constraints"], "maturity": "enterprise"},
    }
    solid = match_score(intent, _project(depended_on_by_count=900, contributors_count=480))[0]
    fresh = match_score(intent, _project(depended_on_by_count=2, contributors_count=3))[0]
    assert solid > fresh


def test_experimental_rewards_growth() -> None:
    intent = {
        **empty_intent(),
        "constraints": {**empty_intent()["constraints"], "maturity": "experimental"},
    }
    hot = match_score(intent, _project(star_gain_30d=5000))[0]
    cold = match_score(intent, _project(star_gain_30d=1))[0]
    assert hot > cold


def test_deprecated_is_pushed_down() -> None:
    """有 deprecated 标记的项目不该出现在 Top3。"""
    intent = parse_intent_degraded("搭知识库，RAG")
    clean = match_score(intent, _project())[0]
    flagged, detail = match_score(intent, _project(risk_flags=["deprecated"]))
    assert flagged < clean
    assert detail["risk_penalty"] < 0


def test_stale_penalty_lighter_than_deprecated() -> None:
    intent = parse_intent_degraded("搭知识库，RAG")
    stale = match_score(intent, _project(risk_flags=["stale"]))[0]
    deprecated = match_score(intent, _project(risk_flags=["deprecated"]))[0]
    assert stale > deprecated


# ═══════════════════════════════════════════════════
# Step 5 多样性去重
# ═══════════════════════════════════════════════════


def test_diversify_limits_per_use_case() -> None:
    ranked = [
        {"repo_id": i, "use_cases": ["knowledge-base"], "match_score": 90 - i} for i in range(6)
    ]
    result = diversify(ranked, limit=5, per_use_case=3)
    # 同一 use_case 最多 3 个，但结果不够时用被挤掉的补齐到 limit
    assert len(result) == 5
    assert [r["repo_id"] for r in result][:3] == [0, 1, 2]


def test_diversify_mixes_use_cases() -> None:
    """同一 use_case 卡死在 3 个后，低分但不同场景的项目应该能挤进结果。"""
    ranked = [
        {"repo_id": 1, "use_cases": ["kb"], "match_score": 95},
        {"repo_id": 2, "use_cases": ["kb"], "match_score": 94},
        {"repo_id": 3, "use_cases": ["kb"], "match_score": 93},
        {"repo_id": 4, "use_cases": ["kb"], "match_score": 92},
        {"repo_id": 5, "use_cases": ["devops"], "match_score": 50},
    ]
    result = diversify(ranked, limit=4, per_use_case=3)
    ids = [r["repo_id"] for r in result]
    assert ids == [1, 2, 3, 5]
    # 第 4 个 kb 项目虽然分更高，但被多样性限制让位给了不同场景的项目
    assert 4 not in ids


def test_diversify_respects_limit() -> None:
    ranked = [{"repo_id": i, "use_cases": [f"uc{i}"], "match_score": 90} for i in range(20)]
    assert len(diversify(ranked, limit=5, per_use_case=3)) == 5


def test_diversify_handles_missing_use_cases() -> None:
    ranked = [{"repo_id": i, "use_cases": [], "match_score": 90} for i in range(5)]
    assert len(diversify(ranked, limit=5, per_use_case=3)) == 5


# ═══════════════════════════════════════════════════
# 6.4 理由生成（模板降级）
# ═══════════════════════════════════════════════════


def test_template_reason_mentions_matched_capability() -> None:
    intent = parse_intent_degraded("给公司搭知识库，RAG，Python，2个后端")
    reason = template_reason(intent, _project())
    assert "rag" in reason.lower()
    assert "Python" in reason
    assert "MIT" in reason


def test_template_reason_states_shortcoming() -> None:
    """需求文档 6.4："如有不足，诚实指出"。"""
    intent = parse_intent_degraded("搭知识库")
    reason = template_reason(intent, _project(risk_flags=["deprecated"]))
    assert "不足" in reason and "废弃" in reason


def test_template_reason_handles_empty_capability() -> None:
    intent = empty_intent()
    reason = template_reason(intent, _project(capability_summary=None, capability_tags=[], description="A thing"))
    assert reason


def test_follow_up_suggestions_context_aware() -> None:
    intent = parse_intent_degraded("搭知识库，RAG")
    results = [_project(setup_complexity=4), _project(repo_id=2)]
    suggestions = follow_up_suggestions(intent, results, more_count=7)
    assert any("轻量" in s for s in suggestions)
    assert any("7" in s for s in suggestions)
    assert len(suggestions) <= 4


# ═══════════════════════════════════════════════════
# 6.6 对比（模板降级）
# ═══════════════════════════════════════════════════


def test_template_compare_covers_all_dimensions() -> None:
    intent = parse_intent_degraded("搭知识库，RAG，小团队")
    result = template_compare(intent, [_project(), _project(repo_id=2, full_name="deepset-ai/haystack")])
    assert len(result["projects"]) == 2
    for row in result["projects"]:
        for dimension in result["dimensions"]:
            assert dimension in row


def test_template_compare_never_says_no_shortcoming() -> None:
    """文档明确要求："不足"字段不能写"无"。"""
    intent = empty_intent()
    result = template_compare(intent, [_project(), _project(repo_id=2)])
    for row in result["projects"]:
        assert row["不足"] not in ("", "无", None)


def test_template_compare_recommendation_is_actionable() -> None:
    intent = parse_intent_degraded("2个人的小团队，搭知识库")
    result = template_compare(
        intent,
        [
            _project(setup_complexity=1, ops_burden=1, depended_on_by_count=10, contributors_count=5),
            _project(repo_id=2, full_name="big/framework", setup_complexity=5, ops_burden=5,
                     depended_on_by_count=5000, contributors_count=900),
        ],
    )
    # 应该同时给出"快速出活"和"深度定制"两条路径
    assert "→" in result["recommendation"]
    assert "小团队" in result["recommendation"]


# ═══════════════════════════════════════════════════
# 4.5 Embedding 与降级向量
# ═══════════════════════════════════════════════════


def test_local_embedding_dimension_and_determinism() -> None:
    a = local_embedding("rag vector search knowledge base")
    b = local_embedding("rag vector search knowledge base")
    assert len(a) == 1536
    assert a == b


def test_local_embedding_l2_normalized() -> None:
    vector = local_embedding("kubernetes service mesh observability")
    norm = sum(v * v for v in vector) ** 0.5
    assert abs(norm - 1.0) < 1e-6


def test_local_embedding_handles_empty_text() -> None:
    """全零向量在 cosine 距离下未定义，必须给个合法基向量。"""
    vector = local_embedding("")
    assert len(vector) == 1536
    assert abs(sum(v * v for v in vector) ** 0.5 - 1.0) < 1e-6


def test_local_embedding_lexical_similarity() -> None:
    """同语言下词法重叠必须体现为更高的 cosine。"""
    query = local_embedding("kubernetes deployment orchestration cluster")
    close = local_embedding("kubernetes cluster orchestration and deployment tooling")
    far = local_embedding("image generation stable diffusion text to image art")
    assert cosine(query, close) > cosine(query, far)


def test_build_embedding_text_follows_spec_format() -> None:
    text = build_embedding_text("摘要", ["rag", "llm"], ["kb"], "描述")
    assert "能力: rag, llm" in text
    assert "场景: kb" in text


def test_to_pgvector_format() -> None:
    assert to_pgvector([1.0, -0.5, 0.25]) == "[1,-0.5,0.25]"


def test_cosine_edge_cases() -> None:
    assert cosine([], []) == 0.0
    assert cosine([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert abs(cosine([1.0, 0.0], [1.0, 0.0]) - 1.0) < 1e-9
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0


# ═══════════════════════════════════════════════════
# LLM JSON 容错解析
# ═══════════════════════════════════════════════════


@pytest.mark.parametrize(
    "raw",
    [
        '{"goal": "build"}',
        '```json\n{"goal": "build"}\n```',
        '```\n{"goal": "build"}\n```',
        '好的，这是结果：\n{"goal": "build"}\n希望有帮助！',
        '  \n {"goal": "build"} \n ',
    ],
)
def test_parse_json_tolerates_model_quirks(raw: str) -> None:
    assert parse_json_response(raw)["goal"] == "build"


def test_parse_json_array() -> None:
    assert parse_json_response('前言\n[1, 2, 3]\n后记') == [1, 2, 3]


@pytest.mark.parametrize("raw", ["", "完全不是 JSON", "{ 坏掉的"])
def test_parse_json_raises_on_garbage(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_json_response(raw)


# ═══════════════════════════════════════════════════
# intent → 摘要（供 Prompt 复用）
# ═══════════════════════════════════════════════════


def test_intent_summary_is_compact_and_informative() -> None:
    intent = parse_intent_degraded("给公司搭内部知识库，私有化，RAG，2个后端，Python栈")
    summary = intent_summary(intent)
    assert "knowledge-base" in summary
    assert "Python" in summary
    assert "私有化部署" in summary
    assert len(summary) < 200


def test_intent_summary_falls_back_to_raw_query() -> None:
    assert intent_summary({"raw_query": "随便看看"}) == "随便看看"
