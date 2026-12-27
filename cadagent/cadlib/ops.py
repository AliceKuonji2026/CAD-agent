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
from simplecadapi import ql  # noqa: E402
from simplecadapi.inspect.brep import (  # noqa: E402
    inspect_shape_rbrepinspection,
    inspect_step_rbrepinspection,
    render_step_components_colored_rpath,
    render_step_views_rpath,
)
from simplecadapi.kernel.ocp_export import export_step_shapes, export_stl_shape  # noqa: E402
from simplecadapi.std.gear import make_spur_gear_rsolid  # noqa: E402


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


def _export_stl_fine(shape_wrapped: Any, filename: str) -> None:
    """Tessellate with fine adaptive deflection & angular tolerance for smooth curved previews."""
    try:
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.StlAPI import StlAPI_Writer

        lin_defl = 0.05
        try:
            box = Bnd_Box()
            BRepBndLib.Add_s(shape_wrapped, box)
            xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
            diag = math.sqrt((xmax - xmin) ** 2 + (ymax - ymin) ** 2 + (zmax - zmin) ** 2)
            lin_defl = max(0.025, min(0.08, diag * 0.0004))
        except Exception:
            pass
        BRepMesh_IncrementalMesh(shape_wrapped, lin_defl, False, 0.22, True).Perform()
        writer = StlAPI_Writer()
        if writer.Write(shape_wrapped, str(Path(filename))) is False:
            raise ValueError("STL write failed")
    except Exception:
        export_stl_shape(shape_wrapped, str(filename))


def _export_stl_solids(solids: list[Any], stl_path: Path) -> None:
    if len(solids) == 1:
        _export_stl_fine(solids[0].wrapped, str(stl_path))
        return
    asm = sca.make_assembly_rassembly("model_asm", "multi_part")
    placement = sca.identity_placement_rplacement()
    for idx, solid in enumerate(solids):
        part = sca.make_part_rpart(f"part_{idx}", solid, name=f"part_{idx}")
        asm = sca.add_component_rassembly(asm, part, f"part_{idx}", placement)
    comp = sca.make_compound_from_assembly_rcompound(asm)
    _export_stl_fine(comp.wrapped, str(stl_path))


def _part_color(part: Any) -> list[float] | None:
    try:
        for body in getattr(part, "bodies", None) or [part.body]:
            col = getattr(body, "color", None)
            if col is not None:
                return [float(col[0]), float(col[1]), float(col[2])]
        mat = getattr(part, "material", None)
        if mat is not None and getattr(mat, "color", None) is not None:
            col = mat.color
            return [float(col[0]), float(col[1]), float(col[2])]
    except Exception:
        pass
    return None


def _compose_placements(parent_pl: Any, child_pl: Any) -> Any:
    """Compose two SimpleCADAPI Placement frames."""
    px, py, pz = parent_pl.origin
    xx, xy, xz = parent_pl.x_axis
    yx, yy, yz = parent_pl.y_axis
    zx, zy, zz = parent_pl.z_axis

    def xform_pt(v):
        return (
            px + xx * v[0] + yx * v[1] + zx * v[2],
            py + xy * v[0] + yy * v[1] + zy * v[2],
            pz + xz * v[0] + yz * v[1] + zz * v[2],
        )

    def xform_dir(v):
        return (
            xx * v[0] + yx * v[1] + zx * v[2],
            xy * v[0] + yy * v[1] + zy * v[2],
            xz * v[0] + yz * v[1] + zz * v[2],
        )

    return sca.make_placement_rplacement(
        xform_pt(child_pl.origin),
        x_axis=xform_dir(child_pl.x_axis),
        y_axis=xform_dir(child_pl.y_axis),
    )


def _extract_assembly_items(asm: Any, prefix: str = "", parent_pl: Any = None) -> list[dict[str, Any]]:
    """Flatten an Assembly into world-placed component entries."""
    items: list[dict[str, Any]] = []
    if parent_pl is None:
        parent_pl = sca.identity_placement_rplacement()
    for comp in getattr(asm, "components", []):
        cid = f"{prefix}{comp.component_id}"
        pl = _compose_placements(parent_pl, comp.placement)
        item = comp.item
        if isinstance(item, sca.Assembly):
            items.extend(_extract_assembly_items(item, prefix=f"{cid}.", parent_pl=pl))
        elif isinstance(item, sca.Part):
            tmp = sca.make_assembly_rassembly("extract_tmp", "extract_tmp")
            tmp = sca.add_component_rassembly(tmp, item, "c", pl)
            sub_comp = sca.make_compound_from_assembly_rcompound(tmp)
            sub_solids = list(ql.solids().resolve(sub_comp))
            display_name = comp.name or getattr(item, "name", None) or cid
            try:
                body_name = getattr(item.body, "name", None)
                if body_name:
                    display_name = body_name
            except Exception:
                pass
            color = _part_color(item)
            for idx, sol in enumerate(sub_solids):
                items.append(
                    {
                        "id": cid if idx == 0 else f"{cid}_{idx + 1}",
                        "name": display_name if idx == 0 else f"{display_name}_{idx + 1}",
                        "solid": sol,
                        "color": color,
                    }
                )
    return items


