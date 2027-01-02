"""Agent state machine: clarify -> plan -> compile -> execute -> validate -> repair."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from threading import Lock, RLock
from typing import Any, Iterator

from .agents_harness import is_agents_sdk_available, run_openai_agents_harness
from .cadlib import GENERIC_OPS, OPS
from .compiler import CompileError, compile_plan, eval_expression, find_referenced_params
from .config import Settings
from .design_playbooks import match_design_playbook
from .feature_graphs import GENERIC_PLAN_BUILDERS, PART_GRAPH_BUILDERS
from .harness import HARNESS_TOOL_SCHEMAS, run_sca_harness
from .llm import (
    CodexCLIClient,
    LLMClient,
    LLMError,
    MockLLM,
    OpenAICompatClient,
    build_llm,
    extract_features_from_images,
    is_vision_configured,
    parse_json,
    review_render_with_vlm,
)

_COMPLEX_REQUEST_RE = re.compile(
    r"(装配|机构|连杆|齿轮|轴承|鼠标|手机支架|机械臂|减速|壳体|放样|扫掠|带盖|合页|多部件|人体工学|assembly|mechanism|linkage|gear|bearing|mouse|robot|arm|loft|sweep|shell)",
    re.I,
)
from .sandbox import execute
from .sca_docs import is_baseline_infra, load_all_teacher_skills, load_teacher_skill_batch, retrieve_api_docs
from .sca_workspace import count_part_families, describe_notebook_params, is_scratch_notebook_name, list_workspace_files
from .schemas import (
    AgentResponse,
    AgentStatus,
    Artifacts,
    CheckSpec,
    Feature,
    ModelPlan,
    Question,
    RequirementState,
    Slot,
    SlotSource,
    SlotStatus,
    ValidationReport,
)
from .validator import validate

PARAM_RANGES: dict[str, tuple[float, float]] = {
    "base_w": (60.0, 220.0),
    "base_d": (40.0, 160.0),
    "base_t": (2.0, 12.0),
    "support_h": (30.0, 120.0),
    "support_t": (2.0, 12.0),
    "angle": (30.0, 85.0),
    "lip_h": (5.0, 30.0),
    "lip_t": (2.0, 12.0),
    "notch_w": (0.0, 60.0),
    "notch_h": (2.0, 30.0),
}
MOUSE_RANGES: dict[str, tuple[float, float]] = {
    "length": (60.0, 200.0),
    "width": (30.0, 120.0),
    "height": (15.0, 80.0),
    "slot_w": (0.0, 30.0),
    "slot_l": (2.0, 20.0),
    "slot_d": (2.0, 24.0),
}
ALLOWED_PATCHES_BY_PART: dict[str, dict[str, tuple[float, float]]] = {
    "phone_stand": {k: PARAM_RANGES[k] for k in ("angle", "notch_w", "base_w", "support_h", "lip_h")},
    "mouse": {k: MOUSE_RANGES[k] for k in ("length", "width", "height", "slot_w")},
    "l_bracket": {
        "L": (30.0, 200.0),
        "W": (20.0, 160.0),
        "T": (2.0, 20.0),
        "H": (20.0, 160.0),
        "hole_r": (1.0, 10.0),
    },
    "flange_plate": {
        "R": (15.0, 150.0),
        "T": (2.0, 40.0),
        "bore_r": (2.0, 80.0),
        "bolt_r": (10.0, 130.0),
        "bolt_hole_r": (1.0, 12.0),
    },
    "open_box": {
        "L": (30.0, 250.0),
        "W": (20.0, 200.0),
        "H": (10.0, 150.0),
        "t": (1.0, 15.0),
    },
}

GENERIC_PARTS = set(GENERIC_PLAN_BUILDERS)
KNOWN_PARTS = {"phone_stand", "mouse"} | GENERIC_PARTS
# Check ids the validator can measure from the STEP, or from a plan param of
# the same name (metrics.json exposes every param).
MEASURABLE_CHECK_IDS = {
    "solid_valid",
    "volume_positive",
    "volume",
    "surface_area",
    "solid_count",
    "face_count",
    "edge_count",
    "cylinder_count",
    "through_hole_count",
    "blind_hole_count",
    "min_cylinder_diameter",
    "max_cylinder_diameter",
    "part_count",
    "interference_free",
    "constraint_solved",
    "bbox_x",
    "bbox_y",
    "bbox_z",
    "support_angle",
    "notch_width",
}
_DYNAMIC_CHECK_PREFIXES = (
    "part_bbox_x:",
    "part_bbox_y:",
    "part_bbox_z:",
    "part_center_dist:",
    "part_xy_dist:",
    "cyl_diameter:",
)


def _is_measurable_check_id(check_id: str, params: dict[str, Any]) -> bool:
    if check_id in MEASURABLE_CHECK_IDS or check_id in params:
        return True
    return any(check_id.startswith(prefix) and len(check_id) > len(prefix) for prefix in _DYNAMIC_CHECK_PREFIXES)


def _parse_dim_mm(val_str: str, unit_str: str | None) -> float:
    val = float(val_str)
    u = (unit_str or "mm").strip().lower()
    if u in {"cm", "厘米"}:
        return val * 10.0
    if u in {"m", "米"}:
        return val * 1000.0
    return val


def _detect_requirement_conflicts(text: str) -> list[str]:
    """Detect obvious contradictory or non-physical geometric requirements before planning."""
    conflicts: list[str] = []
    unit_pat = r"(?:\s*(mm|cm|m|毫米|厘米|米))?"
    num_pat = r"(-?\d+(?:\.\d+)?)"

    def _find_dim(label_pat: str) -> float | None:
        m = re.search(rf"(?:{label_pat})\s*(?:为|是|改成|设为|约|=|:|：)?\s*{num_pat}{unit_pat}", text, re.I)
        if not m:
            return None
        return _parse_dim_mm(m.group(1), m.group(2))

    neg = re.search(
        rf"(外径|内径|内孔径|孔径|外半径|内半径|直径|半径|总长|长度|总宽|宽度|总高|高度|壁厚|厚度|板厚)\s*(?:为|是|改成|设为|=|:|：)?\s*(-\d+(?:\.\d+)?|0(?:\.0+)?)\s*(?:mm|cm|m|毫米|厘米|米)?(?![\d.])",
        text,
        re.I,
    )
    if neg:
        conflicts.append(f"尺寸「{neg.group(1)}」不能为 {neg.group(2)}，请给出大于 0 的有效尺寸。")

    od = _find_dim(r"外径|外圆直径|outer\s*diameter|\bOD\b")
    id_val = _find_dim(r"内径|内孔径|中心孔径|通孔直径|孔径|inner\s*diameter|\bID\b")
    if od is not None and id_val is not None and id_val >= od > 0:
        conflicts.append(f"内径/孔径 ({id_val:g} mm) 大于或等于外径 ({od:g} mm)，无法形成有效实体，请核对尺寸。")

    orad = _find_dim(r"外半径")
    irad = _find_dim(r"内半径")
    if orad is not None and irad is not None and irad >= orad > 0:
        conflicts.append(f"内半径 ({irad:g} mm) 大于或等于外半径 ({orad:g} mm)，请核对尺寸。")

    wall = _find_dim(r"壁厚")
    if wall is not None and od is not None and 2.0 * wall >= od > 0:
        conflicts.append(f"双倍壁厚 ({2.0 * wall:g} mm) 大于或等于外径 ({od:g} mm)，无法抽壳。")

    blind_depth = _find_dim(r"盲孔(?:深度|深)?|孔深")
    plate_t = _find_dim(r"板厚|厚度|壁厚|总高|高度")
    if blind_depth is not None and plate_t is not None and blind_depth >= plate_t > 0:
        conflicts.append(f"盲孔深度 ({blind_depth:g} mm) 大于或等于零件厚度/高度 ({plate_t:g} mm)，会穿透成通孔而无法保留底面。")

    if "支架" in text:
        ang = re.search(r"(?:支撑)?角(?:度)?\s*(?:为|是|改成|设为|=|:|：)?\s*(-?\d+(?:\.\d+)?)\s*(?:°|度)", text)
        if ang:
            deg = float(ang.group(1))
            if deg <= 0.0 or deg >= 90.0:
                conflicts.append(f"支架支撑角度 ({deg:g}°) 必须在 0°~90° 之间。")

    return conflicts


def _has_structural_edit_intent(text: str, part: str) -> bool:
    """Return True when a follow-up request asks to add/remove/reshape geometry rather than tweak numbers."""
    if part == "phone_stand" and re.search(r"(缺口|充电)", text):
        stripped = re.sub(r"(去掉|不要|取消|增加|加一个|加个|加上|保留).{0,6}(充电)?(数据线)?(缺口)", "", text)
        if not re.search(
            r"(增加|新增|加上|加一个|加个|添加|补加|打孔|开孔|钻孔|挖槽|开槽|切槽|盲孔|通孔|沉头孔|加强筋|加盖|带盖|盖子|手柄|把手|键槽|去掉|删除|移除|取消|改为多部件|改成多部件|分体|改为装配|改形状)",
            stripped,
        ):
            return False
    return bool(
        re.search(
            r"(增加|新增|加上|加一个|加个|添加|补加|打孔|开孔|钻孔|挖槽|开槽|切槽|盲孔|通孔|沉头孔|加强筋|加盖|带盖|盖子|手柄|把手|键槽|去掉|删除|移除|取消|改为多部件|改成多部件|分体|改为装配|改形状|换成圆|换成方|\badd\s+|\bremove\s+|\bdelete\s+|\bdrill\b|through[- ]?hole|blind[- ]?hole|\bslot\b|\brib\b|\blid\b|\bhandle\b)",
            text,
            re.I,
        )
    )
GENERIC_BBOX_PARAMS: dict[str, dict[str, str]] = {
    "l_bracket": {"bbox_x": "L", "bbox_y": "H", "bbox_z": "W"},
    "flange_plate": {"bbox_x": "R", "bbox_y": "R", "bbox_z": "T"},
    "open_box": {"bbox_x": "L", "bbox_y": "H", "bbox_z": "W"},
}

DEFAULT_STAND_PARAMS: dict[str, float] = {
    "base_w": 120.0,
    "base_d": 80.0,
    "base_t": 4.0,
    "support_h": 72.0,
    "support_t": 4.0,
    "angle": 65.0,
    "lip_h": 14.0,
    "lip_t": 4.0,
    "notch_w": 0.0,
    "notch_h": 12.0,
}
DEFAULT_MOUSE_PARAMS: dict[str, float] = {
    "length": 115.0,
    "width": 62.0,
    "height": 38.0,
    "slot_w": 10.0,
    "slot_l": 8.0,
    "slot_d": 12.0,
}
DEFAULT_PHONE_SIZE = [160.0, 78.0, 12.0]
CANONICAL_CHECKS = {
    "solid_valid",
    "volume_positive",
    "bbox_x",
    "bbox_y",
    "bbox_z",
    "support_angle",
    "notch_width",
}


def parse_modification(
    text: str,
    part: str = "phone_stand",
    plan_params: dict[str, Any] | None = None,
) -> dict[str, float] | None:
    """Deterministic NL -> parameter patch parser for fast numeric edits."""
    patch: dict[str, float] = {}
    if part == "mouse":
        patterns: dict[str, list[str]] = {
            "length": [r"(?:长度|长)\s*(?:改成|调整为|改为|换成|设为|调到|到)?\s*(\d+(?:\.\d+)?)"],
            "width": [r"(?:宽度|宽)\s*(?:改成|调整为|改为|换成|设为|调到|到)?\s*(\d+(?:\.\d+)?)"],
            "height": [r"(?:高度|高)\s*(?:改成|调整为|改为|换成|设为|调到|到)?\s*(\d+(?:\.\d+)?)"],
            "slot_w": [r"(?:滚轮|槽)\s*(?:宽|宽度)?\s*(?:改成|调整为|改为|换成|设为|调到|到)?\s*(\d+(?:\.\d+)?)"],
        }
        for key, alternatives in patterns.items():
            for pattern in alternatives:
                match = re.search(pattern, text)
                if match:
                    patch[key] = float(match.group(1))
                    break
        return patch or None

    if part == "phone_stand":
        patterns = {
            "angle": [
                r"角度\s*(?:改成|调整为|改为|换成|设为|调到|到)?\s*(\d+(?:\.\d+)?)",
                r"(\d+(?:\.\d+)?)\s*(?:°|度)",
            ],
            "notch_w": [
                r"缺口[^0-9]{0,12}(\d+(?:\.\d+)?)",
                r"缺口.{0,6}宽[^0-9]{0,6}(\d+(?:\.\d+)?)",
            ],
            "base_w": [r"底座[^0-9]{0,12}宽[^0-9]{0,6}(\d+(?:\.\d+)?)"],
            "support_h": [r"支撑[^0-9]{0,12}高[^0-9]{0,6}(\d+(?:\.\d+)?)"],
            "lip_h": [r"托唇[^0-9]{0,12}高[^0-9]{0,6}(\d+(?:\.\d+)?)"],
        }
        for key, alternatives in patterns.items():
            for pattern in alternatives:
                match = re.search(pattern, text)
                if match:
                    patch[key] = float(match.group(1))
                    break
        if re.search(r"(去掉|不要|取消).{0,4}缺口", text):
            patch["notch_w"] = 0.0
        elif "缺口" in text and "notch_w" not in patch:
            patch["notch_w"] = 20.0
        return patch or None

    if not plan_params:
        return None

    # Generic / custom parts: match explicit `<param>=<val>` or common Chinese aliases
    # against keys that actually exist in plan.params.
    for key in plan_params:
        m = re.search(rf"\b{re.escape(key)}\s*(?:=|改成|改为|设为|调到|为)\s*(-?\d+(?:\.\d+)?)", text)
        if m:
            patch[key] = float(m.group(1))

    cn_aliases: list[tuple[str, tuple[str, ...], float]] = [
        (r"(?:轴径|轴的?直径|轴粗|轴加粗到|轴改成|把轴加粗到)\s*(?:改成|调整为|改为|换成|设为|调到|到|为)?\s*(\d+(?:\.\d+)?)", ("shaft_d", "pin_d", "axle_d"), 1.0),
        (r"(?:轴径|轴的?直径|轴粗|轴加粗到)\s*(?:改成|调整为|改为|换成|设为|调到|到|为)?\s*(\d+(?:\.\d+)?)", ("shaft_r", "pin_r"), 0.5),
        (r"(?:配合间隙|间隙)\s*(?:改成|调整为|改为|换成|设为|调到|到|为)?\s*(\d+(?:\.\d+)?)", ("clearance", "fit_gap", "gap"), 1.0),
        (r"曲柄长(?:度)?\s*(?:改成|调整为|改为|换成|设为|调到|到|为)?\s*(\d+(?:\.\d+)?)", ("crank_len",), 1.0),
        (r"(?:厚度|壁厚|板厚|厚)\s*(?:改成|调整为|改为|换成|设为|调到|到|为)?\s*(\d+(?:\.\d+)?)", ("T", "t", "thickness", "plate_t", "base_t", "wall", "wall_t"), 1.0),
        (r"(?:外径|总直径)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("D", "outer_d", "diameter"), 1.0),
        (r"(?:外径|总直径)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("R", "outer_r", "radius"), 0.5),
        (r"(?:半径)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("R", "outer_r", "radius"), 1.0),
        (r"(?:内径|中心孔|孔径)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("bore_d", "inner_d", "hole_d"), 1.0),
        (r"(?:内径|中心孔|孔径)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("bore_r", "r", "inner_r", "hole_r"), 0.5),
        (r"(?:高度|总高|高)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("H", "height", "total_h"), 1.0),
        (r"(?:长度|总长|长)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("L", "length"), 1.0),
        (r"(?:宽度|总宽|宽)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("W", "width"), 1.0),
        (r"(?:圆角|倒圆)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("fillet_r", "r_fillet"), 1.0),
        (r"(?:倒角)\s*(?:改成|调整为|改为|换成|设为|调到|为)?\s*(\d+(?:\.\d+)?)", ("chamfer_d", "chamfer"), 1.0),
    ]
    for pattern, candidates, scale in cn_aliases:
        m = re.search(pattern, text)
        if not m:
            continue
        val = float(m.group(1)) * scale
        for cand in candidates:
            if cand in plan_params and cand not in patch:
                patch[cand] = val
                break
    return patch or None


def _collect_expr_params(value: Any, valid_params: set[str], out: list[str]) -> None:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("$"):
            name = text[1:]
            if name in valid_params and name not in out:
                out.append(name)
        elif text.startswith("="):
            for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text[1:]):
                if tok in valid_params and tok not in out:
                    out.append(tok)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_expr_params(item, valid_params, out)
    elif isinstance(value, dict):
        for item in value.values():
            _collect_expr_params(item, valid_params, out)


def extract_model_parts(
    plan: ModelPlan | None,
    metrics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build a structured component/feature table for the frontend.

    When a model has multiple disconnected solids (``compound`` / ``metrics['parts']``),
    each independent solid is listed first as ``独立实体`` with its own STL path and
    dependent parameters; key sub-features are also listed so selecting any row
    filters the live parameter panel.
    """
    if plan is None:
        return []
    numeric_params = [
        k
        for k, v in plan.params.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    valid_set = set(numeric_params)
    rows: list[dict[str, Any]] = [
        {
            "id": "__all__",
            "name": f"整体模型 ({plan.part})",
            "kind": "整体",
            "op": "-",
            "note": plan.summary or plan.part,
            "params": list(numeric_params),
            "stl": None,
        }
    ]

    by_id = {
        (f.id.strip() or f"f{i}"): f
        for i, f in enumerate(plan.features)
    }

    def subtree_params(fid: str, seen: set[str] | None = None) -> list[str]:
        seen = seen if seen is not None else set()
        if fid in seen or fid not in by_id:
            return []
        seen.add(fid)
        feat = by_id[fid]
        found: list[str] = []
        _collect_expr_params(feat.args, valid_set, found)
        if feat.when:
            _collect_expr_params("=" + feat.when, valid_set, found)
        if feat.target:
            for p in subtree_params(feat.target, seen):
                if p not in found:
                    found.append(p)
        for inp in feat.inputs:
            for p in subtree_params(inp, seen):
                if p not in found:
                    found.append(p)
        return found

    def _sca_part_params(code: str, pid: str) -> list[str]:
        """Extract P['param'] keys belonging to `# ---- part: <pid> ----` block if present."""
        blocks = re.split(r"(?m)^#\s*----\s*part:\s*([A-Za-z0-9_.-]+)\s*----.*$", code)
        if len(blocks) >= 3:
            for idx in range(1, len(blocks), 2):
                if blocks[idx].strip() == pid:
                    keys = re.findall(r"""\bP\[['"]([A-Za-z_][A-Za-z0-9_]*)['"]\]""", blocks[idx + 1])
                    found = [k for k in dict.fromkeys(keys) if k in valid_set]
                    if found:
                        return found
        return []

    is_sca_script = len(plan.features) == 1 and plan.features[0].op == "sca_script"
    is_sca_notebook = len(plan.features) == 1 and plan.features[0].op == "sca_notebook"
    is_sca_like = is_sca_script or is_sca_notebook
    sca_code = str(plan.features[0].args.get("code", "")) if is_sca_script else ""

    independent_parts = (metrics or {}).get("parts") or []
    listed_ids: set[str] = set()
    for pinfo in independent_parts:
        pid = str(pinfo.get("id", ""))
        if not pid:
            continue
        feat = by_id.get(pid)
        base_pid = pid.split(".")[0]
        params = (
            (_sca_part_params(sca_code, pid) or _sca_part_params(sca_code, base_pid))
            if is_sca_script
            else ([] if is_sca_notebook else subtree_params(pid))
        ) or list(numeric_params)
        display_name = str(pinfo.get("name") or pid)
        rows.append(
            {
                "id": pid,
                "name": display_name,
                "kind": "独立部件",
                "op": "sca_part" if is_sca_like else (feat.op if feat else "solid"),
                "note": (feat.note if feat and feat.note else display_name)
                + (f" (V={pinfo['volume']:.0f})" if isinstance(pinfo.get("volume"), (int, float)) else ""),
                "params": params,
                "stl": pinfo.get("stl"),
                "color": pinfo.get("color"),
            }
        )
        listed_ids.add(pid)

    # For multi-body assemblies, only show the overall model + independent parts
    # (each already aggregates its subtree parameters). For single-solid models,
    # show only primary physical sub-components (skip boolean/finishing wrappers
    # and pattern prototypes).
    if len(independent_parts) > 1:
        return rows

    if is_sca_script:
        blocks = re.split(r"(?m)^#\s*----\s*part:\s*([A-Za-z0-9_.-]+)\s*----.*$", sca_code)
        for idx in range(1, len(blocks), 2):
            pid = blocks[idx].strip()
            if pid in listed_ids:
                continue
            keys = [k for k in dict.fromkeys(re.findall(r"""\bP\[['"]([A-Za-z_][A-Za-z0-9_]*)['"]\]""", blocks[idx + 1])) if k in valid_set]
            if not keys:
                continue
            rows.append(
                {
                    "id": pid,
                    "name": pid,
                    "kind": "子部件",
                    "op": "sca_part",
                    "note": pid,
                    "params": keys,
                    "stl": None,
                    "color": None,
                }
            )
        return rows

    pattern_targets = {
        feat.target
        for feat in plan.features
        if feat.op in {"radial_pattern", "linear_pattern"} and feat.target
    }
    primary_ops = {
        "box",
        "cylinder",
        "sphere",
        "cone",
        "spur_gear",
        "extrude_polyline",
        "extrude_rectangle",
        "extrude_sketch",
        "revolve_polyline",
        "loft",
        "sweep",
        "radial_pattern",
        "linear_pattern",
    }
    for i, feat in enumerate(plan.features):
        fid = feat.id.strip() or f"f{i}"
        if fid in listed_ids or fid in pattern_targets or feat.op not in primary_ops:
            continue
        params = subtree_params(fid)
        if not params:
            continue
        rows.append(
            {
                "id": fid,
                "name": fid,
                "kind": "子部件",
                "op": feat.op,
                "note": feat.note or feat.op,
                "params": params,
                "stl": None,
            }
        )
    return rows


class AgentSession:
    def __init__(
        self,
        settings: Settings | None = None,
        llm: LLMClient | None = None,
        acceptance: list[CheckSpec] | None = None,
        *,
        saved_run: str | None = None,
    ):
        self.settings = settings or Settings()
        self.llm = llm or build_llm(self.settings)
        self.acceptance = acceptance or []
        self.lock = RLock()
        self._progress_lock = Lock()
        self._log_lock = Lock()
        self._operation_id: str | None = None
        self._stage: str | None = None
        self._op_started_at: float | None = None
        self._thinking_text: str = ""
        self._stream_chars: int = 0
        self._steer_queue: deque[dict[str, Any]] = deque()
        self._steer_history: list[dict[str, Any]] = []
        self._live_workspace: dict[str, dict[str, Any]] = {}
        self._live_code_file: str = ""
        self._live_code_text: str = ""
        self._live_preview_rev: int = 0
        self._live_parts: list[dict[str, Any]] = []
        if saved_run is not None and not re.fullmatch(r"s_\d{8}_\d{6}_[0-9a-f]{6}", saved_run):
            raise ValueError("无效的会话编号。")
        self.session_id = saved_run or ("s_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
        self.session_dir = self.settings.runs_dir / self.session_id
        self.conversation_path = self.session_dir / "conversation.jsonl"
        self.started_at = datetime.now().isoformat(timespec="seconds")

        self.state = RequirementState()
        self._init_slots()
        self.plan: ModelPlan | None = None
        self._uses_builder: bool = False
        self._raw_checks: list[CheckSpec] = []
        self.version = 0
        self.repair_count = 0
        self.last_artifacts = Artifacts(log_dir=str(self.session_dir))
        self.last_validation: ValidationReport | None = None
        self.last_failed: bool = False
        self._last_request: str = ""
        self._clarify_turns: list[str] = []
        self._last_image_spec: dict[str, Any] | None = None
        self._reference_images: list[dict[str, Any]] = []
        self._image_extractor: Any = None
        self.token_usage: dict[str, int] = {
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        self.last_success_viewport: str | None = None
        self.pending_questions: list[Question] = []
        self.trace_events: list[dict[str, Any]] = []
        # Tail of the last sandbox stderr, fed to the repair prompt so the
        # model can see SCA's own error (e.g. "operands are separated in space").
        self.last_error_log = ""
        if saved_run:
            self._load_saved_state()
        else:
            self.session_dir.mkdir(parents=True, exist_ok=True)
            self._persist()

    def _load_saved_state(self) -> None:
        if self.session_dir.resolve().parent != self.settings.runs_dir.resolve():
            raise FileNotFoundError(self.session_id)
        state_path = self.session_dir / "session.json"
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or saved.get("session_id") != self.session_id:
            raise ValueError("会话文件与记录编号不匹配。")
        self.started_at = saved.get("started_at") or self.started_at
        self.state = RequirementState.model_validate(saved["state"])
        self.version = int(saved.get("version", 0))
        if self.version < 0:
            raise ValueError("会话版本无效。")
        self.repair_count = int(saved.get("repair_count", 0))
        if saved.get("plan") is not None:
            self.plan = ModelPlan.model_validate(saved["plan"])
            if self.plan.features and self.plan.features[0].op == "sca_notebook":
                from .compiler import resolve_notebook_workspace

                relocated = resolve_notebook_workspace(
                    self.plan.features[0].args,
                    self.session_dir / f"v{self.version}",
                    self.session_dir,
                )
                if relocated:
                    self.plan.features[0].args["workspace"] = relocated
        if saved.get("last_validation") is not None:
            self.last_validation = ValidationReport.model_validate(saved["last_validation"])
        self._raw_checks = [CheckSpec.model_validate(item) for item in saved.get("raw_checks", [])]

        model_dir = self.session_dir / f"v{self.version}"
        def artifact(name: str) -> str | None:
            path = model_dir / name
            return str(path) if path.is_file() else None

        self.last_artifacts = Artifacts(
            step=artifact("model.step"), stl=artifact("model.stl"), model_py=artifact("model.py"),
            params_json=artifact("params.json"), viewport_after=artifact("viewport.png"),
            log_dir=str(model_dir if model_dir.is_dir() else self.session_dir),
        )
        self.last_failed = bool(self.last_validation and not self.last_validation.passed)
        if self.last_failed and (model_dir / "stderr.log").is_file():
            self.last_error_log = (model_dir / "stderr.log").read_text(encoding="utf-8", errors="replace")[-4000:]
        if not self.last_failed:
            self.last_success_viewport = self.last_artifacts.viewport_after

        provider = ""
        meta_path = self.session_dir / "meta.json"
        if meta_path.is_file():
            provider = json.loads(meta_path.read_text(encoding="utf-8")).get("versions", {}).get("llm_provider", "")
        legacy_builder = bool(self.plan and self.plan.part in KNOWN_PARTS
            and not any(feature.op in {"sca_script", "sca_notebook"} for feature in self.plan.features)
            and (provider == "mock" or any(feature.op not in GENERIC_OPS for feature in self.plan.features)))
        self._uses_builder = saved.get("uses_builder", legacy_builder)

        if self.conversation_path.is_file():
            with self.conversation_path.open(encoding="utf-8") as history:
                for line in history:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # An interrupted last write does not prevent resuming.
                    payload = event.get("payload", {})
                    if event.get("event") == "trace":
                        self.trace_events.append(payload)
                    elif event.get("event") == "user":
                        self._last_request = payload.get("text", "")
                    elif event.get("event") == "agent" and payload.get("status") == AgentStatus.NEED_CLARIFICATION:
                        self.pending_questions = [Question.model_validate(q) for q in payload.get("questions", [])]
                    elif event.get("event") == "agent" and payload.get("status") == AgentStatus.MODEL_READY:
                        self.pending_questions = []

    # -- public ------------------------------------------------------------
    def set_llm(self, settings: Settings, llm: LLMClient | None = None) -> None:
        """Point this session at another provider/model mid-conversation.

        Slots, plans and artifacts are kept; only the model adapter (and the
        settings that feed prompts/timeouts) changes.  New sessions inherit
        the settings from the web frontend instead.
        """
        self.settings = settings
        self.llm = llm or build_llm(settings)
        self._log_event(
            "model_switch",
            {
                "provider": settings.provider,
                "model": settings.model,
                "using_mock": settings.using_mock,
                "fallback_reason": getattr(self.llm, "fallback_reason", ""),
            },
        )
        self._persist()

    def _is_new_part_request(self, text: str) -> bool:
        """Detect when the user wants a brand-new part rather than editing self.plan."""
        if self.plan is None:
            return False
        heuristic = self._heuristic_updates(text)
        new_part = heuristic.get("part_type", {}).get("value")
        if new_part and new_part != self.plan.part:
            return True
        if re.search(r"^(?:请|帮我|给我)?\s*(?:重新|另|再|新)?(?:做|画|建|生成|设计)一个", text):
            if not re.search(
                r"(在.*上|加上|加个|增加|添加|修改|改成|改为|调整|倒角|圆角|打孔|开孔|挖槽|去掉|取消)",
                text,
            ):
                return True
        return False

    def _reset_for_new_part(self) -> None:
        self.plan = None
        self._uses_builder = False
        self._raw_checks = []
        self.pending_questions = []
        self.last_validation = None
        self.last_error_log = ""
        self._clarify_turns = []
        self._last_image_spec = None
        self._reference_images = []
        self._init_slots()

    def _prepare_image_context(
        self,
        text: str,
        images: list[str | Path | tuple[str | Path, str]] | None,
    ) -> tuple[str, dict[str, Any] | None, list[dict[str, Any]]]:
        if not images:
            return text, None, []
        inputs_dir = (self.session_dir / "inputs").resolve()
        inputs_dir.mkdir(parents=True, exist_ok=True)
        saved_paths: list[Path] = []
        refs: list[dict[str, Any]] = []
        for idx, item in enumerate(images[:4], start=1):
            if isinstance(item, tuple) and len(item) == 2:
                raw_path, orig_name = item
            else:
                raw_path, orig_name = item, Path(item).name
            src = Path(raw_path)
            if not src.is_file():
                continue
            data = src.read_bytes()
            sha8 = hashlib.sha256(data).hexdigest()[:8]
            ext = src.suffix.lower() if src.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else ".png"
            # Reuse file directly if already stored under this session's inputs/ directory.
            if src.resolve().parent == inputs_dir:
                dest = src.resolve()
            else:
                dest = inputs_dir / f"img_{len(self._reference_images) + idx}_{sha8}{ext}"
                if not dest.exists():
                    dest.write_bytes(data)
            saved_paths.append(dest)
            refs.append({"path": str(dest), "name": str(orig_name or dest.name), "sha256": sha8})
        if not saved_paths:
            return text, None, []
        self._log_event("user_images", {"images": refs})
        self.set_stage("vision_extract")
        extractor = self._image_extractor or extract_features_from_images
        extracted = extractor(self.settings, saved_paths, text)
        if isinstance(extracted, dict) and extracted.get("enabled"):
            self._record_usage(
                extracted.get("usage"),
                task="vision_extract",
                model=str(extracted.get("model") or self.settings.vision_model or self.settings.model),
                latency_ms=int(extracted.get("latency_ms") or 0),
                log_event=True,
            )
            self._record_trace(
                {
                    "step": len(self.trace_events) + 1,
                    "action": "vision_extract",
                    "detail": f"{extracted.get('shape_family') or 'image'} ({len(saved_paths)} 张参考图)",
                    "ok": True,
                    "latency_ms": int(extracted.get("latency_ms") or 0),
                    "model": str(extracted.get("model") or ""),
                }
            )
            feats = "；".join(str(x) for x in (extracted.get("visual_features") or [])[:8])
            brief = str(extracted.get("modeling_brief") or "").strip()
            block = "\n\n【参考图视觉特征提取（图文联合建模）】"
            if extracted.get("shape_family"):
                block += f"\n- 识别造型类别：{extracted['shape_family']}"
            if feats:
                block += f"\n- 图片提取特征（文字未给出部分）：{feats}"
            if extracted.get("proportions"):
                block += f"\n- 比例与特征参数参考：{json.dumps(extracted['proportions'], ensure_ascii=False)}"
            if extracted.get("color_palette"):
                block += f"\n- 建议配色：{'、'.join(str(c) for c in extracted['color_palette'])}"
            if brief:
                block += f"\n- 视觉建模指令：{brief}"
            return (text + block).strip(), extracted, refs
        self._record_trace(
            {
                "step": len(self.trace_events) + 1,
                "action": "vision_extract",
                "detail": f"收到 {len(saved_paths)} 张参考图（未启用视觉模型，按文字需求继续）",
                "ok": False,
                "latency_ms": 0,
            }
        )
        return text, None, refs

    def handle(
        self,
        text: str,
        *,
        images: list[str | Path] | None = None,
    ) -> AgentResponse:
        text = text.strip()
        self._log_event("user", {"text": text, "has_images": bool(images)})
        try:
            if self.last_failed or (self.last_validation and not self.last_validation.passed):
                recovery = self._handle_failed_followup(text)
                if recovery is not None:
                    return recovery
            self._last_request = text
            effective_text, img_spec, img_refs = self._prepare_image_context(text, images)
            if img_refs:
                self._reference_images = img_refs
            if img_spec is not None:
                self._last_image_spec = img_spec

            if self.plan is not None:
                patch = parse_modification(text, self.plan.part, self.plan.params)
                if (
                    patch
                    and not images
                    and not is_baseline_infra()
                    and not _has_structural_edit_intent(text, self.plan.part)
                ):
                    return self.apply_params(patch, note=text)
                if self._is_new_part_request(text):
                    self._reset_for_new_part()
                    if img_refs:
                        self._reference_images = img_refs
                    if img_spec is not None:
                        self._last_image_spec = img_spec
                else:
                    det_conflicts = _detect_requirement_conflicts(text)
                    if det_conflicts:
                        self.state.conflicts = det_conflicts
                        questions = [Question(slot="conflict", text=c, options=[]) for c in det_conflicts[:2]]
                        self.pending_questions = questions
                        message = "检测到需求条件存在冲突，请先确认后再修改：\n" + "\n".join(f"• {c}" for c in det_conflicts[:2])
                        self._persist()
                        return self._response(AgentStatus.NEED_CLARIFICATION, message, questions=questions)
                    self.state.conflicts = []
                    if isinstance(self.llm, MockLLM) or self.settings.using_mock:
                        if self.plan.part == "mouse":
                            fields = "长度、宽度、高度、滚轮槽宽"
                        elif self.plan.part == "phone_stand":
                            fields = "支撑角度、缺口宽度、底座宽、支撑高、托唇高"
                        else:
                            fields = ", ".join(self.plan.params.keys()) or "尺寸参数"
                        return self._response(
                            AgentStatus.MODEL_READY,
                            f"当前模型已生成。本轮只支持参数修改（{fields}），请给出具体数值；或输入「做一个…」切换新零件。",
                        )
                    # A real model can handle structural edits; keep existing state
                    # as context and re-plan.
                    plan_data = self._complete_json("plan", effective_text)
                    self.plan = self._normalize_plan(self._validate_plan_payload(plan_data))
                    return self._build(self.plan)

            # Conflict guard runs before slot short-circuiting so contradictory inputs
            # are always clarified before generating invalid geometry.
            det_conflicts = _detect_requirement_conflicts(text)
            if det_conflicts:
                self.state.conflicts = det_conflicts
                questions = [Question(slot="conflict", text=c, options=[]) for c in det_conflicts[:2]]
                self.pending_questions = questions
                message = "检测到需求条件存在冲突，请确认后再生成模型：\n" + "\n".join(f"• {c}" for c in det_conflicts[:2])
                self._persist()
                return self._response(AgentStatus.NEED_CLARIFICATION, message, questions=questions)

            self.state.conflicts = []
            if effective_text and (not self._clarify_turns or self._clarify_turns[-1] != effective_text):
                self._clarify_turns.append(effective_text)
            combined_text = "\n".join(self._clarify_turns)

            # Deterministic updates first: part inference, typical sizes, and
            # short replies to the previous question.  This prevents the
            # "需要 → 还问需要 → 再问需要" loop.
            self._apply_updates(self._pending_updates(text))
            self._apply_updates(self._heuristic_updates(text))
            is_mock_mode = isinstance(self.llm, MockLLM) or self.settings.using_mock
            if self._compute_ready() and (is_mock_mode or (self._part_type() == "phone_stand" and not img_spec)):
                self.pending_questions = []
                plan_data = self._complete_json("plan", combined_text)
                self._clarify_turns = []
                self.plan = self._normalize_plan(self._validate_plan_payload(plan_data))
                return self._build(self.plan)

            data = self._complete_json("clarify", combined_text)
            updates = data.get("updates") or {}
            self._apply_updates(updates if isinstance(updates, dict) else {})
            raw_conflicts = data.get("conflicts") or []
            if isinstance(raw_conflicts, list):
                self.state.conflicts = [str(c).strip() for c in raw_conflicts if str(c).strip()]
                self._compute_ready()
            questions = []
            for item in data.get("questions") or []:
                if isinstance(item, dict) and item.get("text"):
                    questions.append(
                        Question(
                            slot=str(item.get("slot", "")),
                            text=str(item["text"]),
                            options=item.get("options") or [],
                        )
                    )
            if self.state.conflicts and not questions:
                questions.append(Question(slot="conflict", text=self.state.conflicts[0], options=[]))
            need_clarify = (
                not self._compute_ready()
                or bool(self.state.conflicts)
                or (data.get("ready_to_plan") is False and bool(questions))
            )
            if need_clarify:
                self.pending_questions = questions
                message = data.get("message") or (
                    "检测到条件存在冲突或缺失：" + "；".join(self.state.conflicts)
                    if self.state.conflicts
                    else "我需要再确认几个条件："
                )
                self._persist()
                return self._response(AgentStatus.NEED_CLARIFICATION, message, questions=questions)

            self.pending_questions = []
            plan_data = self._complete_json("plan", combined_text)
            self._clarify_turns = []
            self.plan = self._normalize_plan(self._validate_plan_payload(plan_data))
            return self._build(self.plan)
        except (CompileError, LLMError, ValueError, json.JSONDecodeError) as exc:
            self.last_failed = True
            self.last_error_log = str(exc)
            self._log_event("error", {"text": str(exc)})
            return self._response(
                AgentStatus.FAILED,
                f"处理失败：{exc}",
                questions=self._recovery_questions(),
            )
        except Exception as exc:  # defensive: keep the session alive
            self.last_failed = True
            self.last_error_log = f"{type(exc).__name__}: {exc}"
            self._log_event("error", {"text": self.last_error_log})
            return self._response(
                AgentStatus.FAILED,
                f"内部错误：{type(exc).__name__}: {exc}",
                questions=self._recovery_questions(),
            )

    def _resolve_checks(
        self,
        raw_checks: list[CheckSpec],
        params: dict[str, float],
    ) -> tuple[list[CheckSpec], list[str]]:
        checks: list[CheckSpec] = []
        dropped: list[str] = []
        for check in raw_checks:
            if not _is_measurable_check_id(check.id, params):
                dropped.append(check.id)
                continue
            resolved = check.model_copy(deep=True)
            if isinstance(resolved.expected, str):
                raw = resolved.expected.strip()
                try:
                    if raw.startswith("="):
                        resolved.expected = eval_expression(raw[1:], params)
                    elif raw.startswith("$") and raw[1:] in params:
                        resolved.expected = params[raw[1:]]
                except Exception:
                    pass
            elif resolved.id in params and not isinstance(resolved.expected, bool):
                resolved.expected = params[resolved.id]
            checks.append(resolved)
        ids = {check.id for check in checks}
        if "solid_valid" not in ids:
            checks.insert(0, CheckSpec(id="solid_valid", kind="geometry", expected=True))
        if "volume_positive" not in ids:
            checks.insert(1, CheckSpec(id="volume_positive", kind="geometry", expected=True))
        return checks, dropped

    def apply_params(self, patch: dict[str, float], note: str = "") -> AgentResponse:
        if self.plan is None:
            return self._response(AgentStatus.FAILED, "还没有模型，无法修改参数。")
        part = self.plan.part
        if not self._uses_builder and (
            part not in {"phone_stand", "mouse"}
            or (
                self.plan.features
                and (
                    self.plan.features[0].op in {"sca_script", "sca_notebook"}
                    or all(f.op in GENERIC_OPS for f in self.plan.features)
                )
            )
        ):
            clean: dict[str, float] = {}
            for key, value in patch.items():
                if key not in self.plan.params:
                    continue
                try:
                    val = float(value)
                except (TypeError, ValueError):
                    continue
                # Zero-token geometric feasibility guard for strictly positive dimensions
                k_low = key.lower()
                can_be_zero = any(
                    tok in k_low for tok in ("angle", "notch", "slot", "fillet", "chamfer", "gap", "offset", "phase")
                )
                if not can_be_zero and val <= 0.0:
                    return self._response(
                        AgentStatus.FAILED,
                        f"零 Token 参数守卫拦截：尺寸参数 {key}={val} 必须大于 0。",
                    )
                clean[key] = val
            if not clean:
                return self._response(AgentStatus.FAILED, "没有识别到可修改的参数。")
            self._record_trace(
                {
                    "step": len(self.trace_events) + 1,
                    "action": "modify_params",
                    "detail": ", ".join(f"{k}={v:g}" for k, v in clean.items()),
                    "ok": True,
                }
            )
            plan = self.plan.model_copy(deep=True)
            plan.params.update(clean)
            resolved_params = {k: float(v) for k, v in plan.params.items()}
            mapping = GENERIC_BBOX_PARAMS.get(part, {})
            dynamic_ids = set(clean) | set(mapping)
            for rc in self._raw_checks:
                if isinstance(rc.expected, str):
                    s = rc.expected.strip()
                    if s.startswith("=") or s.startswith("$"):
                        dynamic_ids.add(rc.id)
            if self._raw_checks:
                plan.checks, _ = self._resolve_checks(self._raw_checks, resolved_params)
            else:
                for check in plan.checks:
                    if check.id in clean:
                        check.expected = clean[check.id]
                    elif check.id in mapping and mapping[check.id] in resolved_params:
                        val = resolved_params[mapping[check.id]]
                        if part == "flange_plate" and check.id in {"bbox_x", "bbox_y"}:
                            val *= 2.0
                        check.expected = val
            static_dim_ids = {"bbox_x", "bbox_y", "bbox_z", "volume", "surface_area"}
            plan.checks = [
                c for c in plan.checks if not (c.id in static_dim_ids and c.id not in dynamic_ids)
            ]
            self.plan = plan
            self._log_event("modify", {"patch": clean, "note": note})
            return self._build(self.plan, skip_visual_review=True)
        if part in GENERIC_PARTS:
            allowed = ALLOWED_PATCHES_BY_PART.get(part, {})
            clean: dict[str, float] = {}
            for key, value in patch.items():
                if key not in allowed:
                    continue
                low, high = allowed[key]
                if not (low <= float(value) <= high):
                    return self._response(
                        AgentStatus.FAILED,
                        f"参数 {key}={value} 超出允许范围 [{low}, {high}]，请换一个值。",
                    )
                clean[key] = float(value)
            if not clean:
                return self._response(AgentStatus.FAILED, "没有识别到可修改的参数。")
            plan = self.plan.model_copy(deep=True)
            plan.params.update(clean)
            mapping = GENERIC_BBOX_PARAMS.get(part, {})
            for check in plan.checks:
                param = mapping.get(check.id)
                if param is None or param not in plan.params:
                    continue
                value = float(plan.params[param])
                if part == "flange_plate" and check.id in {"bbox_x", "bbox_y"}:
                    value *= 2.0
                check.expected = value
            self.plan = plan
            self._log_event("modify", {"patch": clean, "note": note})
            return self._build(self.plan)
        allowed = ALLOWED_PATCHES_BY_PART.get(part, {})
        clean: dict[str, float] = {}
        for key, value in patch.items():
            if key not in allowed:
                continue
            low, high = allowed[key]
            if not (low <= float(value) <= high):
                return self._response(
                    AgentStatus.FAILED,
                    f"参数 {key}={value} 超出允许范围 [{low}, {high}]，请换一个值。",
                )
            clean[key] = float(value)
        if not clean:
            return self._response(AgentStatus.FAILED, "没有识别到可修改的参数。")

        params = dict(self.plan.params)
        params.update(clean)
        if part == "mouse":
            features = PART_GRAPH_BUILDERS["mouse"](params).features
        else:
            features = PART_GRAPH_BUILDERS["phone_stand"](params).features
        self.plan = ModelPlan(
            part=part,
            summary=self.plan.summary,
            params=params,
            features=features,
            checks=self._sync_checks(params),
            assumptions=self.plan.assumptions,
        )
        if part == "phone_stand" and "angle" in clean:
            self.state.slots["support_angle"] = Slot(
                name="support_angle",
                value=params["angle"],
                unit="deg",
                source=SlotSource.USER,
                status=SlotStatus.CONFIRMED,
            )
            self._compute_ready()
        self._log_event("modify", {"patch": clean, "note": note})
        return self._build(self.plan)

    # -- dialogue ----------------------------------------------------------
    def _init_slots(self) -> None:
        self.state.slots = {
            "part_type": Slot(
                name="part_type", source=SlotSource.USER, status=SlotStatus.MISSING
            ),
            "device_size": Slot(
                name="device_size", unit="mm", source=SlotSource.USER, status=SlotStatus.MISSING
            ),
            "orientation": Slot(
                name="orientation", source=SlotSource.USER, status=SlotStatus.MISSING
            ),
            "support_angle": Slot(
                name="support_angle",
                value=65.0,
                unit="deg",
                source=SlotSource.AGENT,
                status=SlotStatus.SUGGESTED,
            ),
            # Charging notch is optional.  Defaulting to "no" avoids the
            # endless "需要缺口吗" loop when the user does not care.
            "charging": Slot(
                name="charging",
                value=False,
                source=SlotSource.AGENT,
                status=SlotStatus.CONFIRMED,
            ),
            "structure": Slot(
                name="structure",
                value="one-piece",
                source=SlotSource.AGENT,
                status=SlotStatus.SUGGESTED,
            ),
        }

    def _apply_updates(self, updates: dict[str, Any]) -> None:
        for name, payload in updates.items():
            if not isinstance(payload, dict):
                payload = {"value": payload}
            current = self.state.slots.get(name)
            merged = current.model_dump() if current else {"name": name}
            merged.update(payload)
            merged["name"] = name
            if merged.get("status") not in {"missing", "suggested", "confirmed", "conflicting"}:
                merged["status"] = "missing"
            if merged.get("source") not in {"user", "agent"}:
                merged["source"] = "agent"
            self.state.slots[name] = Slot(**merged)
        self._compute_ready()

    def _part_type(self) -> str:
        """Return the requested part name.

        Known parts get optimized builders; any other non-empty name is a
        custom part expressed with the generic FeatureGraph.  Do not silently
        coerce unknown names to ``phone_stand`` — that made the agent refuse
        everything outside the five built-in examples.
        """
        value = self.state.slots.get("part_type")
        if not value or value.value is None:
            return ""
        return str(value.value).strip()

    def _required_slots(self) -> tuple[str, ...]:
        part = self._part_type()
        if part == "mouse" or part in GENERIC_PARTS:
            return ("part_type",)
        if part == "phone_stand":
            return ("part_type", "device_size", "orientation", "support_angle")
        return ("part_type",)

    def _pending_updates(self, text: str) -> dict[str, Any]:
        """Handle short replies to the previous clarification questions."""
        if not self.pending_questions:
            return {}
        updates: dict[str, Any] = {}
        negative = re.search(r"(不需要|不要|不用|否|去掉|取消)", text)
        positive = None if negative else re.search(
            r"(需要|要|可以|好|行|没问题|是|对|用|采用|照你说的|按你说的|正常|随便|你定|合适)",
            text,
        )
        for question in self.pending_questions:
            slot = question.slot
            if slot == "charging":
                if negative:
                    updates["charging"] = {
                        "value": False,
                        "source": "user",
                        "status": "confirmed",
                    }
                elif positive:
                    updates["charging"] = {
                        "value": True,
                        "source": "user",
                        "status": "confirmed",
                    }
            elif slot == "support_angle":
                if positive:
                    current = self.state.slots.get("support_angle")
                    updates["support_angle"] = {
                        "value": current.value if current and current.value is not None else 65.0,
                        "unit": "deg",
                        "source": "agent",
                        "status": "confirmed",
                    }
            elif slot == "orientation":
                if "横竖" in text or "都可以" in text or "都放" in text:
                    updates["orientation"] = {
                        "value": "both",
                        "source": "user",
                        "status": "confirmed",
                    }
                elif "竖" in text:
                    updates["orientation"] = {
                        "value": "portrait",
                        "source": "user",
                        "status": "confirmed",
                    }
                elif "横" in text:
                    updates["orientation"] = {
                        "value": "landscape",
                        "source": "user",
                        "status": "confirmed",
                    }
            elif slot == "device_size":
                match = re.search(
                    r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*"
                    r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*"
                    r"(\d+(?:\.\d+)?)",
                    text,
                )
                if match:
                    updates["device_size"] = {
                        "value": [float(match.group(1)), float(match.group(2)), float(match.group(3))],
                        "unit": "mm",
                        "source": "user",
                        "status": "confirmed",
                    }
                elif positive:
                    updates["device_size"] = {
                        "value": list(DEFAULT_PHONE_SIZE),
                        "unit": "mm",
                        "source": "agent",
                        "status": "confirmed",
                    }
            elif slot == "part_type":
                if "鼠标" in text:
                    updates["part_type"] = {
                        "value": "mouse",
                        "source": "user",
                        "status": "confirmed",
                    }
                elif "支架" in text or "手机" in text:
                    updates["part_type"] = {
                        "value": "phone_stand",
                        "source": "user",
                        "status": "confirmed",
                    }
        return updates

    def _heuristic_updates(self, text: str) -> dict[str, Any]:
        """Cheap intent extraction before the LLM; keeps common cases moving."""
        updates: dict[str, Any] = {}
        if "鼠标" in text:
            updates["part_type"] = {
                "value": "mouse",
                "source": "user",
                "status": "confirmed",
            }
        elif re.search(r"(法兰|法兰盘|flange)", text):
            updates["part_type"] = {
                "value": "flange_plate",
                "source": "user",
                "status": "confirmed",
            }
        elif re.search(r"(L\s*型|角码|角铁|直角).{0,8}支架|支架.{0,8}(L\s*型|角码|角铁)", text):
            updates["part_type"] = {
                "value": "l_bracket",
                "source": "user",
                "status": "confirmed",
            }
        elif re.search(r"(收纳盒|开口盒|方盒|盒子)", text):
            updates["part_type"] = {
                "value": "open_box",
                "source": "user",
                "status": "confirmed",
            }
        elif ("手机" in text and "支架" in text) or (
            "支架" in text
            and re.search(r"(托唇|充电|插线|角度|横竖|竖放|横放)", text)
        ):
            updates["part_type"] = {
                "value": "phone_stand",
                "source": "user",
                "status": "confirmed",
            }

        part = updates.get("part_type", {}).get("value") or self._part_type()
        if part == "phone_stand":
            match = re.search(
                r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*"
                r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*"
                r"(\d+(?:\.\d+)?)",
                text,
            )
            if match:
                updates["device_size"] = {
                    "value": [float(match.group(1)), float(match.group(2)), float(match.group(3))],
                    "unit": "mm",
                    "source": "user",
                    "status": "confirmed",
                }
            if re.search(r"(横竖|竖横|都放|都可以|横放.*竖放|竖放.*横放)", text):
                updates["orientation"] = {
                    "value": "both",
                    "source": "user",
                    "status": "confirmed",
                }
            elif "竖" in text:
                updates["orientation"] = {
                    "value": "portrait",
                    "source": "user",
                    "status": "confirmed",
                }
            elif "横" in text:
                updates["orientation"] = {
                    "value": "landscape",
                    "source": "user",
                    "status": "confirmed",
                }
            angle = re.search(r"(\d+(?:\.\d+)?)\s*(?:°|度)", text)
            if angle:
                updates["support_angle"] = {
                    "value": float(angle.group(1)),
                    "unit": "deg",
                    "source": "user",
                    "status": "confirmed",
                }

        if re.search(r"(充电|插线|数据线|缺口|避让)", text):
            updates["charging"] = {
                "value": not bool(re.search(r"(不需要|不要|不用|去掉|取消)", text)),
                "source": "user",
                "status": "confirmed",
            }
        elif re.search(r"(不需要|不要).{0,4}(缺口|充电)", text):
            updates["charging"] = {
                "value": False,
                "source": "user",
                "status": "confirmed",
            }

        delegate = re.search(
            r"(正常大小|普通大小|常规|随便|你定|照你说的|按你说的|尺寸合适|都可以|默认)",
            text,
        )
        if delegate:
            if part == "phone_stand":
                updates.setdefault(
                    "device_size",
                    {
                        "value": list(DEFAULT_PHONE_SIZE),
                        "unit": "mm",
                        "source": "agent",
                        "status": "confirmed",
                    },
                )
                updates.setdefault(
                    "orientation",
                    {"value": "both", "source": "agent", "status": "confirmed"},
                )
                updates.setdefault(
                    "support_angle",
                    {"value": 65.0, "unit": "deg", "source": "agent", "status": "confirmed"},
                )
        return updates

    def _compute_ready(self) -> bool:
        missing = [
            name
            for name in self._required_slots()
            if name not in self.state.slots
            or self.state.slots[name].status != SlotStatus.CONFIRMED
            or self.state.slots[name].value is None
        ]
        self.state.missing_required = missing
        self.state.ready_to_plan = not missing and not self.state.conflicts
        return self.state.ready_to_plan

    def _resolve_params(self, raw: dict[str, Any]) -> dict[str, float]:
        """Turn ``params`` values into floats.

        Real models sometimes write ``"=19 / sqrt(3)"`` or ``"$T"`` directly in
        ``params``; resolve those in dependency order instead of failing
        Pydantic validation.
        """
        resolved: dict[str, float] = {}
        pending = dict(raw)
        for _ in range(len(pending) + 1):
            progressed = False
            for key, value in list(pending.items()):
                try:
                    if isinstance(value, bool):
                        continue
                    if isinstance(value, (int, float)):
                        resolved[key] = float(value)
                    elif isinstance(value, str):
                        text = value.strip()
                        if text.startswith("="):
                            resolved[key] = float(eval_expression(text[1:], resolved))
                        elif text.startswith("$") and text[1:] in resolved:
                            resolved[key] = float(resolved[text[1:]])
                        else:
                            resolved[key] = float(text)
                    else:
                        continue
                except Exception:
                    continue
                pending.pop(key)
                progressed = True
            if not pending or not progressed:
                break
        for key, value in pending.items():
            try:
                resolved[key] = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"参数 {key} 无法解析为数值：{value!r}")
        return resolved

    def _normalize_plan(
        self, plan: ModelPlan, fallback: ModelPlan | None = None
    ) -> ModelPlan:
        """Make an LLM plan executable: fill params, infer features, fix checks.

        For real LLMs emitting a valid generic FeatureGraph, preserve their
        geometry even when the part name matches one of the 5 presets (so users
        can request custom 8-hole flanges, ribbed brackets, etc.).  MockLLM and
        legacy op plans fall back to the deterministic builders.
        """
        raw_checks = [check.model_copy(deep=True) for check in plan.checks]
        plan = plan.model_copy(deep=True)
        plan.params = self._resolve_params(dict(plan.params))
        part = str(plan.part or "").strip() or self._part_type() or "phone_stand"
        if self._part_type() and self._part_type() in KNOWN_PARTS and not plan.features:
            part = self._part_type()

        has_sca_script = len(plan.features) == 1 and plan.features[0].op == "sca_script"
        has_sca_notebook = len(plan.features) == 1 and plan.features[0].op == "sca_notebook"
        has_generic_graph = bool(plan.features) and all(
            feature.op in GENERIC_OPS for feature in plan.features
        )
        is_mock = isinstance(self.llm, MockLLM)

        if has_sca_script or has_sca_notebook or part not in KNOWN_PARTS or (
            has_generic_graph and not is_mock
        ):
            self._uses_builder = False
            self._raw_checks = raw_checks
            return self._normalize_custom_plan(plan, part)

        self._uses_builder = True
        self._raw_checks = []
        if part in GENERIC_PARTS:
            builder = GENERIC_PLAN_BUILDERS[part]
            default = builder()
            overrides: dict[str, float] = {}
            for key, value in plan.params.items():
                if key in default.params:
                    try:
                        overrides[key] = float(value)
                    except (TypeError, ValueError):
                        continue
            built = builder(overrides)
            built.summary = plan.summary or built.summary
            if plan.assumptions:
                built.assumptions = plan.assumptions
            return built

        if part == "mouse":
            params = dict(DEFAULT_MOUSE_PARAMS)
            if fallback is not None:
                params.update(fallback.params)
            for key, value in plan.params.items():
                if key not in params:
                    continue
                try:
                    params[key] = float(value)
                except (TypeError, ValueError):
                    continue
            for key, (low, high) in MOUSE_RANGES.items():
                if key in params:
                    params[key] = min(high, max(low, float(params[key])))
            features = PART_GRAPH_BUILDERS["mouse"](params).features
            extras = [c for c in plan.checks if c.id not in CANONICAL_CHECKS]
            checks: list[CheckSpec] = list(extras)
            checks.extend(
                [
                    CheckSpec(id="solid_valid", kind="geometry", expected=True),
                    CheckSpec(id="volume_positive", kind="geometry", expected=True),
                    CheckSpec(
                        id="bbox_x",
                        kind="requirement",
                        expected=params["length"],
                        tol=0.5,
                        unit="mm",
                    ),
                    CheckSpec(
                        id="bbox_y",
                        kind="requirement",
                        expected=params["width"],
                        tol=0.5,
                        unit="mm",
                    ),
                    CheckSpec(
                        id="bbox_z",
                        kind="requirement",
                        expected=params["height"],
                        tol=0.5,
                        unit="mm",
                    ),
                ]
            )
            return ModelPlan(
                part="mouse",
                summary=plan.summary or "常见尺寸的无线鼠标外壳，顶部带滚轮槽。",
                params=params,
                features=features,
                checks=checks,
                assumptions=plan.assumptions,
            )

        params = dict(DEFAULT_STAND_PARAMS)
        if fallback is not None:
            params.update(fallback.params)
        for key, value in plan.params.items():
            if key not in params:
                continue
            try:
                params[key] = float(value)
            except (TypeError, ValueError):
                continue
        for key, (low, high) in PARAM_RANGES.items():
            if key in params:
                params[key] = min(high, max(low, float(params[key])))
        if params["notch_w"] > 0:
            params["notch_h"] = max(2.0, float(params.get("notch_h", 12.0)))

        features = PART_GRAPH_BUILDERS["phone_stand"](params).features

        extras = [c for c in plan.checks if c.id not in CANONICAL_CHECKS]
        checks = list(extras)
        checks.extend(
            [
                CheckSpec(id="solid_valid", kind="geometry", expected=True),
                CheckSpec(id="volume_positive", kind="geometry", expected=True),
                CheckSpec(
                    id="bbox_x",
                    kind="requirement",
                    expected=params["base_w"],
                    tol=0.5,
                    unit="mm",
                ),
                CheckSpec(
                    id="bbox_z",
                    kind="requirement",
                    expected=round(params["base_t"] + params["support_h"], 1),
                    tol=0.5,
                    unit="mm",
                ),
                CheckSpec(
                    id="support_angle",
                    kind="requirement",
                    expected=params["angle"],
                    tol=2.0,
                    unit="deg",
                ),
            ]
        )
        if params["notch_w"] > 0:
            checks.append(
                CheckSpec(
                    id="notch_width",
                    kind="requirement",
                    expected=params["notch_w"],
                    tol=0.5,
                    unit="mm",
                )
            )
        return ModelPlan(
            part="phone_stand",
            summary=plan.summary or "桌面手机支架：底板、后支撑、前托唇，可选充电缺口。",
            params=params,
            features=features,
            checks=checks,
            assumptions=plan.assumptions,
        )

    def _normalize_custom_plan(self, plan: ModelPlan, part: str) -> ModelPlan:
        """Keep the LLM's generic FeatureGraph and resolve check expressions."""
        features = [feature for feature in plan.features if feature.op]
        if not features:
            raise ValueError(
                f"模型没有为「{part}」生成特征图。请补充关键尺寸后重试，"
                "并确认网页右上角显示的不是 Mock（离线）模式。"
            )
        params = {k: float(v) for k, v in plan.params.items()}
        if len(features) == 1 and features[0].op == "sca_notebook":
            if not params:
                ws = str(features[0].args.get("workspace", "")).strip()
                entry = str(features[0].args.get("entry", "")).strip()
                if ws and entry and (Path(ws) / entry).is_file():
                    defaults, _ = describe_notebook_params(Path(ws) / entry)
                    for k, v in defaults.items():
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            params[k] = float(v)
        elif len(features) == 1 and features[0].op == "sca_script":
            code = str(features[0].args.get("code", ""))
            used = set(find_referenced_params(code, params))
            for check in plan.checks:
                exp = check.expected
                if isinstance(exp, str):
                    for key in params:
                        if f"${key}" in exp or re.search(rf"\b{re.escape(key)}\b", exp):
                            used.add(key)
            if used and len(used) < len(params):
                params = {k: v for k, v in params.items() if k in used}
        checks, dropped = self._resolve_checks(plan.checks, params)

        assumptions = list(plan.assumptions)
        if dropped:
            assumptions.append(
                "以下检查项目前无法自动测量，已跳过：" + ", ".join(dropped)
            )
        return ModelPlan(
            part=part,
            summary=plan.summary or f"通用特征图：{part}",
            params=params,
            features=features,
            checks=checks,
            assumptions=assumptions,
        )

    def _sync_checks(self, params: dict[str, float]) -> list[CheckSpec]:
        """Keep derived checks consistent after a deterministic parameter edit."""
        if self.plan and self.plan.part == "mouse":
            return [
                CheckSpec(id="solid_valid", kind="geometry", expected=True),
                CheckSpec(id="volume_positive", kind="geometry", expected=True),
                CheckSpec(
                    id="bbox_x",
                    kind="requirement",
                    expected=float(params["length"]),
                    tol=0.5,
                    unit="mm",
                ),
                CheckSpec(
                    id="bbox_y",
                    kind="requirement",
                    expected=float(params["width"]),
                    tol=0.5,
                    unit="mm",
                ),
                CheckSpec(
                    id="bbox_z",
                    kind="requirement",
                    expected=float(params["height"]),
                    tol=0.5,
                    unit="mm",
                ),
            ]

        checks: list[CheckSpec] = []
        source_checks = self.plan.checks if self.plan else []
        for check in source_checks:
            updated = check.model_copy(deep=True)
            if check.id == "support_angle":
                updated.expected = float(params["angle"])
            elif check.id == "notch_width":
                updated.expected = float(params["notch_w"])
            elif check.id == "bbox_x":
                updated.expected = float(params["base_w"])
            elif check.id == "bbox_z":
                updated.expected = round(
                    float(params["base_t"]) + float(params["support_h"]), 1
                )
            checks.append(updated)
        notch_w = float(params.get("notch_w", 0.0))
        if notch_w > 0 and not any(check.id == "notch_width" for check in checks):
            checks.append(
                CheckSpec(
                    id="notch_width",
                    kind="requirement",
                    expected=notch_w,
                    tol=0.5,
                    unit="mm",
                )
            )
        if notch_w <= 0:
            checks = [check for check in checks if check.id != "notch_width"]
        return checks

    def _diagnose_failure(self, report: ValidationReport) -> str:
        err = (self.last_error_log or "").lower()
        if "separated solids" in err:
            return "部分实体互不接触，布尔 union 无法合并（可改用 compound 或增加 1~2 mm 重叠）"
        if "step brep is invalid" in err:
            return "生成的几何体拓扑无效（常见于孔贴近/超出边界、自交或空实体）"
        if "fillet" in err or "chamfer" in err:
            return "倒圆角或倒角参数过大，或边集无法光滑过渡"
        if "shell" in err:
            return "抽壳壁厚与截面曲率冲突"
        if "sweep" in err or "loft" in err:
            return "放样或扫掠截面/路径自交或法向不一致"
        return "; ".join(f.message for f in report.failures[:3]) or "未知校验失败"

    def _recovery_questions(self) -> list[Question]:
        return [
            Question(
                slot="recovery",
                text="请选择下一步操作，或直接输入补充修改要求：",
                options=[
                    "继续自动修复",
                    "简化特征重试",
                    "改为多部件组合",
                    "重新描述需求",
                ],
            )
        ]

    def _handle_failed_followup(self, text: str) -> AgentResponse | None:
        t = text.strip()
        if re.search(r"(重新描述|重新开始|换个|重做)", t):
            self._reset_for_new_part()
            return self._response(
                AgentStatus.NEED_CLARIFICATION,
                "已重置当前失败方案，请重新描述零件类型和关键尺寸。",
            )
        if re.search(r"(继续|重试|再修|自动修复)", t) and not re.search(r"(简化|多部件|compound)", t):
            if isinstance(self.llm, MockLLM) or self.settings.using_mock:
                return None
            if self.plan is not None:
                repair_data = self._complete_json("repair", "请根据上次失败日志继续最小修复。")
            else:
                repair_data = self._complete_json(
                    "plan",
                    f"{self._last_request}\n上次规划/编译失败：{self.last_error_log}\n请修正表达式括号或参数后重新输出合法 ModelPlan。",
                )
            self.plan = self._normalize_plan(self._validate_plan_payload(repair_data), fallback=self.plan)
            return self._build(self.plan)
        if re.search(r"(简化|基础|去掉圆角|去掉倒角)", t):
            if isinstance(self.llm, MockLLM) or self.settings.using_mock:
                return None
            prompt = (
                f"{self._last_request}\n上一次模型生成失败（{self.last_error_log}），请简化特征图重试："
                "去掉 fillet/chamfer/复杂嵌套公式，改用基础 box/cylinder + union/cut（孔心须完全在板内）重建。"
            )
            plan_data = self._complete_json("plan", prompt)
            self.plan = self._normalize_plan(self._validate_plan_payload(plan_data), fallback=self.plan)
            return self._build(self.plan)
        if re.search(r"(多部件|compound|分体)", t):
            if isinstance(self.llm, MockLLM) or self.settings.using_mock:
                return None
            prompt = (
                f"{self._last_request}\n请将当前模型各独立零件分别建模后用 compound 组合，"
                "避免 union 分离实体报错与过长嵌套表达式。"
            )
            plan_data = self._complete_json("plan", prompt)
            self.plan = self._normalize_plan(self._validate_plan_payload(plan_data), fallback=self.plan)
            return self._build(self.plan)
        return None

    # -- build / repair ----------------------------------------------------
    def _build(self, plan: ModelPlan, *, skip_visual_review: bool = False) -> AgentResponse:
        self.repair_count = 0
        previous_viewport = self.last_success_viewport
        report: ValidationReport | None = None
        execution = None
        compile_result = None
        run_dir: Path | None = None
        best_hard_valid: dict[str, Any] | None = None
        triggered_by_steer = False

        while True:
            self.set_stage("build")
            self.version += 1
            run_dir = self.session_dir / f"v{self.version}"
            while run_dir.exists():
                self.version += 1
                run_dir = self.session_dir / f"v{self.version}"
            run_dir.mkdir(parents=True)
            (run_dir / "plan.json").write_text(
                plan.model_dump_json(indent=2), encoding="utf-8"
            )
            compile_result = compile_plan(plan, run_dir)
            is_ws = len(plan.features) == 1 and plan.features[0].op == "sca_notebook"
            exec_timeout = max(self.settings.timeout_s, 180) if is_ws else self.settings.timeout_s
            execution = execute(
                compile_result.model_py,
                run_dir,
                self.settings.project_root,
                exec_timeout,
            )
            self.set_stage("validate")
            report = validate(plan, execution, self.acceptance)
            self.last_validation = report
            stdout_text = execution.stdout or ""
            stderr_text = execution.stderr or ""
            if report.passed:
                self.last_error_log = ""
            else:
                failure_summary = "; ".join(f.message for f in report.failures if f.message)
                self.last_error_log = (
                    stderr_text[-3500:]
                    + (f"\n校验失败明细：{failure_summary}" if failure_summary else "")
                ).strip()
            (run_dir / "stdout.log").write_text(stdout_text, encoding="utf-8")
            (run_dir / "stderr.log").write_text(stderr_text, encoding="utf-8")
            (run_dir / "validation.json").write_text(
                report.model_dump_json(indent=2), encoding="utf-8"
            )
            if report.passed:
                best_hard_valid = {
                    "version": self.version,
                    "plan": plan.model_copy(deep=True),
                    "report": report,
                    "execution": execution,
                    "run_dir": run_dir,
                }
            self._log_event(
                "validation",
                {
                    "version": self.version,
                    "passed": report.passed,
                    "failures": [f.model_dump() for f in report.failures],
                },
            )
            self._record_trace(
                {
                    "step": len(self.trace_events) + 1,
                    "action": "validate",
                    "detail": (
                        f"v{self.version} 通过 ({len(report.checks)} 项)"
                        if report.passed
                        else f"v{self.version} 未通过: {report.failures[0].message if report.failures else 'failed'}"
                    ),
                    "ok": report.passed,
                    "latency_ms": report.runtime_ms,
                }
            )
            if (
                report.passed
                and not skip_visual_review
                and run_dir is not None
                and not isinstance(self.llm, MockLLM)
                and is_vision_configured(self.settings)
            ):
                self.set_stage("visual_review")
                review_img = run_dir / "views_4panel.png"
                if not review_img.exists():
                    review_img = run_dir / "viewport.png"
                try:
                    vrev = review_render_with_vlm(
                        self.settings,
                        review_img,
                        self._last_request,
                        plan.summary,
                    )
                    if vrev.get("enabled"):
                        self._record_trace(
                            {
                                "step": len(self.trace_events) + 1,
                                "action": "visual_review",
                                "detail": vrev.get("summary") or ("通过" if vrev.get("ok") else "未通过"),
                                "ok": bool(vrev.get("ok", True)),
                                "latency_ms": vrev.get("latency_ms", 0),
                                "model": vrev.get("model", ""),
                            }
                        )
                        if not vrev.get("ok", True) and self.repair_count < self.settings.max_repairs:
                            issues_txt = "; ".join(vrev.get("issues") or [])
                            hint_txt = vrev.get("fix_hint") or vrev.get("summary") or ""
                            self.last_error_log = f"视觉审图未通过：{issues_txt}\n修改建议：{hint_txt}".strip()
                            report = ValidationReport(
                                passed=False,
                                checks=report.checks,
                                failures=report.failures,
                                suggested_fix=hint_txt or "视觉审图发现造型/装配异常",
                                runtime_ms=report.runtime_ms,
                            )
                            self.last_validation = report
                except Exception:
                    pass
            if report.passed and not skip_visual_review and not isinstance(self.llm, MockLLM):
                late_notes = self.consume_steering()
                if late_notes and self.repair_count < self.settings.max_repairs:
                    triggered_by_steer = True
                    self._record_trace(
                        {
                            "step": len(self.trace_events) + 1,
                            "action": "steer_applied",
                            "detail": "构建完成前采纳用户补充意见: " + " | ".join(late_notes)[:140],
                            "ok": True,
                        }
                    )
                    self.last_error_log = (
                        "用户中途补充的改进意见（最高优先级，请立即修改模型）：\n"
                        + "\n".join(f"- {n}" for n in late_notes)
                    )
                    report = ValidationReport(
                        passed=False,
                        checks=report.checks,
                        failures=report.failures,
                        suggested_fix=self.last_error_log,
                        runtime_ms=report.runtime_ms,
                    )
                    self.last_validation = report
            if report.passed or self.repair_count >= self.settings.max_repairs:
                break
            self.repair_count += 1
            self._record_trace(
                {
                    "step": len(self.trace_events) + 1,
                    "action": "repair",
                    "detail": f"触发第 {self.repair_count} 次自动修复",
                    "ok": True,
                }
            )
            repair_data = self._complete_json("repair", "")
            plan = self._normalize_plan(
                self._validate_plan_payload(repair_data), fallback=plan
            )
            self.plan = plan

        if not report.passed and best_hard_valid is not None and not triggered_by_steer:
            self.version = best_hard_valid["version"]
            plan = best_hard_valid["plan"]
            self.plan = plan
            report = best_hard_valid["report"]
            self.last_validation = report
            execution = best_hard_valid["execution"]
            run_dir = best_hard_valid["run_dir"]
            self.last_error_log = ""
            self._record_trace(
                {
                    "step": len(self.trace_events) + 1,
                    "action": "fallback_valid",
                    "detail": f"视觉微调修复未通过硬校验，自动回退至已通过几何校验的 v{self.version}",
                    "ok": True,
                }
            )

        artifacts = Artifacts(
            step=execution.artifacts.step if execution else None,
            stl=execution.artifacts.stl if execution else None,
            model_py=execution.artifacts.model_py if execution else None,
            params_json=execution.artifacts.params_json if execution else None,
            viewport_before=previous_viewport,
            viewport_after=execution.artifacts.viewport_after if execution else None,
            log_dir=str(run_dir) if run_dir else str(self.session_dir),
        )
        self.last_artifacts = artifacts
        if report.passed and artifacts.viewport_after:
            self.last_success_viewport = artifacts.viewport_after
        self._persist()

        shutil.rmtree(self.session_dir / "live", ignore_errors=True)
        if report.passed:
            self.last_failed = False
            message = (
                f"模型已生成并通过校验（v{self.version}）。"
                f"STEP: {artifacts.step}；截图: {artifacts.viewport_after}"
            )
            if self.repair_count:
                message += f"；修复 {self.repair_count} 次后通过"
            return self._response(AgentStatus.MODEL_READY, message, artifacts=artifacts)
        self.last_failed = True
        diagnosis = self._diagnose_failure(report)
        return self._response(
            AgentStatus.FAILED,
            f"模型生成失败（v{self.version}，重试 {self.repair_count} 次）：{diagnosis}",
            questions=self._recovery_questions(),
            artifacts=artifacts,
        )

    # -- LLM plumbing ------------------------------------------------------
    def _validate_plan_payload(self, plan_data: dict[str, Any]) -> ModelPlan:
        """Accept SimpleCADAPI script (`code`), workspace (`entry`), or FeatureGraph (`features`)."""
        payload = dict(plan_data)
        code = payload.pop("code", None)
        entry = payload.pop("workspace_entry", None) or payload.pop("entry", None)
        if isinstance(code, str) and code.strip() and not payload.get("features"):
            payload["features"] = [
                {
                    "id": "sca_model",
                    "op": "sca_script",
                    "args": {"code": code},
                    "note": "SimpleCADAPI 参数化脚本",
                }
            ]
        elif isinstance(entry, str) and entry.strip() and not payload.get("features"):
            payload["features"] = [
                {
                    "id": "sca_notebook",
                    "op": "sca_notebook",
                    "args": {
                        "entry": entry.strip(),
                        "workspace": str((self.session_dir / "workspace").resolve()),
                    },
                    "note": f"SimpleCADAPI Marimo 工作区入口 ({entry.strip()})",
                }
            ]
        return ModelPlan.model_validate(payload)

    def _use_sca_native_prompt(self, task: str) -> bool:
        if task not in {"plan", "repair"}:
            return False
        if isinstance(self.llm, MockLLM) or self.settings.using_mock:
            return False
        return True

    def _prompt(self, task: str) -> str:
        if self._use_sca_native_prompt(task):
            sca_path = self.settings.project_root / "cadagent" / "prompts" / f"sca_{task}_v1.md"
            if sca_path.exists():
                return sca_path.read_text(encoding="utf-8")
        path = self.settings.project_root / "cadagent" / "prompts" / f"{task}_v1.md"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return f"Return a JSON object for the {task} step."

    def _messages(self, task: str, text: str) -> list[dict[str, str]]:
        context = self._context(text)
        system_content = self._prompt(task)
        if self._use_sca_native_prompt(task):
            current_code = ""
            if self.plan and self.plan.features and self.plan.features[0].op == "sca_script":
                current_code = str(self.plan.features[0].args.get("code", ""))
            baseline = is_baseline_infra()
            skill_batch = (
                load_all_teacher_skills(max_chars=18000)
                if baseline
                else load_teacher_skill_batch(
                    f"{self._last_request}\n{text}",
                    task=task,
                    error_log=self.last_error_log,
                )
            )
            if skill_batch:
                system_content += "\n\n## SimpleCADAPI 官方 Skill 规范（直读自 simplecadapi 包）\n\n" + skill_batch
            docs = retrieve_api_docs(
                f"{self._last_request}\n{text}",
                error_log=self.last_error_log,
                code=current_code,
                max_entries=36 if baseline else 14,
            )
            if docs:
                system_content += "\n\n## 已验证的 SimpleCADAPI 参考签名（Rule R13）\n\n" + docs
            if not baseline:
                pb_id, pb_body = match_design_playbook(f"{self._last_request}\n{text}", self._part_type())
                if pb_body:
                    system_content += f"\n\n## 自动领域工程设计蓝图（{pb_id}，无需用户手写专业提示词）\n\n{pb_body}"
        return [
            {
                "role": "system",
                "content": system_content
                + "\n\n当前状态（JSON）：\n"
                + json.dumps(context, ensure_ascii=False, indent=2),
            },
            {"role": "user", "content": text},
        ]

    @contextmanager
    def track_operation(self, operation_id: str | None, stage: str) -> Iterator[None]:
        ws_dir = self.session_dir / "workspace"
        seeded_files: dict[str, dict[str, Any]] = {}
        if stage == "received":
            shutil.rmtree(self.session_dir / "live", ignore_errors=True)
            if ws_dir.exists():
                try:
                    for item in list_workspace_files(ws_dir):
                        p = str(item.get("path") or "")
                        if p:
                            seeded_files[p] = {
                                "path": p,
                                "kind": str(item.get("kind") or ("assembly" if Path(p).name == "product.py" else "module")),
                                "size": int(item.get("size") or 0),
                                "status": "existing",
                                "updated_at": datetime.now().isoformat(timespec="seconds"),
                            }
                except Exception:
                    pass
        with self._progress_lock:
            self._operation_id = operation_id
            self._stage = stage
            self._op_started_at = time.perf_counter()
            self._thinking_text = ""
            self._stream_chars = 0
            self._steer_queue.clear()
            self._steer_history.clear()
            self._live_workspace = seeded_files
            self._live_code_file = ""
            self._live_code_text = ""
            self._live_preview_rev = 0
            self._live_parts = []
        try:
            yield
        finally:
            with self._progress_lock:
                self._stage = None
                self._op_started_at = None

    def set_stage(self, stage: str | None) -> None:
        with self._progress_lock:
            self._stage = stage

    def queue_steering(self, text: str) -> dict[str, Any]:
        """Queue mid-run user improvement feedback without waiting on ``self.lock``."""
        msg = (text or "").strip()
        if not msg:
            raise ValueError("empty steering message")
        entry = {
            "id": uuid.uuid4().hex[:8],
            "text": msg,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "applied": False,
        }
        with self._progress_lock:
            if self._operation_id is None or self._stage is None:
                raise RuntimeError("当前没有正在执行的建模任务。")
            self._steer_queue.append(entry)
            self._steer_history.append(entry)
            self.trace_events.append(
                {
                    "ts": datetime.now().isoformat(timespec="milliseconds"),
                    "version": self.version,
                    "step": len(self.trace_events) + 1,
                    "action": "user_steer",
                    "detail": msg[:160],
                    "ok": True,
                    "latency_ms": 0,
                }
            )
        self._log_event("user_steer", entry)
        return dict(entry)

    def consume_steering(self) -> list[str]:
        """Atomically pop all queued user steering messages and mark them applied."""
        with self._progress_lock:
            if not self._steer_queue:
                return []
            popped = list(self._steer_queue)
            self._steer_queue.clear()
            popped_ids = {item["id"] for item in popped}
            for item in self._steer_history:
                if item.get("id") in popped_ids:
                    item["applied"] = True
            return [str(item["text"]) for item in popped]

    def update_live_workspace(self, event: dict[str, Any]) -> None:
        """Record live workspace file writes, notebook run states, and incremental GLB updates."""
        with self._progress_lock:
            path = str(event.get("path") or "").strip()
            if path:
                cur = dict(self._live_workspace.get(path) or {"path": path})
                for key in ("kind", "size", "status", "volume", "part_count", "error"):
                    if key in event and event[key] is not None:
                        cur[key] = event[key]
                cur["path"] = path
                cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
                self._live_workspace[path] = cur
            if event.get("content") is not None and path:
                self._live_code_file = path
                self._live_code_text = str(event["content"])
            if event.get("live_preview_updated"):
                self._live_preview_rev += 1
                self._live_parts = list(event.get("live_parts") or [])

    def _on_llm_stream(self, kind: str, chunk: str) -> None:
        with self._progress_lock:
            self._stream_chars += len(chunk)
            if kind == "thinking":
                self._thinking_text = (self._thinking_text + chunk)[-4000:]

    def read_progress(self) -> dict[str, Any]:
        # The request producing this trace owns the model lock until it returns.
        with self._progress_lock:
            elapsed_ms = int((time.perf_counter() - self._op_started_at) * 1000) if self._op_started_at else 0
            live_files = sorted(
                (dict(v) for v in self._live_workspace.values()),
                key=lambda item: (
                    1 if (item.get("kind") == "assembly" or Path(str(item.get("path", ""))).name == "product.py") else 0,
                    str(item.get("path", "")),
                ),
            )
            return {
                "operation_id": self._operation_id,
                "stage": self._stage,
                "elapsed_ms": elapsed_ms,
                "thinking": self._thinking_text[-1200:],
                "stream_chars": self._stream_chars,
                "trace": self.trace_events[-50:],
                "live_workspace_files": live_files,
                "live_code_file": self._live_code_file,
                "live_code": self._live_code_text[-16000:],
                "live_preview_rev": self._live_preview_rev,
                "live_parts": list(self._live_parts),
                "steering_messages": [dict(x) for x in self._steer_history],
            }

    def _record_trace(self, event: dict[str, Any]) -> None:
        item = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "version": self.version,
            **event,
        }
        with self._progress_lock:
            self.trace_events.append(item)
        self._log_event("trace", item)

    def _record_usage(
        self,
        usage: dict[str, Any] | None,
        *,
        task: str,
        model: str,
        latency_ms: int,
        harness: str = "",
        log_event: bool = False,
    ) -> dict[str, int]:
        raw = usage if isinstance(usage, dict) else {}
        inp = int(raw.get("input_tokens") or raw.get("prompt_tokens") or 0)
        out = int(raw.get("output_tokens") or raw.get("completion_tokens") or 0)
        tot = int(raw.get("total_tokens") or (inp + out))
        reqs = int(raw.get("requests") or (1 if (inp or out or tot) else 0))
        norm = {
            "requests": reqs,
            "input_tokens": inp,
            "output_tokens": out,
            "total_tokens": tot,
        }
        self.token_usage["requests"] += reqs
        self.token_usage["input_tokens"] += inp
        self.token_usage["output_tokens"] += out
        self.token_usage["total_tokens"] += tot
        if log_event:
            self._log_event(
                "llm",
                {
                    "task": task,
                    "model": model,
                    "harness": harness,
                    "latency_ms": latency_ms,
                    "usage": norm,
                },
            )
        return norm

    def _single_json_call(
        self,
        messages: list[dict[str, str]],
        task: str,
        text: str,
        *,
        tools: list[dict[str, Any]] | None = None,
        pending_actions: deque[tuple[dict[str, Any], dict[str, Any]]] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if pending_actions:
            last_msg = str((messages[-1] if messages else {}).get("content") or "")
            if any(tok in last_msg for tok in ("失败", "警告", "错误", "Traceback")):
                pending_actions.clear()
            else:
                q_payload, q_meta = pending_actions.popleft()
                return q_payload, {**q_meta, "queued": True}

        client: LLMClient = self.llm
        if task == "clarify" and self.settings.clarify_provider and isinstance(
            self.llm, (OpenAICompatClient, CodexCLIClient)
        ):
            client = build_llm(self.settings.for_task("clarify"))

        last_error: Exception | None = None
        cur_messages = list(messages)
        for _ in range(2):
            with self._progress_lock:
                self._thinking_text = ""
                self._stream_chars = 0
            if isinstance(client, OpenAICompatClient):
                result = client.complete(
                    cur_messages,
                    task=task,
                    context=self._context(text),
                    temperature=self.settings.temperature,
                    on_stream=self._on_llm_stream,
                    tools=tools,
                )
            else:
                result = client.complete(
                    cur_messages,
                    task=task,
                    context=self._context(text),
                    temperature=self.settings.temperature,
                )
            norm_usage = self._record_usage(
                result.usage,
                task=task,
                model=result.model,
                latency_ms=result.latency_ms,
                log_event=False,
            )
            self._log_event(
                "llm",
                {
                    "task": task,
                    "model": result.model,
                    "latency_ms": result.latency_ms,
                    "usage": norm_usage,
                    "raw": (result.text or json.dumps(result.tool_calls, ensure_ascii=False))[:4000],
                },
            )
            meta = {
                "model": result.model,
                "latency_ms": result.latency_ms,
            }
            if result.tool_calls:
                actions: list[tuple[dict[str, Any], dict[str, Any]]] = []
                for tc in result.tool_calls:
                    args = tc.get("arguments")
                    item = {"action": tc.get("name", ""), **(args if isinstance(args, dict) else {})}
                    actions.append((item, meta))
                if pending_actions is not None and len(actions) > 1:
                    pending_actions.extend(actions[1:])
                return actions[0]
            try:
                return parse_json(result.text), meta
            except Exception as exc:
                last_error = exc
                cur_messages = cur_messages + [
                    {"role": "assistant", "content": result.text[:4000]},
                    {
                        "role": "user",
                        "content": "上面的输出不是合法 JSON 对象。只输出一个合法 JSON 对象，不要代码围栏或解释。",
                    },
                ]
        raise ValueError(f"LLM 未返回合法 JSON: {last_error}")

    def _complete_json(self, task: str, text: str) -> dict[str, Any]:
        self.set_stage(task)
        messages = self._messages(task, text)
        if self._use_sca_native_prompt(task):
            need_probe = (
                task == "plan"
                and isinstance(self.llm, (OpenAICompatClient, CodexCLIClient))
                and bool(_COMPLEX_REQUEST_RE.search(f"{self._last_request}\n{text}\n{self._part_type()}"))
            )
            visual_fn = (
                (lambda img_path, desc: review_render_with_vlm(self.settings, img_path, self._last_request, desc))
                if is_vision_configured(self.settings)
                else None
            )
            preferred_entry = ""
            min_part_families = 0
            if task == "repair" and self.plan and self.plan.features and self.plan.features[0].op == "sca_notebook":
                cand_entry = str(self.plan.features[0].args.get("entry") or "product.py")
                preferred_entry = cand_entry if not is_scratch_notebook_name(cand_entry) else "product.py"
                prev_metrics_p = self.session_dir / f"v{self.version}" / "metrics.json"
                if prev_metrics_p.is_file():
                    try:
                        prev_m = json.loads(prev_metrics_p.read_text(encoding="utf-8"))
                        prev_fams = count_part_families([str(pt.get("id") or "") for pt in (prev_m.get("parts") or [])])
                        if prev_fams >= 5:
                            min_part_families = max(3, prev_fams // 2)
                    except Exception:
                        pass
            if isinstance(self.llm, OpenAICompatClient) and is_agents_sdk_available():
                raw_turns = os.environ.get("CADAGENT_HARNESS_MAX_TURNS", "48").strip()
                try:
                    harness_max_turns = max(12, min(80, int(raw_turns)))
                except ValueError:
                    harness_max_turns = 48
                if task == "repair":
                    harness_max_turns = min(harness_max_turns, 24)
                return run_openai_agents_harness(
                    settings=self.settings,
                    system_instructions=messages[0]["content"],
                    user_prompt=messages[1]["content"],
                    workspace_dir=self.session_dir / "workspace",
                    probe_root=self.session_dir / f"probes_v{self.version + 1}",
                    project_root=self.settings.project_root,
                    timeout_s=self.settings.timeout_s,
                    max_turns=harness_max_turns,
                    on_trace=self._record_trace,
                    on_stage=lambda stage: self.set_stage(stage or task),
                    on_stream=self._on_llm_stream,
                    on_usage=lambda info: self._record_usage(
                        info.get("usage"),
                        task=task,
                        model=str(info.get("model") or self.settings.model),
                        latency_ms=int(info.get("latency_ms") or 0),
                        harness=str(info.get("harness") or "openai-agents"),
                        log_event=True,
                    ),
                    visual_review_fn=visual_fn,
                    consume_steering_fn=self.consume_steering,
                    on_live_update=self.update_live_workspace,
                    live_preview_dir=self.session_dir / "live",
                    preferred_entry=preferred_entry,
                    min_part_families=min_part_families,
                )
            pending_actions: deque[tuple[dict[str, Any], dict[str, Any]]] = deque()
            tools = HARNESS_TOOL_SCHEMAS if isinstance(self.llm, OpenAICompatClient) else None
            return run_sca_harness(
                llm_complete=lambda msgs: self._single_json_call(
                    msgs, task, text, tools=tools, pending_actions=pending_actions
                ),
                initial_messages=messages,
                probe_root=self.session_dir / f"probes_v{self.version + 1}",
                project_root=self.settings.project_root,
                timeout_s=self.settings.timeout_s,
                workspace_dir=self.session_dir / "workspace",
                on_trace=self._record_trace,
                on_stage=lambda stage: self.set_stage(stage or task),
                require_probe=need_probe,
                visual_review_fn=visual_fn,
                consume_steering_fn=self.consume_steering,
                on_live_update=self.update_live_workspace,
                live_preview_dir=self.session_dir / "live",
                preferred_entry=preferred_entry,
                min_part_families=min_part_families,
            )
        payload, meta = self._single_json_call(messages, task, text)
        self._record_trace(
            {
                "step": len(self.trace_events) + 1,
                "action": task,
                "detail": str(payload.get("part") or meta.get("model") or task),
                "ok": True,
                "latency_ms": meta.get("latency_ms", 0),
                "model": meta.get("model", ""),
            }
        )
        return payload

    def _context(self, user_text: str = "") -> dict[str, Any]:
        ws_dir = self.session_dir / "workspace"
        ctx: dict[str, Any] = {
            "user_text": user_text,
            "slots": {
                name: slot.model_dump(mode="json") for name, slot in self.state.slots.items()
            },
            "plan": self.plan.model_dump(mode="json") if self.plan else None,
            "workspace_files": list_workspace_files(ws_dir) if ws_dir.exists() else [],
            "validation": self.last_validation.model_dump(mode="json") if self.last_validation else None,
            "error_log": self.last_error_log,
            "version": self.version,
        }
        if self._last_image_spec is not None:
            ctx["reference_images"] = {
                k: v for k, v in self._last_image_spec.items() if k != "usage"
            }
        return ctx

    # -- response / logging ------------------------------------------------
    def _run_id(self) -> str:
        return f"{self.session_id}-v{self.version}"

    def _response(
        self,
        status: AgentStatus,
        message: str,
        *,
        questions: list[Question] | None = None,
        artifacts: Artifacts | None = None,
    ) -> AgentResponse:
        response = AgentResponse(
            status=status,
            message=message,
            questions=questions or [],
            slots=self.state.slots,
            plan=self.plan,
            validation=self.last_validation,
            artifacts=artifacts or self.last_artifacts,
            run_id=self._run_id(),
            version=self.version,
            repair_count=self.repair_count,
        )
        self._log_event(
            "agent",
            {
                "status": status.value,
                "text": message,
                "questions": [q.model_dump() for q in response.questions],
                "run_id": response.run_id,
            },
        )
        return response

    def _persist(self) -> None:
        session = {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "state": self.state.model_dump(mode="json"),
            "plan": self.plan.model_dump(mode="json") if self.plan else None,
            "version": self.version,
            "repair_count": self.repair_count,
            "artifacts": self.last_artifacts.model_dump(mode="json"),
            "last_validation": self.last_validation.model_dump(mode="json") if self.last_validation else None,
            "uses_builder": self._uses_builder,
            "raw_checks": [check.model_dump(mode="json") for check in self._raw_checks],
        }
        checkpoint = self.session_dir / "session.json"
        draft = checkpoint.with_suffix(".tmp")
        draft.write_text(
            json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        draft.replace(checkpoint)
        sca_mode = "none"
        sca_entry = ""
        if self.plan and self.plan.features:
            first_op = self.plan.features[0].op
            if first_op == "sca_notebook":
                sca_mode = "marimo_workspace"
                sca_entry = str(self.plan.features[0].args.get("entry") or "")
            elif first_op == "sca_script":
                sca_mode = "sca_script"
            else:
                sca_mode = "feature_graph"

        meta = {
            "run_id": self._run_id(),
            "started_at": self.started_at,
            "versions": self.settings.versions().model_dump(mode="json"),
            "sca_invocation": {
                "mode": sca_mode,
                "entry": sca_entry,
                "harness": (
                    "openai-agents"
                    if isinstance(self.llm, OpenAICompatClient) and is_agents_sdk_available()
                    else ("legacy-harness" if not isinstance(self.llm, MockLLM) else "mock-deterministic")
                ),
                "runner": "run_and_export_notebook" if sca_mode == "marimo_workspace" else "cadlib.ops.export_model",
            },
            "infra_mode": "baseline" if is_baseline_infra() else "optimized",
            "token_usage": dict(self.token_usage),
            "status": self.state.ready_to_plan,
            "repair_count": self.repair_count,
        }
        (self.session_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _log_event(self, event: str, payload: dict[str, Any]) -> None:
        safe_payload = dict(payload) if isinstance(payload, dict) else {"value": payload}
        if event == "llm" and isinstance(safe_payload.get("raw"), str) and len(safe_payload["raw"]) > 1200:
            raw_text = safe_payload["raw"]
            safe_payload["raw"] = raw_text[:1200] + f"... [truncated {len(raw_text) - 1200} chars]"
        record = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "event": event,
            "payload": safe_payload,
        }
        with self._log_lock:
            with self.conversation_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            if event in {"user", "agent", "modify", "user_images"}:
                self._sync_chat_json(event, record["ts"], safe_payload)

    def _sync_chat_json(self, event: str, ts_raw: str, payload: dict[str, Any]) -> None:
        """Maintain a compact, human-readable chat.json alongside conversation.jsonl."""
        chat_path = self.session_dir / "chat.json"
        try:
            epoch_ms = int(datetime.fromisoformat(ts_raw).timestamp() * 1000)
        except ValueError:
            epoch_ms = int(time.time() * 1000)
        data: dict[str, Any] = {
            "schema": "cadagent-chat-v1",
            "id": self.session_id,
            "updated_at": epoch_ms,
            "part": self._part_type() or "",
            "version": int(self.version or 0),
            "llm_model": getattr(self.settings, "model", ""),
            "messages": [],
        }
        if chat_path.is_file():
            try:
                loaded = json.loads(chat_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("messages"), list):
                    data.update(loaded)
            except Exception:
                pass
        messages: list[dict[str, Any]] = list(data.get("messages") or [])
        if event == "user_images" and isinstance(payload.get("images"), list):
            img_refs = [
                {
                    "name": str(item.get("name") or Path(str(item.get("path") or "")).name),
                    "file": Path(str(item.get("path") or "")).name,
                }
                for item in payload["images"]
                if isinstance(item, dict) and item.get("path")
            ]
            if img_refs:
                for msg in reversed(messages):
                    if msg.get("role") == "user":
                        msg["images"] = img_refs
                        break
        elif event == "modify" and isinstance(payload.get("patch"), dict):
            changes = [
                f"{k}={v}"
                for k, v in payload["patch"].items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            if changes:
                messages.append(
                    {
                        "role": "user",
                        "text": f"调整参数 {'、'.join(changes)}",
                        "error": False,
                        "time": epoch_ms,
                    }
                )
        elif event in {"user", "agent"}:
            text = payload.get("text")
            if isinstance(text, str) and text.strip():
                if event == "agent":
                    text = re.sub(
                        r"\s*STEP:\s+[^\n]*?model\.step；截图:\s+[^\n]*?viewport\.png",
                        "",
                        text,
                    )
                    questions = [
                        q.get("text") or q.get("prompt")
                        for q in (payload.get("questions") or [])
                        if isinstance(q, dict) and isinstance(q.get("text") or q.get("prompt"), str)
                    ]
                    if questions:
                        text += "\n" + "\n".join(f"• {q}" for q in questions)
                error = payload.get("status") == "failed"
                if not (messages and messages[-1].get("role") == event and messages[-1].get("text") == text):
                    messages.append({"role": event, "text": text, "error": bool(error), "time": epoch_ms})
        data["messages"] = messages
        data["updated_at"] = epoch_ms
        data["part"] = self._part_type() or data.get("part") or ""
        data["version"] = int(self.version or 0)
        data["llm_model"] = getattr(self.settings, "model", "") or data.get("llm_model") or ""
        try:
            tmp = chat_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(chat_path)
        except OSError:
            pass
