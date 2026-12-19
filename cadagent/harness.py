"""Codex-style Agent Harness loop for SimpleCADAPI modeling.

Allows the LLM to inspect full SimpleCADAPI docs (Rule R13) and run quick
sandboxed geometry probes (``ql``, ``bbox``, ``constraint_report``) before
submitting the final parametric model, while recording a structured execution
trace for debugging and UI visualization.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from .sandbox import execute
from .sca_docs import _DOCS_DIRS, list_catalog_ops, read_skill_page

MAX_HARNESS_STEPS = 8


def read_full_api_docs(names: list[str], *, max_chars: int = 9000) -> str:
    """Read full SimpleCADAPI markdown docs (including Parameters/Returns) or skill pages."""
    sections: list[str] = []
    total = 0
    for raw_name in names[:8]:
        name = str(raw_name).strip()
        stem = name.removesuffix(".md")
        if not stem:
            continue
        found_text = ""
        for folder in _DOCS_DIRS:
            path = folder / f"{stem}.md"
            if path.exists():
                found_text = path.read_text(encoding="utf-8", errors="replace").strip()
                break
        if not found_text:
            found_text = read_skill_page(name, max_chars=2800) or ""
        if not found_text:
            found_text = f"# {stem}\n未找到同名文档，请确认函数全名或 Skill 页面路径（如 make_sketch_rsketch / ql-recipes.md）。"
        snippet = found_text[:2800]
        if total + len(snippet) > max_chars and sections:
            break
        sections.append(snippet)
        total += len(snippet)
    return "\n\n---\n\n".join(sections) if sections else "未指定有效文档名。"


def run_probe(
    code: str,
    params: dict[str, Any],
    probe_dir: Path,
    project_root: Path,
    timeout_s: int = 20,
) -> dict[str, Any]:
    """Run a read-only SimpleCADAPI geometry/QL probe inside the AST sandbox."""
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe_py = probe_dir / "probe.py"
    lines = [
        '"""SimpleCADAPI Harness Probe."""',
        "import math",
        "import simplecadapi as scad",
        "from simplecadapi import ql",
        "from cadagent.cadlib import sca_helpers as cad_helpers",
        "hlp = cad_helpers",
        "H = cad_helpers",
        "",
        "P = " + repr(dict(params or {})),
        "",
        code.strip(),
        "",
    ]
    probe_py.write_text("\n".join(lines), encoding="utf-8")
    res = execute(probe_py, probe_dir, project_root, timeout_s=min(timeout_s, 25))
    return {
        "returncode": res.returncode,
        "stdout": (res.stdout or "")[-2000:],
        "stderr": (res.stderr or "")[-2000:],
        "duration_ms": res.duration_ms,
    }


def run_sca_harness(
    *,
    llm_complete: Callable[[list[dict[str, str]]], tuple[dict[str, Any], dict[str, Any]]],
    initial_messages: list[dict[str, str]],
    probe_root: Path,
    project_root: Path,
    timeout_s: int,
    on_trace: Callable[[dict[str, Any]], None] | None = None,
    on_stage: Callable[[str | None], None] | None = None,
    require_probe: bool = False,
) -> dict[str, Any]:
    """Execute up to ``MAX_HARNESS_STEPS`` of doc-read / probe before model submission.

    ``llm_complete(messages)`` must return ``(parsed_json_dict, meta_dict)``.
    If ``require_probe`` is True on a complex request and step 1 attempts to skip
    directly to final submission without probing, hold submission once so the
    agent runs a ``probe`` verification first (teacher Role 3/4 Verify-First).
    """
    messages = list(initial_messages)
    probe_idx = 0
    probe_nudged = False

    for step in range(1, MAX_HARNESS_STEPS + 1):
        if on_stage:
            on_stage(None)
        started = time.perf_counter()
        payload, meta = llm_complete(messages)
        action = str(payload.get("action") or "").strip().lower()

        if action == "read_doc":
            if on_stage:
                on_stage(action)
            names = payload.get("names") or payload.get("docs") or []
            if isinstance(names, str):
                names = [names]
            docs_text = read_full_api_docs([str(x) for x in names])
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "read_doc",
                        "detail": ", ".join(str(x) for x in names[:6]),
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "以下是请求的 SimpleCADAPI 官方文档（Rule R13），请据此继续探针或直接提交最终模型 JSON：\n\n"
                        + docs_text
                    ),
                }
            )
            continue

        if action == "list_ops":
            if on_stage:
                on_stage("list_ops")
            query = str(payload.get("query") or payload.get("keyword") or "")
            ops_text = list_catalog_ops(query)
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "list_ops",
                        "detail": query or "all",
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "SimpleCADAPI 实时操作目录（`sca ops`）：\n\n"
                        + ops_text
                        + "\n\n如需详细参数说明请调用 read_doc，或直接执行 probe / 提交最终模型 JSON。"
                    ),
                }
            )
            continue

        if action == "probe":
            if on_stage:
                on_stage(action)
            probe_idx += 1
            code = str(payload.get("code") or "")
            params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
            probe_res = run_probe(
                code,
                params,
                probe_root / f"probe_{probe_idx}",
                project_root,
                timeout_s=timeout_s,
            )
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "probe",
                        "detail": f"rc={probe_res['returncode']} ({probe_res['duration_ms']}ms)",
                        "ok": probe_res["returncode"] == 0,
                        "stdout": probe_res["stdout"][:400],
                        "stderr": probe_res["stderr"][:400],
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            diagnostic_hint = ""
            if probe_res["returncode"] != 0:
                err_low = probe_res["stderr"].lower()
                if "get_faces" in err_low or "get_edges" in err_low or "get_wires" in err_low:
                    diagnostic_hint = "\n提示（Rule R6）：复数 getter（get_faces/get_edges/get_wires）不支持无参调用，请改用 ql.faces().resolve(shape) / ql.edges().resolve(shape)。"
                elif "translate_rsolid" in err_low or "rotate_rsolid" in err_low:
                    diagnostic_hint = "\n提示：请使用 scad.translate_shape / scad.rotate_shape。"
                elif "'float' object has no attribute" in err_low or "has no attribute 'probe_summary'" in err_low:
                    diagnostic_hint = "\n提示：变量名 H 被高度数值覆盖了，请改用 cad_helpers.probe_summary(RESULT) 或 cad_helpers.safe_fillet(...)。"
                elif "make_interpolated_spline_rwire" in err_low and "typeerror" in err_low:
                    diagnostic_hint = "\n提示：make_interpolated_spline_rwire 仅接受关键字参数 points=... 和 periodic=True/False（不是 closed=True）。"
            elif "'floating_parts': [{" in probe_res["stdout"] or '"floating_parts": [{' in probe_res["stdout"]:
                diagnostic_hint = "\n警告：cad_helpers.probe_summary 检测到存在悬浮孤立部件（floating_parts 非空），请检查定位坐标后再提交最终模型！"
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "探针执行结果：\n"
                        + json.dumps(probe_res, ensure_ascii=False, indent=2)
                        + diagnostic_hint
                        + "\n请根据探针结果修正或提交最终模型 JSON（不要再重复相同探针）。"
                    ),
                }
            )
            continue

        # Enforce teacher's Verify-First gate on complex tasks when requested
        if require_probe and probe_idx == 0 and not probe_nudged:
            probe_nudged = True
            if on_stage:
                on_stage("verify_gate")
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "verify_gate",
                        "detail": "复杂任务要求先执行至少一次 probe 校验",
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "规范检查（Role 3/4 Verify-First）：这是一个复杂结构或装配体任务。"
                        "在提交最终模型前，请先返回一个 {\"action\": \"probe\", \"params\": {...}, \"code\": \"...\"} "
                        "试算关键特征/装配代码并调用 cad_helpers.probe_summary(RESULT) 验证有效体积、分件包围盒、前后轴向一致性与是否存在悬浮孤立部件，"
                        "确认探针输出全部正常后再提交最终模型 JSON。"
                    ),
                }
            )
            continue

        # submit_model or direct ModelPlan payload
        if action == "submit_model":
            payload = {k: v for k, v in payload.items() if k != "action"}
        if on_trace:
            on_trace(
                {
                    "step": step,
                    "action": "submit_model",
                    "detail": str(payload.get("part") or "model"),
                    "ok": True,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "model": meta.get("model", ""),
                }
            )
        return payload

    raise ValueError(f"Agent Harness 超过最大工具步数（{MAX_HARNESS_STEPS} 步）仍未提交最终模型。")
