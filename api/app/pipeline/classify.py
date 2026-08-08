"""仓库类型识别（4.7）与 AI 相关识别（4.6 五路信号）。

纯规则实现，不调 LLM：这两件事本质是模式匹配，规则又快又免费又可解释，
而且能在采集当时立刻算出来（对应 4.3"第一层：规则提取，即时可用"）。
"""
from __future__ import annotations

import re
from typing import Any, Sequence

from app.config import get_rules

# ═══════════════════════════════════════════════════
# 4.7 仓库类型识别（repo_kind）
# ═══════════════════════════════════════════════════

# 有这些文件 → 是可运行的软件
BUILD_FILES = (
    "package.json",
    "cargo.toml",
    "go.mod",
    "setup.py",
    "pyproject.toml",
    "makefile",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "cmakelists.txt",
    "gemfile",
    "composer.json",
    "mix.exs",
    "dockerfile",
    "requirements.txt",
    "pubspec.yaml",
    "build.sbt",
    "deno.json",
    "bun.lockb",
)

_LIST_NAME = re.compile(r"awesome|(^|[-_/])list($|[-_])|curated|resources|collection", re.I)
_TUTORIAL_NAME = re.compile(
    r"interview|roadmap|tutorial|course|learn|guide|cookbook|"
    r"exercises|katas|examples?$|bootcamp|study|notes|cheat[-_]?sheet|101$",
    re.I,
)
_TUTORIAL_TOPIC = {
    "tutorial", "tutorials", "learning", "course", "courses", "education",
    "study", "roadmap", "interview", "interview-questions", "cheatsheet",
    "教程", "学习",
}
_LIST_TOPIC = {"awesome", "awesome-list", "curated-list", "list", "resources", "collection"}
_DOCS_NAME = re.compile(r"docs?$|documentation|handbook|wiki|blog|website|book", re.I)
_DOCS_TOPIC = {"documentation", "docs", "book", "ebook", "blog"}
_DATASET_NAME = re.compile(r"dataset|datasets|corpus|benchmark[-_]?data", re.I)
# 注意不含裸 "data"：像 llama_index 这种打了 topic "data" 的软件项目会被误判成数据集
_DATASET_TOPIC = {"dataset", "datasets", "corpus", "open-data", "public-dataset"}
_CONFIG_NAME = re.compile(r"dotfiles|(^|[-_/])config($|[-_])|configs|settings|nvim$|vimrc", re.I)
_CONFIG_TOPIC = {"dotfiles", "config", "configuration"}


def detect_repo_kind(
    full_name: str,
    description: str | None,
    topics: Sequence[str],
    root_files: Sequence[str] | None = None,
    language: str | None = None,
    markdown_ratio: float | None = None,
) -> tuple[str, float]:
    """返回 (repo_kind, confidence)。

    判定顺序反映需求文档的信号强度：构建文件是最硬的证据（有 go.mod 就是能跑的
    软件），名称/topic 是次强，markdown 占比只在没有构建文件时才有意义。
    """
    rules = get_rules()
    default_kind = rules.get("repo_kind.default_when_unclear", "software")

    name_part = full_name.split("/")[-1] if "/" in full_name else full_name
    topic_set = {t.lower() for t in (topics or [])}
    files = {f.lower() for f in (root_files or [])}
    has_build_file = bool(files & set(BUILD_FILES))

    # 1) 构建文件 → software（最强信号）
    if has_build_file:
        # 但名字里明确写了 awesome/tutorial 的，构建文件往往只是个站点生成器
        if _LIST_NAME.search(name_part) and not files & {"go.mod", "cargo.toml", "setup.py"}:
            return "list", 0.75
        if _TUTORIAL_NAME.search(name_part) and topic_set & _TUTORIAL_TOPIC:
            return "tutorial", 0.7
        return "software", 0.95

    # 2) 清单类
    if topic_set & _LIST_TOPIC:
        return "list", 0.9
    if _LIST_NAME.search(name_part):
        return "list", 0.85

    # 3) 教程类
    if topic_set & _TUTORIAL_TOPIC:
        return "tutorial", 0.85
    if _TUTORIAL_NAME.search(name_part):
        return "tutorial", 0.8

    # 4) 数据集：需要名称或强 topic 命中，且没有构建文件
    if topic_set & _DATASET_TOPIC or _DATASET_NAME.search(name_part):
        return "dataset", 0.8

    # 5) 配置
    if topic_set & _CONFIG_TOPIC or _CONFIG_NAME.search(name_part):
        return "config", 0.8

    # 6) 文档：内容 >80% 是 markdown 且没有构建文件
    if markdown_ratio is not None and markdown_ratio > 0.8:
        return "docs", 0.85
    if topic_set & _DOCS_TOPIC or _DOCS_NAME.search(name_part):
        return "docs", 0.7
    if language is None and files and not has_build_file:
        return "docs", 0.6

    return default_kind, 0.4


