"""FastAPI + Three.js AI-CAD Harness Studio backend."""

from __future__ import annotations

import json
import os
import re
import socket
import uuid
from pathlib import Path
from threading import Lock
from typing import Any

import anyio
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import providers
from .config import Settings, load_settings
from .glb import build_highlighted_glb
from .llm import LLMError, build_llm, is_vision_configured
from .orchestrator import (
    ALLOWED_PATCHES_BY_PART,
    MOUSE_RANGES,
    PARAM_RANGES,
    AgentSession,
    extract_model_parts,
)
from .schemas import AgentResponse, AgentStatus
from .sca_workspace import list_workspace_files
from .studio_versions import StudioSession, context_path, latest_version, select_version

_DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"
_ENV_STATIC_DIR = os.environ.get("CADAGENT_STATIC_DIR", "").strip()
STATIC_DIR = (
    Path(_ENV_STATIC_DIR).resolve()
    if _ENV_STATIC_DIR and Path(_ENV_STATIC_DIR).exists()
    else _DEFAULT_STATIC_DIR
)

SETTINGS = load_settings()
ACTIVE_SETTINGS: Settings = SETTINGS
SESSIONS: dict[str, StudioSession] = {}
SESSIONS_LOCK = Lock()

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


class EditRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=0)


class ChatRequest(EditRequest):
    message: str
    operation_id: str | None = Field(default=None, max_length=64)


class ResumeRequest(BaseModel):
    run_id: str = Field(pattern=r"^s_\d{8}_\d{6}_[0-9a-f]{6}$")


class ParamsRequest(EditRequest):
    patch: dict[str, float] = Field(default_factory=dict)
    note: str = "Three.js 实时参数调整"
    operation_id: str | None = Field(default=None, max_length=64)


class ModelConfigRequest(BaseModel):
    provider: str
    model: str = ""
    api_key: str | None = None
    base_url: str = ""
    temperature: float = 0.2
    session_id: str | None = None
    task: str = "modeling"
    vision: dict[str, Any] | None = None
    clarify: dict[str, Any] | None = None


def _get_or_create_session(session_id: str | None = None) -> tuple[StudioSession, str]:
    with SESSIONS_LOCK:
        if session_id and session_id in SESSIONS:
            return SESSIONS[session_id], session_id
        sid = uuid.uuid4().hex
        SESSIONS[sid] = StudioSession(settings=ACTIVE_SETTINGS, llm=build_llm(ACTIVE_SETTINGS))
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


def _read_record(path: Path) -> dict[str, Any]:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_metrics(run_dir: Path | None) -> dict[str, Any]:
    return _read_record(run_dir / "metrics.json") if run_dir else {}


