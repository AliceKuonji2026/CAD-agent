"""Compile a ModelPlan into a parameterized, readable model.py.

Two execution paths coexist for the Phase-1 migration:

* legacy plans use the part-specific ops in ``cadagent.cadlib.OPS``;
* generic plans use a feature graph whose nodes map to ``GENERIC_OPS``.

Generic nodes may reference parameters (``$base_w``), earlier node ids
(``target``/``inputs``), and compile-time arithmetic expressions (``=base_d/2``).
Expressions are evaluated here, before code generation, with an AST allow-list;
the generated script still only imports ``cadagent.cadlib.ops``.
"""

from __future__ import annotations

import ast
import json
import math
import operator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cadlib import GENERIC_INPUT_MODE, GENERIC_OPS, OPS
from .sca_docs import is_baseline_infra
from .schemas import Feature, ModelPlan


class CompileError(RuntimeError):
    pass


@dataclass
class CompileResult:
    model_py: Path
    params_json: Path
    code: str


# ---------------------------------------------------------------------------
# Safe compile-time expressions
# ---------------------------------------------------------------------------

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "radians": math.radians,
    "degrees": math.degrees,
    "sqrt": math.sqrt,
    "hypot": math.hypot,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval_node(node: ast.AST, params: dict[str, float]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, params)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in params:
            return params[node.id]
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise CompileError(f"unknown name in expression: {node.id}")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        return _BIN_OPS[type(node.op)](
            _eval_node(node.left, params), _eval_node(node.right, params)
        )
    if isinstance(node, ast.UnaryOp):
        value = _eval_node(node.operand, params)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.UAdd):
            return +value
        if isinstance(node.op, ast.Not):
            return not value
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, params)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval_node(comparator, params)
            fn = _CMP_OPS.get(type(op))
            if fn is None:
                raise CompileError(f"unsupported comparison: {type(op).__name__}")
            if not fn(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BoolOp):
        values = [_eval_node(v, params) for v in node.values]
        if isinstance(node.op, ast.And):
            return all(values)
        if isinstance(node.op, ast.Or):
            return any(values)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval_node(elt, params) for elt in node.elts]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _FUNCS.get(node.func.id)
        if fn is None:
            raise CompileError(f"function not allowed in expression: {node.func.id}")
        if node.keywords:
            raise CompileError("keyword arguments are not allowed in expressions")
        return fn(*[_eval_node(a, params) for a in node.args])
    raise CompileError(f"unsupported expression node: {type(node).__name__}")


def eval_expression(expr: str, params: dict[str, float]) -> Any:
    """Evaluate a compile-time expression with a strict AST allow-list."""
    try:
        tree = ast.parse(expr.replace("$", ""), mode="eval")
        return _eval_node(tree, params)
    except CompileError:
        raise
    except Exception as exc:  # syntax/runtime error in the expression
        raise CompileError(f"invalid expression {expr!r}: {exc}") from exc


def _arg_expr(value: Any, params: dict[str, float]) -> str:
    if isinstance(value, str):
        if value.startswith("$"):
            key = value[1:]
            if key not in params:
                raise CompileError(f"unknown parameter reference: {value}")
            return f'P["{key}"]'
        if value.startswith("="):
            return repr(eval_expression(value[1:], params))
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_arg_expr(v, params) for v in value) + "]"
    if isinstance(value, tuple):
        return "(" + ", ".join(_arg_expr(v, params) for v in value) + ")"
    if isinstance(value, dict):
        return "{" + ", ".join(
            f"{k!r}: {_arg_expr(v, params)}" for k, v in value.items()
        ) + "}"
    return repr(value)


# ---------------------------------------------------------------------------
# Feature graph helpers
# ---------------------------------------------------------------------------

def _feature_id(feature: Feature, index: int) -> str:
    return feature.id.strip() or f"f{index}"


