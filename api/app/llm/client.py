"""LLM 客户端：阿里云百炼（DashScope）OpenAI 兼容模式。

设计要点（对应需求文档 11.3 降级方案）：
- 无 API Key 时 available=False，调用方走规则降级路径，不抛异常
- 超预算时自动关闭非必要调用（理由生成），保留匹配排序
- JSON 输出做容错解析：模型偶尔会包 ```json 代码块或加解释文字
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

_JSON_BLOCK = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)

# 百炼计费（元/千 token）。
#
# ⚠️ 这张表只用于「月度预算刹车」的粗略估算，不是对账依据。
# 新模型（qwen3.7/3.8 系列）的单价我没有权威来源，这里按同档位历史价推测填入，
# 实际单价请在百炼控制台「模型广场 → 计费说明」核对后修正。
# 未收录的模型走 DEFAULT_PRICE，取的是偏高的保守值 —— 宁可提前触发预算刹车，
# 也不要因为低估价格而超支。
PRICE_PER_1K_CNY: dict[str, tuple[float, float]] = {
    # model: (input, output)
    # ── 当前在用（2026-08 百炼在售最新版本）──
    "qwen3.8-max": (0.0024, 0.0096),          # 估算，旗舰档
    "qwen3.7-max": (0.0024, 0.0096),          # 估算
    "qwen3.7-plus": (0.0008, 0.002),          # 估算，plus 档
    "qwen3.7-flash": (0.00015, 0.0003),       # 估算，flash 档
    "qwen3.7-text-embedding": (0.0005, 0.0),  # 估算
    # ── 旧版本，保留以便回滚比对 ──
    "qwen-plus": (0.0008, 0.002),
    "qwen-max": (0.0024, 0.0096),
    "qwen-turbo": (0.0003, 0.0006),
    "qwen-flash": (0.00015, 0.0003),
    "text-embedding-v4": (0.0005, 0.0),
    "text-embedding-v3": (0.0005, 0.0),
}
DEFAULT_PRICE = (0.0024, 0.0096)


class LLMUnavailable(RuntimeError):
    """LLM 不可用且调用方要求必须有 LLM 时抛出。"""


@dataclass
class UsageStat:
    calls: int = 0
    failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_cny: float = 0.0
    by_model: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "failures": self.failures,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_cny": round(self.cost_cny, 4),
            "by_model": dict(self.by_model),
        }


USAGE = UsageStat()


def _estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    price_in, price_out = PRICE_PER_1K_CNY.get(model, DEFAULT_PRICE)
    return prompt_tokens / 1000 * price_in + completion_tokens / 1000 * price_out


def parse_json_response(text: str) -> Any:
    """从模型输出里抠出 JSON。失败抛 ValueError。"""
    if not text:
        raise ValueError("empty response")
    candidate = text.strip()

    match = _JSON_BLOCK.search(candidate)
    if match:
        candidate = match.group(1).strip()

    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass

    # 退一步：取第一个 { 到最后一个 } / 第一个 [ 到最后一个 ]
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = candidate.find(opener), candidate.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(candidate[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"cannot parse JSON from response: {text[:200]}")


class LLMClient:
    def __init__(self) -> None:
        settings = get_settings()
        self._api_key = settings.llm_api_key.strip()
        self._base_url = settings.llm_base_url.rstrip("/")
        self._budget = settings.llm_monthly_budget_cny
        self._client: httpx.AsyncClient | None = None

    @property
    def available(self) -> bool:
        return bool(self._api_key)

    @property
    def over_budget(self) -> bool:
        return self._budget > 0 and USAGE.cost_cny >= self._budget

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(60.0, connect=10.0),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post(self, path: str, payload: dict[str, Any], max_retries: int = 3) -> dict[str, Any]:
        client = await self._http()
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                response = await client.post(path, json=payload)
                if response.status_code == 429 or response.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"retryable status {response.status_code}: {response.text[:200]}",
                        request=response.request,
                        response=response,
                    )
                response.raise_for_status()
                return response.json()
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < max_retries - 1:
                    await asyncio.sleep(2**attempt)
        USAGE.failures += 1
        raise LLMUnavailable(f"LLM request failed after {max_retries} attempts: {last_error}")

    def _record(self, model: str, usage: dict[str, Any] | None) -> None:
        USAGE.calls += 1
        USAGE.by_model[model] = USAGE.by_model.get(model, 0) + 1
        if not usage:
            return
        prompt_tokens = int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        USAGE.prompt_tokens += prompt_tokens
        USAGE.completion_tokens += completion_tokens
        USAGE.cost_cny += _estimate_cost(model, prompt_tokens, completion_tokens)

    # ── Chat ────────────────────────────────────────
    async def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> str:
        if not self.available:
            raise LLMUnavailable("LLM_API_KEY not configured")

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.monotonic()
        data = await self._post("/chat/completions", payload)
        self._record(model, data.get("usage"))
        log.debug("chat model=%s took=%.2fs", model, time.monotonic() - started)

        choices = data.get("choices") or []
        if not choices:
            raise LLMUnavailable(f"no choices in response: {str(data)[:200]}")
        return choices[0].get("message", {}).get("content") or ""

    async def chat_json(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> Any:
        """要求 JSON 输出。json_mode 被模型拒绝时退化为普通调用 + 容错解析。"""
        try:
            text = await self.chat(
                model, messages, temperature=temperature, max_tokens=max_tokens, json_mode=True
            )
        except LLMUnavailable:
            raise
        except Exception:  # noqa: BLE001
            text = await self.chat(
                model, messages, temperature=temperature, max_tokens=max_tokens, json_mode=False
            )
        return parse_json_response(text)

    # ── Embedding ───────────────────────────────────
    async def embed(self, texts: list[str], model: str, dimensions: int) -> list[list[float]]:
        """百炼 embedding 单次上限 10 条，这里只处理一个分片，分片由调用方做。"""
        if not self.available:
            raise LLMUnavailable("LLM_API_KEY not configured")
        if not texts:
            return []

        payload = {"model": model, "input": texts, "dimensions": dimensions, "encoding_format": "float"}
        data = await self._post("/embeddings", payload)
        self._record(model, data.get("usage"))

        items = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
        vectors = [item["embedding"] for item in items]
        if len(vectors) != len(texts):
            raise LLMUnavailable(f"embedding count mismatch: got {len(vectors)}, want {len(texts)}")
        return vectors


_client_instance: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client_instance
    if _client_instance is None:
        _client_instance = LLMClient()
    return _client_instance


async def close_llm() -> None:
    global _client_instance
    if _client_instance is not None:
        await _client_instance.aclose()
        _client_instance = None


def reset_llm() -> None:
    """测试或改 Key 后重建客户端。"""
    global _client_instance
    _client_instance = None
