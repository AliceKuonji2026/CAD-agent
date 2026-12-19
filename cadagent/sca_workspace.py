"""SimpleCADAPI native multi-file Marimo Notebook Workspace engine.

Directly reuses ``simplecadapi.runtime.run_notebook``, ``scad.use(...)``,
cell-level caching, ``scad.capture(..., 'model.scadpkg')``,
``export_product_package_to_step``, ``export_product_package_to_stl``,
``scan_workspace``, ``describe_notebook``, and solid-solid interference checks.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import time
import warnings
from pathlib import Path
from typing import Any

warnings.filterwarnings("ignore", message=".*marimo.*")

import simplecadapi as scad
from simplecadapi.exporter.step import export_product_package_to_step
from simplecadapi.exporter.stl import export_product_package_to_stl
from simplecadapi.inspect.brep import (
    inspect_shape_rbrepinspection,
    inspect_step_rbrepinspection,
    render_step_views_rpath,
)
from simplecadapi.runtime import run_notebook
from simplecadapi.runtime.workspace import describe_notebook, scan_workspace

from .cadlib import ops
from .sandbox import check_source

_JSON_START = "__SCA_NB_JSON_START__"
_JSON_END = "__SCA_NB_JSON_END__"
_IGNORED_DIRS = {".simplecad", "__pycache__", "__marimo__"}


def _safe_workspace_path(workspace_dir: Path, rel_path: str) -> Path:
    raw = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not raw or raw in {".", ".."}:
        raise ValueError(f"invalid workspace path: {rel_path!r}")
    parts = [p for p in raw.split("/") if p]
    if any(p in {"..", "."} for p in parts) or any(p in _IGNORED_DIRS for p in parts):
        raise ValueError(f"forbidden workspace path: {rel_path!r}")
    ws_root = workspace_dir.resolve()
    target = (ws_root / "/".join(parts)).resolve()
    try:
        target.relative_to(ws_root)
    except ValueError as exc:
        raise ValueError(f"path escapes workspace: {rel_path!r}") from exc
    return target


def _ensure_simplecad_header(content: str, fallback_id: str) -> str:
    """Auto-inject PEP 723 ``[tool.simplecadapi]`` header if a Marimo notebook lacks one."""
    if "marimo.App(" not in content or "[tool.simplecadapi]" in content:
        return content
    nb_id = ""
    for pattern in (
        r"""make_assembly_rassembly\(\s*(?:assembly_id\s*=\s*)?['"]([A-Za-z0-9_-]+)['"]""",
        r"""make_part_rpart\(\s*(?:part_id\s*=\s*)?['"]([A-Za-z0-9_-]+)['"]""",
    ):
        m = re.search(pattern, content)
        if m:
            nb_id = m.group(1)
            break
    if not nb_id:
        nb_id = re.sub(r"[^A-Za-z0-9_-]+", "-", fallback_id).strip("-") or "model"
    header = (
        "# /// script\n"
        '# requires-python = ">=3.10"\n'
        '# dependencies = ["simplecadapi"]\n'
        "#\n"
        "# [tool.simplecadapi]\n"
        f'# id = "{nb_id}"\n'
        '# revision = "1.0.0"\n'
        "# ///\n"
    )
    return header + content


def write_workspace_file(workspace_dir: Path, rel_path: str, content: str) -> dict[str, Any]:
    """Validate and write a file inside ``workspace_dir``."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    target = _safe_workspace_path(workspace_dir, rel_path)
    if target.suffix.lower() == ".py":
        content = _ensure_simplecad_header(content, target.stem)
        sibling_stems = {
            p.stem
            for p in workspace_dir.rglob("*.py")
            if not any(part in _IGNORED_DIRS for part in p.parts)
        }
        sibling_stems.add(target.stem)
        issues = check_source(content, extra_allowed_roots=sibling_stems)
        if issues:
            raise ValueError("source rejected: " + "; ".join(issues))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    rel_posix = target.relative_to(workspace_dir.resolve()).as_posix()
    return {
        "path": rel_posix,
        "bytes": len(content.encode("utf-8")),
        "ok": True,
    }


def read_workspace_file(workspace_dir: Path, rel_path: str, *, max_chars: int = 12000) -> str:
    """Read a workspace file safely with length cap."""
    target = _safe_workspace_path(workspace_dir, rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"workspace file not found: {rel_path}")
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > max_chars:
        return text[:max_chars] + f"\n... (truncated, total {len(text)} chars)"
    return text


def _literal_value(node: ast.AST) -> tuple[bool, Any]:
    """Return ``(True, value)`` only for literal constants (including signed numbers)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, bool)):
        return True, node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        ok, val = _literal_value(node.operand)
        if ok and isinstance(val, (int, float)) and not isinstance(val, bool):
            return True, (-val if isinstance(node.op, ast.USub) else +val)
    return False, None


