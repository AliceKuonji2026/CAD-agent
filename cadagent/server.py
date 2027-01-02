"""FastAPI + Three.js AI-CAD Harness Studio backend."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any

import anyio
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import providers
from .config import Settings, load_settings, normalize_ui_preferences
from .glb import build_highlighted_glb
from .llm import LLMError, build_llm, is_vision_configured
from .motion import bake_motion_sequence, detect_motion_candidates
from .orchestrator import (
    ALLOWED_PATCHES_BY_PART,
    MOUSE_RANGES,
    PARAM_RANGES,
    AgentSession,
    extract_model_parts,
)
from .schemas import AgentResponse, AgentStatus
from .sca_workspace import _safe_workspace_path, list_workspace_files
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


class ChatImagePayload(BaseModel):
    name: str = Field(default="image.png", max_length=128)
    data_url: str = Field(min_length=16, max_length=8_000_000)


class ChatRequest(EditRequest):
    message: str = ""
    operation_id: str | None = Field(default=None, max_length=64)
    images: list[ChatImagePayload] = Field(default_factory=list, max_length=4)


class SteerRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class ResumeRequest(BaseModel):
    run_id: str = Field(pattern=r"^s_\d{8}_\d{6}_[0-9a-f]{6}$")


class ParamsRequest(EditRequest):
    patch: dict[str, float] = Field(default_factory=dict)
    note: str = "Three.js 实时参数调整"
    operation_id: str | None = Field(default=None, max_length=64)


class MotionBakeRequest(BaseModel):
    param: str
    start: float
    end: float
    steps: int = Field(default=36, ge=4, le=96)
    loop: bool | None = None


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
    ui: dict[str, Any] | None = None


class UIPreferencesRequest(BaseModel):
    theme: str | None = None
    grid: str | None = None
    wireframe: bool | None = None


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
        needs_build = not glb.exists()
        if not needs_build:
            try:
                needs_build = b"cadagent-smooth-v2" not in glb.read_bytes()[:512]
            except OSError:
                needs_build = True
        if needs_build and parts_info:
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
        "source": f"/api/session/{sid}/source/v{ver}/parametric_source.zip"
        if vdir and (vdir / "model.py").exists()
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
        "motion_candidates": detect_motion_candidates(
            session.plan.params if session.plan else None,
            part_count=len([p for p in parts if p.get("id") != "__all__"]),
        ),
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
        "input_images": _list_session_input_images(session.session_dir, session.session_id),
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
        "ui": normalize_ui_preferences(ACTIVE_SETTINGS.ui_preferences),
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
    if req.ui is not None:
        settings = settings.with_ui_preferences(req.ui)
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


@app.post("/api/ui/preferences")
def update_ui_preferences(req: UIPreferencesRequest) -> dict[str, Any]:
    global ACTIVE_SETTINGS
    payload = req.model_dump(exclude_none=True)
    ACTIVE_SETTINGS = ACTIVE_SETTINGS.with_ui_preferences(payload)
    if os.environ.get("CADAGENT_API_CONFIG_FILE") or not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            ACTIVE_SETTINGS.save_local_config()
        except OSError:
            pass
    return {"ui": normalize_ui_preferences(ACTIVE_SETTINGS.ui_preferences)}


@app.post("/api/ui/desktop-shortcut")
def create_desktop_shortcut() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": False, "message": "桌面快捷方式仅支持 Windows。"}
    script = Path(__file__).resolve().parent.parent / "scripts" / "create_desktop_shortcut.ps1"
    if not script.is_file():
        return {"ok": False, "message": "未找到快捷方式创建脚本。"}
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        if proc.returncode == 0:
            msg = (proc.stdout or "").strip() or "已在桌面创建 CAD Agent Studio 快捷方式。"
            return {"ok": True, "message": msg}
        return {"ok": False, "message": (proc.stderr or proc.stdout or "创建失败").strip()}
    except Exception as exc:
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}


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


@app.get("/api/history/runs")
def list_history_runs(limit: int = 100) -> dict[str, Any]:
    """Scan local runs_dir for non-empty conversation.jsonl sessions so the UI can auto-import them."""
    runs_dir = ACTIVE_SETTINGS.runs_dir
    if not runs_dir.is_dir():
        return {"runs": []}
    clamped = max(1, min(500, int(limit)))
    parsed: list[dict[str, Any]] = []
    for entry in runs_dir.iterdir():
        if not entry.is_dir() or not re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", entry.name):
            continue
        item = _parse_run_history(entry)
        if item is not None:
            parsed.append(item)
    parsed.sort(key=lambda r: r.get("updated_at", 0), reverse=True)
    return {"runs": parsed[:clamped]}


_SAFE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _resolve_input_image_file(inputs_dir: Path, raw_file: str, sha8: str = "") -> Path | None:
    if not inputs_dir.is_dir():
        return None
    name = Path(raw_file).name if raw_file else ""
    if name:
        cand = inputs_dir / name
        if cand.is_file() and cand.suffix.lower() in _SAFE_IMAGE_EXTS:
            return cand
    if sha8:
        for cand in sorted(inputs_dir.iterdir()):
            if cand.is_file() and cand.suffix.lower() in _SAFE_IMAGE_EXTS and sha8 in cand.name:
                return cand
    return None


def _list_session_input_images(run_dir: Path, run_id: str) -> list[dict[str, str]]:
    inputs_dir = run_dir / "inputs"
    if not inputs_dir.is_dir() or not re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", run_id):
        return []
    out: list[dict[str, str]] = []
    for f in sorted(inputs_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in _SAFE_IMAGE_EXTS:
            out.append({"name": f.name, "file": f.name, "url": f"/api/history/runs/{run_id}/inputs/{f.name}"})
    return out


def _extract_turn_images(run_dir: Path) -> list[list[dict[str, str]]]:
    """Extract per-user-turn reference images from conversation.jsonl with validated input URLs."""
    conv_file = run_dir / "conversation.jsonl"
    inputs_dir = run_dir / "inputs"
    if not conv_file.is_file() or not inputs_dir.is_dir():
        return []
    turns: list[list[dict[str, str]]] = []
    try:
        lines = conv_file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        ev = rec.get("event")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            continue
        if ev == "user":
            turns.append([])
        elif ev == "user_images" and isinstance(payload.get("images"), list):
            if not turns:
                turns.append([])
            refs: list[dict[str, str]] = []
            for item in payload["images"]:
                if not isinstance(item, dict):
                    continue
                raw_path = str(item.get("path") or "")
                sha8 = str(item.get("sha256") or "")
                resolved = _resolve_input_image_file(inputs_dir, raw_path, sha8)
                if resolved is None:
                    continue
                refs.append(
                    {
                        "name": str(item.get("name") or resolved.name),
                        "file": resolved.name,
                        "url": f"/api/history/runs/{run_dir.name}/inputs/{resolved.name}",
                    }
                )
            if refs:
                turns[-1] = refs
    return turns


def _parse_run_history(run_dir: Path) -> dict[str, Any] | None:
    chat_file = run_dir / "chat.json"
    conv_file = run_dir / "conversation.jsonl"
    inputs_dir = run_dir / "inputs"
    messages: list[dict[str, Any]] = []
    chat_meta: dict[str, Any] = {}
    if chat_file.is_file():
        try:
            loaded = json.loads(chat_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("messages"), list):
                chat_meta = loaded
                messages = [dict(m) for m in loaded["messages"] if isinstance(m, dict) and isinstance(m.get("text"), str)]
        except (OSError, ValueError):
            messages = []
    if not messages:
        if not conv_file.is_file():
            return None
        try:
            lines = conv_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None
        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            event = rec.get("event")
            ts_raw = rec.get("ts")
            payload = rec.get("payload")
            if not isinstance(payload, dict) or not isinstance(ts_raw, str):
                continue
            try:
                epoch_ms = int(datetime.fromisoformat(ts_raw).timestamp() * 1000)
            except ValueError:
                continue
            if event == "user_images" and isinstance(payload.get("images"), list):
                refs: list[dict[str, str]] = []
                for item in payload["images"]:
                    if not isinstance(item, dict):
                        continue
                    resolved = _resolve_input_image_file(
                        inputs_dir,
                        str(item.get("path") or ""),
                        str(item.get("sha256") or ""),
                    )
                    if resolved is None:
                        continue
                    refs.append(
                        {
                            "name": str(item.get("name") or resolved.name),
                            "file": resolved.name,
                            "url": f"/api/history/runs/{run_dir.name}/inputs/{resolved.name}",
                        }
                    )
                if refs:
                    for msg in reversed(messages):
                        if msg.get("role") == "user":
                            msg["images"] = refs
                            break
                continue
            if event == "modify" and isinstance(payload.get("patch"), dict):
                changes = [
                    f"{k}={v}"
                    for k, v in payload["patch"].items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                ]
                if changes:
                    messages.append(
                        {
                            "role": "user",
                            "text": f"调整参数 {'、'.join(changes)}",
                            "error": False,
                            "time": epoch_ms,
                        }
                    )
                continue
            if event not in {"user", "agent"}:
                continue
            text = payload.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            error = payload.get("status") == "failed"
            if event == "agent":
                text = re.sub(
                    r"\s*STEP:\s+[^\n]*?model\.step；截图:\s+[^\n]*?viewport\.png",
                    "",
                    text,
                )
                questions = [
                    q.get("text") or q.get("prompt")
                    for q in (payload.get("questions") or [])
                    if isinstance(q, dict) and isinstance(q.get("text") or q.get("prompt"), str)
                ]
                if questions:
                    text += "\n" + "\n".join(f"• {q}" for q in questions)
            if messages and messages[-1]["role"] == event and messages[-1]["text"] == text:
                continue
            messages.append({"role": event, "text": text, "error": bool(error), "time": epoch_ms})
    else:
        # Enrich existing chat.json user messages with validated URLs and backfill older runs from conversation.jsonl.
        turn_imgs = _extract_turn_images(run_dir)
        user_idx = 0
        for msg in messages:
            if msg.get("role") != "user":
                continue
            raw_imgs = msg.get("images")
            if isinstance(raw_imgs, list) and raw_imgs:
                enriched: list[dict[str, str]] = []
                for item in raw_imgs:
                    if not isinstance(item, dict):
                        continue
                    fname = str(item.get("file") or Path(str(item.get("path") or "")).name)
                    resolved = _resolve_input_image_file(inputs_dir, fname)
                    if resolved is None:
                        continue
                    enriched.append(
                        {
                            "name": str(item.get("name") or resolved.name),
                            "file": resolved.name,
                            "url": f"/api/history/runs/{run_dir.name}/inputs/{resolved.name}",
                        }
                    )
                if enriched:
                    msg["images"] = enriched
                else:
                    msg.pop("images", None)
            elif user_idx < len(turn_imgs) and turn_imgs[user_idx]:
                msg["images"] = turn_imgs[user_idx]
            user_idx += 1
    if not messages:
        return None
    has_images = any(isinstance(m.get("images"), list) and bool(m["images"]) for m in messages)
    ver_dirs = sorted(
        (p for p in run_dir.glob("v*") if p.is_dir() and re.fullmatch(r"v\d+", p.name)),
        key=lambda p: int(p.name[1:]),
    )
    has_model = any(
        (vd / name).is_file() and (vd / name).stat().st_size > 0
        for vd in ver_dirs
        for name in ("model.step", "model.stl", "preview.glb")
    )
    part = str(chat_meta.get("part") or "")
    llm_model = str(chat_meta.get("llm_model") or "")
    meta_file = run_dir / "meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                if not part:
                    part = str(meta.get("part") or "")
                versions = meta.get("versions") if isinstance(meta.get("versions"), dict) else {}
                if not llm_model:
                    llm_model = str(versions.get("llm_model") or meta.get("llm_model") or "")
        except (OSError, ValueError):
            pass
    if not part and ver_dirs:
        plan_file = ver_dirs[-1] / "plan.json"
        if plan_file.is_file():
            try:
                plan = json.loads(plan_file.read_text(encoding="utf-8"))
                if isinstance(plan, dict):
                    part = str(plan.get("part") or "")
            except (OSError, ValueError):
                pass
    first_user = next((m.get("text", "") for m in messages if m.get("role") == "user" and m.get("text")), "")
    summary = re.sub(r"\s+", " ", str(first_user)).strip()[:80]
    has_thumb = _find_run_thumbnail(run_dir) is not None
    updated_at = int(messages[-1].get("time") or chat_meta.get("updated_at") or int(run_dir.stat().st_mtime * 1000))
    return {
        "id": run_dir.name,
        "messages": messages,
        "has_model": has_model,
        "version_count": len(ver_dirs),
        "updated_at": updated_at,
        "part": part,
        "summary": summary,
        "llm_model": llm_model,
        "has_images": has_images,
        "thumbnail_url": f"/api/history/runs/{run_dir.name}/thumbnail" if has_thumb else "",
    }


@app.get("/api/history/runs/{run_id}/inputs/{filename}")
def get_history_run_input_image(run_id: str, filename: str) -> FileResponse:
    if not re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", run_id):
        raise HTTPException(status_code=400, detail="invalid run id")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="invalid filename")
    if Path(filename).suffix.lower() not in _SAFE_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="unsupported image type")
    inputs_dir = (ACTIVE_SETTINGS.runs_dir / run_id / "inputs").resolve()
    target = (inputs_dir / filename).resolve()
    try:
        target.relative_to(inputs_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="forbidden path") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="input image not found")
    media_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }
    return FileResponse(target, media_type=media_map.get(target.suffix.lower(), "image/png"))


def _find_run_thumbnail(run_dir: Path) -> Path | None:
    ver_dirs = sorted(
        (p for p in run_dir.glob("v*") if p.is_dir() and re.fullmatch(r"v\d+", p.name)),
        key=lambda p: int(p.name[1:]),
        reverse=True,
    )
    for vd in ver_dirs:
        for name in ("viewport.png", "views_4panel.png"):
            cand = vd / name
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
    return None


@app.get("/api/history/runs/{run_id}/thumbnail")
def get_history_run_thumbnail(run_id: str) -> FileResponse:
    if not re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", run_id):
        raise HTTPException(status_code=400, detail="invalid run id")
    run_dir = ACTIVE_SETTINGS.runs_dir / run_id
    thumb = _find_run_thumbnail(run_dir)
    if thumb is None:
        raise HTTPException(status_code=404, detail="thumbnail not found")
    return FileResponse(thumb, media_type="image/png")


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    for root, _, files in os.walk(path):
        for fname in files:
            try:
                total += (Path(root) / fname).stat().st_size
            except OSError:
                pass
    return total


def _is_empty_run_dir(run_dir: Path) -> bool:
    conv = run_dir / "conversation.jsonl"
    chat = run_dir / "chat.json"
    if chat.is_file() and chat.stat().st_size > 20:
        return False
    if conv.is_file() and conv.stat().st_size > 0:
        return False
    if any(p.is_dir() and re.fullmatch(r"v\d+", p.name) for p in run_dir.glob("v*")):
        return False
    return True


def _reclaimable_targets(runs_dir: Path, active_ids: set[str]) -> tuple[list[Path], list[Path]]:
    """Return (empty_run_dirs, cache_dirs) that are safe to delete."""
    empty_dirs: list[Path] = []
    cache_dirs: list[Path] = []
    if not runs_dir.is_dir():
        return empty_dirs, cache_dirs
    for entry in runs_dir.iterdir():
        if not entry.is_dir() or not re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", entry.name):
            continue
        if entry.name in active_ids:
            continue
        if _is_empty_run_dir(entry):
            empty_dirs.append(entry)
            continue
        live_dir = entry / "live"
        if live_dir.is_dir():
            cache_dirs.append(live_dir)
        for probe_dir in entry.glob("probes_v*"):
            if probe_dir.is_dir():
                cache_dirs.append(probe_dir)
        marimo_cache = entry / "workspace" / "__marimo__"
        if marimo_cache.is_dir():
            cache_dirs.append(marimo_cache)
        diag_cache = entry / ".simplecad" / "diagnostics"
        if diag_cache.is_dir():
            cache_dirs.append(diag_cache)
    return empty_dirs, cache_dirs


def get_runs_storage_stats(runs_dir: Path, active_ids: set[str] | None = None) -> dict[str, Any]:
    active = active_ids or set()
    total_bytes = _dir_size_bytes(runs_dir)
    run_count = 0
    if runs_dir.is_dir():
        run_count = sum(
            1
            for entry in runs_dir.iterdir()
            if entry.is_dir() and re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", entry.name)
        )
    empty_dirs, cache_dirs = _reclaimable_targets(runs_dir, active)
    reclaimable_bytes = sum(_dir_size_bytes(p) for p in empty_dirs) + sum(_dir_size_bytes(p) for p in cache_dirs)
    return {
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 1),
        "run_count": run_count,
        "empty_dir_count": len(empty_dirs),
        "cache_dir_count": len(cache_dirs),
        "reclaimable_bytes": reclaimable_bytes,
        "reclaimable_mb": round(reclaimable_bytes / (1024 * 1024), 1),
    }


def cleanup_runs_storage(runs_dir: Path, active_ids: set[str] | None = None) -> dict[str, Any]:
    active = active_ids or set()
    before = get_runs_storage_stats(runs_dir, active)
    empty_dirs, cache_dirs = _reclaimable_targets(runs_dir, active)
    removed_empty = 0
    removed_cache = 0
    for target in cache_dirs:
        try:
            shutil.rmtree(target)
            removed_cache += 1
        except OSError:
            pass
    for target in empty_dirs:
        try:
            shutil.rmtree(target)
            removed_empty += 1
        except OSError:
            pass
    after = get_runs_storage_stats(runs_dir, active)
    freed_bytes = max(0, before["total_bytes"] - after["total_bytes"])
    return {
        "removed_empty_dirs": removed_empty,
        "removed_cache_dirs": removed_cache,
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024 * 1024), 1),
        "before": before,
        "after": after,
    }


def _active_run_ids() -> set[str]:
    with SESSIONS_LOCK:
        return {s.session_id for s in SESSIONS.values() if getattr(s, "session_id", None)}


@app.get("/api/runs/stats")
def runs_stats() -> dict[str, Any]:
    return get_runs_storage_stats(ACTIVE_SETTINGS.runs_dir, _active_run_ids())


@app.post("/api/runs/cleanup")
def runs_cleanup() -> dict[str, Any]:
    return cleanup_runs_storage(ACTIVE_SETTINGS.runs_dir, _active_run_ids())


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
    data = session.read_progress()
    if data.get("live_preview_rev", 0) > 0 and (session.session_dir / "live" / "live_preview.glb").is_file():
        data["live_model_url"] = f"/api/session/{session_id}/live/live_preview.glb"
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@app.post("/api/session/{session_id}/steer")
async def steer_session(session_id: str, req: SteerRequest) -> dict[str, Any]:
    session = SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    try:
        entry = session.queue_steering(req.message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail="当前没有正在执行的建模任务，请直接发送新消息。") from exc
    return {"ok": True, "queued": entry}


@app.get("/api/session/{session_id}/workspace/{filepath:path}")
def get_workspace_file(session_id: str, filepath: str) -> JSONResponse:
    session = SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    ws_dir = (session.session_dir / "workspace").resolve()
    try:
        target = _safe_workspace_path(ws_dir, filepath)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="forbidden workspace path") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="workspace file not found")
    rel_posix = target.relative_to(ws_dir).as_posix()
    text = target.read_text(encoding="utf-8", errors="replace")
    return JSONResponse(
        {"path": rel_posix, "content": text, "size": target.stat().st_size},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/session/{session_id}/live/{filepath:path}")
def get_live_preview_file(session_id: str, filepath: str) -> FileResponse:
    session = SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    base = (session.session_dir / "live").resolve()
    target = (base / filepath).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="forbidden path") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="live preview file not found")
    media_map = {
        ".glb": "model/gltf-binary",
        ".stl": "model/stl",
        ".json": "application/json",
    }
    return FileResponse(
        target,
        media_type=media_map.get(target.suffix.lower()),
        headers={"Cache-Control": "no-store"},
    )


def _save_chat_images(session_dir: Path, images: list[ChatImagePayload]) -> list[tuple[Path, str]]:
    if not images:
        return []
    inputs_dir = session_dir / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    existing = sum(1 for p in inputs_dir.iterdir() if p.is_file() and p.suffix.lower() in _SAFE_IMAGE_EXTS)
    saved: list[tuple[Path, str]] = []
    for idx, item in enumerate(images[:4], start=1):
        m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+)$", item.data_url.strip(), re.I)
        if not m:
            raise HTTPException(status_code=400, detail=f"参考图 {item.name} 格式无效，仅支持 PNG/JPEG/WEBP。")
        fmt = m.group(1).lower()
        ext = ".jpg" if fmt == "jpeg" else f".{fmt}"
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"参考图 {item.name} 解码失败。") from exc
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=400, detail=f"参考图 {item.name} 大小需在 5MB 以内。")
        sha8 = hashlib.sha256(raw).hexdigest()[:8]
        target = inputs_dir / f"img_{existing + idx}_{sha8}{ext}"
        if not target.exists():
            target.write_bytes(raw)
        saved.append((target, str(item.name or target.name)))
    return saved


@app.post("/api/session/{session_id}/chat")
async def chat(session_id: str, req: ChatRequest) -> dict[str, Any]:
    text = (req.message or "").strip()
    if not text and not req.images:
        raise HTTPException(status_code=400, detail="empty message")
    if not text and req.images:
        text = "请根据上传的参考图创建对应的三维参数化 CAD 模型。"
    session, sid = _get_or_create_session(session_id)
    saved_images = _save_chat_images(session.session_dir, req.images)

    def respond() -> dict[str, Any]:
        with session.lock, session.track_operation(req.operation_id, "received"):
            _check_edit_version(session, req)
            with session.append_build():
                response = session.handle(text, images=saved_images) if saved_images else session.handle(text)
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


@app.post("/api/session/{session_id}/motion/bake")
async def bake_motion(session_id: str, req: MotionBakeRequest) -> dict[str, Any]:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    session = SESSIONS[session_id]

    def run_bake() -> dict[str, Any]:
        with session.lock:
            if session.plan is None:
                raise HTTPException(status_code=400, detail="当前会话还没有可驱动的模型。")
            ver = session.version or latest_version(session)
            if ver <= 0:
                raise HTTPException(status_code=400, detail="当前版本没有可驱动的几何产物。")
            run_dir = session.session_dir / f"v{ver}"
            if not run_dir.exists():
                raise HTTPException(status_code=404, detail="未找到当前版本目录。")
            try:
                result = bake_motion_sequence(
                    session.plan,
                    session.session_dir,
                    run_dir,
                    param=req.param,
                    start=req.start,
                    end=req.end,
                    steps=req.steps,
                    loop=req.loop,
                    timeout_s=max(session.settings.timeout_s, 120),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if result.get("mode") == "mesh":
                result["frame_urls"] = [
                    f"/api/session/{session_id}/motion/{rel}"
                    for rel in (result.get("frame_files") or [])
                ]
            result["version"] = ver
            return result

    return await anyio.to_thread.run_sync(run_bake)


@app.get("/api/session/{session_id}/motion/{rel_path:path}")
def get_motion_frame(session_id: str, rel_path: str) -> FileResponse:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    session = SESSIONS[session_id]
    ver = session.version or latest_version(session)
    base = (session.session_dir / f"v{ver}" / "motion").resolve()
    target = (base / rel_path).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="forbidden path") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="motion frame not found")
    return FileResponse(target, media_type="model/gltf-binary")


@app.get("/api/session/{session_id}/source/{ver_dir}/parametric_source.zip")
def download_parametric_source_zip(session_id: str, ver_dir: str) -> Response:
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="session not found")
    if not re.match(r"^v\d+$", ver_dir):
        raise HTTPException(status_code=400, detail="invalid version")
    session = SESSIONS[session_id]
    vdir = (session.session_dir / ver_dir).resolve()
    if not (vdir / "model.py").is_file():
        raise HTTPException(status_code=404, detail="model.py not found")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in ("model.py", "params.json", "plan.json", "validation.json", "metrics.json"):
            fpath = vdir / fname
            if fpath.is_file():
                zf.write(fpath, arcname=fname)
        ws_dir = vdir / "workspace"
        if ws_dir.is_dir():
            for item in sorted(ws_dir.rglob("*.py")):
                rel = item.relative_to(ws_dir)
                if any(part.startswith(".") or part in {"__pycache__", "__marimo__"} for part in rel.parts):
                    continue
                zf.write(item, arcname=f"workspace/{rel.as_posix()}")
        readme = (
            "CAD Agent Studio 参数化源码独立重建说明\n"
            "====================================\n\n"
            "1. 在已安装 simplecadapi 的 Python 环境中解压本压缩包。\n"
            "2. 修改 model.py 顶部 P 字典中的参数值即可调整模型尺寸或姿态。\n"
            "3. 运行：python model.py\n"
            "4. 将在当前目录独立生成 model.step 与 model.stl（无需安装 cadagent 仓库）。\n"
        )
        zf.writestr("README_REBUILD.txt", readme.encode("utf-8"))
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{session.session_id}_{ver_dir}_source.zip"'},
    )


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
    kwargs: dict[str, Any] = {"host": "127.0.0.1", "port": port, "log_level": "warning"}
    if sys.stderr is None or not getattr(sys.stderr, "isatty", lambda: False)():
        kwargs["log_config"] = None
    config = uvicorn.Config(app, **kwargs)
    return uvicorn.Server(config)


def main() -> None:
    port = resolve_port(7860)
    print(f"[cadagent] FastAPI + Three.js 工作台已启动：http://127.0.0.1:{port}")
    create_uvicorn_server(port).run()


if __name__ == "__main__":
    main()
