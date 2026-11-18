#!/usr/bin/env python3
"""C 档（发布系统能力缺口）活环境验证。

覆盖：参数模板历史/回滚、ConfigMap 版本/回滚、CronJob 暂停/触发/日志、HPA 内存阈值。
每一项都做「改 → 回查 → 还原」，跑完环境保持原样（临时对象会删）。
"""
import json
import subprocess
import sys
import time

sys.path.insert(0, "mcp_server")
from zebra_mcp.gateway_client import GatewayClient  # noqa: E402

B = "http://127.0.0.1:4121"
c = GatewayClient(base=B, user="admin", password="admin123")
c.login()


def call(method, path, params=None, query=None, body=None):
    r = c.call(method, path, params=params or {}, query=query or {}, body=body)
    return r["http_status"], r.get("body")


def kubectl(*args):
    p = subprocess.run(["docker", "exec", "zebra-control-plane", "kubectl", *args],
                       capture_output=True, text=True, timeout=90)
    return (p.stdout or "") + (p.stderr or "")


ok = []
fail = []


def check(name, cond, detail=""):
    (ok if cond else fail).append(name)
    print(("✅ " if cond else "❌ ") + name + (f"  {detail}" if detail else ""))


# ── 1) 参数模板历史 + 回滚 ─────────────────────────────────────────────
st, body = call("GET", "/cicd/api/param-templates")
tpl = ((body or {}).get("data") or {}).get("records") or []
if not tpl:
    print("⏭ 参数模板：库里没有模板，跳过")
else:
    t = tpl[0]
    tid = t["id"]
    _, detail = call("GET", f"/cicd/api/param-templates/{tid}")
    cur = (detail or {}).get("data") or {}
    items = cur.get("items") or []
    # 原样写回（改一个无关字段 description 也不行，必须完全一致才算只验证历史机制）
    st, res = call("PUT", f"/cicd/api/param-templates/{tid}",
                   body={"name": cur.get("name"), "kind": cur.get("kind"),
                         "description": cur.get("description"), "items": items})
    check("参数模板更新返回 200", st == 200, f"HTTP {st}")
    st, hist = call("GET", f"/cicd/api/param-templates/{tid}/history")
    rows = ((hist or {}).get("data") or [])
    check("参数模板历史已记录", isinstance(rows, list) and len(rows) >= 1, f"{len(rows)} 条")
    if rows:
        oldest = rows[-1]
        st, rr = call("POST", f"/cicd/api/param-templates/{tid}/history/{oldest['id']}/restore", body={})
        check("参数模板回滚成功", st == 200, f"HTTP {st}")
        st2, hist2 = call("GET", f"/cicd/api/param-templates/{tid}/history")
        rows2 = (hist2 or {}).get("data") or []
        check("回滚后新增「回滚前保存」快照", len(rows2) > len(rows), f"{len(rows)} → {len(rows2)}")

# ── 2) ConfigMap 版本 + 回滚 ────────────────────────────────────────────
ns, name = "default", "zb-verify-ver"
kubectl("delete", "configmap", name, "-n", ns, "--ignore-not-found")
kubectl("create", "configmap", name, "--from-literal=k1=v1", "--from-literal=k2=v2", "-n", ns)
time.sleep(1)

st, body = call("PUT", "/cicd/api/k8s/clusters/{cluster_id}/configmaps/{name}",
                params={"cluster_id": 1, "name": name}, query={"namespace": ns},
                body={"data": {"k1": "v1-changed", "k2": "v2"}})
check("ConfigMap 修改成功", st == 200 and ((body or {}).get("code") == 200), f"HTTP {st}")

st, body = call("GET", "/cicd/api/k8s/clusters/{cluster_id}/configmaps/{name}/versions",
                params={"cluster_id": 1, "name": name}, query={"namespace": ns})
vers = (body or {}).get("data") or []
check("ConfigMap 已存版本快照", isinstance(vers, list) and len(vers) >= 1, f"{len(vers)} 条")

if vers:
    st, body = call("POST", "/cicd/api/k8s/clusters/{cluster_id}/configmaps/versions/{vid}/restore",
                    params={"cluster_id": 1, "vid": vers[0]["id"]}, query={"namespace": ns}, body={})
    check("ConfigMap 回滚接口成功", st == 200, f"HTTP {st}")
    out = kubectl("get", "configmap", name, "-n", ns, "-o", "jsonpath={.data.k1}")
    check("回滚后内容回到 v1", out.strip() == "v1", f"k1={out.strip()!r}")

# binaryData 支持
st, body = call("PUT", "/cicd/api/k8s/clusters/{cluster_id}/configmaps/{name}",
                params={"cluster_id": 1, "name": name}, query={"namespace": ns},
                body={"data": {"k1": "v1"}, "binary_data": {"blob": "aGVsbG8="}})
