# 安全策略

## 报告漏洞

**请勿公开提 issue。** 请通过 GitHub 的 [Private vulnerability reporting](../../security/advisories/new) 提交，
或邮件联系维护者。我们会在 72 小时内回应。

## 这个项目的安全要点

### 凭据管理

本项目需要两个外部凭据，都只应存在于 `.env`（已 gitignore）：

| 凭据 | 最小权限 |
|---|---|
| `GITHUB_TOKEN` | **classic token，一个 scope 都不要勾** |
| `LLM_API_KEY` | 阿里云百炼 API Key |

关于 `GITHUB_TOKEN` 的权限，有一个常见误区值得强调：

> 很多人会勾 `public_repo`，以为它是"只读公开仓库"。**它不是** ——
> `public_repo` 包含对所有公开仓库的**写权限**（代码、commit status、协作者、webhook）。
>
> 本项目只需读取公开数据。**空 scope 的 classic token 就够了**，且配额同样是
> 5,000 次/小时（关键在于"已认证"，而非"有权限"）。这是最小权限的正确做法。

绝对不要使用带 `repo`、`delete_repo`、`admin:org`、`workflow` 等 scope 的 token。

### 已内建的防护

- `.env` 在 `.gitignore` 和 `.dockerignore` 中
- 管理接口 `/v1/admin/*` 需要 `X-Admin-Token`，用 `hmac.compare_digest` 做**常量时间比较**，避免通过响应时间侧信道逐字符猜测
- 所有 SQL 使用参数化查询（asyncpg 原生占位符），无字符串拼接
- 容器以非 root 用户（uid 10001）运行
- 除前端 `:3000` 外，PostgreSQL / Redis / Meilisearch / API 端口都只绑 `127.0.0.1`
- 全局异常处理器不把内部堆栈返回给调用方
- LLM 输出经过严格校验后才进入业务流程（枚举值白名单、数值范围裁剪、对比结果的 repo_id 必须与输入一致，否则整体弃用）

### 部署时请注意

1. **改掉所有默认值**：`.env.example` 里的 `CHANGE_ME_*` 必须替换。`scripts/deploy.sh` 会拦截未替换的值。
2. **不要把 API 端口暴露到公网**：管理接口只靠一个 token 保护，公网暴露风险高。建议前端反代 + 网关鉴权。
3. **前端到公网时加 HTTPS**：本项目不处理 TLS，请用 Nginx/Caddy/Cloudflare 终结。
4. **定期轮换凭据**，尤其是曾出现在日志、聊天记录、CI 输出里的。

### 依赖

依赖版本在 `api/requirements.txt` 和 `web/package-lock.json` 中固定。
建议开启 Dependabot 跟踪安全更新。

## 支持的版本

项目处于早期阶段，只维护 `main` 分支。