def _order_features(
    features: list[Feature], params: dict[str, float]
) -> tuple[list[tuple[Feature, str, str]], str]:
    """Return (ordered features with ids/vars, final var).

    ``when`` is evaluated first; a skipped node cannot be referenced.
    """
    ids: list[str] = []
    for i, feature in enumerate(features):
        fid = _feature_id(feature, i)
        if fid in ids:
            raise CompileError(f"duplicate feature id: {fid}")
        ids.append(fid)

    graph = {fid: feature for fid, feature in zip(ids, features)}
    vars = {fid: f"f{i}" for i, fid in enumerate(ids)}
    skipped: set[str] = set()
    for fid, feature in graph.items():
        if feature.when:
            if not bool(eval_expression(feature.when, params)):
                skipped.add(fid)

    ordered: list[tuple[Feature, str, str]] = []
    done: set[str] = set(skipped)
    remaining = [fid for fid in ids if fid not in skipped]

    while remaining:
        progressed = False
        for fid in list(remaining):
            feature = graph[fid]
            deps = ([feature.target] if feature.target else []) + list(feature.inputs)
            for dep in deps:
                if dep not in graph:
                    raise CompileError(f"feature {fid} references unknown id: {dep}")
                if dep in skipped:
                    raise CompileError(f"feature {fid} depends on skipped feature: {dep}")
            if all(dep in done for dep in deps):
                ordered.append((feature, fid, vars[fid]))
                done.add(fid)
                remaining.remove(fid)
                progressed = True
        if not progressed:
            raise CompileError(f"feature graph has a dependency cycle: {remaining}")

    if not ordered:
        raise CompileError("all features were skipped")
    return ordered, ordered[-1][2]


# ---------------------------------------------------------------------------
# Legacy compiler
# ---------------------------------------------------------------------------

def _op_call(op_name: str, arg_names: tuple[str, ...], takes_shape: bool) -> str:
    arg_expr = "{k: P[k] for k in " + repr(list(arg_names)) + "}"
    if takes_shape:
        return f"s = ops.{op_name}(s, **{arg_expr})"
    return f"s = ops.{op_name}(**{arg_expr})"


