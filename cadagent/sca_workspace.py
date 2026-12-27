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
from simplecadapi.kernel.ocp_export import export_stl_shape
from simplecadapi.inspect.brep import (
    inspect_shape_rbrepinspection,
    inspect_step_rbrepinspection,
    render_step_views_rpath,
)
from simplecadapi.runtime import run_notebook
from simplecadapi.runtime.workspace import describe_notebook, scan_workspace

from .cadlib import ops
from .config import console_python_executable
from .glb import build_highlighted_glb
from .sandbox import check_source

_JSON_START = "__SCA_NB_JSON_START__"
_JSON_END = "__SCA_NB_JSON_END__"
_INTER_PAIR_PREFIX = "__INTER_PAIR__:"
_DYN_HIT_PREFIX = "__DYN_HIT__:"
_IGNORED_DIRS = {".simplecad", "__pycache__", "__marimo__"}
_SCRATCH_NB_RE = re.compile(
    r"^(?:t|p|q|tmp|temp|test|dbg|debug|check|probe|bisect)(?:[_-]?[a-z0-9]{1,6})?\.py$",
    re.I,
)


def _base_part_family(part_id: str) -> str:
    return re.sub(r"(?:[_.#-]\d+)$", "", str(part_id or "").strip().lower()) or "part"


def count_part_families(part_ids: list[str]) -> int:
    """Count distinct structural component families (collapsing numbered links/spokes/keys)."""
    return len({_base_part_family(pid) for pid in part_ids if str(pid or "").strip()})


def is_scratch_notebook_name(path: str) -> bool:
    """Return True for temporary bisect/debug notebook filenames like q2.py, p1.py, t_a.py."""
    name = Path(str(path or "").strip()).name
    if not name or name.lower() == "product.py":
        return False
    return bool(_SCRATCH_NB_RE.match(name))


def select_best_workspace_entry(
    workspace_dir: Path,
    last_good: list[tuple[str, str, int]],
    preferred_entry: str = "",
) -> str | None:
    """Pick the most complete non-scratch entry notebook for fallback auto-submit."""
    pref = str(preferred_entry or "").strip()
    if pref and not is_scratch_notebook_name(pref) and (workspace_dir / pref).is_file():
        return pref
    if (workspace_dir / "product.py").is_file():
        return "product.py"
    non_scratch = [
        (p, k, fam)
        for (p, k, fam) in last_good
        if p and not is_scratch_notebook_name(p) and (workspace_dir / p).is_file()
    ]
    if non_scratch:
        non_scratch.sort(key=lambda item: (1 if item[1] == "Assembly" else 0, int(item[2])), reverse=True)
        return non_scratch[0][0]
    for item in list_workspace_files(workspace_dir):
        p = str(item.get("path") or "")
        if p and not is_scratch_notebook_name(p) and item.get("kind") == "assembly" and (workspace_dir / p).is_file():
            return p
    if last_good:
        p = last_good[-1][0]
        if (workspace_dir / p).is_file():
            return p
    return None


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


def _workspace_sub_env(ws_root: Path, project_root: Path | None = None) -> dict[str, str]:
    root = (project_root or Path(__file__).resolve().parents[1]).resolve()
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
    return env


