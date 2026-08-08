"""所有 LLM Prompt，严格对应需求文档 4.4 / 6.2 / 6.4 / 6.6。

Prompt 集中在这一个文件里，方便按 12.3 的优化闭环单独迭代和 A/B。
"""
from __future__ import annotations

import json
from typing import Any

# ═══════════════════════════════════════════════════
# 4.4 LLM 能力标注
# ═══════════════════════════════════════════════════
CAPABILITY_SYSTEM = "你是 GitHub 项目能力分析器。只输出 JSON，不解释。"

CAPABILITY_TEMPLATE = """\
你是 GitHub 项目能力分析器。分析以下项目，输出 JSON。

项目：{full_name}
描述：{description}
Topics：{topics}
主要依赖：{top_10_dependencies}
README 摘要（前3000字）：
{readme_excerpt}

输出严格 JSON：
{{
  "capability_tags": ["最多10个，小写英文，如 rag/vector-search/api-gateway/ci-cd"],
  "use_cases": ["最多5个适用场景，如 enterprise-knowledge-base/microservice-deployment"],
  "capability_summary": "一句话50字以内，说清楚它帮用户做什么，面向选型者",
  "team_fit": "solo / small-team / any",
  "setup_complexity": 1到5的整数,
  "ops_burden": 1到5的整数,
  "tech_stack_tags": ["如 python/pytorch/docker/k8s"]
}}

规则：
capability_summary 必须说"帮用户做什么"，不是描述项目是什么
setup_complexity: 1=pip install即用, 3=需要配置, 5=需要专业运维
ops_burden: 1=无状态/纯库, 3=需要数据库/队列, 5=分布式集群
如果是教程/清单类项目，capability_tags 用 learning/cheatsheet/curated-list
"""


def capability_prompt(
    full_name: str,
    description: str,
    topics: list[str],
    dependencies: list[str],
    readme_excerpt: str,
) -> list[dict[str, str]]:
    user = CAPABILITY_TEMPLATE.format(
        full_name=full_name,
        description=description or "（无描述）",
        topics=", ".join(topics[:20]) or "（无）",
        top_10_dependencies=", ".join(dependencies[:10]) or "（未知）",
        readme_excerpt=readme_excerpt or "（无 README）",
    )
    return [
        {"role": "system", "content": CAPABILITY_SYSTEM},
        {"role": "user", "content": user},
    ]


# ═══════════════════════════════════════════════════
# 6.2 意图解析
# ═══════════════════════════════════════════════════
INTENT_SYSTEM = "你是 GitHub 项目选型顾问的意图解析器。只输出 JSON，不解释。"

INTENT_TEMPLATE = """\
你是 GitHub 项目选型顾问的意图解析器。

用户输入：{user_input}
用户已保存的技术栈（如有）：{saved_stack}

提取结构化意图，输出 JSON：
{{
  "goal": "build/learn/compare/migrate/explore",
  "domain": "场景领域",
  "capabilities_needed": ["需要的能力列表"],
  "constraints": {{
    "language": [],
    "deployment": "self-hosted/cloud/any",
    "team_size": "solo/small/medium/large/any",
    "license_preference": "permissive/copyleft/any",
    "maturity": "experimental/production/enterprise"
  }},
  "soft_preferences": ["偏好列表"],
  "exclude": ["排除项"],
  "confidence": 0到1的小数,
  "need_clarification": ["置信度低时需要追问的字段名，无则空数组"]
}}

推断规则：
"公司用/生产环境" → maturity=production, license=permissive
"学习/入门" → goal=learn, maturity=any, 偏好 tutorial/docs
"个人项目/玩一玩" → 放宽 license, maturity=experimental
提到具体项目名 → goal=compare
"轻量/简单" → soft_preferences += easy-to-setup
"团队只有N人" → team_size=solo/small
confidence < 0.7 时标注需要追问的字段

capabilities_needed 用小写英文短横线格式（如 rag / vector-search / api-gateway）。
language 用 GitHub 语言标准写法（如 Python / Go / TypeScript）。
只输出 JSON，不解释。
"""


