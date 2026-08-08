# 贡献指南

先谢谢你愿意花时间。这个项目的核心不是代码量，而是**筛选规则的可信度** —— 所以贡献时最重要的事是：让规则的每次改动都可解释、可验证、可回滚。

## 快速上手

```bash
git clone https://github.com/tianliqianghaha/github-curated.git
cd REPO
cp .env.example .env
# 至少填 POSTGRES_PASSWORD / MEILI_MASTER_KEY / ADMIN_TOKEN（可用 openssl rand -hex 24 生成）
# GITHUB_TOKEN 和 LLM_API_KEY 可以先留空，系统会降级运行

./scripts/deploy.sh
```

本地开发时，后端可以脱离容器跑（连容器里的 PG/Redis/Meilisearch）：

```bash
docker compose up -d postgres redis meilisearch
cd api && python -m venv .venv && .venv/bin/pip install -r requirements.txt
cd .. && ./scripts/dev-api.sh          # 起在 127.0.0.1:8000

cd web && npm install && npm run dev   # 起在 :3000
```

## 跑测试

```bash
cd api
python -m pytest tests/ -m "not integration"   # 纯逻辑，秒级，不需要任何服务
python -m pytest tests/                        # 含集成测试，需要 PG/Redis/Meilisearch
```

集成测试用独立的 `repo_id` 段（990000001+）灌假数据，跑完自动清理，**不消耗 GitHub 配额、不调用 LLM**。
测试默认把 `LLM_API_KEY` 置空强制走降级路径，所以本地跑测试不会产生任何 API 费用。

## 几条硬性要求

### 1. Bug 修复必须带回归测试

这个项目踩过的坑几乎全是"外部系统的返回不像文档说的那样"。例如：

- GitHub GraphQL 的 `nodes` 数组里会混 `null`
- 资源超限时 GitHub **仍返回 HTTP 200**，只在 `errors` 里塞 `RESOURCE_LIMITS_EXCEEDED` 并把嵌套字段设为 `null`
- 百炼的 `text-embedding-v4` 会下架

这类问题只靠人工测试发现不了，也极易复发。所以修 bug 时请一并加测试，
参考 `tests/test_collector.py`、`tests/test_discovery.py` —— 它们都用假响应离线复现真实故障。

### 2. 筛选与评分逻辑改动要有数据支撑

规则参数一律放 `config/rules.yaml`，**不要硬编码**。改完请跑：

```bash
api/.venv/bin/python scripts/calibrate-scoring.py --target 10000
```

在 PR 里说明对池子规模的影响（例如"入选线 82→80 后 active 从 4200 变为 5100"）。
`config/rules.yaml` 的 8 维权重必须**恰好加总为 100**，CI 会强制校验。

### 3. 涉及 GitHub API 的改动要算配额

三套独立预算，别打满：

| 资源 | 上限 |
|---|---|
| REST | 5,000 / 小时 |
| GraphQL | 5,000 点 / 小时 |
| Search | **30 次 / 分钟** |

已知的坑：
- `graphql_batch_size` 实测 **5 个就触发资源超限**，且 GitHub 不报错只给 null。CI 会拦住 >4 的配置。
- Search API 每个查询硬上限 **1000 条结果**，所以候选发现必须递归分段（见 `iter_candidates`）。

### 4. 外部调用失败必须降级，不能崩

采集是批量作业，一个仓库的辅助接口报错**不能**让整批丢失。同理，LLM 不可用时
意图解析要回退关键词、理由生成要回退模板 —— 参考 `app/llm/client.py` 和 `app/match/intent.py`。

### 5. 不要提交凭据

`.env` 已在 `.gitignore` 里。提交前请确认：

```bash
git diff --cached | grep -iE 'ghp_|sk-|password|secret'
```

## 代码风格

- Python：类型注解齐全，`from __future__ import annotations`，异步优先
- 注释写**为什么**，不写做什么。特别是"这里为什么用了看起来更绕的写法"
- TypeScript：`strict` 模式，服务端组件与客户端组件边界清楚
  （纯函数放 `lib/`，**不要**从 `'use client'` 文件里 import 到服务端组件 —— Next.js 会把它替换成客户端引用代理）

## 提 PR 之前

1. 单测全绿
2. 前端改动跑过 `npm run build`
3. 填完 PR 模板的自查清单

## 项目定位

一句话：**这不是 GitHub 热度排行榜，是需求匹配引擎。**

评价一个功能建议是否契合，看它是否服务于"帮用户 30 秒内找到对的项目"。
单纯增加数据维度、增加榜单类型，通常不在这个方向上。