def check_assembly_interference(
    entries: list[dict[str, Any]],
    *,
    max_pairs: int = 40,
    time_budget_s: float = 6.0,
    stream_prefix: str = "",
) -> list[dict[str, Any]]:
    """Pairwise solid-solid volume interference check ordered simplest-first."""
    if len(entries) < 2:
        return []
    started = time.perf_counter()
    inspected: list[tuple[dict[str, Any], list[float], float, int]] = []
    for entry in entries:
        sol = entry.get("solid")
        if sol is None:
            continue
        try:
            insp = inspect_shape_rbrepinspection(sol.wrapped)
            fc = len(getattr(insp, "faces", ()) or ())
            inspected.append((entry, [float(v) for v in insp.bounding_box], float(insp.volume), fc))
        except Exception:
            continue

    raw_intersect = getattr(scad.intersect_rsolid, "__wrapped__", scad.intersect_rsolid)
    skip_same_family = len(inspected) > 25
    candidates: list[tuple[int, int, int]] = []
    n = len(inspected)
    for i in range(n):
        ea, ba, va, fa = inspected[i]
        fam_a = _base_part_family(str(ea.get("id", f"part_{i+1}")))
        for j in range(i + 1, n):
            eb, bb, vb, fb = inspected[j]
            if skip_same_family and _base_part_family(str(eb.get("id", f"part_{j+1}"))) == fam_a:
                continue
            if (
                ba[3] < bb[0] - 1e-3
                or bb[3] < ba[0] - 1e-3
                or ba[4] < bb[1] - 1e-3
                or bb[4] < ba[1] - 1e-3
                or ba[5] < bb[2] - 1e-3
                or bb[5] < ba[2] - 1e-3
            ):
                continue
            candidates.append((fa + fb, i, j))
    candidates.sort(key=lambda item: item[0])

    pairs: list[dict[str, Any]] = []
    for idx, (_, i, j) in enumerate(candidates):
        if idx >= max_pairs or (time.perf_counter() - started) > time_budget_s:
            return pairs
        ea, _, va, _ = inspected[i]
        eb, _, vb, _ = inspected[j]
        try:
            inter = raw_intersect(ea["solid"], eb["solid"])
            sol_out = getattr(inter, "solid", inter)
            iv = float(inspect_shape_rbrepinspection(sol_out.wrapped).volume)
        except Exception:
            continue
        if iv > 0.05:
            min_v = max(1e-6, min(va, vb))
            pair = {
                "a": str(ea.get("id", f"part_{i+1}")),
                "b": str(eb.get("id", f"part_{j+1}")),
                "a_name": str(ea.get("name", ea.get("id", ""))),
                "b_name": str(eb.get("name", eb.get("id", ""))),
                "volume_mm3": round(iv, 2),
                "ratio": round(iv / min_v, 4),
                "severe": iv > max(5.0, 0.02 * min_v),
            }
            pairs.append(pair)
            if stream_prefix:
                print(stream_prefix + json.dumps(pair, ensure_ascii=False), flush=True)
    return pairs


def _parse_streamed_interference_pairs(stdout_text: str, prefix: str = _INTER_PAIR_PREFIX) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for line in (stdout_text or "").splitlines():
        if not line.startswith(prefix):
            continue
        try:
            obj = json.loads(line[len(prefix):])
            if isinstance(obj, dict) and "a" in obj and "b" in obj:
                pairs.append(obj)
        except Exception:
            continue
    return pairs