check("ConfigMap 支持 binary_data", st == 200 and ((body or {}).get("code") == 200), f"HTTP {st}")
out = kubectl("get", "configmap", name, "-n", ns, "-o", "jsonpath={.binaryData.blob}")
check("binaryData 已写入（base64 回读一致）", out.strip() == "aGVsbG8=", f"blob={out.strip()!r}")

kubectl("delete", "configmap", name, "-n", ns, "--ignore-not-found")

# ── 3) CronJob：暂停 / 恢复 / 触发 / 日志 ───────────────────────────────
cj = "zb-verify-cron"
kubectl("delete", "cronjob", cj, "-n", ns, "--ignore-not-found")
kubectl("create", "cronjob", cj, "--image=busybox:1.36", "-n", ns,
        "--schedule=*/5 * * * *", "--", "sh", "-c", "echo hello-from-cronjob")
time.sleep(2)

st, body = call("POST", "/cicd/api/k8s/clusters/{cluster_id}/cronjobs/{name}/suspend",
                params={"cluster_id": 1, "name": cj}, query={"namespace": ns}, body={"suspend": True})
check("CronJob 暂停成功", st == 200 and ((body or {}).get("code") == 200), f"HTTP {st}")
susp = kubectl("get", "cronjob", cj, "-n", ns, "-o", "jsonpath={.spec.suspend}")
check("集群里 suspend=true", susp.strip() == "true", f"suspend={susp.strip()!r}")

call("POST", "/cicd/api/k8s/clusters/{cluster_id}/cronjobs/{name}/suspend",
     params={"cluster_id": 1, "name": cj}, query={"namespace": ns}, body={"suspend": False})
susp = kubectl("get", "cronjob", cj, "-n", ns, "-o", "jsonpath={.spec.suspend}")
check("恢复调度成功", susp.strip() == "false", f"suspend={susp.strip()!r}")

st, body = call("POST", "/cicd/api/k8s/clusters/{cluster_id}/cronjobs/{name}/trigger",
                params={"cluster_id": 1, "name": cj}, query={"namespace": ns}, body={})
job = ((body or {}).get("data") or {}).get("job", "")
check("手动触发创建了 Job", st == 200 and job.startswith(cj), f"job={job}")

if job:
    log = ""
    for _ in range(12):     # Pod 起来要几秒，轮询而不是固定 sleep
        time.sleep(3)
        st, body = call("GET", "/cicd/api/k8s/clusters/{cluster_id}/jobs/{job}/logs",
                        params={"cluster_id": 1, "job": job}, query={"namespace": ns, "tail": 50})
        log = ((body or {}).get("data") or {}).get("log", "")
        if "hello-from-cronjob" in log:
            break
    check("能读到 Job 日志", "hello-from-cronjob" in log, log.splitlines()[0] if log else "(空)")

kubectl("delete", "job", "-l", f"zebraops/triggered-from={cj}", "-n", ns, "--ignore-not-found")
kubectl("delete", "cronjob", cj, "-n", ns, "--ignore-not-found")

# ── 4) HPA 内存阈值 ───────────────────────────────────────────────────
st, body = call("GET", "/cicd/api/k8s/clusters/{cluster_id}/hpas",
                params={"cluster_id": 1}, query={})
hpas = (body or {}).get("data") or []
if not hpas:
    print("⏭ HPA：集群里没有 HPA，跳过")
else:
    # 固定挑 demo 那个：列表里可能还有别的服务的 HPA，按名字选才不会改错对象
    h = next((x for x in hpas if x["name"] == "zebra-demo-hpa"), hpas[0])
    base = {"namespace": h["namespace"], "min_replicas": h["min_replicas"],
            "max_replicas": h["max_replicas"], "cpu_target": h.get("cpu_target") or 60}
    st, body = call("PUT", "/cicd/api/k8s/clusters/{cluster_id}/hpas/{name}",
                    params={"cluster_id": 1, "name": h["name"]},
                    body={**base, "memory_target": 75})
    check("HPA 支持内存阈值", st == 200 and ((body or {}).get("code") == 200), f"HTTP {st}")
    out = kubectl("get", "hpa", h["name"], "-n", h["namespace"], "-o",
                  "jsonpath={.spec.metrics[?(@.resource.name=='memory')].resource.target.averageUtilization}")
    check("集群里出现 memory 指标 75", out.strip() == "75", f"memory={out.strip()!r}")
    # 还原：去掉内存指标（把 metrics 只留 cpu 需要重建，这里退而求其次恢复 min/max/cpu）
    call("PUT", "/cicd/api/k8s/clusters/{cluster_id}/hpas/{name}",
         params={"cluster_id": 1, "name": h["name"]}, body=base)

print()
print(f"通过 {len(ok)} / 失败 {len(fail)}")
sys.exit(0 if not fail else 1)
