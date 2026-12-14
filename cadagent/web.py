"""Gradio web frontend: simultaneous 3D viewport, model component table, and live parameter sliders."""

from __future__ import annotations

import html
import json
import re
import struct
import uuid
from pathlib import Path
from typing import Any

import numpy as np

try:
    import gradio as gr
except ImportError as exc:  # pragma: no cover - only hit without the ui extra
    raise SystemExit('缺少 UI 依赖，请先运行：pip install -e ".[ui]"') from exc

from . import providers
from .config import Settings, load_settings
from .llm import build_llm
from .orchestrator import (
    ALLOWED_PATCHES_BY_PART,
    MOUSE_RANGES,
    PARAM_RANGES,
    AgentSession,
    extract_model_parts,
)
from .schemas import AgentResponse, AgentStatus

SETTINGS = load_settings()
ACTIVE_SETTINGS: Settings = SETTINGS
LLM = build_llm(SETTINGS)
SESSIONS: dict[str, AgentSession] = {}

MAX_PARAM_SLIDERS = 12

THEME = gr.themes.Soft(
    primary_hue="blue",
    secondary_hue="slate",
    neutral_hue="slate",
    radius_size="md",
    font=["Inter", "ui-sans-serif", "system-ui", "Segoe UI", "PingFang SC", "sans-serif"],
)

CSS = """
.gradio-container {
  background: #f1f5f9 !important;
  max-width: 1580px !important;
  margin: 0 auto !important;
  padding-top: 10px !important;
}
.cg-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
  margin-bottom: 10px;
}
.cg-brand { display: flex; align-items: baseline; gap: 10px; }
.cg-brand h1 { margin: 0; font-size: 18px; font-weight: 700; color: #0f172a; }
.cg-brand span { font-size: 12.5px; color: #64748b; }
.cg-topbar-right { display: flex; align-items: center; gap: 8px; }
.cg-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #334155;
  white-space: nowrap;
}
.cg-pill.live { background: #ecfdf5; border-color: #a7f3d0; color: #065f46; }
.cg-pill.mock { background: #fffbeb; border-color: #fde68a; color: #92400e; }
.cg-panel {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 10px 12px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
}
.cg-chat {
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  --background-fill-primary: #ffffff;
  --background-fill-secondary: #f8fafc;
  --block-background-fill: #ffffff;
  --body-text-color: #0f172a;
  --body-text-color-subdued: #64748b;
  --border-color-primary: #e2e8f0;
  --color-accent: #2563eb;
  --color-accent-soft: #eff6ff;
}
.cg-chat .bubble-wrap,
.cg-chat .panel-wrap { background: #ffffff !important; }
.cg-status {
  font-size: 12px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 6px 10px;
  font-variant-numeric: tabular-nums;
}
.cg-model-hint {
  font-size: 12.5px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 8px 12px;
}
.cg-table table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.cg-table th, .cg-table td {
  padding: 5px 8px;
  border-bottom: 1px solid #e2e8f0;
  text-align: left;
}
.cg-table th { color: #64748b; font-weight: 600; background: #f8fafc; }
.cg-section-title {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  margin: 2px 0 6px;
}
.cg-primary button { font-weight: 600; }
"""

FORCE_LIGHT_JS = """
() => {
  const setLight = () => {
    document.documentElement.classList.remove('dark');
    if (document.body) document.body.classList.remove('dark');
    document.documentElement.style.colorScheme = 'light';
  };
  setLight();
  const url = new URL(window.location.href);
  if (url.searchParams.get('__theme') !== 'light') {
    url.searchParams.set('__theme', 'light');
    window.location.replace(url.toString());
    return;
  }
  new MutationObserver(setLight).observe(document.documentElement, {
    attributes: true, attributeFilter: ['class'],
  });
}
"""


def _new_session() -> AgentSession:
    return AgentSession(settings=ACTIVE_SETTINGS, llm=build_llm(ACTIVE_SETTINGS))


def _session_for(session_id: str | None) -> tuple[AgentSession, str]:
    if session_id and session_id in SESSIONS:
        return SESSIONS[session_id], session_id
    session_id = uuid.uuid4().hex
    SESSIONS[session_id] = _new_session()
    return SESSIONS[session_id], session_id


def _llm_label(settings: Settings) -> str:
    if settings.using_mock:
        return "Mock（离线规则）"
    return f"{settings.preset.label} · {settings.model}"


def _fallback_reason(llm: Any) -> str:
    return str(getattr(llm, "fallback_reason", "") or "")