def check_notebook_interference_safe(
    workspace_dir: Path,
    entry_rel: str,
    overrides: dict[str, Any] | None = None,
    *,
    max_pairs: int = 40,
    time_budget_s: float = 8.0,
    project_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Run interference checking inside a hard-timeout child subprocess.

    OpenCASCADE boolean intersections on certain multi-tube unions can hang
    indefinitely in C++ (uninterruptible by Python wall-clock checks). Isolating
    this check ensures any hung pair terminates cleanly while returning all
    pairs streamed prior to the hang.
    """
    ws_root = Path(workspace_dir).resolve()
    entry_path = _safe_workspace_path(ws_root, entry_rel)
    if not entry_path.is_file():
        return []
    driver = (
        "from pathlib import Path; "
        "from simplecadapi.runtime import run_notebook; "
        "from cadagent.cadlib import ops; "
        "from cadagent.sca_workspace import _expand_overrides_for_notebook, check_assembly_interference, _INTER_PAIR_PREFIX; "
        f"ep = Path({str(entry_path)!r}); "
        f"eff = _expand_overrides_for_notebook(ep, {dict(overrides or {})!r}); "
        "r = run_notebook(ep, overrides=eff or None, cache=True); "
        "entries = ops._normalize_export_target(r.product)[1] if r.product is not None else []; "
        f"check_assembly_interference(entries, max_pairs={int(max_pairs)}, time_budget_s={float(time_budget_s)}, stream_prefix=_INTER_PAIR_PREFIX)"
    )
    try:
        sub_kwargs: dict[str, Any] = (
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
            if os.name == "nt"
            else {}
        )
        proc = subprocess.run(
            [console_python_executable(), "-s", "-u", "-c", driver],
            cwd=ws_root,
            env=_workspace_sub_env(ws_root, project_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(16.0, float(time_budget_s) + 12.0),
            **sub_kwargs,
        )
        return _parse_streamed_interference_pairs(proc.stdout or "")
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return _parse_streamed_interference_pairs(partial)
    except Exception:
        return []


_DYN_INTERFERENCE_RUNNER = r"""
import json, sys, time
from pathlib import Path
import simplecadapi as scad
from simplecadapi.runtime import run_notebook
from cadagent.cadlib import ops
from cadagent.sca_workspace import (
    _DYN_HIT_PREFIX,
    _expand_overrides_for_notebook,
    check_assembly_interference,
)

# Memoize static sub-parts across poses within this warm child process
_orig_use = scad.use
_use_cache = {}
def _cached_use(path, **kwargs):
    key = (str(path), tuple(sorted((k, repr(v)) for k, v in kwargs.items())))
    if key not in _use_cache:
        _use_cache[key] = _orig_use(path, **kwargs)
    return _use_cache[key]
scad.use = _cached_use

ep = Path(sys.argv[1]).resolve()
base_overrides = json.loads(sys.argv[2])
drive_param = sys.argv[3]
values = json.loads(sys.argv[4])
budget_s = float(sys.argv[5])
started = time.perf_counter()
seen_pairs = set()

for val in values:
    elapsed = time.perf_counter() - started
    if elapsed > budget_s:
        break
    ov_raw = dict(base_overrides)
    ov_raw[drive_param] = float(val)
    eff = _expand_overrides_for_notebook(ep, ov_raw)
    try:
        run = run_notebook(ep, overrides=eff or None, cache=False)
        if run.product is None:
            continue
        _, entries, _, _ = ops._normalize_export_target(run.product)
        rem = max(1.0, min(3.0, budget_s - (time.perf_counter() - started)))
        for h in check_assembly_interference(entries, max_pairs=24, time_budget_s=rem):
            if not h.get("severe"):
                continue
            pk = (min(h["a"], h["b"]), max(h["a"], h["b"]))
            if pk in seen_pairs:
                continue
            seen_pairs.add(pk)
            print(_DYN_HIT_PREFIX + json.dumps({"param": drive_param, "value": float(val), **h}, ensure_ascii=False), flush=True)
    except Exception:
        continue
"""


def check_dynamic_assembly_interference(
    workspace_dir: Path,
    entry: str,
    base_overrides: dict[str, Any] | None,
    drive_param: str,
    *,
    poses: tuple[float, ...] = (90.0, 180.0, 270.0, 60.0, 240.0),
    time_budget_s: float = 8.0,
) -> list[dict[str, Any]]:
    """Sweep key motion poses inside a single warm, hard-timeout subprocess."""
    ws_root = Path(workspace_dir).resolve()
    entry_path = ws_root / entry
    if not entry_path.is_file():
        return []
    defaults, _ = describe_notebook_params(entry_path)
    base_val = float((base_overrides or {}).get(drive_param, defaults.get(drive_param, 0.0)) or 0.0)
    values = [float(base_val + offset) for offset in poses]
    try:
        sub_kwargs: dict[str, Any] = (
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
            if os.name == "nt"
            else {}
        )
        proc = subprocess.run(
            [
                console_python_executable(),
                "-s",
                "-u",
                "-c",
                _DYN_INTERFERENCE_RUNNER,
                str(entry_path),
                json.dumps(dict(base_overrides or {})),
                drive_param,
                json.dumps(values),
                str(float(time_budget_s)),
            ],
            cwd=ws_root,
            env=_workspace_sub_env(ws_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(16.0, float(time_budget_s) + 12.0),
            **sub_kwargs,
        )
        return _parse_streamed_interference_pairs(proc.stdout or "", prefix=_DYN_HIT_PREFIX)
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return _parse_streamed_interference_pairs(partial, prefix=_DYN_HIT_PREFIX)
    except Exception:
        return []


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


def _safe_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "")).strip("_") or "part"


def _boxes_overlap_xy(a: list[float], b: list[float], margin: float = 1.0) -> bool:
    if len(a) != 6 or len(b) != 6:
        return False
    return (
        a[0] <= b[3] + margin
        and b[0] <= a[3] + margin
        and a[1] <= b[4] + margin
        and b[1] <= a[4] + margin
        and a[2] <= b[5] + margin
        and b[2] <= a[5] + margin
    )


def _update_live_preview(
    live_preview_dir: Path,
    entry_name: str,
    product_kind: str,
    entries: list[dict[str, Any]],
    parts_info: list[dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]]]:
    """Export intermediate Part/Assembly STLs and rebuild ``live_preview.glb`` incrementally."""
    try:
        live_preview_dir.mkdir(parents=True, exist_ok=True)
        parts_dir = live_preview_dir / "parts"
        parts_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = live_preview_dir / "manifest.json"
        manifest: dict[str, Any] = {
            "mode": "parts",
            "parts": {},
            "assembly_entry": "",
            "assembly_parts": [],
        }
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    manifest.update(loaded)
            except Exception:
                pass
        if not isinstance(manifest.get("parts"), dict):
            manifest["parts"] = {}

        entry_slug = _safe_slug(Path(entry_name).stem)
        fast_preview = len(entries) > 25
        exported_recs: list[dict[str, Any]] = []
        for idx, (ent, pinfo) in enumerate(zip(entries, parts_info)):
            safe_id = _safe_slug(str(ent.get("id") or f"part_{idx + 1}"))
            prefix = "asm" if product_kind == "Assembly" else entry_slug
            rel_stl = f"parts/{prefix}_{idx}_{safe_id}.stl"
            stl_path = live_preview_dir / rel_stl
            if fast_preview:
                export_stl_shape(ent["solid"].wrapped, str(stl_path))
            else:
                ops._export_stl_fine(ent["solid"].wrapped, str(stl_path))
            exported_recs.append(
                {
                    "id": str(ent.get("id") or f"part_{idx + 1}"),
                    "name": str(ent.get("name") or ent.get("id") or f"part_{idx + 1}"),
                    "stl": rel_stl,
                    "color": ent.get("color"),
                    "volume": pinfo.get("volume"),
                    "bbox": pinfo.get("bbox"),
                    "entry": entry_name,
                }
            )

        out_glb = live_preview_dir / "live_preview.glb"
        if product_kind == "Assembly":
            manifest["mode"] = "assembly"
            manifest["assembly_entry"] = entry_name
            manifest["assembly_parts"] = exported_recs
            part_stls = [
                (r["id"], live_preview_dir / r["stl"], r.get("color"))
                for r in exported_recs
                if (live_preview_dir / r["stl"]).is_file()
            ]
            built = build_highlighted_glb(part_stls, "__all__", out_glb) if part_stls else None
            tmp_m = manifest_path.with_suffix(".json.tmp")
            tmp_m.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_m.replace(manifest_path)
            _prune_unreferenced_live_stls(live_preview_dir, manifest)
            return bool(built), exported_recs

        manifest["parts"][entry_name] = exported_recs
        if manifest.get("mode") == "assembly" and out_glb.is_file():
            tmp_m = manifest_path.with_suffix(".json.tmp")
            tmp_m.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_m.replace(manifest_path)
            return False, list(manifest.get("assembly_parts") or [])

        manifest["mode"] = "parts"
        all_recs: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        placed_boxes: list[list[float]] = []
        translations: dict[str, list[float]] = {}
        part_stls = []
        for mod_name in sorted(manifest["parts"].keys()):
            for rec in manifest["parts"][mod_name] or []:
                stl_file = live_preview_dir / str(rec.get("stl") or "")
                if not stl_file.is_file():
                    continue
                raw_id = str(rec.get("id") or "part")
                uid = raw_id if raw_id not in seen_ids else f"{rec.get('entry', mod_name)}::{raw_id}"
                seen_ids.add(uid)
                bb = rec.get("bbox")
                if isinstance(bb, list) and len(bb) == 6:
                    dx = 0.0
                    cur = [float(v) for v in bb]
                    if any(_boxes_overlap_xy(cur, prev) for prev in placed_boxes):
                        max_x = max(b[3] for b in placed_boxes)
                        gap = max(15.0, 0.15 * max(1.0, cur[3] - cur[0]))
                        dx = (max_x + gap) - cur[0]
                        cur = [cur[0] + dx, cur[1], cur[2], cur[3] + dx, cur[4], cur[5]]
                    placed_boxes.append(cur)
                    if abs(dx) > 1e-6:
                        translations[uid] = [round(dx, 3), 0.0, 0.0]
                rec_copy = {**rec, "uid": uid}
                all_recs.append(rec_copy)
                part_stls.append((uid, stl_file, rec.get("color")))

        built = build_highlighted_glb(part_stls, "__all__", out_glb, translations=translations) if part_stls else None
        tmp_m = manifest_path.with_suffix(".json.tmp")
        tmp_m.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_m.replace(manifest_path)
        _prune_unreferenced_live_stls(live_preview_dir, manifest)
        return bool(built), all_recs
    except Exception:
        return False, []


def _prune_unreferenced_live_stls(live_preview_dir: Path, manifest: dict[str, Any]) -> None:
    """Remove stale STL files in ``live/parts`` that are no longer referenced by manifest."""
    parts_dir = live_preview_dir / "parts"
    if not parts_dir.is_dir():
        return
    keep: set[str] = set()
    if manifest.get("mode") == "assembly":
        for rec in manifest.get("assembly_parts") or []:
            rel = str(rec.get("stl") or "")
            if rel:
                keep.add(Path(rel).name)
    else:
        for recs in (manifest.get("parts") or {}).values():
            for rec in recs or []:
                rel = str(rec.get("stl") or "")
                if rel:
                    keep.add(Path(rel).name)
    for stl in parts_dir.glob("*.stl"):
        if stl.name not in keep:
            try:
                stl.unlink()
            except OSError:
                pass


def _execute_notebook_probe_inproc(
    entry_path: Path,
    *,
    overrides: dict[str, Any] | None = None,
    through: int | None = None,
    cache: bool = True,
    live_preview_dir: Path | None = None,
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
    dynamic_interference_pairs: list[dict[str, Any]] = []
    live_preview_updated = False
    live_parts: list[dict[str, Any]] = []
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
        if live_preview_dir is not None and through is None and entries:
            live_preview_updated, live_parts = _update_live_preview(
                live_preview_dir,
                entry_path.name,
                product_kind,
                entries,
                parts_info,
            )
        diag = ops._assembly_spatial_diagnostics(parts_info)
        interference_pairs = check_notebook_interference_safe(
            entry_path.parent,
            entry_path.name,
            eff_overrides,
            time_budget_s=8.0,
        )
        if (
            product_kind == "Assembly"
            and through is None
            and not any(p.get("severe") for p in interference_pairs)
            and defaults
        ):
            try:
                from .motion import detect_motion_candidates

                cands = detect_motion_candidates(defaults, part_count=len(entries))
                if cands:
                    dynamic_interference_pairs = check_dynamic_assembly_interference(
                        entry_path.parent,
                        entry_path.name,
                        eff_overrides,
                        cands[0]["param"],
                        time_budget_s=6.0,
                    )
            except Exception:
                pass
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
        "dynamic_interference_pairs": dynamic_interference_pairs,
        "live_preview_updated": live_preview_updated,
        "live_parts": live_parts,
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
    live_preview_dir: Path | None = None,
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
            "live_preview_updated": False,
            "live_parts": [],
            "stdout": "",
            "stderr": f"notebook not found: {entry_rel}",
        }

    root = (project_root or Path(__file__).resolve().parents[1]).resolve()
    live_arg = repr(str(live_preview_dir.resolve())) if live_preview_dir is not None else "None"
    driver = (
        "import json; from pathlib import Path; "
        "from cadagent.sca_workspace import _execute_notebook_probe_inproc, _JSON_START, _JSON_END; "
        f"_lp = ({live_arg}); "
        f"res = _execute_notebook_probe_inproc(Path({str(entry_path)!r}), "
        f"overrides={dict(overrides or {})!r}, through={through!r}, cache={bool(cache)!r}, "
        "live_preview_dir=(Path(_lp) if _lp else None)); "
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
        sub_kwargs: dict[str, Any] = (
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
            if os.name == "nt"
            else {}
        )
        proc = subprocess.run(
            [console_python_executable(), "-s", "-c", driver],
            cwd=ws_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            **sub_kwargs,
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
        "dynamic_interference_pairs": parsed.get("dynamic_interference_pairs", []),
        "live_preview_updated": bool(parsed.get("live_preview_updated", False)),
        "live_parts": parsed.get("live_parts", []),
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

    metrics = ops.export_model(run.product, preview_dir)
    image_path = str(metrics.get("views_4panel") or "")
    if not image_path or not Path(image_path).is_file():
        vp = preview_dir / "viewport.png"
        if vp.is_file() and vp.stat().st_size > 0:
            image_path = str(vp)

    solids, entries, _, _ = ops._normalize_export_target(run.product)
    diag = metrics.get("assembly_diagnostics") or {}
    parts_summary = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
            "volume": round(float(p.get("volume", 0.0)), 2),
            "bbox": p.get("bbox"),
        }
        for p in (metrics.get("parts") or [])
    ]
    interference_pairs = check_notebook_interference_safe(
        entry_path.parent,
        entry_path.name,
        eff_overrides,
        time_budget_s=8.0,
    )
    return {
        "entry": entry_path.name,
        "product_kind": type(run.product).__name__,
        "image_path": image_path,
        "summary": {
            "solid_count": len(solids),
            "parts": parts_summary,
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
        sub_kwargs: dict[str, Any] = (
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
            if os.name == "nt"
            else {}
        )
        proc = subprocess.run(
            [console_python_executable(), "-s", "-c", driver],
            cwd=ws_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            **sub_kwargs,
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


def _try_capture_scadpkg(
    ws_root: Path,
    entry_path: Path,
    pkg_path: Path,
    overrides: dict[str, Any],
    *,
    timeout_s: int = 25,
) -> bool:
    """Best-effort bounded ``scad.capture(..., include_scene=False)`` in a subprocess."""
    root = Path(__file__).resolve().parents[1].resolve()
    driver = (
        "from pathlib import Path; import simplecadapi as scad; "
        "from simplecadapi.runtime import run_notebook; "
        f"r = run_notebook(Path({str(entry_path)!r}), overrides={overrides or None!r}, cache=True); "
        f"scad.capture(r.definition, Path({str(pkg_path)!r}), include_scene=False)"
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
    try:
        sub_kwargs: dict[str, Any] = (
            {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
            if os.name == "nt"
            else {}
        )
        proc = subprocess.run(
            [console_python_executable(), "-s", "-c", driver],
            cwd=ws_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            **sub_kwargs,
        )
        return proc.returncode == 0 and pkg_path.is_file() and pkg_path.stat().st_size > 0
    except Exception:
        return False


def run_and_export_notebook(
    workspace_dir: str | Path,
    entry_rel: str,
    *,
    params: dict[str, Any] | None = None,
    out_dir: str | Path = ".",
    cache: bool = True,
    caller_file: str | Path | None = None,
) -> dict[str, Any]:
    """Execute entry Marimo notebook and export AP242DIS STEP, STL, PNGs, and bounded ``.scadpkg``."""
    ws_candidate = Path(workspace_dir)
    if caller_file is not None and not ws_candidate.is_absolute():
        rel_ws = (Path(caller_file).resolve().parent / ws_candidate).resolve()
        ws_root = rel_ws if rel_ws.exists() else ws_candidate.resolve()
    else:
        ws_root = ws_candidate.resolve()
    entry_path = _safe_workspace_path(ws_root, entry_rel)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    if str(ws_root) not in sys.path:
        sys.path.insert(0, str(ws_root))

    overrides = _expand_overrides_for_notebook(entry_path, params)
    run = run_notebook(entry_path, overrides=overrides or None, cache=cache)
    if run.product is None:
        raise ValueError(f"notebook {entry_rel} produced no product")

    # Export STEP (AP242DIS), STL, per-part STLs, viewport & 4-panel PNGs via fast path (~2-3s).
    p = dict(params or {})
    metrics = ops.export_model(run.product, out, meta=p)

    assembly_diag = metrics.get("assembly_diagnostics") or {}
    metrics["assembly_diagnostics"] = assembly_diag
    metrics["notebook_entry"] = entry_rel
    metrics["notebook_cells"] = _summarize_notebook_cells(run.cells)

    pkg_path = out / "model.scadpkg"
    if _try_capture_scadpkg(ws_root, entry_path, pkg_path, overrides, timeout_s=25):
        metrics["scadpkg"] = str(pkg_path)
    else:
        metrics["scadpkg"] = None

    # Save initial metrics before interference checks so an OCCT timeout cannot lose exported artifacts
    (out / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        assembly_diag["interference_pairs"] = check_notebook_interference_safe(
            ws_root, entry_rel, overrides, time_budget_s=10.0
        )
        metrics["assembly_diagnostics"] = assembly_diag
        (out / "metrics.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    return metrics
