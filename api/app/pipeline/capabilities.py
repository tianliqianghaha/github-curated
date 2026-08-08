"""能力画像生成：规则层 + LLM 层 + Embedding（需求文档 4.2 / 4.3 / 4.5）。

三层叠加，逐层增强而非互斥：
  第一层 规则提取 —— topics/README/依赖/repo_kind/语言 → 标签，即时可用、零成本
  第二层 LLM 标注 —— 覆盖规则漏掉的语义，生成 capability_summary
  第三层 人工校准 —— Top 200 由编辑审核（reviewed 字段标记，LLM 不覆盖已审核的）

规则层永远先跑，LLM 层在其之上合并。这样即使 LLM 完全不可用，每个项目
依然有可用的能力标签，/explore 的能力维度筛选不会开天窗。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from app.config import get_rules, get_settings, model_for
from app.llm.client import LLMUnavailable, get_llm
from app.llm.embeddings import build_embedding_text, embed_texts
from app.llm.prompts import capability_prompt

log = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════
# 规则层：topic → 能力标签
# ═══════════════════════════════════════════════════
TOPIC_TO_CAPABILITY: dict[str, list[str]] = {
    # AI / LLM
    "llm": ["llm"], "llms": ["llm"], "large-language-models": ["llm"],
    "chatgpt": ["llm", "chatbot"], "gpt": ["llm"], "openai": ["llm"],
    "rag": ["rag", "vector-search"], "retrieval-augmented-generation": ["rag"],
    "embeddings": ["embedding", "vector-search"],
    "vector-database": ["vector-search", "database"], "vector-search": ["vector-search"],
    "semantic-search": ["semantic-search", "vector-search"],
    "ai-agents": ["agent"], "agents": ["agent"], "autonomous-agents": ["agent"],
    "prompt-engineering": ["prompt-engineering"],
    "fine-tuning": ["fine-tuning", "training"], "lora": ["fine-tuning"],
    "machine-learning": ["machine-learning"], "deep-learning": ["deep-learning"],
    "neural-network": ["deep-learning"], "pytorch": ["deep-learning"],
    "tensorflow": ["deep-learning"], "transformers": ["deep-learning", "nlp"],
    "computer-vision": ["computer-vision"], "object-detection": ["computer-vision"],
    "image-segmentation": ["computer-vision"], "ocr": ["ocr", "computer-vision"],
    "nlp": ["nlp"], "natural-language-processing": ["nlp"],
    "speech-recognition": ["speech-to-text"], "tts": ["text-to-speech"],
    "text-to-speech": ["text-to-speech"], "stt": ["speech-to-text"],
    "stable-diffusion": ["image-generation"], "text-to-image": ["image-generation"],
    "image-generation": ["image-generation"], "diffusion": ["image-generation"],
    "mlops": ["mlops"], "llmops": ["mlops"], "model-serving": ["model-serving"],
    "inference": ["inference"], "quantization": ["quantization", "inference"],
    "reinforcement-learning": ["reinforcement-learning"],
    "multimodal": ["multimodal"], "mcp": ["mcp", "agent"],
    # Web
    "web-framework": ["web-framework"], "framework": ["web-framework"],
    "rest-api": ["rest-api"], "api": ["rest-api"], "graphql": ["graphql", "rest-api"],
    "grpc": ["grpc", "rpc"], "websocket": ["websocket", "realtime"],
    "http-server": ["http-server"], "http": ["http-server"],
    "api-gateway": ["api-gateway"], "reverse-proxy": ["reverse-proxy", "api-gateway"],
    "load-balancer": ["load-balancing"], "microservices": ["microservices"],
    "serverless": ["serverless"], "ssr": ["server-side-rendering"],
    "react": ["ui-framework", "frontend"], "vue": ["ui-framework", "frontend"],
    "svelte": ["ui-framework", "frontend"], "angular": ["ui-framework", "frontend"],
    "frontend": ["frontend"], "ui": ["ui-framework"], "component-library": ["ui-framework"],
    "css": ["styling"], "tailwindcss": ["styling"], "design-system": ["ui-framework"],
    # Data
    "database": ["database"], "sql": ["database", "sql"], "nosql": ["database", "nosql"],
    "postgresql": ["database", "sql"], "mysql": ["database", "sql"],
    "orm": ["orm", "database"], "migration": ["database-migration"],
    "redis": ["caching", "key-value-store"], "caching": ["caching"],
    "etl": ["etl", "data-pipeline"], "data-engineering": ["data-pipeline"],
    "data-pipeline": ["data-pipeline"], "airflow": ["workflow-orchestration"],
    "workflow": ["workflow-orchestration"], "workflow-engine": ["workflow-orchestration"],
    "stream-processing": ["stream-processing"], "kafka": ["message-queue", "stream-processing"],
    "message-queue": ["message-queue"], "rabbitmq": ["message-queue"],
    "data-visualization": ["data-visualization"], "analytics": ["analytics"],
    "search-engine": ["full-text-search"], "elasticsearch": ["full-text-search"],
    "full-text-search": ["full-text-search"], "olap": ["analytics", "database"],
    "time-series": ["time-series", "database"], "data-warehouse": ["data-warehouse"],
    "object-storage": ["object-storage"], "s3": ["object-storage"],
    # DevOps
    "kubernetes": ["kubernetes"], "k8s": ["kubernetes"], "docker": ["containerization"],
    "container": ["containerization"], "containers": ["containerization"],
    "ci-cd": ["ci-cd"], "cicd": ["ci-cd"], "continuous-integration": ["ci-cd"],
    "devops": ["devops"], "gitops": ["gitops", "ci-cd"],
    "infrastructure-as-code": ["infrastructure-as-code"], "terraform": ["infrastructure-as-code"],
    "ansible": ["configuration-management"], "provisioning": ["infrastructure-as-code"],
    "monitoring": ["monitoring"], "observability": ["observability", "monitoring"],
    "logging": ["logging", "observability"], "tracing": ["tracing", "observability"],
    "metrics": ["metrics", "monitoring"], "prometheus": ["monitoring", "metrics"],
    "alerting": ["alerting", "monitoring"], "apm": ["observability"],
    "service-mesh": ["service-mesh"], "deployment": ["deployment"],
    "self-hosted": ["self-hosted"], "paas": ["deployment"],
    "backup": ["backup"], "high-availability": ["high-availability"],
    # 安全
    "security": ["security"], "authentication": ["authentication"],
    "oauth": ["authentication", "oauth"], "oauth2": ["authentication", "oauth"],
    "sso": ["authentication", "sso"], "authorization": ["authorization"],
    "rbac": ["authorization"], "jwt": ["authentication"],
    "encryption": ["encryption"], "cryptography": ["encryption"],
    "secrets-management": ["secrets-management"], "vault": ["secrets-management"],
    "vulnerability-scanner": ["vulnerability-scanning"], "sast": ["vulnerability-scanning"],
    "penetration-testing": ["security-testing"], "pentesting": ["security-testing"],
    "firewall": ["network-security"], "vpn": ["vpn", "network-security"],
    "waf": ["network-security"], "zero-trust": ["security"],
    # 移动 / 桌面
    "android": ["mobile-development", "android"], "ios": ["mobile-development", "ios"],
    "flutter": ["mobile-development", "cross-platform"],
    "react-native": ["mobile-development", "cross-platform"],
    "cross-platform": ["cross-platform"], "electron": ["desktop-app", "cross-platform"],
    "desktop": ["desktop-app"], "tauri": ["desktop-app", "cross-platform"],
    # 工具
    "cli": ["cli-tool"], "command-line": ["cli-tool"], "terminal": ["cli-tool"],
    "editor": ["editor"], "vim": ["editor"], "neovim": ["editor"], "vscode": ["editor"],
    "ide": ["editor"], "linter": ["linting"], "formatter": ["code-formatting"],
    "static-analysis": ["static-analysis"], "testing": ["testing"],
    "test-automation": ["testing"], "e2e-testing": ["testing"],
    "benchmark": ["benchmarking"], "profiling": ["profiling"],
    "debugging": ["debugging"], "code-generation": ["code-generation"],
    "compiler": ["compiler"], "parser": ["parsing"], "transpiler": ["compiler"],
    "build-tool": ["build-tool"], "bundler": ["build-tool"],
    "package-manager": ["package-management"], "dependency-management": ["package-management"],
    "documentation": ["documentation"], "static-site-generator": ["static-site-generator"],
    "automation": ["automation"], "scraper": ["web-scraping"],
    "web-scraping": ["web-scraping"], "crawler": ["web-scraping"],
    "browser-automation": ["browser-automation"], "game-engine": ["game-engine"],
    "blockchain": ["blockchain"], "iot": ["iot"], "embedded": ["embedded"],
    "low-code": ["low-code"], "no-code": ["low-code"],
    # 学习类
    "awesome": ["curated-list"], "awesome-list": ["curated-list"],
    "curated-list": ["curated-list"], "resources": ["curated-list"],
    "tutorial": ["learning"], "learning": ["learning"], "course": ["learning"],
    "education": ["learning"], "roadmap": ["learning", "roadmap"],
    "interview": ["interview-prep", "learning"],
    "interview-questions": ["interview-prep"], "cheatsheet": ["cheatsheet"],
    "algorithms": ["algorithms", "learning"], "leetcode": ["interview-prep"],
    "book": ["learning"], "examples": ["learning"], "boilerplate": ["boilerplate"],
    "template": ["boilerplate"], "starter": ["boilerplate"],
}

# 依赖 → 能力（4.3"依赖 chromadb → 向量搜索"）
DEPENDENCY_TO_CAPABILITY: dict[str, list[str]] = {
    "chromadb": ["vector-search", "rag"], "qdrant-client": ["vector-search"],
    "pinecone-client": ["vector-search"], "weaviate-client": ["vector-search"],
    "faiss-cpu": ["vector-search"], "faiss-gpu": ["vector-search"],
    "milvus": ["vector-search"], "pgvector": ["vector-search"], "lancedb": ["vector-search"],
    "langchain": ["llm-orchestration", "llm"], "langchain-core": ["llm-orchestration"],
    "langgraph": ["agent", "llm-orchestration"], "llama-index": ["rag", "llm-orchestration"],
    "llama_index": ["rag"], "haystack-ai": ["rag"], "litellm": ["llm"],
    "openai": ["llm"], "anthropic": ["llm"], "dashscope": ["llm"], "ollama": ["llm", "inference"],
    "transformers": ["deep-learning", "nlp"], "diffusers": ["image-generation"],
    "torch": ["deep-learning"], "tensorflow": ["deep-learning"], "jax": ["deep-learning"],
    "vllm": ["inference", "model-serving"], "onnxruntime": ["inference"],
    "sentence-transformers": ["embedding"], "peft": ["fine-tuning"], "trl": ["fine-tuning"],
    "opencv-python": ["computer-vision"], "ultralytics": ["computer-vision"],
    "spacy": ["nlp"], "nltk": ["nlp"], "openai-whisper": ["speech-to-text"],
    "scikit-learn": ["machine-learning"], "xgboost": ["machine-learning"],
    "fastapi": ["rest-api", "web-framework"], "flask": ["web-framework"],
    "django": ["web-framework"], "express": ["web-framework"], "next": ["web-framework", "frontend"],
    "gin-gonic/gin": ["web-framework"], "axum": ["web-framework"], "actix-web": ["web-framework"],
    "sqlalchemy": ["orm", "database"], "prisma": ["orm", "database"],
    "psycopg2": ["database"], "psycopg": ["database"], "asyncpg": ["database"],
    "redis": ["caching"], "celery": ["task-queue"], "rq": ["task-queue"],
    "kafka-python": ["message-queue"], "pika": ["message-queue"],
    "elasticsearch": ["full-text-search"], "meilisearch": ["full-text-search"],
    "prometheus-client": ["monitoring"], "opentelemetry-api": ["observability"],
    "kubernetes": ["kubernetes"], "docker": ["containerization"],
    "boto3": ["object-storage"], "minio": ["object-storage"],
    "gradio": ["ui-framework"], "streamlit": ["ui-framework"],
    "pandas": ["data-processing"], "polars": ["data-processing"], "duckdb": ["analytics"],
    "pyspark": ["big-data", "data-pipeline"], "dbt-core": ["etl"],
    "playwright": ["browser-automation", "testing"], "selenium": ["browser-automation"],
    "pytest": ["testing"], "jest": ["testing"],
}

# README 关键词 → 能力（正则匹配正文）
README_PATTERNS: list[tuple[str, list[str]]] = [
    (r"\bself[- ]?host(ed|ing)?\b|私有化部署|本地部署", ["self-hosted"]),
    (r"\bdocker[- ]compose\b|\bhelm chart\b|\bkubernetes\b|\bk8s\b", ["containerization"]),
    (r"\bopenapi\b|\bswagger\b|\brest(ful)? api\b", ["rest-api"]),
    (r"\bwebhook", ["webhook"]),
    (r"\bplugin (system|architecture)\b|\bextensib(le|ility)\b", ["plugin-system"]),
    (r"\bmulti[- ]tenan(t|cy)\b", ["multi-tenancy"]),
    (r"\breal[- ]?time\b|\bstreaming\b", ["realtime"]),
    (r"\bzero[- ]config\b|\bzero[- ]dependency\b", ["zero-config"]),
    (r"\bdrop[- ]in replacement\b|\bcompatible with\b", ["drop-in-replacement"]),
    (r"\bmigration guide\b|\bmigrate from\b", ["migration"]),
    (r"\bbenchmark", ["benchmarking"]),
    (r"\bgpu\b|\bcuda\b", ["gpu-acceleration"]),
    (r"\boffline\b|\bair[- ]gapped\b|\bno internet\b", ["offline-capable"]),
    (r"\bopen[- ]?ai[- ]compatible\b|\bopenai api compatible\b", ["openai-compatible"]),
    (r"\bmcp server\b|\bmodel context protocol\b", ["mcp"]),
]

# repo_kind → 适用场景
KIND_TO_USE_CASES: dict[str, list[str]] = {
    "list": ["technology-discovery", "learning"],
    "tutorial": ["learning", "skill-development"],
    "docs": ["learning", "reference"],
    "dataset": ["model-training", "research"],
    "config": ["dev-environment-setup"],
}

# 能力标签 → 典型使用场景
CAPABILITY_TO_USE_CASES: dict[str, list[str]] = {
    "rag": ["enterprise-knowledge-base", "document-search", "qa-system"],
    "vector-search": ["semantic-search-engine", "recommendation-system"],
    "llm": ["chatbot", "ai-assistant", "content-generation"],
    "agent": ["task-automation", "ai-workflow"],
    "chatbot": ["customer-support", "chatbot"],
    "llm-orchestration": ["ai-application-development"],
    "inference": ["local-ai", "model-deployment"],
    "model-serving": ["model-deployment", "ai-infrastructure"],
    "fine-tuning": ["model-customization"],
    "image-generation": ["creative-content", "design-automation"],
    "speech-to-text": ["transcription", "voice-interface"],
    "text-to-speech": ["voice-interface", "accessibility"],
    "computer-vision": ["image-analysis", "quality-inspection"],
    "ocr": ["document-digitization"],
    "web-framework": ["web-service", "api-backend"],
    "rest-api": ["api-backend", "system-integration"],
    "api-gateway": ["microservice-deployment", "traffic-management"],
    "microservices": ["microservice-deployment"],
    "ui-framework": ["web-frontend", "internal-tools"],
    "frontend": ["web-frontend"],
    "database": ["data-storage"], "sql": ["data-storage"],
    "caching": ["performance-optimization"],
    "etl": ["data-pipeline", "data-integration"],
    "data-pipeline": ["data-pipeline", "data-warehouse-loading"],
    "workflow-orchestration": ["batch-job-scheduling", "data-pipeline"],
    "stream-processing": ["realtime-analytics", "event-driven-architecture"],
    "message-queue": ["event-driven-architecture", "async-processing"],
    "full-text-search": ["site-search", "log-search"],
    "analytics": ["business-intelligence", "realtime-analytics"],
    "data-visualization": ["business-intelligence", "dashboards"],
    "kubernetes": ["container-orchestration", "microservice-deployment"],
    "containerization": ["microservice-deployment", "dev-environment-setup"],
    "ci-cd": ["automated-deployment", "release-management"],
    "infrastructure-as-code": ["infrastructure-provisioning"],
    "monitoring": ["production-monitoring", "incident-response"],
    "observability": ["production-monitoring", "troubleshooting"],
    "logging": ["log-management", "troubleshooting"],
    "authentication": ["user-authentication", "sso-integration"],
    "authorization": ["access-control"],
    "secrets-management": ["credential-management", "compliance"],
    "vulnerability-scanning": ["security-audit", "compliance"],
    "mobile-development": ["mobile-app"],
    "cross-platform": ["mobile-app", "desktop-app"],
    "desktop-app": ["desktop-app"],
    "cli-tool": ["developer-tooling", "automation"],
    "editor": ["developer-tooling"],
    "testing": ["quality-assurance", "ci-cd-integration"],
    "web-scraping": ["data-collection", "market-research"],
    "browser-automation": ["e2e-testing", "data-collection"],
    "static-site-generator": ["documentation-site", "blog"],
    "documentation": ["documentation-site"],
    "curated-list": ["technology-discovery"],
    "learning": ["skill-development"],
    "interview-prep": ["job-preparation"],
    "cheatsheet": ["quick-reference"],
    "boilerplate": ["project-scaffolding"],
    "self-hosted": ["private-deployment"],
    "low-code": ["rapid-prototyping"],
}

# 语言 → 技术栈标签
LANGUAGE_TO_STACK: dict[str, list[str]] = {
    "Python": ["python"], "Go": ["go"], "Rust": ["rust"],
    "JavaScript": ["javascript"], "TypeScript": ["typescript"],
    "Java": ["java"], "Kotlin": ["kotlin", "jvm"], "Scala": ["scala", "jvm"],
    "C++": ["cpp"], "C": ["c"], "C#": ["csharp", "dotnet"],
    "Ruby": ["ruby"], "PHP": ["php"], "Swift": ["swift"], "Dart": ["dart"],
    "Elixir": ["elixir"], "Zig": ["zig"], "Lua": ["lua"], "Shell": ["shell"],
    "HCL": ["terraform"], "Jupyter Notebook": ["python", "notebook"], "Vue": ["vue"],
}

# 依赖 → 技术栈标签
DEPENDENCY_TO_STACK: dict[str, list[str]] = {
    "torch": ["pytorch"], "tensorflow": ["tensorflow"], "jax": ["jax"],
    "react": ["react"], "vue": ["vue"], "next": ["nextjs"], "svelte": ["svelte"],
    "fastapi": ["fastapi"], "django": ["django"], "flask": ["flask"],
    "express": ["express"], "tailwindcss": ["tailwind"],
    "kubernetes": ["k8s"], "docker": ["docker"], "terraform": ["terraform"],
    "postgresql": ["postgres"], "psycopg2": ["postgres"], "asyncpg": ["postgres"],
    "redis": ["redis"], "mongodb": ["mongodb"], "sqlite3": ["sqlite"],
    "kafka-python": ["kafka"], "celery": ["celery"], "grpcio": ["grpc"],
}


# 未收录 topic 的兜底噪音过滤。
# 能力标签回答的是"能帮用户做什么"，而 GitHub topic 里混着大量模型名、厂商名、
# 语言名、纯营销词——把它们当能力标签会污染标签交集匹配（用户搜 rag 却因为
# "gemma3" 这种标签排到前面），也让前端的能力筛选面板全是无意义选项。
_TOPIC_NOISE_EXACT = frozenset(
    {
        # 模型 / 厂商名
        "gpt", "gpt3", "gpt4", "gpt-4", "gpt4o", "chatgpt", "llama", "llama2", "llama3",
        "llama4", "gemma", "gemma2", "gemma3", "mistral", "mixtral", "qwen", "qwen2",
        "qwen3", "deepseek", "deepseek-r1", "glm", "yi", "phi", "phi3", "falcon",
        "claude", "gemini", "openai", "anthropic", "huggingface", "ollama", "vicuna",
        "bert", "clip", "sam", "whisper", "sora", "flux", "sdxl", "gpt-oss",
        # 语言 / 运行时（已经在 tech_stack_tags 里了）
        "python", "python3", "golang", "go", "rust", "java", "javascript", "typescript",
        "cpp", "c", "csharp", "ruby", "php", "swift", "kotlin", "scala", "dart",
        "nodejs", "node", "deno", "bun", "elixir", "zig", "lua", "shell", "bash",
        # 平台 / 泛化词
        "linux", "macos", "windows", "ios", "android", "web", "app", "apps",
        "application", "applications", "software", "tool", "tools", "library",
        "framework", "sdk", "api-client", "client", "server", "platform", "engine",
        "opensource", "open-source", "oss", "free", "self-hosted-app",
        "data", "code", "project", "utils", "utilities", "helper", "helpers",
        "awesome-lists", "hacktoberfest", "good-first-issue", "beginner-friendly",
        "developer-tools", "productivity", "misc", "other", "general",
        "cross-platform-app", "modern", "fast", "simple", "lightweight", "minimal",
    }
)
# 一眼就是版本号 / 纯数字 / 单字母的 topic
_TOPIC_NOISE_PATTERN = re.compile(r"^(v?\d+([\.\-]\d+)*|[a-z]|\d+[a-z]?|.*-?\d{1,2}b)$")


def _is_noise_topic(topic: str) -> bool:
    if topic in _TOPIC_NOISE_EXACT or _TOPIC_NOISE_PATTERN.match(topic):
        return True
    # 形如 llama-3-8b / qwen2-7b 的模型规格
    return bool(re.search(r"\d+b$|^\w+-\d+(\.\d+)?$", topic))


@dataclass
class CapabilityProfile:
    repo_id: int
    capability_tags: list[str] = field(default_factory=list)
    use_cases: list[str] = field(default_factory=list)
    tech_stack_tags: list[str] = field(default_factory=list)
    capability_summary: str | None = None
    team_fit: str = "any"
    setup_complexity: int = 3
    ops_burden: int = 3
    generated_by: str = "rule"
    confidence: float = 0.0
    embedding: list[float] | None = None
    embedding_mode: str = "local"

    def as_dict(self) -> dict[str, Any]:
        return {
            "repo_id": self.repo_id,
            "capability_tags": self.capability_tags,
            "use_cases": self.use_cases,
            "tech_stack_tags": self.tech_stack_tags,
            "capability_summary": self.capability_summary,
            "team_fit": self.team_fit,
            "setup_complexity": self.setup_complexity,
            "ops_burden": self.ops_burden,
            "generated_by": self.generated_by,
            "confidence": round(self.confidence, 3),
        }


def _dedupe(items: Sequence[str], limit: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        normalized = (item or "").strip().lower().replace(" ", "-").replace("_", "-")
        normalized = re.sub(r"[^a-z0-9\-]", "", normalized).strip("-")
        if normalized and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
        if len(out) >= limit:
            break
    return out


# ═══════════════════════════════════════════════════
# 4.3 第一层：规则提取
# ═══════════════════════════════════════════════════
def _infer_complexity(
    capability_tags: Sequence[str], repo_kind: str, readme: str | None
) -> tuple[int, int]:
    """从能力标签反推上手难度和运维负担。

    规则依据需求文档 4.4 的定义：
      setup_complexity 1=pip install即用 / 3=需要配置 / 5=需要专业运维
      ops_burden       1=无状态纯库 / 3=需要数据库队列 / 5=分布式集群
    """
    tags = set(capability_tags)

    # 纯学习/清单类项目没有"部署"概念
    if repo_kind in ("list", "tutorial", "docs", "dataset", "config"):
        return 1, 1

    setup = 3
    ops = 2

    # 需要专业运维的重型基础设施
    heavy = {"kubernetes", "service-mesh", "big-data", "data-warehouse", "high-availability",
             "stream-processing", "message-queue", "infrastructure-as-code"}
    if tags & heavy:
        setup, ops = 4, 4
    # 有状态服务
    elif tags & {"database", "vector-search", "full-text-search", "caching", "object-storage",
                 "workflow-orchestration", "monitoring", "observability", "task-queue"}:
        setup, ops = 3, 3
    # 纯库 / CLI / 前端组件：装上就能用
    elif tags & {"cli-tool", "ui-framework", "linting", "code-formatting", "testing",
                 "boilerplate", "static-analysis", "parsing", "compiler", "embedding"}:
        setup, ops = 2, 1

    if "self-hosted" in tags and ops < 3:
        ops = 3
    if tags & {"gpu-acceleration", "model-serving", "fine-tuning", "training"}:
        setup = max(setup, 4)
        ops = max(ops, 3)
    if "zero-config" in tags:
        setup = min(setup, 2)
    if "serverless" in tags:
        ops = min(ops, 2)

    # README 里有一行安装命令说明上手不难
    if readme and re.search(
        r"\b(pip install|npm i(nstall)?|brew install|go install|cargo install|"
        r"npx |uvx |curl -fsSL .{0,80}\| (sh|bash))\b",
        readme[:4000],
        re.I,
    ):
        setup = min(setup, 2)
    # 需要一堆环境变量才能跑起来的，上手不会低于 3
    if readme and len(re.findall(r"^\s*[A-Z][A-Z0-9_]{4,}=", readme[:6000], re.M)) >= 5:
        setup = max(setup, 3)

    return setup, ops


def _infer_team_fit(setup: int, ops: int, contributors: int) -> str:
    """运维负担低 = 小团队也扛得住；重型基础设施标 any（需要专职团队但不排斥）。"""
    if setup <= 2 and ops <= 2:
        return "any" if contributors >= 20 else "solo"
    if setup <= 3 and ops <= 3:
        return "small-team"
    return "any"


def extract_by_rules(project: Mapping[str, Any]) -> CapabilityProfile:
    """规则层：零成本、即时可用。LLM 不可用时这就是最终结果。"""
    repo_id = int(project["repo_id"])
    topics = [t.lower() for t in (project.get("topics") or [])]
    dependencies = [d.lower() for d in (project.get("dependencies") or [])]
    readme = project.get("readme_text") or ""
    repo_kind = project.get("repo_kind") or "software"
    description = project.get("description") or ""

    tags: list[str] = []
    # 收录在词典里的能力 vs 未收录的原始 topic 分开攒：
    # 前者是经过设计的能力语义，必须优先占满标签位；后者只做补位。
    unmapped_topics: list[str] = []
    matched_signals = 0

    # topics → 标签（作者主动打的标签，最可信）
    for topic in topics:
        mapped = TOPIC_TO_CAPABILITY.get(topic)
        if mapped:
            tags.extend(mapped)
            matched_signals += 1
        elif 3 <= len(topic) <= 30 and re.fullmatch(r"[a-z0-9][a-z0-9\-]*", topic):
            if not _is_noise_topic(topic):
                unmapped_topics.append(topic)

    # 依赖 → 标签
    for dep in dependencies:
        mapped = DEPENDENCY_TO_CAPABILITY.get(dep)
        if mapped:
            tags.extend(mapped)
            matched_signals += 1

    # README 正文 → 标签
    haystack = f"{description}\n{readme[:6000]}".lower()
    for pattern, mapped in README_PATTERNS:
        if re.search(pattern, haystack, re.I):
            tags.extend(mapped)
            matched_signals += 1

    # AI 子分类也是一种能力
    if project.get("is_ai_related") and project.get("ai_category"):
        tags.append(str(project["ai_category"]))

    # 学习类项目按 4.4 的规则固定标签
    if repo_kind == "list":
        tags.extend(["curated-list", "learning"])
    elif repo_kind == "tutorial":
        tags.extend(["learning", "cheatsheet"] if "cheat" in haystack else ["learning"])
    elif repo_kind == "docs":
        tags.append("documentation")

    # 词典命中的能力排在前面，未收录 topic 补位（保证 rag 这类核心能力
    # 不会被 "gemma3" 之类的原始 topic 挤出前 10）
    capability_tags = _dedupe(tags + unmapped_topics, 10)

    # 能力标签 → 使用场景
    use_cases: list[str] = []
    for tag in capability_tags:
        use_cases.extend(CAPABILITY_TO_USE_CASES.get(tag, []))
    use_cases.extend(KIND_TO_USE_CASES.get(repo_kind, []))
    use_cases = _dedupe(use_cases, 5)

    # 语言 + 依赖 → 技术栈
    stack: list[str] = list(LANGUAGE_TO_STACK.get(project.get("language") or "", []))
    for dep in dependencies:
        stack.extend(DEPENDENCY_TO_STACK.get(dep, []))
    if re.search(r"\bdocker\b", haystack):
        stack.append("docker")
    if re.search(r"\bkubernetes\b|\bk8s\b|\bhelm\b", haystack):
        stack.append("k8s")
    tech_stack_tags = _dedupe(stack, 8)

    setup, ops = _infer_complexity(capability_tags, repo_kind, readme)
    team_fit = _infer_team_fit(setup, ops, project.get("contributors_count") or 0)

    # 规则层不编造 capability_summary（那是"帮用户做什么"的判断，规则做不到），
    # 只用 description 兜底，让前端有东西可展示
    summary = description.strip()[:200] or None

    # 置信度：命中的规则信号越多越可信，但规则层天花板压在 0.6，
    # 因为它无法理解语义，必须让 LLM 层有覆盖它的余地
    confidence = min(0.6, 0.15 + 0.09 * matched_signals) if capability_tags else 0.05

    return CapabilityProfile(
        repo_id=repo_id,
        capability_tags=capability_tags,
        use_cases=use_cases,
        tech_stack_tags=tech_stack_tags,
        capability_summary=summary,
        team_fit=team_fit,
        setup_complexity=setup,
        ops_burden=ops,
        generated_by="rule",
        confidence=confidence,
    )


# ═══════════════════════════════════════════════════
# 4.3 第二层：LLM 标注
# ═══════════════════════════════════════════════════
_VALID_TEAM_FIT = {"solo", "small-team", "any"}


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def merge_llm_result(base: CapabilityProfile, payload: Mapping[str, Any]) -> CapabilityProfile:
    """把 LLM 输出合并到规则层结果之上。

    合并而非替换：LLM 偶尔会漏掉明显的标签（比如 topic 里写了 kubernetes 但它没提），
    规则层的标签是硬证据，值得保留。LLM 的标签排在前面，因为语义质量更高。
    """
    llm_tags = payload.get("capability_tags") or []
    llm_use_cases = payload.get("use_cases") or []
    llm_stack = payload.get("tech_stack_tags") or []

    summary = (payload.get("capability_summary") or "").strip()
    team_fit = str(payload.get("team_fit") or "").strip().lower()
    if team_fit == "small":
        team_fit = "small-team"

    return CapabilityProfile(
        repo_id=base.repo_id,
        capability_tags=_dedupe(list(llm_tags) + base.capability_tags, 10),
        use_cases=_dedupe(list(llm_use_cases) + base.use_cases, 5),
        tech_stack_tags=_dedupe(list(llm_stack) + base.tech_stack_tags, 8),
        capability_summary=summary[:500] or base.capability_summary,
        team_fit=team_fit if team_fit in _VALID_TEAM_FIT else base.team_fit,
        setup_complexity=_clamp_int(payload.get("setup_complexity"), 1, 5, base.setup_complexity),
        ops_burden=_clamp_int(payload.get("ops_burden"), 1, 5, base.ops_burden),
        generated_by="hybrid",
        confidence=0.9 if summary else 0.75,
    )


async def annotate_with_llm(project: Mapping[str, Any], base: CapabilityProfile) -> CapabilityProfile:
    """调用 LLM 标注。失败时原样返回规则层结果（11.3 降级）。"""
    llm = get_llm()
    if not llm.available:
        return base

    rules = get_rules()
    max_chars = int(rules.get("capability_generation.readme_max_chars") or 3000)
    messages = capability_prompt(
        full_name=str(project.get("full_name") or ""),
        description=str(project.get("description") or ""),
        topics=list(project.get("topics") or []),
        dependencies=list(project.get("dependencies") or []),
        readme_excerpt=(project.get("readme_text") or "")[:max_chars],
    )

    try:
        payload = await llm.chat_json(model_for("capability"), messages, temperature=0.2, max_tokens=800)
    except (LLMUnavailable, ValueError) as exc:
        log.warning("capability LLM annotation failed for %s: %s", project.get("full_name"), exc)
        return base

    if not isinstance(payload, dict):
        log.warning("capability LLM returned non-dict for %s", project.get("full_name"))
        return base
    return merge_llm_result(base, payload)


# ═══════════════════════════════════════════════════
# 组装：规则 → LLM → Embedding
# ═══════════════════════════════════════════════════
def source_fingerprint(project: Mapping[str, Any]) -> str:
    """内容指纹：README/description/topics 都没变就不用重跑 LLM（11.2 降本）。"""
    parts = [
        str(project.get("description") or ""),
        ",".join(sorted(project.get("topics") or [])),
        str(project.get("repo_kind") or ""),
        (project.get("readme_text") or "")[:3000],
    ]
    return hashlib.sha256("\u0001".join(parts).encode("utf-8")).hexdigest()


async def build_profiles(
    projects: Sequence[Mapping[str, Any]], *, use_llm: bool = True, with_embedding: bool = True
) -> list[CapabilityProfile]:
    """批量生成能力画像。LLM 标注并发执行，Embedding 按分片批量。

    为什么要并发：单次 LLM 标注约 3-8 秒，串行跑 2 万个项目要 28 小时。
    为什么要限并发：百炼有模型级 QPS 限制，无限并发会成批报 429；
    而且并发太高时单个失败重试的退避也会互相叠加。默认 4，可配。

    单个项目标注失败不影响其他项目 —— annotate_with_llm 内部已吃掉异常并
    回退到规则层结果，这里再用 return_exceptions 做一层保险。
    """
    settings = get_settings()
    rules = get_rules()
    llm_enabled = (
        use_llm
        and bool(rules.get("capability_generation.enabled", True))
        and get_llm().available
    )

    base_profiles = [extract_by_rules(project) for project in projects]

    if llm_enabled:
        concurrency = max(1, int(rules.get("capability_generation.llm_concurrency", 4)))
        semaphore = asyncio.Semaphore(concurrency)

        async def annotate(project: Mapping[str, Any], base: CapabilityProfile) -> CapabilityProfile:
            async with semaphore:
                return await annotate_with_llm(project, base)

        outcomes = await asyncio.gather(
            *(annotate(p, b) for p, b in zip(projects, base_profiles)),
            return_exceptions=True,
        )
        profiles: list[CapabilityProfile] = []
        for base, outcome in zip(base_profiles, outcomes):
            if isinstance(outcome, BaseException):
                log.warning("capability annotation task crashed: %s", outcome)
                profiles.append(base)
            else:
                profiles.append(outcome)
    else:
        profiles = base_profiles

    if with_embedding and profiles:
        texts = [
            build_embedding_text(
                p.capability_summary,
                p.capability_tags,
                p.use_cases,
                projects[i].get("description"),
            )
            for i, p in enumerate(profiles)
        ]
        vectors, mode = await embed_texts(texts)
        for profile, vector in zip(profiles, vectors):
            profile.embedding = vector
            profile.embedding_mode = mode

    return profiles
