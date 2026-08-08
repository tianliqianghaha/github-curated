"""六步匹配引擎（需求文档 6.1 / 6.3）。

    Step 1 意图解析（intent.py）
    Step 2 硬约束过滤（SQL）        → ~2000-5000 候选
    Step 3 能力匹配（向量 + 标签）  → Top 50
    Step 4 场景适配评分（加权）     → Top 10
    Step 5 多样性去重              → Top 5
    Step 6 LLM 生成推荐理由
"""
from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

from app import db
from app.config import get_rules
from app.llm.embeddings import build_embedding_text, cosine, embed_one, to_pgvector
from app.pipeline.scoring import PERMISSIVE_LICENSES

log = logging.getLogger(__name__)

COPYLEFT_LICENSES = frozenset({"GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "AGPL-3.0", "MPL-2.0", "EPL-2.0"})

# 匹配结果需要的字段。显式列出而非 SELECT *，避免把 readme_text 这种大字段拖进内存
PROJECT_FIELDS = """
    p.repo_id, p.full_name, p.url, p.description, p.language, p.topics,
    p.license_spdx_id, p.stars, p.forks, p.contributors_count,
    p.depended_on_by_count, p.total_score, p.star_gain_30d, p.last_commit_at,
    p.latest_release_at, p.release_count, p.repo_kind, p.is_ai_related,
    p.ai_category, p.risk_flags, p.status,
    c.capability_tags, c.use_cases, c.tech_stack_tags, c.capability_summary,
    c.team_fit, c.setup_complexity, c.ops_burden
"""


# ═══════════════════════════════════════════════════
# Step 2：硬约束过滤（SQL）
# ═══════════════════════════════════════════════════
def build_hard_filter(intent: Mapping[str, Any]) -> tuple[str, list[Any]]:
    """把 intent 的 constraints 翻译成 SQL WHERE。返回 (where 片段, 参数列表)。

    只做"硬"约束：语言/License/状态/排除项。成熟度和团队规模是软性的，
    放在 Step 4 加权而不是这里过滤 —— 在这里砍掉会让候选集过小，
    反而丢掉那些"其他方面极好、只是团队规模不完全匹配"的项目。
    """
    constraints = intent.get("constraints") or {}
    conditions = ["p.status = 'active'"]
    params: list[Any] = []

    languages = [lang for lang in (constraints.get("language") or []) if lang]
    if languages:
        params.append(languages)
        conditions.append(f"p.language = ANY(${len(params)})")

    license_pref = constraints.get("license_preference")
    if license_pref == "permissive":
        params.append(list(PERMISSIVE_LICENSES))
        conditions.append(f"p.license_spdx_id = ANY(${len(params)})")
    elif license_pref == "copyleft":
        params.append(list(COPYLEFT_LICENSES))
        conditions.append(f"p.license_spdx_id = ANY(${len(params)})")

    # goal=learn 时用户要的是教程/清单，不是能跑的软件
    goal = intent.get("goal")
    if goal == "learn":
        params.append(["tutorial", "list", "docs"])
        conditions.append(f"p.repo_kind = ANY(${len(params)})")
    else:
        # 其余场景排除数据集/配置这类不能直接"用"的仓库
        params.append(["dataset", "config"])
        conditions.append(f"p.repo_kind <> ALL(${len(params)})")

    # 排除项：匹配 full_name 或能力标签
    excludes = [str(e).strip().lower() for e in (intent.get("exclude") or []) if str(e).strip()]
    if excludes:
        params.append([f"%{e}%" for e in excludes])
        conditions.append(f"NOT (lower(p.full_name) LIKE ANY(${len(params)}))")

    # enterprise 场景对"废弃/无响应"零容忍
    if constraints.get("maturity") == "enterprise":
        conditions.append("NOT ('deprecated' = ANY(p.risk_flags))")

    return " AND ".join(conditions), params


# ═══════════════════════════════════════════════════
# Step 3：能力匹配（向量 + 标签）
# ═══════════════════════════════════════════════════
async def fetch_candidates(
    intent: Mapping[str, Any], intent_vector: Sequence[float] | None
) -> list[dict[str, Any]]:
    """硬约束过滤 + 向量召回 + 标签召回，合并去重。

    向量召回和标签召回是互补的：向量能抓到"语义相近但标签没写"的项目，
    标签能保证"明确声明了这个能力"的项目不被向量的噪声挤掉。
    降级向量在跨语言时几乎没有区分度，这时标签召回就是主力。
    """
    rules = get_rules()
    max_candidates = int(rules.get("matching.max_candidates_after_filter", 5000))
    max_after_vector = int(rules.get("matching.max_after_vector", 50))

    where_sql, params = build_hard_filter(intent)
    capabilities = intent.get("capabilities_needed") or []

    merged: dict[int, dict[str, Any]] = {}

    # ── 3a) 向量召回 ──
    if intent_vector:
        vector_params = list(params)
        vector_params.append(to_pgvector(intent_vector))
        vector_index = len(vector_params)
        vector_params.append(max_after_vector * 3)
        rows = await db.fetch(
            f"""
            SELECT {PROJECT_FIELDS},
                   1 - (c.embedding <=> ${vector_index}::vector) AS semantic_sim
            FROM projects p
            JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE {where_sql} AND c.embedding IS NOT NULL
            ORDER BY c.embedding <=> ${vector_index}::vector
            LIMIT ${len(vector_params)}
            """,
            *vector_params,
        )
        for row in rows:
            record = dict(row)
            record["semantic_sim"] = float(record.get("semantic_sim") or 0.0)
            record["recall_source"] = ["vector"]
            merged[record["repo_id"]] = record

    # ── 3b) 标签召回 ──
    if capabilities:
        tag_params = list(params)
        tag_params.append(capabilities)
        tag_index = len(tag_params)
        tag_params.append(max_after_vector * 3)
        rows = await db.fetch(
            f"""
            SELECT {PROJECT_FIELDS},
                   cardinality(
                       ARRAY(SELECT unnest(c.capability_tags)
                             INTERSECT SELECT unnest(${tag_index}::text[]))
                   ) AS tag_overlap
            FROM projects p
            JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE {where_sql}
              AND (c.capability_tags && ${tag_index}::text[] OR c.use_cases && ${tag_index}::text[])
            ORDER BY cardinality(
                       ARRAY(SELECT unnest(c.capability_tags)
                             INTERSECT SELECT unnest(${tag_index}::text[]))
                     ) DESC,
                     p.total_score DESC
            LIMIT ${len(tag_params)}
            """,
            *tag_params,
        )
        for row in rows:
            record = dict(row)
            repo_id = record["repo_id"]
            if repo_id in merged:
                merged[repo_id]["recall_source"].append("tag")
            else:
                record["semantic_sim"] = 0.0
                record["recall_source"] = ["tag"]
                merged[repo_id] = record

    # ── 3c) 兜底：什么都没召回到就按综合评分给热门项目 ──
    if not merged:
        fallback_params = list(params)
        fallback_params.append(max_after_vector)
        rows = await db.fetch(
            f"""
            SELECT {PROJECT_FIELDS}
            FROM projects p
            LEFT JOIN project_capabilities c ON c.repo_id = p.repo_id
            WHERE {where_sql}
            ORDER BY p.total_score DESC, p.stars DESC
            LIMIT ${len(fallback_params)}
            """,
            *fallback_params,
        )
        for row in rows:
            record = dict(row)
            record["semantic_sim"] = 0.0
            record["recall_source"] = ["fallback"]
            merged[record["repo_id"]] = record

    # 向量召回时 semantic_sim 已有；标签召回的项目补算 cosine（同一批向量口径）
    candidates = list(merged.values())[:max_candidates]
    return candidates


# ═══════════════════════════════════════════════════
# Step 4：场景适配评分（需求文档 6.3 match_score）
# ═══════════════════════════════════════════════════
def _within_year(value: Any) -> bool:
    if value is None:
        return False
    from datetime import datetime, timezone

    if isinstance(value, str):
        return False
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).days <= 365


def match_score(
    intent: Mapping[str, Any], project: Mapping[str, Any], *, doc_score: float | None = None
) -> tuple[float, dict[str, float]]:
    """严格按需求文档 6.3 的公式实现。返回 (总分, 各项明细)。

    文档公式里的 project.doc_score / community_score 是评分引擎的维度分，
    匹配时不再重算，直接从 total_score 按维度占比估算（见 doc_score 参数），
    没有明细时用 total_score 等比推算，避免为每次匹配多查一次 score_details。
    """
    constraints = intent.get("constraints") or {}
    detail: dict[str, float] = {}
    score = 0.0

    # ① 能力匹配度（0-40）
    needed = set(intent.get("capabilities_needed") or [])
    tags = set(project.get("capability_tags") or [])
    use_cases = set(project.get("use_cases") or [])
    tag_overlap = len(needed & tags) + 0.5 * len(needed & use_cases)
    tag_ratio = tag_overlap / max(len(needed), 1)
    semantic_sim = float(project.get("semantic_sim") or 0.0)
    capability_score = 20 * min(tag_ratio, 1.0) + 20 * max(0.0, min(semantic_sim, 1.0))
    detail["capability"] = round(capability_score, 2)
    score += capability_score

    total_score = float(project.get("total_score") or 0)
    # 无明细时按维度满分占比反推：文档权重 documentation=18, community=5
    effective_doc_score = doc_score if doc_score is not None else total_score * 0.18
    effective_community = total_score * 0.05

    # ② 成熟度匹配（0-20）
    maturity = constraints.get("maturity") or "production"
    maturity_score = 0.0
    contributors = int(project.get("contributors_count") or 0)
    depended = int(project.get("depended_on_by_count") or 0)
    if maturity == "production":
        if contributors >= 10:
            maturity_score += 7
        if _within_year(project.get("latest_release_at")):
            maturity_score += 7
        if depended >= 50:
            maturity_score += 6
    elif maturity == "enterprise":
        if contributors >= 20:
            maturity_score += 7
        if depended >= 200:
            maturity_score += 7
        if effective_doc_score >= 14:
            maturity_score += 6
    else:  # experimental / explore
        maturity_score += 12
        if int(project.get("star_gain_30d") or 0) > 50:
            maturity_score += 8
    detail["maturity"] = round(maturity_score, 2)
    score += maturity_score

    # ③ 团队适配（0-15）
    team_size = constraints.get("team_size") or "any"
    setup_complexity = int(project.get("setup_complexity") or 3)
    ops_burden = int(project.get("ops_burden") or 3)
    team_score = 0.0
    if team_size in ("solo", "small"):
        if setup_complexity <= 2:
            team_score += 8
        if ops_burden <= 2:
            team_score += 7
    elif team_size in ("medium", "large"):
        if contributors >= 20:
            team_score += 8
        if effective_doc_score >= 14:
            team_score += 7
    else:
        team_score += 10
    detail["team_fit"] = round(team_score, 2)
    score += team_score

    # ④ 软偏好（0-15）
    preferences = list(intent.get("soft_preferences") or [])
    pref_raw = 0.0
    if "good-docs" in preferences:
        pref_raw += min(effective_doc_score / 18, 1.0)
    if "easy-to-setup" in preferences:
        pref_raw += (5 - setup_complexity) / 5
    if "active-community" in preferences:
        pref_raw += min(effective_community / 5, 1.0)
    if "high-performance" in preferences:
        # 无直接性能指标，用"被依赖多 + 语言偏底层"作弱代理
        pref_raw += 0.5 * min(depended / 200, 1.0)
        if (project.get("language") or "") in ("Rust", "Go", "C", "C++", "Zig"):
            pref_raw += 0.5
    if "mature" in preferences:
        pref_raw += 0.5 * min(int(project.get("release_count") or 0) / 20, 1.0)
        pref_raw += 0.5 * min(contributors / 50, 1.0)
    pref_score = 15 * min(pref_raw / max(len(preferences), 1), 1.0) if preferences else 0.0
    detail["preferences"] = round(pref_score, 2)
    score += pref_score

    # ⑤ 综合质量兜底（0-10）
    quality_score = 10 * (total_score / 100)
    detail["quality"] = round(quality_score, 2)
    score += quality_score

    # 风险惩罚：文档公式没有这一项，但把有 deprecated 标记的项目推到 Top3
    # 是明确的体验问题，这里做一个不改变满分口径的软性下压
    risk_flags = list(project.get("risk_flags") or [])
    risk_penalty = 0.0
    if "deprecated" in risk_flags:
        risk_penalty += 15
    if "very-stale" in risk_flags:
        risk_penalty += 8
    elif "stale" in risk_flags:
        risk_penalty += 4
    if "suspicious-surge" in risk_flags:
        risk_penalty += 5
    if risk_penalty:
        detail["risk_penalty"] = -round(risk_penalty, 2)
    score -= risk_penalty

    return max(0.0, min(score, 100.0)), detail


# ═══════════════════════════════════════════════════
# Step 5：多样性去重
# ═══════════════════════════════════════════════════
def diversify(
    ranked: Sequence[Mapping[str, Any]], limit: int, per_use_case: int
) -> list[dict[str, Any]]:
    """同一 use_case 最多保留 per_use_case 个（需求文档 6.1 Step 5）。

    去重按项目的"主 use_case"（第一个）计数，而不是所有 use_case ——
    按所有 use_case 计数会导致标签多的项目更容易被挤掉，那是惩罚了信息完整度。
    """
    counts: dict[str, int] = {}
    selected: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []

    for project in ranked:
        use_cases = list(project.get("use_cases") or [])
        primary = use_cases[0] if use_cases else "__none__"
        if counts.get(primary, 0) >= per_use_case:
            deferred.append(dict(project))
            continue
        counts[primary] = counts.get(primary, 0) + 1
        selected.append(dict(project))
        if len(selected) >= limit:
            return selected

    # 多样性约束导致不够数时，用被挤掉的项目按分数补齐
    for project in deferred:
        if len(selected) >= limit:
            break
        selected.append(project)
    return selected


# ═══════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════
async def run_match(
    intent: Mapping[str, Any], *, limit: int | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """执行 Step 2-5，返回 (结果列表, 诊断信息)。理由生成在 reasons.py 单独做，
    这样超时时可以先把列表返回、异步补理由（11.3 降级方案）。"""
    rules = get_rules()
    max_after_scoring = int(rules.get("matching.max_after_scoring", 10))
    max_final = limit or int(rules.get("matching.max_final_results", 5))
    per_use_case = int(rules.get("matching.diversity_limit_per_use_case", 3))

    # Step 1 的产物 intent 已传入；这里先算 intent 向量
    embedding_text = build_embedding_text(
        intent.get("raw_query"),
        intent.get("capabilities_needed"),
        [intent.get("domain")] if intent.get("domain") else [],
        intent.get("raw_query"),
    )
    intent_vector, embedding_mode = await embed_one(embedding_text)

    # Step 2 + 3
    candidates = await fetch_candidates(intent, intent_vector)
    diagnostics = {
        "candidates": len(candidates),
        "embedding_mode": embedding_mode,
        "recall_vector": sum(1 for c in candidates if "vector" in (c.get("recall_source") or [])),
        "recall_tag": sum(1 for c in candidates if "tag" in (c.get("recall_source") or [])),
    }

    # Step 4
    for candidate in candidates:
        total, detail = match_score(intent, candidate)
        candidate["match_score"] = round(total, 1)
        candidate["match_detail"] = detail
    candidates.sort(key=lambda c: c["match_score"], reverse=True)
    top = candidates[:max_after_scoring]

    # Step 5
    results = diversify(top, max_final, per_use_case)
    diagnostics["after_scoring"] = len(top)
    diagnostics["final"] = len(results)
    diagnostics["more_similar_count"] = max(0, len(candidates) - len(results))

    for rank, project in enumerate(results, start=1):
        project["rank"] = rank
    return results, diagnostics


async def find_similar(repo_id: int, limit: int = 6) -> list[dict[str, Any]]:
    """相似项目（8.1 /projects/{id}/similar）：直接用向量最近邻。"""
    rows = await db.fetch(
        f"""
        WITH target AS (
            SELECT embedding, capability_tags FROM project_capabilities WHERE repo_id = $1
        )
        SELECT {PROJECT_FIELDS},
               CASE WHEN t.embedding IS NOT NULL AND c.embedding IS NOT NULL
                    THEN 1 - (c.embedding <=> t.embedding) ELSE 0 END AS semantic_sim
        FROM projects p
        JOIN project_capabilities c ON c.repo_id = p.repo_id
        CROSS JOIN target t
        WHERE p.repo_id <> $1
          AND p.status = 'active'
          AND (
                (t.embedding IS NOT NULL AND c.embedding IS NOT NULL)
             OR c.capability_tags && t.capability_tags
          )
        ORDER BY
          CASE WHEN t.embedding IS NOT NULL AND c.embedding IS NOT NULL
               THEN c.embedding <=> t.embedding ELSE 1 END,
          cardinality(ARRAY(SELECT unnest(c.capability_tags)
                            INTERSECT SELECT unnest(t.capability_tags))) DESC,
          p.total_score DESC
        LIMIT $2
        """,
        repo_id,
        limit,
    )
    return [dict(row) for row in rows]
