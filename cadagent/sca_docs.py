"""On-demand SimpleCADAPI reference retriever (Rule R13 from SimpleCADAPI SKILL).

Reads the exact API/stdlib markdown pages bundled inside the installed
``simplecadapi`` package so the LLM always sees verified signatures and never
invents nonexistent kwargs or methods.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import simplecadapi as scad

_SKILL_REF_DIR = (
    Path(scad.__file__).resolve().parent
    / "skill"
    / "resources"
    / "docs"
    / "skill"
    / "references"
)
_DOCS_DIRS = (
    _SKILL_REF_DIR / "docs" / "api",
    _SKILL_REF_DIR / "docs" / "stdlib",
    _SKILL_REF_DIR / "docs" / "core",
)

# Core primitives & QL always useful for part modeling
_BASE_APIS = (
    "make_box_rsolid",
    "make_cylinder_rsolid",
    "make_polyline_rwire",
    "make_face_from_wire_rface",
    "extrude_rsolid",
    "revolve_rsolid",
    "translate_shape",
    "rotate_shape",
    "union_rsolid",
    "cut_rsolid",
    "fillet_rsolid",
    "chamfer_rsolid",
)

_TOPIC_APIS: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (
        re.compile(r"(齿轮|齿条|摆线|减速|传动|gear|rack|cycloid|bevel|helical|ring)", re.I),
        (
            "make_spur_gear_rsolid",
            "make_helical_gear_rsolid",
            "make_spur_ring_gear_rsolid",
            "make_spur_rack_rsolid",
            "make_straight_bevel_gear_rsolid",
            "make_cycloidal_disc_rsolid",
        ),
    ),
    (
        re.compile(r"(轴承|bearing)", re.I),
        ("make_ball_bearing_rassembly", "build_ball_bearing"),
    ),
    (
        re.compile(r"(连杆|曲柄|摇杆|机构|机械臂|关节|小车|轮|装配|分体|带盖|合页|铰链|夹具|组件|多部件|assembly|mechanism|robot|arm|linkage|hinge|lid|multi)", re.I),
        (
            "make_part_rpart",
            "set_body_appearance_rpart",
            "add_connector_rpart",
            "make_placement_rplacement",
            "identity_placement_rplacement",
            "make_placement_connector_rconnector",
            "make_face_connector_rconnector",
            "make_edge_connector_rconnector",
            "make_assembly_rassembly",
            "add_component_rassembly",
            "ground_component_rassembly",
            "make_connector_ref_rconnectorref",
            "add_fixed_constraint_rassembly",
            "add_revolute_constraint_rassembly",
            "add_prismatic_constraint_rassembly",
            "add_gear_constraint_rassembly",
            "solve_assembly_constraints_rassembly",
            "inspect_assembly_constraints_rconstraintreport",
            "measure_constraint_residual_rconstraintresidual",
        ),
    ),
    (
        re.compile(r"(鼠标|手机支架|人体工学|外壳|壳体|曲面|卡扣|翻盖|mouse|phone_stand|ergonomic|shell|cover|enclosure|case|housing)", re.I),
        (
            "loft_rsolid",
            "loft_rshell",
            "shell_rsolid",
            "fillet_rsolid",
            "chamfer_rsolid",
            "make_interpolated_spline_rwire",
            "make_polyline_rwire",
            "make_circle_rwire",
            "make_face_from_wire_rface",
            "extrude_rsolid",
            "inset_face_rsolid",
            "press_pull_rsolid",
            "make_part_rpart",
            "set_body_appearance_rpart",
            "make_assembly_rassembly",
            "add_component_rassembly",
            "make_placement_rplacement",
        ),
    ),
    (
        re.compile(r"(草图|约束|轮廓|支架|盒|箱|加强筋|sketch|tangent|arc|spline|bracket|box)", re.I),
        (
            "make_sketch_rsketch",
            "add_point_rsketch",
            "add_line_rsketch",
            "add_arc_rsketch",
            "add_circle_rsketch",
            "constrain_coincident_rsketch",
            "constrain_tangent_rsketch",
            "constrain_distance_rsketch",
            "fillet_corner_rsketch",
            "make_face_from_sketch_rface",
        ),
    ),
    (
        re.compile(r"(杯|壶|瓶|壳|放样|扫掠|弹簧|螺纹|管道|手柄|cup|mug|vase|loft|sweep|shell|helix|spring)", re.I),
        (
            "loft_rsolid",
            "sweep_rsolid",
            "helical_sweep_rsolid",
            "shell_rsolid",
            "make_circle_rwire",
            "make_interpolated_spline_rwire",
            "make_face_from_wire_rface",
        ),
    ),
    (
        re.compile(r"(阵列|镜像|对称|孔|pattern|mirror|flange|法兰)", re.I),
        ("radial_pattern_rsolidlist", "linear_pattern_rsolidlist", "mirror_shape"),
    ),
]


def _read_api_summary(name: str) -> str | None:
    for folder in _DOCS_DIRS:
        path = folder / f"{name}.md"
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        # Extract Title + API Definition + Import Surface + short Description
        lines = text.splitlines()
        out: list[str] = []
        in_code = False
        section = ""
        for line in lines:
            if line.startswith("# "):
                out.append(line)
                continue
            if line.startswith("## "):
                section = line[3:].strip().lower()
                if section in {"returns", "raises", "examples"}:
                    break
                continue
            if section in {"api definition", "import surface", "description", "parameters"}:
                if line.strip().startswith("```"):
                    in_code = not in_code
                out.append(line)
        summary = "\n".join(out).strip()
        if summary:
            return summary[:1150]
    return None


def read_api_doc(name: str) -> str | None:
    """Return compact API summary for initial context injection."""
    return _read_api_summary(name)


def _extract_api_names(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\b([a-z0-9_]+_r[a-z]+)\b", text)))


def retrieve_api_docs(
    user_text: str,
    *,
    error_log: str = "",
    code: str = "",
    max_entries: int = 14,
) -> str:
    """Return compact verified SimpleCADAPI signatures relevant to the request/error."""
    names: list[str] = []

    def add_all(items: Iterable[str]) -> None:
        for item in items:
            if item not in names:
                names.append(item)

    if error_log or code:
        add_all(_extract_api_names(error_log + "\n" + code))

    combined = f"{user_text}\n{error_log}"
    for pattern, apis in _TOPIC_APIS:
        if pattern.search(combined):
            add_all(apis)

    add_all(_BASE_APIS)

    blocks: list[str] = []
    for name in names[:max_entries]:
        doc = _read_api_summary(name)
        if doc:
            blocks.append(doc)
    return "\n\n---\n\n".join(blocks)