def describe_notebook_params(nb_path: Path) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Return ``(defaults, cell_groups)`` from ``describe_notebook`` + pure-literal AST cell scan."""
    defaults: dict[str, Any] = {}
    cell_groups: dict[str, list[str]] = {}
    try:
        desc = describe_notebook(nb_path)
        for item in desc.get("parameters", []) or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            defaults[name] = item.get("default")
            cell = str(item.get("cell") or "").strip()
            if cell:
                cell_groups.setdefault(cell, []).append(name)
    except Exception:
        pass

    # Only scan pure-literal @app.cell parameter cells (no imports or function calls)
    # so constants inside geometry-building cells are never mistaken for parameters.
    try:
        tree = ast.parse(nb_path.read_text(encoding="utf-8", errors="replace"))
        for idx, node in enumerate(tree.body):
            if not isinstance(node, ast.FunctionDef):
                continue
            is_cell = any(
                (isinstance(d, ast.Attribute) and d.attr == "cell")
                or (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "cell")
                for d in node.decorator_list
            )
            if not is_cell:
                continue
            has_code = any(
                isinstance(sub, (ast.Import, ast.ImportFrom, ast.Call))
                for sub in ast.walk(node)
            )
            if has_code:
                continue
            cell_names: list[str] = []
            cell_vals: dict[str, Any] = {}
            all_literal = True
            for stmt in node.body:
                if isinstance(stmt, ast.Return):
                    continue
                if isinstance(stmt, ast.Assign):
                    ok, lit = _literal_value(stmt.value)
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name) and not tgt.id.startswith("_"):
                            if not ok:
                                all_literal = False
                                break
                            cell_names.append(tgt.id)
                            cell_vals[tgt.id] = lit
                    if not all_literal:
                        break
            if not all_literal or not cell_names:
                continue
            for vname, lit in cell_vals.items():
                if vname not in defaults:
                    defaults[vname] = lit
            cell_key = f"ast_cell_{idx}"
            if not any(set(cell_names) & set(g) for g in cell_groups.values()):
                cell_groups[cell_key] = cell_names
    except Exception:
        pass

    return defaults, cell_groups


def _values_equal(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, (int, float)) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= 1e-9
    return a == b


def _expand_overrides_for_notebook(
    nb_path: Path, params: dict[str, Any] | None
) -> dict[str, Any]:
    """Expand parameter overrides safely, returning ``{}`` when all match defaults."""
    if not params:
        return {}
    defaults, cell_groups = describe_notebook_params(nb_path)
    if not defaults:
        return {}
    eff: dict[str, Any] = {}
    grouped: set[str] = set()
    for names in cell_groups.values():
        grouped.update(names)
        if any(n in params for n in names):
            resolved: dict[str, Any] = {}
            complete = True
            for n in names:
                if n in params:
                    resolved[n] = params[n]
                elif defaults.get(n) is not None:
                    resolved[n] = defaults[n]
                else:
                    complete = False
                    break
            if complete:
                eff.update(resolved)
    for key, val in params.items():
        if key not in grouped and key in defaults:
            eff[key] = val
    if not eff:
        return {}
    if all(k in defaults and defaults[k] is not None and _values_equal(v, defaults[k]) for k, v in eff.items()):
        return {}
    return eff


def list_workspace_files(workspace_dir: Path) -> list[dict[str, Any]]:
    """List workspace files enriched with ``scan_workspace`` and ``describe_notebook``."""
    if not workspace_dir.exists():
        return []
    ws_root = workspace_dir.resolve()
    nb_map: dict[Path, dict[str, Any]] = {}
    try:
        for entry in scan_workspace(ws_root):
            ep = Path(entry.path).resolve()
            nb_map[ep] = {
                "id": getattr(entry, "id", None),
                "kind": getattr(entry, "kind", None),
                "uses": list(getattr(entry, "uses", []) or []),
            }
    except Exception:
        pass

    items: list[dict[str, Any]] = []
    for path in sorted(ws_root.rglob("*"), key=lambda p: p.relative_to(ws_root).as_posix()):
        if not path.is_file():
            continue
        rel = path.relative_to(ws_root)
        if any(part.startswith(".") or part in _IGNORED_DIRS for part in rel.parts):
            continue
        info: dict[str, Any] = {
            "path": rel.as_posix(),
            "size": path.stat().st_size,
        }
        nb_info = nb_map.get(path.resolve())
        if nb_info:
            info.update(nb_info)
        if path.suffix.lower() == ".py":
            defaults, _ = describe_notebook_params(path)
            if defaults:
                info["params"] = [
                    {"name": k, "default": v} for k, v in defaults.items()
                ]
        items.append(info)
    return items


def check_assembly_interference(
    entries: list[dict[str, Any]], *, max_pairs: int = 40
) -> list[dict[str, Any]]:
    """Pairwise solid-solid volume interference check via ``scad.intersect_rsolid``."""
    if len(entries) < 2:
        return []
    inspected: list[tuple[dict[str, Any], list[float], float]] = []
    for entry in entries:
        sol = entry.get("solid")
        if sol is None:
            continue
        try:
            insp = inspect_shape_rbrepinspection(sol.wrapped)
            inspected.append((entry, [float(v) for v in insp.bounding_box], float(insp.volume)))
        except Exception:
            continue

    pairs: list[dict[str, Any]] = []
    checked = 0
    n = len(inspected)
    for i in range(n):
        ea, ba, va = inspected[i]
        for j in range(i + 1, n):
            if checked >= max_pairs:
                return pairs
            eb, bb, vb = inspected[j]
            # Fast AABB overlap rejection
            if (
                ba[3] < bb[0] - 1e-3
                or bb[3] < ba[0] - 1e-3
                or ba[4] < bb[1] - 1e-3
                or bb[4] < ba[1] - 1e-3
                or ba[5] < bb[2] - 1e-3
                or bb[5] < ba[2] - 1e-3
            ):
                continue
            checked += 1
            try:
                inter = scad.intersect_rsolid(ea["solid"], eb["solid"])
                iv = float(inspect_shape_rbrepinspection(inter.wrapped).volume)
            except Exception:
                continue
            if iv > 0.05:
                min_v = max(1e-6, min(va, vb))
                pairs.append(
                    {
                        "a": str(ea.get("id", f"part_{i+1}")),
                        "b": str(eb.get("id", f"part_{j+1}")),
                        "a_name": str(ea.get("name", ea.get("id", ""))),
                        "b_name": str(eb.get("name", eb.get("id", ""))),
                        "volume_mm3": round(iv, 2),
                        "ratio": round(iv / min_v, 4),
                        "severe": iv > max(5.0, 0.02 * min_v),
                    }
                )
    return pairs


def _summarize_notebook_cells(cells: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for cell in cells or []:
        status = getattr(cell, "status", "")
        status_val = getattr(status, "value", status)
        out.append(
            {
                "name": str(getattr(cell, "name", "")),
                "status": str(status_val),
            }
        )
    return out


def _execute_notebook_probe_inproc(
    entry_path: Path,
    *,
    overrides: dict[str, Any] | None = None,
    through: int | None = None,
    cache: bool = True,
) -> dict[str, Any]:
    defaults, _ = describe_notebook_params(entry_path)
    eff_overrides = _expand_overrides_for_notebook(entry_path, overrides)
    run = run_notebook(
        entry_path,
        overrides=eff_overrides or None,
        cache=cache,
        through=through,
    )
    cells = _summarize_notebook_cells(run.cells)
    product = run.product
    product_kind = type(product).__name__ if product is not None else "None"

    summary: dict[str, Any] = {}
    interference_pairs: list[dict[str, Any]] = []
    if product is not None:
        solids, entries, constraint_solved, constraint_residuals = ops._normalize_export_target(
            product
        )
        parts_info: list[dict[str, Any]] = []
        total_vol = 0.0
        all_valid = True
        bmins = [float("inf")] * 3
        bmaxs = [float("-inf")] * 3
        for ent in entries:
            insp = inspect_shape_rbrepinspection(ent["solid"].wrapped)
            bb = [round(float(v), 3) for v in insp.bounding_box]
            vol = float(insp.volume)
            total_vol += vol
            all_valid = all_valid and bool(insp.valid)
            for k in range(3):
                bmins[k] = min(bmins[k], bb[k])
                bmaxs[k] = max(bmaxs[k], bb[k + 3])
            parts_info.append(
                {
                    "id": ent["id"],
                    "name": ent["name"],
                    "volume": round(vol, 2),
                    "bbox": bb,
                    "valid": bool(insp.valid),
                }
            )
        diag = ops._assembly_spatial_diagnostics(parts_info)
        interference_pairs = check_assembly_interference(entries)
        summary = {
            "valid": all_valid,
            "solid_count": len(solids),
            "volume": round(total_vol, 2),
            "bbox": [round(v, 3) for v in (bmins + bmaxs)] if entries else [],
            "parts": parts_info,
            "floating_parts": diag.get("floating_parts", []),
            "constraint_solved": constraint_solved,
            "constraint_residuals": constraint_residuals,
        }

    return {
        "entry": entry_path.name,
        "product_kind": product_kind,
        "cells": cells,
        "params": defaults,
        "summary": summary,
        "interference_pairs": interference_pairs,
    }


def run_workspace_notebook(
    workspace_dir: Path,
    entry_rel: str,
    *,
    overrides: dict[str, Any] | None = None,
    through: int | None = None,
    cache: bool = True,
    timeout_s: int = 60,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Run a Marimo notebook inside an isolated subprocess with cell caching."""
    ws_root = workspace_dir.resolve()
    entry_path = _safe_workspace_path(ws_root, entry_rel)
    if not entry_path.is_file():
        return {
            "returncode": -1,
            "duration_ms": 0,
            "entry": entry_rel,
            "product_kind": "None",
            "cells": [],
            "params": {},
            "summary": {},
            "interference_pairs": [],
            "stdout": "",
            "stderr": f"notebook not found: {entry_rel}",
        }

    root = (project_root or Path(__file__).resolve().parents[1]).resolve()
    driver = (
        "import json; from pathlib import Path; "
        "from cadagent.sca_workspace import _execute_notebook_probe_inproc, _JSON_START, _JSON_END; "
        f"res = _execute_notebook_probe_inproc(Path({str(entry_path)!r}), "
        f"overrides={dict(overrides or {})!r}, through={through!r}, cache={bool(cache)!r}); "
        "print(_JSON_START); print(json.dumps(res, ensure_ascii=False)); print(_JSON_END)"
    )

    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join([str(root), str(ws_root)]),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONWARNINGS": "ignore::RuntimeWarning",
        "PYTHONHASHSEED": "0",
        "MPLBACKEND": "Agg",
        "HOME": os.environ.get("HOME", ""),
    }
    if os.name == "nt":
        for key in ("TEMP", "TMP", "USERPROFILE", "SYSTEMROOT", "WINDIR", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-s", "-c", driver],
            cwd=ws_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        returncode = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        returncode = -9
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = f"notebook execution timeout after {timeout_s}s"

    duration_ms = int((time.perf_counter() - started) * 1000)
    parsed: dict[str, Any] = {}
    if _JSON_START in stdout and _JSON_END in stdout:
        body = stdout.split(_JSON_START, 1)[1].split(_JSON_END, 1)[0].strip()
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {}
        stdout_clean = stdout.split(_JSON_START, 1)[0].strip()
    else:
        stdout_clean = stdout.strip()

    return {
        "returncode": returncode,
        "duration_ms": duration_ms,
        "entry": parsed.get("entry", entry_rel),
        "product_kind": parsed.get("product_kind", "None"),
        "cells": parsed.get("cells", []),
        "params": parsed.get("params", {}),
        "summary": parsed.get("summary", {}),
        "interference_pairs": parsed.get("interference_pairs", []),
        "stdout": stdout_clean[-2000:],
        "stderr": stderr.strip()[-2000:],
    }


def _render_notebook_preview_inproc(
    entry_path: Path,
    preview_dir: Path,
    *,
    overrides: dict[str, Any] | None = None,
    cache: bool = True,
) -> dict[str, Any]:
    preview_dir.mkdir(parents=True, exist_ok=True)
    eff_overrides = _expand_overrides_for_notebook(entry_path, overrides)
    run = run_notebook(entry_path, overrides=eff_overrides or None, cache=cache)
    if run.product is None:
        raise ValueError(f"notebook {entry_path.name} produced no product")

    pkg_path = preview_dir / "preview.scadpkg"
    step_path = preview_dir / "preview.step"
    views_path = preview_dir / "preview_4panel.png"
    vp_path = preview_dir / "preview_viewport.png"

    scad.capture(run.definition, pkg_path)
    export_product_package_to_step(pkg_path, step_path)

    solids, entries, _, _ = ops._normalize_export_target(run.product)
    image_path = ""
    try:
        render_step_views_rpath(str(step_path), str(views_path), dpi=140)
        if views_path.is_file() and views_path.stat().st_size > 0:
            image_path = str(views_path)
    except Exception:
        pass
    if not image_path:
        scad.render_screenshot_rpath(
            solids[0] if len(solids) == 1 else solids,
            str(vp_path),
            image_size=(1100, 760),
        )
        if vp_path.is_file() and vp_path.stat().st_size > 0:
            image_path = str(vp_path)

    parts_info: list[dict[str, Any]] = []
    for ent in entries:
        insp = inspect_shape_rbrepinspection(ent["solid"].wrapped)
        parts_info.append(
            {
                "id": ent["id"],
                "name": ent["name"],
                "volume": round(float(insp.volume), 2),
                "bbox": [round(float(v), 3) for v in insp.bounding_box],
            }
        )
    diag = ops._assembly_spatial_diagnostics(parts_info)
    interference_pairs = check_assembly_interference(entries)
    return {
        "entry": entry_path.name,
        "product_kind": type(run.product).__name__,
        "image_path": image_path,
        "summary": {
            "solid_count": len(solids),
            "parts": parts_info,
            "floating_parts": diag.get("floating_parts", []),
        },
        "interference_pairs": interference_pairs,
    }


def render_workspace_preview(
    workspace_dir: Path,
    entry_rel: str,
    preview_dir: Path,
    *,
    overrides: dict[str, Any] | None = None,
    timeout_s: int = 60,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Render a 4-panel preview PNG of a workspace notebook inside an isolated subprocess."""
    ws_root = workspace_dir.resolve()
    entry_path = _safe_workspace_path(ws_root, entry_rel)
    if not entry_path.is_file():
        return {
            "returncode": -1,
            "duration_ms": 0,
            "entry": entry_rel,
            "image_path": "",
            "summary": {},
            "interference_pairs": [],
            "stdout": "",
            "stderr": f"notebook not found: {entry_rel}",
        }

    root = (project_root or Path(__file__).resolve().parents[1]).resolve()
    driver = (
        "import json; from pathlib import Path; "
        "from cadagent.sca_workspace import _render_notebook_preview_inproc, _JSON_START, _JSON_END; "
        f"res = _render_notebook_preview_inproc(Path({str(entry_path)!r}), Path({str(preview_dir.resolve())!r}), "
        f"overrides={dict(overrides or {})!r}, cache=True); "
        "print(_JSON_START); print(json.dumps(res, ensure_ascii=False)); print(_JSON_END)"
    )

    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join([str(root), str(ws_root)]),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONWARNINGS": "ignore::RuntimeWarning",
        "PYTHONHASHSEED": "0",
        "MPLBACKEND": "Agg",
        "HOME": os.environ.get("HOME", ""),
    }
    if os.name == "nt":
        for key in ("TEMP", "TMP", "USERPROFILE", "SYSTEMROOT", "WINDIR", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-s", "-c", driver],
            cwd=ws_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        returncode = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        returncode = -9
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = f"preview render timeout after {timeout_s}s"

    duration_ms = int((time.perf_counter() - started) * 1000)
    parsed: dict[str, Any] = {}
    if _JSON_START in stdout and _JSON_END in stdout:
        body = stdout.split(_JSON_START, 1)[1].split(_JSON_END, 1)[0].strip()
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {}
        stdout_clean = stdout.split(_JSON_START, 1)[0].strip()
    else:
        stdout_clean = stdout.strip()

    return {
        "returncode": returncode,
        "duration_ms": duration_ms,
        "entry": parsed.get("entry", entry_rel),
        "image_path": parsed.get("image_path", ""),
        "summary": parsed.get("summary", {}),
        "interference_pairs": parsed.get("interference_pairs", []),
        "stdout": stdout_clean[-1500:],
        "stderr": stderr.strip()[-1500:],
    }


def run_and_export_notebook(
    workspace_dir: str | Path,
    entry_rel: str,
    *,
    params: dict[str, Any] | None = None,
    out_dir: str | Path = ".",
    cache: bool = True,
) -> dict[str, Any]:
    """Execute entry Marimo notebook and export ``.scadpkg``, AP242DIS STEP, STL, and PNGs."""
    ws_root = Path(workspace_dir).resolve()
    entry_path = _safe_workspace_path(ws_root, entry_rel)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    if str(ws_root) not in sys.path:
        sys.path.insert(0, str(ws_root))

    overrides = _expand_overrides_for_notebook(entry_path, params)
    run = run_notebook(entry_path, overrides=overrides or None, cache=cache)
    if run.product is None:
        raise ValueError(f"notebook {entry_rel} produced no product")

    pkg_path = out / "model.scadpkg"
    step_path = out / "model.step"
    stl_path = out / "model.stl"
    png_path = out / "viewport.png"
    views_4panel_path = out / "views_4panel.png"

    scad.capture(run.definition, pkg_path)
    export_product_package_to_step(pkg_path, step_path)
    export_product_package_to_stl(pkg_path, stl_path)

    solids, entries, constraint_solved, constraint_residuals = ops._normalize_export_target(
        run.product
    )
    scad.render_screenshot_rpath(
        solids[0] if len(solids) == 1 else solids,
        str(png_path),
        image_size=(1100, 760),
    )

    parts_info: list[dict[str, Any]] = []
    if len(entries) > 1 or any(e.get("color") is not None for e in entries):
        parts_dir = out / "parts"
        parts_dir.mkdir(parents=True, exist_ok=True)
        for entry in entries:
            safe_id = "".join(
                ch if ch.isalnum() or ch in "_-" else "_" for ch in str(entry["id"])
            )
            sub_stl = parts_dir / f"{safe_id}.stl"
            ops.export_stl_shape(entry["solid"].wrapped, str(sub_stl))
            part_insp = inspect_shape_rbrepinspection(entry["solid"].wrapped)
            parts_info.append(
                {
                    "id": entry["id"],
                    "name": entry["name"],
                    "stl": str(sub_stl),
                    "volume": float(part_insp.volume),
                    "bbox": [round(float(v), 3) for v in part_insp.bounding_box],
                    "color": entry["color"],
                }
            )

    try:
        render_step_views_rpath(str(step_path), str(views_4panel_path), dpi=140)
    except Exception:
        pass

    inspection = inspect_step_rbrepinspection(str(step_path))
    assembly_diag = ops._assembly_spatial_diagnostics(parts_info)
    assembly_diag["interference_pairs"] = check_assembly_interference(entries)

    p = dict(params or {})
    metrics: dict[str, Any] = {
        "valid": bool(inspection.valid),
        "step_schema": "AP242DIS",
        "scadpkg": str(pkg_path),
        "notebook_entry": entry_rel,
        "notebook_cells": _summarize_notebook_cells(run.cells),
        "volume": float(inspection.volume),
        "surface_area": float(inspection.surface_area),
        "bbox": [float(v) for v in inspection.bounding_box],
        "counts": inspection.counts,
        "parts": parts_info,
        "assembly_diagnostics": assembly_diag,
        "views_4panel": str(views_4panel_path) if views_4panel_path.exists() else None,
        "constraint_solved": constraint_solved,
        "constraint_residuals": constraint_residuals,
        "angle": p["angle"] if "angle" in p else p.get("support_angle"),
        "notch_w": p["notch_w"] if "notch_w" in p else p.get("notch_width"),
        "params": p,
    }
    (out / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return metrics