def _topbar_html(settings: Settings) -> str:
    tone = "mock" if settings.using_mock else "live"
    mode = "离线" if settings.using_mock else ("JSON" if settings.preset.json_mode else "Compat")
    return f"""
<div class="cg-topbar">
  <div class="cg-brand">
    <h1>CAD Agent</h1>
    <span>自然语言参数化建模工作台</span>
  </div>
  <div class="cg-topbar-right">
    <span class="cg-pill {tone}">● {html.escape(_llm_label(settings))}</span>
    <span class="cg-pill">{html.escape(mode)}</span>
  </div>
</div>
"""


def _model_hint(settings: Settings, llm: Any | None = None) -> str:
    if settings.using_mock:
        reason = _fallback_reason(llm) if llm is not None else ""
        return "⚠️ " + (reason or "当前使用 MockLLM（离线规则），无需 API Key。")
    note = settings.preset.note
    return (
        f"✅ 已配置 **{settings.preset.label}** · `{html.escape(settings.model)}`"
        f" — {html.escape(settings.base_url)}"
        + (f"\n\n{note}" if note else "")
    )


def _assistant_text(response: AgentResponse) -> str:
    parts = [response.message]
    if response.questions:
        parts.append("\n".join(f"- {question.text}" for question in response.questions))
    if response.validation and not response.validation.passed:
        parts.append(
            "校验失败：\n"
            + "\n".join(f"- {failure.message}" for failure in response.validation.failures[:3])
        )
    return "\n\n".join(part for part in parts if part)


def _status_markdown(response: AgentResponse, session: AgentSession) -> str:
    parts = [f"**模式**：`{_llm_label(session.settings)}`"]
    if response.plan:
        parts.append(f"**零件**：`{response.plan.part}`")
    parts.append(f"**版本**：v{response.version}（修复 {response.repair_count} 次）")
    if response.validation:
        mark = "✅ 通过" if response.validation.passed else "❌ 未通过"
        parts.append(
            f"**校验**：{mark}（{len(response.validation.checks)} 项 · {response.validation.runtime_ms} ms）"
        )
    reason = _fallback_reason(session.llm)
    line = " ｜ ".join(parts)
    if session.settings.using_mock and reason:
        line += f"\n\n> ⚠️ {reason}"
    return line


def _validation_summary_md(response: AgentResponse, session: AgentSession) -> str:
    if not response.validation:
        return "尚未运行建模校验。"
    report = response.validation
    badge = "✅ 全部通过" if report.passed else "❌ 存在未通过项"
    lines = [
        f"### {badge}（v{response.version} · {report.runtime_ms} ms）",
        "",
        "| 检查项 | 类型 | 期望值 | 实测值 | 容差 | 结果 |",
        "|---|---|---|---|---|---|",
    ]
    for c in report.checks:
        exp = f"{c.expected:.3g}" if isinstance(c.expected, float) else str(c.expected)
        act = f"{c.actual:.3f}" if isinstance(c.actual, float) else str(c.actual)
        tol = f"±{c.tol:g}{c.unit or ''}" if c.tol is not None else "—"
        ok = "✅" if c.ok else "❌"
        lines.append(f"| `{c.id}` | {c.kind} | {exp} | {act} | {tol} | {ok} |")
    if response.plan and response.plan.assumptions:
        lines.append("\n**假设与说明**\n" + "\n".join(f"- {a}" for a in response.plan.assumptions))
    if session.last_error_log:
        lines.append("\n**最近执行日志（stderr）**\n```text\n" + session.last_error_log[-1200:] + "\n```")
    return "\n".join(lines)


def _read_metrics(artifacts_log_dir: str | None) -> dict[str, Any]:
    if not artifacts_log_dir:
        return {}
    path = Path(artifacts_log_dir) / "metrics.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _param_range(part: str, key: str, value: float) -> tuple[float, float, float]:
    known = (
        ALLOWED_PATCHES_BY_PART.get(part, {}).get(key)
        or (PARAM_RANGES.get(key) if part == "phone_stand" else None)
        or (MOUSE_RANGES.get(key) if part == "mouse" else None)
    )
    if known:
        lo, hi = known
        step = 0.5 if (hi - lo) <= 30 else 1.0
        return lo, hi, step
    if value <= 0:
        return min(value * 2.0, -10.0), max(abs(value) * 2.0, 20.0), 0.5
    lo = 0.0 if key in {"notch_w", "slot_w", "fillet_r", "chamfer_d"} else round(max(0.5, value * 0.2), 1)
    hi = round(max(value * 2.5, value + 20.0), 1)
    step = 0.5 if hi <= 30 else 1.0
    return lo, hi, step


