"""Standalone desktop window launcher (pywebview + FastAPI Studio)."""

from __future__ import annotations

import argparse
import html
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _ensure_windowless_stdio(runs_dir: Path | None = None) -> None:
    """Redirect None stdin/stdout/stderr (e.g., under pythonw.exe) before heavy imports (marimo/uvicorn)."""
    if sys.stdin is None:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")
    if sys.__stdin__ is None:
        sys.__stdin__ = sys.stdin
    if sys.stdout is not None and sys.stderr is not None:
        return
    target_dir = runs_dir or (PROJECT_ROOT / "runs")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        stream = open(target_dir / "desktop.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    if sys.__stdout__ is None:
        sys.__stdout__ = sys.stdout
    if sys.__stderr__ is None:
        sys.__stderr__ = sys.stderr


# Must run before anything imports simplecadapi -> marimo.
_ensure_windowless_stdio()

_SPLASH_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>CAD Agent Studio</title>
<style>
  html, body {
    margin: 0; height: 100%; font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
    background: linear-gradient(135deg, #f3f7fa 0%, #e4edf3 100%);
    color: #103f61; display: flex; align-items: center; justify-content: center;
  }
  .card {
    text-align: center; padding: 36px 44px; border-radius: 16px;
    background: rgba(255, 255, 255, 0.88);
    box-shadow: 0 18px 48px rgba(16, 63, 97, 0.12);
    max-width: 420px;
  }
  .spinner {
    width: 34px; height: 34px; margin: 18px auto 0;
    border: 3px solid rgba(19, 124, 173, 0.18);
    border-top-color: #137cad; border-radius: 50%;
    animation: spin 0.9s linear infinite;
  }
  h1 { margin: 14px 0 6px; font-size: 20px; font-weight: 700; }
  p { margin: 0; font-size: 13px; color: #4b6579; line-height: 1.6; }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
</head>
<body>
  <div class="card">
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="52" height="52" aria-hidden="true">
      <path fill="#103f61" d="M2 29 25 2 14 29Z"/>
      <path fill="#137cad" d="M17 29 27 8l11 21Z"/>
      <path fill="#71bed3" d="M17 29 27 8l-3 21Z"/>
      <circle fill="#ec8051" cx="34.4" cy="8.1" r="3.3"/>
      <path fill="#103f61" d="M1 32h38l-6 4H8Z"/>
    </svg>
    <h1>CAD Agent Studio</h1>
    <p id="status">正在启动本地建模引擎与工作台，首次启动约需 5–12 秒…</p>
    <div class="spinner" aria-hidden="true"></div>
  </div>
</body>
</html>
"""


def _error_html(detail: str) -> str:
    safe = html.escape(detail)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8" /><title>CAD Agent Studio 启动失败</title>
<style>
  body {{ margin:0; height:100vh; display:flex; align-items:center; justify-content:center;
         font-family:"Segoe UI","Microsoft YaHei",sans-serif; background:#f6f7f9; color:#1f2937; }}
  .box {{ max-width:560px; padding:28px 32px; background:#fff; border-radius:12px;
          border:1px solid #e5e7eb; box-shadow:0 12px 32px rgba(0,0,0,.08); }}
  h1 {{ margin:0 0 10px; font-size:18px; color:#b91c1c; }}
  pre {{ margin:12px 0 0; padding:12px; background:#f3f4f6; border-radius:8px;
         font-size:12px; white-space:pre-wrap; overflow:auto; max-height:240px; }}
</style></head>
<body><div class="box">
  <h1>本地建模后端启动失败</h1>
  <div>请查看 <code>runs/desktop.log</code> 或尝试双击 <code>run_desktop.cmd</code> 排查。</div>
  <pre>{safe}</pre>
</div></body></html>"""


def wait_for_health(url: str, *, timeout_s: float = 30.0) -> bool:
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


def start_backend_thread(port: int, *, timeout_s: float = 30.0) -> tuple[Any, threading.Thread, str]:
    """Start FastAPI/Uvicorn in a background daemon thread and return (server, thread, url)."""
    from .server import create_uvicorn_server

    uv_server = create_uvicorn_server(port)
    thread = threading.Thread(target=uv_server.run, name="cadagent-uvicorn", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    if not wait_for_health(url, timeout_s=timeout_s):
        uv_server.should_exit = True
        raise RuntimeError(f"FastAPI 后端在 {int(timeout_s)} 秒内未就绪：{url}")
    return uv_server, thread, url


def stop_backend_thread(uv_server: Any, thread: threading.Thread, *, timeout_s: float = 3.0) -> None:
    """Signal Uvicorn background server to exit and wait briefly."""
    uv_server.should_exit = True
    thread.join(timeout=timeout_s)


def _find_preferred_port(preferred: int = 7860) -> int:
    import socket

    env_port = os.environ.get("CADAGENT_PORT") or os.environ.get("GRADIO_SERVER_PORT")
    if env_port:
        return int(env_port)
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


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
    _ensure_windowless_stdio(PROJECT_ROOT / "runs")

    try:
        import webview
    except ImportError:
        print(
            '[cadagent] 未安装 pywebview，无法启动独立桌面窗口。\n'
            '请先运行：python -m pip install -e ".[ui,desktop]"，或使用浏览器模式：python app.py',
            file=sys.stderr,
        )
        return 1

    port = args.port or _find_preferred_port(7860)
    debug_mode = bool(args.debug or os.environ.get("CADAGENT_UI_DEBUG") == "1")
    renderer = {"win32": "edgechromium", "linux": "qt"}.get(sys.platform)
    print(f"[cadagent] 正在打开桌面窗口（目标端口 {port}，DevTools={'开' if debug_mode else '关'}）", flush=True)

    storage_dir = PROJECT_ROOT / ".webview_profile"
    storage_dir.mkdir(parents=True, exist_ok=True)
    ico_path = PROJECT_ROOT / "cadagent" / "static" / "sail.ico"
    start_kwargs: dict[str, Any] = {
        "debug": debug_mode,
        "gui": renderer,
        "private_mode": False,
        "storage_path": str(storage_dir),
    }
    if sys.platform == "win32" and ico_path.is_file():
        start_kwargs["icon"] = str(ico_path)

    state: dict[str, Any] = {"server": None, "thread": None}
    stop_event = threading.Event()

    window = webview.create_window(
        args.title,
        html=_SPLASH_HTML,
        width=1480,
        height=920,
        min_size=(820, 580),
        background_color="#f3f7fa",
    )
    if renderer == "edgechromium":
        # pywebview can fall back to MSHTML when WebView2 is unavailable.
        window.events.initialized += lambda selected_renderer: selected_renderer == renderer

    def _bootstrap(win: Any) -> None:
        try:
            uv_server, thread, url = start_backend_thread(port, timeout_s=30.0)
            if stop_event.is_set():
                stop_backend_thread(uv_server, thread)
                return
            state["server"] = uv_server
            state["thread"] = thread
            print(f"[cadagent] 后端已就绪：{url}", flush=True)
            win.load_url(url)
        except Exception as exc:
            tb = traceback.format_exc()
            print(f"[cadagent] 启动失败：{exc}\n{tb}", file=sys.stderr, flush=True)
            try:
                win.load_html(_error_html(tb))
            except Exception:
                pass

    try:
        webview.start(_bootstrap, window, **start_kwargs)
        if renderer == "edgechromium" and webview.renderer != renderer:
            print(
                "[cadagent] 需要 Microsoft Edge WebView2 Runtime。"
                "安装后可重试，或运行 python app.py 使用浏览器。",
                file=sys.stderr,
            )
            return 1
    finally:
        stop_event.set()
        if state["server"] is not None and state["thread"] is not None:
            stop_backend_thread(state["server"], state["thread"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
