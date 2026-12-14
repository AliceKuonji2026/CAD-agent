"""FastAPI + Three.js AI-CAD Harness Studio backend."""

from __future__ import annotations

import json
import os
import re
import socket
import uuid
from pathlib import Path
from typing import Any

import anyio
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import providers
from .config import Settings, load_settings
from .glb import build_highlighted_glb
from .llm import build_llm
from .orchestrator import (
    ALLOWED_PATCHES_BY_PART,
    MOUSE_RANGES,
    PARAM_RANGES,
    AgentSession,
    extract_model_parts,
)
from .schemas import AgentResponse

_DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"
_ENV_STATIC_DIR = os.environ.get("CADAGENT_STATIC_DIR", "").strip()
STATIC_DIR = (
    Path(_ENV_STATIC_DIR).resolve()
    if _ENV_STATIC_DIR and Path(_ENV_STATIC_DIR).exists()
    else _DEFAULT_STATIC_DIR
)

SETTINGS = load_settings()
ACTIVE_SETTINGS: Settings = SETTINGS
SESSIONS: dict[str, AgentSession] = {}

app = FastAPI(title="CAD Agent · SimpleCADAPI Studio", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _no_cache_dev_assets(request: Request, call_next: Any) -> Any:
    response = await call_next(request)
    path = request.url.path
    if path == "/" or (path.startswith("/static/") and not path.startswith("/static/vendor/")):
        response.headers["Cache-Control"] = "no-store"
    return response


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ChatRequest(BaseModel):
    message: str


class ParamsRequest(BaseModel):
    patch: dict[str, float] = Field(default_factory=dict)
    note: str = "Three.js 实时参数调整"


class ModelConfigRequest(BaseModel):
    provider: str
    model: str = ""
    api_key: str | None = None
    base_url: str = ""
    temperature: float = 0.2
    session_id: str | None = None


def _get_or_create_session(session_id: str | None = None) -> tuple[AgentSession, str]:
    if session_id and session_id in SESSIONS:
        return SESSIONS[session_id], session_id
    sid = uuid.uuid4().hex
    SESSIONS[sid] = AgentSession(settings=ACTIVE_SETTINGS, llm=build_llm(ACTIVE_SETTINGS))
    return SESSIONS[sid], sid


def _param_bounds(part: str, key: str, value: float) -> dict[str, float]:
    known = (
        ALLOWED_PATCHES_BY_PART.get(part, {}).get(key)
        or (PARAM_RANGES.get(key) if part == "phone_stand" else None)
        or (MOUSE_RANGES.get(key) if part == "mouse" else None)
    )
    if known:
        lo, hi = known
        step = 0.5 if (hi - lo) <= 30 else 1.0
    elif value <= 0:
        lo, hi, step = min(value * 2.0, -10.0), max(abs(value) * 2.0, 20.0), 0.5
    else:
        can_zero = any(tok in key.lower() for tok in ("notch", "slot", "fillet", "chamfer", "gap", "angle", "offset"))
        lo = 0.0 if can_zero else round(max(0.5, value * 0.2), 1)
        hi = round(max(value * 2.5, value + 20.0), 1)
        step = 0.5 if hi <= 30 else 1.0
    return {"min": float(min(lo, value)), "max": float(max(hi, value)), "step": float(step)}


def _read_metrics(run_dir: Path | None) -> dict[str, Any]:
    if run_dir is None:
        return {}
    path = run_dir / "metrics.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _version_model_url(session: AgentSession, sid: str, ver: int) -> str | None:
    if ver <= 0:
        return None
    vdir = session.session_dir / f"v{ver}"
    if not vdir.exists():
        return None
    metrics = _read_metrics(vdir)
    parts_info = metrics.get("parts") or []
    if len(parts_info) > 1 or any(p.get("color") is not None for p in parts_info):
        glb = vdir / "preview.glb"
        if not glb.exists() and parts_info:
            part_stls = []
            for p in parts_info:
                if not p.get("stl"):
                    continue
                sp = Path(p["stl"])
                if not sp.is_absolute():
                    sp = vdir / sp
                part_stls.append((p["id"], sp, p.get("color")))
            build_highlighted_glb(part_stls, "__all__", glb)
        if glb.exists():
            return f"/api/session/{sid}/artifact/v{ver}/preview.glb"
    if (vdir / "model.stl").exists():
        return f"/api/session/{sid}/artifact/v{ver}/model.stl"
    return None


def _session_snapshot(
    session: AgentSession,
    sid: str,
    response: AgentResponse | None = None,
) -> dict[str, Any]:
    ver = session.version
    vdir = session.session_dir / f"v{ver}" if ver > 0 else None
    metrics = _read_metrics(vdir)
    parts = extract_model_parts(session.plan, metrics)

    model_url = _version_model_url(session, sid, ver) if ver > 0 else None
    prev_ver = next(
        (
            v
            for v in range(ver - 1, 0, -1)
            if (session.session_dir / f"v{v}" / "model.stl").exists()
        ),
        0,
    )
    prev_model_url = _version_model_url(session, sid, prev_ver) if prev_ver > 0 else None

    for p in parts:
        if p.get("stl"):
            sp = Path(p["stl"])
            try:
                rel = sp.resolve().relative_to(vdir.resolve()).as_posix() if vdir else sp.name
            except Exception:
                rel = f"parts/{sp.name}"
            p["url"] = f"/api/session/{sid}/artifact/v{ver}/{rel}"
        else:
            p["url"] = None

    param_specs: list[dict[str, Any]] = []
    if session.plan:
        for k, v in session.plan.params.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                bounds = _param_bounds(session.plan.part, k, float(v))
                param_specs.append({"key": k, "value": float(v), **bounds})

    model_py = ""
    if vdir and (vdir / "model.py").exists():
        model_py = (vdir / "model.py").read_text(encoding="utf-8", errors="replace")

    artifacts_urls = {
        "step": f"/api/session/{sid}/artifact/v{ver}/model.step"
        if vdir and (vdir / "model.step").exists()
        else None,
        "stl": f"/api/session/{sid}/artifact/v{ver}/model.stl"
        if vdir and (vdir / "model.stl").exists()
        else None,
        "viewport": f"/api/session/{sid}/artifact/v{ver}/viewport.png"
        if vdir and (vdir / "viewport.png").exists()
        else None,
        "views_4panel": f"/api/session/{sid}/artifact/v{ver}/views_4panel.png"
        if vdir and (vdir / "views_4panel.png").exists()
        else None,
        "prev_viewport": f"/api/session/{sid}/artifact/v{prev_ver}/viewport.png"
        if prev_ver > 0 and (session.session_dir / f"v{prev_ver}" / "viewport.png").exists()
        else None,
    }

    return {
        "session_id": sid,
        "run_id": session.session_id,
        "version": ver,
        "prev_version": prev_ver,
        "repair_count": session.repair_count,
        "status": response.status.value if response else ("model_ready" if session.plan else "idle"),
        "message": response.message if response else "",
        "questions": [q.model_dump() for q in response.questions] if response else [],
        "llm": {
            "provider": session.settings.provider,
            "label": session.settings.preset.label,
            "model": session.settings.model,
            "using_mock": session.settings.using_mock,
            "fallback_reason": getattr(session.llm, "fallback_reason", "") or "",
        },
        "plan": session.plan.model_dump(mode="json") if session.plan else None,
        "param_specs": param_specs,
        "parts": parts,
        "model_url": model_url,
        "prev_model_url": prev_model_url,
        "artifacts": artifacts_urls,
        "validation": session.last_validation.model_dump(mode="json")
        if session.last_validation
        else None,
        "metrics_summary": {
            "volume": metrics.get("volume"),
            "surface_area": metrics.get("surface_area"),
            "bbox": metrics.get("bbox"),
            "counts": metrics.get("counts"),
            "constraint_solved": metrics.get("constraint_solved"),
        }
        if metrics
        else None,
        "error_log": session.last_error_log,
        "model_py": model_py,
        "trace": session.trace_events[-50:],
    }


def _config_payload() -> dict[str, Any]:
    llm = build_llm(ACTIVE_SETTINGS)
    presets = []
    for key, p in providers.PROVIDERS.items():
        has_env_key = bool(
            (ACTIVE_SETTINGS.provider == key and ACTIVE_SETTINGS.api_key)
            or (p.api_key_env and ACTIVE_SETTINGS.api_keys.get(p.api_key_env))
        )
        presets.append(
            {
                "key": key,
                "label": p.label,
                "base_url": p.base_url,
                "default_model": p.default_model,
                "models": list(p.models),
                "needs_key": p.needs_key,
                "api_key_env": p.api_key_env,
                "has_env_key": has_env_key,
                "note": p.note,
            }
        )
    return {
        "provider": ACTIVE_SETTINGS.provider,
        "label": ACTIVE_SETTINGS.preset.label,
        "model": ACTIVE_SETTINGS.model,
        "base_url": ACTIVE_SETTINGS.base_url,
        "temperature": ACTIVE_SETTINGS.temperature,
        "using_mock": ACTIVE_SETTINGS.using_mock,
        "fallback_reason": getattr(llm, "fallback_reason", "") or "",
        "providers": presets,
    }


@app.get("/")
def index() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="static/index.html missing")
    return FileResponse(index_file)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": app.version,
        "provider": ACTIVE_SETTINGS.provider,
        "using_mock": ACTIVE_SETTINGS.using_mock,
    }


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    return _config_payload()


