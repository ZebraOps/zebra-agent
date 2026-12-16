#!/usr/bin/env python3
"""极简 Docker 容器指标导出器（/metrics）。

为什么自己写而不用 cAdvisor：这台机器是 Windows + Docker Desktop，cAdvisor 依赖
宿主机 /sys/fs/cgroup 与 /proc，在 Docker Desktop 的 LinuxKit VM 里读不到真实数据
（挂进去也是空/错的值）。而 Docker API 自己给的 stats 是准的，读它最省事。

只暴露第一版需要的东西：
  container_state{name,state}           1 表示处于该状态
  container_memory_bytes{name}          内存用量（working set）
  container_cpu_percent{name}           两帧之间的 CPU 占用率
  container_restart_total{name}         重启次数（inspect 的 RestartCount）
  docker_exporter_scrape_success        导出器自己是否抓到了数据（自监控）
"""
import concurrent.futures
import http.server
import json
import os
import socket
import threading
import time

SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
PORT = int(os.environ.get("EXPORTER_PORT", "9101"))
CACHE_TTL = float(os.environ.get("EXPORTER_CACHE_TTL", "15"))


def docker_get(path):
    """走 unix socket 调 Docker Engine API，返回 (status, parsed_json)。"""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(10)
    try:
        s.connect(SOCK)
        req = f"GET {path} HTTP/1.0\r\nHost: docker\r\nAccept: application/json\r\n\r\n"
        s.sendall(req.encode())
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
        raw = b"".join(chunks)
    finally:
        s.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    try:
        status = int(head.split(b" ")[1])
    except Exception:
        return 0, None
    try:
        return status, json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return status, None


def cpu_percent(st):
    """按 Docker 自己的算法算两帧之间的 CPU 百分比。"""
    try:
        cpu = st["cpu_stats"]
        pre = st["precpu_stats"]
        cpu_delta = cpu["cpu_usage"]["total_usage"] - pre["cpu_usage"]["total_usage"]
        sys_delta = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
        online = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or []) or 1
        if cpu_delta > 0 and sys_delta > 0:
            return (cpu_delta / sys_delta) * online * 100.0
    except Exception:
        pass
    return 0.0


class Collector:
    def __init__(self):
        self.lock = threading.Lock()
        self.ts = 0
        self.text = ""
        self.ok = 0

    def collect(self):
        lines = []
        ok = 1
        try:
            status, containers = docker_get("/containers/json?all=1")
            if status != 200 or not isinstance(containers, list):
                raise RuntimeError(f"containers api status={status}")
        except Exception as e:
            ok = 0
            containers = []
            lines.append(f"# collector error: {e}")
        def one(c):
            """单个容器：stats + inspect 各一次请求。

            逐个串行会非常慢（stats 一次 1–2s，几十个容器直接超过抓取超时，
            抓取端看到的是 BrokenPipe）。所以并行 + 缩短 socket 超时。
            """
            out = []
            name = (c.get("Names") or ["?"])[0].lstrip("/")
            state = c.get("State", "unknown")
            out.append(f'container_state{{name="{name}",state="{state}"}} 1')
            cid = c.get("Id", "")
            if state != "running" or not cid:
                return out
            try:
                st_status, st = docker_get(f"/containers/{cid}/stats?stream=false")
                if st_status == 200 and st:
                    mem = (st.get("memory_stats") or {}).get("usage", 0)
                    out.append(f'container_memory_bytes{{name="{name}"}} {mem}')
                    out.append(f'container_cpu_percent{{name="{name}"}} {cpu_percent(st):.2f}')
            except Exception:
                pass
            try:
                i_status, info = docker_get(f"/containers/{cid}/json")
                if i_status == 200 and info:
                    out.append(f'container_restart_total{{name="{name}"}} {info.get("RestartCount", 0)}')
            except Exception:
                pass
            return out

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            for out in pool.map(one, containers or []):
                lines.extend(out)
        lines.append(f"docker_exporter_scrape_success {ok}")
        return "\n".join(lines) + "\n"

    def metrics(self):
        with self.lock:
            if time.time() - self.ts > CACHE_TTL:
                self.text = self.collect()
                self.ts = time.time()
            return self.text


COLLECTOR = Collector()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/metrics"):
            body = COLLECTOR.metrics().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=COLLECTOR.metrics, daemon=True).start()
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
