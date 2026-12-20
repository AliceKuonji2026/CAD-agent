"""Official OpenAI Agents SDK (``openai-agents``) Harness for SimpleCADAPI.

Replaces the hand-rolled JSON tool loop for OpenAI-compatible endpoints
(DeepSeek, Gemini, OpenAI, Zhipu, DashScope, Moonshot, Ollama, Custom) using
``agents.Agent``, ``Runner.run_streamed``, ``OpenAIChatCompletionsModel``, and
``@function_tool`` wired directly to SimpleCADAPI's Marimo workspace runtime.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .harness import _diagnostic_hint_from_stderr, read_full_api_docs, run_probe
from .llm import parse_json
from .sca_docs import list_catalog_ops
from .sca_workspace import (
    list_workspace_files,
    read_workspace_file,
    render_workspace_preview,
    run_workspace_notebook,
    write_workspace_file,
)


def is_agents_sdk_available() -> bool:
    """Return True when ``openai-agents`` is installed and not disabled via env."""
    if os.environ.get("CADAGENT_USE_LEGACY_HARNESS", "").strip().lower() in {"1", "true", "yes"}:
        return False
    try:
        import agents  # noqa: F401
        import openai  # noqa: F401
        return True
    except Exception:
        return False


def _parse_json_dict(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        val = json.loads(text)
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _parse_json_list(raw: str) -> list[Any]:
    text = (raw or "").strip()
    if not text:
        return []
    try:
        val = json.loads(text)
        return val if isinstance(val, list) else []
    except Exception:
        return []


def run_openai_agents_harness(
    *,
    settings: Settings,
    system_instructions: str,
    user_prompt: str,
    workspace_dir: Path,
    probe_root: Path,
    project_root: Path,
    timeout_s: int,
    max_turns: int = 24,
    on_trace: Callable[[dict[str, Any]], None] | None = None,
    on_stage: Callable[[str | None], None] | None = None,
    on_stream: Callable[[str, str], None] | None = None,
    visual_review_fn: Callable[[Path, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute the modeling/repair loop via ``openai-agents`` ``Runner.run_streamed``."""
    from agents import (
        Agent,
        ModelSettings,
        OpenAIChatCompletionsModel,
        RawResponsesStreamEvent,
        Runner,
        ToolsToFinalOutputResult,
        function_tool,
        set_tracing_disabled,
    )
    from openai import AsyncOpenAI

    set_tracing_disabled(True)
    workspace_dir.mkdir(parents=True, exist_ok=True)

    submitted: dict[str, Any] = {}
    last_good_notebook: list[tuple[str, str]] = []
    last_written_files: dict[str, str] = {}
    counters = {"step": 0, "probe": 0, "preview": 0}

    def _emit_trace(action: str, detail: str, ok: bool, latency_ms: int, **extra: Any) -> None:
        counters["step"] += 1
        if on_trace:
            on_trace(
                {
                    "step": counters["step"],
                    "action": action,
                    "detail": detail,
                    "ok": ok,
                    "latency_ms": latency_ms,
                    "model": settings.model,
                    **extra,
                }
            )

    @function_tool
    def read_doc(names: list[str]) -> str:
        """Read official SimpleCADAPI API reference docs or Skill pages (Rule R13)."""
        if on_stage:
            on_stage("read_doc")
        t0 = time.perf_counter()
        res = read_full_api_docs([str(x) for x in names])
        _emit_trace("read_doc", ", ".join(str(x) for x in names[:6]), True, int((time.perf_counter() - t0) * 1000))
        return res

    @function_tool
    def list_ops(query: str = "") -> str:
        """Search the live SimpleCADAPI operation catalog (`sca ops`) by keyword."""
        if on_stage:
            on_stage("list_ops")
        t0 = time.perf_counter()
        res = list_catalog_ops(query)
        _emit_trace("list_ops", query or "all", True, int((time.perf_counter() - t0) * 1000))
        return res

    @function_tool
    def list_files() -> str:
        """List workspace files and their SimpleCAD notebook metadata/parameters."""
        if on_stage:
            on_stage("list_files")
        t0 = time.perf_counter()
        files = list_workspace_files(workspace_dir)
        _emit_trace("list_files", f"{len(files)} files", True, int((time.perf_counter() - t0) * 1000))
        return json.dumps(files, ensure_ascii=False, indent=2)

    @function_tool
    def read_file(path: str) -> str:
        """Read an existing .py file inside the modeling workspace."""
        if on_stage:
            on_stage("read_file")
        t0 = time.perf_counter()
        try:
            text = read_workspace_file(workspace_dir, path)
            _emit_trace("read_file", path, True, int((time.perf_counter() - t0) * 1000))
            return text
        except Exception as exc:
            _emit_trace("read_file", f"{path}: {exc}", False, int((time.perf_counter() - t0) * 1000))
            return f"读取文件失败（{path}）：{exc}"

    @function_tool
    def write_file(path: str, content: str) -> str:
        """Write a SimpleCAD Marimo Notebook module (.py) into the workspace."""
        if on_stage:
            on_stage("write_file")
        t0 = time.perf_counter()
        if path in last_written_files and last_written_files[path] == content:
            _emit_trace("write_file", f"{path} (duplicate)", False, int((time.perf_counter() - t0) * 1000))
            return (
                f"警告：`{path}` 与上次写入内容完全相同，未产生修改。"
                "请修改坐标/尺寸后再写，或直接调用 run_notebook / submit_workspace。"
            )
        try:
            res = write_workspace_file(workspace_dir, path, content)
            last_written_files[path] = content
            _emit_trace("write_file", f"{res['path']} ({res['bytes']}B)", True, int((time.perf_counter() - t0) * 1000))
            return json.dumps(res, ensure_ascii=False)
        except Exception as exc:
            _emit_trace("write_file", f"{path}: {exc}", False, int((time.perf_counter() - t0) * 1000))
            return f"写入工作区文件失败（{path}）：{exc}"

    @function_tool
    def run_notebook(path: str, overrides_json: str = "") -> str:
        """Run a Marimo part or assembly notebook (with cell cache and interference checks)."""
        if on_stage:
            on_stage("run_notebook")
        t0 = time.perf_counter()
        overrides = _parse_json_dict(overrides_json)
        nb_res = run_workspace_notebook(
            workspace_dir,
            path,
            overrides=overrides,
            cache=True,
            timeout_s=max(timeout_s, 90),
            project_root=project_root,
        )
        ok = nb_res["returncode"] == 0 and nb_res["product_kind"] != "None"
        if ok and nb_res["product_kind"] in {"Assembly", "Part"}:
            if not last_good_notebook or nb_res["product_kind"] == "Assembly" or last_good_notebook[-1][1] != "Assembly":
                last_good_notebook.append((path, nb_res["product_kind"]))
        _emit_trace(
            "run_notebook",
            f"{path} -> {nb_res['product_kind']} rc={nb_res['returncode']} ({nb_res['duration_ms']}ms)",
            ok,
            int((time.perf_counter() - t0) * 1000),
            stdout=nb_res["stdout"][:400],
            stderr=nb_res["stderr"][:400],
        )
        hint = _diagnostic_hint_from_stderr(nb_res["stderr"]) if nb_res["returncode"] != 0 else ""
        if ok:
            floating = (nb_res.get("summary") or {}).get("floating_parts") or []
            severe_hits = [p for p in (nb_res.get("interference_pairs") or []) if p.get("severe")]
            if floating:
                hint += "\n警告：检测到悬浮孤立部件（floating_parts 非空），请检查定位/配合坐标。"
            if severe_hits:
                hint += "\n警告：检测到严重实体干涉：" + json.dumps(severe_hits, ensure_ascii=False)
        return json.dumps(nb_res, ensure_ascii=False, indent=2) + hint

    @function_tool
    def render_preview(path: str, overrides_json: str = "") -> str:
        """Render 4-panel views of the workspace notebook and run VLM visual review."""
        if on_stage:
            on_stage("render_preview")
        t0 = time.perf_counter()
        counters["preview"] += 1
        overrides = _parse_json_dict(overrides_json)
        prev_res = render_workspace_preview(
            workspace_dir,
            path,
            probe_root / f"preview_{counters['preview']}",
            overrides=overrides,
            timeout_s=max(timeout_s, 90),
            project_root=project_root,
        )
        ok = prev_res["returncode"] == 0 and bool(prev_res.get("image_path"))
        vrev: dict[str, Any] = {"enabled": False, "ok": True}
        if ok and visual_review_fn is not None:
            try:
                vrev = visual_review_fn(Path(prev_res["image_path"]), f"工作区预览 {path}")
            except Exception:
                vrev = {"enabled": False, "ok": True}
        if prev_res["returncode"] == 0:
            pkind = "Assembly" if (prev_res.get("summary") or {}).get("solid_count", 0) > 1 else "Part"
            if not last_good_notebook or pkind == "Assembly" or last_good_notebook[-1][1] != "Assembly":
                last_good_notebook.append((path, pkind))
        vdetail = f" · 视觉:{'通过' if vrev.get('ok', True) else '不通过'}" if vrev.get("enabled") else ""
        _emit_trace(
            "render_preview",
            f"{path} rc={prev_res['returncode']} ({prev_res['duration_ms']}ms){vdetail}",
            ok and bool(vrev.get("ok", True)),
            int((time.perf_counter() - t0) * 1000),
            stderr=prev_res["stderr"][:400],
        )
        payload = {
            "returncode": prev_res["returncode"],
            "entry": prev_res["entry"],
            "summary": prev_res["summary"],
            "interference_pairs": prev_res["interference_pairs"],
            "visual_review": vrev,
            "stderr": prev_res["stderr"],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @function_tool
    def probe(code: str, params_json: str = "{}") -> str:
        """Run a sandboxed single-script SimpleCADAPI geometry/constraint probe."""
        if on_stage:
            on_stage("probe")
        t0 = time.perf_counter()
        counters["probe"] += 1
        params = _parse_json_dict(params_json)
        res = run_probe(
            code,
            params,
            probe_root / f"probe_{counters['probe']}",
            project_root,
            timeout_s=timeout_s,
        )
        _emit_trace(
            "probe",
            f"rc={res['returncode']} ({res['duration_ms']}ms)",
            res["returncode"] == 0,
            int((time.perf_counter() - t0) * 1000),
            stdout=res["stdout"][:400],
            stderr=res["stderr"][:400],
        )
        hint = _diagnostic_hint_from_stderr(res["stderr"]) if res["returncode"] != 0 else ""
        return json.dumps(res, ensure_ascii=False, indent=2) + hint

    @function_tool
    def submit_workspace(
        entry: str,
        part: str,
        summary: str,
        params_json: str = "{}",
        checks_json: str = "[]",
        assumptions_json: str = "[]",
    ) -> str:
        """Submit the verified multi-file Marimo workspace entry as the final CAD model."""
        if on_stage:
            on_stage("submit_workspace")
        t0 = time.perf_counter()
        entry_clean = str(entry or "").strip()
        if not entry_clean or not (workspace_dir / entry_clean).is_file():
            avail = [f["path"] for f in list_workspace_files(workspace_dir)]
            return f"入口文件 `{entry_clean}` 不存在（当前文件：{avail}），请先 write_file 后再提交。"
        checks = _parse_json_list(checks_json) or [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
        ]
        submitted["plan"] = {
            "part": part or Path(entry_clean).stem,
            "summary": summary or f"SimpleCADAPI 多文件工作区：{entry_clean}",
            "params": _parse_json_dict(params_json),
            "features": [
                {
                    "id": "sca_notebook",
                    "op": "sca_notebook",
                    "args": {
                        "entry": entry_clean,
                        "workspace": str(workspace_dir.resolve()),
                    },
                    "note": f"SimpleCADAPI Marimo 工作区入口 ({entry_clean})",
                }
            ],
            "checks": checks,
            "assumptions": [str(x) for x in _parse_json_list(assumptions_json)],
        }
        _emit_trace("submit_workspace", f"{submitted['plan']['part']} ({entry_clean})", True, int((time.perf_counter() - t0) * 1000))
        return "SUBMITTED_OK"

    @function_tool
    def submit_model(
        part: str,
        summary: str,
        code: str,
        params_json: str = "{}",
        checks_json: str = "[]",
        assumptions_json: str = "[]",
    ) -> str:
        """Submit a single-script SimpleCADAPI parametric model (`RESULT = ...`)."""
        if on_stage:
            on_stage("submit_model")
        t0 = time.perf_counter()
        checks = _parse_json_list(checks_json) or [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
        ]
        submitted["plan"] = {
            "part": part or "custom_part",
            "summary": summary or part,
            "params": _parse_json_dict(params_json),
            "code": code,
            "checks": checks,
            "assumptions": [str(x) for x in _parse_json_list(assumptions_json)],
        }
        _emit_trace("submit_model", str(submitted["plan"]["part"]), True, int((time.perf_counter() - t0) * 1000))
        return "SUBMITTED_OK"

    def _stop_when_submitted(_ctx: Any, _tool_results: list[Any]) -> ToolsToFinalOutputResult:
        if submitted.get("plan") is not None:
            return ToolsToFinalOutputResult(is_final_output=True, final_output="SUBMITTED_OK")
        return ToolsToFinalOutputResult(is_final_output=False)

    async def _run_async() -> str:
        client = AsyncOpenAI(
            api_key=settings.api_key or "no-key",
            base_url=settings.base_url.rstrip("/"),
            timeout=max(60.0, float(settings.timeout_s or 60)),
        )
        try:
            is_reasoner = str(settings.model).startswith("deepseek-reasoner")
            model = OpenAIChatCompletionsModel(
                model=settings.model,
                openai_client=client,
                should_replay_reasoning_content=True if is_reasoner else None,
            )
            model_settings = ModelSettings() if is_reasoner else ModelSettings(temperature=settings.temperature)
            agent = Agent(
                name="SimpleCADAgent",
                instructions=system_instructions,
                model=model,
                model_settings=model_settings,
                tools=[
                    write_file,
                    read_file,
                    list_files,
                    run_notebook,
                    render_preview,
                    read_doc,
                    list_ops,
                    probe,
                    submit_workspace,
                    submit_model,
                ],
                tool_use_behavior=_stop_when_submitted,
            )
            result = Runner.run_streamed(agent, input=user_prompt, max_turns=max_turns)
            async for event in result.stream_events():
                if on_stream is None:
                    continue
                if isinstance(event, RawResponsesStreamEvent):
                    data = event.data
                    etype = getattr(data, "type", "")
                    delta = getattr(data, "delta", "")
                    if delta:
                        if "reasoning" in etype:
                            on_stream("thinking", str(delta))
                        elif "delta" in etype:
                            on_stream("content", str(delta))
            return str(result.final_output or "")
        finally:
            await client.close()

    final_text = asyncio.run(_run_async())

    if submitted.get("plan") is not None:
        return submitted["plan"]

    if final_text.strip():
        try:
            parsed = parse_json(final_text)
            if isinstance(parsed, dict) and ("code" in parsed or "features" in parsed or "entry" in parsed or "part" in parsed):
                return parsed
        except Exception:
            pass

    if last_good_notebook:
        entry, kind = last_good_notebook[-1]
        if kind != "Assembly":
            for item in list_workspace_files(workspace_dir):
                if item.get("kind") == "assembly" or item.get("path") == "product.py":
                    entry = str(item["path"])
                    break
        if (workspace_dir / entry).is_file():
            _emit_trace("submit_workspace", f"{Path(entry).stem} ({entry}) [auto-submit]", True, 0)
            return {
                "part": Path(entry).stem,
                "summary": f"SimpleCADAPI 多文件工作区：{entry}",
                "params": {},
                "features": [
                    {
                        "id": "sca_notebook",
                        "op": "sca_notebook",
                        "args": {"entry": entry, "workspace": str(workspace_dir.resolve())},
                        "note": f"SimpleCADAPI Marimo 工作区入口 ({entry})",
                    }
                ],
                "checks": [
                    {"id": "solid_valid", "kind": "geometry", "expected": True},
                    {"id": "volume_positive", "kind": "geometry", "expected": True},
                ],
                "assumptions": [],
            }

    raise ValueError("openai-agents Harness 未提交最终模型。")
