-- ═══════════════════════════════════════════════════════════
-- 种子数据：分类体系 + 场景模板
-- 对应需求文档 9.3（首页8个场景卡片）/ 8.1 /scenarios
-- ═══════════════════════════════════════════════════════════

-- ---------------- 一级分类 ----------------
INSERT INTO categories (slug, name, parent_id, sort_order) VALUES
    ('ai',          'AI 与机器学习', NULL, 1),
    ('web',         'Web 开发',      NULL, 2),
    ('data',        '数据与存储',    NULL, 3),
    ('devops',      'DevOps 与云原生', NULL, 4),
    ('security',    '安全',          NULL, 5),
    ('mobile',      '移动端',        NULL, 6),
    ('tooling',     '开发工具',      NULL, 7),
    ('learning',    '学习资源',      NULL, 8)
ON CONFLICT (slug) DO NOTHING;

-- ---------------- 二级分类 ----------------
INSERT INTO categories (slug, name, parent_id, sort_order)
SELECT v.slug, v.name, c.id, v.sort_order
FROM (VALUES
    ('ai-llm',        'LLM 与大模型',   'ai', 1),
    ('ai-agent',      'Agent 框架',     'ai', 2),
    ('ai-rag',        'RAG 与知识库',   'ai', 3),
    ('ai-inference',  '推理与部署',     'ai', 4),
    ('ai-training',   '训练与微调',     'ai', 5),
    ('ai-cv',         '计算机视觉',     'ai', 6),
    ('ai-nlp',        '自然语言处理',   'ai', 7),
    ('ai-mlops',      'MLOps',          'ai', 8),
    ('web-framework', 'Web 框架',       'web', 1),
    ('web-frontend',  '前端框架/UI',    'web', 2),
    ('web-api',       'API 网关与服务', 'web', 3),
    ('data-db',       '数据库',         'data', 1),
    ('data-pipeline', '数据管道 / ETL', 'data', 2),
    ('data-search',   '搜索与向量库',   'data', 3),
    ('data-queue',    '消息队列',       'data', 4),
    ('devops-k8s',    'Kubernetes 生态','devops', 1),
    ('devops-ci',     'CI/CD',          'devops', 2),
    ('devops-obs',    '监控与可观测性', 'devops', 3),
    ('devops-iac',    '基础设施即代码', 'devops', 4),
    ('sec-scan',      '扫描与审计',     'security', 1),
    ('sec-auth',      '认证与授权',     'security', 2),
    ('tool-editor',   '编辑器与 IDE',   'tooling', 1),
    ('tool-cli',      'CLI 工具',       'tooling', 2),
    ('learn-list',    '精选清单',       'learning', 1),
    ('learn-tutorial','教程与课程',     'learning', 2)
) AS v(slug, name, parent_slug, sort_order)
JOIN categories c ON c.slug = v.parent_slug
ON CONFLICT (slug) DO NOTHING;

-- ---------------- 场景模板（首页卡片）----------------
INSERT INTO scenario_templates (slug, name, description, icon, preset_intent, sort_order, is_active) VALUES
(
    'ai-app', 'AI 应用', '搭建 LLM 应用、知识库、Agent', '🤖',
    '{"goal":"build","domain":"ai-application",
      "capabilities_needed":["llm","rag","agent","llm-orchestration"],
      "constraints":{"language":[],"deployment":"any","team_size":"any",
                     "license_preference":"permissive","maturity":"production"},
      "soft_preferences":["good-docs","easy-to-setup"],"exclude":[]}'::jsonb,
    1, TRUE
),
(
    'web-framework', 'Web 框架', '后端服务、API、全栈框架', '🌐',
    '{"goal":"build","domain":"web-service",
      "capabilities_needed":["web-framework","rest-api","http-server"],
      "constraints":{"language":[],"deployment":"any","team_size":"any",
                     "license_preference":"permissive","maturity":"production"},
      "soft_preferences":["good-docs"],"exclude":[]}'::jsonb,
    2, TRUE
),
(
    'data-pipeline', '数据管道', 'ETL、数据编排、流处理', '📊',
    '{"goal":"build","domain":"data-pipeline",
      "capabilities_needed":["etl","workflow-orchestration","stream-processing"],
      "constraints":{"language":[],"deployment":"self-hosted","team_size":"any",
                     "license_preference":"permissive","maturity":"production"},
      "soft_preferences":["active-community"],"exclude":[]}'::jsonb,
    3, TRUE
),
(
    'devops', 'DevOps', 'CI/CD、K8s、部署与监控', '🔧',
    '{"goal":"build","domain":"devops",
      "capabilities_needed":["ci-cd","kubernetes","deployment","monitoring"],
      "constraints":{"language":[],"deployment":"self-hosted","team_size":"any",
                     "license_preference":"permissive","maturity":"production"},
      "soft_preferences":["active-community"],"exclude":[]}'::jsonb,
    4, TRUE
),
(
    'storage', '存储', '数据库、缓存、对象存储、向量库', '🗄️',
    '{"goal":"build","domain":"storage",
      "capabilities_needed":["database","caching","vector-search","object-storage"],
      "constraints":{"language":[],"deployment":"self-hosted","team_size":"any",
                     "license_preference":"any","maturity":"production"},
      "soft_preferences":["good-docs"],"exclude":[]}'::jsonb,
    5, TRUE
),
(
    'security', '安全', '认证授权、漏洞扫描、密钥管理', '🔒',
    '{"goal":"build","domain":"security",
      "capabilities_needed":["authentication","authorization","vulnerability-scanning","secrets-management"],
      "constraints":{"language":[],"deployment":"self-hosted","team_size":"any",
                     "license_preference":"permissive","maturity":"enterprise"},
      "soft_preferences":["good-docs"],"exclude":[]}'::jsonb,
    6, TRUE
),
(
    'mobile', '移动端', 'iOS/Android/跨平台开发', '📱',
    '{"goal":"build","domain":"mobile-app",
      "capabilities_needed":["mobile-development","cross-platform","ui-framework"],
      "constraints":{"language":[],"deployment":"any","team_size":"any",
                     "license_preference":"permissive","maturity":"production"},
      "soft_preferences":["good-docs","easy-to-setup"],"exclude":[]}'::jsonb,
    7, TRUE
),
(
    'learning', '学习', '教程、路线图、精选清单', '📚',
    '{"goal":"learn","domain":"learning",
      "capabilities_needed":["learning","curated-list","cheatsheet"],
      "constraints":{"language":[],"deployment":"any","team_size":"any",
                     "license_preference":"any","maturity":"experimental"},
      "soft_preferences":["good-docs"],"exclude":[]}'::jsonb,
    8, TRUE
)
ON CONFLICT (slug) DO UPDATE
   SET name = EXCLUDED.name,
       description = EXCLUDED.description,
       icon = EXCLUDED.icon,
       preset_intent = EXCLUDED.preset_intent,
       sort_order = EXCLUDED.sort_order;
