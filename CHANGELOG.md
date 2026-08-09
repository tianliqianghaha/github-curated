# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [Unreleased]

### 已实现

**数据层**
- GitHub 采集器：GraphQL 批量拉取 + REST 兜底 + README + SBOM 依赖 + contributors 精确校准
- 候选发现：递归自适应星级分段，超限自动对半拆分，单一星数超限时降级按年/按月切分
- 五层筛选漏斗：黑名单 → 绝对地板 → 有用性硬门槛 → 自动通道 → 8 维积分
- 8 维 100 分制评分 + 7 类衰减惩罚 + 高依赖豁免
- 状态流转：active / watch / removed，连续 3 次未达标才移除（避免数据抖动误杀）
- 增长指标：每日快照差分（GitHub 不提供历史 star 数）

**AI 层**
- 能力画像三层叠加：规则提取 → LLM 标注 → 人工校准（已审核记录不被自动覆盖）
- repo_kind 分类 + AI 相关性五路信号投票识别
- 语义向量：阿里云百炼 `qwen3.7-text-embedding` 1536 维，pgvector ivfflat 索引
- 无 Key 时全面降级：关键词意图解析（含中英双语能力词典）、本地哈希向量、模板理由

**体验层**
- AI 对话匹配：意图解析 → 硬约束过滤 → 向量+标签召回 → 场景加权 → 多样性去重 → LLM 生成理由
- 多轮追问细化、项目对比、双向联动（筛选↔匹配无损切换）、我的技术栈
- 结构化筛选：20+ 维度，卡片/表格双视图
- Next.js 14 前端 10 个页面，含评分雷达图与增长趋势图

**分发与运维**
- REST API、静态导出（JSON/CSV/Markdown）、RSS、Newsletter、MCP Server
- 管理后台：观察池、黑白名单、能力标签人工校准、审计日志、查询日志分析
- 7 个定时任务：高频 backfill 建池 + 每日增量 + 每周发现/全量 + 每月重评 + 每小时风险扫描
- 255 个自动化测试（201 单测含 10 个发现算法 + 54 集成）

### 代码评审加固

**安全**
- `/admin/projects` 的 ORDER BY 增加应用侧显式白名单校验（纵深防御，不依赖框架的 `Literal` 运行时校验）
- 新增 admin 白名单单测：合法值放行 / 注入样例（子查询、分号拼接等）一律 400

**稳定性与可观测性**
- PostgreSQL 连接池参数配置化：`DB_POOL_MIN_SIZE` / `DB_POOL_MAX_SIZE` / `DB_POOL_MAX_QUERIES` / `DB_POOL_COMMAND_TIMEOUT` 环境变量（默认值保持原硬编码值，兼容现有部署）
- 所有 API 响应增加 `X-API-Version` 头（为 v2 演进提供版本信号）
- docker-compose 的 Meilisearch 健康检查由二进制 `--help` 改为 HTTP `GET /health` 探活，容器未就绪不再误报健康

**前端体验**
- 新增根 Error Boundary（`error.tsx`）：任意页面渲染异常不再白屏，提供重试/回首页
- 新增 404 页（`not-found.tsx`）：与品牌风格一致的深色主题错误页
- 新增 `/explore`、`/ai`、`/lists` 路由级加载骨架屏（`loading.tsx` + 统一 `PageLoading` 组件）

**测试**
- 为评分引擎公共原语 `_curve()`（分段线性插值）补充 6 个边界单测：下界/上界 clamp、线性插值、拐点精确命中、空输入、零宽段防御
- 单测数量由 176 增至 201

### 已知限制

- **增长势能维度需要时间积累**：GitHub 不提供历史 star 数，靠系统每日自建快照差分，
  需连续运行 30 天才有完整口径。差分逻辑已通过注入合成快照验证正确。
- **被依赖数**：需求指定用 BigQuery Dependency Graph（需 GCP 账号），
  当前降级为抓取 GitHub dependents 页面。对 pip/npm 生态准确，对 Go 模块覆盖偏弱。
- **评分阈值未在大样本上标定**：各维度分数曲线是实现时设计的，阈值需用
  `scripts/calibrate-scoring.py` 对完整池子标定后定稿。
- **匹配接口延迟** 16–35 秒，超出设计目标的 3 秒（意图解析 + 向量 + 多条理由的串行 LLM 调用）。
  降级方案已在需求中定义（先返回列表、异步补理由），尚未实现。
- **前端未做浏览器端可视化验收**：已验证构建产物、全部路由 HTTP 200、客户端所调 API 正确，
  但未在真实浏览器逐页确认渲染效果。
