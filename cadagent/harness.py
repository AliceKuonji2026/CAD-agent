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
from .sca_docs import _DOCS_DIRS, is_baseline_infra, list_catalog_ops, read_skill_page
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

MAX_HARNESS_STEPS = 24

HARNESS_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_doc",
            "description": "查阅 SimpleCADAPI 官方 API 文档或 Skill 页面（Rule R13）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "API 函数名或 Skill 页面路径列表，如 ['make_interpolated_spline_rwire', 'ql-recipes.md']",
                    }
                },
                "required": ["names"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_ops",
            "description": "按关键字查询 SimpleCADAPI 实时操作目录（sca ops）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键字，如 spline / gear / loft"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "写入一个 SimpleCAD Marimo Notebook 零件或装配体模块文件到工作区。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对工作区路径，如 base_plate.py 或 product.py"},
                    "content": {"type": "string", "description": "完整的 Python Marimo 笔记本源码"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取工作区中已有的 .py 文件内容。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "相对路径"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出当前工作区的所有文件及其参数/依赖信息。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_notebook",
            "description": "运行工作区中的某个零件或装配体 Notebook（带 Cell 缓存、悬浮与实体验证）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要运行的 .py 文件路径"},
                    "overrides": {"type": "object", "description": "可选参数覆盖字典"},
                    "through": {"type": "integer", "description": "可选：只运行到第 N 个 Cell"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_preview",
            "description": "渲染工作区入口模型的四视图截图，并调用视觉模型检查外观光顺度、零件比例、定位贴合度与穿模问题。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要渲染预览的 .py 入口文件，如 product.py"},
                    "overrides": {"type": "object", "description": "可选参数覆盖字典"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "probe",
            "description": "单脚本模式下的沙箱几何/约束试算探针。",
            "parameters": {
                "type": "object",
                "properties": {
                    "params": {"type": "object", "description": "参数字典"},
                    "code": {"type": "string", "description": "试算代码（通常调用 cad_helpers.probe_summary(RESULT)）"},
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_workspace",
            "description": "提交已通过验证的多文件 Marimo 工作区入口模型作为最终产物。",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry": {"type": "string", "description": "总装入口文件名，如 product.py"},
                    "part": {"type": "string", "description": "简短英文 snake_case 模型名"},
                    "summary": {"type": "string", "description": "一句中文简介"},
                    "params": {"type": "object", "description": "入口顶层可调数值参数字典"},
                    "checks": {"type": "array", "items": {"type": "object"}, "description": "几何与尺寸校验项"},
                    "assumptions": {"type": "array", "items": {"type": "string"}, "description": "工程假设"},
                },
                "required": ["entry", "part", "summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_model",
            "description": "单脚本模式下提交最终参数化 SimpleCADAPI 模型。",
            "parameters": {
                "type": "object",
                "properties": {
                    "part": {"type": "string", "description": "简短英文 snake_case 零件名"},
                    "summary": {"type": "string", "description": "一句中文简介"},
                    "params": {"type": "object", "description": "数值参数字典"},
                    "code": {"type": "string", "description": "将最终几何体赋值给 RESULT 的脚本"},
                    "checks": {"type": "array", "items": {"type": "object"}, "description": "校验项"},
                    "assumptions": {"type": "array", "items": {"type": "string"}, "description": "工程假设"},
                },
                "required": ["part", "summary", "params", "code"],
            },
        },
    },
]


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