def _normalize_export_target(
    shape: Any,
    parts: list[tuple[str, Any]] | None = None,
) -> tuple[list[Any], list[dict[str, Any]], bool | None, list[dict[str, Any]]]:
    """Normalize Solid / Part / Assembly / Compound / dict / list into exportable solids & metadata."""
    constraint_solved: bool | None = None
    constraint_residuals: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []

    if isinstance(shape, sca.Assembly):
        try:
            rep = sca.inspect_assembly_constraints_rconstraintreport(shape)
            for res in getattr(rep, "residuals", []):
                constraint_residuals.append(res.to_dict() if hasattr(res, "to_dict") else {"info": str(res)})
            if rep.solved:
                constraint_solved = True
            elif constraint_residuals:
                # Stdlib assemblies like make_ball_bearing_rassembly place rolling
                # elements directly without per-ball constraints; accept when every
                # declared constraint is within tolerance.
                constraint_solved = all(r.get("within_tolerance", False) for r in constraint_residuals)
            else:
                constraint_solved = False
        except Exception:
            pass
        entries = _extract_assembly_items(shape)
    elif isinstance(shape, sca.Part):
        body = shape.body
        sol = getattr(body, "solid", body)
        entries = [
            {
                "id": str(shape.part_id or "part"),
                "name": getattr(body, "name", None) or shape.name or str(shape.part_id or "part"),
                "solid": sol,
                "color": _part_color(shape),
            }
        ]
    elif isinstance(shape, sca.Compound):
        for i, sol in enumerate(ql.solids().resolve(shape)):
            entries.append({"id": f"part_{i + 1}", "name": f"part_{i + 1}", "solid": sol, "color": None})
    elif isinstance(shape, dict):
        for k, val in shape.items():
            pid = str(k)
            if isinstance(val, sca.Part):
                entries.append(
                    {
                        "id": pid,
                        "name": val.name or pid,
                        "solid": getattr(val.body, "solid", val.body),
                        "color": _part_color(val),
                    }
                )
            else:
                for j, sub in enumerate(_flatten_shapes([val])):
                    label = pid if j == 0 else f"{pid}_{j + 1}"
                    entries.append({"id": label, "name": label, "solid": sub, "color": None})
    else:
        solids = _flatten_shapes([shape]) if isinstance(shape, (list, tuple)) else [shape]
        if parts:
            for pid, pshape in parts:
                if isinstance(pshape, sca.Part):
                    entries.append(
                        {
                            "id": str(pid),
                            "name": pshape.name or str(pid),
                            "solid": getattr(pshape.body, "solid", pshape.body),
                            "color": _part_color(pshape),
                        }
                    )
                else:
                    for j, sub in enumerate(_flatten_shapes([pshape])):
                        label = pid if j == 0 else f"{pid}_{j + 1}"
                        entries.append({"id": label, "name": label, "solid": sub, "color": None})
        else:
            for i, sol in enumerate(solids):
                entries.append({"id": f"part_{i + 1}", "name": f"part_{i + 1}", "solid": sol, "color": None})

    solids_out = [e["solid"] for e in entries]
    if not solids_out:
        raise ValueError("export_model received an empty shape/assembly")
    return solids_out, entries, constraint_solved, constraint_residuals