def intent_prompt(user_input: str, saved_stack: dict[str, Any] | None = None) -> list[dict[str, str]]:
    stack_text = (
        json.dumps(saved_stack, ensure_ascii=False) if saved_stack else "（无）"
    )
    return [
        {"role": "system", "content": INTENT_SYSTEM},
        {"role": "user", "content": INTENT_TEMPLATE.format(user_input=user_input, saved_stack=stack_text)},
    ]


# ═══════════════════════════════════════════════════
# 6.5 追问细化（多轮）
# ═══════════════════════════════════════════════════
REFINE_TEMPLATE = """\
你是 GitHub 项目选型顾问的意图解析器，正在处理多轮对话。

已有意图 JSON：
{current_intent}

用户新的补充/修正：{user_input}

请输出【合并后的完整意图 JSON】，字段与已有意图一致。规则：
- 用户说"太复杂了/要更轻量的" → soft_preferences 增加 easy-to-setup，team_size 可下调
- 用户说"排除 X / 不要 X" → exclude 增加 X
- 用户补充语言/部署方式 → 覆盖对应 constraints
- 用户没提到的字段保持原值，不要凭空改动
只输出 JSON，不解释。
"""


def refine_prompt(current_intent: dict[str, Any], user_input: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": INTENT_SYSTEM},
        {
            "role": "user",
            "content": REFINE_TEMPLATE.format(
                current_intent=json.dumps(current_intent, ensure_ascii=False, indent=2),
                user_input=user_input,
            ),
        },
    ]


# ═══════════════════════════════════════════════════
# 6.4 推荐理由生成
# ═══════════════════════════════════════════════════
REASON_SYSTEM = "你是 GitHub 项目选型顾问。回答简洁、具体、不说空话。"

REASON_TEMPLATE = """\
你是 GitHub 项目选型顾问。

用户需求：{intent_summary}
推荐项目：{project_name}
项目能力：{capability_summary}
关键数据：⭐{stars} · {language} · {license} · 被{depended}仓库依赖 · {contributors}人维护
上手难度：{setup_complexity}/5 · 运维负担：{ops_burden}/5

用2-3句话解释为什么适合这个用户：
直接说"它能帮你做什么"
点出与用户约束的匹配
如有不足，诚实指出
不要空话

只输出这段话本身，不要标题、不要 Markdown、不要引号。
"""


def reason_prompt(
    intent_summary: str,
    project_name: str,
    capability_summary: str,
    stars: int,
    language: str,
    license_id: str,
    depended: int,
    contributors: int,
    setup_complexity: int,
    ops_burden: int,
) -> list[dict[str, str]]:
    user = REASON_TEMPLATE.format(
        intent_summary=intent_summary,
        project_name=project_name,
        capability_summary=capability_summary or "（暂无能力摘要）",
        stars=stars,
        language=language or "未知",
        license=license_id or "未知",
        depended=depended,
        contributors=contributors,
        setup_complexity=setup_complexity,
        ops_burden=ops_burden,
    )
    return [
        {"role": "system", "content": REASON_SYSTEM},
        {"role": "user", "content": user},
    ]


# ═══════════════════════════════════════════════════
# 6.6 对比分析
# ═══════════════════════════════════════════════════
COMPARE_SYSTEM = "你是 GitHub 项目选型顾问，擅长横向对比与给出明确建议。只输出 JSON。"

