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
from .sca_docs import is_baseline_infra, list_catalog_ops
from .sca_workspace import (
    count_part_families,
    is_scratch_notebook_name,
    list_workspace_files,
    read_workspace_file,
    render_workspace_preview,
    run_workspace_notebook,
    select_best_workspace_entry,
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


def _infer_file_kind(path: str, content: str) -> str:
    if "make_assembly_rassembly" in content or Path(path).name == "product.py":
        return "assembly"
    if "make_part_rpart" in content:
        return "part"
    return "module"


def run_openai_agents_harness(
    *,
    settings: Settings,
    system_instructions: str,
    user_prompt: str,
    workspace_dir: Path,
    probe_root: Path,
    project_root: Path,
    timeout_s: int,
    max_turns: int = 48,
    on_trace: Callable[[dict[str, Any]], None] | None = None,
    on_stage: Callable[[str | None], None] | None = None,
    on_stream: Callable[[str, str], None] | None = None,
    on_usage: Callable[[dict[str, Any]], None] | None = None,
    visual_review_fn: Callable[[Path, str], dict[str, Any]] | None = None,
    consume_steering_fn: Callable[[], list[str]] | None = None,
    on_live_update: Callable[[dict[str, Any]], None] | None = None,
    live_preview_dir: Path | None = None,
    preferred_entry: str = "",
    min_part_families: int = 0,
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
    try:
        from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError
    except Exception:
        class MaxTurnsExceeded(Exception):
            pass

        class ModelBehaviorError(Exception):
            pass

    set_tracing_disabled(True)
    workspace_dir.mkdir(parents=True, exist_ok=True)

    submitted: dict[str, Any] = {}
    last_good_notebook: list[tuple[str, str, int]] = []
    last_written_files: dict[str, str] = {}
    entry_families: dict[str, int] = {}
    checked_severe: dict[str, list[dict[str, Any]]] = {}
    counters = {"step": 0, "probe": 0, "preview": 0, "interference_gate": 0}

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

    def _drain_steering_suffix() -> str:
        notes = consume_steering_fn() if consume_steering_fn else []
        if not notes:
            return ""
        _emit_trace("steer_applied", " | ".join(notes)[:160], True, 0)
        return (
            "\n\n【用户中途补充的改进意见（最高优先级，请立即采纳并调整对应代码与尺寸后再验证提交）】\n"
            + "\n".join(f"- {n}" for n in notes)
        )

    @function_tool
    def read_doc(names: list[str]) -> str:
        """Read official SimpleCADAPI API reference docs or Skill pages (Rule R13)."""
        if on_stage:
            on_stage("read_doc")
        t0 = time.perf_counter()
        res = read_full_api_docs([str(x) for x in names])
        _emit_trace("read_doc", ", ".join(str(x) for x in names[:6]), True, int((time.perf_counter() - t0) * 1000))
        return res + _drain_steering_suffix()

    @function_tool
    def list_ops(query: str = "") -> str:
        """Search the live SimpleCADAPI operation catalog (`sca ops`) by keyword."""
        if on_stage:
            on_stage("list_ops")
        t0 = time.perf_counter()
        res = list_catalog_ops(query)
        _emit_trace("list_ops", query or "all", True, int((time.perf_counter() - t0) * 1000))
        return res + _drain_steering_suffix()

    @function_tool
    def list_files() -> str:
        """List workspace files and their SimpleCAD notebook metadata/parameters."""
        if on_stage:
            on_stage("list_files")
        t0 = time.perf_counter()
        files = list_workspace_files(workspace_dir)
        _emit_trace("list_files", f"{len(files)} files", True, int((time.perf_counter() - t0) * 1000))
        return json.dumps(files, ensure_ascii=False, indent=2) + _drain_steering_suffix()

    @function_tool
    def read_file(path: str) -> str:
        """Read an existing .py file inside the modeling workspace."""
        if on_stage:
            on_stage("read_file")
        t0 = time.perf_counter()
        try:
            text = read_workspace_file(workspace_dir, path)
            _emit_trace("read_file", path, True, int((time.perf_counter() - t0) * 1000))
            return text + _drain_steering_suffix()
        except Exception as exc:
            _emit_trace("read_file", f"{path}: {exc}", False, int((time.perf_counter() - t0) * 1000))
            return f"读取文件失败（{path}）：{exc}" + _drain_steering_suffix()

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
                + _drain_steering_suffix()
            )
        try:
            res = write_workspace_file(workspace_dir, path, content)
            last_written_files[path] = content
            checked_severe.clear()
            if on_live_update:
                on_live_update(
                    {
                        "path": res["path"],
                        "kind": _infer_file_kind(res["path"], content),
                        "size": res["bytes"],
                        "status": "written",
                        "content": content,
                    }
                )
            _emit_trace("write_file", f"{res['path']} ({res['bytes']}B)", True, int((time.perf_counter() - t0) * 1000))
            return json.dumps(res, ensure_ascii=False) + _drain_steering_suffix()
        except Exception as exc:
            _emit_trace("write_file", f"{path}: {exc}", False, int((time.perf_counter() - t0) * 1000))
            return f"写入工作区文件失败（{path}）：{exc}" + _drain_steering_suffix()

    @function_tool
    def run_notebook(path: str, overrides_json: str = "") -> str:
        """Run a Marimo part or assembly notebook (with cell cache and interference checks)."""
        if on_stage:
            on_stage("run_notebook")
        if on_live_update:
            on_live_update({"path": path, "status": "running", "error": ""})
        t0 = time.perf_counter()
        overrides = _parse_json_dict(overrides_json)
        nb_res = run_workspace_notebook(
            workspace_dir,
            path,
            overrides=overrides,
            cache=not is_baseline_infra(),
            timeout_s=max(timeout_s, 90),
            project_root=project_root,
            live_preview_dir=live_preview_dir,
        )
        ok = nb_res["returncode"] == 0 and nb_res["product_kind"] != "None"
        summary_nb = nb_res.get("summary") or {}
        fam_count = count_part_families([str(pt.get("id") or "") for pt in (summary_nb.get("parts") or [])])
        if ok and nb_res["product_kind"] in {"Assembly", "Part"}:
            entry_families[path] = fam_count
            if not overrides:
                checked_severe[path.strip()] = [
                    p for p in (nb_res.get("interference_pairs") or []) if p.get("severe")
                ]
            if not is_scratch_notebook_name(path):
                last_good_notebook.append((path, nb_res["product_kind"], fam_count))
        if on_live_update:
            summary = nb_res.get("summary") or {}
            on_live_update(
                {
                    "path": path,
                    "kind": nb_res["product_kind"].lower() if nb_res["product_kind"] in {"Part", "Assembly"} else "module",
                    "status": "passed" if ok else "failed",
                    "volume": summary.get("volume"),
                    "part_count": len(summary.get("parts") or []),
                    "error": "" if ok else nb_res["stderr"][:200],
                    "live_preview_updated": bool(nb_res.get("live_preview_updated")),
                    "live_parts": nb_res.get("live_parts") or [],
                }
            )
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
            dyn_hits = nb_res.get("dynamic_interference_pairs") or []
            if floating:
                hint += "\n警告：检测到悬浮孤立部件（floating_parts 非空），请检查定位/配合坐标。"
            if severe_hits:
                hint += "\n警告：检测到严重实体干涉：" + json.dumps(severe_hits, ensure_ascii=False)
            if dyn_hits:
                hint += "\n警告：检测到运动行程中发生碰撞干涉：" + json.dumps(dyn_hits, ensure_ascii=False)
        llm_payload = (
            {k: v for k, v in nb_res.items() if k not in {"live_parts", "live_preview_updated"}}
            if not is_baseline_infra()
            else nb_res
        )
        return json.dumps(llm_payload, ensure_ascii=False, indent=2) + hint + _drain_steering_suffix()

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
        severe_hits = [p for p in (prev_res.get("interference_pairs") or []) if p.get("severe")]
        if prev_res["returncode"] == 0:
            pkind = "Assembly" if (prev_res.get("summary") or {}).get("solid_count", 0) > 1 else "Part"
            pfams = count_part_families([str(pt.get("id") or "") for pt in ((prev_res.get("summary") or {}).get("parts") or [])])
            entry_families[path] = pfams
            if not overrides:
                checked_severe[path.strip()] = severe_hits
            if not is_scratch_notebook_name(path):
                last_good_notebook.append((path, pkind, pfams))
        if on_live_update:
            on_live_update(
                {
                    "path": path,
                    "status": "passed" if (ok and bool(vrev.get("ok", True)) and not severe_hits) else "failed",
                }
            )
        vdetail = f" · 视觉:{'通过' if vrev.get('ok', True) else '不通过'}" if vrev.get("enabled") else ""
        if severe_hits:
            vdetail += f" · 严重干涉:{len(severe_hits)}对"
        _emit_trace(
            "render_preview",
            f"{path} rc={prev_res['returncode']} ({prev_res['duration_ms']}ms){vdetail}",
            ok and bool(vrev.get("ok", True)) and not severe_hits,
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
        extra_warn = ""
        if severe_hits:
            extra_warn = (
                "\n警告：检测到严重实体干涉（即使视觉审图通过也必须先修复，否则提交后硬校验必失败）："
                + json.dumps(severe_hits, ensure_ascii=False)
            )
        return json.dumps(payload, ensure_ascii=False, indent=2) + extra_warn + _drain_steering_suffix()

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
        return json.dumps(res, ensure_ascii=False, indent=2) + hint + _drain_steering_suffix()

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
        notes = consume_steering_fn() if consume_steering_fn else []
        if notes:
            _emit_trace("steer_applied", "拦截提交并应用用户中途意见: " + " | ".join(notes)[:140], True, 0)
            return (
                "暂缓提交：用户在建模过程中提出了新的改进意见，请先据此修改工作区代码并运行 run_notebook 验证通过后再提交：\n"
                + "\n".join(f"- {n}" for n in notes)
            )
        entry_clean = str(entry or "").strip()
        if not entry_clean or not (workspace_dir / entry_clean).is_file():
            avail = [f["path"] for f in list_workspace_files(workspace_dir)]
            return f"入口文件 `{entry_clean}` 不存在（当前文件：{avail}），请先 write_file 后再提交。"
        main_target = str(preferred_entry or "product.py").strip() or "product.py"
        if is_scratch_notebook_name(entry_clean) and (workspace_dir / main_target).is_file():
            return (
                f"拒绝提交：`{entry_clean}` 是临时调试/二分文件，禁止作为最终成品提交。"
                f"请直接修复主装配入口 `{main_target}` 并运行 run_notebook 验证后再提交。"
            )
        if min_part_families > 0:
            fam_cnt = entry_families.get(entry_clean)
            if fam_cnt is None:
                chk_sub = run_workspace_notebook(workspace_dir, entry_clean, cache=True, timeout_s=min(int(timeout_s or 90), 90), project_root=project_root)
                sub_parts = ((chk_sub.get("summary") or {}).get("parts") or [])
                fam_cnt = count_part_families([str(pt.get("id") or "") for pt in sub_parts])
                entry_families[entry_clean] = fam_cnt
            if fam_cnt > 0 and fam_cnt < min_part_families:
                return (
                    f"拒绝提交：当前入口 `{entry_clean}` 仅包含 {fam_cnt} 类部件，"
                    f"较之前版本大幅删减了核心结构（至少应保留 {min_part_families} 类部件）。"
                    f"请修复主装配入口 `{main_target}` 而非删除零件！"
                )
        severe_hits = checked_severe.get(entry_clean)
        if severe_hits is None:
            nb_chk = run_workspace_notebook(
                workspace_dir,
                entry_clean,
                overrides=_parse_json_dict(params_json),
                cache=True,
                timeout_s=min(int(timeout_s or 90), 90),
                project_root=project_root,
            )
            if nb_chk["returncode"] != 0:
                counters["interference_gate"] += 1
                if counters["interference_gate"] <= 2:
                    _emit_trace(
                        "verify_gate",
                        f"{entry_clean} 运行报错，拦截提交",
                        False,
                        int((time.perf_counter() - t0) * 1000),
                    )
                    return (
                        f"拒绝提交：入口 `{entry_clean}` 运行报错：\n"
                        f"{nb_chk['stderr'][:1200]}\n"
                        "请修复后重新运行 run_notebook 再提交。"
                    )
            severe_hits = [
                p for p in (nb_chk.get("interference_pairs") or []) if p.get("severe")
            ]
            checked_severe[entry_clean] = severe_hits
        if severe_hits and counters["interference_gate"] < 2:
            counters["interference_gate"] += 1
            lines = [
                f"{p.get('a', '')}({p.get('a_name', '')}) <-> {p.get('b', '')}({p.get('b_name', '')}) "
                f"重叠 {float(p.get('volume_mm3') or 0.0):.1f}mm³({float(p.get('ratio') or 0.0) * 100.0:.1f}%)"
                for p in severe_hits[:6]
            ]
            _emit_trace(
                "verify_gate",
                f"拦截严重干涉提交 ({len(severe_hits)} 对)",
                False,
                int((time.perf_counter() - t0) * 1000),
            )
            return (
                "拒绝提交：检测到严重实体体积干涉，直接提交会导致最终校验失败：\n"
                + "\n".join(f"- {line}" for line in lines)
                + "\n请检查装配 Placement 定位基准（注意 demo_phase=0 时各关节附加偏移必须严格为 0，不能加非零初相角！）"
                "或零件避让间隙，用 write_file 修复并运行 run_notebook 验证零严重干涉后再提交。"
            )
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
        notes = consume_steering_fn() if consume_steering_fn else []
        if notes:
            _emit_trace("steer_applied", "拦截提交并应用用户中途意见: " + " | ".join(notes)[:140], True, 0)
            return (
                "暂缓提交：用户在建模过程中提出了新的改进意见，请先据此修改模型代码后再重新提交：\n"
                + "\n".join(f"- {n}" for n in notes)
            )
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

    async def _run_async(prompt_text: str) -> str:
        t_run = time.perf_counter()
        result: Any = None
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
            concise_instructions = (
                system_instructions
                + "\n\n【执行效率纪律】保持单轮推理简明扼要，避免在思考中冗长推导导致长度截断；"
                "直接分步调用 write_file、run_notebook、render_preview 与 submit_workspace 完成建模。"
            )
            agent = Agent(
                name="SimpleCADAgent",
                instructions=concise_instructions,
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
            result = Runner.run_streamed(agent, input=prompt_text, max_turns=max_turns)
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
            if on_usage is not None and result is not None:
                try:
                    u = getattr(getattr(result, "context_wrapper", None), "usage", None)
                    inp = int(getattr(u, "input_tokens", 0) or 0)
                    out = int(getattr(u, "output_tokens", 0) or 0)
                    tot = int(getattr(u, "total_tokens", 0) or (inp + out))
                    reqs = int(getattr(u, "requests", 0) or 0)
                    if tot == 0 and getattr(result, "raw_responses", None):
                        for rr in result.raw_responses:
                            ru = getattr(rr, "usage", None)
                            if ru is not None:
                                reqs += 1
                                inp += int(getattr(ru, "input_tokens", 0) or getattr(ru, "prompt_tokens", 0) or 0)
                                out += int(getattr(ru, "output_tokens", 0) or getattr(ru, "completion_tokens", 0) or 0)
                        tot = inp + out
                    on_usage(
                        {
                            "model": settings.model,
                            "harness": "openai-agents",
                            "latency_ms": int((time.perf_counter() - t_run) * 1000),
                            "usage": {
                                "requests": reqs,
                                "input_tokens": inp,
                                "output_tokens": out,
                                "total_tokens": tot,
                            },
                        }
                    )
                except Exception:
                    pass
            await client.close()

    env_max_turns = os.environ.get("CADAGENT_HARNESS_MAX_TURNS", "").strip()
    if env_max_turns:
        try:
            max_turns = max(12, min(80, int(env_max_turns)))
        except ValueError:
            pass

    def _try_recover_workspace() -> bool:
        if submitted.get("plan") is not None:
            return True
        best = select_best_workspace_entry(workspace_dir, last_good_notebook, preferred_entry=preferred_entry)
        candidates = ([best] if best else []) + [
            str(f["path"])
            for f in list_workspace_files(workspace_dir)
            if not is_scratch_notebook_name(str(f.get("path") or ""))
            and (f.get("kind") == "assembly" or f.get("path") == "product.py")
        ]
        seen: set[str] = set()
        for cand in candidates:
            if not cand or cand in seen:
                continue
            seen.add(cand)
            chk = run_workspace_notebook(workspace_dir, cand, timeout_s=min(int(timeout_s or 120), 120), project_root=project_root)
            if chk.get("returncode") == 0 and chk.get("product_kind") in {"Assembly", "Part"}:
                fam = count_part_families([str(pt.get("id") or "") for pt in ((chk.get("summary") or {}).get("parts") or [])])
                last_good_notebook.append((cand, str(chk.get("product_kind") or ""), fam))
                return True
        return False

    final_text = ""
    current_prompt = user_prompt
    for attempt in range(3):
        try:
            final_text = asyncio.run(_run_async(current_prompt))
            break
        except MaxTurnsExceeded as exc:
            _emit_trace("max_turns", f"达到最大轮次上限 ({max_turns})，尝试自动提交已验证工作区", False, 0)
            final_text = ""
            if not _try_recover_workspace():
                raise exc
            break
        except ModelBehaviorError as exc:
            msg = str(exc)
            is_len = ("length" in msg.lower()) or ("no assistant text" in msg.lower())
            if is_len and attempt < 2:
                _emit_trace("length_retry", f"单轮输出超出长度上限，续接重试 ({attempt + 1}/2)", False, 0)
                existing = [str(f.get("path") or "") for f in list_workspace_files(workspace_dir)]
                existing_note = f"当前工作区已有文件：{existing}。" if existing else "当前工作区尚未写入零件文件。"
                current_prompt = (
                    f"{user_prompt}\n\n"
                    f"【续接执行指令（第 {attempt + 1} 次恢复）】上一轮因单次思考/输出过长触发 length 中断。"
                    f"{existing_note}"
                    "请不要再在思考中做冗长推导或总结，立即精简推理并分步调用工具："
                    "用 write_file 写入各零件和 product.py -> 用 run_notebook 验证通过 -> 立即 submit_workspace。"
                )
                continue
            _emit_trace("length_retry", f"续接失败: {msg[:120]}", False, 0)
            if _try_recover_workspace():
                final_text = ""
                break
            raise ValueError(
                "模型单轮推理超出输出长度上限，未能完成提交；建议点击「继续自动修复」或「简化特征重试」。"
            ) from exc

    if submitted.get("plan") is not None:
        return submitted["plan"]

    if final_text.strip():
        try:
            parsed = parse_json(final_text)
            if isinstance(parsed, dict) and ("code" in parsed or "features" in parsed or "entry" in parsed or "part" in parsed):
                return parsed
        except Exception:
            pass

    best_entry = select_best_workspace_entry(workspace_dir, last_good_notebook, preferred_entry=preferred_entry)
    if best_entry and (workspace_dir / best_entry).is_file():
        _emit_trace("submit_workspace", f"{Path(best_entry).stem} ({best_entry}) [auto-submit]", True, 0)
        return {
            "part": Path(best_entry).stem,
            "summary": f"SimpleCADAPI 多文件工作区：{best_entry}",
            "params": {},
            "features": [
                {
                    "id": "sca_notebook",
                    "op": "sca_notebook",
                    "args": {"entry": best_entry, "workspace": str(workspace_dir.resolve())},
                    "note": f"SimpleCADAPI Marimo 工作区入口 ({best_entry})",
                }
            ],
            "checks": [
                {"id": "solid_valid", "kind": "geometry", "expected": True},
                {"id": "volume_positive", "kind": "geometry", "expected": True},
            ],
            "assumptions": [],
        }

    raise ValueError("openai-agents Harness 未提交最终模型。")
