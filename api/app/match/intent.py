"""意图解析（需求文档 6.2）+ 无 LLM 时的关键词降级解析（11.3）。

降级解析器为什么需要中英双语词典：
本站用户多半用中文提需求（"搭个内部知识库"），而项目 description/topics 全是英文。
降级向量走的是词法哈希，跨语言时 cosine 几乎无区分度（实测中文查询与目标项目
相似度低于无关项目）。所以降级路径必须靠"中文关键词 → 英文能力标签"的显式映射，
把语义鸿沟在解析阶段就填掉，让后续的 capability_tags 标签交集来承担排序区分度。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Mapping

from app.config import model_for
from app.llm.client import LLMUnavailable, get_llm
from app.llm.prompts import intent_prompt, refine_prompt

log = logging.getLogger(__name__)

GOALS = {"build", "learn", "compare", "migrate", "explore"}
DEPLOYMENTS = {"self-hosted", "cloud", "any"}
TEAM_SIZES = {"solo", "small", "medium", "large", "any"}
LICENSE_PREFS = {"permissive", "copyleft", "any"}
MATURITIES = {"experimental", "production", "enterprise"}


def empty_intent(raw_query: str = "") -> dict[str, Any]:
    return {
        "raw_query": raw_query,
        "goal": "build",
        "domain": "",
        "capabilities_needed": [],
        "constraints": {
            "language": [],
            "deployment": "any",
            "team_size": "any",
            "license_preference": "any",
            "maturity": "production",
        },
        "soft_preferences": [],
        "exclude": [],
        "confidence": 0.0,
        "need_clarification": [],
    }


# ═══════════════════════════════════════════════════
# 降级解析：关键词 → 能力标签（中英双语）
# ═══════════════════════════════════════════════════
# key 是匹配用的正则片段，value 是产出的能力标签
KEYWORD_TO_CAPABILITIES: list[tuple[str, list[str]]] = [
    # ── AI / LLM ──
    (r"知识库|knowledge\s*base|文档问答|document\s*qa|问答系统",
     ["rag", "document-search", "vector-search", "qa-system"]),
    (r"\brag\b|检索增强|retrieval\s*augmented", ["rag", "vector-search", "embedding"]),
    (r"向量(数据库|检索|搜索)|vector\s*(db|database|search)|embedding|语义搜索|semantic\s*search",
     ["vector-search", "embedding", "semantic-search"]),
    (r"大模型|大语言模型|\bllm\b|language\s*model|\bgpt\b|通义|qwen|llama|deepseek",
     ["llm"]),
    (r"聊天机器人|chat\s*bot|chatbot|客服|对话系统", ["chatbot", "llm"]),
    (r"智能体|\bagent\b|agents|agentic|多智能体|multi[- ]agent|工作流编排",
     ["agent", "llm-orchestration"]),
    (r"\bmcp\b|model\s*context\s*protocol", ["mcp", "agent"]),
    (r"微调|fine[- ]?tun|\blora\b|训练模型|train.*model|\bsft\b|\brlhf\b",
     ["fine-tuning", "training"]),
    (r"推理(引擎|加速|服务)?|inference|模型部署|model\s*serving|量化|quantiz|\bvllm\b|\bgguf\b",
     ["inference", "model-serving"]),
    (r"本地(跑|运行|部署).*模型|local.*(llm|model)|离线.*(模型|推理)",
     ["inference", "self-hosted", "offline-capable"]),
    (r"文生图|图片生成|image\s*generation|text.to.image|stable\s*diffusion|绘画|画图",
     ["image-generation"]),
    (r"语音识别|speech\s*to\s*text|\basr\b|whisper|转写|transcri", ["speech-to-text"]),
    (r"语音合成|text\s*to\s*speech|\btts\b|配音", ["text-to-speech"]),
    (r"图像识别|计算机视觉|computer\s*vision|目标检测|object\s*detection|图像分割|\byolo\b",
     ["computer-vision"]),
    (r"\bocr\b|文字识别|票据识别", ["ocr", "computer-vision"]),
    (r"自然语言处理|\bnlp\b|分词|命名实体|情感分析|文本分类", ["nlp"]),
    (r"多模态|multimodal|图文", ["multimodal"]),
    (r"机器学习|machine\s*learning|\bml\b(?!ops)", ["machine-learning"]),
    (r"深度学习|deep\s*learning|神经网络|neural\s*network", ["deep-learning"]),
    (r"\bmlops\b|llmops|模型管理|实验跟踪|experiment\s*track", ["mlops"]),
    (r"提示词|prompt\s*engineering", ["prompt-engineering"]),
    # ── Web / API ──
    (r"web\s*框架|后端框架|web\s*framework|全栈框架", ["web-framework"]),
    (r"\bapi\b(?!.*gateway)|接口服务|rest(ful)?|后端服务|backend", ["rest-api", "web-framework"]),
    (r"api\s*网关|api\s*gateway|网关", ["api-gateway"]),
    (r"反向代理|reverse\s*proxy|nginx|负载均衡|load\s*balanc",
     ["reverse-proxy", "load-balancing"]),
    (r"限流|rate\s*limit|熔断|circuit\s*break", ["api-gateway", "rate-limiting"]),
    (r"\bgraphql\b", ["graphql", "rest-api"]),
    (r"\bgrpc\b|\brpc\b", ["grpc", "rpc"]),
    (r"websocket|长连接|实时通信|real\s*time", ["websocket", "realtime"]),
    (r"微服务|microservice", ["microservices"]),
    (r"前端(框架|组件|界面)?|frontend|\bui\b\s*(库|框架|component)|组件库|component\s*library",
     ["ui-framework", "frontend"]),
    (r"管理后台|admin\s*panel|dashboard|后台系统", ["ui-framework", "internal-tools"]),
    (r"低代码|low[- ]code|no[- ]code|可视化搭建", ["low-code"]),
    (r"serverless|无服务器|函数计算", ["serverless"]),
    # ── 数据 / 存储 ──
    (r"数据库|database(?!.*vector)|\bsql\b|关系型", ["database", "sql"]),
    (r"缓存|cach(e|ing)|\bredis\b", ["caching"]),
    (r"\borm\b|数据映射", ["orm", "database"]),
    (r"数据管道|data\s*pipeline|\betl\b|数据同步|data\s*integration",
     ["etl", "data-pipeline"]),
    (r"任务(编排|调度)|workflow|工作流(引擎)?|airflow|定时任务|job\s*schedul",
     ["workflow-orchestration"]),
    (r"流处理|stream\s*processing|实时计算|\bflink\b|\bkafka\b",
     ["stream-processing", "message-queue"]),
    (r"消息队列|message\s*queue|\bmq\b|rabbitmq|异步任务|task\s*queue",
     ["message-queue", "task-queue"]),
    (r"全文搜索|full\s*text\s*search|搜索引擎|elasticsearch|meilisearch",
     ["full-text-search"]),
    (r"数据(可视化|大屏)|data\s*visual|图表|chart|\bbi\b|报表",
     ["data-visualization", "analytics"]),
    (r"数据仓库|data\s*warehouse|\bolap\b|数据湖|data\s*lake",
     ["data-warehouse", "analytics"]),
    (r"对象存储|object\s*storage|\bs3\b|文件存储|\bminio\b", ["object-storage"]),
    (r"时序(数据库|数据)|time\s*series", ["time-series", "database"]),
    (r"大数据|big\s*data|\bspark\b|\bhadoop\b", ["big-data", "data-pipeline"]),
    (r"爬虫|爬取|web\s*scrap|crawler|采集", ["web-scraping"]),
    # ── DevOps ──
    (r"kubernetes|\bk8s\b|容器编排|container\s*orchestrat", ["kubernetes"]),
    (r"docker|容器化|container(?!.*orchestrat)", ["containerization"]),
    (r"ci\s*/?\s*cd|持续集成|持续部署|流水线|pipeline.*deploy|jenkins|自动化部署",
     ["ci-cd", "automated-deployment"]),
    (r"gitops|\bargo\s*cd\b", ["gitops", "ci-cd"]),
    (r"基础设施即代码|infrastructure\s*as\s*code|terraform|\biac\b",
     ["infrastructure-as-code"]),
    (r"配置管理|ansible|configuration\s*management", ["configuration-management"]),
    (r"监控|monitor(ing)?|prometheus|grafana|告警|alert", ["monitoring", "alerting"]),
    (r"可观测(性)?|observability|链路追踪|tracing|\bapm\b|opentelemetry",
     ["observability", "tracing"]),
    (r"日志|log(ging|s)\s*(collect|management|analysis)|\belk\b|loki",
     ["logging", "observability"]),
    (r"服务网格|service\s*mesh|istio", ["service-mesh"]),
    (r"部署(工具|平台)|deploy(ment)?\s*(tool|platform)|\bpaas\b", ["deployment"]),
    (r"备份|backup|容灾|disaster\s*recovery", ["backup"]),
    (r"高可用|high\s*availability|\bha\b|集群", ["high-availability"]),
    # ── 安全 ──
    (r"认证|登录|authentication|\bauth\b|\boauth\b|\bsso\b|单点登录|\bjwt\b",
     ["authentication", "authorization"]),
    (r"权限|授权|authorization|\brbac\b|访问控制|access\s*control", ["authorization"]),
    (r"加密|encrypt|密码学|cryptograph", ["encryption"]),
    (r"密钥管理|secrets?\s*management|\bvault\b|凭据", ["secrets-management"]),
    (r"漏洞(扫描|检测)|vulnerability|\bsast\b|\bdast\b|安全扫描|代码审计",
     ["vulnerability-scanning", "security"]),
    (r"渗透测试|pentest|penetration\s*test", ["security-testing"]),
    (r"防火墙|\bwaf\b|firewall|网络安全", ["network-security"]),
    (r"\bvpn\b|内网穿透|隧道|tunnel", ["vpn", "network-security"]),
    (r"安全(?!扫描)|security(?!\s*(scan|test))", ["security"]),
    # ── 移动 / 桌面 ──
    (r"移动(端|应用|开发)|mobile\s*(app|develop)|安卓|android|\bios\b",
     ["mobile-development"]),
    (r"跨平台|cross\s*platform|flutter|react\s*native", ["cross-platform"]),
    (r"桌面(应用|端)|desktop\s*app|electron|tauri", ["desktop-app"]),
    (r"小程序|mini\s*program", ["mobile-development"]),
    # ── 工具 ──
    (r"命令行|\bcli\b|终端|terminal|shell\s*工具", ["cli-tool"]),
    (r"编辑器|editor|\bide\b|\bvim\b|neovim|vscode", ["editor"]),
    (r"测试(框架|工具)|test(ing)?\s*(framework|tool)|单元测试|unit\s*test|e2e|端到端",
     ["testing"]),
    (r"代码检查|lint|格式化|format(ter)?|静态分析|static\s*analysis",
     ["linting", "static-analysis"]),
    (r"代码生成|code\s*gen|脚手架|scaffold|模板|boilerplate|starter",
     ["code-generation", "boilerplate"]),
    (r"文档(工具|站点|生成)|documentation|静态站点|static\s*site|博客|blog",
     ["documentation", "static-site-generator"]),
    (r"浏览器自动化|browser\s*automation|playwright|selenium|puppeteer",
     ["browser-automation"]),
    (r"自动化(?!部署)|automation(?!\s*deploy)|rpa", ["automation"]),
    (r"性能(分析|优化)|profil(e|ing)|benchmark|压测|压力测试",
     ["profiling", "benchmarking"]),
    (r"游戏(引擎|开发)|game\s*(engine|dev)", ["game-engine"]),
    (r"区块链|blockchain|web3|智能合约", ["blockchain"]),
    (r"物联网|\biot\b|嵌入式|embedded", ["iot", "embedded"]),
    # ── 学习类 ──
    (r"教程|tutorial|入门|学习|learn(ing)?|课程|course|上手指南",
     ["learning"]),
    (r"路线图|roadmap|学习路径", ["learning", "roadmap"]),
    (r"面试|interview|刷题|leetcode|八股", ["interview-prep", "learning"]),
    (r"清单|列表|awesome|curated|资源汇总|收藏", ["curated-list"]),
    (r"速查|cheat\s*sheet|手册|cheatsheet", ["cheatsheet"]),
]

DOMAIN_KEYWORDS: list[tuple[str, str]] = [
    (r"知识库|knowledge\s*base", "knowledge-base"),
    (r"\brag\b|检索增强", "knowledge-base"),
    (r"聊天机器人|chatbot|客服|对话", "chatbot"),
    (r"智能体|\bagent\b", "ai-agent"),
    (r"大模型|\bllm\b|语言模型", "ai-application"),
    (r"文生图|图片生成|绘画|image\s*gener", "content-generation"),
    (r"推理|inference|模型部署|model\s*serving", "ai-infrastructure"),
    (r"微调|fine[- ]?tun|训练", "model-training"),
    (r"计算机视觉|图像识别|\bocr\b|object\s*detect", "computer-vision"),
    (r"语音|speech|\btts\b|\basr\b", "speech"),
    (r"api\s*网关|api\s*gateway", "api-gateway"),
    (r"微服务", "microservices"),
    (r"web\s*框架|后端(服务|框架)|backend|接口服务", "web-service"),
    (r"前端|frontend|组件库|\bui\b", "web-frontend"),
    (r"管理后台|admin|dashboard|后台系统", "internal-tools"),
    (r"数据管道|\betl\b|data\s*pipeline|数据同步", "data-pipeline"),
    (r"数据仓库|data\s*warehouse|\bolap\b|\bbi\b|报表", "analytics"),
    (r"数据库|database|\bsql\b", "storage"),
    (r"消息队列|message\s*queue|\bkafka\b", "messaging"),
    (r"搜索(引擎)?|search\s*engine|全文检索", "search"),
    (r"kubernetes|\bk8s\b|容器编排", "container-orchestration"),
    (r"ci\s*/?\s*cd|持续集成|自动化部署|流水线", "devops"),
    (r"监控|monitor|可观测|observability|日志", "observability"),
    (r"认证|登录|\bsso\b|\boauth\b|权限", "security"),
    (r"漏洞|安全扫描|渗透|security", "security"),
    (r"移动|mobile|安卓|android|\bios\b|跨平台", "mobile-app"),
    (r"桌面|desktop", "desktop-app"),
    (r"爬虫|采集|scrap|crawler", "data-collection"),
    (r"测试|test(ing)?", "quality-assurance"),
    (r"教程|学习|入门|面试|路线图|清单|awesome", "learning"),
]

LANGUAGE_ALIASES: dict[str, str] = {
    "python": "Python", "py": "Python",
    "go": "Go", "golang": "Go",
    "rust": "Rust", "rs": "Rust",
    "java": "Java", "kotlin": "Kotlin", "scala": "Scala",
    "javascript": "JavaScript", "js": "JavaScript", "node": "JavaScript",
    "nodejs": "JavaScript", "node.js": "JavaScript",
    "typescript": "TypeScript", "ts": "TypeScript",
    "c++": "C++", "cpp": "C++", "c": "C", "c#": "C#", "csharp": "C#",
    ".net": "C#", "dotnet": "C#",
    "ruby": "Ruby", "php": "PHP", "swift": "Swift", "dart": "Dart",
    "elixir": "Elixir", "zig": "Zig", "lua": "Lua", "shell": "Shell",
    "bash": "Shell", "vue": "Vue",
}


def _extract_languages(text: str) -> list[str]:
    """从原文提取语言。用词边界避免 "go" 命中 "google"、"c" 命中任意单词。"""
    found: list[str] = []
    lowered = text.lower()
    for alias, canonical in LANGUAGE_ALIASES.items():
        escaped = re.escape(alias)
        # C / C++ / C# / .NET 这些含符号的别名不能用 \b，单独处理
        pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9+#.])" if alias in {"c", "go", "js", "ts", "py", "rs"} else rf"(?<![a-z0-9]){escaped}"
        if re.search(pattern, lowered) and canonical not in found:
            found.append(canonical)
    # "Java" 会被 "JavaScript" 误触发，只有独立出现才算
    if "Java" in found and "JavaScript" in found and not re.search(r"(?<![a-z])java(?!script)", lowered):
        found.remove("Java")
    return found


def parse_intent_degraded(user_input: str, saved_stack: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """无 LLM 时的关键词意图解析（11.3"意图解析回退到关键词提取"）。"""
    intent = empty_intent(user_input)
    text = user_input or ""
    lowered = text.lower()

    # 能力标签
    capabilities: list[str] = []
    hits = 0
    for pattern, tags in KEYWORD_TO_CAPABILITIES:
        if re.search(pattern, lowered, re.I):
            hits += 1
            for tag in tags:
                if tag not in capabilities:
                    capabilities.append(tag)
    intent["capabilities_needed"] = capabilities[:10]

    # 领域
    for pattern, domain in DOMAIN_KEYWORDS:
        if re.search(pattern, lowered, re.I):
            intent["domain"] = domain
            break

    # goal
    if re.search(r"对比|比较|哪个好|选哪个|\bvs\b|compare|区别", lowered):
        intent["goal"] = "compare"
    elif re.search(r"学习|入门|教程|怎么学|learn|tutorial|新手", lowered):
        intent["goal"] = "learn"
    elif re.search(r"迁移|替换|替代|migrate|switch\s*from|alternative", lowered):
        intent["goal"] = "migrate"
    elif re.search(r"看看|逛逛|有哪些|推荐(点|些)|explore|发现", lowered):
        intent["goal"] = "explore"

    constraints = intent["constraints"]
    constraints["language"] = _extract_languages(text)

    # 部署方式
    if re.search(r"私有化|自建|本地部署|内网|离线|self[- ]?host|on[- ]?premise|air[- ]gapped", lowered):
        constraints["deployment"] = "self-hosted"
    elif re.search(r"云(服务|上|端)|saas|托管|managed|cloud", lowered):
        constraints["deployment"] = "cloud"

    # 团队规模。"50人的开发团队"、"3 个后端"、"团队只有5人" 都要能识别，
    # 数字和角色词之间常夹着“的/多/左右”这类填充词
    team_match = re.search(
        r"(\d+)\s*(?:个|位|名)?\s*(?:人|人左右|多人)?\s*(?:的|多|左右)*\s*"
        r"(?:团队|后端|前端|全栈|开发|工程师|程序员|programmer|dev|engineer)",
        lowered,
    )
    number = int(team_match.group(1)) if team_match else None
    if number is None:
        alt = re.search(r"(?:团队|我们|公司)(?:只有|就有|有)?\s*(\d+)\s*(?:个|位|名)?人", lowered)
        number = int(alt.group(1)) if alt else None
    if re.search(r"一个人|独自|个人(项目|开发|用)|自己(玩|用|做)|\bsolo\b|单人", lowered):
        constraints["team_size"] = "solo"
    elif number is not None:
        constraints["team_size"] = (
            "solo" if number <= 1 else "small" if number <= 5 else "medium" if number <= 20 else "large"
        )
    elif re.search(r"小团队|小型团队|创业|初创|small\s*team|startup", lowered):
        constraints["team_size"] = "small"
    elif re.search(r"大(团队|公司|型企业)|集团|enterprise|large\s*team", lowered):
        constraints["team_size"] = "large"

    # 成熟度 + License 偏好（需求文档 6.2 推断规则）
    if re.search(r"生产|上线|公司(用|内部)|商用|企业(级|内)|production|commercial", lowered):
        constraints["maturity"] = "production"
        constraints["license_preference"] = "permissive"
    if re.search(r"企业级|大规模|集团|合规|enterprise|compliance", lowered):
        constraints["maturity"] = "enterprise"
    if re.search(r"个人项目|玩玩|玩一玩|试试|尝鲜|折腾|随便|hobby|side\s*project|experiment", lowered):
        constraints["maturity"] = "experimental"
        constraints["license_preference"] = "any"
    if intent["goal"] == "learn":
        constraints["maturity"] = "experimental"
    if re.search(r"\bmit\b|apache|宽松(协议|许可)|permissive|商业友好", lowered):
        constraints["license_preference"] = "permissive"
    elif re.search(r"\bgpl\b|copyleft|开源传染", lowered):
        constraints["license_preference"] = "copyleft"

    # 软偏好
    preferences: list[str] = []
    if re.search(r"轻量|简单|易用|快速上手|开箱即用|简洁|light|simple|easy|minimal", lowered):
        preferences.append("easy-to-setup")
    if re.search(r"文档(好|全|齐)|好文档|documentation|docs\s*good|教程全", lowered):
        preferences.append("good-docs")
    if re.search(r"社区(活跃|好)|活跃|active|维护(好|勤)|更新(快|勤)", lowered):
        preferences.append("active-community")
    if re.search(r"性能|高性能|快|吞吐|performance|fast|throughput|低延迟", lowered):
        preferences.append("high-performance")
    if re.search(r"稳定|成熟|靠谱|stable|mature|battle[- ]tested", lowered):
        preferences.append("mature")
    if intent["goal"] == "learn":
        preferences.append("good-docs")
    intent["soft_preferences"] = preferences

    # 排除项
    excludes: list[str] = []
    for match in re.finditer(r"(?:排除|不要|不用|除了|避免|except|exclude|not?\s+)\s*([A-Za-z][\w\-\.]{2,30})", text):
        token = match.group(1).strip().lower()
        if token not in {"use", "want", "need", "the", "and"}:
            excludes.append(token)
    intent["exclude"] = excludes[:5]

    # 叠加"我的技术栈"（7.5 场景3）
    if saved_stack:
        for lang in saved_stack.get("language") or []:
            if lang not in constraints["language"]:
                constraints["language"].append(lang)
        if saved_stack.get("deployment") and constraints["deployment"] == "any":
            constraints["deployment"] = saved_stack["deployment"]
        if saved_stack.get("team_size") and constraints["team_size"] == "any":
            constraints["team_size"] = saved_stack["team_size"]
        for tag in saved_stack.get("capability_tags") or []:
            if tag not in intent["capabilities_needed"]:
                intent["capabilities_needed"].append(tag)

    # 置信度：命中的关键词类别越多越可信。关键词法上限压在 0.65，
    # 明确低于 LLM 路径，前端据此提示"解析可能不准，可手动修正"
    intent["confidence"] = round(min(0.65, 0.2 + 0.12 * hits), 2) if hits else 0.15

    clarification: list[str] = []
    if not intent["capabilities_needed"]:
        clarification.append("capabilities_needed")
    if not constraints["language"]:
        clarification.append("language")
    if constraints["team_size"] == "any":
        clarification.append("team_size")
    intent["need_clarification"] = clarification if intent["confidence"] < 0.7 else []
    intent["degraded"] = True
    return intent


# ═══════════════════════════════════════════════════
# 规范化：LLM 输出不可完全信任，必须校验后再进匹配管道
# ═══════════════════════════════════════════════════
def normalize_intent(payload: Mapping[str, Any], raw_query: str = "") -> dict[str, Any]:
    intent = empty_intent(raw_query)

    goal = str(payload.get("goal") or "").strip().lower()
    intent["goal"] = goal if goal in GOALS else "build"
    intent["domain"] = str(payload.get("domain") or "").strip()[:100]

    def clean_tags(values: Any, limit: int) -> list[str]:
        out: list[str] = []
        for value in values if isinstance(values, (list, tuple)) else []:
            tag = re.sub(r"[^a-z0-9\-]", "", str(value).strip().lower().replace(" ", "-").replace("_", "-"))
            tag = tag.strip("-")
            if tag and tag not in out:
                out.append(tag)
            if len(out) >= limit:
                break
        return out

    intent["capabilities_needed"] = clean_tags(payload.get("capabilities_needed"), 10)
    intent["soft_preferences"] = clean_tags(payload.get("soft_preferences"), 6)
    intent["exclude"] = [str(v).strip()[:60] for v in (payload.get("exclude") or [])][:6]

    incoming = payload.get("constraints") or {}
    constraints = intent["constraints"]

    languages: list[str] = []
    for lang in incoming.get("language") or []:
        canonical = LANGUAGE_ALIASES.get(str(lang).strip().lower(), str(lang).strip())
        if canonical and canonical not in languages:
            languages.append(canonical)
    constraints["language"] = languages[:6]

    deployment = str(incoming.get("deployment") or "").strip().lower()
    constraints["deployment"] = deployment if deployment in DEPLOYMENTS else "any"

    team_size = str(incoming.get("team_size") or "").strip().lower()
    if team_size == "small-team":
        team_size = "small"
    constraints["team_size"] = team_size if team_size in TEAM_SIZES else "any"

    license_pref = str(incoming.get("license_preference") or "").strip().lower()
    constraints["license_preference"] = license_pref if license_pref in LICENSE_PREFS else "any"

    maturity = str(incoming.get("maturity") or "").strip().lower()
    constraints["maturity"] = maturity if maturity in MATURITIES else "production"

    try:
        confidence = float(payload.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.8
    intent["confidence"] = round(max(0.0, min(1.0, confidence)), 2)

    clarification = payload.get("need_clarification") or []
    intent["need_clarification"] = (
        [str(v)[:40] for v in clarification][:5] if isinstance(clarification, (list, tuple)) else []
    )
    intent["degraded"] = False
    return intent


async def parse_intent(
    user_input: str, saved_stack: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """LLM 优先，失败降级到关键词解析。永不抛异常 —— 匹配是核心路径，必须有结果。"""
    llm = get_llm()
    if llm.available:
        try:
            payload = await llm.chat_json(
                model_for("intent"),
                intent_prompt(user_input, dict(saved_stack) if saved_stack else None),
                temperature=0.1,
                max_tokens=700,
            )
            if isinstance(payload, dict):
                intent = normalize_intent(payload, user_input)
                # LLM 偶尔漏掉明显的能力词，用关键词法补一遍（不覆盖，只补充）
                fallback = parse_intent_degraded(user_input, saved_stack)
                for tag in fallback["capabilities_needed"]:
                    if tag not in intent["capabilities_needed"] and len(intent["capabilities_needed"]) < 10:
                        intent["capabilities_needed"].append(tag)
                if not intent["domain"]:
                    intent["domain"] = fallback["domain"]
                if saved_stack:
                    for lang in saved_stack.get("language") or []:
                        if lang not in intent["constraints"]["language"]:
                            intent["constraints"]["language"].append(lang)
                return intent
        except (LLMUnavailable, ValueError) as exc:
            log.warning("intent parsing via LLM failed, using keyword fallback: %s", exc)

    return parse_intent_degraded(user_input, saved_stack)


# ═══════════════════════════════════════════════════
# 6.5 追问细化
# ═══════════════════════════════════════════════════
def refine_intent_degraded(current: Mapping[str, Any], user_input: str) -> dict[str, Any]:
    """无 LLM 时的规则式细化，实现需求文档 6.5 列出的几种调整。"""
    intent = json.loads(json.dumps(dict(current)))  # 深拷贝
    intent.setdefault("constraints", empty_intent()["constraints"])
    lowered = (user_input or "").lower()

    if re.search(r"太复杂|更轻量|简单点|轻一点|too\s*complex|simpler|lighter", lowered):
        prefs = intent.setdefault("soft_preferences", [])
        if "easy-to-setup" not in prefs:
            prefs.append("easy-to-setup")
        # 同时收紧团队规模，让匹配偏向低运维方案
        if intent["constraints"].get("team_size") in (None, "any", "medium", "large"):
            intent["constraints"]["team_size"] = "small"

    if re.search(r"太简单|要强大|更专业|功能多|more\s*powerful|advanced", lowered):
        prefs = intent.setdefault("soft_preferences", [])
        if "easy-to-setup" in prefs:
            prefs.remove("easy-to-setup")
        intent["constraints"]["maturity"] = "enterprise"

    # 排除项
    for match in re.finditer(
        r"(?:排除|不要|不用|去掉|除了|exclude|not|without)\s*([A-Za-z\u4e00-\u9fff][\w\-\./]{1,40})", user_input or ""
    ):
        token = match.group(1).strip()
        excludes = intent.setdefault("exclude", [])
        if token and token not in excludes:
            excludes.append(token)

    # 新增的能力/语言/部署约束
    supplement = parse_intent_degraded(user_input)
    for tag in supplement["capabilities_needed"]:
        caps = intent.setdefault("capabilities_needed", [])
        if tag not in caps and len(caps) < 12:
            caps.append(tag)
    for lang in supplement["constraints"]["language"]:
        langs = intent["constraints"].setdefault("language", [])
        if lang not in langs:
            langs.append(lang)
    if supplement["constraints"]["deployment"] != "any":
        intent["constraints"]["deployment"] = supplement["constraints"]["deployment"]
    if supplement["constraints"]["team_size"] != "any":
        intent["constraints"]["team_size"] = supplement["constraints"]["team_size"]

    intent["raw_query"] = f"{current.get('raw_query') or ''} / {user_input}".strip(" /")
    intent["degraded"] = True
    return intent


async def refine_intent(current: Mapping[str, Any], user_input: str) -> dict[str, Any]:
    llm = get_llm()
    if llm.available:
        try:
            payload = await llm.chat_json(
                model_for("intent"), refine_prompt(dict(current), user_input),
                temperature=0.1, max_tokens=700,
            )
            if isinstance(payload, dict):
                merged = normalize_intent(payload, f"{current.get('raw_query') or ''} / {user_input}".strip(" /"))
                # LLM 有时会"忘掉"上一轮的排除项，这里强制保留
                for token in current.get("exclude") or []:
                    if token not in merged["exclude"]:
                        merged["exclude"].append(token)
                return merged
        except (LLMUnavailable, ValueError) as exc:
            log.warning("intent refine via LLM failed, using rule fallback: %s", exc)
    return refine_intent_degraded(current, user_input)


def intent_hash(intent: Mapping[str, Any]) -> str:
    """推荐缓存 key（11.2 降本：相同 intent 24h 内直接返回缓存）。

    只对影响结果的字段做哈希，raw_query/confidence 不参与 —— 同样的需求换个
    说法不应该导致缓存穿透。
    """
    payload = {
        "goal": intent.get("goal"),
        "domain": intent.get("domain"),
        "capabilities": sorted(intent.get("capabilities_needed") or []),
        "constraints": {
            "language": sorted((intent.get("constraints") or {}).get("language") or []),
            "deployment": (intent.get("constraints") or {}).get("deployment"),
            "team_size": (intent.get("constraints") or {}).get("team_size"),
            "license_preference": (intent.get("constraints") or {}).get("license_preference"),
            "maturity": (intent.get("constraints") or {}).get("maturity"),
        },
        "soft": sorted(intent.get("soft_preferences") or []),
        "exclude": sorted(str(e).lower() for e in (intent.get("exclude") or [])),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