@app.post("/api/model/test")
async def test_model(req: ModelConfigRequest) -> dict[str, Any]:
    same_provider = req.provider == ACTIVE_SETTINGS.provider
    typed_key = (req.api_key or "").strip()
    key_arg: str | None = typed_key or (None if same_provider else "")
    settings = ACTIVE_SETTINGS.with_model(
        provider=req.provider,
        model=req.model,
        api_key=key_arg,
        base_url=req.base_url or "",
        temperature=req.temperature,
    )
    llm = build_llm(settings)
    if settings.using_mock:
        return {
            "ok": False,
            "using_mock": True,
            "message": getattr(llm, "fallback_reason", "") or "当前为离线 Mock 模式。",
        }
    try:
        res = await anyio.to_thread.run_sync(
            lambda: llm.complete(
                [{"role": "user", "content": '只回复一个 JSON 对象：{"ok": true}'}],
                task="ping",
                temperature=0.0,
            )
        )
        return {
            "ok": True,
            "using_mock": False,
            "model": res.model,
            "latency_ms": res.latency_ms,
            "message": f"连接成功 · {res.model} · {res.latency_ms} ms",
        }
    except Exception as exc:
        return {"ok": False, "using_mock": False, "message": f"{type(exc).__name__}: {exc}"}


@app.post("/api/model/apply")
def apply_model(req: ModelConfigRequest) -> dict[str, Any]:
    global ACTIVE_SETTINGS
    same_provider = req.provider == ACTIVE_SETTINGS.provider
    typed_key = (req.api_key or "").strip()
    key_arg: str | None = typed_key or (None if same_provider else "")
    settings = ACTIVE_SETTINGS.with_model(
        provider=req.provider,
        model=req.model,
        api_key=key_arg,
        base_url=req.base_url or "",
        temperature=req.temperature,
    )
    ACTIVE_SETTINGS = settings
    llm = build_llm(settings)
    if req.session_id and req.session_id in SESSIONS:
        SESSIONS[req.session_id].set_llm(settings, llm=llm)
    return _config_payload()


