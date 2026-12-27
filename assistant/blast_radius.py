"""权限与 AI 爆炸半径透视矩阵（Blast-Radius Simulator）。

严格对齐四层真实生效链路（与 ZebraRBAC /api/authorization + ZebraGateway + Xiaoma 完全同源）：
  1. UI 菜单与按钮层：角色 × 菜单/组件 ∪ user_grants（含父菜单子树递归展开）
  2. 数据作用域层：X-Allowed-Repos（项目）与 X-Allowed-Collections（知识库集合）
  3. 小马只读动作面：enabled 工具 ∩ agent_binding 白名单 ∩ 网关 RBAC method+uri 匹配
  4. 小马写模式爆炸半径：write / destructive 动作的可发起审批集合、Verify 强度与精确阻断原因
"""
from __future__ import annotations

import os
from typing import Any

import psycopg2
from fastapi import HTTPException

from assistant import capability, platform_config
from assistant.api import _uri_matches


def _pg(dbname: str):
    host = os.environ.get("PG_SERVER") or os.environ.get("PG_HOST") or "127.0.0.1"
    port = os.environ.get("PG_PORT") or ""
    if ":" in host:
        host, _, emb = host.rpartition(":")
        port = port or emb
    port_num = int(port) if port.isdigit() else 15432
    return psycopg2.connect(
        host=host,
        port=port_num,
        dbname=dbname,
        user=os.environ.get("PG_USER", "zebra"),
        password=os.environ.get("PG_PASSWORD", "local-dev-only-2026"),
        connect_timeout=3,
    )


def _rbac_allows(is_admin: bool, fns: list[tuple[str, str]], method: str, path: str) -> bool:
    if is_admin:
        return True
    want_m = (method or "GET").strip().upper()
    for fm, furi in fns:
        m = (fm or "*").strip().upper()
        if m in ("*", "", want_m) and _uri_matches(furi, path):
            return True
    return False


