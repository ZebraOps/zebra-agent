"""以「完全脱离 + 无控制台窗口」的方式启动一个 .cmd 启动器。

为什么需要它：
  start-all.ps1 原来用 WMI（Win32_Process.Create）拉起每个服务的 cmd 启动器。
  WMI 创建的进程属于当前用户会话，控制台程序会由系统分配一个**新的控制台窗口** ——
  于是桌面上就出现 5 个黑框窗口（RBAC / RAG / agent_api / Xiaoma / ZebraAdmin）。
  它们不是"多余的"，关掉就等于杀掉服务；用户看到却不敢关，很别扭。

  DETACHED_PROCESS 让子进程完全不拥有控制台，CREATE_NEW_PROCESS_GROUP 让它不受
  调用者 Ctrl+C 影响；标准句柄全部指向 DEVNULL，所以调用方不会被管道卡住。

用法（由 start-all.ps1 调用）：
  python spawn_detached.py <启动器.cmd 绝对路径> <工作目录>
输出：子进程 PID（失败时非 0 退出码）
"""

import subprocess
import sys

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: spawn_detached.py <launcher.cmd> <workdir>", file=sys.stderr)
        return 2

    cmd_path, workdir = sys.argv[1], sys.argv[2]

    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    proc = subprocess.Popen(
        ["cmd.exe", "/c", cmd_path],
        cwd=workdir,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    print(proc.pid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
