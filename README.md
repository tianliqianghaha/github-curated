<div align="center">

# GitHub 精品项目严选

**带着需求来，带着答案走 —— 不是找最火的项目，是找对的项目。**

[![CI](https://github.com/tianliqianghaha/github-curated/actions/workflows/ci.yml/badge.svg)](https://github.com/tianliqianghaha/github-curated/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![Next.js 14](https://img.shields.io/badge/Next.js-14-black.svg)](https://nextjs.org/)
[![Tests](https://img.shields.io/badge/tests-240%20passing-brightgreen.svg)](api/tests)

[English](README.en.md) · **简体中文** · [贡献指南](CONTRIBUTING.md) · [更新日志](CHANGELOG.md)

</div>

---

从 GitHub 严选生产可用项目，用 AI 理解每个项目"能解决什么问题"。

## 为什么需要它

GitHub 有 4 亿多个仓库。搜 `authentication` 会得到成千上万个按 star 排序的结果 ——
star 告诉你的是哪个**火**，不是哪个**还在维护**、哪个**文档能看**、哪个**适合你**。

而人真正想问的是：

> 「我要给 Django 项目加 SSO，团队很小，必须能自部署。」

按 star 排序永远回答不了这个问题。

**不是**热度排行榜，**不是** awesome 清单，**是**需求匹配引擎。

---

## 快速开始

```bash
git clone https://github.com/tianliqianghaha/github-curated.git
cd REPO

cp .env.example .env        # 至少填 POSTGRES_PASSWORD / MEILI_MASTER_KEY / ADMIN_TOKEN
vim .env                    # GITHUB_TOKEN 和 LLM_API_KEY 可先置空（降级运行）

./scripts/deploy.sh         # 构建 + 启动 + 健康检查
./scripts/bootstrap-data.sh # 首次采集入库（需要 GITHUB_TOKEN）
```

站点 `http://<服务器IP>:3000` · API 文档 `http://127.0.0.1:8000/docs`

---

## 必须配置的两个 Key

系统在缺少 Key 时会**降级运行而不是崩溃**，但功能会显著受限。

### 1. GITHUB_TOKEN（硬需求）

| | 无 Token | 有 Token |
|---|---|---|
| REST API | 60 次/小时 | 5,000 次/小时 |
| GraphQL | **完全不可用** | 5,000 点/小时 |
| 能拿到的字段 | 基础元数据 | + commit统计 / contributors / Release / Issue活跃度 / 根目录文件 |

**没有 token 的实际后果**（已在本机实测）：`contributors_count`、`commit_count_*`、`depended_on_by_count`、`star_gain_*` 全部为 0
→ 第二层硬门槛的 `min_contributors≥2` 会淘汰几乎所有项目
→ 评分的「近期活跃度(20分)」「增长势能(15分)」「被依赖数(13分)」共 48 分几乎拿不到

**创建方式**：GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic) → Generate new token
**权限只勾 `public_repo`**（只读公开仓库，不能改代码/删仓库/看私有库）。

### 2. LLM_API_KEY（阿里云百炼）

已按百炼 OpenAI 兼容模式对接，`.env` 里默认值即可直接用：

已实测百炼在售模型列表并选用当前最新版本（2026-08）：

| 用途 | 模型 | 选型理由 |
|---|---|---|
| 意图解析 / 推荐理由 / 能力标注 | `qwen3.7-plus` | 最新 plus 档。高频路径，输出精简、JSON 稳定（实测回一个字用 39 token） |
| 对比分析 | `qwen3.8-max` | 最新旗舰。用户主动触发、频次低，值得用最强的 |
| 语义向量 | `qwen3.7-text-embedding` **dimensions=1536** | 当前唯一在售向量模型（`text-embedding-v4` 已下架） |

两个关键实测结论：

- **`text-embedding-v4` 已不在可用列表**，原配置会直接失败。已切到 `qwen3.7-text-embedding`。
- 该模型支持 2560/2048/1536/1024/768 维。**选 1536 而非最高的 2560**，因为
  pgvector 的 ivfflat/hnsw 索引上限是 **2000 维** —— 用 2560 虽然精度略高但无法建索引，
  只能全表顺序扫描。1536 同时与需求文档的 `VECTOR(1536)` 表结构一致，零迁移。
- `qwen3.8-max` / `qwen3.7-flash` 带内部思考，回一个字分别烧 103 / 205 token，
  所以高频的意图解析没用它们。

> 百炼 embedding 接口**单次最多 10 条**，代码已按此分片。

**降级模式的真实局限**（已实测）：无 Key 时向量走本地哈希实现，**跨语言几乎无区分度** —— 中文查询"搭建企业知识库RAG"与英文项目描述的 cosine 相似度甚至低于无关项目。对策是降级意图解析内置了中英双语关键词→能力标签词典，让标签交集承担排序区分度。但这只是兜底，**AI 匹配要达到设计效果必须配 Key**。

配好 Key 后的实测对比（同一批 10 个真实项目）：

| | 降级模式 | 真实 LLM |
|---|---|---|
| 意图置信度 | 0.44（关键词法） | 0.85–0.90 |
| 向量 | 本地哈希 | qwen3.7-text-embedding |
| 推荐理由 | 模板拼装 | LLM 生成，会主动指出不匹配并建议替代方案 |
| 5 个测试查询 Top-1 准确率 | 4/5 | **5/5** |

---

## 架构

```
┌─────────────────────────────────────────────────────────┐
│  web (Next.js 14)  :3000    ← 唯一对外端口              │
│    /api/[...path] 运行时反代 → api:8000                 │
└───────────────────────┬─────────────────────────────────┘
┌───────────────────────▼─────────────────────────────────┐
│  api (FastAPI)  127.0.0.1:8000                          │
│  ├─ collectors/  GitHub GraphQL + REST + README + SBOM  │
│  ├─ pipeline/    五层漏斗 · 8维评分 · 分类 · 能力画像    │
│  ├─ match/       意图解析 · 六步匹配 · 理由 · 对比       │
│  ├─ llm/         百炼客户端 · Prompt · Embedding        │
│  ├─ routers/     explore / match / admin / 分发 / MCP   │
│  └─ scheduler    APScheduler 每日/每周/每月/实时         │
└───────────────────────┬─────────────────────────────────┘
┌───────────────────────▼─────────────────────────────────┐
│ PostgreSQL16+pgvector  Meilisearch     Redis            │
│ 主库 + 1536维向量      关键词/补全     缓存/排行/会话    │
└─────────────────────────────────────────────────────────┘
```

内存分配按本机 8GB 实际调优（需求文档按 16GB 给的 `shared_buffers=4GB` 已下调为 1.5GB）：
PG 3G / Meili 1G / Redis 768M / api 1.5G / web 1G。

---

## 核心设计说明

### 五层漏斗（`config/rules.yaml` 可调，改完 `POST /v1/admin/rules/reload` 热生效）

| 层 | 规则 | 说明 |
|---|---|---|
| 0 | 黑名单拦截 + 类型/AI 标记 | 黑名单直接丢弃，其余只标记不过滤 |
| 1 | ≥1000⭐ + 365天内有Commit + 非Fork/归档 | 白名单也不能豁免地板 |
| 2 | OSI License + README≥500字含使用说明 + Contributors≥2 + 365天内有Commit | 四条 AND；白名单**只**能豁免 `min_contributors` |
| 3 | 万星/3000Fork/80人/1000被依赖/暴涨 + 前置合规校验 | 不通过合规则回退积分制 |
| 4 | 8维100分制，≥82入选，60-81观察池 | 文档(18)和被依赖(13)为核心权重 |

**评分曲线是实现时设计的**（文档只给了各维度满分）。曲线全部用分段线性插值，阈值写在 `api/app/pipeline/scoring.py` 顶部常量里。**必须用真实数据标定**：

```bash
api/.venv/bin/python scripts/calibrate-scoring.py --target 10000
```

会输出各维度得分率、分数分布、达到目标池子大小所需的阈值、以及数据完整性诊断。

### 状态流转的缓冲设计

`active → watch → removed`：连续 3 次重评未达标才移除，曾是 active 的项目即使算出 removed 也先降到 watch 缓冲一次。这是为了避免单次数据抓取抖动（如 contributors 接口偶发超时返回 0）就把好项目踢出池子。

### 能力画像三层叠加

规则层（零成本、即时可用）→ LLM 层（合并而非替换，规则层的硬证据保留）→ 人工校准（`reviewed=true` 的记录永不被自动流程覆盖）。

规则层置信度天花板压在 0.6，明确低于 LLM 层，保证 LLM 有覆盖它的余地。

---

## 常用运维命令

```bash
./scripts/healthcheck.sh                    # 健康 + 告警 + 任务状态 + 资源占用
./scripts/backup.sh                         # PG 备份 + Meili 快照 + 配置（保留最近14份）
docker compose logs -f api                  # 实时日志
docker compose restart api                  # 重启

A=$(grep '^ADMIN_TOKEN=' .env | cut -d= -f2)
curl -X POST localhost:8000/v1/admin/jobs/daily_sync    -H "X-Admin-Token: $A"
curl -X POST localhost:8000/v1/admin/jobs/weekly_full   -H "X-Admin-Token: $A"
curl -X POST localhost:8000/v1/admin/jobs/evaluate      -H "X-Admin-Token: $A"
curl -s localhost:8000/v1/admin/dashboard -H "X-Admin-Token: $A" | python3 -m json.tool
```

可触发的任务：`daily_sync` `weekly_full` `monthly_reeval` `evaluate` `capabilities`
`sync_search` `refresh_redis` `snapshot_growth` `reclassify` `dependents` `detect_risks` `rebuild_vector_index`

定时任务（UTC，容器内 APScheduler 自动执行）：每日 02:00 增量同步 · 每周日 04:00 全量 + 导出 · 每月1日 06:00 重评 · 每小时30分 实时风险扫描。

---

## 测试

```bash
cd api
.venv/bin/python -m pytest tests/ -m "not integration"   # 156 个纯逻辑单测，无外部依赖
.venv/bin/python -m pytest tests/                        # 209 个（含 53 个集成测试）
```

集成测试需要 PG/Redis/Meilisearch 运行，用独立 repo_id 段（990000001+）灌假数据，跑完自动清理，不消耗 GitHub 配额。

测试覆盖：五层漏斗各层淘汰路径、8维评分不超满分、7种惩罚与豁免、状态流转缓冲、
repo_kind/AI五路信号识别、README特征提取、能力画像合并与噪音过滤、意图解析（中英）、
匹配评分公式各分项、多样性去重、理由/对比模板降级、LLM JSON 容错、全部 API 端点、
公开接口不泄漏非 active 项目、缓存命中与失效、管理鉴权、导出/RSS/MCP。

---

## 目录结构

```
├── config/rules.yaml           # 筛选/评分/匹配全部规则（唯一事实来源，进 Git）
├── db/migrations/              # 表结构（启动时自动执行，幂等）
├── api/
│   ├── app/
│   │   ├── config.py  db.py  cache.py  search.py  main.py  scheduler.py
│   │   ├── collectors/github.py
│   │   ├── pipeline/  classify · scoring · funnel · capabilities · sync
│   │   ├── match/     intent · engine · reasons · compare
│   │   ├── llm/       client · prompts · embeddings
│   │   └── routers/   explore · discovery · projects · match · admin · distribution
│   └── tests/         209 个测试
├── web/
│   ├── app/           / match explore project ai lists leaderboard about api-docs
│   ├── components/    ProjectCard · MatchClient · ExploreClient · CompareClient · …
│   └── lib/           api · types · store · format
├── scripts/           deploy · bootstrap-data · backup · healthcheck · calibrate-scoring
└── docker-compose.yml
```

---

## 已知限制

1. **增长指标需要时间积累**：GitHub API 不提供历史 Star 数，`star_gain_*` 靠系统每天自建快照做差分。首次运行全为 0，需连续跑满 30 天才有完整口径。
2. **被依赖数（13分权重）**：需求文档指定用 BigQuery Dependency Graph，需 GCP 账号。未配置时降级为抓取 GitHub dependents 网页（非官方接口，可能随页面改版失效）。`BIGQUERY_ENABLED=true` 后需自行补齐 `_refresh_dependents_bigquery` 的查询语句。
3. **评分阈值未经大样本标定**：当前 82 分入选线来自需求文档，但分数曲线是实现时设计的。必须用 `calibrate-scoring.py` 对真实数据标定后再定稿。
4. **前端未做浏览器端可视化验收**：本次交付通过构建产物、全部路由 HTTP 200、以及客户端所调 API 的直接验证确认可用，但**未在真实浏览器里逐页确认渲染效果**（沙箱浏览器无法访问本机 localhost）。建议你打开站点亲自过一遍。
5. **README 中文分词**：本地降级向量对中文按单字切分，没有接分词器，中文语义检索质量有限（配 Key 后由 embedding 模型解决）。

---

## 配置双 Key 后修复的 4 个真实 Bug

这些 bug **只有在真实 token / 真实 LLM 下才会暴露**，是这次联调抓出来的：

| Bug | 影响 | 根因 |
|---|---|---|
| GraphQL `nodes` 数组含 `null` 元素 | 单个脏节点让整批 25 个仓库采集全部崩溃 | 假设每个 node 都是 dict，直接 `.get()` |
| **`graphql_batch_size: 25` 系统性静默失败** | **整库的 commit/Release/Issue 统计全写成 0**，48 分的评分维度永远拿不到分 | GitHub 资源超限时仍返回 HTTP 200，只在 errors 里塞 `RESOURCE_LIMITS_EXCEEDED` 并把嵌套字段设为 null；而我把这些错误降级成 debug 日志吞掉了。实测 batch=5 触发超限、batch=12 直接 504 |
| `snapshot_growth` 日期运算 | 增长差分从未成功执行，增长势能（15 分）永远为 0 | `$1 - INTERVAL '7 days'` 产生 timestamp 无法与 date 列比较，且 asyncpg 把 `$1` 推断成 interval |
| `text-embedding-v4` 已下架 | Embedding 调用直接失败 | 百炼模型列表已迭代到 `qwen3.7-text-embedding` |

修复措施除了改正逻辑，还做了两件防复发的事：

1. **GraphQL 错误不再静默**：`RESOURCE_LIMITS_EXCEEDED` 单独抛 `QueryTooHeavy`，其余非预期错误升级为 WARNING 日志。静默的 GraphQL 错误会直接变成数据质量事故。
2. **自适应批量拆分**：遇资源超限自动对半拆分递归重试，单仓库仍过重则降级走 REST。查询开销取决于仓库自身体量（kubernetes 单个就接近上限，小仓库 10 个一批也没事），写死批量只能取最保守值。

修复后评分随数据补全逐级上升，可直接印证各维度真的生效了：

| 阶段 | 评分区间 |
|---|---|
| 无 token（REST 降级） | 33–46 |
| GraphQL 修复后（活跃度/版本生效） | 55–69 |
| 被依赖数补齐后 | **65–82** |

---

## 评分标定现状

```bash
api/.venv/bin/python scripts/calibrate-scoring.py --target 10000
```

当前样本（10 个手工指定的顶级项目）的输出：

- 数据完整性：contributors 缺失 0/10、commit 统计缺失 0/10、被依赖数缺失 1/10
- **增长势能仍为 0%** —— GitHub 不提供历史 star 数，需系统连续跑满 30 天自建快照。
  差分逻辑已用注入合成快照的方式验证过（注入 -5000 star 精确算出 +5000），逻辑正确，只是缺时间。
- 标定工具报告「Stars/协作规模/版本管理 几乎满分，没有区分度」—— 这是**样本偏差**而非缺陷：
  我采的 10 个都是 5 万星以上的头部项目。扩大到几千个多样化项目后这些维度自然会拉开。
  **阈值定稿必须等大样本采集完成后再做。**
