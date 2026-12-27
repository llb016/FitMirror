"""FitMirror 桌面应用入口（双击 FitMirror.exe 启动）。

架构：后台常驻服务进程 + 独立应用窗口（Edge App 模式，无地址栏）。
窗口关闭后服务仍在运行，手机端可继续通过局域网连接；
要彻底退出程序，点桌面端「手机连接 → 退出程序」。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

from werkzeug.serving import make_server

HOST = os.environ.get("FITMIRROR_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("FITMIRROR_PORT", "5000"))

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _data_dir() -> str:
    if os.environ.get("FITMIRROR_DATA_DIR"):
        return os.environ["FITMIRROR_DATA_DIR"]
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "FitMirrorData")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "FitMirrorData")


def _find_edge():
    for path in EDGE_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.4)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _service_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1) as resp:
            data = json.load(resp)
        return isinstance(data, dict) and "exercises" in data
    except Exception:  # noqa: BLE001
        return False


def serve_only(port: int) -> None:
    """纯后台服务模式：HTTP + HTTPS 常驻，供桌面窗口与手机摄像头同时访问。"""
    import app as core  # noqa: PLC0415
    import certs  # noqa: PLC0415

    core.app.config["PORT"] = port
    core.state = core.AppState(source="camera")
    servers = [make_server(HOST, port, core.app, threaded=True)]
    labels = [f"HTTP {port}"]

    # 手机浏览器仅在 HTTPS 下允许 getUserMedia，额外启动自签名 HTTPS 端口
    pair = certs.ensure_cert(core._lan_ips())
    if pair:
        for candidate in range(port + 1, port + 20):
            if not _port_open(candidate):
                try:
                    https_server = make_server(
                        HOST, candidate, core.app, threaded=True, ssl_context=pair,
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"[FitMirror HTTPS] 启动失败：{exc}", flush=True)
                    break
                servers.append(https_server)
                core.app.config["HTTPS_PORT"] = candidate
                labels.append(f"HTTPS {candidate}")
                break

    for label in labels:
        print(f"[FitMirror Service] 已启动 · {label}", flush=True)
    for ip in core._lan_ips():
        if core.app.config.get("HTTPS_PORT"):
            print(f"[FitMirror Service] 手机端：https://{ip}:{core.app.config['HTTPS_PORT']}/m", flush=True)

    threads = [
        threading.Thread(target=srv.serve_forever, daemon=True, name=f"FitMirror-{i}")
        for i, srv in enumerate(servers)
    ]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    finally:
        for srv in servers:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
        try:
            if core.state.detector is not None:
                core.state.detector.close()
        except Exception:  # noqa: BLE001
            pass


def ensure_service() -> int:
    """确保后台服务在运行；若已运行则直接复用，否则拉起独立服务进程。"""
    port = DEFAULT_PORT
    if _service_ready(port):
        return port
    if _port_open(port):
        for candidate in range(port + 1, port + 20):
            if not _port_open(candidate):
                port = candidate
                break
        else:
            raise RuntimeError(f"端口 {port} 起 20 个端口均被占用")

    env = os.environ.copy()
    env["FITMIRROR_PORT"] = str(port)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--server-only"]
    else:
        cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "desktop.py"), "--server-only"]
    subprocess.Popen(cmd, env=env, creationflags=flags, close_fds=True)

    for _ in range(100):
        if _service_ready(port):
            return port
        time.sleep(0.25)
    raise RuntimeError("FitMirror 后台服务启动失败，请检查是否被安全软件拦截")


def main() -> None:
    if "--server-only" in sys.argv:
        serve_only(int(os.environ.get("FITMIRROR_PORT", str(DEFAULT_PORT))))
        return

    port = ensure_service()
    print(f"[FitMirror App] 窗口已启动 · 服务端口 {port}（关闭窗口不影响手机连接）", flush=True)
    url = f"http://127.0.0.1:{port}/"

    edge = _find_edge()
    if edge:
        profile = os.path.join(_data_dir(), "edge-profile")
        os.makedirs(profile, exist_ok=True)
        cmd = [
            edge,
            f"--app={url}",
            "--window-size=1360,880",
            "--window-position=80,40",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate",
        ]
        subprocess.Popen(cmd, close_fds=True)
        return

    # 没有 Edge 时退回 pywebview
    import webview  # noqa: PLC0415

    webview.create_window(
        title="FitMirror · AI 姿态训练",
        url=url,
        width=1360,
        height=880,
        min_size=(1040, 680),
        background_color="#0b1020",
        text_select=False,
    )
    webview.start()


if __name__ == "__main__":
    main()
