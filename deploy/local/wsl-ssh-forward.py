"""Windows 侧 TCP 转发：0.0.0.0:2222 → WSL Ubuntu 的 22。

容器里的 CICD 能到 host.docker.internal，却进不了 WSL 的 172.19.x.x
（Docker Desktop 与 WSL 各在自己的网络命名空间），所以在 Windows 上架一条转发。
"""
import socket
import threading

import os

# 端口可用环境变量覆盖：2222 上可能还挂着旧实例（Windows 允许 SO_REUSEADDR 双绑）
LISTEN = ("0.0.0.0", int(os.environ.get("ZEBRA_SSH_FWD_PORT", "2223")))
TARGET = ("172.19.145.96", 22)


def pipe(a, b):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def handle(client):
    try:
        upstream = socket.create_connection(TARGET, timeout=5)
        # 关键：create_connection 的超时会留在 socket 上，5 秒没数据就抛 timeout，
        # 表现就是 SSH 会话「不到一分钟（其实 5 秒）就自己断了」。连接建立后必须清掉。
        upstream.settimeout(None)
    except OSError:
        client.close()
        return
    threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(LISTEN)
    srv.listen(64)
    while True:
        c, _ = srv.accept()
        handle(c)


if __name__ == "__main__":
    main()
