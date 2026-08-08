/** 与后端 API 一一对应的类型定义。 */

export interface Project {
  repo_id: number;
  full_name: string;
  url: string;
  description: string | null;
  language: string | null;
  topics: string[];
  license: string | null;
  stars: number;
  forks: number;
  contributors_count: number;
  depended_on_by_count: number;
  total_score: number;
  star_gain_30d: number;
  last_commit_at: string | null;
  latest_release_at: string | null;
  release_count: number;
  repo_kind: string;
  is_ai_related: boolean;
  ai_category: string | null;
  risk_flags: string[];
  capability_tags: string[];
  use_cases: string[];
  tech_stack_tags: string[];
  capability_summary: string | null;
  team_fit: string;
  setup_complexity: number;
  ops_burden: number;
}

export interface ProjectDetail extends Project {
  watchers: number;
  open_issues_count: number;
  created_at: string | null;
  pushed_at: string | null;
  commit_count_30d: number;
  commit_count_90d: number;
  commit_count_365d: number;
  readme_length: number;
  readme_has_usage: boolean;
  readme_has_code_examples: boolean;
  readme_has_api_or_config: boolean;
  has_deprecation_note: boolean;
  issues_created_90d: number;
  issues_responded_90d: number;
  prs_created_90d: number;
  auto_qualified: boolean;
  auto_channel_type: string | null;
  first_qualified_at: string | null;
  capability_meta: { generated_by: string; confidence: number; reviewed: boolean };
  display: {
    display_name: string | null;
    short_desc: string | null;
    long_desc: string | null;
    logo_url: string | null;
    website_url: string | null;
    doc_url: string | null;
    featured: boolean;
    screenshot_urls: string[];
  };
}

export interface ExploreResponse {
  total: number;
  page: number;
  per_page: number;
  total_pages: number;
  sort: string;
  order: string;
  results: Project[];
  cached: boolean;
}

export interface IntentConstraints {
  language: string[];
  deployment: string;
  team_size: string;
  license_preference: string;
  maturity: string;
}

export interface Intent {
  raw_query?: string;
  goal: string;
  domain: string;
  capabilities_needed: string[];
  constraints: IntentConstraints;
  soft_preferences: string[];
  exclude: string[];
  confidence: number;
  need_clarification?: string[];
  degraded?: boolean;
}

export interface MatchResult {
  rank: number;
  repo_id: number;
  full_name: string;
  match_score: number;
  match_reason: string | null;
  match_detail: Record<string, number>;
  capability_summary: string | null;
  capability_tags: string[];
  use_cases: string[];
  stars: number;
  language: string | null;
  license: string | null;
  depended_on_by_count: number;
  contributors_count: number;
  total_score: number;
  setup_complexity: number;
  ops_burden: number;
  team_fit: string;
  url: string;
  is_ai_related: boolean;
  ai_category: string | null;
  risk_flags: string[];
  latest_release_at: string | null;
  last_commit_at: string | null;
}

export interface MatchResponse {
  session_id: string;
  intent: Intent;
  results: MatchResult[];
  follow_up_suggestions: string[];
  need_clarification: string[] | null;
  diagnostics: {
    candidates: number;
    embedding_mode: string;
    recall_vector: number;
    recall_tag: number;
    after_scoring: number;
    final: number;
    more_similar_count: number;
    latency_ms: number;
    llm_available: boolean;
    reasons_by_llm: number;
    reasons_by_template: number;
    degraded: boolean;
  };
  cached: boolean;
}

export interface CompareRow {
  repo_id: number;
  full_name: string;
  [dimension: string]: string | number;
}

export interface CompareResponse {
  session_id: string;
  intent: Intent;
  dimensions: string[];
  projects: CompareRow[];
  recommendation: string;
  generated_by: string;
}

export interface Scenario {
  slug: string;
  name: string;
  description: string;
  icon: string;
  preset_intent: Record<string, unknown>;
}

export interface StatsResponse {
  totals: {
    active: number;
    watch: number;
    removed: number;
    rejected: number;
    ai_active: number;
    auto_qualified: number;
    total_scanned: number;
    avg_score: number;
    total_stars: number;
  };
  by_language: { value: string; count: number }[];
  by_kind: { value: string; count: number }[];
  by_ai_category: { value: string; count: number }[];
  by_license: { value: string; count: number }[];
  score_distribution: { bucket: number; count: number }[];
  funnel: {
    github_total_estimate: number;
    scanned: number;
    rejected_floor_or_gate: number;
    auto_qualified: number;
    watch_pool: number;
    active_pool: number;
  };
}

export interface FacetValue {
  value: string;
  count: number;
}

export interface FacetsResponse {
  languages: FacetValue[];
  licenses: FacetValue[];
  repo_kinds: FacetValue[];
  ai_categories: FacetValue[];
  capability_tags: FacetValue[];
  use_cases: FacetValue[];
  tech_stack_tags: FacetValue[];
  team_fits: FacetValue[];
  setup_complexity: FacetValue[];
  ranges: Record<string, number>;
}

export interface ScoreDetail {
  repo_id: number;
  full_name: string;
  eval_date: string | null;
  final_score: number;
  positive_total: number;
  penalty_total: number;
  penalty_detail: Record<string, number>;
  penalty_exempted: boolean;
  exemption_reason: string | null;
  pass_auto_channel: boolean;
  auto_channel_type: string | null;
  risk_flags: string[];
  radar: { key: string; label: string; score: number; max: number; ratio: number }[];
}

export interface HistoryResponse {
  repo_id: number;
  full_name: string;
  snapshots: {
    date: string;
    stars: number;
    forks: number;
    star_gain_7d: number;
    star_gain_30d: number;
    fork_gain_30d: number;
    commit_count_30d: number;
  }[];
  scores: { date: string; score: number }[];
}

export interface MetaResponse {
  site_name: string;
  version: string;
  pool: { active: number; watch: number; ai: number; scanned: number; last_evaluated: string | null };
  methodology: Record<string, Record<string, unknown>> & { ai_categories: string[] };
  ai_layer: {
    llm_enabled: boolean;
    capability_model: string;
    embedding_model: string;
    embedding_dims: number;
    note: string;
  };
  disclaimer: string[];
}

export interface AiOverview {
  total: number;
  categories: { slug: string; name: string; count: number }[];
  trending: Project[];
}

export interface Category {
  id: number;
  slug: string;
  name: string;
  sort_order: number;
  project_count: number;
  children: Category[];
}
