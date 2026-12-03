# ZebraAgent

[中文](./README.md) | English

The **AI-native layer** of ZebraOps: a governed MCP tool surface + incident state machine + knowledge-base RAG + the ops assistant "Xiaoma".

Core premise: not "let the model operate production" — make each action **authorizable, verifiable and replayable** first, then talk about autonomy.

> To see it running: the project intro and one-command demo stack live in
> **`../zebra-ops`** (the ZebraOps demo-stack repo, `bash demo/up.sh`). This repo holds only the service implementation.

<!-- zebra-platform-map: identical in all 10 repos; change one, change them all -->
> **One service of the ZebraOps platform.** Website <https://web.zops.org.cn> · Docs <https://web.zops.org.cn/docs.html> · One-command full demo: [ZebraDemo](https://gitlab.com/zebra-ops/zebraops)

| Service | Responsibility | Port |
| --- | --- | --- |
| [ZebraGateway](https://gitlab.com/zebra-ops/zebra-gateway) | Single entry: JWT auth, dynamic routes, allowlist, access log | 4121 |
| [ZebraRBAC](https://gitlab.com/zebra-ops/zebra-rbac) | Users, departments, roles, permission points, menu tree | 4122 |
| [ZebraCICD](https://gitlab.com/zebra-ops/zebra-cicd) | Applications, builds, releases, K8s clusters and hosts | 4123 |
| [ZebraRAG](https://gitlab.com/zebra-ops/zebra-rag) | Knowledge base, chunking, retrieval, evaluation | 4124 |
| [**ZebraAgent**](https://gitlab.com/zebra-ops/zebra-agent) | Agent, MCP tool surface, XiaoMa assistant | 4125 |
| [ZebraAlert](https://gitlab.com/zebra-ops/zebraalert) | Alert ingest, normalize, noise control, on-call, incidents | 4127 |
| [ZebraJob](https://gitlab.com/zebra-ops/zebrajob) | Scheduler kernel, multi-step orchestration, approvals, retries | 4128 |
| [ZebraAdmin](https://gitlab.com/zebra-ops/zebra-admin) | Web console (React, the only frontend) | 4120 |
| [ZebraWeb](https://gitlab.com/zebra-ops/zebraweb) | Website (static single page, bilingual) | 5173 |
| [ZebraDemo](https://gitlab.com/zebra-ops/zebraops) | Demo stack orchestration + project overview | 8080 |

## 🎯 Three Goals (current state)

| Goal | Status |
|---|---|
| Whole platform AI-native, pluggable models | ✅ Models stored in DB (Fernet-encrypted), switchable via `/agent/models`; default `deepseek-flash`, verified `glm-5.2` (Bailian compat mode) and local stub `stub-1` |
| Globally summonable ops assistant Xiaoma | ✅ Side-drawer available everywhere, sessions isolated per user; tool surface 43 tools / 237 actions |
| Manage skills / MCP / models / config | ✅ Capability management (skill + tool allowlist), external MCP registry, model management, platform config centre `/settings` |

Roadmap: **run everything locally first, then push online.**

## ❓ The Problem It Solves

Two ways ops AI traditionally fails:

1. **Give the model a superuser account** — when it's right nobody knows, when it's wrong nobody can stop it.
2. **Only read-only Q&A** — useful but limited; what actually drains on-call time is write operations like "change a config, restart a service".

ZebraAgent's approach: the model acts only through **registered tools**; every write is wrapped in **dry-run → human approval → execute → verify → rollback**, each step recorded under one `trace_id`; authorization uses the **initiator's** permissions (on-behalf-of JWT), so the model is never more privileged than the person operating it.

## 🧭 Position in the Platform

```
              ┌──────────────────────────────┐
ZebraAdmin ──▶│ Xiaoma (assistant :4126)      │
  (Xiaoma      │  loop / context / tools       │
   Drawer)     └───────────┬──────────────────┘
                           │ MCP (stdio)
              ┌────────────▼──────────────────┐        ┌────────────────────┐
              │ MCP server (43 tools / 237 act)│◀──────▶│ External MCP        │
              │ read: direct / write: approval │ persist │ stdio / http       │
              └────────────┬──────────────────┘        │ mcp_<srv>__<tool>  │
                           │ on-behalf-of JWT          └────────────────────┘
              ┌────────────▼──────────────────┐
              │ ZebraGateway :4121            │──▶ RBAC :4122 / CICD :4123 / RAG :4124
              └───────────────────────────────┘
                           │
              ┌────────────▼──────────────────┐        ┌────────────────────┐
              │ agent_api :4125 (control plane)│◀──────▶│ platform_config     │
              │ incident / approval / settings │        │ 23 keys, 30s hot    │
              └───────────────────────────────┘        └────────────────────┘
```

## 📁 Directory Structure

```
ZebraAgent/
├── assistant/            # Xiaoma runtime: loop / context / tools / sessions / memory / pricing / capability / config read
├── mcp_server/zebra_mcp/ # MCP tool surface: registry / store / approvals / rollback / catalog
│   ├── control_tools.py  #   control-plane tools (incidents / approval queries)
│   └── knowledge_tools.py#   knowledge-base tools (rag_query / rag_documents / rag_document_create)
├── agent_api/            # control-plane HTTP: incident, approval, write reconciliation, resume, /api/settings
├── contracts/            # route & permission contracts (auto-extracted + validated)
├── db/                   # audit, capability, memory, approval, incident, platform_config schema scripts
├── tools/                # catalog.yaml / verify_rules.yaml / rollback_rules.yaml + generators
│                         # + stub_model_server.py (local OpenAI-compatible stub, incl. embedding & rerank)
├── deploy/
│   ├── local/start-all.ps1   # one-command local full-stack start (~40–45s; ports below)
│   ├── scripts/              # check-all / kb-eval / kb_corpus / check-settings-keys / gen-system-map …
│   └── docker-compose.*.yml  # infra / services
├── eval/                 # Xiaoma eval set
├── tests/                # pytest unit tests (some need JWT_SECRET etc.)
├── skills/               # skill examples (skill text is DB-authoritative)
└── docs/                 # SYSTEM-MAP.md / KNOWN-ISSUES.md / superpowers/specs/*
```

## 🚧 Five Ground Rules (no code may bypass)

1. **The agent never connects directly to the DB or K8s** — every action is a tool call.
2. **Authorization happens at the Gateway** — tool calls carry an on-behalf-of JWT, intersected with the **initiator's** permissions.
3. **Writes must be dry-run + approval + verify + rollback declaration** — missing any one disqualifies the tool from model use.
4. **Every decision is traced & audited** (`trace_id` spans plan → tool → result → verify).
5. **Approval is always human** — there is no `approval_decide` tool, or it's self-approval in disguise.

## 🚀 Quick Start (local full stack)

```powershell
# Deps: Docker Desktop, Python 3.11, kind (for K8s drills), Node 18+
# 1) Infrastructure
docker compose -f deploy/docker-compose.infra.yml up -d     # PG(15432) + Redis + Jenkins + registry
docker compose -f deploy/docker-compose.services.yml up -d  # gateway / cicd

# 2) Platform services (one command, auto-injects stack.env)
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-all.ps1

# 3) Frontend
cd ../zebra-admin && npm run dev               # :4120
```

Stop: `deploy/local/stop-all.ps1`. `start-all.ps1` waits until each port actually listens before reporting success, ~40–45 s total.

> `agent_api` must start **from the repo root** as `-m uvicorn agent_api.app:app`; running `app:app` from inside `agent_api/` fails with `attempted relative import with no known parent package`.

### Ports

| Port | Service | Notes |
|---|---|---|
| 4120 | ZebraAdmin | Vite frontend console |
| 4121 | ZebraGateway | auth + reverse proxy (`/rbac` `/cicd` `/rag`) |
| 4122 | ZebraRBAC | identity & permissions |
| 4123 | ZebraCICD | release / K8s (container `zebra-cicd`) |
| 4124 | ZebraRAG | knowledge base (chunking / retrieval / streaming Q&A) |
| 4125 | agent_api | control plane: incident / approval / settings |
| 4126 | Xiaoma | assistant runtime (SSE) |
| 18080 | zebra-edge | unified entry (nginx) |
| 15432 | PostgreSQL | host port (5432 in container), DBs `zebra_{rbac,gateway,cicd,rag}` |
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

```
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
| Versioning | Every write stores a full snapshot (`document_versions`), viewable & rollback-able; **backfill a snapshot before the first edit**, otherwise the first version stores post-edit content |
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

> Source files for the four diagrams are in `docs/diagrams/rag/` (SeeCode JSON); node-to-code mapping in [`docs/RAG-ARCHITECTURE.md`](docs/RAG-ARCHITECTURE.md).

### Endpoints (16 business endpoints)

```
GET  /api/collections · /api/documents · /api/documents/{id}/chunks
POST /api/documents · /api/documents/upload · /api/documents/upload-zip
POST /api/documents/{id}/process        # idempotent chunk rebuild (incremental)
GET  /api/documents/{id}/versions · /versions/{n}
POST /api/documents/{id}/versions/{n}/restore
POST /api/query                         # one-shot return
POST /api/query/stream                  # SSE: sources → delta×N → done (refusal sends only refused+done)
GET  /api/search                        # recall debug: retrieval only, no LLM, with score/rerank-score/hybrid flags
```

(18 paths in OpenAPI total, including `/` and `/health`.)

> The frontend **cannot read streams with axios** (it doesn't do streaming); use `fetch + ReadableStream` to parse SSE manually.

## ⚙️ Platform Config Centre (`/settings`)

Control switches scattered across microservices are unified into `platform_config` (**23 keys / 6 groups**), **hot-reloaded in 30s** — no config edits, no restarts.

| Group | Keys | Items | Consumers |
|---|---|---|---|
| Model & vectors | 7 | `rag.llm.model` / `endpoint` / `api_key` (write-only), `rag.embedding.*`, `rag.rerank.model` | RAG, Xiaoma |
| Retrieval & answer | 5 | `rag.min_score` / `rag.top_k` / `rag.llm.temperature` / `max_tokens` / `rag.rerank.enabled` | RAG |
| Ingest & chunking | 4 | `rag.chunk_size` / `chunk_overlap` / `rag.upload.max_mb` / `max_zip_entries` | RAG |
| Release policy | 2 | `cicd.deploy.max_batch_size`, `cicd.task.stale_timeout_minutes` (**needs restart**) | CICD |
| Auth & session | 2 | `rbac.password.min_length` / `rbac.access_token_expire_minutes` | RBAC |
| Feature flags | 3 | `feature.agent.write_enabled` / `feature.deploy.auto_rollback_default` / `feature.rag.enabled` | Xiaoma, CICD, RAG |

Layering (**not all config belongs on the page**):

| Layer | Stored in | Examples | Page-editable? |
|---|---|---|---|
| L0 startup params | `stack.env` / `deploy/.env` | PG address, ports | No |
| L1 platform switches | `platform_config` | thresholds, batch caps, feature flags | ✅ 30s hot |
| L2 resource-level | business tables + resource auth | an app's deploy config | via its own page |
| L3 secrets | pointer + encrypted storage | model key, PAT | write-only |

`deploy/scripts/check-settings-keys.py` does **bidirectional** validation: "row in DB but nobody reads it" and "code reads it but no row in DB" both fail.

## 🧰 Tool Surface (43 tools / 237 actions)

| Source | Count | Notes |
|---|---|---|
| Auto-generated from contract | 42 | generated from routes extracted in `contracts/`, via the gateway, RBAC-bound |
| Hand-registered | 4 | `incident_list` / `incident_open` / `incident_advance` / `approval_list` (3 knowledge tools registered separately by an init script) |
| External MCP | dynamic | mounted with prefix `mcp_<server>__<tool>` after registration |

Risk distribution (`risk_max`): **13 read-only**, 6 with write actions, 24 with destructive actions.

**Boundaries**: no `approval_decide` exists (approval is human); destructive actions are never handed to the model; control-plane write tools cannot be re-mounted via external MCP to bypass `allow_write`; when `feature.agent.write_enabled=false` the surface is cut to read-only (the frontend "allow writes" checkbox has no effect).

## 🔁 After changing an API: update the tool catalog

What Xiaoma / MCP can call is decided entirely by `tools/catalog.yaml`, which is generated from the **contract snapshot**.
Add a backend endpoint without these three steps and the model will never see it (symptom: "ask Xiaoma to check a ConfigMap, it says it has no such capability"):

```bash
python scripts/extract_routes.py ../zebra-ops contracts/routes_actual.yaml
python tools/gen_catalog.py                     # generate catalog.yaml
curl -X POST localhost:4126/assistant/capabilities/sync -H "Authorization: Bearer ***"
```

Three rules:

1. **Group by resource**: a coarse `cicd:k8s` prefix stuffs 35 actions into one tool the model can't reliably pick; `gen_catalog.py` splits k8s paths by `/clusters/{id}/<sub>` into `cicd_k8s_pods` / `cicd_k8s_configmaps` etc.
2. **Don't expose endpoints the model can't use**: `/terminal` (WebSocket), `/download` (tar stream), `/upload` (multipart) are excluded via `EXCLUDE_PATH_SUBSTR`.
3. **Sync prunes stale tools**: after changing grouping, old tool rows must be deleted, or the model sees both old and new sets and picks a non-existent route.

## 🔐 Permissions (four gates + default deny)

| Layer | Where | Controls |
|---|---|---|
| Function point | `functions` table + gateway | whether an endpoint can be called (no permission → **button not rendered**, not greyed) |
| Project scope | `role_repos` / `user_grants` | which projects a role/user can see (apps limited to one's own) |
| Knowledge collection | `role_collections` | which collections can be searched (documents / retrieval / Q&A all pass this) |
| Capability | `/agent/capabilities` | which tools/skills the model **can see** (no binding = read-only only) |

All four must pass to execute. Empty permissions = no projects / collections visible (**default deny**, opposite of the usual PaaS, intentional).
Gateway auth cache TTL is 300s: after changing roles / projects / function points, either wait 5 minutes or restart the gateway.

## ✅ Write Verification

`tools/catalog.yaml` now has **43 tools / 237 actions** (108 read / 93 write / 36 destructive — **129 non-read-only actions**).
Verification rules live in three files, **126 after merge & dedup**:

| File | Rules | Source |
|---|---|---|
| `tools/verify_rules.yaml` | 9 | hand-written (critical paths, most specific assertions) |
| `tools/verify_rules.auto.yaml` | 14 | auto from create-type endpoints' returned id |
| `tools/verify_rules.generated.yaml` | 124 | `gen_verify_all.py` by path shape |

Rule strength is strong / medium / weak; what matters isn't the count but these four assertions in `tests/test_verify_coverage.py`:

| Test | Guards |
|---|---|
| `test_every_write_action_is_covered` | every non-read-only action has a rule or is explicitly marked "unverifiable" |
| `test_unverifiable_has_reason` | "unverifiable" must state a reason (e.g. `cicd_servers.exec`, `cicd_k8s.connect`, `cicd_linux_machines.connect`) |
| `test_strong_rules_assert_something_concrete` | strong rules must assert a concrete field, not just HTTP 200 |
| `test_generated_rules_dry_check` | generated rules may not reference a missing tool/action |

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

## 🧪 Testing

```bash
# from the repo root
python -m pytest tests -q
```

Coverage: capability trimming, write atomicity (two-phase bookkeeping + `v_orphan_writes` reconciliation), verify-rule coverage, memory soft-delete / restore, session ownership, title generation rejecting "answer-as-title", incident state-machine transitions, etc.

Other repos' tests:

| Repo | Cases | Notes |
|---|---|---|
| ZebraRBAC | 93 passed (2 xfail) | separate `zebra_rbac_test` DB |
| ZebraRAG | 103 passed | `zebra_rag_test` DB + deterministic stand-in vectors (`PG_SERVER=127.0.0.1:15432`) |
| ZebraGateway | 57 Tests / 194 cases (incl. sub-cases) | self-registers a fake sql driver in-test |
| ZebraCICD | 59 Tests / 245 cases (incl. sub-cases) | DryRun + deliberately-failing connections, no real cluster |

## 🛠️ Common Commands

```bash
python tools/extract_routes.py     # re-extract route contract (run when source changes)
python tools/check_contracts.py    # validate contract: drift, missing permission points, risk conflicts
python tools/gen_verify_all.py     # generate verify rules by path shape
python tools/introspect_lists.py   # probe real endpoints for fields (don't guess field names)
python mcp_server/smoke_test.py    # MCP protocol + real tool-call self-test
python mcp_server/rag_tool_check.py# verify just the rag_query tool

python deploy/scripts/rebuild-embeddings.py    # full rebuild after changing embedding model (dry-run default, --apply to execute)
python deploy/scripts/kb_corpus.py            # load eval corpus (idempotent)
python deploy/scripts/kb-eval.py --run        # run RAG eval (64 cases)
python deploy/scripts/check-settings-keys.py  # config consistency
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

- **Destructive actions not exposed to the model**: write mode only opens read / write.
- **Write bookkeeping is not a DB transaction**: two-phase + reconciliation view done, but the interrupt window can still leave "value changed, result not recorded".
- **Streaming Q&A records no usage**: `agent_llm_call` only stats one-shot endpoints; streaming-call tokens / cost aren't captured.
- **Changing embedding model requires a full rebuild**: there's now a 409 block + `/health` consistency check, but retrieval is unreliable during rebuild; changing dimension also requires altering the `vector(N)` column.
- **MMR off by default**: turning it on drops Recall (100%→98%), see the eval table.
- **Permission cache 300s**: no proactive cache clear after permission changes.
- **Platform-level resources aren't project-isolated**: templates, environments, K8s clusters, Git servers, image registries, audit logs are globally visible (subject to function points).
- **38 weak + 9 untagged-strength rules**: an endpoint answering doesn't mean the result is right.
- **No eval of real model behaviour distribution**: multi tool_call, fabricated tool names, not-continuing-from-results lack stats.
- **Limited CI coverage**: `.gitlab-ci.yml` runs only the unit subset needing no live stack (against a throwaway PostgreSQL); write / RAG / Xiaoma chains still rely on local `check-all.py` / `daily-check.py`.
- **The local model stub is not a real model**: bag-of-words embeddings, excerpted answers — only for pipeline verification.

More itemised defects in [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md).

## 🔑 Credentials

`.env` / `deploy/local/stack.env` are not committed; the repo keeps only `*.example` templates. No token, password or model key may be committed; config reads show only a masked tail.

## 🔗 Related Repositories

Private GitLab (ZebraOps group):

| Repo | Role |
|---|---|
| [zebra-admin](https://gitlab.com/zebra-ops/zebra-admin) | frontend console |
| [zebra-gateway](https://gitlab.com/zebra-ops/zebra-gateway) | gateway (auth + reverse proxy) |
| [zebra-rbac](https://gitlab.com/zebra-ops/zebra-rbac) | identity & permissions |
| [zebra-cicd](https://gitlab.com/zebra-ops/zebra-cicd) | release / K8s |
| [zebra-rag](https://gitlab.com/zebra-ops/zebra-rag) | knowledge base |
| [zebra-agent](https://gitlab.com/zebra-ops/zebra-agent) | this repo |

## 📄 License

[Apache-2.0](./LICENSE) — attribution notices in [NOTICE](./NOTICE).
