"""Embedding 生成（需求文档 4.5）+ 无 Key 时的本地降级向量（11.3）。

降级方案用 feature hashing（哈希技巧）把文本映射到同维度空间：
纯词法重叠，语义能力远弱于真实 embedding，但保证
① 维度一致，DB schema 和检索代码不用改；
② 确定性，同样文本永远同一向量；
③ 查询向量和文档向量用同一函数，cosine 仍然有区分度。
配了 LLM_API_KEY 后自动切换到 text-embedding-v4，无需改任何代码。
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any, Iterable, Sequence

from app.config import embedding_dims, get_rules, get_settings
from app.llm.client import LLMUnavailable, get_llm

log = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9\u4e00-\u9fff][a-z0-9_\-\.\u4e00-\u9fff]*")

# 这些词在项目描述里到处都是，不携带区分信息
_STOPWORDS = frozenset(
    """
    a an the and or of for to in on with without is are be been being this that
    it its as at by from you your we our they their he she can will would should
    use used using uses used easy simple fast quick new more most all any some
    project projects repo repository github library lib framework tool tools
    open source opensource free based support supports supported build built
    make makes made get gets got run runs running write written also just very
    如果 并且 以及 一个 这个 那个 可以 使用 用于 通过 提供 支持 实现 我们 它的 的 了 和 与 或
    """.split()
)


def tokenize(text: str) -> list[str]:
    if not text:
        return []
    tokens = _TOKEN.findall(text.lower())
    out: list[str] = []
    for token in tokens:
        token = token.strip("-._")
        if len(token) < 2 or token in _STOPWORDS or token.isdigit():
            continue
        out.append(token)
        # 中文按字再切一遍，弥补没有分词器
        if any("\u4e00" <= ch <= "\u9fff" for ch in token) and len(token) > 1:
            out.extend(ch for ch in token if "\u4e00" <= ch <= "\u9fff")
    return out


def _hash_bucket(token: str, dims: int) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    # 最低位决定符号，减少哈希碰撞造成的系统性偏置
    return value % dims, 1.0 if value & 1 else -1.0


def local_embedding(text: str, dims: int | None = None) -> list[float]:
    """确定性哈希向量，L2 归一化后可直接做 cosine。"""
    dims = dims or embedding_dims()
    vector = [0.0] * dims
    tokens = tokenize(text)
    if not tokens:
        # 全零向量在 pgvector 的 cosine 距离下是未定义的，给个固定基向量
        vector[0] = 1.0
        return vector

    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1

    total = len(tokens)
    for token, count in counts.items():
        # sublinear tf，压制高频词
        weight = (1.0 + math.log(count)) / math.sqrt(total)
        index, sign = _hash_bucket(token, dims)
        vector[index] += sign * weight

    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        vector[0] = 1.0
        return vector
    return [v / norm for v in vector]


def build_embedding_text(
    capability_summary: str | None,
    capability_tags: Sequence[str] | None,
    use_cases: Sequence[str] | None,
    description: str | None,
) -> str:
    """需求文档 4.5 规定的拼接格式。"""
    return (
        f"{capability_summary or ''}. "
        f"能力: {', '.join(capability_tags or [])}. "
        f"场景: {', '.join(use_cases or [])}. "
        f"{description or ''}"
    ).strip()


def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


async def embed_texts(texts: Sequence[str], *, allow_degraded: bool = True) -> tuple[list[list[float]], str]:
    """返回 (向量列表, 使用的方式)。方式 ∈ {'llm', 'local'}。

    百炼 embedding 单次最多 10 条，这里按 rules.yaml 的 embedding_batch_size 分片。
    任何一片失败就整体退回本地降级，避免一半真向量一半假向量混在同一索引里
    ——那样 cosine 距离完全没有可比性，比全用降级更糟。
    """
    dims = embedding_dims()
    if not texts:
        return [], "local"

    settings = get_settings()
    llm = get_llm()
    if llm.available:
        rules = get_rules()
        model = settings.llm_embedding_model
        batch_size = int(rules.get("capability_generation.embedding_batch_size") or 10)
        try:
            vectors: list[list[float]] = []
            for chunk in _chunks(list(texts), batch_size):
                # 8192 token 上限，按字符粗暴截断足够安全
                safe = [t[:6000] if t else " " for t in chunk]
                vectors.extend(await llm.embed(list(safe), model, dims))
            return vectors, "llm"
        except LLMUnavailable as exc:
            log.warning("embedding via LLM failed, falling back to local: %s", exc)
            if not allow_degraded and not settings.llm_allow_degraded:
                raise
    elif not (allow_degraded and settings.llm_allow_degraded):
        raise LLMUnavailable("LLM_API_KEY not configured and degraded mode disabled")

    return [local_embedding(t, dims) for t in texts], "local"


async def embed_one(text: str) -> tuple[list[float], str]:
    vectors, mode = await embed_texts([text])
    return vectors[0], mode


def to_pgvector(vector: Sequence[float]) -> str:
    """pgvector 通过文本形式写入，格式必须是 '[1,2,3]'。"""
    return "[" + ",".join(f"{v:.7g}" for v in vector) + "]"


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)
