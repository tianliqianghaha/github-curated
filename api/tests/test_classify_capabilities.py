"""分类 / AI 识别 / README 分析 / 能力画像单测（需求文档 4.x）。"""
from __future__ import annotations

from typing import Any

import pytest

from app.pipeline.capabilities import (
    _is_noise_topic,
    extract_by_rules,
    merge_llm_result,
    source_fingerprint,
)
from app.pipeline.classify import analyze_readme, detect_ai, detect_repo_kind

# ═══════════════════════════════════════════════════
# 4.7 repo_kind
# ═══════════════════════════════════════════════════


@pytest.mark.parametrize(
    "full_name, description, topics, root_files, language, expected",
    [
        ("ollama/ollama", "Run LLMs locally", ["llm", "go"], ["go.mod", "README.md"], "Go", "software"),
        ("fastapi/fastapi", "web framework", ["python"], ["pyproject.toml"], "Python", "software"),
        ("tokio-rs/tokio", "async runtime", ["rust"], ["Cargo.toml"], "Rust", "software"),
        ("sindresorhus/awesome", "Awesome lists", ["awesome", "lists"], ["readme.md"], None, "list"),
        ("vinta/awesome-python", "curated python", ["awesome"], [], "Python", "list"),
        ("org/interview-questions", "Q&A", ["interview"], [], None, "tutorial"),
        ("org/my-corpus-datasets", "text corpus", ["dataset"], [], None, "dataset"),
        ("user/dotfiles", "my configs", ["dotfiles"], [], "Shell", "config"),
    ],
)
def test_repo_kind_detection(
    full_name: str, description: str, topics: list[str], root_files: list[str],
    language: str | None, expected: str,
) -> None:
    kind, confidence = detect_repo_kind(full_name, description, topics, root_files, language)
    assert kind == expected, f"{full_name} → {kind} (want {expected})"
    assert 0 <= confidence <= 1


def test_build_file_beats_generic_data_topic() -> None:
    """回归：llama_index 打了 topic 'data' 但它是软件，不能判成 dataset。"""
    kind, _ = detect_repo_kind(
        "run-llama/llama_index",
        "framework for building LLM-powered agents over your data",
        ["rag", "llm", "data", "python", "agents"],
        None,
        "Python",
    )
    assert kind == "software"


def test_docs_detected_by_markdown_ratio() -> None:
    """仓库名不带任何关键词时，markdown 占比是判定 docs 的兼底信号。"""
    kind, _ = detect_repo_kind(
        "org/mysite", "internal reference", [], ["a.md", "b.md", "c.md", "d.md", "e.md"],
        None, markdown_ratio=1.0,
    )
    assert kind == "docs"


# ═══════════════════════════════════════════════════
# 4.6 AI 五路信号
# ═══════════════════════════════════════════════════


def test_ai_detection_positive() -> None:
    is_ai, category, confidence, signals = detect_ai(
        "ollama/ollama", "Get up and running with Llama 3 and other large language models locally",
        ["llm", "llama"], ["go"], None,
    )
    assert is_ai and category == "llm"
    assert confidence >= 0.7
    assert len(signals) >= 2


def test_ai_detection_negative_for_plain_web_project() -> None:
    is_ai, category, _, _ = detect_ai(
        "facebook/react", "A declarative JavaScript library for building user interfaces",
        ["javascript", "ui", "frontend"], ["react-dom"], None,
    )
    assert not is_ai and category is None


def test_single_signal_insufficient() -> None:
    """只有仓库名像 AI（0.25 分）不足以判定，避免"名字含 ml 就当 AI"的误判。"""
    is_ai, _, confidence, signals = detect_ai(
        "someone/ml-utils", "A collection of helper functions", [], [], None
    )
    assert signals == ["name"]
    assert confidence < 0.7
    assert not is_ai


def test_ai_org_is_strong_signal() -> None:
    is_ai, _, _, signals = detect_ai(
        "huggingface/some-repo", "A neural toolkit", [], [], None
    )
    assert "org" in signals
    assert is_ai


def test_dependency_signal_detects_ai() -> None:
    """同时依赖多个 AI 框架是强证据，加上描述信号应该能过阈值。"""
    is_ai, _, _, signals = detect_ai(
        "org/thing", "Machine learning pipeline", [], ["torch", "transformers"], None
    )
    assert "dependency" in signals and is_ai


def test_single_ai_dependency_weaker_than_multiple() -> None:
    """只用了一个 AI 包且描述不相关时，不应该单凭依赖就定为 AI 项目。"""
    is_ai, _, confidence, signals = detect_ai(
        "org/plotting-tool", "A charting utility", [], ["scikit-learn"], None
    )
    assert signals == ["dependency"]
    assert confidence < 0.7 and not is_ai


