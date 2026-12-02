"""局域网访问：开关、白名单、对外地址。

默认一切只在 127.0.0.1。打开局域网是**显式**的两步：

    set DFL_UI_LAN=1
    set DFL_UI_LAN_ALLOW=192.168.1.23,192.168.1.40      # 允许的客户端 IP / CIDR

`--lan` 开关等价于设 `DFL_UI_LAN=1`。白名单为空时**除本机外一律拒绝**——宁可打不开，
也不要在没想清楚的情况下把相册（人脸）和"启动训练"按钮挂到同网段所有人面前。

为什么是 IP 白名单而不是 token：本地这几个界面都靠 cookie 才能长期免登录，token 要么每次都贴
要么种 cookie；而且页面里的 fetch 全是同源相对路径，token 得同时照顾到网关和各端口。
IP 白名单在服务端一次判断就行，代价是换网络要改一下。
"""
from __future__ import annotations

import ipaddress
import os
import socket

TRUTHY = {'1', 'true', 'yes', 'on'}

# 这些 key 走网关主机名（*.localhost）；局域网模式下改走"本机IP:端口"
LAN_KEYS = ('monitor', 'gallery', 'merge', 'mask', 'center', 'trainer')


def enabled() -> bool:
    return (os.environ.get('DFL_UI_LAN') or '').strip().lower() in TRUTHY


def allowlist() -> list:
    """解析 DFL_UI_LAN_ALLOW：逗号分隔的 IP 或 CIDR，非法项直接忽略。"""
    raw = os.environ.get('DFL_UI_LAN_ALLOW') or ''
    out = []
    for item in raw.replace(';', ',').split(','):
        item = item.strip()
        if not item:
            continue
        try:
            out.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return out


def allowed(address: str) -> bool:
    """这个来源地址能不能访问。本机永远可以；白名单为空时其他人一律不行。"""
    try:
        ip = ipaddress.ip_address(str(address).split('%')[0])
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if not enabled():
        return False
    return any(ip in network for network in allowlist())


def listen_host() -> str:
    """监听地址：局域网模式绑所有网卡，否则只绑回环。"""
    return '0.0.0.0' if enabled() else '127.0.0.1'


def lan_ip() -> str:
    """本机在局域网里的地址（用来拼给别人看的 URL）。拿不到就退回 127.0.0.1。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(('223.5.5.5', 80))          # UDP connect 不发包，只是让系统选路由
        return sock.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        sock.close()


def url_for(key: str, port: int, path: str = '/') -> str:
    """局域网模式下给 http://<本机IP>:<port><path>，否则给 *.localhost。"""
    if enabled():
        return f'http://{lan_ip()}:{int(port)}{path or "/"}'
    return f'http://{key}.localhost:{int(port)}{path or "/"}'


def deny_page(address: str) -> bytes:
    """被拒时回给浏览器的说明页（纯文本，不走 ui-kit，免得暴露更多信息）。"""
    return (f'403 · 这台机器没有允许 {address} 访问本地图形界面。\n\n'
            '要放行：在启动前设置环境变量\n'
            f'    set DFL_UI_LAN_ALLOW={address}\n'
            '（多个地址用逗号分隔，也支持 192.168.1.0/24 这种网段）\n').encode('utf-8')
