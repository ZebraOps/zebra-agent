"""ZebraOps 公网看门狗。

每 30 秒探一次 https://zebra.zops.org.cn/login：
- 连续 3 次失败 → 先重启 cloudflared 隧道，再重启 Docker 里的 edge，
  然后通过 Hermes 给大明发一条飞书消息。
- 只在「状态发生翻转」时发消息，避免每次探测都刷屏。

设计取舍：不依赖任何三方库、不常驻内存增长，单文件即可跑。
"""

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

ORIGIN_URL = "http://127.0.0.1:18080/login"   # 本地边缘（nginx 托管 dist + 反代 API）
PUBLIC_URL = "https://zebra.zops.org.cn/login"
INTERVAL = 30          # 探测间隔（秒）
FAIL_THRESHOLD = 3     # 连续失败几次才动手
CLOUDFLARED = r"C:\Users\chenwenming\bin\cloudflared.exe"
TUNNEL_CMD = r"C:\Users\chenwenming\bin\cloudflared-zebra.cmd"
LOG = os.path.join(os.environ.get("LOCALAPPDATA", r"C:\Windows\Temp"), "Temp", "zebra-watchdog.log")


def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    try:
        print(line, flush=True)
    except Exception:  # pythonw 下 stdout 可能是 None
        pass
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def tunnel_alive() -> bool:
    """cloudflared 进程是否还在（公网可达性靠它）。

    注意：tasklist 输出是 GBK，subprocess 用 text=True 会按 UTF-8 解码炸掉，
    stdout 变成 None，于是永远判定「进程缺失」。这里必须按字节判断。
    """
    try:
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cloudflared.exe", "/NH"],
            capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return b"cloudflared" in (r.stdout or b"")
    except Exception:  # noqa: BLE001
        return False


def http_code(url: str, timeout: int) -> tuple[str, str]:
    """取 HTTP 状态码。用 urllib 而不是 subprocess+curl：
    后者每次都会拉起一个控制台程序，pythonw 下也会闪黑框（用户会看到 CMD 弹窗）。"""
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "zebra-watchdog/1.0"})
    # 显式禁用系统代理：环境里配了 http(s)_proxy（Clash 7897），
    # 走代理时 TLS 握手偶发超时会被误判成「站点挂了」，进而触发无谓的自愈重启。
    # 不跟随跳转：Cloudflare Access 保护的页面返回 302 就算正常，
    # 跟过去会落到登录页，那个页面在某些网络下会挂住直到超时（被误判为宕机）。
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return str(resp.status), ""
    except urllib.error.HTTPError as e:
        return str(e.code), ""
    except Exception as e:  # noqa: BLE001
        return "", f"{type(e).__name__}: {e}"[:80]


def origin_alive() -> tuple[bool, str]:
    """本地源站是否活着（Docker → nginx 18080）"""
    code, err = http_code(ORIGIN_URL, 10)
    return code == "200", f"origin HTTP {code or err}"


def public_alive() -> tuple[bool, str]:
    """公网入口：Cloudflare Access 保护下正常返回 302；5xx/超时算失败"""
    code, err = http_code(PUBLIC_URL, 15)
    return code in ("200", "302"), f"public HTTP {code or err}"


def probe() -> tuple[bool, str]:
    """三个信号一起看。

    只看公网是没用的：Cloudflare Access 的 302 由边缘直接返回，
    隧道断了它照样 302 —— 第一版就是这么误判成「健康」的。
    """
    ok_origin, msg_origin = origin_alive()
    ok_tunnel = tunnel_alive()
    ok_public, msg_public = public_alive()
    if ok_origin and ok_tunnel and ok_public:
        return True, "ok"
    parts = [
        msg_origin if not ok_origin else "origin ok",
        "tunnel ok" if ok_tunnel else "tunnel 进程缺失",
        msg_public if not ok_public else "public ok",
    ]
    return False, " / ".join(parts)


def run(cmd: str, timeout: int = 60) -> None:
    try:
        subprocess.run(cmd, shell=True, timeout=timeout, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # noqa: BLE001
        log(f"命令失败 {cmd}: {e}")


def restart_tunnel() -> None:
    log("重启 cloudflared …")
    run(f'taskkill /F /IM cloudflared.exe', timeout=20)
    time.sleep(2)
    # 用 VBS 方式无窗口拉起
    run(f'wscript.exe "{os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "cloudflared-zebra.vbs")}"')
    # 等进程真正起来再判定，否则刚 launch 的 8 秒内 tasklist 还看不到（第一版就误报了失败）
    for _ in range(15):
        time.sleep(2)
        if tunnel_alive():
            log("cloudflared 已拉起")
            return


def restart_edge() -> None:
    log("重启 nginx 边缘容器 …")
    run("docker restart zebra-edge", timeout=90)


def notify(text: str) -> None:
    """走 Hermes 发飞书（不阻塞看门狗）"""
    try:
        subprocess.Popen(
            ["hermes", "send", text],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:  # noqa: BLE001
        log(f"发送通知失败：{e}")


def main() -> None:
    log("看门狗启动")
    fails = 0
    healthy = True
    while True:
        ok, detail = probe()
        if ok:
            if not healthy:
                log(f"已恢复（{detail}）")
                notify("✅ ZebraOps 已恢复：https://zebra.zops.org.cn 可以访问了")
                healthy = True
            fails = 0
        else:
            fails += 1
            log(f"探测失败 {fails}/{FAIL_THRESHOLD}：{detail}")
            if fails >= FAIL_THRESHOLD:
                log("连续失败，开始自愈")
                notify(f"⚠️ ZebraOps 探测失败（{detail}），看门狗正在重启隧道与边缘容器")
                ok_origin_before, _ = origin_alive()
                restart_tunnel()
                if not ok_origin_before:
                    restart_edge()   # 源站本来就活着时别动容器，重启一次要几十秒
                time.sleep(10)
                ok2, detail2 = False, "n/a"
                for _ in range(3):
                    ok2, detail2 = probe()
                    if ok2:
                        break
                    time.sleep(10)
                if ok2:
                    log("自愈成功")
                    notify("✅ ZebraOps 自愈成功")
                    healthy = True
                else:
                    log(f"自愈后仍失败：{detail2}")
                    notify(f"❌ ZebraOps 自愈失败（{detail2}），需要人工介入")
                    healthy = False
                fails = 0
        time.sleep(INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