def _bbox_gap(box_a: Sequence[float] | list[float], box_b: Sequence[float] | list[float]) -> float:
    dx = max(0.0, float(box_a[0]) - float(box_b[3]), float(box_b[0]) - float(box_a[3]))
    dy = max(0.0, float(box_a[1]) - float(box_b[4]), float(box_b[1]) - float(box_a[4]))
    dz = max(0.0, float(box_a[2]) - float(box_b[5]), float(box_b[2]) - float(box_a[5]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _assembly_spatial_diagnostics(parts_info: list[dict[str, Any]]) -> dict[str, Any]:
    if len(parts_info) < 2:
        return {"floating_parts": [], "disconnected_count": len(parts_info), "max_min_gap_mm": 0.0}
    boxes = [p["bbox"] for p in parts_info if isinstance(p.get("bbox"), list) and len(p["bbox"]) == 6]
    if len(boxes) < 2:
        return {"floating_parts": [], "disconnected_count": len(parts_info), "max_min_gap_mm": 0.0}

    all_mins = [min(b[i] for b in boxes) for i in range(3)]
    all_maxs = [max(b[i + 3] for b in boxes) for i in range(3)]
    diag = math.sqrt(sum((all_maxs[i] - all_mins[i]) ** 2 for i in range(3)))
    float_tol = max(8.0, 0.12 * diag)

    min_gaps: list[float] = []
    floating: list[dict[str, Any]] = []
    n = len(parts_info)
    adj: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        bi = parts_info[i].get("bbox")
        if not bi:
            continue
        nearest = float("inf")
        for j in range(n):
            if i == j:
                continue
            bj = parts_info[j].get("bbox")
            if not bj:
                continue
            g = _bbox_gap(bi, bj)
            nearest = min(nearest, g)
            if g <= 2.5:
                adj[i].append(j)
        if nearest < float("inf"):
            min_gaps.append(nearest)
            if nearest > float_tol:
                floating.append(
                    {
                        "id": parts_info[i]["id"],
                        "name": parts_info[i].get("name", parts_info[i]["id"]),
                        "min_gap_mm": round(nearest, 2),
                    }
                )

    seen = [False] * n
    comps = 0
    for i in range(n):
        if seen[i]:
            continue
        comps += 1
        stack = [i]
        seen[i] = True
        while stack:
            cur = stack.pop()
            for nxt in adj[cur]:
                if not seen[nxt]:
                    seen[nxt] = True
                    stack.append(nxt)

    return {
        "floating_parts": floating,
        "disconnected_count": comps,
        "max_min_gap_mm": round(max(min_gaps), 2) if min_gaps else 0.0,
        "float_threshold_mm": round(float_tol, 2),
    }


def _export_step_native(
    shape: Any,
    solids: list[Any],
    entries: list[dict[str, Any]],
    step_path: Path,
) -> str:
    """Export STEP via SimpleCADAPI native AP242DIS XCAF exporter when structured/colored."""
    use_xcaf = isinstance(shape, (sca.Part, sca.Assembly)) or len(entries) > 1 or any(
        e.get("color") is not None for e in entries
    )
    if use_xcaf:
        try:
            import simplecadapi._cpp as native

            if isinstance(shape, sca.Part) and len(entries) == 1:
                pid = str(shape.part_id or entries[0]["id"] or "part")
                pname = str(entries[0].get("name") or shape.name or pid)
                part_def: dict[str, Any] = {
                    "id": pid,
                    "kind": "single_solid",
                    "name": pname,
                    "shape": shape.body,
                    "metadata": {},
                }
                if entries[0].get("color") is not None:
                    part_def["color"] = tuple(float(c) for c in entries[0]["color"])
                native.export_step_assembly([part_def], pid, step_path)
            else:
                defs: list[dict[str, Any]] = []
                comps: list[dict[str, Any]] = []
                used_ids: set[str] = set()
                for idx, entry in enumerate(entries):
                    raw_id = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in str(entry["id"]))
                    pid = raw_id or f"part_{idx + 1}"
                    if pid in used_ids:
                        pid = f"{pid}_{idx + 1}"
                    used_ids.add(pid)
                    pname = str(entry.get("name") or pid)
                    tmp_part = sca.make_part_rpart(part_id=pid, body=entry["solid"], name=pname)
                    pdef: dict[str, Any] = {
                        "id": pid,
                        "kind": "single_solid",
                        "name": pname,
                        "shape": tmp_part.body,
                        "metadata": {},
                    }
                    if entry.get("color") is not None:
                        pdef["color"] = tuple(float(c) for c in entry["color"])
                    defs.append(pdef)
                    comps.append(
                        {
                            "id": pid,
                            "name": pname,
                            "definition_id": pid,
                            "placement": {
                                "origin": (0.0, 0.0, 0.0),
                                "x_axis": (1.0, 0.0, 0.0),
                                "y_axis": (0.0, 1.0, 0.0),
                                "z_axis": (0.0, 0.0, 1.0),
                            },
                            "metadata": {},
                        }
                    )
                root_id = str(getattr(shape, "assembly_id", None) or "assembly_root")
                if root_id in used_ids:
                    root_id = f"{root_id}_root"
                root_name = str(getattr(shape, "name", None) or root_id)
                defs.append(
                    {
                        "id": root_id,
                        "kind": "assembly",
                        "name": root_name,
                        "metadata": {},
                        "components": comps,
                    }
                )
                native.export_step_assembly(defs, root_id, step_path)
            if step_path.is_file() and step_path.stat().st_size > 0:
                return "AP242DIS"
        except Exception:
            pass
    export_step_shapes([s.wrapped for s in solids], str(step_path))
    return "STEP"


def _extract_brep_features(inspection: Any) -> dict[str, Any]:
    """Summarize canonical cylinder/hole geometry and B-Rep counts from STEP inspection."""
    bbox = [float(v) for v in (getattr(inspection, "bounding_box", None) or [])]
    raw_faces = list(getattr(inspection, "faces", None) or [])
    grouped: dict[tuple[Any, ...], dict[str, Any]] = {}

    for face in raw_faces:
        if not isinstance(face, dict):
            continue
        surf = face.get("surface") or {}
        if surf.get("type") != "Cylinder":
            continue
        radius = float(surf.get("radius") or 0.0)
        axis_raw = [float(v) for v in (surf.get("axis") or [0.0, 0.0, 1.0])]
        loc = [float(v) for v in (surf.get("location") or [0.0, 0.0, 0.0])]
        uv = [float(v) for v in (face.get("uv_bounds") or [0.0, 0.0, 0.0, 0.0])]
        if radius <= 0.0 or len(axis_raw) != 3 or len(loc) != 3 or len(uv) != 4:
            continue
        norm = math.sqrt(sum(v * v for v in axis_raw))
        if norm <= 1e-9:
            continue
        ax = [v / norm for v in axis_raw]
        canon = list(ax)
        for comp in canon:
            if abs(comp) > 1e-6:
                if comp < 0:
                    canon = [-c for c in canon]
                break
        dot_ax_canon = sum(ax[i] * canon[i] for i in range(3))
        dot_loc_canon = sum(loc[i] * canon[i] for i in range(3))
        perp = [loc[i] - dot_loc_canon * canon[i] for i in range(3)]
        t_a = dot_loc_canon + uv[2] * dot_ax_canon
        t_b = dot_loc_canon + uv[3] * dot_ax_canon
        u_span = abs(uv[1] - uv[0])
        key = (
            round(radius, 2),
            round(canon[0], 3),
            round(canon[1], 3),
            round(canon[2], 3),
            round(perp[0], 2),
            round(perp[1], 2),
            round(perp[2], 2),
        )
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "radius": radius,
                "axis": canon,
                "perp": perp,
                "u_span": 0.0,
                "t_min": float("inf"),
                "t_max": float("-inf"),
            }
            grouped[key] = bucket
        bucket["u_span"] += u_span
        bucket["t_min"] = min(bucket["t_min"], t_a, t_b)
        bucket["t_max"] = max(bucket["t_max"], t_a, t_b)

    cylinders: list[dict[str, Any]] = []
    if len(bbox) == 6:
        bx0, by0, bz0, bx1, by1, bz1 = bbox
        corners = [
            (x, y, z)
            for x in (bx0, bx1)
            for y in (by0, by1)
            for z in (bz0, bz1)
        ]
        bcenter = ((bx0 + bx1) / 2.0, (by0 + by1) / 2.0, (bz0 + bz1) / 2.0)
    else:
        corners = []
        bcenter = (0.0, 0.0, 0.0)

    for bucket in grouped.values():
        if bucket["u_span"] < 3.0 or not math.isfinite(bucket["t_min"]):
            continue
        ax = bucket["axis"]
        perp = bucket["perp"]
        t0, t1 = float(bucket["t_min"]), float(bucket["t_max"])
        mid_t = 0.5 * (t0 + t1)
        center = [round(perp[i] + mid_t * ax[i], 3) for i in range(3)]
        diam = round(2.0 * float(bucket["radius"]), 3)
        through_bbox = False
        is_outer = False
        if corners:
            projs = [sum(c[i] * ax[i] for i in range(3)) for c in corners]
            pmin, pmax = min(projs), max(projs)
            through_bbox = abs(t0 - pmin) <= 0.35 and abs(t1 - pmax) <= 0.35
            dc = [center[i] - bcenter[i] for i in range(3)]
            dc_par = sum(dc[i] * ax[i] for i in range(3))
            perp_offset = math.sqrt(max(0.0, sum((dc[i] - dc_par * ax[i]) ** 2 for i in range(3))))
            if abs(ax[2]) > 0.98:
                span_u, span_v = bbox[3] - bbox[0], bbox[4] - bbox[1]
            elif abs(ax[1]) > 0.98:
                span_u, span_v = bbox[3] - bbox[0], bbox[5] - bbox[2]
            else:
                span_u, span_v = bbox[4] - bbox[1], bbox[5] - bbox[2]
            is_outer = perp_offset <= 0.8 and abs(diam - span_u) <= 0.8 and abs(diam - span_v) <= 0.8

        cylinders.append(
            {
                "diameter": diam,
                "radius": round(float(bucket["radius"]), 3),
                "axial_span": round(abs(t1 - t0), 3),
                "axis": [round(v, 3) for v in ax],
                "center": center,
                "t_range": [round(t0, 3), round(t1, 3)],
                "through_bbox": through_bbox,
                "is_outer_cylinder": is_outer,
            }
        )

    hole_cyls = [c for c in cylinders if not c["is_outer_cylinder"]]
    through_holes = [c for c in hole_cyls if c["through_bbox"]]
    blind_holes = [c for c in hole_cyls if not c["through_bbox"]]
    diams = [c["diameter"] for c in cylinders]
    return {
        "surface_type_counts": dict(getattr(inspection, "surface_type_counts", {}) or {}),
        "center_of_mass": [round(float(v), 3) for v in (getattr(inspection, "center_of_mass", None) or [])],
        "cylinders": cylinders,
        "cylinder_count": len(cylinders),
        "through_hole_count": len(through_holes),
        "blind_hole_count": len(blind_holes),
        "min_cylinder_diameter": min(diams) if diams else 0.0,
        "max_cylinder_diameter": max(diams) if diams else 0.0,
    }