COMPARE_TEMPLATE = """\
你是 GitHub 项目选型顾问。基于用户需求横向对比以下项目。

用户需求：{intent_summary}

待对比项目：
{projects_block}

输出严格 JSON：
{{
  "projects": [
    {{
      "repo_id": 项目的repo_id数字,
      "full_name": "owner/repo",
      "核心能力": "10字以内",
      "上手难度": "低/中/高",
      "运维负担": "低/中/高",
      "社区活跃度": "1-5的整数",
      "私有化": "✅/✅ Docker/❌/—",
      "适合你的点": "15字以内，针对该用户需求",
      "不足": "15字以内，诚实指出"
    }}
  ],
  "recommendation": "50字以内的选型建议，必须给出明确的先后顺序和适用条件，如'2人团队快速出活→A；深度定制→B'"
}}

规则：
必须为每个输入项目都输出一条，repo_id 必须与输入一致
"不足"字段不能写"无"，任何项目都有取舍
只输出 JSON，不解释。
"""


def compare_prompt(intent_summary: str, projects: list[dict[str, Any]]) -> list[dict[str, str]]:
    blocks = []
    for p in projects:
        blocks.append(
            f"- repo_id={p['repo_id']} {p['full_name']}\n"
            f"  描述：{p.get('description') or '（无）'}\n"
            f"  能力摘要：{p.get('capability_summary') or '（无）'}\n"
            f"  能力标签：{', '.join(p.get('capability_tags') or []) or '（无）'}\n"
            f"  数据：⭐{p.get('stars', 0)} · {p.get('language') or '未知'} · "
            f"{p.get('license_spdx_id') or '未知'} · 被{p.get('depended_on_by_count', 0)}仓库依赖 · "
            f"{p.get('contributors_count', 0)}人维护 · 评分{p.get('total_score', 0)}\n"
            f"  上手{p.get('setup_complexity', 3)}/5 · 运维{p.get('ops_burden', 3)}/5 · "
            f"适合{p.get('team_fit') or 'any'}"
        )
    return [
        {"role": "system", "content": COMPARE_SYSTEM},
        {
            "role": "user",
            "content": COMPARE_TEMPLATE.format(
                intent_summary=intent_summary, projects_block="\n".join(blocks)
            ),
        },
    ]


# ═══════════════════════════════════════════════════
# 意图 → 人类可读摘要（供理由/对比 Prompt 复用）
# ═══════════════════════════════════════════════════
_TEAM_LABEL = {"solo": "个人", "small": "小团队(2-5人)", "medium": "中型团队", "large": "大团队"}
_MATURITY_LABEL = {"experimental": "尝鲜/实验", "production": "生产环境", "enterprise": "企业级"}
_DEPLOY_LABEL = {"self-hosted": "私有化部署", "cloud": "云服务", "any": "不限"}


def intent_summary(intent: dict[str, Any]) -> str:
    """把结构化 intent 压成一句中文，塞进后续 Prompt 省 token。"""
    parts: list[str] = []
    if intent.get("domain"):
        parts.append(f"场景={intent['domain']}")
    caps = intent.get("capabilities_needed") or []
    if caps:
        parts.append(f"需要能力={'/'.join(caps[:6])}")

    constraints = intent.get("constraints") or {}
    if constraints.get("language"):
        parts.append(f"语言={'/'.join(constraints['language'])}")
    if constraints.get("deployment") and constraints["deployment"] != "any":
        parts.append(_DEPLOY_LABEL.get(constraints["deployment"], constraints["deployment"]))
    if constraints.get("team_size") and constraints["team_size"] != "any":
        parts.append(_TEAM_LABEL.get(constraints["team_size"], constraints["team_size"]))
    if constraints.get("maturity"):
        parts.append(_MATURITY_LABEL.get(constraints["maturity"], constraints["maturity"]))
    if constraints.get("license_preference") == "permissive":
        parts.append("偏好宽松License")

    if intent.get("soft_preferences"):
        parts.append(f"偏好={'/'.join(intent['soft_preferences'][:4])}")
    if intent.get("exclude"):
        parts.append(f"排除={'/'.join(intent['exclude'][:4])}")

    return "，".join(parts) or (intent.get("raw_query") or "未指定")
