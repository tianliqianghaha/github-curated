-- ═══════════════════════════════════════════════════════════
-- GitHub 精品项目严选 · PostgreSQL 完整表结构
-- 对应需求文档 5.2 节
-- ═══════════════════════════════════════════════════════════

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ═══════════════════════════════════════════
-- 核心业务表
-- ═══════════════════════════════════════════

-- 项目主表
CREATE TABLE IF NOT EXISTS projects (
    repo_id             BIGINT PRIMARY KEY,
    full_name           VARCHAR(300) NOT NULL,
    url                 VARCHAR(500),
    description         TEXT,
    language            VARCHAR(50),
    topics              TEXT[] DEFAULT '{}',
    license_spdx_id     VARCHAR(50),
    stars               INT DEFAULT 0,
    forks               INT DEFAULT 0,
    watchers            INT DEFAULT 0,
    open_issues_count   INT DEFAULT 0,
    contributors_count  INT DEFAULT 0,
    created_at          TIMESTAMPTZ,
    pushed_at           TIMESTAMPTZ,
    archived            BOOLEAN DEFAULT FALSE,
    is_fork             BOOLEAN DEFAULT FALSE,
    last_commit_at      TIMESTAMPTZ,
    latest_release_at   TIMESTAMPTZ,
    latest_tag_at       TIMESTAMPTZ,
    release_count       INT DEFAULT 0,
    commit_count_7d     INT DEFAULT 0,
    commit_count_30d    INT DEFAULT 0,
    commit_count_90d    INT DEFAULT 0,
    commit_count_180d   INT DEFAULT 0,
    commit_count_365d   INT DEFAULT 0,
    star_gain_7d        INT DEFAULT 0,
    star_gain_30d       INT DEFAULT 0,
    star_gain_90d       INT DEFAULT 0,
    fork_gain_30d       INT DEFAULT 0,
    star_net_change_90d INT DEFAULT 0,
    readme_length       INT DEFAULT 0,
    readme_has_usage    BOOLEAN DEFAULT FALSE,
    readme_has_code_examples  BOOLEAN DEFAULT FALSE,
    readme_has_api_or_config  BOOLEAN DEFAULT FALSE,
    has_deprecation_note BOOLEAN DEFAULT FALSE,
    issues_created_90d  INT DEFAULT 0,
    issues_responded_90d INT DEFAULT 0,
    prs_created_90d     INT DEFAULT 0,
    depended_on_by_count INT DEFAULT 0,

    -- 分类与标记
    repo_kind           VARCHAR(20) DEFAULT 'software',
    repo_kind_confidence REAL DEFAULT 0,
    is_ai_related       BOOLEAN DEFAULT FALSE,
    ai_category         VARCHAR(30),
    ai_confidence       REAL DEFAULT 0,

    -- 评估状态
    auto_qualified      BOOLEAN DEFAULT FALSE,
    auto_channel_type   VARCHAR(50),
    total_score         REAL DEFAULT 0,
    risk_flags          TEXT[] DEFAULT '{}',
    status              VARCHAR(20) DEFAULT 'pending',  -- pending/active/watch/removed/rejected
    reject_reason       TEXT,
    first_qualified_at  TIMESTAMPTZ,
    last_evaluated_at   TIMESTAMPTZ,
    watch_fail_count    INT DEFAULT 0,

    -- 采集辅助
    readme_text         TEXT,
    dependencies        TEXT[] DEFAULT '{}',
    owner_login         VARCHAR(150),
    homepage_url        VARCHAR(500),
    last_synced_at      TIMESTAMPTZ,

    created_ts          TIMESTAMPTZ DEFAULT now(),
    updated_ts          TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_projects_status   ON projects(status);
CREATE INDEX IF NOT EXISTS idx_projects_language ON projects(language);
CREATE INDEX IF NOT EXISTS idx_projects_kind     ON projects(repo_kind);
CREATE INDEX IF NOT EXISTS idx_projects_ai       ON projects(is_ai_related, ai_category);
CREATE INDEX IF NOT EXISTS idx_projects_stars    ON projects(stars DESC);
CREATE INDEX IF NOT EXISTS idx_projects_score    ON projects(total_score DESC);
CREATE INDEX IF NOT EXISTS idx_projects_depended ON projects(depended_on_by_count DESC);
CREATE INDEX IF NOT EXISTS idx_projects_growth   ON projects(star_gain_30d DESC);
CREATE INDEX IF NOT EXISTS idx_projects_commit   ON projects(last_commit_at DESC);
CREATE INDEX IF NOT EXISTS idx_projects_fullname_trgm ON projects USING gin(full_name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_projects_license  ON projects(license_spdx_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_full_name ON projects(full_name);

-- AI 能力画像表（核心匹配数据）
CREATE TABLE IF NOT EXISTS project_capabilities (
    repo_id             BIGINT PRIMARY KEY REFERENCES projects(repo_id) ON DELETE CASCADE,
    capability_tags     TEXT[] NOT NULL DEFAULT '{}',
    use_cases           TEXT[] NOT NULL DEFAULT '{}',
    tech_stack_tags     TEXT[] DEFAULT '{}',
    capability_summary  TEXT,
    team_fit            VARCHAR(20) DEFAULT 'any',
    setup_complexity    SMALLINT DEFAULT 3,
    ops_burden          SMALLINT DEFAULT 3,
    embedding           VECTOR(1536),
    generated_by        VARCHAR(20) DEFAULT 'rule',  -- rule/llm/hybrid/manual
    generated_at        TIMESTAMPTZ,
    confidence          REAL DEFAULT 0,
    reviewed            BOOLEAN DEFAULT FALSE,
    -- 内容指纹：README/description 未变时跳过 LLM 重标注（降本）
    source_fingerprint  VARCHAR(64)
);

CREATE INDEX IF NOT EXISTS idx_cap_tags      ON project_capabilities USING gin(capability_tags);
CREATE INDEX IF NOT EXISTS idx_cap_use_cases ON project_capabilities USING gin(use_cases);
CREATE INDEX IF NOT EXISTS idx_cap_tech      ON project_capabilities USING gin(tech_stack_tags);
CREATE INDEX IF NOT EXISTS idx_cap_team_fit  ON project_capabilities(team_fit);
CREATE INDEX IF NOT EXISTS idx_cap_setup     ON project_capabilities(setup_complexity);

-- 展示信息表（与 projects 1:1）
CREATE TABLE IF NOT EXISTS project_display (
    repo_id             BIGINT PRIMARY KEY REFERENCES projects(repo_id) ON DELETE CASCADE,
    display_name        VARCHAR(200),
    short_desc          VARCHAR(300),
    long_desc           TEXT,
    logo_url            VARCHAR(500),
    screenshot_urls     JSONB DEFAULT '[]',
    website_url         VARCHAR(500),
    doc_url             VARCHAR(500),
    category_tags       TEXT[] DEFAULT '{}',
    featured            BOOLEAN DEFAULT FALSE,
    featured_order      INT,
    updated_at          TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_display_featured ON project_display(featured, featured_order);

-- 评分明细表
CREATE TABLE IF NOT EXISTS score_details (
    repo_id             BIGINT REFERENCES projects(repo_id) ON DELETE CASCADE,
    eval_date           DATE NOT NULL,
    stars_score         REAL,
    recency_score       REAL,
    growth_score        REAL,
    doc_score           REAL,
    collab_score        REAL,
    version_score       REAL,
    community_score     REAL,
    dep_score           REAL,
    positive_total      REAL,
    penalty_total       REAL DEFAULT 0,
    penalty_detail      JSONB DEFAULT '{}',
    penalty_exempted    BOOLEAN DEFAULT FALSE,
    exemption_reason    TEXT,
    final_score         REAL,
    pass_auto_channel   BOOLEAN DEFAULT FALSE,
    auto_channel_type   VARCHAR(50),
    PRIMARY KEY (repo_id, eval_date)
);
CREATE INDEX IF NOT EXISTS idx_score_details_date ON score_details(eval_date DESC);

-- 增长快照表
CREATE TABLE IF NOT EXISTS growth_snapshots (
    repo_id             BIGINT REFERENCES projects(repo_id) ON DELETE CASCADE,
    snap_date           DATE NOT NULL,
    stars               INT,
    forks               INT,
    star_gain_7d        INT,
    star_gain_30d       INT,
    fork_gain_30d       INT,
    commit_count_30d    INT,
    star_net_change_90d INT,
    PRIMARY KEY (repo_id, snap_date)
);

-- ═══════════════════════════════════════════
-- 匹配引擎专用表
-- ═══════════════════════════════════════════

-- 场景模板表
CREATE TABLE IF NOT EXISTS scenario_templates (
    id              SERIAL PRIMARY KEY,
    slug            VARCHAR(100) UNIQUE,
    name            VARCHAR(200),
    description     TEXT,
    icon            VARCHAR(50),
    preset_intent   JSONB NOT NULL,
    sort_order      INT DEFAULT 0,
    is_active       BOOLEAN DEFAULT TRUE
);

-- 用户查询日志（数据飞轮）
CREATE TABLE IF NOT EXISTS query_log (
    id              BIGSERIAL PRIMARY KEY,
    session_id      VARCHAR(64),
    user_id         VARCHAR(64),
    raw_query       TEXT,
    parsed_intent   JSONB,
    result_ids      BIGINT[],
    result_scores   REAL[],
    clicked_id      BIGINT,
    feedback        SMALLINT,           -- 1=有用 0=无用
    latency_ms      INT,
    degraded        BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_query_log_time ON query_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_query_log_session ON query_log(session_id);

-- 推荐缓存
CREATE TABLE IF NOT EXISTS recommendation_cache (
    intent_hash     VARCHAR(64) PRIMARY KEY,
    parsed_intent   JSONB,
    results         JSONB,
    created_at      TIMESTAMPTZ DEFAULT now(),
    expires_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_reccache_expires ON recommendation_cache(expires_at);

-- 对比会话
CREATE TABLE IF NOT EXISTS compare_sessions (
    id              SERIAL PRIMARY KEY,
    session_id      VARCHAR(64),
    repo_ids        BIGINT[],
    intent          JSONB,
    result          JSONB,
    created_at      TIMESTAMPTZ DEFAULT now()
);

-- 用户技术栈（"我的栈"持久化，9.10 / 7.5 场景3）
CREATE TABLE IF NOT EXISTS user_stacks (
    session_id      VARCHAR(64) PRIMARY KEY,
    stack           JSONB NOT NULL DEFAULT '{}',
    updated_at      TIMESTAMPTZ DEFAULT now()
);

-- ═══════════════════════════════════════════
-- 管理表
-- ═══════════════════════════════════════════

CREATE TABLE IF NOT EXISTS whitelist (
    repo_id         BIGINT PRIMARY KEY,
    full_name       VARCHAR(300),
    reason          TEXT NOT NULL,
    exempt_rules    TEXT[] DEFAULT '{}',
    added_by        VARCHAR(100),
    added_at        TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS blacklist (
    repo_id         BIGINT PRIMARY KEY,
    full_name       VARCHAR(300),
    reason          TEXT NOT NULL,
    added_by        VARCHAR(100),
    added_at        TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS change_log (
    id              BIGSERIAL PRIMARY KEY,
    repo_id         BIGINT,
    change_type     VARCHAR(50),
    old_value       JSONB,
    new_value       JSONB,
    reason          TEXT,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_changelog_repo ON change_log(repo_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_changelog_type ON change_log(change_type, created_at DESC);

CREATE TABLE IF NOT EXISTS categories (
    id              SERIAL PRIMARY KEY,
    slug            VARCHAR(100) UNIQUE,
    name            VARCHAR(200),
    parent_id       INT REFERENCES categories(id),
    sort_order      INT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS project_categories (
    repo_id         BIGINT REFERENCES projects(repo_id) ON DELETE CASCADE,
    category_id     INT REFERENCES categories(id) ON DELETE CASCADE,
    is_primary      BOOLEAN DEFAULT FALSE,
    PRIMARY KEY (repo_id, category_id)
);

-- 任务运行记录（调度可观测性）
CREATE TABLE IF NOT EXISTS job_runs (
    id              BIGSERIAL PRIMARY KEY,
    job_name        VARCHAR(80) NOT NULL,
    status          VARCHAR(20) NOT NULL,   -- running/success/failed
    started_at      TIMESTAMPTZ DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    stats           JSONB DEFAULT '{}',
    error           TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_runs_name ON job_runs(job_name, started_at DESC);

-- ═══════════════════════════════════════════
-- 触发器：updated_ts 自动维护
-- ═══════════════════════════════════════════
CREATE OR REPLACE FUNCTION touch_updated_ts() RETURNS trigger AS $$
BEGIN
    NEW.updated_ts = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_projects_touch ON projects;
CREATE TRIGGER trg_projects_touch BEFORE UPDATE ON projects
    FOR EACH ROW EXECUTE FUNCTION touch_updated_ts();