def _extract_brep_features_multi(
    solids: list[Any],
    overall_inspection: Any,
) -> dict[str, Any]:
    """Aggregate canonical B-Rep cylinder/hole features per solid so assemblies keep local bboxes."""
    if len(solids) <= 1:
        return _extract_brep_features(overall_inspection)
    all_cyls: list[dict[str, Any]] = []
    for sol in solids:
        try:
            s_insp = inspect_shape_rbrepinspection(sol.wrapped)
            sub = _extract_brep_features(s_insp)
            all_cyls.extend(sub.get("cylinders") or [])
        except Exception:
            continue
    hole_cyls = [c for c in all_cyls if not c.get("is_outer_cylinder")]
    through_holes = [c for c in hole_cyls if c.get("through_bbox")]
    blind_holes = [c for c in hole_cyls if not c.get("through_bbox")]
    diams = [float(c["diameter"]) for c in all_cyls if c.get("diameter") is not None]
    return {
        "surface_type_counts": dict(getattr(overall_inspection, "surface_type_counts", {}) or {}),
        "center_of_mass": [
            round(float(v), 3)
            for v in (getattr(overall_inspection, "center_of_mass", None) or [])
        ],
        "cylinders": all_cyls,
        "cylinder_count": len(all_cyls),
        "through_hole_count": len(through_holes),
        "blind_hole_count": len(blind_holes),
        "min_cylinder_diameter": min(diams) if diams else 0.0,
        "max_cylinder_diameter": max(diams) if diams else 0.0,
    }


