"""探明每个资源「列表返回长什么样」，供验证规则使用。

为什么需要：生成 create 的验证规则时，要断言「列表里出现了这个新对象」，
但不同服务的列表字段名不一样（data.records / data / data.list），
对象里的字段名也不一样（请求叫 name，响应可能叫 role_name）。
靠猜会写出「验证失败但其实是成功」的规则 —— 比没有验证更糟。

所以先用**真实数据**探一遍：拿到列表位置和第一条记录的字段名，落成 JSON，
生成规则时只在字段确实存在时才写精确断言。

用法：python tools/introspect_lists.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp_server.zebra_mcp.gateway_client import GatewayClient

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tools" / "list_shapes.json"


def dig(obj, path):
    cur = obj
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def find_items(body):
    """在响应体里找第一个「看起来像列表」的位置。"""
    if not isinstance(body, dict):
        return None, None
    for path in ("data.records", "data.list", "data.rows", "data", "records", "list"):
        items = dig(body, path)
        if isinstance(items, list) and items and isinstance(items[0], dict):
            return path, sorted(items[0].keys())
    return None, None


def main() -> int:
    import os
    import urllib.request

    gateway = os.environ.get("ZEBRA_GATEWAY", "http://127.0.0.1:4121")

    # 口令不写死：默认 admin 在 2026-11-18 已被改掉，写死会让这里静默探不到任何结构
    # （表现是 list_shapes 全是空 keys，然后生成的规则全是 weak）。
    secrets = ROOT / "deploy" / "local" / "secrets.env"
    if secrets.exists():
        for line in secrets.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    user = os.environ.get("ADMIN_USER", "admin")
    pwd = os.environ.get("ADMIN_PASS")
    if not pwd:
        print("缺少 ADMIN_PASS（deploy/local/secrets.env），无法探测真实结构")
        return 2

    tk = json.loads(urllib.request.urlopen(urllib.request.Request(
        f"{gateway}/rbac/login/access-token",
        data=json.dumps({"username": user, "password": pwd}).encode(),
        headers={"Content-Type": "application/json"}, ), timeout=20).read())["data"]["token"]

    catalog = yaml.safe_load((ROOT / "tools" / "catalog.yaml").read_text(encoding="utf-8"))
    client = GatewayClient(gateway, token=tk)
    shapes: dict[str, dict] = {}
    for tool in catalog["tools"]:
        for a in tool["actions"]:
            if a["risk"] != "read" or a["params"]:
                continue
            res = client.call("GET", a.get("gw_path") or a["path"], params={},
                              query={"page": 1}, body=None)
            path, keys = find_items(res.get("body") or {})
            shapes[f'{tool["name"]}.{a["id"]}'] = {
                "status": res.get("http_status"),
                "list_path": path,
                "keys": keys or [],
            }

    # 再用列表里第一条记录的 id 探一次「单条详情」，拿到详情字段名
    for tool in catalog["tools"]:
        lists = [a for a in tool["actions"] if a["risk"] == "read" and not a["params"]]
        for a in tool["actions"]:
            if a["risk"] != "read" or not a["params"]:
                continue
            sample = {}
            for la in lists:
                shape = shapes.get(f'{tool["name"]}.{la["id"]}')
                if shape and shape["keys"]:
                    r = client.call("GET", la.get("gw_path") or la["path"], params={},
                                    query={"page": 1}, body=None)
                    _, keys = find_items(r.get("body") or {})
                    body = r.get("body") or {}
                    items = dig(body, shape["list_path"]) or []
                    if items:
                        sample = items[0]
                    break
            if not sample:
                continue
            id_field = next((k for k in sample if k == a["params"][-1] or k.endswith("_id") or k == "id"), None)
            if not id_field:
                continue
            gw = (a.get("gw_path") or a["path"]).replace("{" + a["params"][-1] + "}", str(sample[id_field]))
            res = client.call("GET", gw, params={a["params"][-1]: sample[id_field]}, query={}, body=None)
            data = (res.get("body") or {}).get("data")
            if res.get("http_status") == 200 and isinstance(data, dict):
                shapes[f'{tool["name"]}.{a["id"]}'] = {
                    "status": 200, "list_path": "data", "keys": sorted(data.keys())}
    OUT.write_text(json.dumps(shapes, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for v in shapes.values() if v["list_path"])
    print(f"探测 {len(shapes)} 个列表接口，拿到结构 {ok} 个 → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
