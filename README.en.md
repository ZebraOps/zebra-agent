# ZebraAgent

Governed tool surface and control plane for ZebraOps: MCP tools generated from the API contract, approval-gated writes with post-write verification, an incident state machine, knowledge-base retrieval, and the assistant "Xiaoma" (小马).

[中文](./README.md) | English

**Part of ZebraOps** — the AI-native intelligent operations platform: <https://github.com/ZebraOps/zebraops>

The premise is not "let the model operate production": make each operations action **authorizable, verifiable and replayable** first, and only then talk about autonomy.

## Why AI-native

AI for operations fails one of two ways. It is given a superuser account — when it is right nobody can prove it, when it is wrong nobody can stop it. Or it only answers questions, leaving untouched the work that consumes an on-call engineer: change a config, restart a service, roll back a release.

ZebraAgent takes a third position. The model acts only through **registered tools**, and every write is wrapped in `dry-run → human approval → execute → verify → rollback` under one `trace_id`. Authorization uses the **initiator's** permissions (on-behalf-of JWT), so the model is never more privileged than the person operating it. People keep decision rights; the model performs only what a person authorized, inside boundaries a person defined.

Not a chat box bolted onto a monitoring platform:

- The tool surface is **generated from the route contract**, so it cannot drift from the API.
- The assistant holds **no database handle and no Kubernetes client**; its only capability is calling a registered tool.
- Approval lives in a **separate service**, and there is deliberately no `approval_decide` tool — an agent that can approve its own writes is no approval at all.

## What's inside

- **Tool surface** (`mcp_server/zebra_mcp/`) — 43 tools generated from the route contract (240 actions: 111 read / 93 write / 36 destructive), plus hand-registered `incident_*`, `approval_list`, `rag_query`: 48 tool definitions. Registry, store, approvals, rollback.
- **Control plane** (`agent_api/`, 4125) — incident state machine, approval queue API, write reconciliation against `v_orphan_writes`, session resume, `/api/settings`.
- **Assistant** (`assistant/`, 4126) — Xiaoma runtime: tool loop, context, sessions, memory, capability gating, model config, pricing, external MCP sessions.
- **Docs** (`docs/`) — architecture, system map, known issues, AI-native design, roadmap, capability plan, runbook.

Per-tool `risk_max` decides visibility: 13 read-only tools, 6 with write actions, 24 with destructive ones. Write mode exposes only `read` and `write`.

## Architecture

```
                ┌──────────────────────────┐
 ZebraAdmin ───▶│ Xiaoma (assistant :4126) │
 (drawer)       │ loop / context / tools   │
                └───────────┬──────────────┘
                            │ MCP (stdio)
                ┌──────────────────────────┐      ┌─────────────────────┐
                │ MCP server               │ ◀──▶ │ External MCP        │
                │ 48 tools / 240 actions   │      │ stdio / http        │
                │ read: direct             │      │ mcp_<server>__<x>   │
                │ write: approval-gated    │      └─────────────────────┘
                └───────────┬──────────────┘
                            │ on-behalf-of JWT
                ┌──────────────────────────┐
                │ ZebraGateway :4121       │──▶ RBAC :4122 / CICD :4123 / RAG :4124
                └──────────────────────────┘
                            │
                ┌──────────────────────────┐      ┌─────────────────────┐
                │ agent_api :4125          │ ◀──▶ │ platform_config     │
                │ incident/approval/resume │      │ hot reload, 30 s    │
                └──────────────────────────┘      └─────────────────────┘
```

