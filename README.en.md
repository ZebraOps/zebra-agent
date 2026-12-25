# ZebraAgent

[中文](./README.md) | English

The **AI-native layer** of ZebraOps: a governed MCP tool surface + incident state machine + knowledge-base RAG + the ops assistant "Xiaoma".

Core premise: not "let the model operate production" — make each action **authorizable, verifiable and replayable** first, then talk about autonomy.

> To see it running: the project overview and one-command demo stack live in
> **[`../zebraops`](https://github.com/ZebraOps/zebraops)** (synced from [`zebra-demo`](https://github.com/ZebraOps/zebra-demo), `bash demo/up.sh`). This repo holds only the AI-layer service implementation and architecture docs.

<!-- zebra-platform-map: identical in all 11 repos; change one, change them all -->
> **ZebraOps platform map (11 public repos, Apache-2.0).** Website <https://zops.org.cn> · Docs <https://zops.org.cn/docs> · One-command full demo: [zebraops](https://github.com/ZebraOps/zebraops) (source: [ZebraDemo](https://github.com/ZebraOps/zebra-demo))

| Repo / Service | Responsibility | Port |
| --- | --- | --- |
| [ZebraGateway](https://github.com/ZebraOps/zebra-gateway) | Single entry: JWT auth, dynamic routes, allowlist, access log | 4121 |
| [ZebraRBAC](https://github.com/ZebraOps/zebra-rbac) | Users, departments, roles, permission points, menu tree | 4122 |
| [ZebraCICD](https://github.com/ZebraOps/zebra-cicd) | Applications, builds, releases, K8s clusters and hosts | 4123 |
| [ZebraRAG](https://github.com/ZebraOps/zebra-rag) | Knowledge base, chunking, retrieval, evaluation | 4124 |
| [**ZebraAgent**](https://github.com/ZebraOps/zebra-agent) | Agent control plane, MCP tool surface, XiaoMa assistant | 4125 / 4126 |
| [ZebraAlert](https://github.com/ZebraOps/zebra-alert) | Alert ingest, normalize, noise control, on-call, incidents | 4127 |
| [ZebraJob](https://github.com/ZebraOps/zebra-job) | Scheduler kernel, multi-step orchestration, approvals, retries | 4128 |
| [ZebraAdmin](https://github.com/ZebraOps/zebra-admin) | Web console (React, the only frontend) | 4120 |
| [ZebraWeb](https://github.com/ZebraOps/zebra-web) | Public website & system docs (static multi-page, bilingual) | — |
| [ZebraDemo](https://github.com/ZebraOps/zebra-demo) | One-command demo stack source (13 containers, seed, acceptance) | 8080 (demo) |
| [zebraops](https://github.com/ZebraOps/zebraops) | Project front door, operations & governance docs, synced demo stack | — |

## 🎯 Three Goals (current state)

| Goal | Status |
|---|---|
| Whole platform AI-native, pluggable models | ✅ Models stored in DB (Fernet-encrypted), switchable via `/agent/models`; default `deepseek-flash`, verified `glm-5.2` (Bailian compat mode) and local stub `stub-1` |
| Globally summonable ops assistant Xiaoma | ✅ Side-drawer available everywhere, sessions isolated per user; 46 contract tools (270 actions) + 4 control-plane tools + 1 `rag_query` = 51 MCP tools |
| Manage skills / MCP / models / config | ✅ Capability management (skill + tool allowlist), persistent external MCP sessions, model management, platform config centre `/settings` (30 items) |

## ❓ The Problem It Solves

Two ways ops AI traditionally fails:

1. **Give the model a superuser account** — when it's right nobody knows, when it's wrong nobody can stop it.
2. **Only read-only Q&A** — useful but limited; what actually drains on-call time is write operations like "change a config, restart a service".

ZebraAgent's approach: the model acts only through **registered tools**; every write is wrapped in **dry-run → human approval → execute → verify → rollback**, each step recorded under one `trace_id`; authorization uses the **initiator's** permissions (on-behalf-of JWT), so the model is never more privileged than the person operating it.

## 🧭 Position in the Platform

```text
              ┌───────────────────────────────┐
ZebraAdmin ──▶│ Xiaoma (assistant :4126)      │
  (Xiaoma     │  loop / context / tools       │
   Drawer)    └───────────┬───────────────────┘
                          │ MCP (stdio)
              ┌───────────▼───────────────────┐        ┌────────────────────┐
              │ MCP server (51 MCP tools)     │◀──────▶│ External MCP       │
              │ 46 contract/270 act + 4 + 1   │persist │ stdio / http       │
              └───────────┬───────────────────┘        │ mcp_<srv>__<tool>  │
                          │ on-behalf-of JWT           └────────────────────┘
              ┌───────────▼───────────────────┐
              │ ZebraGateway :4121            │──▶ RBAC :4122 / CICD :4123 / RAG :4124
              │                               │──▶ Alert :4127 / Job :4128
              └───────────┬───────────────────┘
                          │
              ┌───────────▼───────────────────┐        ┌────────────────────┐
              │ agent_api :4125 (control plane)│◀──────▶│ platform_config    │
              │ incident / approval / settings│        │ 30 keys, 30s hot   │
              └───────────────────────────────┘        └────────────────────┘
```

## 📁 Directory Structure

```text
ZebraAgent/
├── assistant/            # Xiaoma runtime: loop / context / tools / sessions / memory / pricing / capability / config read
├── mcp_server/zebra_mcp/ # MCP tool surface: registry / store / approvals / rollback / catalog
│   ├── control_tools.py  #   control-plane tools (4 tools: incident_list / incident_open / incident_advance / approval_list)
│   └── knowledge_tools.py#   knowledge-base tool (1 tool: rag_query only)
├── agent_api/            # control-plane HTTP: incident, approval, write reconciliation, resume, /api/settings
├── contracts/            # route & permission contracts (routes_actual.yaml + check_contracts.py)
├── scripts/              # extract_routes.py and cross-repo route extraction helpers
├── db/                   # audit, capability, memory, approval, incident, platform_config schema scripts
├── tools/                # catalog.yaml / verify_rules*.yaml / rollback_rules.yaml + generators
│                         # + stub_model_server.py (local OpenAI-compatible stub, incl. embedding & rerank)
├── deploy/
│   ├── local/start-all.ps1   # one-command local full-stack start (~40–45s; ports below)
│   ├── scripts/              # check-all / kb-eval / kb_corpus / check-settings-keys / gen-system-map …
│   └── docker-compose.*.yml  # infra / services
├── eval/                 # Xiaoma eval set
├── tests/                # pytest unit tests (some need JWT_SECRET etc.)
├── skills/               # skill examples (skill text is DB-authoritative)
└── docs/                 # ARCHITECTURE / AI-NATIVE / CAPABILITY-PLAN / SYSTEM-MAP / KNOWN-ISSUES
```

## 🚧 Five Ground Rules (no code may bypass)

1. **The agent never connects directly to the DB or K8s** — every action is a tool call.
2. **Authorization happens at the Gateway** — tool calls carry an on-behalf-of JWT, intersected with the **initiator's** permissions.
3. **Writes must be dry-run + approval + verify + rollback declaration** — missing any one disqualifies the tool from model use.
4. **Every decision is traced & audited** (`trace_id` spans plan → tool → result → verify).
5. **Approval is always human** — there is no `approval_decide` tool, or it's self-approval in disguise.

## 🚀 Quick Start (local full stack)

```powershell
# Deps: Docker Desktop, Python 3.11+, kind (for K8s drills), Node 18+
# Prerequisite: sibling platform repos (ZebraGateway / ZebraRBAC / ZebraCICD / ZebraRAG /
#               ZebraAlert / ZebraJob / ZebraAdmin) cloned under one parent folder (ZEBRAOPS_ROOT)

# 1) Initialize local env files from templates (mandatory on fresh clone)
Copy-Item deploy/.env.example deploy/.env
Copy-Item deploy/local/stack.env.example deploy/local/stack.env

# 2) Bring up the full stack in one command (starts Docker infra/gateway/cicd, Python services, and Vite :4120)
$env:ZEBRAOPS_ROOT = "F:/code/zebraops"      # adjust to your parent directory
$env:ZEBRAAGENT_ROOT = (Get-Location).Path
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-all.ps1
```

Pass `-SkipDocker` or `-SkipFrontend` when needed. Stop: `deploy/local/stop-all.ps1`. `start-all.ps1` waits until each port actually listens before reporting success, ~40–45 s total.

> `agent_api` must start **from the repo root** as `-m uvicorn agent_api.app:app`; running `app:app` from inside `agent_api/` fails with `attempted relative import with no known parent package`.

### Ports

| Port | Service | Notes |
|---|---|---|
| 4120 | ZebraAdmin | Vite frontend console |
| 4121 | ZebraGateway | auth + reverse proxy (`/rbac` `/cicd` `/rag` `/alert` `/job` `/agent/api` `/assistant`) |
| 4122 | ZebraRBAC | identity & permissions |
| 4123 | ZebraCICD | release / K8s (container `zebra-cicd`) |
| 4124 | ZebraRAG | knowledge base (chunking / retrieval / streaming Q&A) |
| 4125 | agent_api | control plane: incident / approval / settings |
| 4126 | Xiaoma | assistant runtime (SSE) |
| 4127 | ZebraAlert | alert ingest / normalize / noise control / on-call / playbook trigger |
| 4128 | ZebraJob | scheduler kernel: cron / multi-step orchestration / approvals / risk grading |
| 18080 | zebra-edge | unified entry (nginx) |
| 15432 | PostgreSQL 16 | host port (5432 in container), 6 business DBs `zebra_{rbac,gateway,cicd,rag,alert,job}` (+ default `postgres` DB, 7 total) |
| 6379 | Redis | CICD async task queue and cache |
| 9080 | Jenkins | builds |
| 5000 | registry | image registry |
| 4199 | StubModel | local model stub (embedding / chat / rerank) |

> CICD reads platform config via `host.docker.internal` (`127.0.0.1:4125` inside the container is itself); `ZEBRA_INTERNAL_TOKEN` must be in `deploy/.env` — compose reads that dir's `.env`, not `stack.env`; without it there's no error, it just silently uses defaults forever.

## 📚 Knowledge Base (RAG)

Xiaoma can query the platform's own SOPs / postmortems instead of hallucinating from model memory:

```ts
rag_query(question: "steps to restart a service", collection_ids?: number[], top_k?: number)
// → { ok, answer, sources: [{doc_id, title, collection_id, chunk_index, score}], query_id }
```

### Full pipeline (all verified)

![Ingest](docs/diagrams/rag/d1-ingest.png)

*Ingest: structural chunking → diff against existing chunks → embed only changed ones → write chunks + version snapshot*

```text
upload / create → process (idempotent chunking, StructureChunker)
  → real embedding (text-embedding-v4, 1536-dim, explicit dimensions)
  → hybrid retrieval: vector (pgvector cosine) + keyword (pg_trgm) → weighted RRF
  → rerank (gte-rerank-v2, cross-encoder; auto-falls back to fused order on failure)
  → threshold filter (MIN_SCORE=0.45) → MD5 dedup
  → 《title》+[n] context → glm-5.2 generation (requires [n] citations)
  → streaming / non-streaming outputs
```

![Retrieval](docs/diagrams/rag/d2-retrieval.png)

*Retrieval: vector + keyword dual recall → weighted RRF → rerank → 0.45 threshold*

| Stage | Key decision |
|---|---|
| Chunking | **By structure, not char count**: preserves Markdown heading hierarchy / code blocks / tables; each chunk carries a `heading_path` (`Restart SOP > Execution steps`) |
| Incremental index | Reuses existing chunks by exact `content` match, embeds only changed ones. Measured: edit a 4-chunk section → reuse 3 / embed 1; after rollback all 3 reused |
| Versioning | Every write stores a full snapshot (`document_versions`), pruned per `rag.version_keep`, viewable & rollback-able; **backfill a snapshot before the first edit** |
| Threshold | 0.45. The value isn't raising refusal rate (GLM-5.2 refuses on its own) — it **saves a model call + doesn't rely on model self-discipline + gives an explainable reason** |
| Ordering determinism | `order_by(distance, chunk_id)`; otherwise PG decides same-distance row order, and any "A beats B" conclusion may be noise |
| Embedding failure | **Never fall back to a zero vector** — must bubble up, else "document ingested but not searchable" with no error |

### Evaluation (64 cases / 23 corpus docs)

`python deploy/scripts/kb_corpus.py` loads corpus, `python deploy/scripts/kb-eval.py --run` runs the eval.
Metrics: Recall@5 / MRR@5 / refusal accuracy / false-refusal rate / citation rate. **Refusal judgement looks only at the first 120 chars of the answer** (the model often declares "no material" then appends adjacent content).

| Config | Recall@5 | MRR@5 | Refusal | False-refusal | Citation |
|---|---|---|---|---|---|
| Vector only | 98.0% | 0.913 | 100% | 6.0% | 94.0% |
| Hybrid (RRF) | 100% | 0.922 | 100% | 0% | 100% |
| **+ rerank** | **100%** | **0.967** | 100% | 0% | 100% |
| + MMR (off by default) | 98.0% | 0.957 | 100% | 0% | 100% |

**Why MMR is off by default**: it does raise top-5 doc coverage 2.42→2.75, but it pushes the target doc for "how to roll back after a bad release?" out of top-5 (Recall −2pp, MRR −0.01). Retrieval quality first; pass `mmr=true` per request when you want diverse context.

![Deployment](docs/diagrams/rag/d4-deployment.png)

*Deployment: RAG is a standalone process on 4124, gateway 4121 proxies `/rag`; models all via Bailian, config hot-pulled from platform_config every 30s*

> Source files for the four diagrams (`d1-ingest`, `d2-retrieval`, `d3-generation`, `d4-deployment` — three embedded above) are in `docs/diagrams/rag/` (SeeCode JSON); node-to-code mapping in [`docs/RAG-ARCHITECTURE.md`](docs/RAG-ARCHITECTURE.md).

### Endpoints (ZebraRAG: 28 `/api` business endpoints)

```text
GET / POST / PUT / DELETE  /api/collections · /api/collections/{id}
GET / POST / PUT / DELETE  /api/documents · /api/documents/{id} · /api/documents/{id}/chunks
POST /api/documents/upload · /api/documents/upload-zip · /api/documents/{id}/process
GET  /api/documents/{id}/versions · /versions/{n}
POST /api/documents/{id}/versions/{n}/restore
POST /api/query · /api/query/stream     # one-shot Q&A / SSE streaming (sources → delta×N → done)
GET  /api/search · /api/queries         # recall debug (retrieval only, no LLM) & query audit history
```

(Plus `/`, `/health`, `/api/health`, and `/metrics` probe and observability endpoints.)

> The frontend **cannot read streams with axios** (it doesn't do streaming); use `fetch + ReadableStream` to parse SSE manually.

## ⚙️ Platform Config Centre (`/settings`)

Control switches scattered across microservices are unified into `platform_config` (**30 keys / 7 groups**), **hot-reloaded in 30s** (entries flagged `restart_required=true` require a service restart).

| Group | Keys | Items | Consumers |
|---|---|---|---|
| Model & vectors | 7 | `rag.llm.endpoint` / `model` / `api_key` (write-only), `rag.embedding.{api_base,model,dim}`, `rag.rerank.model` | RAG, Xiaoma |
| Retrieval & answer | 6 | `rag.rerank.enabled` / `rag.min_score` / `rag.top_k` / `rag.llm.{temperature,max_tokens}` / `rag.rate_limit.query_per_min` | RAG |
| Ingest & chunking | 6 | `rag.chunk_size` / `chunk_overlap` / `rag.upload.{max_mb,max_zip_entries}` / `rag.version_keep` / `rag.rate_limit.ingest_per_hour` | RAG |
| Release policy | 3 | `cicd.deploy.max_batch_size`, `cicd.approval.timeout_minutes`, `cicd.task.stale_timeout_minutes` (re-read every 10-min tick) | CICD |
| Notifications | 3 | `cicd.notify.feishu_webhook` / `feishu_secret` (write-only) / `on_finish` | CICD |
| Auth & session | 2 | `rbac.password.min_length` / `rbac.access_token_expire_minutes` | RBAC |
| Feature flags | 3 | `feature.agent.write_enabled` / `feature.deploy.auto_rollback_default` / `feature.rag.enabled` | Xiaoma, CICD, RAG |

Layering (**not all config belongs on the page**):

| Layer | Stored in | Examples | Page-editable? |
|---|---|---|---|
| L0 startup params | `stack.env` / `deploy/.env` | PG address, ports | No |
| L1 platform switches | `platform_config` | thresholds, batch caps, version retention, feature flags | ✅ 30s hot |
| L2 resource-level | business tables + resource auth | an app's deploy config | via its own page |
| L3 secrets | pointer + encrypted storage | model key, Feishu secret, PAT | write-only |

`deploy/scripts/check-settings-keys.py` does **bidirectional** validation: "row in DB but nobody reads it" and "code reads it but no row in DB" both fail.

## 🧰 Tool Surface (51 MCP tools: 46 contract-generated + 4 control-plane + 1 knowledge)

| Source | Count | Notes |
|---|---|---|
| Auto-generated from contract | 46 | generated from `contracts/routes_actual.yaml` (287 routes → 270 exposed actions after 17 exclusions), via the gateway, RBAC-bound |
| Control-plane tools | 4 | `incident_list` / `incident_open` / `incident_advance` / `approval_list` (`control_tools.py`) |
| Knowledge-base tool | 1 | `rag_query` (`knowledge_tools.py`, calls `/rag/query` via gateway with initiator JWT) |
| External MCP | dynamic | mounted via persistent sessions with prefix `mcp_<server>__<tool>` after registration |

Risk ceiling distribution (`risk_max` across the 46 contract tools): **13 read-only (`read`)**, **8 with write actions (`write`)**, **25 with destructive actions (`destructive`)**; expanded across **270 actions** (`read 126 / write 107 / destructive 37`).

**Boundaries**: no `approval_decide` exists (approval is human); read-only mode trims non-`read` entries directly out of each tool's `action` enum (hiding a tool only if zero readable actions remain); destructive actions are never handed to the model even in write mode; when `feature.agent.write_enabled=false` the entire surface is cut to read-only.

## 🔁 After changing an API: update the tool catalog

What Xiaoma / MCP can call is decided by `tools/catalog.yaml`, which is generated from the **contract snapshot**.
Add a backend endpoint without these three steps and the model will never see it:

```bash
# First arg is the parent directory holding ZebraRBAC / ZebraCICD / ZebraRAG, etc.
python scripts/extract_routes.py <zebraops_root> contracts/routes_actual.yaml
python tools/gen_catalog.py                     # generate tools/catalog.yaml
curl -X POST localhost:4126/assistant/capabilities/sync -H "Authorization: Bearer ***"
```

Three rules:

1. **Group by resource**: a coarse `cicd:k8s` prefix would stuff dozens of actions into one tool; `gen_catalog.py` splits K8s paths by `/clusters/{id}/<sub>` into 15 focused tools (`cicd_k8s_pods`, `cicd_k8s_workloads`, `cicd_k8s_cluster`, etc.).
2. **Don't expose endpoints the model can't use**: `/terminal` (WebSocket), `/download` (tar stream), `/upload` (multipart), and auth/internal endpoints (17 routes total) are excluded.
3. **Sync prunes stale tools**: after changing grouping, old tool rows are cleaned up so the model never sees stale routes.

## 🔐 Permissions (four gates + default deny)

| Layer | Where | Controls |
|---|---|---|
| Function point | `functions` table + gateway | whether an endpoint can be called (no permission → **button not rendered**, not greyed) |
| Project scope | `role_repos` / `user_grants` | which projects a role/user can see (apps limited to one's own) |
| Knowledge collection | `role_collections` | which collections can be searched (documents / retrieval / Q&A all pass this) |
| Capability | `/agent/capabilities` | which tools/skills the model **can see** (no binding = read-only only) |

All four must pass to execute. Empty permissions = no projects / collections visible (**default deny**, opposite of the usual PaaS, intentional).
Gateway auth cache TTL is 300s: after changing roles / projects / function points, wait for TTL expiry or trigger cache purge / restart the gateway.

## ✅ Write Verification

`tools/catalog.yaml` defines **46 contract tools / 270 actions** (`126 read / 107 write / 37 destructive` — **144 non-read-only actions**).
The generator baseline accounts for all 144 write actions: **126 verification rules** (**`strong 47 / medium 13 / weak 66`**) + **18 explicitly marked unverifiable** = 144 (**0 uncovered**).

At runtime, three rule files are loaded and merged with deduplication into **131 effective rules** (leaving only 13 actions without a rule, all within the explicit unverifiable set):

| File | Rules | Source |
|---|---|---|
| `tools/verify_rules.yaml` | 56 | hand-written (critical paths, most specific assertions, highest precedence) |
| `tools/verify_rules.auto.yaml` | 18 | auto re-read using returned `id` from create endpoints |
| `tools/verify_rules.generated.yaml` | 126 | `gen_verify_all.py` baseline by path shape (`strong 47 / medium 13 / weak 66`) |

Four invariants are enforced by `tests/test_verify_coverage.py`:

| Test | Guards |
|---|---|
| `test_every_write_action_is_covered` | every non-read-only action has a rule or is explicitly marked "unverifiable" |
| `test_unverifiable_has_reason` | "unverifiable" must state a reason (e.g. `cicd_servers.exec`, `cicd_k8s_cluster.connect`, `cicd_linux_machines.connect`) |
| `test_strong_rules_assert_something_concrete` | strong rules must assert a concrete field, not just HTTP 200 |
| `test_generated_rules_dry_check` | generated rules may not reference a missing `tool/action` |

Actions without a rule show up in the `v_unverified_writes` view — **better visible than pretending it was verified**.

## 🩺 Self-check

```bash
python deploy/scripts/check-all.py --fast     # 8 checks, ~20s
python deploy/scripts/check-all.py            # + unit tests & UI assertions
python deploy/scripts/check-all.py --publish  # also runs a real "release → rollback" (~1min)

# Daily self-check (the same chain cron uses):
python deploy/scripts/daily-check.py          # = check-all --e2e + live-env verification + write reconciliation
```

Three calibration notes:

- **`daily-check.py` loads `deploy/local/stack.env` then `secrets.env`** — without the former, write reconciliation connects to the default 5432 (local PG is on 15432) and reports "PG unavailable".
- **Frontend type-check source of truth is `npx tsc -b`**, not `tsc --noEmit` (the latter misses type errors).
- **A 500 on the user list cascades to three self-check items** — troubleshoot by first checking whether `GET /rbac/users` is 200.

| Check | Guards |
|---|---|
| System-map consistency | `docs/SYSTEM-MAP.md` doesn't drift from code / endpoints |
| Component registry | new components must be registered |
| antd spacing | no Tailwind `mb-*` / `mt-*` on antd components |
| Frontend tsc | `tsc -b` (not `--noEmit`, which misses errors it reports) |
| Config consistency | `platform_config` ↔ code read-sites, bidirectional |
| Table usage | uniform `ZProTable` usage |
| Permission matrix | function-point permission assertion per endpoint |

## 📈 Monitoring (Observability)

Design lives in `docs/MONITORING-PLAN.md` and runs from `deploy/monitoring/` (VictoriaMetrics + Grafana + vmalert → ZebraAlert). Every platform service's `/metrics` is scraped by VM's built-in `promscrape`, and alerts route through ZebraAlert's `/alert/api/ingest/alertmanager` — **no second alerting router**.

- Start: `docker compose -p zebramon -f deploy/monitoring/docker-compose.monitoring.yml --env-file deploy/.env up -d` + host-native `windows_exporter` (`127.0.0.1:9182`)
- Dashboards: <http://127.0.0.1:3000> (`admin` / `GF_PASSWORD`, default demo password)
- Rules: 17 alerting rules + 3 SLO recording rules; details in `deploy/monitoring/README.md`

## 🧪 Testing

```bash
# from the repo root (119 tests)
python -m pytest tests -q
```

Coverage: capability trimming, write atomicity (two-phase bookkeeping + `v_orphan_writes` reconciliation), verify-rule coverage, memory soft-delete / restore, session ownership, title generation rejecting "answer-as-title", incident state-machine transitions, etc.

Other repos' tests:

| Repo | Cases | Notes |
|---|---|---|
| ZebraRBAC | 122 test functions (8 files) | separate `zebra_rbac_test` DB |
| ZebraRAG | 118 passed | `zebra_rag_test` DB + deterministic stand-in vectors (`PG_SERVER=127.0.0.1:15432`) |
| ZebraGateway | 90 `Test*` functions (17 files / 11 packages) | self-registers a fake sql driver in-test |
| ZebraCICD | 175 `Test*` functions (50 files / 9 packages) | DryRun + deliberately-failing connections, no real cluster |
| ZebraAlert | 74 passed (offline) + 21 live acceptance checks | normalization, dedup, suppression, on-call, escalation, incidents & CloudEvents |
| ZebraJob | 35 passed | cron parser, risk headcount, approval routing, parallel step groups & transient retries |

## 🛠️ Common Commands

```bash
python scripts/extract_routes.py <zebraops_root> contracts/routes_actual.yaml # re-extract route contract (run when source changes)
python contracts/check_contracts.py                              # validate contract: drift, missing permission points, risk conflicts
python tools/gen_catalog.py                                      # generate tools/catalog.yaml
python tools/gen_verify_all.py                                   # generate verify rules by path shape (--check for coverage)
python tools/introspect_lists.py                                 # probe real endpoints for fields (don't guess field names)
python mcp_server/smoke_test.py                                  # MCP protocol + real tool-call self-test
python mcp_server/rag_tool_check.py                              # verify just the rag_query tool

python deploy/scripts/rebuild-embeddings.py                      # full rebuild after changing embedding model (dry-run default, --apply to execute)
python deploy/scripts/kb_corpus.py                              # load eval corpus (idempotent)
python deploy/scripts/kb-eval.py --run                          # run RAG eval (64 cases)
python deploy/scripts/check-settings-keys.py                    # bidirectional config consistency check
```

## 🔌 External MCP Servers

Register on the `/agent/mcp` page → probe tools → enable; its tools then enter Xiaoma's available set:

- **Persistent session**: one background event loop + one long-lived connection per server (stdio / http), not "spawn a process per call";
- **Tool list cached 60s**, avoiding `list_tools` every turn;
- **Name prefix** `mcp_<server>__<tool>`; collisions with platform-native tools are skipped, not overwritten;
- **Failure marks it dead**, next call rebuilds the session.

Verified against the third-party `@modelcontextprotocol/server-filesystem` (stdio): probed 14 tools, called `mcp_fs-ext__list_directory` and got a directory tree back.

## 💰 Models & Billing

- Model config at `/agent/models` (DB stores Fernet ciphertext, GET returns only a mask, key is write-only).
- Billing prices **cache-hit / miss / output** in three tiers + off-peak half-price; measured 4218 prompts (3968 hit / 250 miss / 85 output) ≈ ¥0.0013, 6.6× cheaper than pricing all as miss.
- RAG and Xiaoma **share one Bailian key** (addresses normalised by stripping `/v1` must be equal to unify the read from `platform_config`; different sources like DeepSeek still use their own).

## 📌 Known Limitations

- **Destructive actions not exposed to the model**: write mode only opens `read` / `write`.
- **Write bookkeeping is not a DB transaction**: two-phase + reconciliation view done, but the interrupt window can still leave "value changed, result not recorded".
- **RAG streaming Q&A not written to `agent_llm_call`**: RAG `/api/query/stream` records tokens in `zebra_rag.query_history`, whereas the control-plane billing table `agent_llm_call` currently tracks Xiaoma and one-shot calls.
- **Changing embedding model requires a full rebuild**: there's now a 409 block + `/health` consistency check, but retrieval is unreliable during rebuild; changing dimension also requires altering the `vector(N)` column.
- **MMR off by default**: turning it on drops Recall (100%→98%), see the eval table.
- **Permission cache 300s**: permission edits take up to one TTL to propagate fully.
- **Platform-level resources aren't project-isolated**: templates, environments, K8s clusters, Git servers, image registries, audit logs are globally visible (subject to function points).
- **66 weak rules remain out of 126 generated baseline rules** (`strong 47 / medium 13 / weak 66`): HTTP 2xx alone doesn't prove business correctness; convergence continues.
- **No eval of real model behaviour distribution**: multi `tool_call`, fabricated tool names, not-continuing-from-results lack task-level regression stats.
- **CI scope**: GitHub Actions CI in `zebraops` / `zebra-demo` validates static & compose checks, while this repo runs offline unit tests and contract checks via `deploy/scripts/ci-local.sh` and pre-push hooks; full write / RAG / Xiaoma chains are verified via local `check-all.py` / `daily-check.py` or `demo/verify.sh` (13 assertion sections).
- **The local model stub is not a real model**: bag-of-words embeddings, excerpted answers — only for pipeline verification.

More itemised defects in [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md).

## 🔑 Credentials

`.env` / `deploy/local/stack.env` are not committed; the repo keeps only `*.example` templates. No token, password or model key may be committed; config reads show only a masked tail.

## 🔗 Related Repositories

GitHub [`ZebraOps`](https://github.com/ZebraOps) organization (all 11 public repositories, Apache-2.0):

| Repo | Role |
|---|---|
| [zebraops](https://github.com/ZebraOps/zebraops) | project front door, platform docs & synced demo stack |
| [zebra-demo](https://github.com/ZebraOps/zebra-demo) | one-command demo stack source (13 containers / seed / 13-section acceptance) |
| [zebra-admin](https://github.com/ZebraOps/zebra-admin) | frontend operations console |
| [zebra-gateway](https://github.com/ZebraOps/zebra-gateway) | API gateway (JWT auth + dynamic routes + reverse proxy) |
| [zebra-rbac](https://github.com/ZebraOps/zebra-rbac) | identity & permissions centre |
| [zebra-cicd](https://github.com/ZebraOps/zebra-cicd) | release centre & K8s infrastructure |
| [zebra-rag](https://github.com/ZebraOps/zebra-rag) | knowledge base & hybrid retrieval |
| [zebra-agent](https://github.com/ZebraOps/zebra-agent) | AI layer: control plane, MCP tool surface, Xiaoma assistant (this repo) |
| [zebra-alert](https://github.com/ZebraOps/zebra-alert) | alert intake, noise control, on-call & incident aggregation |
| [zebra-job](https://github.com/ZebraOps/zebra-job) | scheduler kernel, multi-step orchestration & multi-person approvals |
| [zebra-web](https://github.com/ZebraOps/zebra-web) | public website & system docs (Cloudflare Workers static multi-page) |

## 📄 License

[Apache-2.0](./LICENSE) — attribution notices in [NOTICE](./NOTICE).