@pytest.mark.parametrize(
    "topics, description, expected",
    [
        (["rag", "vector-database"], "retrieval augmented generation", "rag"),
        (["ai-agents", "autogen"], "autonomous multi-agent framework", "agent"),
        (["stable-diffusion", "text-to-image"], "image generation", "generative"),
        (["speech-recognition", "whisper"], "asr toolkit", "speech"),
        (["computer-vision", "object-detection"], "yolo detector", "cv"),
        (["mlops", "experiment-tracking"], "model registry", "mlops"),
    ],
)
def test_ai_subcategory(topics: list[str], description: str, expected: str) -> None:
    is_ai, category, _, _ = detect_ai("org/repo", description, topics, ["torch"], None)
    assert is_ai
    assert category == expected


# ═══════════════════════════════════════════════════
# README 质量分析
# ═══════════════════════════════════════════════════
FILLER = "x" * 600


def test_readme_plain_usage_heading() -> None:
    result = analyze_readme(f"# P\n{FILLER}\n## Usage\ntext")
    assert result["readme_has_usage"]


@pytest.mark.parametrize(
    "heading",
    [
        "## ⚡ Getting started",   # emoji 装饰（Meilisearch 风格）
        "## 🔧 Installation",
        "## 1. Quick Start",       # 数字编号
        "### **Usage**",           # 粗体
        "## 快速开始",              # 中文
        "#### How to use",
    ],
)
def test_readme_decorated_headings_recognized(heading: str) -> None:
    """回归：真实 README 的标题几乎都带装饰，不能因此误判为"无使用说明"。"""
    result = analyze_readme(f"# P\n{FILLER}\n{heading}\nsome text")
    assert result["readme_has_usage"], heading


def test_readme_inline_install_command() -> None:
    for command in ("pip install foo", "docker-compose up -d", "go install x@latest", "npx create-app"):
        result = analyze_readme(f"# P\n{FILLER}\nRun: {command}\n")
        assert result["readme_has_usage"], command


def test_readme_without_usage_stays_false() -> None:
    """必须没有假阳性，否则第二层硬门槛形同虚设。"""
    result = analyze_readme(f"# P\n{FILLER}\n## About\n## Contributors\n## License\n## Sponsors\n")
    assert not result["readme_has_usage"]


def test_readme_code_examples_and_api() -> None:
    result = analyze_readme(f"# P\n{FILLER}\n```python\nprint(1)\n```\n## Configuration\nopts")
    assert result["readme_has_code_examples"]
    assert result["readme_has_api_or_config"]


def test_deprecation_detected_only_near_top() -> None:
    top = analyze_readme("# P\n> **This project is no longer maintained.**\n" + FILLER)
    assert top["has_deprecation_note"]
    # 正文很靠后处提到 deprecated 通常指某个旧 API，不代表整个项目废弃
    deep = analyze_readme("# P\n" + "y" * 3000 + "\nThe old `foo()` API is deprecated.\n")
    assert not deep["has_deprecation_note"]


def test_empty_readme() -> None:
    result = analyze_readme(None)
    assert result["readme_length"] == 0
    assert not result["readme_has_usage"]


# ═══════════════════════════════════════════════════
# 4.3 第一层：规则提取
# ═══════════════════════════════════════════════════


@pytest.fixture
def llama_index_project() -> dict[str, Any]:
    return {
        "repo_id": 10,
        "full_name": "run-llama/llama_index",
        "description": "LlamaIndex is the leading framework for building LLM-powered agents over your data",
        "topics": ["rag", "llm", "vector-database", "agents", "python", "data"],
        "dependencies": ["openai", "chromadb", "sqlalchemy"],
        "repo_kind": "software",
        "language": "Python",
        "is_ai_related": True,
        "ai_category": "rag",
        "contributors_count": 480,
        "readme_text": "# LlamaIndex\n## Installation\npip install llama-index\n",
    }


def test_rules_extract_core_capabilities(llama_index_project: dict[str, Any]) -> None:
    profile = extract_by_rules(llama_index_project)
    assert "rag" in profile.capability_tags
    assert "vector-search" in profile.capability_tags
    assert "enterprise-knowledge-base" in profile.use_cases
    assert "python" in profile.tech_stack_tags


def test_capability_tags_capped_at_10(llama_index_project: dict[str, Any]) -> None:
    project = {**llama_index_project, "topics": [f"topic-{i}" for i in range(40)] + ["rag"]}
    profile = extract_by_rules(project)
    assert len(profile.capability_tags) <= 10
    # 词典命中的能力必须优先，不能被无意义 topic 挤出去
    assert "rag" in profile.capability_tags


def test_noise_topics_filtered() -> None:
    for noise in ("gemma3", "deepseek", "python", "golang", "v2", "llama-3-8b", "app", "data"):
        assert _is_noise_topic(noise), noise
    for real in ("rag", "vector-search", "api-gateway", "observability", "ci-cd"):
        assert not _is_noise_topic(real), real


