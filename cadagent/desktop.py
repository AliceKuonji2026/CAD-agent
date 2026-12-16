"""Standalone desktop window launcher (pywebview + FastAPI Studio)."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from .server import create_uvicorn_server, resolve_port


def wait_for_health(url: str, *, timeout_s: float = 15.0) -> bool:
    """Poll the local FastAPI health endpoint until ready."""
    deadline = time.monotonic() + timeout_s
    health_url = f"{url.rstrip('/')}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        try:
            with opener.open(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.1)
    return False


def start_backend_thread(port: int) -> tuple[Any, threading.Thread, str]:
    """Start FastAPI/Uvicorn in a background daemon thread and return (server, thread, url)."""
    uv_server = create_uvicorn_server(port)
    thread = threading.Thread(target=uv_server.run, name="cadagent-uvicorn", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    if not wait_for_health(url, timeout_s=15.0):
        uv_server.should_exit = True
        raise RuntimeError(f"FastAPI 后端在 15 秒内未就绪：{url}")
    return uv_server, thread, url


def stop_backend_thread(uv_server: Any, thread: threading.Thread, *, timeout_s: float = 3.0) -> None:
    """Signal Uvicorn background server to exit and wait briefly."""
    uv_server.should_exit = True
    thread.join(timeout=timeout_s)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch CAD Agent Studio in a native desktop window.")
    parser.add_argument("--debug", action="store_true", help="Enable WebView DevTools inspector (F12).")
    parser.add_argument("--port", type=int, default=0, help="Override local HTTP backend port.")
    parser.add_argument(
        "--title",
        default="CAD Agent · SimpleCADAPI Studio",
        help="Desktop window title.",
    )
    args = parser.parse_args(argv)

    try:
        import webview
    except ImportError:
        print(
            '[cadagent] 未安装 pywebview，无法启动独立桌面窗口。\n'
            '请先运行：python -m pip install -e ".[ui,desktop]"，或使用浏览器模式：python app.py',
            file=sys.stderr,
        )
        return 1

    port = args.port or resolve_port(7860)
    uv_server, thread, url = start_backend_thread(port)
    debug_mode = bool(args.debug or os.environ.get("CADAGENT_UI_DEBUG") == "1")
    renderer = {"win32": "edgechromium", "linux": "qt"}.get(sys.platform)
    print(f"[cadagent] 正在打开桌面窗口（后端 {url}，DevTools={'开' if debug_mode else '关'}）")

    try:
        window = webview.create_window(
            args.title,
            url,
            width=1480,
            height=920,
            min_size=(820, 580),
        )
        if renderer == "edgechromium":
            # pywebview can fall back to MSHTML when WebView2 is unavailable.
            window.events.initialized += lambda selected_renderer: selected_renderer == renderer
        webview.start(debug=debug_mode, gui=renderer)
        if renderer == "edgechromium" and webview.renderer != renderer:
            print(
                "[cadagent] 需要 Microsoft Edge WebView2 Runtime。"
                "安装后可重试，或运行 python app.py 使用浏览器。",
                file=sys.stderr,
            )
            return 1
    finally:
        stop_backend_thread(uv_server, thread)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
