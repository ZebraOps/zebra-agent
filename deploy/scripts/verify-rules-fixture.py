#!/usr/bin/env python3
"""跑「需要造数据」的验证规则：造临时对象 → 执行写操作 → 回查 → 清理。

用法：
    python deploy/scripts/verify-rules-fixture.py --password *** [--only rbac] [--dry-run]

- `--dry-run`：只打印计划（造什么、删什么），不发任何写请求
- 退出码：0 全部通过 / 1 有失败或清理残留 / 2 环境问题

创建类规则同样要清理：`create_*` 的写操作本身就是「造」，造完必须删，
否则每跑一次自检，库里就多一批 `zbfx*` 垃圾。
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "mcp_server"))
sys.path.insert(0, HERE)


def first_child_id(client, acts):
    """取一个已有子对象 id（绑定类动作用）。读不到返回 None。

    不依赖具体实体的配方：从第一条记录里找第一个 >0 的 `*id` 字段。
    这样「模板绑仓库」这类跨实体绑定也能用（仓库表的主键叫 id，模板叫 template_id…）。
    """
    # 取「最基本」的列表接口：list_departments / list_users 这类子资源列表会返回空，
    # 按字母序选第一个会选中它们（同一工具里 list_departments 排在 list_repos 前面）
    cands = [a for a in acts if a.startswith("list")]
    list_name = min(cands, key=len) if cands else None
    if not list_name:
        return None
    spec = acts[list_name]
    r = client.call("GET", spec.get("gw_path") or spec["path"], params={}, query={},
                    body=None)
    data = (r.get("body") or {}).get("data")
    recs = data.get("records") if isinstance(data, dict) else data
    if not isinstance(recs, list) or not recs:
        return None
    rec = recs[0] if isinstance(recs[0], dict) else {}
    for k, v in [("id", rec.get("id")), ("ID", rec.get("ID"))] + list(rec.items()):
        if str(k).lower().endswith("id") and isinstance(v, int) and v > 0:
            return v
    return None


def build_ctx(client, registry, recipe) -> dict | None:
    """按配方的 needs 取真实 id；取不到就返回 None（这条规则跳过，不硬造）。"""
    ctx = {}
    for tool_name, field in getattr(recipe, "needs", ()) or ():
        acts = registry.get(tool_name) or {}
        if not acts:
            return None
        cid = first_child_id(client, acts)
        if cid is None:
            return None
        ctx[field] = cid
    return ctx


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:4121")
    ap.add_argument("--password", default=os.environ.get("ZEBRA_PASS", ""))
    ap.add_argument("--only", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sweep", action="store_true",
                    help="跑之前先扫掉历史残留的 zbfx* 对象（上次跑中途被杀会留下）")
    args = ap.parse_args()
    if not args.password and not args.dry_run:
        print("需要 --password 或 ZEBRA_PASS")
        return 2

    import fixtures as fx
    from zebra_mcp.gateway_client import GatewayClient
    from zebra_mcp.registry import load_catalog, load_verify_rules, run_verify

    reg = load_catalog()
    registry = {t["name"]: {a["id"]: a for a in t["actions"]} for t in reg["tools"]}
    rules = load_verify_rules()

    targets = []
    for (tool, action), rule in sorted(rules.items()):
        if args.only and not tool.startswith(args.only):
            continue
        if not (action.startswith("create") or action.startswith("delete")):
            continue
        if (tool, action) in fx.BINDINGS:
            targets.append((tool, action, rule, None))
            continue
        recipe = fx.recipe_for(tool, action)
        if recipe is None:
            continue
        targets.append((tool, action, rule, recipe))

    print(f"可造夹具的规则 {len(targets)} 条\n")
    if args.dry_run:
        for tool, action, _rule, recipe in targets:
            how = "绑定（造父对象→绑已有子对象）" if recipe is None \
                else f"造 {recipe.create_action} → 删 {recipe.delete_action}"
            print(f"  {tool}.{action:22s} {how}")
        return 0

    c = GatewayClient(base=args.base, user="admin", password=args.password)
    c.login()

    if args.sweep:
        swept = 0
        for name, recipe in fx.RECIPES.items():
            if recipe.tool not in registry or recipe.create_action not in registry[recipe.tool]:
                continue
            acts = registry[recipe.tool]
            lst = next((a for a in acts if a.startswith("list")), None)
            if not lst:
                continue
            spec = acts[lst]
            r = c.call("GET", spec.get("gw_path") or spec["path"], params={}, query={}, body=None)
            data = (r.get("body") or {}).get("data")
            recs = data.get("records") if isinstance(data, dict) else data
            for rec in recs or []:
                if not isinstance(rec, dict):
                    continue
                # 网关路由/白名单的值带前导斜杠（/zbfx...），直接 startswith 会漏扫
                label = next((v for k, v in rec.items()
                              if isinstance(v, str)
                              and v.lstrip("/").startswith(fx.PREFIX)), None)
                oid = recipe.extract_id(rec)
                if label and oid:
                    fx.cleanup(c, registry, recipe, oid)
                    swept += 1
        print(f"预清扫：删掉历史残留 {swept} 个")

    ok = fail = 0
    leftovers: list[str] = []
    for tool, action, rule, recipe in targets:
        acts = registry[tool]
        spec = acts[action]
        tag = f"{fx.suffix()}{tool[:5]}"
        oid = None
        cid = None
        params: dict = {}
        body = None
        res = None
        verdict = None
        try:
            if (tool, action) in fx.BINDINGS:
                parent_name, child_tool, body_field, _cid_field = fx.BINDINGS[(tool, action)]
                parent_recipe = fx.RECIPES[parent_name]
                pctx = build_ctx(c, registry, parent_recipe)
                if pctx is None:
                    print(f"⏭ {tool}.{action:22s} 取不到依赖对象的 id，跳过")
                    continue
                r, oid = fx.create(c, registry, parent_recipe, tag, pctx)
                if oid is None:
                    print(f"❌ {tool}.{action:22s} 造父对象失败 HTTP {r.get('http_status')} "
                          f"{str(r.get('body'))[:90]}")
                    fail += 1
                    continue
                cid = first_child_id(c, registry[child_tool])
                if cid is None:
                    print(f"⏭ {tool}.{action:22s} 取不到子对象 id，跳过")
                    continue
                ps = spec.get("params") or []
                params = {ps[0]: oid}
                if len(ps) > 1:
                    # 子对象也在路径里（POST /jobs/{job_id}/users/{user_id}），不需要 body
                    params[ps[1]] = cid
                    body = None
                else:
                    # 这几个接口收的是裸数组（[3]），不是 {"xxx_ids": [3]}：
                    # FastAPI 的 `ids: List[int] = Body(...)` 只接 list
                    body = [cid]
                # delete_* 绑定动作要先绑上，否则删的是空集合（永真断言）
                if action.startswith("delete"):
                    bind = next(a for a in acts
                                if (tool, a) in fx.BINDINGS
                                and fx.BINDINGS[(tool, a)][2] == body_field)
                    c.call(acts[bind]["method"], acts[bind].get("gw_path") or acts[bind]["path"],
                           params=params, query={}, body=body)
                res = c.call(spec["method"], spec.get("gw_path") or spec["path"],
                             params=params, query={}, body=body)
                recipe = parent_recipe
            elif action.startswith("delete"):
                dctx = build_ctx(c, registry, recipe)
                if dctx is None:
                    print(f"⏭ {tool}.{action:22s} 取不到依赖对象的 id，跳过")
                    continue
                r, oid = fx.create(c, registry, recipe, tag, dctx)
                if oid is None:
                    print(f"❌ {tool}.{action:22s} 造夹具失败 HTTP {r.get('http_status')} "
                          f"{str(r.get('body'))[:90]}")
                    fail += 1
                    continue
                params = {p: oid for p in spec.get("params", [])}
                if not params:
                    params = {recipe.delete_param: oid}
                res = c.call(spec["method"], spec.get("gw_path") or spec["path"],
                             params=params, query={}, body=None)
                body = {}
            else:
                cctx = build_ctx(c, registry, recipe)
                if cctx is None:
                    print(f"⏭ {tool}.{action:22s} 取不到依赖对象的 id，跳过")
                    continue
                body = recipe.body(tag, cctx)
                res = c.call(spec["method"], spec.get("gw_path") or spec["path"],
                             params={}, query={}, body=body)
                oid = recipe.extract_id((res.get("body") or {}).get("data"))

            verdict = run_verify(rule, registry, c, params,
                                 request_body=body or {}, result_body=(res or {}).get("body"))
        except Exception as e:                                    # noqa: BLE001
            print(f"❌ {tool}.{action:22s} 异常 {type(e).__name__}: {e}")
            fail += 1
        finally:
            if recipe is not None and oid is not None:
                ok_clean = fx.cleanup(c, registry, recipe, oid)
                if not ok_clean and (tool, action) in fx.BINDINGS:
                    # 角色绑了用户/菜单都删不掉：先反向解绑，再删
                    body_field = fx.BINDINGS[(tool, action)][2]
                    sibling = next((a for a in acts if a.startswith("delete")
                                    and (tool, a) in fx.BINDINGS
                                    and fx.BINDINGS[(tool, a)][2] == body_field), None)
                    if sibling and (body is not None or cid is not None):
                        sib = acts[sibling]
                        ps = sib.get("params") or []
                        sp = {}
                        for i, name in enumerate(ps):
                            sp[name] = oid if i == 0 else (cid if cid is not None else oid)
                        if len(ps) == 1 and cid is not None and ps[0] != (spec.get("params") or [None])[0]:
                            sp[ps[0]] = cid
                        c.call(sib["method"], sib.get("gw_path") or sib["path"],
                               params=sp, query={}, body=[cid] if body is not None and cid else None)
                        ok_clean = fx.cleanup(c, registry, recipe, oid)
                if not ok_clean:
                    leftovers.append(f"{tool}.{action} id={oid}")

        if verdict is None:
            continue
        status = verdict.get("status")
        detail = str(verdict.get("detail"))[:100]
        if status == "verified":
            ok += 1
            print(f"✅ {tool}.{action:22s} verified  {detail}")
        else:
            fail += 1
            print(f"❌ {tool}.{action:22s} {status}  {detail}")

    print(f"\n通过 {ok} / 失败 {fail}（共 {len(targets)} 条）")
    if leftovers:
        print(f"⚠️ 清理残留 {len(leftovers)} 个，需人工删：{leftovers}")
        return 1
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