The assistant is a separate hop but reaches the **same destination**: every action ends at the gateway, where JWT check and permission decision happen once and produce one audit record. Writes take five steps (see [Safety model](#safety-model)).

## Quick start (local full stack)

Requirements: Docker Desktop, Python 3.11, `kind`, Node 18+.

```powershell
# 1) Infrastructure: PostgreSQL (15432), Jenkins (9080), registry (5000)
docker compose -f deploy/docker-compose.infra.yml up -d
# 2) Service containers: gateway / cicd
docker compose -f deploy/docker-compose.services.yml up -d

# 3) Python services — one command, injects stack.env
powershell -NoProfile -ExecutionPolicy Bypass -File deploy/local/start-all.ps1

# 4) Front end
cd F:/code/zebraops/ZebraAdmin && npm run dev      # :4120
```

`start-all.ps1` waits until every port listens before reporting success (~40–45 s); stop with `deploy/local/stop-all.ps1`. Ports: 4120–4126, 18080 edge, 15432 PostgreSQL, 4199 model stub.

> `agent_api` must start **from the repository root** as `python -m uvicorn agent_api.app:app`. Running `app:app` from inside `agent_api/` fails with `attempted relative import with no known parent package`.

```bash
python -m pytest tests -q                        # 115 tests collected
python deploy/scripts/check-all.py --fast        # 8 checks, ~20 s
python deploy/scripts/daily-check.py             # e2e + live verification + write reconciliation
```

CI (`.gitlab-ci.yml`) runs the subset needing no live stack, against a throwaway PostgreSQL.

## Safety model

**Four permission layers, default deny.** All four must pass: function point (`functions` plus gateway — without it the UI renders no button), project scope (`role_repos` / `user_grants`), knowledge collection (`role_collections`), and capability (`/agent/capabilities`, which tools the model can see; no binding means read-only tools only). Empty permission means no projects and no collections, the opposite of the usual PaaS default. Gateway decisions are cached for 300 s.

**On-behalf-of authorization.** The runtime takes the initiator's JWT, never a service account; `agent-mcp` exists only for background jobs. An administrator using Xiaoma can change a cluster; a read-only user using the same assistant can only look.

**Writes are a protocol, not a call.**

- **Dry run.** `dry_run=true` returns the computed effect and writes nothing.
- **Approval as a queue row.** Without `approval_id` the server creates an `agent_approval` row in `pending` (`pending` / `approved` / `rejected` / `executed` / `failed` / `rolled_back`) with a `pre_state` snapshot for rollback. A human approves in the Xiaoma card, the approval centre, or `approval_cli approve <id> --by <name>`; the call resumes with that id.
- **Two-phase bookkeeping.** The tool-call row is written in-flight before the request and completed after it; `v_orphan_writes` exposes the window where a value changed but no result was recorded.
- **Post-write verification.** Each write re-reads real state through a rule in `tools/verify_rules*.yaml` (hand-written, id-keyed auto rules, generated from path shape); the outcome is stored as `verify_status`, and anything unverified appears in `v_unverified_writes`.
- **Rollback.** `tools/rollback_rules.yaml` names the fields that may be restored; a rollback is a new tool call with `rollback_of` pointing at the original, and the approval moves to `rolled_back`.

Current coverage, as reported by `python tools/gen_verify_all.py --check`: 129 non-read-only actions, 122 rules (48 strong / 13 medium / 61 weak), 7 explicitly unverifiable, 0 uncovered.

`tests/test_verify_coverage.py` enforces four assertions rather than trusting that count: every non-read-only action is covered or explicitly unverifiable; each "unverifiable" carries a reason; every `strong` rule asserts a concrete field value, not HTTP 200; generated rules may not reference a missing tool or action.

**Audit and replay.** `agent_trace` and `agent_tool_call` record plan, tool, parameters, result, verification outcome and errors under one `trace_id`. Incidents move through `observe → hypothesize → plan → awaiting_approval → acting → verifying → closed`, so a responder can reconstruct what was tried, by whom, with what result.

**Surface control.** `ZEBRA_ALLOW_WRITE` is off by default, and `feature.agent.write_enabled=false` in `platform_config` cuts the surface to read-only regardless of what a user ticks in the UI. Control-plane write tools cannot be re-mounted via an external MCP server to bypass `allow_write`.

## Maintaining the catalog

`tools/catalog.yaml` decides what Xiaoma can call; it is generated from the contract snapshot, so a route added without regenerating is invisible to the model:

```bash
python scripts/extract_routes.py F:/code/zebraops contracts/routes_actual.yaml
python tools/gen_catalog.py                       # regenerate catalog.yaml
curl -X POST localhost:4126/assistant/capabilities/sync -H "Authorization: Bearer ***"
```

Grouping is by resource (a coarse `cicd:k8s` prefix would put 35 actions in one tool and make selection unreliable), unusable endpoints are excluded (`/terminal`, tar-stream `/download`, multipart `/upload`), and sync prunes stale rows.

## Known limitations

Overstating verification is the failure mode this project exists to avoid:

- **Verification coverage is uneven.** 61 of 122 rules are `weak`: they prove the endpoint answered, not that the change took effect. 7 actions are marked unverifiable with a stated reason (pod or container `exec`, `connect`, password set, no read-back path) and appear in `v_unverified_writes` rather than counting as passed.
- **Destructive actions are unavailable to the model.** 36 exist in the catalog and UI, but write mode exposes only `read` and `write`; graduating them is an open decision.
- **Approvals are one queue, routed by business domain only.** Domain rules (`job_approval_rules`) live in ZebraJob for job steps; this queue has no escalation, paging, or two-person rule.
- **No automatic model failover.** Single binding: if the endpoint fails the turn ends with a `model_failed` event, and recovery is an admin changing the model. No per-task cheap-model routing.
- **Write bookkeeping is not a transaction.** Two-phase recording plus reconciliation narrows the interrupt window but does not close it; no outbox. Streaming calls record no usage.
- **Incident transitions are mostly operator-driven.** A verified write can advance a related incident, but no rule engine maps every verification outcome to a state change.
- **Single deployment, no tenancy.** Templates, environments, clusters, Git servers, registries and audit logs are global subject to function permissions; no installer or Helm chart.
- **The local model stub is not a model.** Bag-of-words embeddings and excerpted answers for pipeline testing; retrieval quality numbers come from a real model, not from it.

Detail: [`KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md), [`CAPABILITY-PLAN.md`](docs/CAPABILITY-PLAN.md).

## Related repositories

Part of the ZebraOps platform, alongside the console, gateway, RBAC, CICD, RAG, alerting and job services. This repository is the agent layer: it calls the platform; it does not replace it.

## License

Apache License 2.0 — see [`LICENSE`](LICENSE). Attribution notices are in [`NOTICE`](NOTICE).