def _comparison_versions(session: AgentSession, sid: str) -> list[dict[str, Any]]:
    """List saved previews in build order without rebuilding historical geometry."""
    versions = []
    for number in range(1, latest_version(session) + 1):
        folder = session.session_dir / f"v{number}"
        preview = next((path for path in (folder / "preview.glb", folder / "model.stl")
                        if path.is_file() and path.stat().st_size), None)
        if not preview:
            continue
        # Repairs may leave a mesh on disk even though validation failed.
        validation = folder / "validation.json"
        if validation.exists() and _read_record(validation).get("passed") is not True:
            continue
        plan = _read_record(folder / "plan.json")
        params = plan.get("params")
        if not isinstance(params, dict):
            params = _read_record(folder / "params.json")
        versions.append({
            "version": number,
            "editable": bool(plan.get("part") and isinstance(plan.get("params"), dict)),
            "parent_version": _read_record(context_path(session, number)).get("parent_version"),
            "model_url": f"/api/session/{sid}/artifact/v{number}/{preview.name}",
            "summary": str(plan.get("summary") or "")[:120],
            "params": {k: v for k, v in params.items() if type(v) in (int, float)},
        })
    return versions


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
    versions = _comparison_versions(session, sid)
    previous = next((row for row in reversed(versions) if row["version"] < ver), None)
    prev_ver = previous["version"] if previous else 0
    if previous and previous["model_url"].endswith(".stl"):
        previous["model_url"] = _version_model_url(session, sid, prev_ver) or previous["model_url"]
    prev_model_url = previous["model_url"] if previous else None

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
        "scadpkg": f"/api/session/{sid}/artifact/v{ver}/model.scadpkg"
        if vdir and (vdir / "model.scadpkg").exists()
        else None,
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
        "latest_version": latest_version(session),
        "versions": versions,
        "prev_version": prev_ver,
        "repair_count": session.repair_count,
        "status": response.status.value if response else (
            "failed" if session.last_failed else "model_ready" if session.plan
            else "need_clarification" if session.pending_questions else "idle"
        ),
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
        "workspace_files": list_workspace_files(session.session_dir / "workspace"),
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
            "step_schema": metrics.get("step_schema"),
            "interference_pairs": (metrics.get("assembly_diagnostics") or {}).get("interference_pairs", []),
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
        saved_entry = ACTIVE_SETTINGS.provider_configs.get(key, {})
        has_env_key = bool(
            (ACTIVE_SETTINGS.provider == key and ACTIVE_SETTINGS.api_key)
            or saved_entry.get("api_key")
            or p.configured_key(ACTIVE_SETTINGS.api_keys)
        )
        presets.append(
            {
                "key": key,
                "label": p.label,
                "base_url": p.base_url,
                "default_model": p.default_model,
                "models": list(p.models),
                "needs_key": p.needs_key,
                "codex_cli": p.codex_cli,
                "api_key_env": p.api_key_env,
                "api_key_fallback_env": p.api_key_fallback_env,
                "has_env_key": has_env_key,
                "saved_base_url": saved_entry.get("base_url", ""),
                "saved_model": saved_entry.get("model", ""),
                "note": p.note,
            }
        )
    vision_eff = ACTIVE_SETTINGS.for_task("vision")
    clarify_eff = ACTIVE_SETTINGS.for_task("clarify")
    return {
        "provider": ACTIVE_SETTINGS.provider,
        "label": ACTIVE_SETTINGS.preset.label,
        "model": ACTIVE_SETTINGS.model,
        "base_url": ACTIVE_SETTINGS.base_url,
        "temperature": ACTIVE_SETTINGS.temperature,
        "using_mock": ACTIVE_SETTINGS.using_mock,
        "vision_enabled": is_vision_configured(ACTIVE_SETTINGS),
        "vision_model": (
            ACTIVE_SETTINGS.vision_model
            or (ACTIVE_SETTINGS.model if is_vision_configured(ACTIVE_SETTINGS) else "")
        ),
        "tasks": {
            "modeling": {
                "enabled": True,
                "provider": ACTIVE_SETTINGS.provider,
                "model": ACTIVE_SETTINGS.model,
                "base_url": ACTIVE_SETTINGS.base_url,
                "has_key": bool(ACTIVE_SETTINGS.api_key),
                "temperature": ACTIVE_SETTINGS.temperature,
            },
            "vision": {
                "enabled": bool(ACTIVE_SETTINGS.vision_provider or ACTIVE_SETTINGS.vision_model),
                "provider": ACTIVE_SETTINGS.vision_provider or ACTIVE_SETTINGS.provider,
                "model": ACTIVE_SETTINGS.vision_model or ACTIVE_SETTINGS.model,
                "base_url": vision_eff.base_url,
                "has_key": bool(vision_eff.api_key),
            },
            "clarify": {
                "enabled": bool(ACTIVE_SETTINGS.clarify_provider),
                "provider": ACTIVE_SETTINGS.clarify_provider or ACTIVE_SETTINGS.provider,
                "model": ACTIVE_SETTINGS.clarify_model or ACTIVE_SETTINGS.model,
                "base_url": clarify_eff.base_url,
                "has_key": bool(clarify_eff.api_key),
            },
        },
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


def _requested_model_settings(req: ModelConfigRequest) -> Settings:
    return ACTIVE_SETTINGS.with_model(
        provider=req.provider,
        model=req.model,
        api_key=(req.api_key or "").strip() or None,
        base_url=req.base_url or "",
        temperature=req.temperature,
    )


@app.post("/api/model/test")
async def test_model(req: ModelConfigRequest) -> dict[str, Any]:
    settings = _requested_model_settings(req)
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
    except LLMError as exc:
        return {"ok": False, "using_mock": False, "message": str(exc)}
    except Exception as exc:
        return {"ok": False, "using_mock": False, "message": f"{type(exc).__name__}: {exc}"}


@app.post("/api/model/apply")
def apply_model(req: ModelConfigRequest) -> dict[str, Any]:
    global ACTIVE_SETTINGS
    settings = _requested_model_settings(req)
    if req.vision is not None or req.clarify is not None:
        settings = settings.with_task_configs(vision=req.vision, clarify=req.clarify)
    if settings.preset.codex_cli and settings.preset.needs_key and not settings.api_key:
        raise HTTPException(status_code=422, detail=providers.CODEX_KEY_REQUIRED)
    ACTIVE_SETTINGS = settings
    if os.environ.get("CADAGENT_API_CONFIG_FILE") or not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            ACTIVE_SETTINGS.save_local_config()
        except OSError:
            pass
    llm = build_llm(settings)
    if req.session_id and req.session_id in SESSIONS:
        session = SESSIONS[req.session_id]
        with session.lock:
            session.set_llm(settings, llm=llm)
    return _config_payload()


@app.post("/api/session")
def create_session() -> dict[str, Any]:
    session, sid = _get_or_create_session(None)
    return _session_snapshot(session, sid)


@app.get("/api/session/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    session = SESSIONS[session_id]
    with session.lock:
        return _session_snapshot(session, session_id)


@app.post("/api/session/resume")
def resume_session(req: ResumeRequest) -> dict[str, Any]:
    with SESSIONS_LOCK:
        active = next(((sid, session) for sid, session in SESSIONS.items() if session.session_id == req.run_id), None)
        if active is None:
            try:
                session = StudioSession(settings=ACTIVE_SETTINGS, saved_run=req.run_id)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail="本地找不到这次建模的会话文件。") from exc
            except (KeyError, TypeError, ValueError, OSError) as exc:
                raise HTTPException(status_code=409, detail="会话文件无法读取。") from exc
            sid = uuid.uuid4().hex
            SESSIONS[sid] = session
        else:
            sid, session = active
    with session.lock:
        return _session_snapshot(session, sid)


def _check_edit_version(session: AgentSession, req: EditRequest) -> None:
    if req.expected_version is not None and session.version != req.expected_version:
        raise HTTPException(status_code=409, detail="这个会话已在其他窗口切换版本，请重新打开聊天记录。")


@app.post("/api/session/{session_id}/versions/{version}/edit")
def edit_saved_version(session_id: str, version: int, req: EditRequest) -> dict[str, Any]:
    session = SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="请先从聊天记录打开会话。")
    with session.lock:
        _check_edit_version(session, req)
        item = next((v for v in _comparison_versions(session, session_id) if v["version"] == version), None)
        if not item:
            raise HTTPException(status_code=404, detail="该版本没有可用的模型。")
        if not item["editable"]:
            raise HTTPException(status_code=409, detail="缺少建模方案，该版本仅可预览。")
        if session.version != version:
            try:
                select_version(session, version)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise HTTPException(status_code=409, detail="无法读取或保存这个版本，请检查会话文件。") from exc
        return _session_snapshot(session, session_id)


