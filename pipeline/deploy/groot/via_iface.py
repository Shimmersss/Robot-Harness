#!/usr/bin/env python3
"""ssh 的 ProxyCommand：经指定网卡连接目标。用法：via_iface.py 网卡 主机 端口 [MSS]

上位机的默认路由经下位机转发；绑定 wlan0 走上位机自己的无线，不占用下位机的网络。
这条路上较大的包会丢，所以用 MSS 限制单个 TCP 包的大小。
"""
import os
import socket
import sys
import threading


def main():
    iface, host, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode() + b"\0")
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    if len(sys.argv) > 4:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, int(sys.argv[4]))
    s.settimeout(10)
    s.connect((host, port))
    s.settimeout(None)

    def upload():
        try:
            while True:
                b = os.read(0, 65536)
                if not b:
                    break
                s.sendall(b)
            s.shutdown(socket.SHUT_WR)
        except OSError:
            os._exit(1)

    threading.Thread(target=upload, daemon=True).start()
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            while b:
                b = b[os.write(1, b):]
    except OSError:
        os._exit(1)


if __name__ == "__main__":
    main()