def _diagnostic_hint_from_stderr(err_text: str) -> str:
    err_low = (err_text or "").lower()
    if "make_spur_gear_rsolid" in err_low or "make_helical_gear_rsolid" in err_low or "make_ball_bearing" in err_low:
        return (
            "\n提示（标准件命名空间）：齿轮与轴承位于 `scad.std.*`，请调用 "
            "`scad.std.gear.make_spur_gear_rsolid(n_teeth=z, module=m, pressure_angle=20.0, gear_height=h)` "
            "或 `scad.std.bearing.make_ball_bearing_rassembly(...)`。"
        )
    if "forbidden import" in err_low:
        return "\n提示（沙箱规则）：探针和脚本仅可使用预置的 `scad`、`math`、`ql`、`cad_helpers`，禁止导入 `time`、`os`、`sys` 等模块。"
    if "get_faces" in err_low or "get_edges" in err_low or "get_wires" in err_low:
        return "\n提示（Rule R6）：复数 getter（get_faces/get_edges/get_wires）不支持无参调用，请改用 ql.faces().resolve(shape) / ql.edges().resolve(shape)。"
    if "translate_rsolid" in err_low or "rotate_rsolid" in err_low:
        return "\n提示：请使用 scad.translate_shape / scad.rotate_shape。"
    if "'float' object has no attribute" in err_low or "has no attribute 'probe_summary'" in err_low:
        return "\n提示：变量名 H 被高度数值覆盖了，请改用 cad_helpers.probe_summary(RESULT) 或 cad_helpers.safe_fillet(...)。"
    if "make_interpolated_spline_rwire" in err_low and "typeerror" in err_low:
        return "\n提示：make_interpolated_spline_rwire 仅接受关键字参数 points=... 和 periodic=True/False（不是 closed=True）。"
    if "override them together" in err_low or "also defines" in err_low:
        return "\n提示（Marimo Cell）：请把每个可调参数单独放在各自的 @app.cell 中，以便独立覆盖与缓存。"
    if "tool.simplecadapi" in err_low or "notebookconfigerror" in err_low:
        return '\n提示（SimpleCAD Header）：Marimo 笔记本顶部必须包含 PEP 723 脚本头 `# /// script` + `# [tool.simplecadapi]`（允许键：id, revision, kind, tolerance_profile, inputs）。'
    if "productnotfounderror" in err_low or "is not a product" in err_low:
        return '\n提示（SimpleCAD Product）：笔记本中必须有且仅有一个未被其他 cell 消费的顶层 `Part` 或 `Assembly`，且其 `part_id`/`assembly_id` 必须与脚本头 `[tool.simplecadapi] id` 完全一致！'
    return ""


def _infer_file_kind(path: str, content: str) -> str:
    if "make_assembly_rassembly" in content or Path(path).name == "product.py":
        return "assembly"
    if "make_part_rpart" in content:
        return "part"
    return "module"


