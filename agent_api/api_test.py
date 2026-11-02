"""zebra-agent-api 的自测：走一遍页面会调到的每个接口，含错误分支。

用法：
    F:/code/.venv-mcp/Scripts/python.exe agent_api/api_test.py
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:4125"
GW = "http://127.0.0.1:4121"


def login() -> str:
    req = urllib.request.Request(f"{GW}/rbac/login/access-token",
                                 data=json.dumps({"username": "admin", "password": "admin"}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)["data"]["token"]


TOKEN = ""


def call(method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    tk = token if token is not None else TOKEN
    if tk:
        headers["Authorization"] = f"Bearer {tk}"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


def main() -> int:
    global TOKEN
    ok = True

    st, body = call("GET", "/api/stats", token="")
    print(f"⓪ 无 token → {st} {body.get('detail')}")
    ok = bool(ok) and st == 401

    st, body = call("GET", "/api/stats", token="fake.token.here")
    print(f"⓪ 伪造 token → {st} {body.get('detail')}")
    ok = bool(ok) and st == 401

    TOKEN = login()
    print(f"⓪ 登录成功，token 长度 {len(TOKEN)}")

    st, body = call("GET", "/health")
    print(f"① /health → {st} {body}")
    ok = bool(ok) and bool(st == 200 and body.get("pg") is True)

    st, body = call("POST", "/api/incidents",
                    {"title": "API 层联通测试（自测）", "symptom": "REST 创建", "severity": "low", "actor": "api_test"})
    iid = body.get("id")
    print(f"② 创建 incident → {st} id={iid}")
    ok = bool(ok) and bool(st == 200 and iid)

    st, body = call("POST", f"/api/incidents/{iid}/advance", {"to_state": "acting", "actor": "api_test"})
    print(f"③ 非法迁移 observe→acting → {st} {body.get('detail')}")
    ok = bool(ok) and bool(st == 400)

    st, body = call("POST", f"/api/incidents/{iid}/advance", {"to_state": "hypothesize", "actor": "api_test"})
    print(f"④ 缺字段进 hypothesize → {st} {body.get('detail')}")
    ok = bool(ok) and bool(st == 400)

    st, body = call("POST", f"/api/incidents/{iid}/advance",
                    {"to_state": "hypothesize", "actor": "api_test", "hypothesis": "只为验证接口", "note": "自测"})
    print(f"⑤ 正常推进 → {st} state={body.get('incident', {}).get('state')}")
    ok = bool(ok) and bool(st == 200)

    st, body = call("GET", "/api/meta")
    print(f"⑥ /api/meta → {st} states={len(body.get('states', []))} 迁移规则组={len(body.get('transitions', {}))}")
    ok = bool(ok) and bool(st == 200)

    st, body = call("GET", "/api/incidents?state=open")
    print(f"⑦ 列表 open → {st} 条数={len(body.get('items', []))}")
    ok = bool(ok) and bool(st == 200)

    st, body = call("GET", f"/api/incidents/{iid}")
    print(f"⑧ 详情 → {st} timeline={len(body.get('timeline', []))} calls={len(body.get('tool_calls', []))}")
    ok = bool(ok) and bool(st == 200 and len(body.get("timeline", [])) >= 2)

    st, body = call("GET", "/api/approvals?status=all&limit=3")
    print(f"⑨ 审批列表 → {st} 条数={len(body.get('items', []))}")

    st, body = call("POST", "/api/approvals/99999/decide", {"approve": True, "by": "api_test"})
    print(f"⑩ 批准不存在的审批 → {st} {body.get('detail')}")
    ok = bool(ok) and bool(st == 404)

    st, body = call("GET", "/api/tool-calls?limit=3")
    print(f"⑪ 审计流 → {st} 条数={len(body.get('items', []))}")
    ok = bool(ok) and bool(st == 200)

    st, body = call("GET", "/api/stats")
    print(f"⑫ KPI → {st} {body}")
    ok = bool(ok) and bool(st == 200 and "pending_approvals" in body)

    print("\n== 全部通过 ==" if ok else "\n== 有失败项 ==")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
