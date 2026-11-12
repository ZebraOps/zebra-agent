"""ZebraAdmin 前端自动构建（公网入口托管的是 dist，不是源码）。

背景：zebra.zops.org.cn → cloudflared → nginx(18080) → 直接托管
`F:\\code\\zebraops\\ZebraAdmin\\dist`。改了 src 不重新构建，公网看到的永远是旧包
（2026-11-11 就踩过一次：dist 比源码落后 7 小时）。

策略：
- 轮询 src / index.html / vite.config.ts / package.json / tsconfig / .env* 的 mtime 快照；
- 最后一次改动后静默 DEBOUNCE 秒才开始构建（避免连续保存触发多次）；
- 构建期间又有改动 → 记一个 pending，构建完再来一轮；
- 全程不弹窗（CREATE_NO_WINDOW），日志写文件；
- 构完把新入口包 hash 打进日志，方便和 18080 返回的对比。

不用 chokidar / watchdog：单文件、零依赖，和 watchdog_public.py 风格一致。
"""

import os
import subprocess
import sys
import time
from datetime import datetime

ADMIN = r"F:\code\zebraops\ZebraAdmin"
DIST_INDEX = os.path.join(ADMIN, "dist", "index.html")
NPM = r"C:\Users\chenwenming\AppData\Local\hermes\node\npm.cmd"
LOG = os.path.join(os.environ.get("LOCALAPPDATA", r"C:\Windows\Temp"), "Temp", "zebra-autobuild.log")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

INTERVAL = 5      # 轮询间隔（秒）
DEBOUNCE = 10     # 最后一次改动后等多久再构建（秒）
LOG_LIMIT = 2 * 1024 * 1024

WATCH_DIRS = ["src"]
WATCH_FILES = ["index.html", "vite.config.ts", "package.json", "tsconfig.json", "tsconfig.app.json"]
WATCH_PREFIX = [".env"]          # .env / .env.production / .env.test
SKIP_DIRS = {"node_modules", "dist", ".git", ".vite"}


def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    try:
        print(line, flush=True)
    except Exception:  # pythonw 下 stdout 可能是 None
        pass
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_LIMIT:
            with open(LOG, "r", encoding="utf-8", errors="ignore") as f:
                tail = f.read()[-LOG_LIMIT // 2:]
            with open(LOG, "w", encoding="utf-8") as f:
                f.write("[日志超过 2MB，已截断保留后半段]\n" + tail)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def snapshot() -> float:
    """返回被监视文件里最新的 mtime（0 表示一个都没找到）。"""
    newest = 0.0
    for d in WATCH_DIRS:
        base = os.path.join(ADMIN, d)
        for root, dirs, files in os.walk(base):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for fn in files:
                if fn.endswith((".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".less", ".json", ".md")):
                    try:
                        newest = max(newest, os.path.getmtime(os.path.join(root, fn)))
                    except OSError:
                        pass
    for fn in WATCH_FILES:
        p = os.path.join(ADMIN, fn)
        if os.path.exists(p):
            try:
                newest = max(newest, os.path.getmtime(p))
            except OSError:
                pass
    try:
        for fn in os.listdir(ADMIN):
            if any(fn.startswith(pre) for pre in WATCH_PREFIX):
                newest = max(newest, os.path.getmtime(os.path.join(ADMIN, fn)))
    except OSError:
        pass
    return newest


def entry_hash() -> str:
    """从 dist/index.html 里取入口包名，构建失败的判断依据之一。"""
    try:
        with open(DIST_INDEX, "r", encoding="utf-8", errors="ignore") as f:
            html = f.read()
        i = html.find("assets/index-")
        if i < 0:
            return "(没找到入口包)"
        return html[i:html.find('"', i)]
    except OSError:
        return "(读不到 dist/index.html)"


def build() -> bool:
    log(f"开始构建（cwd={ADMIN}）")
    t0 = time.time()
    try:
        r = subprocess.run(
            ["cmd", "/c", NPM, "run", "build"],
            cwd=ADMIN, capture_output=True, timeout=900, creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        log("构建超时（900s），已放弃本轮")
        return False
    except Exception as e:  # noqa: BLE001
        log(f"启动构建失败：{e}")
        return False
    out = (r.stdout or b"") + (r.stderr or b"")
    text = out.decode("utf-8", errors="ignore")
    for line in text.splitlines():
        if any(k in line for k in ("error", "Error", "ERR!", "✓ built", "可疑", "未登记", "清单条目")):
            log("  | " + line.strip()[:180])
    cost = time.time() - t0
    if r.returncode != 0:
        log(f"构建失败 exit={r.returncode}，耗时 {cost:.0f}s（dist 可能不完整，公网会白屏——看日志修）")
        return False
    log(f"构建完成 exit=0 耗时 {cost:.0f}s，新入口包 {entry_hash()}")
    return True


def acquire_single_instance():
    """单实例锁：占一个本地端口，抢不到就说明已经有一个在跑。

    为什么不用锁文件：进程被强杀会留下僵尸锁，得靠 PID 是否存活判断，Windows 上不可靠。
    监听端口由内核回收，进程一死立刻释放。
    """
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 47191))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None

def main() -> int:
    lock = acquire_single_instance()
    if lock is None:
        log("已有实例在监听，本次退出（单实例锁 47191）")
        return 0
    if not os.path.isdir(ADMIN):
        log(f"源码目录不存在：{ADMIN}")
        return 2
    if not os.path.exists(NPM):
        log(f"找不到 npm：{NPM}")
        return 2
    log(f"启动监听：{ADMIN}（轮询 {INTERVAL}s / 静默 {DEBOUNCE}s）")
    last = snapshot()
    dirty_at = 0.0
    pending = False
    while True:
        time.sleep(INTERVAL)
        cur = snapshot()
        if cur != last:
            last = cur
            dirty_at = time.time()
            pending = True
            continue
        if pending and (time.time() - dirty_at) >= DEBOUNCE:
            pending = False
            # 构建前先记一次快照：构建要几十秒到两分钟，期间改了源码的话，
            # 构建产物里就没有那次改动。原来只在构建后取快照，等于把「构建期间发生的改动」
            # 当成已构建——2026-11-12 项目列表的组织过滤就是这样公网没更新（dist 落后一次编辑）。
            before = snapshot()
            ok = build()
            after = snapshot()
            last = after
            if after != before:
                pending = True
                dirty_at = time.time()
                log("构建期间源码又变了，排队再构建一轮")
            elif not ok:
                # 失败后不要每 10 秒重试，等文件再变
                pending = False
        # pending 期间若有新改动会刷新 dirty_at，等于自动延后


if __name__ == "__main__":
    sys.exit(main())