@app.post("/api/session")
def create_session() -> dict[str, Any]:
    session, sid = _get_or_create_session(None)
    return _session_snapshot(session, sid)


@app.get("/api/session/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    return _session_snapshot(SESSIONS[session_id], session_id)


@app.post("/api/session/{session_id}/chat")
async def chat(session_id: str, req: ChatRequest) -> dict[str, Any]:
    text = (req.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="empty message")
    session, sid = _get_or_create_session(session_id)
    response = await anyio.to_thread.run_sync(session.handle, text)
    return _session_snapshot(session, sid, response)


@app.post("/api/session/{session_id}/params")
async def update_params(session_id: str, req: ParamsRequest) -> dict[str, Any]:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    session = SESSIONS[session_id]
    response = await anyio.to_thread.run_sync(session.apply_params, req.patch, req.note)
    return _session_snapshot(session, session_id, response)


@app.get("/api/session/{session_id}/artifact/{ver_dir}/{filepath:path}")
def get_artifact(session_id: str, ver_dir: str, filepath: str) -> FileResponse:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    if not re.match(r"^v\d+$", ver_dir):
        raise HTTPException(status_code=400, detail="invalid version")
    session = SESSIONS[session_id]
    base = (session.session_dir / ver_dir).resolve()
    target = (base / filepath).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="forbidden path") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    media_map = {
        ".glb": "model/gltf-binary",
        ".stl": "model/stl",
        ".step": "application/step",
        ".png": "image/png",
        ".py": "text/x-python",
        ".json": "application/json",
    }
    return FileResponse(target, media_type=media_map.get(target.suffix.lower()))


def _find_free_port(preferred: int = 7860) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


def resolve_port(preferred: int = 7860) -> int:
    env_port = os.environ.get("CADAGENT_PORT") or os.environ.get("GRADIO_SERVER_PORT")
    return int(env_port) if env_port else _find_free_port(preferred)


def create_uvicorn_server(port: int) -> uvicorn.Server:
    SETTINGS.runs_dir.mkdir(parents=True, exist_ok=True)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    return uvicorn.Server(config)


def main() -> None:
    port = resolve_port(7860)
    print(f"[cadagent] FastAPI + Three.js 工作台已启动：http://127.0.0.1:{port}")
    create_uvicorn_server(port).run()


if __name__ == "__main__":
    main()