def _slider_updates_for_keys(
    plan_part: str,
    plan_params: dict[str, Any],
    keys: list[str],
    selected_label: str,
) -> tuple[list[str], list[Any], Any]:
    active = [
        (k, float(plan_params[k]))
        for k in keys
        if k in plan_params and isinstance(plan_params[k], (int, float)) and not isinstance(plan_params[k], bool)
    ][:MAX_PARAM_SLIDERS]
    active_keys = [k for k, _ in active]
    updates: list[Any] = []
    for idx in range(MAX_PARAM_SLIDERS):
        if idx < len(active):
            key, val = active[idx]
            lo, hi, step = _param_range(plan_part, key, val)
            lo = min(lo, val)
            hi = max(hi, val)
            updates.append(
                gr.update(
                    label=key,
                    minimum=lo,
                    maximum=hi,
                    step=step,
                    value=val,
                    visible=True,
                    interactive=True,
                )
            )
        else:
            updates.append(gr.update(visible=False))
    if not active_keys:
        hint = "该部件暂无可调数值参数；请选择其他部件或「整体模型」。"
    else:
        hint = f"当前选中：**{selected_label}**（拖动滑条松手后自动实时重建，共 {len(active_keys)} 项）"
    return active_keys, updates, gr.update(value=hint)


def _parts_dataframe_rows(parts: list[dict[str, Any]]) -> list[list[str]]:
    return [
        [
            str(p["name"]),
            str(p["kind"]),
            str(p["op"]),
            ", ".join(p["params"][:5]) + ("…" if len(p["params"]) > 5 else ""),
        ]
        for p in parts
    ]


def _read_stl_triangles(path: Path) -> tuple[np.ndarray, np.ndarray]:
    data = path.read_bytes()
    if data[:5].lower() == b"solid" and b"facet normal" in data[:512]:
        text = data.decode("utf-8", errors="replace")
        normals: list[list[float]] = []
        verts: list[list[float]] = []
        cur_n = [0.0, 0.0, 1.0]
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("facet normal"):
                parts = s.split()
                if len(parts) >= 5:
                    cur_n = [float(parts[2]), float(parts[3]), float(parts[4])]
            elif s.startswith("vertex"):
                parts = s.split()
                if len(parts) >= 4:
                    verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
                    normals.append(cur_n)
        if not verts:
            return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.float32)
        return np.array(verts, dtype=np.float32), np.array(normals, dtype=np.float32)

    if len(data) < 84:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.float32)
    n_tri = struct.unpack_from("<I", data, 80)[0]
    dt = np.dtype([
        ("normal", "<f4", (3,)),
        ("v0", "<f4", (3,)),
        ("v1", "<f4", (3,)),
        ("v2", "<f4", (3,)),
        ("attr", "<u2"),
    ])
    arr = np.frombuffer(data, dtype=dt, count=n_tri, offset=84)
    pos = np.stack([arr["v0"], arr["v1"], arr["v2"]], axis=1).reshape(-1, 3).astype(np.float32)
    nrm = np.repeat(arr["normal"], 3, axis=0).astype(np.float32)
    return pos, nrm


