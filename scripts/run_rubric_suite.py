"""Run real-LLM rubric verification experiments sequentially (E1, E2, E3, B1).

All outputs are persisted under ``runs/`` and summarized in ``benchmarks/rubric_results.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cadagent.config import load_settings
from cadagent.llm import build_llm
from cadagent.schemas import AgentStatus
from cadagent.studio_versions import StudioSession


def _make_vision_inputs(out_dir: Path) -> tuple[Path, Path]:
    from PIL import Image, ImageDraw

    out_dir.mkdir(parents=True, exist_ok=True)
    img_a = out_dir / "img_a_round_2holes.png"
    img_b = out_dir / "img_b_rect_4holes_boss.png"

    # Image A: Circular flange disc with 2 symmetric left/right through-holes
    a = Image.new("RGB", (640, 480), (245, 247, 250))
    da = ImageDraw.Draw(a)
    da.ellipse((160, 80, 480, 400), fill=(180, 192, 206), outline=(30, 50, 75), width=5)
    # 2 symmetric through holes (white background showing through)
    da.ellipse((215, 210, 275, 270), fill=(245, 247, 250), outline=(30, 50, 75), width=4)
    da.ellipse((365, 210, 425, 270), fill=(245, 247, 250), outline=(30, 50, 75), width=4)
    da.line((130, 240, 510, 240), fill=(120, 130, 145), width=1)
    da.line((320, 50, 320, 430), fill=(120, 130, 145), width=1)
    a.save(img_a)

    # Image B: Rounded rectangular mounting plate with 4 corner through-holes + central raised circular boss
    b = Image.new("RGB", (640, 480), (245, 247, 250))
    db = ImageDraw.Draw(b)
    db.rounded_rectangle((150, 95, 490, 385), radius=34, fill=(180, 192, 206), outline=(30, 50, 75), width=5)
    for cx, cy in [(205, 150), (435, 150), (205, 330), (435, 330)]:
        db.ellipse((cx - 20, cy - 20, cx + 20, cy + 20), fill=(245, 247, 250), outline=(30, 50, 75), width=4)
    # Central raised cylindrical boss (darker shaded circle with highlight ring)
    db.ellipse((265, 185, 375, 295), fill=(115, 145, 178), outline=(20, 40, 70), width=5)
    db.ellipse((282, 202, 358, 278), fill=(138, 168, 200), outline=(20, 40, 70), width=2)
    db.text((275, 405), "4 corner holes + center boss", fill=(40, 55, 75))
    b.save(img_b)
    return img_a, img_b


def _read_metrics(session: StudioSession, version: int) -> dict[str, Any]:
    mf = session.session_dir / f"v{version}" / "metrics.json"
    if not mf.is_file():
        return {}
    return json.loads(mf.read_text(encoding="utf-8"))


def _read_validation(session: StudioSession, version: int) -> dict[str, Any]:
    vf = session.session_dir / f"v{version}" / "validation.json"
    if not vf.is_file():
        return {}
    return json.loads(vf.read_text(encoding="utf-8"))


def _compact_version(session: StudioSession, version: int) -> dict[str, Any]:
    m = _read_metrics(session, version)
    v = _read_validation(session, version)
    brep = m.get("brep_features") or {}
    return {
        "version": version,
        "validation_passed": bool(v.get("passed")),
        "runtime_ms": v.get("runtime_ms"),
        "volume": round(float(m.get("volume") or 0.0), 2),
        "bbox": [round(float(x), 3) for x in (m.get("bbox") or [])],
        "through_hole_count": brep.get("through_hole_count"),
        "blind_hole_count": brep.get("blind_hole_count"),
        "parts": [p.get("id") for p in (m.get("parts") or [])],
        "failures": v.get("failures") or [],
    }


def _update_results(key: str, payload: dict[str, Any]) -> None:
    out_p = PROJECT_ROOT / "benchmarks" / "rubric_results.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(out_p.read_text(encoding="utf-8")) if out_p.is_file() else {}
    data[key] = payload
    out_p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_e1() -> dict[str, Any]:
    """E1: Conflict clarification -> valid through-hole plate -> multi-turn add 4 blind holes."""
    settings = load_settings()
    llm = build_llm(settings)
    session = StudioSession(settings=settings, llm=llm)
    print(f"=== E1 session={session.session_id} ===", flush=True)

    t0 = time.perf_counter()
    r1 = session.handle("做一个 50x50x12mm 的方形安装板，中心打一个直径 68mm 的贯穿通孔")
    print(f"[E1-T1] status={r1.status.value} msg={r1.message[:180]}", flush=True)

    r2 = session.handle("改成 100x100x16mm 的方形安装板，中心打一个直径 30mm 的贯穿通孔")
    print(f"[E1-T2] status={r2.status.value} v={session.version} msg={r2.message[:180]}", flush=True)

    v1_info = _compact_version(session, session.version) if session.version >= 1 else {}
    r3 = None
    v2_info = {}
    if r2.status == AgentStatus.MODEL_READY:
        v1_num = session.version
        r3 = session.handle(
            "保留 100x100x16mm 外形和中心 30mm 通孔不变，在四角距边缘 15mm 处各增加一个直径 8mm、深 8mm 保留底面的盲孔"
        )
        print(f"[E1-T3] status={r3.status.value} v={session.version} msg={r3.message[:180]}", flush=True)
        v2_info = _compact_version(session, session.version) if session.version > v1_num else {}

    res = {
        "case": "E1_clarify_holes_multiturn",
        "session_id": session.session_id,
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "t1_status": r1.status.value,
        "t1_message": r1.message,
        "t2_status": r2.status.value,
        "t3_status": r3.status.value if r3 else "skipped",
        "v_through": v1_info,
        "v_through_plus_blind": v2_info,
        "token_usage": dict(session.token_usage),
    }
    _update_results("E1", res)
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return res


def run_e2() -> dict[str, Any]:
    """E2: Coupled coaxial shaft + flanged bushing assembly (10-point complexity tier)."""
    settings = load_settings()
    llm = build_llm(settings)
    session = StudioSession(settings=settings, llm=llm)
    print(f"=== E2 session={session.session_id} ===", flush=True)

    t0 = time.perf_counter()
    prompt = (
        "做一个阶梯轴与法兰轴套同轴配合的双零件装配体（使用 Marimo 工作区拆为 shaft.py、bushing.py、product.py），"
        "必须暴露参数 shaft_d=20.0、clearance=0.4、bushing_len=36.0、bushing_wall=8.0。"
        "轴套内径必须严格由 shaft_d + clearance 计算，轴套外径由内径 + 2*bushing_wall 计算，"
        "阶梯轴轴肩端面与轴套端面轴向贴合并保持 0.5mm 装配间隙，确保改 shaft_d 后仍同轴、无干涉。"
    )
    r1 = session.handle(prompt)
    print(f"[E2-T1] status={r1.status.value} v={session.version} msg={r1.message[:180]}", flush=True)
    v1_num = session.version
    v1_info = _compact_version(session, v1_num) if v1_num >= 1 else {}

    v2_info = {}
    r2_status = "skipped"
    if r1.status == AgentStatus.MODEL_READY and session.plan and "shaft_d" in session.plan.params:
        tok_before = dict(session.token_usage)
        r2 = session.apply_params({"shaft_d": 28.0}, note="将主轴径 shaft_d 改为 28.0 mm")
        r2_status = r2.status.value
        v2_info = _compact_version(session, session.version)
        v2_info["tokens_used_for_edit"] = session.token_usage["total_tokens"] - tok_before["total_tokens"]
        print(f"[E2-T2] status={r2_status} v={session.version} edit_tokens={v2_info['tokens_used_for_edit']}", flush=True)

    res = {
        "case": "E2_coupled_shaft_bushing",
        "session_id": session.session_id,
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "t1_status": r1.status.value,
        "t2_status": r2_status,
        "v1": v1_info,
        "v2_after_shaft_d_28": v2_info,
        "token_usage": dict(session.token_usage),
    }
    _update_results("E2", res)
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return res


def run_e3() -> dict[str, Any]:
    """E3: Execution limit - max_repairs reached, gracefully stops and reports failure."""
    settings = load_settings()
    settings.max_repairs = 1
    llm = build_llm(settings)
    session = StudioSession(settings=settings, llm=llm)
    print(f"=== E3 session={session.session_id} (max_repairs=1) ===", flush=True)

    t0 = time.perf_counter()
    # Provide an explicit contradictory target check via a plan/execute that fails validation cleanly
    from cadagent.schemas import CheckSpec, Feature, ModelPlan

    plan = ModelPlan(
        part="limit_demo_block",
        summary="执行限制验证：故意设置不可同时满足的包围盒目标以验证达到重试上限后自动停止并报错。",
        params={"L": 40.0, "W": 40.0, "H": 20.0},
        features=[
            Feature(
                id="body",
                op="sca_script",
                args={"code": "RESULT = scad.make_box_rsolid(P['L'], P['W'], P['H'])"},
            )
        ],
        checks=[
            CheckSpec(id="solid_valid", kind="geometry", expected=True),
            CheckSpec(id="bbox_x", kind="geometry", expected=999.0, tol=1.0, unit="mm"),
        ],
    )
    session.plan = plan
    session._raw_checks = list(plan.checks)
    session.state.ready_to_plan = True
    r = session._build(plan, skip_visual_review=True)
    v_info = _compact_version(session, session.version) if session.version >= 1 else {}
    res = {
        "case": "E3_max_repairs_stop",
        "session_id": session.session_id,
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "max_repairs": settings.max_repairs,
        "repair_count": session.repair_count,
        "final_status": r.status.value,
        "message": r.message,
        "version_info": v_info,
        "token_usage": dict(session.token_usage),
    }
    _update_results("E3", res)
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return res


def run_b1() -> dict[str, Any]:
    """B1: Bonus multimodal image+text modeling (same text prompt, swapped reference image)."""
    img_a, img_b = _make_vision_inputs(PROJECT_ROOT / "benchmarks" / "vision_inputs")
    prompt = "请严格按照参考图中的外形轮廓与孔位/凸台特征，做一个最大边长或外径 100mm、基础板厚 10mm 的金属安装件"
    settings = load_settings()
    print(f"=== B1 vision_provider={settings.for_task('vision').provider} model={settings.for_task('vision').model} ===", flush=True)

    runs_out: dict[str, Any] = {}
    for label, img_path in [("A_round_2holes", img_a), ("B_rect_4holes_boss", img_b)]:
        llm = build_llm(settings)
        session = StudioSession(settings=settings, llm=llm)
        print(f"[B1-{label}] session={session.session_id} image={img_path.name}", flush=True)
        t0 = time.perf_counter()
        resp = session.handle(prompt, images=[img_path])
        v_info = _compact_version(session, session.version) if session.version >= 1 else {}
        runs_out[label] = {
            "session_id": session.session_id,
            "image": str(img_path.relative_to(PROJECT_ROOT)),
            "status": resp.status.value,
            "elapsed_s": round(time.perf_counter() - t0, 1),
            "version_info": v_info,
            "vision_spec": session._last_image_spec,
            "token_usage": dict(session.token_usage),
        }
        print(f"[B1-{label}] status={resp.status.value} v={session.version} holes={v_info.get('through_hole_count')} vol={v_info.get('volume')}", flush=True)

    res = {"case": "B1_multimodal_swapped_images", "prompt": prompt, "runs": runs_out}
    _update_results("B1", res)
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return res


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=["E1", "E2", "E3", "B1"], required=True)
    args = parser.parse_args()
    fn = {"E1": run_e1, "E2": run_e2, "E3": run_e3, "B1": run_b1}[args.case]
    fn()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