def run_sca_harness(
    *,
    llm_complete: Callable[[list[dict[str, str]]], tuple[dict[str, Any], dict[str, Any]]],
    initial_messages: list[dict[str, str]],
    probe_root: Path,
    project_root: Path,
    timeout_s: int,
    workspace_dir: Path | None = None,
    on_trace: Callable[[dict[str, Any]], None] | None = None,
    on_stage: Callable[[str | None], None] | None = None,
    require_probe: bool = False,
    visual_review_fn: Callable[[Path, str], dict[str, Any]] | None = None,
    consume_steering_fn: Callable[[], list[str]] | None = None,
    on_live_update: Callable[[dict[str, Any]], None] | None = None,
    live_preview_dir: Path | None = None,
    preferred_entry: str = "",
    min_part_families: int = 0,
) -> dict[str, Any]:
    """Execute up to ``MAX_HARNESS_STEPS`` of doc-read / workspace / probe before model submission.

    ``llm_complete(messages)`` must return ``(parsed_json_dict, meta_dict)``.
    If ``require_probe`` is True on a complex request and step 1 attempts to skip
    directly to final submission without probing or running a notebook, hold
    submission once so the agent verifies first (teacher Role 3/4 Verify-First).
    """
    messages = list(initial_messages)
    probe_idx = 0
    notebook_runs = 0
    preview_idx = 0
    probe_nudged = False
    last_written_files: dict[str, str] = {}
    last_good_notebook: list[tuple[str, str, int]] = []
    entry_families: dict[str, int] = {}
    checked_severe: dict[str, list[dict[str, Any]]] = {}
    interference_gate_count = 0

    def _deadline_note(cur_turn: int) -> str:
        if cur_turn >= MAX_HARNESS_STEPS - 2:
            return f"\n【步数预警】当前已是第 {cur_turn}/{MAX_HARNESS_STEPS} 轮，请下一步立即调用 submit_workspace 或 submit_model 提交最终模型！"
        return ""

    def _drain_steering(step_idx: int, model_name: str = "") -> str:
        notes = consume_steering_fn() if consume_steering_fn else []
        if not notes:
            return ""
        if on_trace:
            on_trace(
                {
                    "step": step_idx,
                    "action": "steer_applied",
                    "detail": " | ".join(notes)[:160],
                    "ok": True,
                    "latency_ms": 0,
                    "model": model_name,
                }
            )
        return (
            "\n\n【用户中途补充的改进意见（最高优先级，请立即采纳并调整对应代码与尺寸后再验证提交）】\n"
            + "\n".join(f"- {n}" for n in notes)
        )

    llm_turns = 0
    step = 0
    while llm_turns < MAX_HARNESS_STEPS and step < MAX_HARNESS_STEPS * 4:
        step += 1
        if on_stage:
            on_stage(None)
        started = time.perf_counter()
        payload, meta = llm_complete(messages)
        if not meta.get("queued"):
            llm_turns += 1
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
                        "以下是请求的 SimpleCADAPI 官方文档（Rule R13），请据此继续探针、编写工作区模块或提交最终模型 JSON：\n\n"
                        + docs_text
                        + _drain_steering(step, meta.get("model", ""))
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
                        + "\n\n如需详细参数说明请调用 read_doc，或继续 write_file / run_notebook / probe / 提交最终模型。"
                        + _drain_steering(step, meta.get("model", ""))
                    ),
                }
            )
            continue

        if action == "write_file":
            if on_stage:
                on_stage("write_file")
            rel_path = str(payload.get("path") or "").strip()
            content = str(payload.get("content") or "")
            ok = True
            try:
                if workspace_dir is None:
                    raise ValueError("workspace_dir is not configured")
                if rel_path in last_written_files and last_written_files[rel_path] == content:
                    ok = False
                    reply = (
                        f"警告：`{rel_path}` 的内容与上次写入完全相同，未产生任何修改！请勿重复写入相同文件。"
                        "如果需要修改几何/装配位置，请实际更改代码（例如调整 Placement 坐标或零件尺寸）；"
                        "如果各模块已就绪，请调用 run_notebook 验证或 submit_workspace 提交。"
                    )
                    detail = f"{rel_path} (duplicate)"
                else:
                    res = write_workspace_file(workspace_dir, rel_path, content)
                    last_written_files[rel_path] = content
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
                    reply = (
                        "工作区文件已写入：\n"
                        + json.dumps(res, ensure_ascii=False, indent=2)
                        + "\n请继续 write_file 其他模块，或调用 run_notebook 验证该模块。"
                    )
                    detail = f"{res['path']} ({res['bytes']}B)"
            except Exception as exc:
                ok = False
                reply = f"写入工作区文件失败（{rel_path}）：{exc}\n请修正后重新 write_file。"
                detail = f"{rel_path}: {exc}"
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "write_file",
                        "detail": detail,
                        "ok": ok,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            messages.append({"role": "user", "content": reply + _deadline_note(llm_turns) + _drain_steering(step, meta.get("model", ""))})
            continue

        if action == "read_file":
            if on_stage:
                on_stage("read_file")
            rel_path = str(payload.get("path") or "").strip()
            ok = True
            try:
                if workspace_dir is None:
                    raise ValueError("workspace_dir is not configured")
                text = read_workspace_file(workspace_dir, rel_path)
                reply = f"文件 `{rel_path}` 内容：\n\n```python\n{text}\n```"
                detail = rel_path
            except Exception as exc:
                ok = False
                reply = f"读取工作区文件失败（{rel_path}）：{exc}"
                detail = f"{rel_path}: {exc}"
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "read_file",
                        "detail": detail,
                        "ok": ok,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            messages.append({"role": "user", "content": reply + _deadline_note(llm_turns) + _drain_steering(step, meta.get("model", ""))})
            continue

        if action == "list_files":
            if on_stage:
                on_stage("list_files")
            files = list_workspace_files(workspace_dir) if workspace_dir is not None else []
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "list_files",
                        "detail": f"{len(files)} files",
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
                        "当前工作区文件列表：\n"
                        + json.dumps(files, ensure_ascii=False, indent=2)
                        + _drain_steering(step, meta.get("model", ""))
                    ),
                }
            )
            continue

        if action == "run_notebook":
            if on_stage:
                on_stage("run_notebook")
            notebook_runs += 1
            rel_path = str(payload.get("path") or "").strip()
            overrides = payload.get("overrides") if isinstance(payload.get("overrides"), dict) else {}
            through = payload.get("through")
            if workspace_dir is None:
                nb_res: dict[str, Any] = {
                    "returncode": -1,
                    "duration_ms": 0,
                    "entry": rel_path,
                    "product_kind": "None",
                    "cells": [],
                    "params": {},
                    "summary": {},
                    "interference_pairs": [],
                    "stdout": "",
                    "stderr": "workspace_dir is not configured",
                }
            else:
                if on_live_update:
                    on_live_update({"path": rel_path, "status": "running", "error": ""})
                nb_res = run_workspace_notebook(
                    workspace_dir,
                    rel_path,
                    overrides=overrides,
                    through=int(through) if isinstance(through, int) else None,
                    cache=not is_baseline_infra(),
                    timeout_s=timeout_s,
                    project_root=project_root,
                    live_preview_dir=live_preview_dir,
                )
            ok = nb_res["returncode"] == 0 and nb_res["product_kind"] != "None"
            summary_nb = nb_res.get("summary") or {}
            fam_cnt = count_part_families([str(pt.get("id") or "") for pt in (summary_nb.get("parts") or [])])
            if ok and nb_res["product_kind"] in {"Assembly", "Part"}:
                entry_families[rel_path] = fam_cnt
                if not overrides:
                    checked_severe[rel_path.strip()] = [
                        p for p in (nb_res.get("interference_pairs") or []) if p.get("severe")
                    ]
                if not is_scratch_notebook_name(rel_path):
                    last_good_notebook.append((rel_path, nb_res["product_kind"], fam_cnt))
            if on_live_update:
                summary = nb_res.get("summary") or {}
                on_live_update(
                    {
                        "path": rel_path,
                        "kind": nb_res["product_kind"].lower() if nb_res["product_kind"] in {"Part", "Assembly"} else "module",
                        "status": "passed" if ok else "failed",
                        "volume": summary.get("volume"),
                        "part_count": len(summary.get("parts") or []),
                        "error": "" if ok else nb_res["stderr"][:200],
                        "live_preview_updated": bool(nb_res.get("live_preview_updated")),
                        "live_parts": nb_res.get("live_parts") or [],
                    }
                )
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "run_notebook",
                        "detail": f"{rel_path} -> {nb_res['product_kind']} rc={nb_res['returncode']} ({nb_res['duration_ms']}ms)",
                        "ok": ok,
                        "stdout": nb_res["stdout"][:400],
                        "stderr": nb_res["stderr"][:400],
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            hint = ""
            if nb_res["returncode"] != 0:
                hint = _diagnostic_hint_from_stderr(nb_res["stderr"])
            else:
                floating = (nb_res.get("summary") or {}).get("floating_parts") or []
                severe_hits = [
                    p for p in (nb_res.get("interference_pairs") or []) if p.get("severe")
                ]
                if floating:
                    hint += "\n警告：检测到悬浮孤立部件（floating_parts 非空），请检查定位/配合坐标！"
                if severe_hits:
                    hint += (
                        "\n警告：检测到严重实体体积干涉（interference_pairs）："
                        + json.dumps(severe_hits, ensure_ascii=False)
                        + "，请调整零件间距或切除避让槽！"
                    )
            llm_payload = (
                {k: v for k, v in nb_res.items() if k not in {"live_parts", "live_preview_updated"}}
                if not is_baseline_infra()
                else nb_res
            )
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Notebook 运行结果（含 Cell 缓存状态、分件包围盒与干涉检测）：\n"
                        + json.dumps(llm_payload, ensure_ascii=False, indent=2)
                        + hint
                        + "\n若所有零件与总成验证通过，请调用 submit_workspace 提交；若有问题请用 write_file 修正对应模块后再 run_notebook。"
                        + _deadline_note(llm_turns)
                        + _drain_steering(step, meta.get("model", ""))
                    ),
                }
            )
            continue

        if action == "render_preview":
            if on_stage:
                on_stage("render_preview")
            preview_idx += 1
            notebook_runs += 1
            rel_path = str(payload.get("path") or "").strip()
            overrides = payload.get("overrides") if isinstance(payload.get("overrides"), dict) else {}
            if workspace_dir is None:
                prev_res: dict[str, Any] = {
                    "returncode": -1,
                    "duration_ms": 0,
                    "entry": rel_path,
                    "image_path": "",
                    "summary": {},
                    "interference_pairs": [],
                    "stdout": "",
                    "stderr": "workspace_dir is not configured",
                }
            else:
                prev_res = render_workspace_preview(
                    workspace_dir,
                    rel_path,
                    probe_root / f"preview_{preview_idx}",
                    overrides=overrides,
                    timeout_s=timeout_s,
                    project_root=project_root,
                )
            ok = prev_res["returncode"] == 0 and bool(prev_res.get("image_path"))
            vrev: dict[str, Any] = {"enabled": False, "ok": True}
            if ok and visual_review_fn is not None:
                try:
                    vrev = visual_review_fn(Path(prev_res["image_path"]), f"工作区预览 {rel_path}")
                except Exception:
                    vrev = {"enabled": False, "ok": True}
            severe_hits = [p for p in (prev_res.get("interference_pairs") or []) if p.get("severe")]
            if prev_res["returncode"] == 0:
                pkind = "Assembly" if (prev_res.get("summary") or {}).get("solid_count", 0) > 1 else "Part"
                pfams = count_part_families([str(pt.get("id") or "") for pt in ((prev_res.get("summary") or {}).get("parts") or [])])
                entry_families[rel_path] = pfams
                if not overrides:
                    checked_severe[rel_path.strip()] = severe_hits
                if not is_scratch_notebook_name(rel_path):
                    last_good_notebook.append((rel_path, pkind, pfams))
            if on_live_update:
                on_live_update(
                    {
                        "path": rel_path,
                        "status": "passed" if (ok and bool(vrev.get("ok", True)) and not severe_hits) else "failed",
                    }
                )
            if on_trace:
                vdetail = f" · 视觉:{'通过' if vrev.get('ok', True) else '不通过'}" if vrev.get("enabled") else ""
                if severe_hits:
                    vdetail += f" · 严重干涉:{len(severe_hits)}对"
                on_trace(
                    {
                        "step": step,
                        "action": "render_preview",
                        "detail": f"{rel_path} rc={prev_res['returncode']} ({prev_res['duration_ms']}ms){vdetail}",
                        "ok": ok and bool(vrev.get("ok", True)) and not severe_hits,
                        "stderr": prev_res["stderr"][:400],
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            hint = ""
            if prev_res["returncode"] != 0:
                hint = _diagnostic_hint_from_stderr(prev_res["stderr"])
            elif vrev.get("enabled") and not vrev.get("ok", True):
                hint += (
                    "\n警告（视觉审图未通过）："
                    + json.dumps(
                        {
                            "summary": vrev.get("summary", ""),
                            "issues": vrev.get("issues", []),
                            "fix_hint": vrev.get("fix_hint", ""),
                        },
                        ensure_ascii=False,
                    )
                    + "\n请根据上述视觉审图意见，使用 write_file 修改对应零件模块后重新验证，不要直接原样提交！"
                )
            elif vrev.get("enabled"):
                hint += f"\n视觉审图通过：{vrev.get('summary', '')}"
            if severe_hits:
                hint += (
                    "\n警告：检测到严重实体干涉（即使视觉审图通过也必须先修复，否则提交后硬校验必失败）："
                    + json.dumps(severe_hits, ensure_ascii=False)
                )
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "渲染预览与视觉检查结果：\n"
                        + json.dumps(
                            {
                                "returncode": prev_res["returncode"],
                                "entry": prev_res["entry"],
                                "summary": prev_res["summary"],
                                "interference_pairs": prev_res["interference_pairs"],
                                "visual_review": vrev,
                                "stderr": prev_res["stderr"],
                            },
                            ensure_ascii=False,
                            indent=2,
                        )
                        + hint
                        + "\n若视觉检查与几何校验均通过，请调用 submit_workspace 提交。"
                        + _deadline_note(llm_turns)
                        + _drain_steering(step, meta.get("model", ""))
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
                diagnostic_hint = _diagnostic_hint_from_stderr(probe_res["stderr"])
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
                        + _deadline_note(llm_turns)
                        + _drain_steering(step, meta.get("model", ""))
                    ),
                }
            )
            continue

        if action == "submit_workspace":
            steer_msg = _drain_steering(step, meta.get("model", ""))
            if steer_msg:
                messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
                messages.append(
                    {
                        "role": "user",
                        "content": "暂缓提交，请先响应用户中途提出的新增修改意见后再重新验证与提交：" + steer_msg,
                    }
                )
                continue
            entry = str(payload.get("entry") or "").strip()
            if workspace_dir is None or not entry or not (workspace_dir / entry).is_file():
                avail = [f["path"] for f in list_workspace_files(workspace_dir)] if workspace_dir else []
                messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"工作区入口文件 `{entry}` 不存在（当前文件：{avail}）。"
                            "请先用 write_file 写入入口 Notebook 再调用 submit_workspace。"
                        ),
                    }
                )
                continue
            main_target = str(preferred_entry or "product.py").strip() or "product.py"
            if is_scratch_notebook_name(entry) and (workspace_dir / main_target).is_file():
                messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"拒绝提交：`{entry}` 是临时调试文件，禁止作为最终成品提交。"
                            f"请修复主装配入口 `{main_target}` 并调用 submit_workspace 提交。"
                        ),
                    }
                )
                continue
            if min_part_families > 0:
                fam_cnt = entry_families.get(entry)
                if fam_cnt is None:
                    chk_sub = run_workspace_notebook(workspace_dir, entry, cache=True, timeout_s=min(int(timeout_s or 90), 90), project_root=project_root)
                    fam_cnt = count_part_families([str(pt.get("id") or "") for pt in ((chk_sub.get("summary") or {}).get("parts") or [])])
                    entry_families[entry] = fam_cnt
                if fam_cnt > 0 and fam_cnt < min_part_families:
                    messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"拒绝提交：当前入口 `{entry}` 仅包含 {fam_cnt} 类部件，"
                                f"较之前版本大幅删减了核心结构（至少应保留 {min_part_families} 类部件）。"
                                f"请修复主装配入口 `{main_target}` 而非删除零件！"
                            ),
                        }
                    )
                    continue
            if require_probe and (probe_idx + notebook_runs) == 0 and not probe_nudged:
                probe_nudged = True
                if on_stage:
                    on_stage("verify_gate")
                if on_trace:
                    on_trace(
                        {
                            "step": step,
                            "action": "verify_gate",
                            "detail": "复杂装配任务要求先运行 run_notebook 校验入口装配体",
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
                            f"规范检查（Role 3/4 Verify-First）：在提交前，请先执行 "
                            f"{{\"action\": \"run_notebook\", \"path\": {entry!r}}} "
                            "验证入口装配体的有效体积、悬浮部件与实体验证无误后再提交 submit_workspace。"
                        ),
                    }
                )
                continue
            severe_hits = checked_severe.get(entry)
            if severe_hits is None:
                nb_chk = run_workspace_notebook(
                    workspace_dir,
                    entry,
                    overrides=payload.get("params") if isinstance(payload.get("params"), dict) else {},
                    cache=True,
                    timeout_s=min(int(timeout_s or 90), 90),
                    project_root=project_root,
                )
                if nb_chk["returncode"] != 0:
                    interference_gate_count += 1
                    if interference_gate_count <= 2:
                        if on_trace:
                            on_trace(
                                {
                                    "step": step,
                                    "action": "verify_gate",
                                    "detail": f"{entry} 运行报错，拦截提交",
                                    "ok": False,
                                    "latency_ms": int((time.perf_counter() - started) * 1000),
                                    "model": meta.get("model", ""),
                                }
                            )
                        messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    f"拒绝提交：入口 `{entry}` 运行报错：\n{nb_chk['stderr'][:1200]}\n"
                                    "请修复后重新运行 run_notebook 再提交。"
                                ),
                            }
                        )
                        continue
                severe_hits = [
                    p for p in (nb_chk.get("interference_pairs") or []) if p.get("severe")
                ]
                checked_severe[entry] = severe_hits
            if severe_hits and interference_gate_count < 2:
                interference_gate_count += 1
                lines = [
                    f"{p.get('a', '')}({p.get('a_name', '')}) <-> {p.get('b', '')}({p.get('b_name', '')}) "
                    f"重叠 {float(p.get('volume_mm3') or 0.0):.1f}mm³({float(p.get('ratio') or 0.0) * 100.0:.1f}%)"
                    for p in severe_hits[:6]
                ]
                if on_trace:
                    on_trace(
                        {
                            "step": step,
                            "action": "verify_gate",
                            "detail": f"拦截严重干涉提交 ({len(severe_hits)} 对)",
                            "ok": False,
                            "latency_ms": int((time.perf_counter() - started) * 1000),
                            "model": meta.get("model", ""),
                        }
                    )
                messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "拒绝提交：检测到严重实体体积干涉，直接提交会导致最终校验失败：\n"
                            + "\n".join(f"- {line}" for line in lines)
                            + "\n请检查装配 Placement 定位基准（注意 demo_phase=0 时各关节附加偏移必须严格为 0，不能加非零初相角！）"
                            "或零件避让间隙，用 write_file 修复并运行 run_notebook 验证零严重干涉后再提交。"
                        ),
                    }
                )
                continue
            if on_stage:
                on_stage("submit_workspace")
            ws_plan = {
                "part": payload.get("part") or Path(entry).stem,
                "summary": payload.get("summary") or f"SimpleCADAPI 多文件工作区：{entry}",
                "params": payload.get("params") if isinstance(payload.get("params"), dict) else {},
                "features": [
                    {
                        "id": "sca_notebook",
                        "op": "sca_notebook",
                        "args": {
                            "entry": entry,
                            "workspace": str(workspace_dir.resolve()),
                        },
                        "note": f"SimpleCADAPI Marimo 工作区入口 ({entry})",
                    }
                ],
                "checks": payload.get("checks")
                or [
                    {"id": "solid_valid", "kind": "geometry", "expected": True},
                    {"id": "volume_positive", "kind": "geometry", "expected": True},
                ],
                "assumptions": payload.get("assumptions") or [],
            }
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "submit_workspace",
                        "detail": f"{ws_plan['part']} ({entry})",
                        "ok": True,
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                        "model": meta.get("model", ""),
                    }
                )
            return ws_plan

        # Enforce teacher's Verify-First gate on complex tasks when requested
        if require_probe and (probe_idx + notebook_runs) == 0 and not probe_nudged:
            probe_nudged = True
            if on_stage:
                on_stage("verify_gate")
            if on_trace:
                on_trace(
                    {
                        "step": step,
                        "action": "verify_gate",
                        "detail": "复杂任务要求先执行至少一次 probe 或 run_notebook 校验",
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
                        "在提交最终模型前，请先使用 write_file + run_notebook 验证或返回一个 "
                        "{\"action\": \"probe\", \"params\": {...}, \"code\": \"...\"} "
                        "试算关键特征/装配代码并调用 cad_helpers.probe_summary(RESULT) 验证有效体积、分件包围盒、前后轴向一致性与是否存在悬浮孤立部件，"
                        "确认输出全部正常后再提交最终模型。"
                    ),
                }
            )
            continue

        # submit_model or direct ModelPlan payload
        steer_msg = _drain_steering(step, meta.get("model", ""))
        if steer_msg:
            messages.append({"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)})
            messages.append(
                {
                    "role": "user",
                    "content": "暂缓提交，请先响应用户中途提出的新增修改意见后再重新提交：" + steer_msg,
                }
            )
            continue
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

    if workspace_dir is not None:
        best_entry = select_best_workspace_entry(workspace_dir, last_good_notebook, preferred_entry=preferred_entry)
        if best_entry and (workspace_dir / best_entry).is_file():
            ws_plan = {
                "part": Path(best_entry).stem,
                "summary": f"SimpleCADAPI 多文件工作区：{best_entry}",
                "params": {},
                "features": [
                    {
                        "id": "sca_notebook",
                        "op": "sca_notebook",
                        "args": {
                            "entry": best_entry,
                            "workspace": str(workspace_dir.resolve()),
                        },
                        "note": f"SimpleCADAPI Marimo 工作区入口 ({best_entry})",
                    }
                ],
                "checks": [
                    {"id": "solid_valid", "kind": "geometry", "expected": True},
                    {"id": "volume_positive", "kind": "geometry", "expected": True},
                ],
                "assumptions": [],
            }
            if on_trace:
                on_trace(
                    {
                        "step": MAX_HARNESS_STEPS,
                        "action": "submit_workspace",
                        "detail": f"{Path(best_entry).stem} ({best_entry}) [auto-submit]",
                        "ok": True,
                        "latency_ms": 0,
                        "model": "",
                    }
                )
            return ws_plan

    raise ValueError(f"Agent Harness 超过最大工具步数（{MAX_HARNESS_STEPS} 步）仍未提交最终模型。")
