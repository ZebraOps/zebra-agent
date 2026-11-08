"""Windows 侧 TCP 转发：0.0.0.0:2222 → WSL Ubuntu 的 22。

容器里的 CICD 能到 host.docker.internal，却进不了 WSL 的 172.19.x.x
（Docker Desktop 与 WSL 各在自己的网络命名空间），所以在 Windows 上架一条转发。
"""
import socket
import threading

LISTEN = ("0.0.0.0", 2222)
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