def _build_highlighted_glb(
    part_stls: list[tuple[str, Path, list[float] | None]],
    selected_id: str,
    out_glb: Path,
) -> Path | None:
    """Combine per-part STLs into one GLB with real part colors and selection highlight."""
    bin_chunks: list[bytes] = []
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = [
        {
            "name": "default",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.72, 0.77, 0.85, 1.0],
                "metallicFactor": 0.25,
                "roughnessFactor": 0.45,
            },
        },
        {
            "name": "dimmed",
            "alphaMode": "BLEND",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.75, 0.78, 0.84, 0.30],
                "metallicFactor": 0.1,
                "roughnessFactor": 0.7,
            },
        },
        {
            "name": "highlight",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.15, 0.48, 0.98, 1.0],
                "metallicFactor": 0.3,
                "roughnessFactor": 0.3,
            },
        },
    ]
    byte_offset = 0

    for pid, stl_path, color in part_stls:
        if not stl_path.exists():
            continue
        pos, nrm = _read_stl_triangles(stl_path)
        if len(pos) == 0:
            continue
        pos_bytes = pos.tobytes()
        nrm_bytes = nrm.tobytes()

        bv_pos = len(buffer_views)
        buffer_views.append(
            {"buffer": 0, "byteOffset": byte_offset, "byteLength": len(pos_bytes), "target": 34962}
        )
        bin_chunks.append(pos_bytes)
        byte_offset += len(pos_bytes)

        bv_nrm = len(buffer_views)
        buffer_views.append(
            {"buffer": 0, "byteOffset": byte_offset, "byteLength": len(nrm_bytes), "target": 34962}
        )
        bin_chunks.append(nrm_bytes)
        byte_offset += len(nrm_bytes)

        acc_pos = len(accessors)
        accessors.append(
            {
                "bufferView": bv_pos,
                "componentType": 5126,
                "count": len(pos),
                "type": "VEC3",
                "min": pos.min(axis=0).tolist(),
                "max": pos.max(axis=0).tolist(),
            }
        )
        acc_nrm = len(accessors)
        accessors.append(
            {"bufferView": bv_nrm, "componentType": 5126, "count": len(nrm), "type": "VEC3"}
        )

        if selected_id == "__all__":
            if color and len(color) == 3:
                mat_idx = len(materials)
                materials.append(
                    {
                        "name": f"part_{pid}",
                        "pbrMetallicRoughness": {
                            "baseColorFactor": [float(color[0]), float(color[1]), float(color[2]), 1.0],
                            "metallicFactor": 0.25,
                            "roughnessFactor": 0.4,
                        },
                    }
                )
            else:
                mat_idx = 0
        elif pid == selected_id:
            mat_idx = 2
        else:
            mat_idx = 1

        meshes.append(
            {
                "name": pid,
                "primitives": [
                    {"attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm}, "material": mat_idx}
                ],
            }
        )
        nodes.append({"mesh": len(meshes) - 1, "name": pid})

    if not nodes:
        return None

    bin_blob = b"".join(bin_chunks)
    while len(bin_blob) % 4 != 0:
        bin_blob += b"\x00"

    gltf = {
        "asset": {"version": "2.0", "generator": "cadagent"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    header = struct.pack("<III", 0x46546C67, 2, total_len)
    c0 = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    c1 = struct.pack("<II", len(bin_blob), 0x004E4942) + bin_blob
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    out_glb.write_bytes(header + c0 + c1)
    return out_glb


def _preview_model_path(
    parts: list[dict[str, Any]],
    selected_id: str,
    full_stl: str | None,
    log_dir: str | None,
) -> str | None:
    part_stls: list[tuple[str, Path, list[float] | None]] = []
    for p in parts:
        if not p.get("stl"):
            continue
        sp = Path(p["stl"])
        if not sp.is_absolute() and log_dir:
            sp = Path(log_dir) / sp
        part_stls.append((p["id"], sp, p.get("color")))
    has_colors = any(c is not None for _, _, c in part_stls)
    if (len(part_stls) > 1 or has_colors) and part_stls and log_dir:
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", selected_id or "all")
        glb = _build_highlighted_glb(part_stls, selected_id, Path(log_dir) / f"preview_{safe}.glb")
        if glb is not None:
            return str(glb)
    return full_stl


def _read_model_py(path: str | None) -> str:
    if not path:
        return ""
    p = Path(path)
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def _patch(
    response: AgentResponse,
    session: AgentSession,
    history: list[dict[str, Any]],
    selected_part_id: str = "__all__",
):
    artifacts = response.artifacts
    metrics = _read_metrics(artifacts.log_dir)
    parts = extract_model_parts(response.plan, metrics)

    selected = next((p for p in parts if p["id"] == selected_part_id), None)
    if selected is None and parts:
        selected = parts[0]
        selected_part_id = selected["id"]

    if response.plan and selected:
        active_keys, slider_updates, param_hint_upd = _slider_updates_for_keys(
            response.plan.part,
            response.plan.params,
            selected["params"],
            selected["name"],
        )
    else:
        active_keys = []
        slider_updates = [gr.update(visible=False) for _ in range(MAX_PARAM_SLIDERS)]
        param_hint_upd = gr.update(value="生成模型后，可在左侧模型表选中任意部件并实时调节参数。")

    preview_path = _preview_model_path(parts, selected_part_id, artifacts.stl, artifacts.log_dir)
    model_value = gr.update(value=preview_path) if preview_path else gr.update()
    has_multi = sum(1 for p in parts if p.get("stl")) > 1
    show_full_btn = gr.update(visible=bool(has_multi and selected_part_id != "__all__"))

    has_after = bool(artifacts.viewport_after)
    has_before = bool(artifacts.viewport_before)
    compare_acc = gr.update(visible=has_after or has_before)
    before_value = gr.update(value=artifacts.viewport_before, visible=has_before)
    after_value = gr.update(value=artifacts.viewport_after, visible=has_after)

    table_rows = _parts_dataframe_rows(parts)
    independent_count = sum(1 for p in parts if p["kind"] == "独立部件")
    parts_summary = (
        f"检测到 **{independent_count} 个独立部件**，点击行可高亮该部件并调参："
        if independent_count > 1
        else "点击任意部件行，右侧参数表将联动筛选并支持实时拖拽更新："
    ) if parts else "生成模型后显示主要部件。"

    return (
        "",
        history,
        session,
        parts,
        active_keys,
        selected_part_id,
        model_value,
        show_full_btn,
        gr.update(value=table_rows),
        parts_summary,
        param_hint_upd,
        *slider_updates,
        gr.update(visible=response.status == AgentStatus.FAILED),
        compare_acc,
        before_value,
        after_value,
        _validation_summary_md(response, session),
        _read_model_py(artifacts.model_py),
        response.validation.model_dump() if response.validation else None,
        response.plan.model_dump() if response.plan else None,
        _status_markdown(response, session),
        gr.update(value=artifacts.step) if artifacts.step else gr.update(),
        gr.update(value=artifacts.stl) if artifacts.stl else gr.update(),
        str(session.session_dir),
    )


def _append_history(history: list[dict[str, Any]] | None, user: str, assistant: str):
    messages = list(history or [])
    messages.append({"role": "user", "content": user})
    messages.append({"role": "assistant", "content": assistant})
    return messages


def chat_fn(message: str, history: list[dict[str, Any]] | None, session_id: str | None):
    if not message or not message.strip():
        raise gr.Error("请输入建模需求。")
    session, session_id = _session_for(session_id)
    response = session.handle(message)
    history = _append_history(history, message, _assistant_text(response))
    outputs = _patch(response, session, history, selected_part_id="__all__")
    return (outputs[0], outputs[1], session_id, *outputs[3:])


def live_param_fn(
    param_keys: list[str] | None,
    *rest,
):
    *slider_vals, selected_part_id, history, session_id = rest
    session, session_id = _session_for(session_id)
    if session.plan is None:
        return (gr.update(),) * (23 + MAX_PARAM_SLIDERS)
    keys = list(param_keys or [])
    if not keys:
        return (gr.update(),) * (23 + MAX_PARAM_SLIDERS)
    patch = {
        key: float(slider_vals[idx])
        for idx, key in enumerate(keys)
        if idx < len(slider_vals) and slider_vals[idx] is not None
    }
    # Skip redundant rebuild when values have not changed.
    if all(abs(float(session.plan.params.get(k, 0.0)) - v) < 1e-6 for k, v in patch.items()):
        return (gr.update(),) * (23 + MAX_PARAM_SLIDERS)
    response = session.apply_params(patch, note="实时参数调整")
    user_text = "实时调参：" + ", ".join(f"{k}={v:g}" for k, v in patch.items())
    history = _append_history(history, user_text, _assistant_text(response))
    outputs = _patch(response, session, history, selected_part_id=selected_part_id or "__all__")
    return (outputs[0], outputs[1], session_id, *outputs[3:])


def select_part_fn(
    parts: list[dict[str, Any]] | None,
    session_id: str | None,
    evt: gr.SelectData,
):
    parts = list(parts or [])
    if not parts or not session_id or session_id not in SESSIONS:
        return (gr.update(),) * (5 + MAX_PARAM_SLIDERS)
    session = SESSIONS[session_id]
    if session.plan is None:
        return (gr.update(),) * (5 + MAX_PARAM_SLIDERS)

    row_idx = evt.index[0] if isinstance(evt.index, (list, tuple)) else int(evt.index)
    if not (0 <= row_idx < len(parts)):
        return (gr.update(),) * (5 + MAX_PARAM_SLIDERS)

    selected = parts[row_idx]
    active_keys, slider_updates, param_hint_upd = _slider_updates_for_keys(
        session.plan.part,
        session.plan.params,
        selected["params"],
        selected["name"],
    )
    full_stl = session.last_artifacts.stl
    has_multi = sum(1 for p in parts if p.get("stl")) > 1
    if has_multi:
        preview_path = _preview_model_path(
            parts, selected["id"], full_stl, session.last_artifacts.log_dir
        )
        model_upd = gr.update(value=preview_path) if preview_path else gr.update()
        show_full_upd = gr.update(visible=selected["id"] != "__all__")
    else:
        # Single-solid model: keep current Model3D untouched so it never clears/flashes.
        model_upd = gr.update()
        show_full_upd = gr.update(visible=False)
    return (
        active_keys,
        selected["id"],
        model_upd,
        show_full_upd,
        param_hint_upd,
        *slider_updates,
    )


def show_full_model_fn(parts: list[dict[str, Any]] | None, session_id: str | None):
    if not session_id or session_id not in SESSIONS:
        return (gr.update(),) * (5 + MAX_PARAM_SLIDERS)
    session = SESSIONS[session_id]
    parts = list(parts or [])
    if not parts or session.plan is None:
        return (gr.update(),) * (5 + MAX_PARAM_SLIDERS)
    root = parts[0]
    active_keys, slider_updates, param_hint_upd = _slider_updates_for_keys(
        session.plan.part,
        session.plan.params,
        root["params"],
        root["name"],
    )
    preview_path = _preview_model_path(
        parts, "__all__", session.last_artifacts.stl, session.last_artifacts.log_dir
    )
    return (
        active_keys,
        "__all__",
        gr.update(value=preview_path) if preview_path else gr.update(),
        gr.update(visible=False),
        param_hint_upd,
        *slider_updates,
    )


# -- model configuration -----------------------------------------------------

def _provider_key_hint(preset: providers.ProviderPreset) -> str:
    if preset.key == "mock":
        return "离线 Mock 不需要密钥"
    if ACTIVE_SETTINGS.provider == preset.key and ACTIVE_SETTINGS.api_key:
        return "已从环境变量 / 密钥文件读取，留空即可"
    if ACTIVE_SETTINGS.api_keys.get(preset.api_key_env, ""):
        return f"已从环境变量 {preset.api_key_env} 读取，留空即可"
    if not preset.needs_key:
        return "本地服务通常无需密钥"
    if preset.api_key_env:
        return f"填写 API Key，或设置环境变量 {preset.api_key_env}"
    return "填写 API Key"


def provider_change_fn(provider: str):
    preset = providers.get_provider(provider)
    key_hint = _provider_key_hint(preset)
    return (
        gr.update(
            choices=providers.model_options(preset.key),
            value=preset.default_model,
            interactive=True,
        ),
        gr.update(value=preset.base_url, interactive=preset.key != "mock"),
        gr.update(value="", placeholder=key_hint, interactive=preset.key != "mock"),
        preset.note or key_hint,
    )


def _settings_from_form(
    provider: str,
    model: str,
    api_key: str | None,
    base_url: str,
    temperature: float,
) -> Settings:
    same_provider = provider == ACTIVE_SETTINGS.provider
    typed_key = (api_key or "").strip()
    key_arg: str | None = typed_key or (None if same_provider else "")
    return ACTIVE_SETTINGS.with_model(
        provider=provider,
        model=model,
        api_key=key_arg,
        base_url=base_url or "",
        temperature=temperature,
    )


def apply_model_fn(
    provider: str,
    model: str,
    api_key: str | None,
    base_url: str,
    temperature: float,
    session_id: str | None,
):
    global ACTIVE_SETTINGS
    settings = _settings_from_form(provider, model, api_key, base_url, temperature)
    ACTIVE_SETTINGS = settings
    llm = build_llm(settings)
    hint = _model_hint(settings, llm)
    session = SESSIONS.get(session_id) if session_id else None
    if session is not None:
        session.set_llm(settings, llm=llm)
        hint += f"\n\n已应用到当前会话 `{session.session_id}`；后续新会话同样使用该配置。"
    else:
        hint += "\n\n下一条消息创建的新会话将使用该配置。"
    return _topbar_html(settings), hint


def test_model_fn(
    provider: str,
    model: str,
    api_key: str | None,
    base_url: str,
    temperature: float,
):
    settings = _settings_from_form(provider, model, api_key, base_url, temperature)
    llm = build_llm(settings)
    if settings.using_mock:
        return _model_hint(settings, llm)
    try:
        result = llm.complete(
            [{"role": "user", "content": '只回复一个 JSON 对象：{"ok": true}'}],
            task="ping",
            temperature=0.0,
        )
    except Exception as exc:
        return f"❌ 连接失败：`{type(exc).__name__}` · {html.escape(str(exc))[:500]}"
    return (
        f"✅ 连接成功 · `{html.escape(result.model)}` · {result.latency_ms} ms\n\n"
        f"返回：`{html.escape(result.text.strip()[:120])}`"
    )


def reset_fn(session_id: str | None):
    if session_id:
        SESSIONS.pop(session_id, None)
    hidden_sliders = [gr.update(visible=False) for _ in range(MAX_PARAM_SLIDERS)]
    return (
        "",
        [],
        None,
        [],
        [],
        "__all__",
        gr.update(value=None),
        gr.update(visible=False),
        gr.update(value=[]),
        "生成模型后显示部件与特征结构。",
        gr.update(value="生成模型后，可在左侧模型表选中任意部件并实时调节参数。"),
        *hidden_sliders,
        gr.update(visible=False),
        gr.update(visible=False),
        gr.update(value=None, visible=False),
        gr.update(value=None, visible=False),
        "尚未运行建模校验。",
        "",
        None,
        None,
        f"**模式**：`{_llm_label(ACTIVE_SETTINGS)}` ｜ 就绪，输入需求开始建模。",
        None,
        None,
        "",
    )


def build_demo() -> gr.Blocks:
    with gr.Blocks(title="CAD Agent · 自然语言建模", fill_width=True) as demo:
        topbar = gr.HTML(_topbar_html(ACTIVE_SETTINGS))

        with gr.Row(equal_height=False):
            # Left column: dialogue + secondary tabs (validation, export, model settings)
            with gr.Column(scale=4, elem_classes="cg-panel"):
                with gr.Tabs():
                    with gr.Tab("💬 对话建模"):
                        chatbot = gr.Chatbot(
                            label="对话",
                            height=460,
                            layout="bubble",
                            show_label=False,
                            placeholder="描述零件或组合件需求（如：带 20 齿和轮毂的直齿轮、带盖子的马克杯、倒角六角螺母）。",
                            elem_classes="cg-chat",
                        )
                        with gr.Row():
                            msg = gr.Textbox(
                                show_label=False,
                                placeholder="输入需求，Enter 发送；右侧模型表与参数表始终联动",
                                scale=5,
                            )
                            send = gr.Button("发送", variant="primary", scale=1, elem_classes="cg-primary")
                        with gr.Row(visible=False) as recovery_row:
                            retry_btn = gr.Button("🔄 继续自动修复", size="sm", variant="secondary")
                            simplify_btn = gr.Button("🧹 简化特征重试", size="sm", variant="secondary")
                            compound_btn = gr.Button("🧩 改为多部件组合", size="sm", variant="secondary")
                        with gr.Row():
                            status = gr.Markdown(
                                f"**模式**：`{_llm_label(ACTIVE_SETTINGS)}` ｜ 就绪，输入需求开始建模。",
                                elem_classes="cg-status",
                                scale=5,
                            )
                            reset = gr.Button("✨ 新会话", size="sm", scale=1)

                    with gr.Tab("📋 校验与代码"):
                        validation_md = gr.Markdown("尚未运行建模校验。", elem_classes="cg-table")
                        model_code = gr.Code(
                            label="生成的 model.py", language="python", interactive=False
                        )
                        with gr.Accordion("原始 JSON（ValidationReport / ModelPlan）", open=False):
                            validation_json = gr.JSON(label="ValidationReport", open=False)
                            plan_json = gr.JSON(label="ModelPlan", open=False)

                    with gr.Tab("⬇️ 导出"):
                        step_file = gr.File(label="STEP（工程交付）")
                        stl_file = gr.File(label="STL（网格预览/3D 打印）")
                        log_dir = gr.Textbox(label="运行目录", interactive=False)

                    with gr.Tab("⚙️ 模型"):
                        gr.Markdown(
                            "支持 **DeepSeek / OpenAI / 智谱 GLM / 通义千问 / Kimi / 本地 Ollama** "
                            "及任意 OpenAI 兼容端点。切换后点 **应用模型** 立即生效。"
                        )
                        provider_dd = gr.Dropdown(
                            choices=providers.choices(),
                            value=ACTIVE_SETTINGS.provider,
                            label="服务商",
                            filterable=False,
                        )
                        model_dd = gr.Dropdown(
                            choices=providers.model_options(ACTIVE_SETTINGS.provider),
                            value=ACTIVE_SETTINGS.model,
                            label="模型",
                            allow_custom_value=True,
                        )
                        with gr.Row():
                            api_key_tb = gr.Textbox(
                                label="API Key",
                                type="password",
                                placeholder=_provider_key_hint(ACTIVE_SETTINGS.preset),
                                scale=3,
                            )
                            base_url_tb = gr.Textbox(
                                label="Base URL",
                                value=ACTIVE_SETTINGS.base_url,
                                scale=4,
                            )
                        temperature_sl = gr.Slider(
                            0, 1.5,
                            value=ACTIVE_SETTINGS.temperature,
                            step=0.1,
                            label="Temperature（越低越稳定）",
                        )
                        with gr.Row():
                            test_btn = gr.Button("测试连接", variant="secondary")
                            apply_model_btn = gr.Button(
                                "应用模型", variant="primary", elem_classes="cg-primary"
                            )
                        model_hint = gr.Markdown(
                            _model_hint(ACTIVE_SETTINGS, LLM),
                            elem_classes="cg-model-hint",
                        )

            # Right column: ALWAYS-VISIBLE 3D Model + Model Component Table + Live Parameter Sliders
            with gr.Column(scale=7, elem_classes="cg-panel"):
                with gr.Row():
                    gr.Markdown('<div class="cg-section-title">🧊 3D 实时视图</div>', scale=5)
                    show_full_btn = gr.Button("查看整体模型", size="sm", visible=False, scale=1)
                model3d = gr.Model3D(
                    show_label=False,
                    height=380,
                    clear_color=(0.95, 0.96, 0.99, 1.0),
                )
                with gr.Row():
                    with gr.Column(scale=5):
                        gr.Markdown('<div class="cg-section-title">🧩 模型部件表</div>')
                        parts_hint = gr.Markdown("生成模型后显示部件与特征结构。")
                        parts_table = gr.Dataframe(
                            headers=["部件", "类型", "操作", "关联参数"],
                            datatype=["str", "str", "str", "str"],
                            value=[],
                            interactive=False,
                            wrap=True,
                            max_height=260,
                        )
                    with gr.Column(scale=6):
                        gr.Markdown('<div class="cg-section-title">🎛️ 实时参数表</div>')
                        param_hint = gr.Markdown(
                            "生成模型后，可在左侧模型表选中任意部件并实时调节参数。"
                        )
                        param_sliders = [
                            gr.Slider(0, 100, value=10, step=1, label=f"param_{i}", visible=False)
                            for i in range(MAX_PARAM_SLIDERS)
                        ]

                with gr.Accordion("渲染截图与前后对比", open=False, visible=False) as compare_acc:
                    with gr.Row():
                        before_image = gr.Image(
                            label="修改前渲染", type="filepath", height=200, visible=False
                        )
                        after_image = gr.Image(
                            label="当前渲染", type="filepath", height=200, visible=False
                        )

        session_state = gr.State(None)
        parts_state = gr.State([])
        param_keys_state = gr.State([])
        selected_part_state = gr.State("__all__")

        outputs = [
            msg,
            chatbot,
            session_state,
            parts_state,
            param_keys_state,
            selected_part_state,
            model3d,
            show_full_btn,
            parts_table,
            parts_hint,
            param_hint,
            *param_sliders,
            recovery_row,
            compare_acc,
            before_image,
            after_image,
            validation_md,
            model_code,
            validation_json,
            plan_json,
            status,
            step_file,
            stl_file,
            log_dir,
        ]
        send.click(chat_fn, inputs=[msg, chatbot, session_state], outputs=outputs)
        msg.submit(chat_fn, inputs=[msg, chatbot, session_state], outputs=outputs)
        retry_btn.click(
            lambda h, s: chat_fn("继续自动修复", h, s),
            inputs=[chatbot, session_state],
            outputs=outputs,
        )
        simplify_btn.click(
            lambda h, s: chat_fn("简化特征重试", h, s),
            inputs=[chatbot, session_state],
            outputs=outputs,
        )
        compound_btn.click(
            lambda h, s: chat_fn("改为多部件组合", h, s),
            inputs=[chatbot, session_state],
            outputs=outputs,
        )
        reset.click(reset_fn, inputs=[session_state], outputs=outputs)

        select_outputs = [
            param_keys_state,
            selected_part_state,
            model3d,
            show_full_btn,
            param_hint,
            *param_sliders,
        ]
        parts_table.select(
            select_part_fn,
            inputs=[parts_state, session_state],
            outputs=select_outputs,
        )
        show_full_btn.click(
            show_full_model_fn,
            inputs=[parts_state, session_state],
            outputs=select_outputs,
        )

        for slider in param_sliders:
            slider.release(
                live_param_fn,
                inputs=[param_keys_state, *param_sliders, selected_part_state, chatbot, session_state],
                outputs=outputs,
            )

        provider_dd.change(
            provider_change_fn,
            inputs=[provider_dd],
            outputs=[model_dd, base_url_tb, api_key_tb, model_hint],
        )
        test_btn.click(
            test_model_fn,
            inputs=[provider_dd, model_dd, api_key_tb, base_url_tb, temperature_sl],
            outputs=[model_hint],
        )
        apply_model_btn.click(
            apply_model_fn,
            inputs=[provider_dd, model_dd, api_key_tb, base_url_tb, temperature_sl, session_state],
            outputs=[topbar, model_hint],
        )
    return demo


def _find_free_port(preferred: int = 7860) -> int | None:
    import socket

    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return None


def main() -> None:
    import os

    SETTINGS.runs_dir.mkdir(parents=True, exist_ok=True)
    env_port = os.environ.get("GRADIO_SERVER_PORT")
    port = int(env_port) if env_port else _find_free_port(7860)
    if port is not None and port != 7860 and not env_port:
        print(f"[cadagent] 端口 7860 已被占用或系统保留，自动切换到 http://127.0.0.1:{port}")
    build_demo().launch(
        server_name="127.0.0.1",
        server_port=port,
        show_error=True,
        allowed_paths=[str(SETTINGS.runs_dir)],
        theme=THEME,
        css=CSS,
        js=FORCE_LIGHT_JS,
    )


if __name__ == "__main__":
    main()
