"""On-demand SimpleCADAPI reference retriever (Rule R13 from SimpleCADAPI SKILL).

Reads the exact API/stdlib markdown pages bundled inside the installed
``simplecadapi`` package so the LLM always sees verified signatures and never
invents nonexistent kwargs or methods.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

import simplecadapi as scad


def is_baseline_infra() -> bool:
    """Return True when running in unoptimized ``baseline`` A/B benchmark mode."""
    return os.environ.get("CADAGENT_INFRA_MODE", "optimized").strip().lower() == "baseline"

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


_SKILL_SHORTHAND_DIRS = (
    _SKILL_REF_DIR,
    _SKILL_REF_DIR / "discipline",
    _SKILL_REF_DIR / "domains",
    _SKILL_REF_DIR / "workflows",
)

_ASSEMBLY_BATCH_RE = re.compile(
    r"(装配|机构|连杆|齿轮|轴承|鼠标|手机支架|机械臂|减速|分体|带盖|合页|铰链|夹具|组件|多部件|assembly|mechanism|linkage|gear|bearing|mouse|robot|arm|lid)",
    re.I,
)
_STD_PART_RE = re.compile(
    r"(齿轮|齿条|摆线|轴承|gear|rack|cycloid|bevel|helical|ring|bearing)",
    re.I,
)
_SKETCH_RE = re.compile(
    r"(草图|约束|圆弧|样条|放样|扫掠|曲面|sketch|arc|spline|loft|sweep|curve)",
    re.I,
)


def read_skill_page(rel_or_name: str, *, max_chars: int = 2800) -> str | None:
    """Read a teacher skill markdown page from simplecadapi's bundled skill tree."""
    raw = str(rel_or_name or "").strip().replace("\\", "/").lstrip("/")
    if not raw:
        return None
    root = _SKILL_REF_DIR.resolve()
    candidates: list[Path] = []
    candidates.append(_SKILL_REF_DIR / raw)
    if not raw.endswith(".md"):
        candidates.append(_SKILL_REF_DIR / f"{raw}.md")
        for folder in _SKILL_SHORTHAND_DIRS:
            candidates.append(folder / f"{raw}.md")
    else:
        stem = Path(raw).name
        for folder in _SKILL_SHORTHAND_DIRS:
            candidates.append(folder / stem)

    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
        except ValueError:
            continue
        if resolved.is_file():
            text = resolved.read_text(encoding="utf-8", errors="replace").strip()
            return text[:max_chars] if max_chars > 0 else text
    return None


def load_teacher_skill_batch(
    user_text: str,
    *,
    task: str = "plan",
    error_log: str = "",
    max_chars: int = 5200,
) -> str:
    """Load the task-routed batch of teacher skill pages from simplecadapi."""
    pages: list[tuple[str, int]] = [("discipline/core-rules.md", 1600)]
    if task == "repair" or error_log.strip():
        pages.append(("discipline/failure-and-repair.md", 1800))
        pages.append(("discipline/geometric-validation.md", 1400))
    else:
        if _ASSEMBLY_BATCH_RE.search(user_text):
            pages.append(("discipline/assembly-positioning.md", 1600))
            pages.append(("discipline/feature-ordering.md", 1200))
            if _STD_PART_RE.search(user_text):
                pages.append(("domains/standard-parts.md", 1100))
        else:
            pages.append(("discipline/feature-ordering.md", 1500))
            pages.append(("domains/part-modeling.md", 1500))
            if _SKETCH_RE.search(user_text):
                pages.append(("domains/sketch-and-features.md", 1200))

    sections: list[str] = []
    total = 0
    for rel, budget in pages:
        content = read_skill_page(rel, max_chars=budget)
        if not content:
            continue
        block = f"### [{rel}]\n{content}"
        if total + len(block) > max_chars and sections:
            remaining = max_chars - total
            if remaining > 300:
                sections.append(block[:remaining])
            break
        sections.append(block)
        total += len(block)
    return "\n\n".join(sections)


def load_all_teacher_skills(*, max_chars: int = 18000) -> str:
    """Load the unrouted full SimpleCADAPI skill pages (used by baseline A/B mode)."""
    sections: list[str] = []
    total = 0
    for sub in ("discipline", "domains", "workflows"):
        folder = _SKILL_REF_DIR / sub
        if not folder.is_dir():
            continue
        for md in sorted(folder.glob("*.md")):
            text = md.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                continue
            block = f"### [{sub}/{md.name}]\n{text}"
            if total + len(block) > max_chars:
                rem = max_chars - total
                if rem > 300:
                    sections.append(block[:rem])
                return "\n\n".join(sections)
            sections.append(block)
            total += len(block)
    return "\n\n".join(sections)


def list_catalog_ops(query: str = "", *, limit: int = 35) -> str:
    """Format live SimpleCADAPI catalog operations (`sca ops` equivalent)."""
    from simplecadapi import catalog

    q = str(query or "").strip().lower()
    lines: list[str] = []
    for op in catalog.operations():
        if q and q not in op.name.lower() and q not in op.module.lower() and q not in op.returns.lower():
            continue
        sig_params = ", ".join(f"{p.name}: {p.kind}" for p in op.params[:6])
        if len(op.params) > 6:
            sig_params += ", ..."
        lines.append(f"- {op.name}({sig_params}) -> {op.returns} [{op.module}]")
        if len(lines) >= limit:
            break
    if not lines:
        return f"未找到匹配 {query!r} 的 SimpleCADAPI 操作。"
    return "\n".join(lines)
