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


def _largest(shape_or_pieces):
    """``cut_rsolid`` may return a Solid or a list-like Pieces; keep the main body."""
    if hasattr(shape_or_pieces, "get_volume"):
        return shape_or_pieces
    return max(shape_or_pieces, key=lambda piece: piece.get_volume())


def mouse_body(length: float, width: float, height: float):
    """A rounded mouse shell: scaled sphere, flat bottom, optional scroll slot."""
    if length <= 0 or width <= 0 or height <= 0:
        raise ValueError("mouse dimensions must be positive")
    body = sca.make_sphere_rsolid(1.0, center=(0, 0, 0))
    body = sca.scale_rsolid(body, (length / 2.0, width / 2.0, height * 0.6), center=(0, 0, 0))
    body = sca.translate_shape(body, (0, 0, height * 0.4))
    cutter = sca.make_box_rsolid(
        length * 2.0,
        width * 2.0,
        height * 2.0,
        bottom_face_center=(0, 0, -height * 2.0),
    )
    return _largest(sca.cut_rsolid(body, cutter))


def cut_scroll_slot(
    shape,
    slot_w: float,
    slot_l: float,
    slot_d: float,
    length: float,
    height: float,
):
    """Cut a small scroll-wheel slot into the top front of the mouse."""
    if slot_w <= 0 or slot_l <= 0 or slot_d <= 0:
        return shape
    slot = sca.make_box_rsolid(
        slot_w,
        slot_l,
        slot_d,
        bottom_face_center=(length * 0.22, 0, height - slot_d * 0.6),
    )
    return _largest(sca.cut_rsolid(shape, slot))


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


# ---------------------------------------------------------------------------
# Generic feature-graph operations (Phase 1)
# ---------------------------------------------------------------------------
# These are deliberately thin wrappers around SCA primitives.  A new part can
# be described by composing them in a FeatureGraph instead of adding another
# part-specific macro below.


def _vec(value) -> tuple[float, float, float]:
    if len(value) != 3:
        raise ValueError(f"expected a 3D vector, got {value!r}")
    return (float(value[0]), float(value[1]), float(value[2]))


def box(width, height, depth, bottom_face_center=(0, 0, 0)):
    """Axis-aligned box; width=x, height=y, depth=z."""
    return sca.make_box_rsolid(
        float(width), float(height), float(depth),
        bottom_face_center=_vec(bottom_face_center),
    )


def cylinder(radius, height, bottom_face_center=(0, 0, 0), axis=(0, 0, 1)):
    return sca.make_cylinder_rsolid(
        float(radius), float(height),
        bottom_face_center=_vec(bottom_face_center), axis=_vec(axis),
    )


def sphere(radius, center=(0, 0, 0)):
    return sca.make_sphere_rsolid(float(radius), center=_vec(center))


def cone(bottom_radius, height, top_radius=0.0,
         bottom_face_center=(0, 0, 0), axis=(0, 0, 1)):
    return sca.make_cone_rsolid(
        float(bottom_radius), float(height), float(top_radius),
        bottom_face_center=_vec(bottom_face_center), axis=_vec(axis),
    )


def extrude_polyline(points, distance, direction=(0, 0, 1),
                     closed=True, normal=(0, 0, 1)):
    """Make a planar face from 3D points and extrude it."""
    wire = sca.make_polyline_rwire([_vec(p) for p in points], closed=closed)
    face = sca.make_face_from_wire_rface(wire, normal=_vec(normal))
    return sca.extrude_rsolid(face, _vec(direction), float(distance))


def extrude_rectangle(width, height, distance,
                      center=(0, 0, 0), normal=(0, 0, 1),
                      direction=(0, 0, 1)):
    face = sca.make_rectangle_rface(
        float(width), float(height), center=_vec(center), normal=_vec(normal)
    )
    return sca.extrude_rsolid(face, _vec(direction), float(distance))


def revolve_polyline(points, angle=360.0, axis=(0, 0, 1),
                     origin=(0, 0, 0), closed=True, normal=(0, 0, 1)):
    wire = sca.make_polyline_rwire([_vec(p) for p in points], closed=closed)
    face = sca.make_face_from_wire_rface(wire, normal=_vec(normal))
    return sca.revolve_rsolid(
        face, axis=_vec(axis), angle=float(angle), origin=_vec(origin)
    )


def union(*shapes):
    return _largest(sca.union_rsolid(*shapes))


def cut(*shapes):
    return _largest(sca.cut_rsolid(*shapes))


def translate(shape, vector):
    return sca.translate_shape(shape, _vec(vector))


def rotate(shape, angle, axis=(0, 0, 1), origin=(0, 0, 0)):
    return sca.rotate_shape(shape, float(angle), axis=_vec(axis), origin=_vec(origin))


def scale(shape, factors, center=(0, 0, 0)):
    return sca.scale_rsolid(shape, _vec(factors), center=_vec(center))


# ``none``: creates a shape; ``target``: consumes one shape;
# ``inputs``: consumes several shapes (boolean operations).
GENERIC_INPUT_MODE: dict[str, str] = {
    "box": "none",
    "cylinder": "none",
    "sphere": "none",
    "cone": "none",
    "extrude_polyline": "none",
    "extrude_rectangle": "none",
    "revolve_polyline": "none",
    "translate": "target",
    "rotate": "target",
    "scale": "target",
    "union": "inputs",
    "cut": "inputs",
}

GENERIC_OPS: dict[str, Callable[..., Any]] = {
    "box": box,
    "cylinder": cylinder,
    "sphere": sphere,
    "cone": cone,
    "extrude_polyline": extrude_polyline,
    "extrude_rectangle": extrude_rectangle,
    "revolve_polyline": revolve_polyline,
    "translate": translate,
    "rotate": rotate,
    "scale": scale,
    "union": union,
    "cut": cut,
}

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
    "mouse_body": OpSpec(
        name="mouse_body",
        fn=mouse_body,
        arg_names=("length", "width", "height"),
        takes_shape=False,
        doc="Rounded mouse shell: scaled sphere with a flat bottom.",
    ),
    "cut_scroll_slot": OpSpec(
        name="cut_scroll_slot",
        fn=cut_scroll_slot,
        arg_names=("slot_w", "slot_l", "slot_d", "length", "height"),
        takes_shape=True,
        doc="Boolean-cut a scroll-wheel slot into the top of the mouse.",
    ),
}
