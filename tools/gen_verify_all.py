"""给 catalog 里**每一个写操作**生成验证规则（tools/verify_rules.generated.yaml）。

与旧的 gen_verify_rules.py 的区别：
  旧版只生成「update → get_one 200」，故意跳过 create/delete，所以大量写操作还是 unverified。
  这一版按**路径形状**推导全部写操作，并对每条规则标注强度：

    strong —— 断言了具体值 / 404 / 列表里出现，能真正证明生效
    weak   —— 只断言 200 或非空（接口通了，但没证明结果对）
    unverifiable —— 明确没法验证（如容器 exec、建立连接），附原因，不假装验证过

形状推导规则：
    POST   <collection>        → 回查 list，确认列表里出现该名字
    PUT    <item>              → 回查 get_one，确认字段等于刚写入的值
    DELETE <item>              → 回查 get_one，期望 404
    POST   <item>/<sub>        → 回查子列表，确认非空
    DELETE <item>/<sub>        → 回查子列表，确认该 id 不在了
    disable/enable             → 回查 enabled 字段
    sync/reload                → 回查列表仍可用

用法：
    python tools/gen_verify_all.py            # 生成
    python tools/gen_verify_all.py --check    # 只校验覆盖率，不写文件（CI 用）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "tools" / "catalog.yaml"
HINTS = ROOT / "tools" / "schema_hints.yaml"
OUT = ROOT / "tools" / "verify_rules.generated.yaml"
SHAPES = ROOT / "tools" / "list_shapes.json"

IDENTITY_FIELDS = [
    "job_name", "job_code", "role_name", "menu_name", "org_name", "org_code",
    "component_name", "func_name", "group_name", "position_name", "post_name",
    "name", "c_name", "e_name", "username", "code", "prefix", "path",
    "vendor_name", "language_name", "repo_number", "title", "description",
]

UNVERIFIABLE = {
    ("cicd_servers", "exec"): "在容器里执行命令，效果只在命令输出里，接口没有可回查的状态",
    ("cicd_k8s", "connect"): "建立连接是瞬时动作，集群状态没有字段可断言",
    ("cicd_linux_machines", "connect"): "建立连接是瞬时动作，机器状态没有字段可断言",
    ("rbac_users", "create_password"): "改密码是只写不读的接口：没有任何读接口能证明新口令生效，"
                                       "唯一证据是拿新口令重新登录（会污染登录态），不适合自动验证",
    ("cicd_k8s_pods", "exec"): "在 Pod 里执行命令，效果只在命令输出里，接口没有可回查的状态",
    ("cicd_k8s_cluster", "connect"): "建立连接是瞬时动作，集群状态没有字段可断言",
    ("rbac_user_organizations", "update"): "接口只给 user_org_id，读接口要 user_id；请求体里也没有 user_id，"
                                           "无法定位回该用户的组织列表（补一个 user_id 字段即可验证）",
    ("rbac_user_organizations", "delete"): "同上：只有 user_org_id，没有 user_id，回查不到该用户的组织列表",
}


def norm(path: str) -> str:
    return "/" + "/".join("{P}" if p.startswith("{") else p for p in path.strip("/").split("/"))


def load():
    cat = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    hints = (yaml.safe_load(HINTS.read_text(encoding="utf-8")) or {}).get("hints") or {}
    shapes = json.loads(SHAPES.read_text(encoding="utf-8")) if SHAPES.exists() else {}
    return cat["tools"], hints, shapes


def identity_field(hint: dict | None) -> str | None:
    fields = (hint or {}).get("body_fields") or []
    for cand in IDENTITY_FIELDS:
        if cand in fields:
            return cand
    return fields[0] if fields else None


def build() -> tuple[list[dict], list[dict]]:
    tools, hints, shapes = load()
    rules: list[dict] = []
    skipped: list[dict] = []

    for tool in tools:
        name = tool["name"]
        reads = [a for a in tool["actions"] if a["risk"] == "read"]
        by_shape = {norm(a.get("gw_path") or a["path"]): a for a in reads}

        def parent_read(shape: str):
            """写路径的父级列表读动作：PUT /hpas/{name} 的父级是 GET /hpas。

            没有单条查询接口的资源（k8s HPA 这类）只能靠列表回查，
            之前这里返回空 → 规则落到「不可验证」，其实列表是能查到的。
            """
            cands = [(sp, a) for sp, a in by_shape.items() if shape.startswith(sp + "/")]
            if not cands:
                return None
            return max(cands, key=lambda x: len(x[0]))[1]
        lists = [a for a in reads if not a["params"]]
        first_list = lists[0]["id"] if lists else None

        for a in tool["actions"]:
            if a["risk"] == "read":
                continue
            key = (name, a["id"])
            gw = a.get("gw_path") or a["path"]
            shape = norm(gw)
            hint = hints.get(f"{name}.{a['id']}")
            params = a["params"] or []
            parts = shape.strip("/").split("/")
            is_sub = len(parts) >= 2 and parts[-2] == "{P}"

            if key in UNVERIFIABLE:
                skipped.append({"tool": name, "action": a["id"], "reason": UNVERIFIABLE[key]})
                continue

            # ---------- DELETE ----------
            if a["method"] == "DELETE" and params:
                target = by_shape.get(shape)
                if target and not is_sub:
                    rules.append({"tool": name, "action": a["id"], "strength": "strong",
                                  "then": {"tool": name, "action": target["id"], "params_from": "path"},
                                  "expect": {"http_status": 404},
                                  "note": "删除后回查，期望 404"})
                elif target and is_sub:
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": target["id"], "params_from": "path"},
                                  "expect": {"http_status": 200, "must_be_non_empty": False},
                                  "note": "删除绑定：子列表仍可读（未做精确断言）"})
                else:
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": first_list or ""},
                                  "expect": {"http_status": 200},
                                  "note": "没有对应查询接口，只确认列表仍可用"})
                continue

            # ---------- PUT 更新 ----------
            if a["method"] == "PUT" and params:
                target = by_shape.get(shape)
                field = identity_field(hint)
                detail_keys = ((shapes.get(f'{name}.{target["id"]}') or {}).get("keys") or []) if target else []
                if target and field and not is_sub and field in detail_keys:
                    rules.append({"tool": name, "action": a["id"], "strength": "strong",
                                  "then": {"tool": name, "action": target["id"], "params_from": "path"},
                                  "expect": {"http_status": 200, "json_path": f"data.{field}",
                                             "equals_from_body": field},
                                  "note": f"回查 data.{field} 是否等于写入值"})
                elif target:
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": target["id"], "params_from": "path"},
                                  "expect": {"http_status": 200, "json_path": "data",
                                             "must_be_non_empty": True},
                                  "note": "对象仍可读（未做字段级断言）"})
                elif parent_read(shape) or first_list:
                    tgt = parent_read(shape) or {"id": first_list}
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": tgt["id"], "params_from": "path"},
                                  "expect": {"http_status": 200},
                                  "note": "没有单条查询接口，回查父级列表仍可用"})
                else:
                    # 一个可回查的读动作都没有：如实标成不可验证。
                    # 之前这里会产出 then.action="" 的规则——运行时永远匹配不上，
                    # 等于「看起来有规则、实际什么都没验」，比没有规则更糟。
                    skipped.append({"tool": name, "action": a["id"],
                                    "reason": "该资源没有任何可回查的读接口"})
                continue

            # ---------- POST ----------
            if a["id"] in ("disable", "enable"):
                target = by_shape.get(shape.rsplit("/", 1)[0])
                rules.append({"tool": name, "action": a["id"], "strength": "strong",
                              "then": {"tool": name, "action": (target or {}).get("id", first_list or ""),
                                       "params_from": "path"},
                              "expect": {"http_status": 200, "json_path": "data.enabled",
                                         "equals": a["id"] == "enable"},
                              "note": "回查 enabled 字段"})
                continue

            if a["id"] in ("sync", "reload"):
                rules.append({"tool": name, "action": a["id"], "strength": "weak",
                              "then": {"tool": name, "action": first_list or ""},
                              "expect": {"http_status": 200},
                              "note": "同步/重载后列表接口仍正常"})
                continue

            if is_sub:
                target = by_shape.get(shape)
                if target:
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": target["id"], "params_from": "path"},
                                  "expect": {"http_status": 200, "must_be_non_empty": True},
                                  "note": "绑定类：子列表非空"})
                else:
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": first_list or ""},
                                  "expect": {"http_status": 200},
                                  "note": "没有子列表可回查"})
                continue

            # 创建：优先「列表里出现这个名字」，否则退化为「响应里有 id」
            target = by_shape.get(shape)
            field = identity_field(hint)
            shape_info = shapes.get(f'{name}.{target["id"]}') if target else None
            confirmed = bool(shape_info and shape_info.get("list_path")
                             and field in (shape_info.get("keys") or []))
            if confirmed:
                rules.append({"tool": name, "action": a["id"], "strength": "strong",
                              "then": {"tool": name, "action": target["id"]},
                              "expect": {"http_status": 200,
                                         "list_path": shape_info["list_path"],
                                         "list_field": field, "from_body": field},
                              "note": f"回查列表里是否出现 {field}（字段名已用真实数据核对）"})
            else:
                # 列表形状未知时：拿创建返回的 id 直接回查这条对象
                getter = by_shape.get(shape + "/{P}")
                if getter is None:
                    getter = next((x for x in reads if (x.get("gw_path") or x["path"]).count("/") == shape.count("/")
                                   and x["params"] and norm(x.get("gw_path") or x["path"]).startswith(shape)), None)
                if getter is not None:
                    rules.append({"tool": name, "action": a["id"], "strength": "medium",
                                  "then": {"tool": name, "action": getter["id"], "id_from_result": True,
                                           "id_path": "data.id"},
                                  "expect": {"http_status": 200, "json_path": "data.id",
                                             "equals_from_result_id": "data.id"},
                                  "note": "用创建返回的 id 回查该对象，id 必须一致"})
                else:
                    rules.append({"tool": name, "action": a["id"], "strength": "weak",
                                  "then": {"tool": name, "action": first_list or ""},
                                  "expect": {"http_status": 200, "json_path": "data.id",
                                             "must_be_non_empty": True},
                                  "note": "没有可回查的列表/详情，只断言响应里有 id"})

    # 兜底：`then.action` 为空的规则运行时永远匹配不上，等于假装验证过。
    # 与其留一条假覆盖，不如如实标成「不可验证」——判据在 tests/test_verify_coverage.py。
    empty = [r for r in rules if (r.get("then") or {}) and not (r.get("then") or {}).get("action")]
    if empty:
        rules = [r for r in rules if r not in empty]
        skipped = list(skipped) + [{"tool": r["tool"], "action": r["action"],
                                    "reason": "无可用回查读动作（生成器没能确定 then.action）"}
                                   for r in empty]

    return rules, skipped


def main() -> int:
    rules, skipped = build()
    tools, _, _ = load()
    writes = [(t["name"], a["id"]) for t in tools for a in t["actions"] if a["risk"] != "read"]
    covered = {(r["tool"], r["action"]) for r in rules} | {(s["tool"], s["action"]) for s in skipped}
    missing = [w for w in writes if w not in covered]
    from collections import Counter
    cnt = Counter(r["strength"] for r in rules)
    print(f"写操作 {len(writes)} | 规则 {len(rules)}（strong {cnt['strong']} / medium {cnt['medium']}"
          f" / weak {cnt['weak']}） | 不可验证 {len(skipped)} | 未覆盖 {len(missing)}")
    if missing:
        print("未覆盖：", missing)
        return 1
    if "--check" in sys.argv:
        return 0

    OUT.write_text(yaml.safe_dump({"generated": True, "rules": rules, "unverifiable": skipped},
                                  allow_unicode=True, sort_keys=False), encoding="utf-8")
    print("→", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
