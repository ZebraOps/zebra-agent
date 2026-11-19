#!/usr/bin/env python3
"""验证器自身的反向自检：每种断言都必须「能红」。

为什么需要这个：
`test_verify_coverage` 只检查「规则存在、断言看着具体」，检查不出断言**写错了**。
一条永远为真的断言，表现和一条好断言完全一样——都是绿的，直到某天出真事故。
所以每种断言类型都要有一对用例：

    正确输入 → verified（证明它认得出「对」）
    故意错的输入 → failed（证明它认得出「错」）

只做前者不够：如果实现里 `ok = True` 恒成立，只测正向照样全绿。

用法：python deploy/scripts/verify-selfcheck-negative.py
退出码：0 = 全部符合预期 / 1 = 有断言类型恒真或恒假
"""
from __future__ import annotations

import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp_server"))

from zebra_mcp.registry import run_verify  # noqa: E402

TOOL, ACTION = "probe_tool", "probe_read"
REGISTRY = {TOOL: {ACTION: {"method": "GET", "path": "/probe/{id}", "params": ["id"]}}}


class FakeClient:
    """按预设返回固定响应，不碰任何真实服务"""

    def __init__(self, body, status=200):
        self.body = body
        self.status = status

    def call(self, method, path, params=None, query=None, body=None):
        return {"http_status": self.status, "body": self.body}


def rule(expect):
    return {"then": {"tool": TOOL, "action": ACTION, "params_from": "path"}, "expect": expect}


def check(name, expect, resp, request_body=None, params=None, want="verified", status=200):
    got = run_verify(rule(expect), REGISTRY, FakeClient(resp, status), params or {"id": 1},
                     request_body=request_body, result_body=None)
    ok = got.get("status") == want
    mark = "✅" if ok else "❌"
    print(f"{mark} {name:52s} 期望={want:8s} 实际={got.get('status'):9s} {got.get('detail', '')[:60]}")
    return ok


def main() -> int:
    passed = []

    # 1) http_status
    passed.append(check("http_status 正向：回查 200", {"http_status": 200}, {"code": 200}))
    passed.append(check("http_status 反向：回查 500 必须红", {"http_status": 200}, {"code": 200},
                        want="failed", status=500))

    # 1b) body_code —— CICD 的「不存在」是 HTTP 200 + body.code=404，
    #     只看 http_status 的删除类规则在这类服务上永远不可能通过
    passed.append(check("body_code 正向：200+code404 判不存在",
                        {"body_code": 404}, {"code": 404}, status=200))
    passed.append(check("body_code 反向：对象还在（code=200）必须红",
                        {"body_code": 404}, {"code": 200}, want="failed", status=200))

    # 2) json_path + equals
    passed.append(check("json_path+equals 正向", {"json_path": "data.status", "equals": "disabled"},
                        {"data": {"status": "disabled"}}))
    passed.append(check("json_path+equals 反向", {"json_path": "data.status", "equals": "disabled"},
                        {"data": {"status": "enabled"}}, want="failed"))

    # 3) equals_from_body（写入什么就验证什么）
    efb = {"json_path": "data.name", "equals_from_body": "name"}
    passed.append(check("equals_from_body 正向", efb, {"data": {"name": "tmp-a"}},
                        request_body={"name": "tmp-a"}))
    passed.append(check("equals_from_body 反向", efb, {"data": {"name": "别的名字"}},
                        request_body={"name": "tmp-a"}, want="failed"))

    # 4) list_item_equals_from_body（列表里按 name 定位再比字段）
    lie = {"list_item_equals_from_body": {
        "list_path": "data", "match_field": "name", "fields": ["min_replicas", "max_replicas"]}}
    passed.append(check("list_item_equals_from_body 正向", lie,
                        {"data": [{"name": "go-demo", "min_replicas": 2, "max_replicas": 5}]},
                        request_body={"min_replicas": 2, "max_replicas": 5}, params={"name": "go-demo"}))
    passed.append(check("list_item_equals_from_body 反向：字段不符", lie,
                        {"data": [{"name": "go-demo", "min_replicas": 1, "max_replicas": 5}]},
                        request_body={"min_replicas": 2, "max_replicas": 5},
                        params={"name": "go-demo"}, want="failed"))
    passed.append(check("list_item_equals_from_body 反向：定位不到", lie,
                        {"data": [{"name": "other", "min_replicas": 2, "max_replicas": 5}]},
                        request_body={"min_replicas": 2, "max_replicas": 5},
                        params={"name": "go-demo"}, want="failed"))

    # 5) list_contains_any_from_body_list（绑定，body 是裸数组）
    lb = {"list_contains_any_from_body_list": {"list_path": "data", "list_field": "func_id"}}
    passed.append(check("body_list 绑定 正向", lb,
                        {"data": [{"func_id": 1}, {"func_id": 2}]}, request_body=[1, 2]))
    passed.append(check("body_list 绑定 反向：少一个", lb,
                        {"data": [{"func_id": 1}]}, request_body=[1, 2], want="failed"))
    passed.append(check("body_list 绑定 反向：空 body 不能算通过", lb,
                        {"data": [{"func_id": 1}]}, request_body=[], want="failed"))

    # 6) list_not_contains_any_from_body_list（解绑）
    lub = {"list_not_contains_any_from_body_list": {"list_path": "data", "list_field": "func_id"}}
    passed.append(check("body_list 解绑 正向：已消失", lub,
                        {"data": [{"func_id": 3}]}, request_body=[1, 2]))
    passed.append(check("body_list 解绑 反向：还在", lub,
                        {"data": [{"func_id": 1}]}, request_body=[1, 2], want="failed"))

    # 7) list_contains_any_from_body（字段里是 id 列表）
    lc = {"list_contains_any_from_body": {
        "list_path": "data", "body_field": "repo_ids", "list_field": None}}
    passed.append(check("from_body 绑仓库 正向", lc, {"data": [283, 284]}, request_body={"repo_ids": [283]}))
    passed.append(check("from_body 绑仓库 反向", lc, {"data": [999]}, request_body={"repo_ids": [283]},
                        want="failed"))

    # 8) 创建类：list_path + list_field + from_body
    cr = {"list_path": "data", "list_field": "role_name", "from_body": "role_name"}
    passed.append(check("创建类 回查列表 正向", cr, {"data": [{"role_name": "tmp-x"}]},
                        request_body={"role_name": "tmp-x"}))
    passed.append(check("创建类 回查列表 反向", cr, {"data": [{"role_name": "别的"}]},
                        request_body={"role_name": "tmp-x"}, want="failed"))

    # 9) recent_within_seconds（时间新鲜度）
    fresh = {"json_path": "data.restarted_at", "recent_within_seconds": 300}
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    old_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
    passed.append(check("recent_within 正向：刚发生", fresh, {"data": {"restarted_at": now_iso}}))
    passed.append(check("recent_within 反向：一小时前", fresh, {"data": {"restarted_at": old_iso}},
                        want="failed"))

    bad = passed.count(False)
    print()
    if bad:
        print(f"❌ {bad}/{len(passed)} 条自检不符合预期（有断言类型恒真或恒假）")
        return 1
    print(f"✅ {len(passed)} 条反向自检全部符合预期（9 种断言类型都能红）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
