<div align="center">

# GitHub Curated Projects

**Find the right open-source project for your actual problem — not the most-starred one.**

[![CI](https://github.com/tianliqianghaha/github-curated/actions/workflows/ci.yml/badge.svg)](https://github.com/tianliqianghaha/github-curated/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![Next.js 14](https://img.shields.io/badge/Next.js-14-black.svg)](https://nextjs.org/)
[![Tests](https://img.shields.io/badge/tests-240%20passing-brightgreen.svg)](api/tests)

[简体中文](README.md) · [Filtering methodology](README.md#核心设计说明) · [Contributing](CONTRIBUTING.md)

</div>

---

## The problem

GitHub has 400M+ repositories. Searching `authentication` returns thousands of results sorted by
stars — which tells you what is *popular*, not what is *maintained*, *documented*, or *right for you*.

Meanwhile the question people actually have is:

> *"I need to add SSO to a Django app, small team, must be self-hostable."*

No amount of star-sorting answers that.

## What this does

Two things, both aimed at the same goal:

**1. Curate ruthlessly.** Reduce all of GitHub down to ≤10,000 projects that are genuinely
production-viable, using a transparent 5-stage funnel. Every rejection has a recorded reason.

**2. Understand capability, not popularity.** For each surviving project, build a structured
profile of *what problem it solves*, then match natural-language needs against it.

```
"Django SSO, small team, self-hosted"
        ↓
  intent parsing → hard constraints → vector + tag recall
        ↓
  scenario weighting → diversity dedup → generated rationale
        ↓
  ranked matches, each with "why this fits you"
```

### What it is not

- ❌ Not a trending list — trending measures attention, not fitness
- ❌ Not "awesome-*" — those are hand-curated and go stale
- ❌ Not a star ranking — stars are one of 8 weighted signals, at 12%

## How curation works

Five stages. Anything rejected records why.

| Stage | Rule | Purpose |
|---|---|---|
| **1. Hard floor** | ≥1,000★ · commit within 365d · not fork/archived | Remove the obviously dead |
| **2. Usefulness gate** | OSI license **AND** README ≥500 words with usage instructions **AND** ≥2 contributors | *All four required.* Kills toy projects and single-author abandonware |
| **3. Fast track** | 10k★ / 3k forks / 80 contributors / 1,000 dependents / rapid growth | Obvious winners skip scoring — but still pass compliance checks first |
| **4. Scoring** | 8 dimensions, 100 points | See below |
| **5. Decay penalties** | 7 penalty types, up to −40 | Punish stagnation, unresolved issues, deprecation |

### The 8 scoring dimensions

| Dimension | Weight | Why this weight |
|---|---:|---|
| Recent activity | 20 | The single strongest signal of "still alive" |
| Documentation quality | 18 | Undocumented = unusable, regardless of code quality |
| Growth momentum | 15 | Distinguishes rising from coasting-on-history |
| Dependents count | 13 | Others betting their production on it |
| Stars | 12 | Deliberately *not* dominant |
| Collaboration scale | 12 | Bus-factor resistance |
| Community responsiveness | 5 | Issue/PR handling |
| Release discipline | 5 | Semver, changelogs |

**Notable design decision:** projects with ≥200 dependents are *exempt* from inactivity penalties.
A stable, widely-depended-upon library that hasn't changed in 8 months is not decaying — it's done.
Deprecated projects get no such exemption.

Every threshold lives in [`config/rules.yaml`](config/rules.yaml) and hot-reloads via
`POST /v1/admin/rules/reload`. Nothing is hardcoded.

## Quick start

**Requirements:** Docker + Docker Compose, ~2GB RAM free.

```bash
git clone https://github.com/tianliqianghaha/github-curated.git
cd REPO

cp .env.example .env
# Fill in POSTGRES_PASSWORD, MEILI_MASTER_KEY, ADMIN_TOKEN
# (openssl rand -hex 24)

./scripts/deploy.sh
```

Open http://localhost:3000. API docs at http://localhost:8000/docs.

### Adding credentials (optional but recommended)

The system **runs without any API keys** in degraded mode. Add them for full capability:

| Variable | Purpose | Without it |
|---|---|---|
| `GITHUB_TOKEN` | Data collection | 60 req/hr instead of 5,000 — collection is impractical |
| `LLM_API_KEY` | Capability profiling, intent parsing, rationale | Rule-based extraction, keyword intent matching, template rationale |

> **⚠️ Token scope matters.** Create a *classic* token with **zero scopes checked**.
>
> Many guides tell you to check `public_repo`. Don't — despite the name it grants **write
> access** to every public repository. An empty-scope token gets the same 5,000 req/hr
> (the quota comes from *being authenticated*, not from having permissions).

Then bootstrap the dataset:

```bash
./scripts/bootstrap-data.sh
```

Collection is paced to stay well within rate limits. A full ~20,000-project pool takes about
2.5 days of background operation — by design, not by limitation. See
[scheduling design](#scheduled-operation).

## Scheduled operation

The pool is **continuously self-maintaining** — projects enter and leave automatically.

| Job | Schedule | Role |
|---|---|---|
| `backfill` | every 10 min | Drain the discovery queue, 60 projects/run. Resumable |
| `daily_sync` | 02:00 | Refresh stalest 3,000 projects, snapshot growth, re-score, transition status |
| `capability_batch` | 03:00 | Profile new/changed projects (fingerprint-gated to control cost) |
| `weekly_discovery` | Sun 04:00 | Recursively enumerate new candidates → queue |
| `weekly_full` | Sun 05:00 | Dependents refresh, full re-score, index rebuild, static export |
| `monthly_reeval` | 1st 06:00 | Full reclassification, tag drift correction |
| `detect_risks` | hourly | Archived/deprecated/star-collapse → immediate downgrade |

Quota budget: `backfill` consumes ~21% of the REST hourly allowance and ~17% of GraphQL points,
leaving headroom for user traffic and daily sync.

**Removal is buffered:** a project must fail thresholds **3 consecutive times** before removal, so
a transient GitHub API glitch can't wipe good entries.

## Architecture

```
Next.js 14 (App Router)  ──▶  FastAPI  ──▶  PostgreSQL 16 + pgvector   scores, profiles, vectors
                                        ├─▶  Meilisearch               typo-tolerant CN/EN search
                                        └─▶  Redis                      leaderboards, cache
                               │
                               ├─▶  GitHub GraphQL + REST
                               └─▶  Alibaba Cloud Bailian (OpenAI-compatible)
```

**Capability profiling is three layers that stack, not replace:**

1. **Rules** — instant, zero-cost, works offline. Topics + dependency signatures + README parsing
2. **LLM** — merges *into* rule output rather than overwriting it
3. **Human** — records marked `reviewed=true` are never auto-overwritten again

## Stack

| Layer | Choice | Reason |
|---|---|---|
| API | FastAPI + asyncpg | Collection is I/O-bound; async throughout |
| Store | PostgreSQL 16 + pgvector | One system for relational + vector. 1536-dim (pgvector's index ceiling is 2000) |
| Search | Meilisearch | Typo tolerance and CJK segmentation out of the box |
| Cache | Redis | Leaderboards via sorted sets |
| LLM | Alibaba Cloud Bailian | OpenAI-compatible; `qwen3.7-plus` for hot paths, `qwen3.8-max` for comparison |
| Web | Next.js 14 + Tailwind + Zustand | Server components for SEO on detail pages |

## Testing

```bash
cd api
python -m pytest tests/ -m "not integration"   # 176 tests, no services needed, seconds
python -m pytest tests/                        # 240 tests, needs PG/Redis/Meilisearch
```

Tests consume **no GitHub quota and no LLM credits** — external behavior is replayed from
recorded fixtures, including its ugly parts:

- GraphQL `nodes` arrays containing `null` elements
- Resource-limit overflow that returns **HTTP 200** while nulling every nested field
- Search API's hard 1,000-result ceiling

Each of those was a real production bug. Each now has a regression test.

## API

```
GET  /v1/explore              structured filtering, 20+ dimensions
POST /v1/match                natural-language matching
POST /v1/match/refine         multi-turn refinement
GET  /v1/projects/{owner}/{repo}
POST /v1/compare              side-by-side, LLM-generated verdict
GET  /v1/rankings/{type}      leaderboards
GET  /v1/export/{format}      json / csv / markdown / rss
```

Full interactive docs at `/docs`.

## Project status

Functionally complete and deployed. Honest about what isn't done:

- **Growth momentum (15 pts) reads 0 for now.** GitHub doesn't expose historical star counts,
  so the system builds its own daily snapshots. Needs 30 days of runtime for a full window.
  The diff logic is verified correct via synthetic snapshot injection.
- **Dependents count** uses HTML scraping instead of the BigQuery dependency graph (which needs
  a GCP account). Accurate for pip/npm, weaker for Go modules.
- **Scoring thresholds aren't calibrated** on a large sample yet. Use
  `scripts/calibrate-scoring.py` once the pool fills.
- **Match latency is 16–35s**, versus a 3s design target. The async-rationale mitigation is
  specified but unimplemented.

See [CHANGELOG.md](CHANGELOG.md) for detail.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). In short:

- Bug fixes need regression tests — this codebase's bugs come from external APIs misbehaving, and those recur
- Rule changes need calibration data showing pool-size impact
- GitHub API changes need a quota analysis

## License

MIT — see [LICENSE](LICENSE).

Curation results are derived from public GitHub data. Individual projects retain their own licenses.