def simulate_blast_radius(subject_kind: str, subject_val: str) -> dict[str, Any]:
    """计算指定 user（user_id 或 username）或 role（role_id 或 role_name）的四层权限与 AI 爆炸半径。"""
    sk = (subject_kind or "user").strip().lower()
    sv = (subject_val or "").strip()
    if sk not in ("user", "role") or not sv:
        raise HTTPException(400, "subject_kind 必须为 user 或 role，且 subject 不能为空")

    role_ids: list[int] = []
    role_names: list[str] = []
    is_admin = False
    subject_title = ""
    subjects_for_binding: list[str] = []
    grants: dict[str, set[int]] = {k: set() for k in ("repo", "function", "menu", "component", "collection")}

    with _pg("zebra_rbac") as rconn, rconn.cursor() as cur:
        if sk == "user":
            if sv.isdigit():
                cur.execute(
                    "SELECT user_id, username, COALESCE(nickname, ''), COALESCE(CAST(superuser AS TEXT), '10') FROM users WHERE user_id = %s",
                    (int(sv),),
                )
            else:
                cur.execute(
                    "SELECT user_id, username, COALESCE(nickname, ''), COALESCE(CAST(superuser AS TEXT), '10') FROM users WHERE username = %s",
                    (sv,),
                )
            urow = cur.fetchone()
            if not urow:
                raise HTTPException(404, f"用户 {sv} 不存在")
            uid, uname, nick, su = int(urow[0]), str(urow[1]), str(urow[2]), str(urow[3]).strip()
            subject_title = f"{nick or uname} ({uname} · #{uid})"
            cur.execute(
                """SELECT r.role_id, r.role_name
                   FROM user_roles ur JOIN roles r ON r.role_id = ur.role_id
                   WHERE ur.user_id = %s ORDER BY r.role_id""",
                (uid,),
            )
            for rid, rname in cur.fetchall():
                role_ids.append(int(rid))
                if rname and rname not in role_names:
                    role_names.append(str(rname))
            # 对齐 ZebraRBAC crud.user.is_superuser：superuser == "0" 代表超级管理员
            is_admin = (su == "0") or any(
                rn in ("超级管理员", "superadmin") for rn in role_names
            )
            subjects_for_binding = [f"user:{uid}"] + [f"role:{rn}" for rn in role_names]

            if not is_admin:
                cur.execute("SELECT target_type, target_id FROM user_grants WHERE user_id = %s", (uid,))
                for ttype, tid in cur.fetchall():
                    if ttype in grants and tid is not None:
                        grants[ttype].add(int(tid))
        else:
            if sv.isdigit():
                cur.execute("SELECT role_id, role_name, COALESCE(role_desc, '') FROM roles WHERE role_id = %s", (int(sv),))
            else:
                cur.execute("SELECT role_id, role_name, COALESCE(role_desc, '') FROM roles WHERE role_name = %s", (sv,))
            rrow = cur.fetchone()
            if not rrow:
                raise HTTPException(404, f"角色 {sv} 不存在")
            rid, rname, rdesc = int(rrow[0]), str(rrow[1]), str(rrow[2])
            role_ids = [rid]
            role_names = [rname]
            is_admin = rname in ("超级管理员", "superadmin")
            subject_title = f"角色：{rname}" + (f"（{rdesc}）" if rdesc else "")
            subjects_for_binding = [f"role:{rname}"]

        # 1. 菜单与按钮组件
        if is_admin:
            cur.execute("SELECT menu_name, COALESCE(path, '') FROM menus WHERE COALESCE(path, '') <> '' ORDER BY order_num, menu_id")
            menus = [{"name": m[0], "path": m[1]} for m in cur.fetchall()]
            cur.execute("SELECT component_name, COALESCE(comp_desc, component_name) FROM components ORDER BY component_id")
            components = [{"key": c[0], "label": c[1]} for c in cur.fetchall() if c[0]]
            cur.execute("SELECT COALESCE(method_type, '*'), COALESCE(uri, '') FROM functions WHERE COALESCE(uri, '') <> ''")
            fns = [(str(f[0]).upper(), str(f[1])) for f in cur.fetchall()]
        else:
            menu_ids: set[int] = set(grants["menu"])
            if role_ids:
                cur.execute("SELECT menu_id FROM role_menus WHERE role_id = ANY(%s)", (role_ids,))
                menu_ids |= {int(r[0]) for r in cur.fetchall()}
            # 授予父目录时连同子树展开（对齐 authorization.py）
            frontier = set(grants["menu"])
            while frontier:
                cur.execute("SELECT menu_id FROM menus WHERE parent_id = ANY(%s)", (list(frontier),))
                nxt = {int(r[0]) for r in cur.fetchall()} - menu_ids
                menu_ids |= nxt
                frontier = nxt
            menus = []
            if menu_ids:
                cur.execute(
                    "SELECT menu_name, COALESCE(path, '') FROM menus WHERE menu_id = ANY(%s) AND COALESCE(path, '') <> '' ORDER BY order_num, menu_id",
                    (list(menu_ids),),
                )
                menus = [{"name": m[0], "path": m[1]} for m in cur.fetchall()]

            comp_ids: set[int] = set(grants["component"])
            if role_ids:
                cur.execute("SELECT component_id FROM role_components WHERE role_id = ANY(%s)", (role_ids,))
                comp_ids |= {int(r[0]) for r in cur.fetchall()}
            components = []
            if comp_ids:
                cur.execute(
                    "SELECT component_name, COALESCE(comp_desc, component_name) FROM components WHERE component_id = ANY(%s) ORDER BY component_id",
                    (list(comp_ids),),
                )
                components = [{"key": c[0], "label": c[1]} for c in cur.fetchall() if c[0]]

            func_ids: set[int] = set(grants["function"])
            if role_ids:
                cur.execute("SELECT func_id FROM role_functions WHERE role_id = ANY(%s)", (role_ids,))
                func_ids |= {int(r[0]) for r in cur.fetchall()}
            fns = []
            if func_ids:
                cur.execute(
                    "SELECT COALESCE(method_type, '*'), COALESCE(uri, '') FROM functions WHERE func_id = ANY(%s) AND COALESCE(uri, '') <> ''",
                    (list(func_ids),),
                )
                fns = [(str(f[0]).upper(), str(f[1])) for f in cur.fetchall()]

        # 2. 数据作用域 ID
        repo_ids: set[int] = set(grants["repo"])
        coll_ids: set[int] = set(grants["collection"])
        if not is_admin and role_ids:
            cur.execute("SELECT repo_id FROM role_repos WHERE role_id = ANY(%s)", (role_ids,))
            repo_ids |= {int(r[0]) for r in cur.fetchall()}
            cur.execute("SELECT collection_id FROM role_collections WHERE role_id = ANY(%s)", (role_ids,))
            coll_ids |= {int(r[0]) for r in cur.fetchall()}

    # 翻译项目名与集合名
    repos_out: list[dict[str, Any]] = []
    try:
        with _pg("zebra_cicd") as cconn, cconn.cursor() as cur:
            if is_admin:
                cur.execute("SELECT id, COALESCE(c_name, e_name), e_name FROM repos ORDER BY id LIMIT 100")
            elif repo_ids:
                cur.execute("SELECT id, COALESCE(c_name, e_name), e_name FROM repos WHERE id = ANY(%s) ORDER BY id", (list(repo_ids),))
            else:
                cur.execute("SELECT id, c_name, e_name FROM repos WHERE 1=0")
            repos_out = [{"id": int(r[0]), "name": f"{r[1]} ({r[2]})" if r[2] and r[2] != r[1] else str(r[1])} for r in cur.fetchall()]
    except Exception:  # noqa: BLE001
        repos_out = [{"id": rid, "name": f"项目 #{rid}"} for rid in sorted(repo_ids)]

    colls_out: list[dict[str, Any]] = []
    try:
        with _pg("zebra_rag") as kconn, kconn.cursor() as cur:
            if is_admin:
                cur.execute("SELECT collection_id, name FROM collections ORDER BY collection_id LIMIT 100")
            elif coll_ids:
                cur.execute("SELECT collection_id, name FROM collections WHERE collection_id = ANY(%s) ORDER BY collection_id", (list(coll_ids),))
            else:
                cur.execute("SELECT collection_id, name FROM collections WHERE 1=0")
            colls_out = [{"id": int(r[0]), "name": str(r[1])} for r in cur.fetchall()]
    except Exception:  # noqa: BLE001
        colls_out = [{"id": cid, "name": f"集合 #{cid}"} for cid in sorted(coll_ids)]

    # 3 & 4. 小马能力绑定 × 工具启停 × 网关 RBAC 逐动作透视
    whitelist = capability.allowed_targets(subjects_for_binding, "tool")
    write_switch_on, write_block_note = platform_config.write_enabled(True)
    all_tools = capability.list_tools()

    read_actions: list[dict[str, Any]] = []
    write_actions: list[dict[str, Any]] = []

    for t in all_tools:
        tname = t["name"]
        tenabled = bool(t.get("enabled", True))
        in_binding = True if whitelist is None else (tname in whitelist)

        for a in t.get("actions") or []:
            aid = a["id"]
            risk = a.get("risk", "read")
            method = a.get("method", "GET")
            path = a.get("path", "")
            rbac_ok = _rbac_allows(is_admin, fns, method, path)

            if not tenabled:
                verdict = "blocked_tool_disabled"
                verdict_zh = "工具已全局停用"
                effective = False
            elif not in_binding:
                verdict = "blocked_binding"
                verdict_zh = "能力白名单未放行（模型不可见）"
                effective = False
            elif not rbac_ok:
                verdict = "blocked_rbac"
                verdict_zh = "缺少 RBAC 功能点（网关 403 拦截）"
                effective = False
            elif risk != "read" and not write_switch_on:
                verdict = "blocked_platform_switch"
                verdict_zh = write_block_note or "平台写操作总开关已关闭"
                effective = False
            else:
                effective = True
                if risk == "read":
                    verdict = "allowed_read"
                    verdict_zh = "小马可直接只读调用"
                else:
                    verdict = "allowed_with_approval"
                    verdict_zh = "可发起 dry-run 与人工审批单"

            entry = {
                "tool": tname,
                "tool_title": t.get("title_zh") or tname,
                "service": t.get("service") or "",
                "action": aid,
                "risk": risk,
                "method": method,
                "path": path,
                "verify": a.get("verify") or ("n/a" if risk == "read" else "none"),
                "effective": effective,
                "verdict": verdict,
                "verdict_zh": verdict_zh,
            }
            if risk == "read":
                read_actions.append(entry)
            else:
                write_actions.append(entry)

    eff_reads = [x for x in read_actions if x["effective"]]
    eff_writes = [x for x in write_actions if x["effective"]]
    eff_destructive = [x for x in eff_writes if x["risk"] == "destructive"]

    return {
        "subject": {
            "kind": sk,
            "value": sv,
            "title": subject_title,
            "is_admin": is_admin,
            "roles": role_names,
            "binding_subjects": subjects_for_binding,
            "binding_mode": "unlimited_default" if whitelist is None else "explicit_whitelist",
            "platform_write_enabled": write_switch_on,
            "has_user_grants": any(bool(v) for v in grants.values()),
        },
        "ui_layer": {
            "menus_all": is_admin,
            "menus": menus,
            "components_all": is_admin,
            "components": components,
            "functions_count": len(fns),
        },
        "data_scope": {
            "repos_all": is_admin,
            "repos": repos_out,
            "collections_all": is_admin,
            "collections": colls_out,
        },
        "ai_read_surface": {
            "total": len(read_actions),
            "effective_count": len(eff_reads),
            "blocked_count": len(read_actions) - len(eff_reads),
            "items": read_actions,
        },
        "ai_write_blast_radius": {
            "total": len(write_actions),
            "effective_count": len(eff_writes),
            "destructive_effective_count": len(eff_destructive),
            "blocked_count": len(write_actions) - len(eff_writes),
            "items": write_actions,
        },
    }