@app.get("/api/session/{session_id}/progress")
async def get_session_progress(session_id: str) -> JSONResponse:
    session = SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    return JSONResponse(session.read_progress(), headers={"Cache-Control": "no-store"})


@app.post("/api/session/{session_id}/chat")
async def chat(session_id: str, req: ChatRequest) -> dict[str, Any]:
    text = (req.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="empty message")
    session, sid = _get_or_create_session(session_id)

    def respond() -> dict[str, Any]:
        with session.lock, session.track_operation(req.operation_id, "received"):
            _check_edit_version(session, req)
            with session.append_build():
                response = session.handle(text)
            if response.status == AgentStatus.MODEL_READY:
                session.set_stage("preview")
            return _session_snapshot(session, sid, response)

    return await anyio.to_thread.run_sync(respond)


@app.post("/api/session/{session_id}/params")
async def update_params(session_id: str, req: ParamsRequest) -> dict[str, Any]:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    session = SESSIONS[session_id]

    def respond() -> dict[str, Any]:
        with session.lock, session.track_operation(req.operation_id, "modify_params"):
            _check_edit_version(session, req)
            with session.append_build():
                response = session.apply_params(req.patch, req.note)
            if response.status == AgentStatus.MODEL_READY:
                session.set_stage("preview")
            return _session_snapshot(session, session_id, response)

    return await anyio.to_thread.run_sync(respond)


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
        ".scadpkg": "application/octet-stream",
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
