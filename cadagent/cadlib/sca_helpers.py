"""Teacher-aligned reusable SimpleCADAPI helpers exposed as ``H`` in scripts & probes.

Reuses ``simplecadapi`` core/QL/BREP-inspection APIs and ``cadagent.cadlib.ops``
so LLM scripts avoid fragile topology index guessing and repetitive boilerplate.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import simplecadapi as scad
from simplecadapi import ql
from simplecadapi.inspect.brep import inspect_shape_rbrepinspection

from . import ops


def color_part(
    part_id: str,
    solid: Any,
    color: tuple[float, float, float] = (0.45, 0.58, 0.78),
    name: str = "",
) -> scad.Part:
    """Wrap one closed Solid in a named, colored Part."""
    label = name or part_id
    part = scad.make_part_rpart(part_id=part_id, body=solid, name=label)
    return scad.set_body_appearance_rpart(part, color=color, name=label)


def placement(
    origin: Sequence[float] = (0.0, 0.0, 0.0),
    *,
    rz_deg: float = 0.0,
    ry_deg: float = 0.0,
    rx_deg: float = 0.0,
) -> Any:
    """Build a right-handed Placement from origin and Euler XYZ degrees."""
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # Intrinsic/extrinsic R = Rz * Ry * Rx columns for x_axis and y_axis
    x_axis = (cy * cz, cy * sz, -sy)
    y_axis = (
        sx * sy * cz - cx * sz,
        sx * sy * sz + cx * cz,
        sx * cy,
    )
    return scad.make_placement_rplacement(
        origin=(float(origin[0]), float(origin[1]), float(origin[2])),
        x_axis=x_axis,
        y_axis=y_axis,
    )


def assemble_parts(
    assembly_id: str,
    components: Sequence[tuple[str, scad.Part, Any] | tuple[str, scad.Part, Any, str]],
    *,
    name: str = "",
    ground_first: bool = False,
) -> scad.Assembly:
    """Compose colored Parts with placements into an Assembly."""
    asm = scad.make_assembly_rassembly(assembly_id=assembly_id, name=name or assembly_id)
    first_id: str | None = None
    for idx, item in enumerate(components):
        if len(item) == 4:
            cid, part, pl, cname = item
        else:
            cid, part, pl = item
            cname = getattr(part, "name", None) or cid
        if idx == 0:
            first_id = cid
        if pl is None:
            pl = scad.identity_placement_rplacement()
        asm = scad.add_component_rassembly(
            assembly=asm,
            item=part,
            component_id=cid,
            placement=pl,
            name=cname,
        )
    if ground_first and first_id:
        asm = scad.ground_component_rassembly(assembly=asm, component_id=first_id)
    return asm


def top_face(solid: Any) -> Any:
    """Return the highest-Z face via QL (Rule R6 safe)."""
    faces = list(ql.faces().resolve(solid))
    if not faces:
        raise ValueError("solid has no faces")
    return max(faces, key=lambda f: f.get_center().z)


def bottom_face(solid: Any) -> Any:
    """Return the lowest-Z face via QL (Rule R6 safe)."""
    faces = list(ql.faces().resolve(solid))
    if not faces:
        raise ValueError("solid has no faces")
    return min(faces, key=lambda f: f.get_center().z)


def workplane_from_face(face: Any) -> dict[str, tuple[float, float, float]]:
    """Build a right-handed sketch plane mapping from a planar Face (ql-recipes pattern)."""
    c = face.get_center()
    n = face.get_normal_at()
    z = (float(n.x), float(n.y), float(n.z))
    ref = (1.0, 0.0, 0.0) if abs(z[2]) >= 0.9 else (0.0, 0.0, 1.0)
    dot = ref[0] * z[0] + ref[1] * z[1] + ref[2] * z[2]
    vx = (ref[0] - dot * z[0], ref[1] - dot * z[1], ref[2] - dot * z[2])
    nrm = max(1e-12, math.sqrt(vx[0] ** 2 + vx[1] ** 2 + vx[2] ** 2))
    x_axis = (vx[0] / nrm, vx[1] / nrm, vx[2] / nrm)
    y_axis = (
        z[1] * x_axis[2] - z[2] * x_axis[1],
        z[2] * x_axis[0] - z[0] * x_axis[2],
        z[0] * x_axis[1] - z[1] * x_axis[0],
    )
    return {
        "origin": (float(c.x), float(c.y), float(c.z)),
        "x_axis": x_axis,
        "y_axis": y_axis,
    }


def open_shell_top(solid: Any, thickness: float) -> Any:
    """Hollow a solid inward keeping the top planar face open."""
    return scad.shell_rsolid(solid, [top_face(solid)], float(thickness))


def rounded_box(
    width: float,
    height: float,
    depth: float,
    radius: float = 2.0,
    bottom_face_center: Sequence[float] = (0.0, 0.0, 0.0),
) -> scad.Solid:
    """Extruded rounded-corner rectangle prism centered in XY at bottom_face_center."""
    w, h, d = float(width), float(height), float(depth)
    r = max(0.0, min(float(radius), w * 0.45, h * 0.45))
    cx, cy, cz = float(bottom_face_center[0]), float(bottom_face_center[1]), float(bottom_face_center[2])
    if r <= 1e-4:
        return scad.make_box_rsolid(w, h, d, bottom_face_center=(cx, cy, cz))

    x0, x1 = cx - w / 2.0, cx + w / 2.0
    y0, y1 = cy - h / 2.0, cy + h / 2.0
    c45 = math.cos(math.pi / 4.0)
    wire = scad.make_wire_from_edges_rwire(
        edges=[
            scad.make_segment_redge(start=(x0 + r, y0, cz), end=(x1 - r, y0, cz)),
            scad.make_three_point_arc_redge(
                start=(x1 - r, y0, cz),
                middle=(x1 - r + r * c45, y0 + r - r * c45, cz),
                end=(x1, y0 + r, cz),
            ),
            scad.make_segment_redge(start=(x1, y0 + r, cz), end=(x1, y1 - r, cz)),
            scad.make_three_point_arc_redge(
                start=(x1, y1 - r, cz),
                middle=(x1 - r + r * c45, y1 - r + r * c45, cz),
                end=(x1 - r, y1, cz),
            ),
            scad.make_segment_redge(start=(x1 - r, y1, cz), end=(x0 + r, y1, cz)),
            scad.make_three_point_arc_redge(
                start=(x0 + r, y1, cz),
                middle=(x0 + r - r * c45, y1 - r + r * c45, cz),
                end=(x0, y1 - r, cz),
            ),
            scad.make_segment_redge(start=(x0, y1 - r, cz), end=(x0, y0 + r, cz)),
            scad.make_three_point_arc_redge(
                start=(x0, y0 + r, cz),
                middle=(x0 + r - r * c45, y0 + r - r * c45, cz),
                end=(x0 + r, y0, cz),
            ),
        ]
    )
    face = scad.make_face_from_wire_rface(wire=wire, normal=(0.0, 0.0, 1.0))
    return scad.extrude_rsolid(face, (0.0, 0.0, 1.0), d)


def safe_fillet(solid: Any, radius: float, edges: Any = "all") -> Any:
    """Apply fillet with seam-edge filtering and automatic step-down fallback."""
    r = float(radius)
    if r <= 0:
        return solid
    for scale in (1.0, 0.6, 0.35):
        try:
            return ops.fillet(solid, r * scale, edges=edges)
        except Exception:
            continue
    return solid


def safe_chamfer(solid: Any, distance: float, edges: Any = "all") -> Any:
    """Apply chamfer with seam-edge filtering and automatic step-down fallback."""
    d = float(distance)
    if d <= 0:
        return solid
    for scale in (1.0, 0.6, 0.35):
        try:
            return ops.chamfer(solid, d * scale, edges=edges)
        except Exception:
            continue
    return solid


def bbox_gap(box_a: Sequence[float], box_b: Sequence[float]) -> float:
    """Minimum Euclidean distance between two axis-aligned [xmin, ymin, zmin, xmax, ymax, zmax] boxes."""
    dx = max(0.0, float(box_a[0]) - float(box_b[3]), float(box_b[0]) - float(box_a[3]))
    dy = max(0.0, float(box_a[1]) - float(box_b[4]), float(box_b[1]) - float(box_a[4]))
    dz = max(0.0, float(box_a[2]) - float(box_b[5]), float(box_b[2]) - float(box_a[5]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def probe_summary(target: Any) -> dict[str, Any]:
    """Inspect a Solid, Part, or Assembly during a Harness probe and print QL/BREP facts."""
    solids, entries, constraint_solved, residuals = ops._normalize_export_target(target)
    part_rows: list[dict[str, Any]] = []
    for entry in entries:
        sol = entry["solid"]
        insp = inspect_shape_rbrepinspection(getattr(sol, "wrapped", sol))
        part_rows.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "valid": bool(insp.valid),
                "volume": round(float(insp.volume), 3),
                "bbox": [round(float(v), 2) for v in insp.bounding_box],
                "faces": len(list(ql.faces().resolve(sol))),
                "edges": len(list(ql.edges().resolve(sol))),
            }
        )
    floating: list[dict[str, Any]] = []
    if len(part_rows) >= 2:
        all_mins = [min(p["bbox"][i] for p in part_rows) for i in range(3)]
        all_maxs = [max(p["bbox"][i + 3] for p in part_rows) for i in range(3)]
        diag = math.sqrt(sum((all_maxs[i] - all_mins[i]) ** 2 for i in range(3)))
        tol = max(8.0, 0.12 * diag)
        for i, pa in enumerate(part_rows):
            min_g = min(bbox_gap(pa["bbox"], pb["bbox"]) for j, pb in enumerate(part_rows) if j != i)
            if min_g > tol:
                floating.append({"id": pa["id"], "min_gap_mm": round(min_g, 2)})

    summary = {
        "part_count": len(part_rows),
        "all_valid": all(p["valid"] and p["volume"] > 0 for p in part_rows),
        "constraint_solved": constraint_solved,
        "residual_count": len(residuals),
        "floating_parts": floating,
        "parts": part_rows,
    }
    print("PROBE_SUMMARY:", summary)
    return summary