def test_noise_topics_do_not_crowd_out_capabilities() -> None:
    """回归：ollama 的能力标签曾被 gemma3/deepseek/glm 等模型名占满。"""
    profile = extract_by_rules(
        {
            "repo_id": 11,
            "full_name": "ollama/ollama",
            "description": "Get up and running with Llama, Gemma, DeepSeek and other models locally",
            "topics": ["deepseek", "gemma", "gemma3", "glm", "golang", "llama", "llm", "ollama"],
            "dependencies": [],
            "repo_kind": "software",
            "language": "Go",
            "is_ai_related": True,
            "ai_category": "llm",
            "contributors_count": 320,
            "readme_text": "# Ollama\n## Quickstart\ncurl -fsSL https://ollama.com/install.sh | sh\n",
        }
    )
    assert "llm" in profile.capability_tags
    assert "gemma3" not in profile.capability_tags
    assert "deepseek" not in profile.capability_tags


def test_learning_project_gets_learning_tags() -> None:
    profile = extract_by_rules(
        {
            "repo_id": 12, "full_name": "org/awesome-thing", "description": "A curated list",
            "topics": ["awesome"], "dependencies": [], "repo_kind": "list",
            "language": None, "contributors_count": 100, "readme_text": "# Awesome",
        }
    )
    assert "curated-list" in profile.capability_tags
    # 清单类项目没有"部署"概念
    assert profile.setup_complexity == 1
    assert profile.ops_burden == 1


def test_complexity_inference_heavy_infra() -> None:
    profile = extract_by_rules(
        {
            "repo_id": 13, "full_name": "org/k8s-thing", "description": "cluster orchestration",
            "topics": ["kubernetes", "service-mesh"], "dependencies": [], "repo_kind": "software",
            "language": "Go", "contributors_count": 50, "readme_text": "# Thing\n## Install\nhelm install x",
        }
    )
    assert profile.ops_burden >= 4


def test_rule_confidence_capped_below_llm() -> None:
    """规则层置信度天花板 0.6，必须给 LLM 层留覆盖空间。"""
    profile = extract_by_rules(
        {
            "repo_id": 14, "full_name": "org/x", "description": "rag vector search llm agent",
            "topics": ["rag", "llm", "agents", "vector-database", "monitoring", "ci-cd", "kubernetes"],
            "dependencies": ["torch", "langchain", "chromadb"], "repo_kind": "software",
            "language": "Python", "contributors_count": 10, "readme_text": "self-hosted docker",
        }
    )
    assert profile.confidence <= 0.6


# ═══════════════════════════════════════════════════
# 4.3 第二层：LLM 结果合并
# ═══════════════════════════════════════════════════


def test_merge_llm_keeps_rule_tags(llama_index_project: dict[str, Any]) -> None:
    base = extract_by_rules(llama_index_project)
    merged = merge_llm_result(
        base,
        {
            "capability_tags": ["document-qa", "llm-orchestration"],
            "use_cases": ["enterprise-knowledge-base"],
            "capability_summary": "帮你把私有文档接入 LLM 做问答",
            "team_fit": "small-team",
            "setup_complexity": 3,
            "ops_burden": 2,
            "tech_stack_tags": ["python"],
        },
    )
    assert merged.generated_by == "hybrid"
    assert merged.capability_summary.startswith("帮你把私有文档")
    # LLM 的标签在前，规则层的硬证据也要保留
    assert merged.capability_tags[0] == "document-qa"
    assert "rag" in merged.capability_tags
    assert merged.confidence > base.confidence


def test_merge_llm_rejects_invalid_values(llama_index_project: dict[str, Any]) -> None:
    base = extract_by_rules(llama_index_project)
    merged = merge_llm_result(
        base,
        {
            "capability_tags": [],
            "team_fit": "gigantic-team",       # 非法枚举
            "setup_complexity": 99,             # 越界
            "ops_burden": "not a number",       # 类型错
            "capability_summary": "",
        },
    )
    assert merged.team_fit in ("solo", "small-team", "any")
    assert 1 <= merged.setup_complexity <= 5
    assert 1 <= merged.ops_burden <= 5


def test_merge_llm_normalizes_small_to_small_team(llama_index_project: dict[str, Any]) -> None:
    base = extract_by_rules(llama_index_project)
    merged = merge_llm_result(base, {"team_fit": "small", "capability_summary": "x" * 20})
    assert merged.team_fit == "small-team"


# ═══════════════════════════════════════════════════
# 内容指纹（增量标注降本）
# ═══════════════════════════════════════════════════


def test_fingerprint_stable_and_sensitive(llama_index_project: dict[str, Any]) -> None:
    first = source_fingerprint(llama_index_project)
    assert first == source_fingerprint(dict(llama_index_project))
    changed = source_fingerprint({**llama_index_project, "description": "totally different"})
    assert changed != first
    # stars 变化不该触发重新标注 —— 它不影响能力语义
    same = source_fingerprint({**llama_index_project, "stars": 999999})
    assert same == first