def export_model(
    shape,
    out_dir: str | Path = ".",
    meta: dict[str, Any] | None = None,
    parts: list[tuple[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export STEP/STL/PNG (Solid, Part, Assembly, Compound, or multi-part list/dict) and STEP metrics."""
    solids, entries, constraint_solved, constraint_residuals = _normalize_export_target(shape, parts)

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    step_path = out / "model.step"
    stl_path = out / "model.stl"
    png_path = out / "viewport.png"
    views_4panel_path = out / "views_4panel.png"

    step_schema = _export_step_native(shape, solids, entries, step_path)
    _export_stl_solids(solids, stl_path)
    sca.render_screenshot_rpath(
        solids[0] if len(solids) == 1 else solids,
        str(png_path),
        image_size=(1100, 760),
    )

    parts_info: list[dict[str, Any]] = []
    if len(entries) > 1 or any(e.get("color") is not None for e in entries):
        parts_dir = out / "parts"
        parts_dir.mkdir(parents=True, exist_ok=True)
        for entry in entries:
            safe_id = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in entry["id"])
            sub_stl = parts_dir / f"{safe_id}.stl"
            _export_stl_fine(entry["solid"].wrapped, str(sub_stl))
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
        if step_schema == "AP242DIS":
            render_step_views_rpath(str(step_path), str(views_4panel_path), dpi=140)
        else:
            color_map = {
                str(idx + 1): tuple(float(c) for c in entry["color"])
                for idx, entry in enumerate(entries)
                if entry.get("color") is not None
            }
            if len(entries) > 1 and color_map:
                render_step_components_colored_rpath(
                    str(step_path),
                    color_map,
                    str(views_4panel_path),
                    show_legend=True,
                    dpi=140,
                )
            else:
                render_step_views_rpath(str(step_path), str(views_4panel_path), dpi=140)
    except Exception:
        pass

    inspection = inspect_step_rbrepinspection(str(step_path))
    assembly_diag = _assembly_spatial_diagnostics(parts_info)
    brep_features = _extract_brep_features_multi(solids, inspection)
    p = meta or {}
    metrics: dict[str, Any] = {
        "valid": bool(inspection.valid),
        "step_schema": step_schema,
        "volume": float(inspection.volume),
        "surface_area": float(inspection.surface_area),
        "bbox": [float(v) for v in inspection.bounding_box],
        "counts": inspection.counts,
        "parts": parts_info,
        "assembly_diagnostics": assembly_diag,
        "brep_features": brep_features,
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


# ---------------------------------------------------------------------------
# Generic feature-graph operations
# ---------------------------------------------------------------------------
# Thin, composable wrappers around SimpleCADAPI primitives, selectors,
# patterns, and finishing ops (fillet / chamfer / shell / loft / sweep).


def _vec(value) -> tuple[float, float, float]:
    if len(value) != 3:
        raise ValueError(f"expected a 3D vector, got {value!r}")
    return (float(value[0]), float(value[1]), float(value[2]))


def _flatten_shapes(shapes) -> list[Any]:
    out: list[Any] = []
    for item in shapes:
        if isinstance(item, (list, tuple)):
            out.extend(_flatten_shapes(item))
        elif item is not None:
            out.append(item)
    return out


def _apply_to_shape(fn: Callable[[Any], Any], shape: Any) -> Any:
    if isinstance(shape, (list, tuple)):
        return [_apply_to_shape(fn, item) for item in shape]
    return fn(shape)


def _is_seam_edge(edge) -> bool:
    faces = edge.get_incident_faces()
    if len(faces) <= 1:
        return True
    return len(faces) == 2 and faces[0].same_topology(faces[1])


def _edge_dz_ratio(edge) -> float:
    length = float(edge.get_length())
    if length <= 1e-9:
        return 0.0
    sz = edge.get_start_vertex().get_coordinates()[2]
    ez = edge.get_end_vertex().get_coordinates()[2]
    return abs(ez - sz) / length


def _select_edges(solid, selector: Any = "all") -> list[Any]:
    edges = [edge for edge in ql.edges().resolve(solid) if not _is_seam_edge(edge)]
    if not edges:
        raise ValueError("solid has no selectable edges")
    if selector is None or selector == "all":
        return edges
    if isinstance(selector, dict):
        filtered = edges
        if "z_min" in selector:
            z_min = float(selector["z_min"])
            filtered = [e for e in filtered if e.get_center().z >= z_min - 1e-3]
        if "z_max" in selector:
            z_max = float(selector["z_max"])
            filtered = [e for e in filtered if e.get_center().z <= z_max + 1e-3]
        if "min_length" in selector:
            min_len = float(selector["min_length"])
            filtered = [e for e in filtered if e.get_length() >= min_len]
        if "orientation" in selector:
            return _filter_edges_by_name(filtered, str(selector["orientation"]))
        if not filtered:
            raise ValueError(f"edge selector {selector!r} matched no edges")
        return filtered
    return _filter_edges_by_name(edges, str(selector))


def _filter_edges_by_name(edges: list[Any], name: str) -> list[Any]:
    key = name.strip().lower()
    if key in {"", "all"}:
        return edges
    z_vals = [e.get_center().z for e in edges]
    z_min, z_max = min(z_vals), max(z_vals)
    if key == "top":
        picked = [e for e in edges if abs(e.get_center().z - z_max) <= 0.15 and _edge_dz_ratio(e) <= 0.2]
        picked = picked or [e for e in edges if abs(e.get_center().z - z_max) <= 0.15]
    elif key == "bottom":
        picked = [e for e in edges if abs(e.get_center().z - z_min) <= 0.15 and _edge_dz_ratio(e) <= 0.2]
        picked = picked or [e for e in edges if abs(e.get_center().z - z_min) <= 0.15]
    elif key in {"caps", "top_and_bottom"}:
        picked = [
            e
            for e in edges
            if (abs(e.get_center().z - z_max) <= 0.15 or abs(e.get_center().z - z_min) <= 0.15)
            and _edge_dz_ratio(e) <= 0.2
        ]
    elif key == "vertical":
        picked = [e for e in edges if _edge_dz_ratio(e) >= 0.85]
    elif key == "horizontal":
        picked = [e for e in edges if _edge_dz_ratio(e) <= 0.15]
    else:
        raise ValueError(f"unknown edge selector: {name!r}")
    if not picked:
        raise ValueError(f"edge selector {name!r} matched no edges")
    return picked


def _select_faces(solid, selector: Any = "top") -> list[Any]:
    faces = list(ql.faces().resolve(solid))
    if not faces:
        raise ValueError("solid has no faces")
    items = selector if isinstance(selector, (list, tuple)) and not (
        len(selector) == 3 and all(isinstance(v, (int, float)) for v in selector)
    ) else [selector]

    picked: list[Any] = []
    seen: set[int] = set()
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) == 3:
            nx, ny, nz = _vec(item)
            face = max(faces, key=lambda f: f.get_center().x * nx + f.get_center().y * ny + f.get_center().z * nz)
        else:
            key = str(item or "top").strip().lower()
            axis_fn = {
                "top": lambda f: f.get_center().z,
                "bottom": lambda f: -f.get_center().z,
                "back": lambda f: f.get_center().y,
                "front": lambda f: -f.get_center().y,
                "right": lambda f: f.get_center().x,
                "left": lambda f: -f.get_center().x,
            }.get(key)
            if axis_fn is None:
                raise ValueError(f"unknown face selector: {item!r}")
            face = max(faces, key=axis_fn)
        if id(face.wrapped) not in seen and not any(face.same_topology(p) for p in picked):
            seen.add(id(face.wrapped))
            picked.append(face)
    return picked


def _infer_normal(points: list[tuple[float, float, float]], fallback=(0.0, 0.0, 1.0)) -> tuple[float, float, float]:
    if len(points) >= 3:
        p0, p1, p2 = points[0], points[1], points[2]
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
        norm = math.sqrt(nx * nx + ny * ny + nz * nz)
        if norm > 1e-8:
            return (nx / norm, ny / norm, nz / norm)
    return fallback


def _build_wire(spec: Any, *, default_closed: bool = True, default_normal=(0, 0, 1)):
    if isinstance(spec, dict):
        kind = str(spec.get("type", "polyline")).strip().lower()
        if kind == "circle":
            return sca.make_circle_rwire(
                _vec(spec.get("center", (0, 0, 0))),
                float(spec["radius"]),
                normal=_vec(spec.get("normal", default_normal)),
            )
        if kind == "rectangle":
            return sca.make_rectangle_rwire(
                float(spec["width"]),
                float(spec["height"]),
                center=_vec(spec.get("center", (0, 0, 0))),
                normal=_vec(spec.get("normal", default_normal)),
            )
        if kind == "spline":
            pts = [_vec(p) for p in spec["points"]]
            return sca.make_interpolated_spline_rwire(
                points=pts,
                periodic=bool(spec.get("periodic", False)),
            )
        if kind == "polyline":
            pts = [_vec(p) for p in spec["points"]]
            return sca.make_polyline_rwire(pts, closed=bool(spec.get("closed", default_closed)))
        raise ValueError(f"unsupported profile/path type: {kind!r}")
    if isinstance(spec, (list, tuple)):
        pts = [_vec(p) for p in spec]
        return sca.make_polyline_rwire(pts, closed=default_closed)
    raise ValueError(f"expected profile dict or point list, got {spec!r}")


def _build_face(spec: Any, *, default_normal=(0, 0, 1)):
    wire = _build_wire(spec, default_closed=True, default_normal=default_normal)
    normal = default_normal
    if isinstance(spec, dict) and "normal" in spec:
        normal = spec["normal"]
    elif isinstance(spec, dict) and "points" in spec:
        normal = _infer_normal([_vec(p) for p in spec["points"]], fallback=_vec(default_normal))
    elif isinstance(spec, (list, tuple)):
        normal = _infer_normal([_vec(p) for p in spec], fallback=_vec(default_normal))
    return sca.make_face_from_wire_rface(wire, normal=_vec(normal))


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


def spur_gear(
    teeth,
    module=2.0,
    height=10.0,
    pressure_angle=20.0,
    bore_r=0.0,
    hub_r=0.0,
    hub_h=0.0,
):
    """Involute spur gear centered at origin on XY plane, optionally with hub and bore."""
    n = int(round(float(teeth)))
    m = float(module)
    h = float(height)
    gear = make_spur_gear_rsolid(
        n, m, pressure_angle=float(pressure_angle), gear_height=h
    )
    hr = float(hub_r)
    hh = float(hub_h)
    if hr > 0 and hh > 0:
        hub = sca.make_cylinder_rsolid(hr, h + hh, bottom_face_center=(0, 0, 0))
        gear = union(gear, hub)
    br = float(bore_r)
    if br > 0:
        bore = sca.make_cylinder_rsolid(
            br, h + max(hh, 0.0) + 2.0, bottom_face_center=(0, 0, -1.0)
        )
        gear = cut(gear, bore)
    return gear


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


def extrude_sketch(outer, distance, holes=(), direction=(0, 0, 1), normal=(0, 0, 1)):
    """Extrude a planar face defined by an outer profile and optional inner hole profiles."""
    outer_wire = _build_wire(outer, default_closed=True, default_normal=normal)
    inner_wires = [_build_wire(h, default_closed=True, default_normal=normal) for h in holes]
    face = sca.make_face_from_wires_rface(outer_wire, inner_wires, normal=_vec(normal))
    return sca.extrude_rsolid(face, _vec(direction), float(distance))


def revolve_polyline(points, angle=360.0, axis=(0, 0, 1),
                     origin=(0, 0, 0), closed=True, normal=(0, 0, 1)):
    wire = sca.make_polyline_rwire([_vec(p) for p in points], closed=closed)
    face = sca.make_face_from_wire_rface(wire, normal=_vec(normal))
    return sca.revolve_rsolid(
        face, axis=_vec(axis), angle=float(angle), origin=_vec(origin)
    )


def loft(profiles, ruled=False):
    """Loft a solid smoothly through 2+ circle/rectangle/polyline cross-sections."""
    wires = [_build_wire(p, default_closed=True) for p in profiles]
    if len(wires) < 2:
        raise ValueError("loft requires at least 2 profiles")
    return sca.loft_rsolid(wires, ruled=bool(ruled))


def sweep(profile, path, is_frenet=False):
    """Sweep a 2D profile along a 3D spline or polyline path."""
    face = _build_face(profile)
    if isinstance(path, (list, tuple)):
        path_wire = _build_wire({"type": "spline", "points": path})
    else:
        path_wire = _build_wire(path, default_closed=False)
    return sca.sweep_rsolid(face, path_wire, is_frenet=bool(is_frenet))


def union(*shapes):
    flat = _flatten_shapes(shapes)
    if not flat:
        raise ValueError("union requires at least one shape")
    if len(flat) == 1:
        return flat[0]
    return _largest(sca.union_rsolid(*flat))


def cut(*shapes):
    flat = _flatten_shapes(shapes)
    if len(flat) < 2:
        raise ValueError("cut requires a base shape and at least one tool shape")
    return _largest(sca.cut_rsolid(*flat))


def intersect(*shapes):
    flat = _flatten_shapes(shapes)
    if len(flat) < 2:
        raise ValueError("intersect requires at least two shapes")
    return _largest(sca.intersect_rsolid(*flat))


def compound(*shapes):
    """Combine multiple disconnected or independent solids without boolean union."""
    flat = _flatten_shapes(shapes)
    if not flat:
        raise ValueError("compound requires at least one shape")
    return flat[0] if len(flat) == 1 else flat


def translate(shape, vector):
    v = _vec(vector)
    return _apply_to_shape(lambda s: sca.translate_shape(s, v), shape)


def rotate(shape, angle, axis=(0, 0, 1), origin=(0, 0, 0)):
    ang = float(angle)
    ax = _vec(axis)
    orig = _vec(origin)
    return _apply_to_shape(lambda s: sca.rotate_shape(s, ang, axis=ax, origin=orig), shape)


def scale(shape, factors, center=(0, 0, 0)):
    fac = _vec(factors)
    ctr = _vec(center)
    return _apply_to_shape(lambda s: sca.scale_rsolid(s, fac, center=ctr), shape)


def mirror(shape, plane_origin=(0, 0, 0), plane_normal=(1, 0, 0)):
    orig = _vec(plane_origin)
    norm = _vec(plane_normal)
    return _apply_to_shape(lambda s: sca.mirror_shape(s, orig, norm), shape)


def radial_pattern(shape, count, center=(0, 0, 0), axis=(0, 0, 1), angle=360.0, combine=False):
    n = int(round(float(count)))
    if n < 1:
        raise ValueError(f"radial_pattern count must be >= 1, got {count}")
    ctr = _vec(center)
    ax = _vec(axis)
    ang = float(angle)
    items: list[Any] = []
    for base in _flatten_shapes([shape]):
        items.extend(sca.radial_pattern_rsolidlist(base, ctr, ax, n, ang))
    return union(*items) if combine else items


def linear_pattern(shape, direction, count, spacing, combine=False):
    n = int(round(float(count)))
    if n < 1:
        raise ValueError(f"linear_pattern count must be >= 1, got {count}")
    vec = _vec(direction)
    dist = float(spacing)
    items: list[Any] = []
    for base in _flatten_shapes([shape]):
        items.extend(sca.linear_pattern_rsolidlist(base, vec, n, dist))
    return union(*items) if combine else items


def fillet(shape, radius, edges="all"):
    r = float(radius)
    if r <= 0:
        return shape
    return _apply_to_shape(lambda s: sca.fillet_rsolid(s, _select_edges(s, edges), r), shape)


def chamfer(shape, distance, edges="all"):
    d = float(distance)
    if d <= 0:
        return shape
    return _apply_to_shape(lambda s: sca.chamfer_rsolid(s, _select_edges(s, edges), d), shape)


def shell(shape, thickness, open_faces="top"):
    t = float(thickness)
    if t <= 0:
        raise ValueError(f"shell thickness must be > 0, got {thickness}")
    return _apply_to_shape(lambda s: sca.shell_rsolid(s, _select_faces(s, open_faces), t), shape)


# ``none``: creates a shape; ``target``: consumes one shape;
# ``inputs``: consumes several shapes (boolean operations).
GENERIC_INPUT_MODE: dict[str, str] = {
    "box": "none",
    "cylinder": "none",
    "sphere": "none",
    "cone": "none",
    "spur_gear": "none",
    "extrude_polyline": "none",
    "extrude_rectangle": "none",
    "extrude_sketch": "none",
    "revolve_polyline": "none",
    "loft": "none",
    "sweep": "none",
    "translate": "target",
    "rotate": "target",
    "scale": "target",
    "mirror": "target",
    "radial_pattern": "target",
    "linear_pattern": "target",
    "fillet": "target",
    "chamfer": "target",
    "shell": "target",
    "union": "inputs",
    "cut": "inputs",
    "intersect": "inputs",
    "compound": "inputs",
}

GENERIC_OPS: dict[str, Callable[..., Any]] = {
    "box": box,
    "cylinder": cylinder,
    "sphere": sphere,
    "cone": cone,
    "spur_gear": spur_gear,
    "extrude_polyline": extrude_polyline,
    "extrude_rectangle": extrude_rectangle,
    "extrude_sketch": extrude_sketch,
    "revolve_polyline": revolve_polyline,
    "loft": loft,
    "sweep": sweep,
    "translate": translate,
    "rotate": rotate,
    "scale": scale,
    "mirror": mirror,
    "radial_pattern": radial_pattern,
    "linear_pattern": linear_pattern,
    "fillet": fillet,
    "chamfer": chamfer,
    "shell": shell,
    "union": union,
    "cut": cut,
    "intersect": intersect,
    "compound": compound,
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