def _compile_legacy(plan: ModelPlan, run_dir: Path) -> CompileResult:
    if not plan.features:
        raise CompileError("plan has no features")
    if plan.features[0].op not in OPS:
        raise CompileError(f"unknown first op: {plan.features[0].op}")
    if OPS[plan.features[0].op].takes_shape:
        raise CompileError("first feature must create a shape, not consume one")

    for feature in plan.features:
        spec = OPS.get(feature.op)
        if spec is None:
            raise CompileError(f"unknown op: {feature.op}")
        missing = [name for name in spec.arg_names if name not in plan.params]
        if missing:
            raise CompileError(f"op {feature.op} missing params: {missing}")

    params_json = run_dir / "params.json"
    params_json.write_text(json.dumps(plan.params, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        '"""Generated by cadagent.compiler from a ModelPlan. Do not edit by hand."""',
        "from cadagent.cadlib import ops",
        "",
        "P = " + repr(dict(plan.params)),
        "s = None",
    ]
    for feature in plan.features:
        spec = OPS[feature.op]
        lines.append("# " + (feature.note or spec.doc))
        lines.append(_op_call(spec.name, spec.arg_names, spec.takes_shape))
    lines.append("ops.export_model(s, '.', meta={k: P[k] for k in P})")
    lines.append("")
    return _write(plan, run_dir, params_json, lines)


# ---------------------------------------------------------------------------
# Generic compiler
# ---------------------------------------------------------------------------

def _compile_generic(plan: ModelPlan, run_dir: Path) -> CompileResult:
    for feature in plan.features:
        if feature.op not in GENERIC_OPS:
            raise CompileError(f"unknown generic op: {feature.op}")
        mode = GENERIC_INPUT_MODE[feature.op]
        if mode == "target" and not feature.target:
            raise CompileError(f"op {feature.op} requires a target")
        if mode == "inputs" and not feature.inputs:
            raise CompileError(f"op {feature.op} requires inputs")
        if mode == "none" and (feature.target or feature.inputs):
            raise CompileError(f"op {feature.op} does not consume shapes")

    ordered, final_var = _order_features(plan.features, plan.params)
    params_json = run_dir / "params.json"
    params_json.write_text(json.dumps(plan.params, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        '"""Generated by cadagent.compiler from a FeatureGraph. Do not edit by hand."""',
        "from cadagent.cadlib import ops",
        "",
        "P = " + repr(dict(plan.params)),
    ]
    vars_by_id = {fid: var for _, fid, var in ordered}
    for feature, fid, var in ordered:
        mode = GENERIC_INPUT_MODE[feature.op]
        args = ", ".join(
            f"{name}={_arg_expr(value, plan.params)}"
            for name, value in feature.args.items()
        )
        if mode == "none":
            call = f"ops.{feature.op}({args})"
        elif mode == "target":
            target = vars_by_id[feature.target]
            call = f"ops.{feature.op}({target}{', ' if args else ''}{args})"
        else:
            inputs = ", ".join(vars_by_id[item] for item in feature.inputs)
            call = f"ops.{feature.op}({inputs})"
        lines.append(f"# {fid}: {feature.note or feature.op}")
        lines.append(f"{var} = {call}")
    final_feature = ordered[-1][0]
    if final_feature.op == "compound" and final_feature.inputs:
        parts_arg = ", ".join(f"({item!r}, {vars_by_id[item]})" for item in final_feature.inputs)
        lines.append(
            f"ops.export_model({final_var}, '.', meta={{k: P[k] for k in P}}, parts=[{parts_arg}])"
        )
    else:
        lines.append(f"ops.export_model({final_var}, '.', meta={{k: P[k] for k in P}})")
    lines.append("")
    return _write(plan, run_dir, params_json, lines)


def _write(
    plan: ModelPlan, run_dir: Path, params_json: Path, lines: list[str]
) -> CompileResult:
    code = "\n".join(lines)
    model_py = run_dir / "model.py"
    model_py.write_text(code, encoding="utf-8")
    return CompileResult(model_py=model_py, params_json=params_json, code=code)


def _strip_p_override(code: str) -> str:
    """Remove top-level ``P = {...}`` if the LLM emitted one so ``plan.params`` stays authoritative."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise CompileError(f"invalid SimpleCADAPI script syntax: {exc}") from exc

    has_result = any(
        isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "RESULT" for t in node.targets)
        for node in tree.body
    )
    if not has_result:
        raise CompileError("SimpleCADAPI script must assign final Solid/Part/Assembly to RESULT")

    lines = code.splitlines()
    drop_ranges: list[tuple[int, int]] = []
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "P"
            and node.lineno is not None
            and node.end_lineno is not None
        ):
            drop_ranges.append((node.lineno, node.end_lineno))
    if not drop_ranges:
        return code
    kept = [
        line
        for idx, line in enumerate(lines, start=1)
        if not any(lo <= idx <= hi for lo, hi in drop_ranges)
    ]
    return "\n".join(kept).strip()


def find_referenced_params(code: str, params: dict[str, Any]) -> set[str]:
    """Return parameter keys explicitly accessed via ``P["k"]`` or ``P.get("k")``.

    If ``P`` is accessed dynamically (e.g. ``P.items()``, ``**P``, ``P[var]``,
    or passed into a helper call), return all keys in ``params`` so nothing is
    falsely pruned.
    """
    all_keys = set(params)
    if not all_keys or not code.strip():
        return all_keys
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return all_keys

    parent_by_id: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parent_by_id[id(child)] = parent

    referenced: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Name) and node.id == "P"):
            continue
        parent = parent_by_id.get(id(node))
        if isinstance(parent, ast.Subscript) and parent.value is node:
            slc = parent.slice
            if isinstance(slc, ast.Constant) and isinstance(slc.value, str):
                referenced.add(slc.value)
                continue
            return all_keys
        if isinstance(parent, ast.Attribute) and parent.value is node and parent.attr == "get":
            grandparent = parent_by_id.get(id(parent))
            if (
                isinstance(grandparent, ast.Call)
                and grandparent.func is parent
                and grandparent.args
                and isinstance(grandparent.args[0], ast.Constant)
                and isinstance(grandparent.args[0].value, str)
            ):
                referenced.add(grandparent.args[0].value)
                continue
            return all_keys
        return all_keys

    matched = referenced & all_keys
    return matched if matched else all_keys


def _compile_sca_script(plan: ModelPlan, run_dir: Path) -> CompileResult:
    code = str(plan.features[0].args.get("code", "")).strip()
    if not code:
        raise CompileError("sca_script feature is missing code")
    code = _strip_p_override(code)

    params_json = run_dir / "params.json"
    params_json.write_text(json.dumps(plan.params, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        '"""Generated by cadagent from a SimpleCADAPI parametric script (standalone-capable)."""',
        "import math",
        "import simplecadapi as scad",
        "from simplecadapi import ql",
        "try:",
        "    from cadagent.cadlib import ops",
        "    from cadagent.cadlib import sca_helpers as cad_helpers",
        "    hlp = cad_helpers",
        "    H = cad_helpers",
        "except ImportError:",
        "    ops = None",
        "    cad_helpers = None",
        "    hlp = None",
        "    H = None",
        "",
        "P = " + repr(dict(plan.params)),
        "",
        code,
        "",
        "if ops is not None:",
        "    ops.export_model(RESULT, '.', meta=dict(P))",
        "else:",
        "    from simplecadapi.exporter.step import export_product_package_to_step",
        "    from simplecadapi.exporter.stl import export_product_package_to_stl",
        "    from simplecadapi.kernel.ocp_export import export_step_shapes, export_stl_shape",
        "    if hasattr(RESULT, 'wrapped'):",
        "        export_step_shapes([RESULT.wrapped], 'model.step')",
        "        export_stl_shape(RESULT.wrapped, 'model.stl')",
        "    else:",
        "        export_product_package_to_step(RESULT, 'model.step')",
        "        export_product_package_to_stl(RESULT, 'model.stl')",
        "",
    ]
    return _write(plan, run_dir, params_json, lines)


def _snapshot_workspace(src_ws: Path, dst_ws: Path) -> None:
    """Copy non-cache workspace files into ``vN/workspace`` so each version is self-contained."""
    if not src_ws.is_dir():
        return
    ignored = {".simplecad", "__pycache__", "__marimo__"}
    src_root = src_ws.resolve()
    dst_root = dst_ws.resolve()
    dst_root.mkdir(parents=True, exist_ok=True)
    for item in src_root.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(src_root)
        if any(part.startswith(".") or part in ignored for part in rel.parts):
            continue
        target = dst_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item.read_bytes())


def resolve_notebook_workspace(args: dict[str, Any], *fallback_dirs: Path) -> str:
    """Resolve an ``sca_notebook`` workspace path, falling back to local snapshot dirs across machines."""
    raw = str(args.get("workspace", "")).strip()
    entry = str(args.get("entry", "product.py")).strip() or "product.py"
    if raw and (Path(raw) / entry).is_file():
        return raw
    for base in fallback_dirs:
        cand = base / "workspace"
        if (cand / entry).is_file():
            return str(cand.resolve())
    return raw


def _compile_sca_notebook(plan: ModelPlan, run_dir: Path) -> CompileResult:
    args = plan.features[0].args
    entry = str(args.get("entry", "")).strip()
    workspace = resolve_notebook_workspace(args, run_dir, run_dir.parent)
    if not entry or not workspace:
        raise CompileError("sca_notebook feature is missing entry or workspace")

    snapshot_ws = run_dir / "workspace"
    if Path(workspace).resolve() != snapshot_ws.resolve():
        _snapshot_workspace(Path(workspace), snapshot_ws)
    ws_arg = "workspace" if (snapshot_ws / entry).is_file() else workspace

    defaults: dict[str, Any] = {}
    cell_groups: dict[str, list[str]] = {}
    entry_file = (snapshot_ws / entry) if (snapshot_ws / entry).is_file() else (Path(workspace) / entry)
    if entry_file.is_file():
        try:
            from .sca_workspace import describe_notebook_params

            defaults, cell_groups = describe_notebook_params(entry_file)
        except Exception:
            defaults, cell_groups = {}, {}

    params_json = run_dir / "params.json"
    params_json.write_text(json.dumps(plan.params, ensure_ascii=False, indent=2), encoding="utf-8")

    cache_flag = not is_baseline_infra()
    lines = [
        '"""Generated by cadagent from a SimpleCADAPI Marimo Notebook Workspace (standalone-capable)."""',
        "",
        "P = " + repr(dict(plan.params)),
        "_DEFAULTS = " + repr(defaults),
        "_CELL_GROUPS = " + repr(list(cell_groups.values())),
        "",
        "try:",
        "    from cadagent.sca_workspace import run_and_export_notebook",
        f"    run_and_export_notebook(workspace_dir={ws_arg!r}, entry_rel={entry!r}, params=P, out_dir='.', cache={cache_flag!r}, caller_file=__file__)",
        "except ImportError:",
        "    from simplecadapi.runtime import run_notebook",
        "    from simplecadapi.exporter.step import export_product_package_to_step",
        "    from simplecadapi.exporter.stl import export_product_package_to_stl",
        "    _eff = {}",
        "    _grouped = set()",
        "    for _names in _CELL_GROUPS:",
        "        _grouped.update(_names)",
        "        if any(_n in P for _n in _names):",
        "            _part = {_n: (P[_n] if _n in P else _DEFAULTS.get(_n)) for _n in _names}",
        "            if all(_v is not None for _v in _part.values()):",
        "                _eff.update(_part)",
        "    for _k, _v in P.items():",
        "        if _k not in _grouped and _k in _DEFAULTS:",
        "            _eff[_k] = _v",
        "    _overrides = _eff if _eff and not all(_k in _DEFAULTS and _DEFAULTS[_k] == _v for _k, _v in _eff.items()) else None",
        f"    _run = run_notebook({f'{ws_arg}/{entry}'!r}, overrides=_overrides, cache={cache_flag!r})",
        "    export_product_package_to_step(_run.definition, 'model.step')",
        "    export_product_package_to_stl(_run.definition, 'model.stl')",
        "",
    ]
    return _write(plan, run_dir, params_json, lines)


def compile_plan(plan: ModelPlan, run_dir: str | Path) -> CompileResult:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    if not plan.features:
        raise CompileError("plan has no features")

    if len(plan.features) == 1 and plan.features[0].op == "sca_script":
        return _compile_sca_script(plan, run_dir)
    if len(plan.features) == 1 and plan.features[0].op == "sca_notebook":
        return _compile_sca_notebook(plan, run_dir)

    legacy = all(feature.op in OPS for feature in plan.features)
    generic = all(feature.op in GENERIC_OPS for feature in plan.features)
    if legacy and generic:
        # No op name is in both registries today, but keep the check explicit.
        raise CompileError("cannot mix legacy and generic ops in one plan")
    if generic:
        return _compile_generic(plan, run_dir)
    if legacy:
        return _compile_legacy(plan, run_dir)
    unknown = [f.op for f in plan.features if f.op not in OPS and f.op not in GENERIC_OPS]
    raise CompileError(f"unknown op(s): {unknown}")
