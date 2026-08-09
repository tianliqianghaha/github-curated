"""配置加载：rules.yaml（业务规则） + 环境变量（凭据与开关）。

规则和凭据分开管理是刻意的：rules.yaml 进 Git 可审计可回滚（需求文档 5.1
"配置：Git 仓库 + DB"），凭据只在 .env 里。
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # 基础设施
    database_url: str = "postgresql://postgres:postgres@localhost:5432/gh_curated"
    meilisearch_url: str = "http://localhost:7700"
    meili_master_key: str = ""
    redis_url: str = "redis://localhost:6379/0"
    rules_path: str = "config/rules.yaml"

    # 连接池（asyncpg）：高峰期连接不足会在池外排队，长任务（采集/评分）
    # 占用连接久，max_queries 到期自动回收连接避免畸形连接越积越多
    db_pool_min_size: int = 2
    db_pool_max_size: int = 16
    db_pool_max_queries: int = 50000
    db_pool_command_timeout: float = 60.0

    # GitHub
    github_token: str = ""
    github_tokens: str = ""

    # LLM（阿里云百炼 OpenAI 兼容模式）
    llm_provider: str = "dashscope"
    llm_api_key: str = ""
    llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_model_intent: str = "qwen-plus"
    llm_model_reason: str = "qwen-plus"
    llm_model_compare: str = "qwen-max"
    llm_model_capability: str = "qwen-plus"
    llm_embedding_model: str = "text-embedding-v4"
    llm_embedding_dims: int = 1536
    llm_allow_degraded: bool = True
    llm_monthly_budget_cny: float = 500.0

    # BigQuery
    bigquery_enabled: bool = False
    bigquery_project: str = ""

    # 管理
    admin_token: str = ""
    scheduler_enabled: bool = True

    # 站点
    site_name: str = "GitHub 精品项目严选"
    site_url: str = "http://localhost:3000"
    api_public_url: str = "http://localhost:8000"
    export_dir: str = "exports"

    # Newsletter
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    @property
    def github_token_list(self) -> list[str]:
        """支持多 token 轮换以突破 5000/h 配额上限。"""
        tokens = [t.strip() for t in self.github_tokens.split(",") if t.strip()]
        if self.github_token.strip() and self.github_token.strip() not in tokens:
            tokens.insert(0, self.github_token.strip())
        return tokens

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key.strip())

    @property
    def asyncpg_dsn(self) -> str:
        """asyncpg 不认 postgresql+driver 形式的 URL。"""
        return self.database_url.replace("postgresql+asyncpg://", "postgresql://")


class Rules:
    """rules.yaml 的只读访问器，支持 'a.b.c' 点路径取值。"""

    def __init__(self, data: dict[str, Any]):
        self._data = data

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def section(self, name: str) -> dict[str, Any]:
        value = self._data.get(name, {})
        return value if isinstance(value, dict) else {}

    @property
    def raw(self) -> dict[str, Any]:
        return self._data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


@lru_cache(maxsize=1)
def get_rules() -> Rules:
    path = Path(get_settings().rules_path)
    if not path.is_absolute():
        # 兼容从仓库根目录或 api/ 目录启动
        for base in (Path.cwd(), Path(__file__).resolve().parents[2], Path("/app")):
            candidate = base / path
            if candidate.exists():
                path = candidate
                break
    if not path.exists():
        raise FileNotFoundError(f"rules.yaml not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        return Rules(yaml.safe_load(fh) or {})


def reload_rules() -> Rules:
    """管理接口热更新规则时调用。"""
    get_rules.cache_clear()
    return get_rules()


# 环境变量优先于 rules.yaml 的模型配置（部署期可临时切模型不改 Git）
def model_for(purpose: str) -> str:
    s, r = get_settings(), get_rules()
    mapping = {
        "intent": (s.llm_model_intent, r.get("matching.intent_llm_model")),
        "reason": (s.llm_model_reason, r.get("matching.reason_llm_model")),
        "compare": (s.llm_model_compare, r.get("matching.compare_llm_model")),
        "capability": (s.llm_model_capability, r.get("capability_generation.llm_model")),
    }
    env_value, rule_value = mapping.get(purpose, ("", ""))
    explicitly_set = os.getenv(f"LLM_MODEL_{purpose.upper()}")
    if explicitly_set:
        return explicitly_set
    return rule_value or env_value


def embedding_dims() -> int:
    r = get_rules()
    return int(r.get("capability_generation.embedding_dims") or get_settings().llm_embedding_dims)