# ═══════════════════════════════════════════════════
# 4.6 AI 相关识别（五路信号）
# ═══════════════════════════════════════════════════

AI_TOPICS = {
    "ai", "artificial-intelligence", "machine-learning", "ml", "deep-learning",
    "neural-network", "neural-networks", "llm", "llms", "large-language-models",
    "nlp", "natural-language-processing", "computer-vision", "cv",
    "generative-ai", "genai", "gpt", "chatgpt", "transformer", "transformers",
    "diffusion", "stable-diffusion", "rag", "embeddings", "vector-database",
    "agents", "ai-agents", "llmops", "mlops", "speech-recognition", "tts",
    "asr", "reinforcement-learning", "pytorch", "tensorflow", "fine-tuning",
    "text-to-image", "text-to-speech", "multimodal", "openai", "langchain",
    "prompt-engineering", "semantic-search", "image-generation",
}

AI_NAME_PATTERN = re.compile(
    r"(^|[-_])(ai|ml|llm|gpt|nlp|cv|rag|agent|agents)($|[-_])"
    r"|transformer|diffusion|yolo|whisper|llama|bert|clip|stable[-_]?diffusion"
    r"|langchain|langgraph|autogen|deepseek|qwen|mistral|embedding|vllm"
    r"|neural|tensor|torch|chatbot|copilot|prompt",
    re.I,
)

AI_DEPENDENCIES = {
    "torch", "pytorch", "tensorflow", "jax", "flax", "transformers", "diffusers",
    "langchain", "langchain-core", "langgraph", "llama-index", "llama_index",
    "vllm", "sentence-transformers", "openai", "anthropic", "dashscope",
    "onnxruntime", "keras", "scikit-learn", "sklearn", "xgboost", "lightgbm",
    "accelerate", "peft", "trl", "datasets", "tokenizers", "chromadb",
    "pinecone-client", "qdrant-client", "weaviate-client", "faiss-cpu", "faiss-gpu",
    "ollama", "litellm", "haystack-ai", "opencv-python", "ultralytics",
    "whisper", "openai-whisper", "timm", "spacy", "nltk", "gradio", "streamlit",
}

AI_DESC_PATTERN = re.compile(
    r"\b(ai|ml|llm|llms|nlp|rag|gpt|agent|agents)\b"
    r"|artificial intelligence|machine learning|deep learning|neural"
    r"|generative|inference|embedding|transformer|diffusion|fine[- ]?tun"
    r"|large language model|vector search|semantic search|人工智能|机器学习|大模型|深度学习",
    re.I,
)

AI_ORGS = {
    "huggingface", "openai", "meta-llama", "facebookresearch", "stability-ai",
    "google-research", "google-deepmind", "deepmind", "microsoft", "nvidia",
    "anthropics", "mistralai", "qwenlm", "deepseek-ai", "langchain-ai",
    "run-llama", "vllm-project", "ollama", "ggml-org", "ggerganov",
    "modelscope", "pytorch", "tensorflow", "keras-team", "explosion",
    "ultralytics", "comfyanonymous", "invoke-ai", "lm-sys", "eleutherai",
    "allenai", "nomic-ai", "unslothai", "axolotl-ai-cloud",
}

