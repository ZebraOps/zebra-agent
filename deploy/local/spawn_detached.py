"""以「完全没有控制台」的方式启动一个服务进程。

为什么必须自己 spawn、不用 cmd 中转：
  start-all.ps1 原来用 WMI 拉 `cmd.exe /c 启动器.cmd`，启动器里再 `start /b` 拉 python/node。
  这台机器的默认终端是 Windows Terminal，控制台程序一申请控制台就得到一个
  CASCADIA_HOSTING_WINDOW_CLASS 窗口 —— 桌面上就是 5 个标题为 “cmd” 的终端窗口，
  关掉任何一个等于杀掉对应服务。（这种窗口不是 ConsoleWindowClass，
  用窗口类 ConsoleWindowClass 去查会误判「没有窗口」，别再那样判断。）

  DETACHED_PROCESS + CREATE_NO_WINDOW 让子进程根本不申请控制台，
  标准句柄直接指向日志文件与 DEVNULL，跟任何终端窗口都没有关系。

用法（由 start-all.ps1 调用）：
  python spawn_detached.py --spec <spec.json>
  spec.json = {"exe": "...", "args": [...], "cwd": "...", "log": "...", "env": {"K": "V"}}
输出：子进程 PID（失败时非 0 退出码）
"""

import argparse
import json
import os
import subprocess
import sys

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


def spawn_from_spec(spec_path: str) -> int:
    # PowerShell 5.1 的 Set-Content -Encoding utf8 会带 BOM，用 utf-8-sig 兼容
    with open(spec_path, encoding="utf-8-sig") as f:
        spec = json.load(f)

    exe = spec["exe"]
    args = spec.get("args") or []
    cwd = spec.get("cwd") or None
    log_path = spec.get("log")
    extra_env = spec.get("env") or {}

    env = dict(os.environ)
    env.update({str(k): str(v) for k, v in extra_env.items()})
    env.setdefault("PYTHONUNBUFFERED", "1")

    log = None
    if log_path:
        os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
        log = open(log_path, "ab", buffering=0)
        out, err = log, log
    else:
        out = err = subprocess.DEVNULL

    proc = subprocess.Popen(
        [exe, *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=out,
        stderr=err,
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
        close_fds=True,
    )
    return proc.pid


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ns = ap.parse_args()
    try:
        pid = spawn_from_spec(ns.spec)
    except Exception as exc:  # 让 PowerShell 端拿到非 0 退出码
        print(f"spawn failed: {exc}", file=sys.stderr)
        return 1
    print(pid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
