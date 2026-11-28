"""Self-built tool wrappers around SimpleCADAPI.

The generated model.py calls these operations only; it never imports SCA
directly.  This is the "tool encapsulation" layer required by the project.
"""

from __future__ import annotations

import json
import math
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

warnings.filterwarnings("ignore", message=".*marimo.*")
warnings.filterwarnings("ignore", category=RuntimeWarning)

import simplecadapi as sca  # noqa: E402
from simplecadapi.inspect.brep import inspect_step_rbrepinspection  # noqa: E402
from simplecadapi.kernel.ocp_export import export_step_shapes, export_stl_shape  # noqa: E402


@dataclass(frozen=True)
class OpSpec:
    name: str
    fn: Callable[..., Any]
    arg_names: tuple[str, ...]
    takes_shape: bool
    doc: str


def stand_body(
    base_w: float,
    base_d: float,
    base_t: float,
    support_h: float,
    support_t: float,
    angle: float,
    lip_h: float,
    lip_t: float,
):
    """Extrude a side profile into one piece: base + inclined support + front lip."""
    if not (0.0 < angle < 90.0):
        raise ValueError("angle must be in (0, 90) degrees")
    if base_t <= 0 or support_t <= 0 or lip_t <= 0:
        raise ValueError("thickness values must be positive")
    if lip_t >= base_d / 2 or lip_h <= 0:
        raise ValueError("lip does not fit on the base")

    half = base_d / 2.0
    run = support_h / math.tan(math.radians(angle))
    profile = [
        (-half, 0.0),
        (half, 0.0),
        (half, base_t),
        (half + run, base_t + support_h),
        (half + run - support_t, base_t + support_h),
        (half - support_t, base_t),
        (-half + lip_t, base_t),
        (-half + lip_t, base_t + lip_h),
        (-half, base_t + lip_h),
    ]
    points = [(-base_w / 2.0, y, z) for y, z in profile]
    wire = sca.make_polyline_rwire(points, closed=True)
    face = sca.make_face_from_wire_rface(wire, normal=(1, 0, 0))
    return sca.extrude_rsolid(face, (1, 0, 0), base_w)


def cut_charging_notch(
    shape,
    notch_w: float,
    notch_h: float,
    base_d: float,
    base_t: float,
    lip_t: float,
):
    """Cut a centered clearance notch through the front lip."""
    if notch_w <= 0 or notch_h <= 0:
        return shape
    if notch_w >= base_d:
        raise ValueError("notch_w must be smaller than base_d")
    half = base_d / 2.0
    notch = sca.make_box_rsolid(
        notch_w,
        lip_t + 2.0,
        notch_h + 2.0,
        bottom_face_center=(0.0, -half - lip_t / 2.0, base_t),
    )
    return sca.cut_rsolid(shape, notch)


def export_model(shape, out_dir: str | Path = ".", meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Export STEP/STL/PNG and write independent STEP inspection metrics."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    step_path = out / "model.step"
    stl_path = out / "model.stl"
    png_path = out / "viewport.png"

    export_step_shapes([shape.wrapped], str(step_path))
    export_stl_shape(shape.wrapped, str(stl_path))
    sca.render_screenshot_rpath(shape, str(png_path), image_size=(1100, 760))

    inspection = inspect_step_rbrepinspection(str(step_path))
    metrics: dict[str, Any] = {
        "valid": bool(inspection.valid),
        "volume": float(inspection.volume),
        "surface_area": float(inspection.surface_area),
        "bbox": [float(v) for v in inspection.bounding_box],
        "counts": inspection.counts,
        "angle": (meta or {}).get("angle"),
        "notch_w": (meta or {}).get("notch_w"),
        "params": meta or {},
    }
    (out / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return metrics


OPS: dict[str, OpSpec] = {
    "stand_body": OpSpec(
        name="stand_body",
        fn=stand_body,
        arg_names=(
            "base_w",
            "base_d",
            "base_t",
            "support_h",
            "support_t",
            "angle",
            "lip_h",
            "lip_t",
        ),
        takes_shape=False,
        doc="Extruded one-piece stand body (base + inclined support + front lip).",
    ),
    "cut_charging_notch": OpSpec(
        name="cut_charging_notch",
        fn=cut_charging_notch,
        arg_names=("notch_w", "notch_h", "base_d", "base_t", "lip_t"),
        takes_shape=True,
        doc="Boolean-cut a centered charging clearance in the front lip.",
    ),
}