# AI 子分类：(分类名, 关键词集合)。取命中最多的一个。
AI_CATEGORY_KEYWORDS: list[tuple[str, set[str]]] = [
    ("rag", {"rag", "retrieval-augmented", "retrieval augmented", "knowledge-base",
             "vector-search", "semantic-search", "document-qa", "embedding",
             "vector-database", "vectordb", "llama-index", "haystack"}),
    ("agent", {"agent", "agents", "agentic", "autonomous", "multi-agent", "tool-use",
               "autogen", "crewai", "langgraph", "workflow-agent", "mcp"}),
    ("llm", {"llm", "llms", "large-language-model", "gpt", "chatgpt", "chatbot",
             "llama", "qwen", "mistral", "instruction-tuning", "prompt",
             "language-model", "openai"}),
    ("generative", {"generative", "text-to-image", "image-generation", "diffusion",
                    "stable-diffusion", "midjourney", "comfyui", "text-to-video",
                    "image-editing", "gan", "sora"}),
    ("training", {"training", "train", "fine-tuning", "finetune", "finetuning",
                  "pretraining", "lora", "peft", "rlhf", "distillation", "sft",
                  "reinforcement-learning"}),
    ("inference", {"inference", "serving", "quantization", "gguf", "onnx", "tensorrt",
                   "vllm", "llama-cpp", "ollama", "runtime", "kv-cache",
                   "inference-engine", "local-llm"}),
    ("mlops", {"mlops", "llmops", "experiment-tracking", "model-registry",
               "feature-store", "observability", "evaluation", "monitoring",
               "mlflow", "wandb", "kubeflow", "pipeline-orchestration"}),
    ("cv", {"computer-vision", "cv", "image", "object-detection", "segmentation",
            "yolo", "opencv", "ocr", "face-recognition", "pose-estimation",
            "image-classification", "视觉"}),
    ("nlp", {"nlp", "natural-language-processing", "text-classification", "ner",
             "named-entity", "sentiment", "tokenizer", "translation", "spacy",
             "summarization", "text-mining"}),
    ("speech", {"speech", "speech-recognition", "asr", "tts", "text-to-speech",
                "voice", "whisper", "audio", "speech-synthesis", "voice-cloning"}),
    ("multimodal", {"multimodal", "vision-language", "vlm", "clip", "image-text",
                    "video-understanding", "any-to-any", "omni"}),
    ("ml-framework", {"ml-framework", "deep-learning-framework", "tensor", "autograd",
                      "pytorch", "tensorflow", "jax", "keras", "mxnet", "paddle",
                      "scikit-learn", "gradient-descent"}),
    ("ai-tool", {"ai-tool", "copilot", "code-assistant", "code-generation",
                 "ai-app", "playground", "gradio", "streamlit", "ui", "desktop-app",
                 "browser-extension", "cli-tool"}),
]


def detect_ai(
    full_name: str,
    description: str | None,
    topics: Sequence[str],
    dependencies: Sequence[str] | None = None,
    readme_excerpt: str | None = None,
) -> tuple[bool, str | None, float, list[str]]:
    """五路信号投票。返回 (is_ai_related, ai_category, confidence, 命中信号列表)。

    置信度设计：单路信号最多给 0.45（不足阈值 0.7），必须至少两路命中才算 AI，
    避免"名字里有 ml 就当 AI 项目"这类误判。组织信号权重最高，因为
    huggingface/openai 这类组织下的仓库几乎必然是 AI 相关。
    """
    rules = get_rules()
    if not rules.get("ai_detection.enabled", True):
        return False, None, 0.0, []

    owner = full_name.split("/")[0].lower() if "/" in full_name else ""
    name_part = full_name.split("/")[-1] if "/" in full_name else full_name
    topic_set = {t.lower() for t in (topics or [])}
    dep_set = {d.lower().split("[")[0].strip() for d in (dependencies or [])}
    desc = description or ""

    signals: list[str] = []
    score = 0.0

    if topic_set & AI_TOPICS:
        signals.append("topic")
        score += 0.40
    if AI_NAME_PATTERN.search(name_part):
        signals.append("name")
        score += 0.25
    matched_deps = dep_set & AI_DEPENDENCIES
    if matched_deps:
        signals.append("dependency")
        # 同时依赖 torch 和 transformers 这种组合，比只命中一个包强得多：
        # 单个包可能只是顺手用了个工具，多个 AI 框架基本可以定性
        score += 0.50 if len(matched_deps) >= 2 else 0.40
    if AI_DESC_PATTERN.search(desc):
        signals.append("description")
        score += 0.25
    if owner in AI_ORGS:
        signals.append("org")
        score += 0.45

    confidence = min(score, 1.0)
    threshold = float(rules.get("ai_detection.confidence_threshold", 0.7))
    is_ai = confidence >= threshold

    if not is_ai:
        return False, None, round(confidence, 3), signals

    category = classify_ai_category(name_part, desc, topic_set, dep_set, readme_excerpt)
    return True, category, round(confidence, 3), signals


