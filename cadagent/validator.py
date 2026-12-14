"""Three-layer result validation: process -> geometry -> requirements.

Geometry is measured from the exported STEP with SimpleCADAPI's inspection
module, so a non-zero exit code alone is never treated as success.  Feature
values such as the support angle are read from metrics.json written by the
generated model; the report must call that self-reported, not independent.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from simplecadapi.inspect.brep import inspect_step_rbrepinspection

from .sandbox import ExecutionResult
from .schemas import CheckResult, CheckSpec, ModelPlan, ValidationReport


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _actual_value(check_id: str, inspection: Any, metrics: dict[str, Any]) -> Any:
    value: Any
    if check_id == "solid_valid":
        return bool(inspection.valid)
    if check_id == "volume_positive":
        return float(inspection.volume) > 0
    if check_id == "volume":
        return float(inspection.volume)
    if check_id == "surface_area":
        return float(inspection.surface_area)
    if check_id.startswith("bbox_"):
        axis = check_id.removeprefix("bbox_")
        index = {"x": (0, 3), "y": (1, 4), "z": (2, 5)}.get(axis)
        if index is None:
            raise KeyError(check_id)
        lo, hi = index
        box = inspection.bounding_box
        return float(box[hi]) - float(box[lo])
    if check_id == "support_angle":
        return metrics.get("angle")
    if check_id == "notch_width":
        return metrics.get("notch_w")
    if check_id == "constraint_solved":
        return metrics.get("constraint_solved")
    counts = metrics.get("counts")
    if isinstance(counts, dict):
        count_map = {"solid_count": "solid", "face_count": "unique_faces", "edge_count": "unique_edges"}
        if check_id in count_map and count_map[check_id] in counts:
            return counts[count_map[check_id]]
    if check_id in metrics:
        return metrics[check_id]
    params = metrics.get("params")
    if isinstance(params, dict) and check_id in params:
        return params[check_id]
    raise KeyError(check_id)


def _evaluate(spec: CheckSpec, inspection: Any, metrics: dict[str, Any]) -> CheckResult:
    try:
        actual = _actual_value(spec.id, inspection, metrics)
    except KeyError:
        return CheckResult(
            id=spec.id,
            kind=spec.kind,
            ok=False,
            expected=spec.expected,
            actual=None,
            tol=spec.tol,
            unit=spec.unit,
            message=f"无法取得检查项 {spec.id} 的实测值",
        )

    expected = spec.expected
    if isinstance(expected, bool):
        ok = bool(actual) == expected
        message = "" if ok else f"{spec.id}: expected {expected}, actual {actual}"
    else:
        exp = _num(expected)
        act = _num(actual)
        if exp is None or act is None:
            ok = actual == expected
            message = "" if ok else f"{spec.id}: expected {expected}, actual {actual}"
        else:
            tol = spec.tol if spec.tol is not None else 0.5
            ok = abs(act - exp) <= tol
            message = (
                ""
                if ok
                else f"{spec.id}: expected {exp}±{tol}{spec.unit or ''}, actual {act:.3f}"
            )
    return CheckResult(
        id=spec.id,
        kind=spec.kind,
        ok=ok,
        expected=expected,
        actual=actual,
        tol=spec.tol,
        unit=spec.unit,
        message=message,
    )


def validate(
    plan: ModelPlan,
    execution: ExecutionResult,
    acceptance: list[CheckSpec] | None = None,
) -> ValidationReport:
    checks: list[CheckResult] = []

    checks.append(
        CheckResult(
            id="process_exit",
            kind="process",
            ok=execution.returncode == 0,
            expected=0,
            actual=execution.returncode,
            message="" if execution.returncode == 0 else f"exit code {execution.returncode}",
        )
    )

    step = execution.artifacts.step
    step_ok = bool(step and Path(step).exists() and Path(step).stat().st_size > 0)
    checks.append(
        CheckResult(
            id="step_exists",
            kind="process",
            ok=step_ok,
            expected="non-empty STEP",
            actual=step,
            message="" if step_ok else "未生成非空 STEP 文件",
        )
    )
    stl = execution.artifacts.stl
    stl_ok = bool(stl and Path(stl).exists() and Path(stl).stat().st_size > 0)
    checks.append(
        CheckResult(
            id="stl_exists",
            kind="process",
            ok=stl_ok,
            expected="non-empty STL",
            actual=stl,
            message="" if stl_ok else "未生成非空 STL 文件",
        )
    )

    inspection = None
    metrics: dict[str, Any] = {}
    if step_ok:
        try:
            inspection = inspect_step_rbrepinspection(step)
            metrics_path = Path(step).parent / "metrics.json"
            if metrics_path.exists():
                metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        except Exception as exc:  # corrupted STEP etc.
            checks.append(
                CheckResult(
                    id="step_readable",
                    kind="geometry",
                    ok=False,
                    message=f"STEP 读取失败: {exc}",
                )
            )

    if inspection is not None:
        specs: dict[str, CheckSpec] = {spec.id: spec for spec in plan.checks}
        for spec in acceptance or []:
            specs[spec.id] = spec
        for spec in specs.values():
            checks.append(_evaluate(spec, inspection, metrics))
        if metrics.get("constraint_solved") is False and "constraint_solved" not in specs:
            checks.append(
                CheckResult(
                    id="constraint_solved",
                    kind="geometry",
                    ok=False,
                    expected=True,
                    actual=False,
                    message="装配约束求解未全部收敛",
                )
            )
        diag = metrics.get("assembly_diagnostics") or {}
        floating = diag.get("floating_parts") or []
        intentionally_split = (
            any(f.op == "compound" for f in plan.features)
            or "solid_count" in specs
            or bool(
                re.search(
                    r"(分体|分离|悬空|爆炸|独立盖|杯盖|盖子|separate|split|detached|exploded|lid)",
                    f"{plan.part} {plan.summary}",
                    re.I,
                )
            )
        )
        if floating and not intentionally_split and "assembly_connected" not in specs:
            desc = ", ".join(f"{fp['id']}({fp['min_gap_mm']}mm)" for fp in floating[:4])
            checks.append(
                CheckResult(
                    id="assembly_connected",
                    kind="geometry",
                    ok=False,
                    expected=True,
                    actual=False,
                    message=f"检测到孤立悬浮部件（距其余部件过远）：{desc}；请检查 Placement 坐标或改用装配约束对齐。",
                )
            )

    failures = [check for check in checks if not check.ok]
    suggested = None
    if failures:
        suggested = "; ".join(f.message for f in failures if f.message) or "检查未通过"
    return ValidationReport(
        passed=not failures,
        checks=checks,
        failures=failures,
        suggested_fix=suggested,
        runtime_ms=execution.duration_ms,
    )


def max_dim_error(report: ValidationReport | None) -> float | None:
    if report is None:
        return None
    errors: list[float] = []
    for check in report.checks:
        if check.kind != "requirement":
            continue
        exp = _num(check.expected)
        act = _num(check.actual)
        if exp is not None and act is not None:
            errors.append(abs(act - exp))
    return max(errors) if errors else None
