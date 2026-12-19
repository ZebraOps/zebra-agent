"""审计 + 审批的持久化层（PostgreSQL）。

一条链路：
    agent_trace（一次会话）→ agent_tool_call（每次调用）→ agent_approval（写操作审批）

设计原则：写操作没有审批人就不许入库（agent_tool_call 上有 CHECK 约束兜底），
所以这里宁可抛错，也不静默放行。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

try:
    import psycopg2
    import psycopg2.extras
except ImportError:                     # 允许在没装 psycopg2 的机器上只用 JSONL 审计
    psycopg2 = None


def _load_env_file() -> None:
    """从 deploy/local/stack.env 补 PG 凭据（本地开发便利，缺就跳过）。"""
    if os.environ.get("PG_PASSWORD") or os.environ.get("ZEBRA_PG_DSN"):
        return
    env = Path(__file__).resolve().parents[2] / "deploy" / "local" / "stack.env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("export ") and "=" in line:
            k, v = line[len("export "):].split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def dsn() -> str | None:
    _load_env_file()
    if os.environ.get("ZEBRA_PG_DSN"):
        return os.environ["ZEBRA_PG_DSN"]
    pw = os.environ.get("PG_PASSWORD")
    if not pw:
        return None
    user = os.environ.get("PG_USER", "zebra")
    host = os.environ.get("PG_HOST") or os.environ.get("PG_SERVER") or "127.0.0.1"
    embedded_port = ""
    if ":" in host:
        host, _, embedded_port = host.rpartition(":")
    port = os.environ.get("PG_PORT") or embedded_port or "5432"
    db = os.environ.get("ZEBRA_PG_DB", "zebra_cicd")
    return f"postgresql://{user}:{pw}@{host}:{port}/{db}"


def args_digest(args: dict) -> str:
    payload = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class Store:
    """审计与审批。PG 不可用时退化为"只写 JSONL"，但写操作会被拒绝。"""

    def __init__(self, jsonl_path: Path, actor: str = "zebra-mcp", trace_id: str | None = None):
        self.jsonl_path = jsonl_path
        self.actor = actor
        self._conn = None
        # 小马会把「同一次对话」的 trace_id 传进来，让 llm_call 与 tool_call 能 join；
        # MCP server 不传，就自己造一个。
        self._trace_id: str | None = trace_id
        self._trace_ready: bool = False
        self.session_id: int | None = None        # 小马对话时会设，审批单要记下来（批准后可自动续跑）
        self._step = 0
        self._dsn = dsn()
        if self._dsn and psycopg2:
            try:
                self._conn = psycopg2.connect(self._dsn, connect_timeout=5)
                self._conn.autocommit = True
            except Exception as exc:                     # noqa: BLE001
                print(f"[zebra-mcp] PG 不可用，审计退化为 JSONL：{exc}", flush=True)
                self._conn = None

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:                            # noqa: BLE001
                pass
            self._conn = None

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ---------- trace ----------
    def _ensure_trace(self) -> None:
        """惰性创建 agent_trace：仅在真正写 agent_tool_call / agent_approval 前落库，
        避免 /health 探针或纯只读查询刷出大量孤儿 trace。"""
        if self._trace_ready or not self._conn:
            return
        if self._trace_id:
            self.open_trace(session_id=self.session_id,
                            agent_identity=(self.actor.split(":")[0] or "zebra-mcp"))
            return
        self._trace_id = f"mcp-{uuid.uuid4().hex[:12]}"
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_trace (trace_id, session_id, actor_open_id, agent_identity, goal, status)
                   VALUES (%s, %s, %s, %s, %s, 'running')
                   ON CONFLICT (trace_id) DO NOTHING""",
                (self._trace_id, str(self.session_id) if self.session_id else self._trace_id,
                 self.actor, "zebra-mcp",
                 "MCP 工具会话（每次会话惰性创建一条 trace，便于把同一进程的调用串起来）"),
            )
        self._trace_ready = True

    def open_trace(self, *, session_id: int | None = None, agent_identity: str = "xiaoma",
                   goal: str = "") -> str:
        """用已有 trace_id 开一条 trace 记录（幂等）。小马在每个请求开始时调一次，
        这样 agent_llm_call 与 agent_tool_call 能挂在同一条 trace 上。"""
        if not self._trace_id:
            self._trace_id = f"mcp-{uuid.uuid4().hex[:12]}"
        if self._conn:
            try:
                with self._conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO agent_trace (trace_id, session_id, actor_open_id, agent_identity, goal, status)
                           VALUES (%s, %s, %s, %s, %s, 'running')
                           ON CONFLICT (trace_id) DO NOTHING""",
                        (self._trace_id, str(session_id) if session_id else self._trace_id,
                         self.actor, agent_identity, goal[:200]),
                    )
                self._trace_ready = True
            except Exception as exc:                 # noqa: BLE001 - trace 写失败不阻断对话
                print(f"[store] 开 trace 失败：{exc}", flush=True)
        return self._trace_id

    @property
    def available(self) -> bool:
        return self._conn is not None

    # ---------- 工具调用审计 ----------
    def log_call(self, *, tool: str, action: str, perm: str, risk: str, args: dict,
                 dry_run: bool, http_status: int | None, duration_ms: float,
                 approved_by: str | None = None, approval_id: int | None = None,
                 verify_status: str | None = None, error: str | None = None,
                 rollback_of: int | None = None) -> None:
        if self.available:
            self._ensure_trace()
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "trace_id": self._trace_id,
            "tool": tool,
            "action": action,
            "perm": perm,
            "risk": risk,
            "args": args,
            "dry_run": dry_run,
            "approved_by": approved_by,
            "http_status": http_status,
            "duration_ms": round(duration_ms, 1),
            "error": error,
        }
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        if not self.available:
            return
        self._step += 1
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_tool_call
                   (trace_id, step_no, tool, perm, risk, args, dry_run, approved_by,
                    result, error, duration_ms, verify_status, approval_id, rollback_of)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (self._trace_id, self._step, tool, perm, risk,
                 json.dumps(args, ensure_ascii=False), dry_run, approved_by,
                 json.dumps({"http_status": http_status}, ensure_ascii=False), error,
                 int(duration_ms), verify_status, approval_id, rollback_of),
            )

    # ---------- 写操作两阶段记账 ----------
    def begin_call(self, *, tool: str, action: str, perm: str, risk: str, args: dict,
                   approved_by: str | None, approval_id: int | None = None,
                   rollback_of: int | None = None) -> int:
        """执行**之前**先落一条 in-flight：万一执行到一半进程挂了，
        数据库里仍留着「这个写可能已经生效」的证据，能对上账。"""
        if not self.available:
            raise RuntimeError("PG 不可用：记账不可用，写操作一律拒绝")
        self._ensure_trace()
        self._step += 1
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_tool_call
                   (trace_id, step_no, tool, perm, risk, args, dry_run, approved_by,
                    exec_state, approval_id, rollback_of)
                   VALUES (%s,%s,%s,%s,%s,%s,false,%s,'inflight',%s,%s) RETURNING id""",
                (self._trace_id, self._step, tool, perm, risk,
                 json.dumps(args, ensure_ascii=False), approved_by, approval_id, rollback_of),
            )
            return int(cur.fetchone()[0])

    def finish_call(self, call_id: int, *, http_status: int | None, result: Any,
                    error: str | None = None, duration_ms: float = 0.0,
                    verify_status: str | None = None,
                    exec_state: str = "done") -> None:
        """执行**之后**补结果。失败会抛：调用方要能感知「账没记上」。"""
        if not self.available:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE agent_tool_call
                   SET result=%s, error=%s, duration_ms=%s,
                       verify_status=%s, exec_state=%s, finished_at=now()
                   WHERE id=%s""",
                (json.dumps({"http_status": http_status, "body": result},
                            ensure_ascii=False) if http_status is not None else None,
                 error, int(duration_ms), verify_status, exec_state, call_id),
            )

    def pending_writes(self, older_than_minutes: int = 0) -> list[dict]:
        """还没补上结果的写操作（可能已生效）。"""
        if not self.available:
            return []
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT id, created_at, tool, args->>'action' AS action, args,
                          approval_id, approved_by
                   FROM agent_tool_call
                   WHERE exec_state = 'inflight'
                     AND created_at < now() - (%s || ' minutes')::interval
                   ORDER BY id DESC""", (str(int(older_than_minutes)),))
            return [dict(r) for r in cur.fetchall()]

    def resolve_write(self, call_id: int, *, exec_state: str, note: str = "") -> None:
        if exec_state not in ("done", "failed", "unknown"):
            raise ValueError("exec_state 只能是 done / failed / unknown")
        if not self.available:
            raise RuntimeError("PG 不可用")
        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE agent_tool_call
                   SET exec_state=%s, finished_at=now(),
                       error=COALESCE(NULLIF(%s,''), error)
                   WHERE id=%s AND exec_state='inflight'""",
                (exec_state, note, call_id),
            )
            if cur.rowcount == 0:
                raise KeyError(call_id)

    def log_event(self, **fields) -> None:
        """只写 JSONL 的事件（例如 pending_approval）。

        故意不写 agent_tool_call：那张表有 CHECK 约束「risk != read 必须有审批人」，
        而"发起审批"本身还没有审批人。审批请求留在 agent_approval 里。
        """
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "trace_id": self._trace_id, **fields}
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ---------- 审批 ----------
    def create_approval(self, *, tool: str, action: str, perm: str, risk: str, args: dict,
                        pre_state: dict | None = None, origin: str = "human") -> int:
        if not self.available:
            raise RuntimeError("PG 不可用，无法创建审批单；写操作一律拒绝")
        self._ensure_trace()
        with self._conn.cursor() as cur:
            cur.execute(
                """INSERT INTO agent_approval (tool, action, perm, risk, args, args_digest, requested_by,
                                              pre_state, origin, session_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (tool, action, perm, risk, json.dumps(args, ensure_ascii=False),
                 args_digest(args), self.actor,
                 json.dumps(pre_state, ensure_ascii=False) if pre_state is not None else None, origin,
                 self.session_id),
            )
            return cur.fetchone()[0]

    def find_tool_call_by_approval(self, approval_id: int) -> int | None:
        """找到这次审批真正执行时写下的 tool_call 行（回滚要挂在它后面）。"""
        if not self.available:
            return None
        with self._conn.cursor() as cur:
            cur.execute(
                """SELECT id FROM agent_tool_call
                   WHERE approval_id = %s AND dry_run = false
                     AND COALESCE(args->>'action','') NOT LIKE 'rollback:%%'
                   ORDER BY id DESC LIMIT 1""", (approval_id,))
            row = cur.fetchone()
            return row[0] if row else None

    def get_approval(self, approval_id: int) -> dict | None:
        if not self.available:
            return None
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM agent_approval WHERE id = %s", (approval_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def mark_executed(self, approval_id: int, *, ok: bool, result: Any, error: str | None = None) -> None:
        if not self.available:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE agent_approval
                   SET status=%s, executed_at=now(), result=%s, error=%s
                   WHERE id=%s""",
                ("executed" if ok else "failed", json.dumps(result, ensure_ascii=False), error, approval_id),
            )

    def mark_rolled_back(self, approval_id: int, *, result: Any, error: str | None = None) -> None:
        """回滚完成：审批单进 rolled_back，原始结果保留在 result 里。"""
        if not self.available:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE agent_approval SET status='rolled_back', rolled_back_at=now(),
                          rollback_result=%s, rollback_error=%s
                   WHERE id=%s""",
                (json.dumps(result, ensure_ascii=False), error, approval_id),
            )

    def record_rollback_failure(self, approval_id: int, *, result: Any, error: str) -> None:
        """回滚失败：记录失败原因但不修改 status（保持 executed），允许修复后人工重试回滚。"""
        if not self.available:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE agent_approval SET rollback_result=%s, rollback_error=%s
                   WHERE id=%s""",
                (json.dumps(result, ensure_ascii=False), error, approval_id),
            )

    # ---------- 给 CLI 用的 ----------
    def decide(self, approval_id: int, approve: bool, by: str) -> bool:
        if not self.available:
            raise RuntimeError("PG 不可用")
        with self._conn.cursor() as cur:
            cur.execute(
                """UPDATE agent_approval SET status=%s, decided_by=%s, decided_at=now()
                   WHERE id=%s AND status='pending'""",
                ("approved" if approve else "rejected", by, approval_id),
            )
            return cur.rowcount > 0

    def list_pending(self, limit: int = 20) -> list[dict]:
        if not self.available:
            return []
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT id, created_at, tool, action, perm, risk, args, status, requested_by
                   FROM agent_approval WHERE status='pending'
                   ORDER BY created_at DESC LIMIT %s""",
                (limit,),
            )
            return [dict(r) for r in cur.fetchall()]

    # ---------- 审计回放（一次调用链的完整时序） ----------
    def list_traces(self, *, limit: int = 20, offset: int = 0, q: str = "",
                    status: str = "", since_days: int = 7,
                    include_empty: bool = False) -> list[dict]:
        """按 trace 汇总：有多少次工具调用、多少写、多少验证失败、几条 inflight。

        为什么要汇总而不是让前端自己数：一次 trace 可能有上百条调用，
        列表页只需要「这条链值不值得点进去看」，聚合 SQL 比拉全量再前端 reduce 便宜得多。
        """
        if not self.available:
            return []
        like = f"%{q}%" if q else None
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT t.trace_id, t.started_at, t.ended_at, t.agent_identity, t.status, t.goal,
                          t.session_id, t.incident_id,
                          count(c.id)                                        AS calls,
                          count(c.id) FILTER (WHERE c.risk <> 'read')        AS writes,
                          count(c.id) FILTER (WHERE c.verify_status = 'failed') AS verify_failed,
                          count(c.id) FILTER (WHERE c.exec_state = 'inflight') AS inflight
                   FROM agent_trace t
                   LEFT JOIN agent_tool_call c ON c.trace_id = t.trace_id
                   WHERE t.started_at > now() - make_interval(days => %s)
                     -- 空 trace（只有 CLI 探针会产生）默认不显示：它们没有工具调用也没有模型调用，
                     -- 混在列表里会把「真正发生过什么」冲淡
                     AND (%s OR EXISTS (SELECT 1 FROM agent_tool_call c2 WHERE c2.trace_id = t.trace_id)
                             OR EXISTS (SELECT 1 FROM agent_llm_call l2 WHERE l2.trace_id = t.trace_id))
                     AND (%s = '' OR t.status = %s)
                     AND (%s IS NULL OR t.agent_identity ILIKE %s OR coalesce(t.goal,'') ILIKE %s
                          OR t.trace_id ILIKE %s)
                   GROUP BY t.trace_id, t.started_at, t.ended_at, t.agent_identity,
                            t.status, t.goal, t.session_id, t.incident_id
                   ORDER BY t.started_at DESC NULLS LAST
                   LIMIT %s OFFSET %s""",
                (int(since_days), bool(include_empty), status, status, like, like, like, like,
                 int(limit), int(offset)),
            )
            return [dict(r) for r in cur.fetchall()]

    def trace_detail(self, trace_id: str) -> dict | None:
        """一次 trace 的完整时序：trace 本体 + 工具调用 + 审批 + 模型调用。

        故意分成四次查询而不是一个大 JOIN：agent_llm_call 与 agent_tool_call 之间没有
        直接关系，硬 JOIN 会笛卡尔积放大，导致「一次对话显示成几十条重复步骤」。
        """
        if not self.available:
            return None
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""SELECT trace_id, session_id, incident_id, actor_open_id, agent_identity,
                                  goal, plan, model, prompt_version, status, started_at, ended_at
                           FROM agent_trace WHERE trace_id = %s""", (trace_id,))
            trace = cur.fetchone()
            if not trace:
                return None
            cur.execute("""SELECT id, created_at, step_no, tool, perm, risk, args, dry_run,
                                  approved_by, result, error, duration_ms, verify_status,
                                  exec_state, approval_id, rollback_of, finished_at
                           FROM agent_tool_call WHERE trace_id = %s ORDER BY step_no, id""", (trace_id,))
            calls = [dict(r) for r in cur.fetchall()]
            cur.execute("""SELECT id, created_at, model, prompt_tokens, completion_tokens, cost,
                                  latency_ms, status, error
                           FROM agent_llm_call WHERE trace_id = %s ORDER BY id""", (trace_id,))
            llms = [dict(r) for r in cur.fetchall()]
            approval_ids = [c["approval_id"] for c in calls if c.get("approval_id")]
            approvals: list[dict] = []
            if approval_ids:
                cur.execute("""SELECT id, created_at, tool, action, perm, risk, args, status,
                                      requested_by, decided_by, decided_at, executed_at,
                                      result, error, rolled_back_at
                               FROM agent_approval WHERE id = ANY(%s) ORDER BY id""", (approval_ids,))
                approvals = [dict(r) for r in cur.fetchall()]
        return {"trace": dict(trace), "calls": calls, "llm_calls": llms, "approvals": approvals}