def classify_ai_category(
    name: str,
    description: str,
    topics: set[str],
    dependencies: set[str],
    readme_excerpt: str | None = None,
) -> str:
    """取最强匹配的一个子分类（需求文档 4.6："取最强匹配一个"）。"""
    allowed = set(get_rules().get("ai_detection.categories") or [])
    # topics 是作者主动打的标签，可信度高于正文，给 3 倍权重
    haystack_weighted = [
        (" ".join(topics), 3.0),
        (name.lower().replace("_", "-"), 2.0),
        (description.lower(), 1.5),
        (" ".join(dependencies), 1.5),
        ((readme_excerpt or "")[:1500].lower(), 0.5),
    ]

    best_category, best_score = "ai-tool", 0.0
    for category, keywords in AI_CATEGORY_KEYWORDS:
        if allowed and category not in allowed:
            continue
        score = 0.0
        for text, weight in haystack_weighted:
            if not text:
                continue
            score += weight * sum(1 for kw in keywords if kw in text)
        if score > best_score:
            best_category, best_score = category, score

    return best_category


# ═══════════════════════════════════════════════════
# README 质量特征（3.2 文档字段）
# ═══════════════════════════════════════════════════

# README 里的小标题常带 emoji / 数字 / 粗体装饰（"## 🔧 Installation"、"## 1. Quick Start"、
# "## **Usage**"），所以关键词前要允许一段非字母的装饰前缀，否则大量项目会被误判为
# "没有使用说明"而卡在第二层硬门槛上。
_HEADING_PREFIX = r"^#{1,4}[ \t]*(?:[^\w\n]|\d+[\.、)]?)*[ \t]*\**[ \t]*"

_USAGE_PATTERN = re.compile(
    _HEADING_PREFIX
    + r"(usage|using|use it|使用|快速开始|快速上手|quick\s*start|quickstart|"
    r"getting\s*started|get\s*started|installation|install|setup|"
    r"how\s*to\s*use|how\s*it\s*works|上手|安装|部署|入门|使用方法|开始使用|"
    r"try\s*it|运行|运行方式|example|examples|demo)",
    re.I | re.M,
)
_USAGE_INLINE = re.compile(
    r"\b(pip install|pipx install|uv add|uv pip install|npm install|npm i |yarn add|pnpm add|"
    r"go get|go install|cargo add|cargo install|docker run|docker compose up|docker-compose up|"
    r"brew install|apt install|apt-get install|winget install|choco install|"
    r"git clone|curl -fsSL|curl -sSL|wget -q|make install|helm install|"
    r"kubectl apply|gem install|composer require|dotnet add|mvn install|npx )",
    re.I,
)
_CODE_BLOCK = re.compile(r"```[\s\S]{10,}?```|^(?: {4}|\t)\S.*$", re.M)
_API_CONFIG_PATTERN = re.compile(
    _HEADING_PREFIX
    + r"(api|api\s*reference|configuration|config|options|parameters|"
    r"environment\s*variables|env\s*vars|settings|cli|flags|"
    r"命令行|配置|参数|接口|选项)",
    re.I | re.M,
)
_DEPRECATION_PATTERN = re.compile(
    r"\b(deprecated|no longer maintained|not maintained|unmaintained|"
    r"this (project|repo|repository) is (now )?archived|"
    r"end[- ]of[- ]life|discontinued|abandoned|"
    r"looking for (a )?maintainer|seeking maintainers?|"
    r"use .{1,60} instead|superseded by|"
    r"已停止维护|不再维护|已废弃|停止更新)\b",
    re.I,
)


def analyze_readme(readme: str | None) -> dict[str, Any]:
    """提取 3.2 节的 README 文档质量字段。"""
    if not readme:
        return {
            "readme_length": 0,
            "readme_has_usage": False,
            "readme_has_code_examples": False,
            "readme_has_api_or_config": False,
            "has_deprecation_note": False,
        }

    # 只在前 2000 字里找废弃声明：真正废弃的项目会在最顶上写大字告示，
    # 正文中间出现的 "deprecated" 通常是在说某个旧 API 而不是整个项目
    head = readme[:2000]

    return {
        "readme_length": len(readme),
        "readme_has_usage": bool(_USAGE_PATTERN.search(readme) or _USAGE_INLINE.search(readme)),
        "readme_has_code_examples": bool(_CODE_BLOCK.search(readme)),
        "readme_has_api_or_config": bool(_API_CONFIG_PATTERN.search(readme)),
        "has_deprecation_note": bool(_DEPRECATION_PATTERN.search(head)),
    }
