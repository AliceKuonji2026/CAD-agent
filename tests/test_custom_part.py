import json

from cadagent.config import PROJECT_ROOT, Settings
from cadagent.llm import LLMClient, LLMResult
from cadagent.orchestrator import AgentSession, extract_model_parts


class ScriptedLLM(LLMClient):
    def __init__(self, responses: dict[str, dict]):
        self.responses = responses

    def complete(self, messages, *, task, context=None, temperature=0.2):
        return LLMResult(
            text=json.dumps(self.responses[task], ensure_ascii=False),
            model="scripted",
            usage={},
            latency_ms=0,
        )


GEAR_PLAN = {
    "part": "gear",
    "summary": "直齿轮",
    "params": {"R": "=60 / 2", "T": 10, "bore_r": 5},
    "features": [
        {"id": "body", "op": "cylinder", "args": {"radius": "$R", "height": "$T"}},
        {
            "id": "bore",
            "op": "cylinder",
            "args": {
                "radius": "$bore_r",
                "height": "=T + 2",
                "bottom_face_center": [0, 0, -1],
            },
        },
        {"id": "gear", "op": "cut", "inputs": ["body", "bore"]},
    ],
    "checks": [
        {"id": "solid_valid", "kind": "geometry", "expected": True},
        {"id": "volume_positive", "kind": "geometry", "expected": True},
        {"id": "bbox_x", "kind": "requirement", "expected": "=2 * R", "tol": 0.5, "unit": "mm"},
        {"id": "bbox_y", "kind": "requirement", "expected": "=2 * R", "tol": 0.5, "unit": "mm"},
        {"id": "bbox_z", "kind": "requirement", "expected": "$T", "tol": 0.5, "unit": "mm"},
        {"id": "bore_diameter", "kind": "requirement", "expected": 10, "tol": 0.5, "unit": "mm"},
    ],
    "assumptions": [],
}


def test_custom_part_builds_from_llm_feature_graph(tmp_path):
    settings = Settings(
        provider="mock",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    llm = ScriptedLLM(
        {
            "clarify": {
                "updates": {
                    "part_type": {
                        "value": "gear",
                        "source": "user",
                        "status": "confirmed",
                    }
                },
                "questions": [],
                "message": "按外径 60 mm、厚 10 mm、中心孔 10 mm 生成齿轮。",
                "ready_to_plan": True,
            },
            "plan": GEAR_PLAN,
            "repair": GEAR_PLAN,
        }
    )
    session = AgentSession(settings=settings, llm=llm)

    response = session.handle("做一个 60 mm 外径、10 mm 厚、中心孔 10 mm 的直齿轮")

    assert response.status.value == "model_ready", response.message
    assert response.plan is not None
    assert response.plan.part == "gear"
    assert [feature.op for feature in response.plan.features] == ["cylinder", "cylinder", "cut"]
    # $param / =expression expectations are resolved; unmeasurable ids are dropped.
    assert response.plan.params["R"] == 30.0
    by_id = {check.id: check for check in response.plan.checks}
    assert by_id["bbox_x"].expected == 60.0
    assert by_id["bbox_z"].expected == 10.0
    assert "bore_diameter" not in by_id
    assert any("bore_diameter" in note for note in response.plan.assumptions)
    assert response.validation is not None and response.validation.passed
    assert response.artifacts.step


class SequentialScriptedLLM(LLMClient):
    def __init__(self, queues: dict[str, list[dict]]):
        self.queues = {k: list(v) for k, v in queues.items()}

    def complete(self, messages, *, task, context=None, temperature=0.2):
        items = self.queues[task]
        payload = items.pop(0) if len(items) > 1 else items[0]
        return LLMResult(
            text=json.dumps(payload, ensure_ascii=False),
            model="scripted-seq",
            usage={},
            latency_ms=0,
        )


def test_apply_params_reevaluates_custom_checks_and_part_switch(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    cup_plan = {
        "part": "cup",
        "summary": "渐变马克杯",
        "params": {"R_bot": 25, "R_top": 35, "H": 90, "wall": 3, "handle_r": 4.5},
        "features": [
            {
                "id": "outer",
                "op": "loft",
                "args": {
                    "profiles": [
                        {"type": "circle", "center": [0, 0, 0], "radius": "$R_bot"},
                        {"type": "circle", "center": [0, 0, "=H * 0.45"], "radius": "=(R_bot + R_top) / 2"},
                        {"type": "circle", "center": [0, 0, "$H"], "radius": "$R_top"},
                    ]
                },
            },
            {
                "id": "hollow",
                "op": "shell",
                "target": "outer",
                "args": {"thickness": "$wall", "open_faces": "top"},
            },
            {
                "id": "handle",
                "op": "sweep",
                "args": {
                    "profile": {
                        "type": "circle",
                        "center": ["=R_bot + 1", 0, "=H * 0.25"],
                        "radius": "$handle_r",
                        "normal": [1, 0, 0],
                    },
                    "path": {
                        "type": "spline",
                        "points": [
                            ["=R_bot + 1", 0, "=H * 0.25"],
                            ["=R_top + 18", 0, "=H * 0.35"],
                            ["=R_top + 18", 0, "=H * 0.72"],
                            ["=R_top - 4", 0, "=H * 0.80"],
                        ],
                    },
                },
            },
            {"id": "cup", "op": "union", "inputs": ["hollow", "handle"]},
        ],
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
            {"id": "bbox_y", "kind": "requirement", "expected": "=2 * R_top", "tol": 1.0, "unit": "mm"},
            {"id": "bbox_z", "kind": "requirement", "expected": "$H", "tol": 0.5, "unit": "mm"},
        ],
    }
    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {"part_type": {"value": "gear", "source": "user", "status": "confirmed"}},
                    "questions": [],
                    "message": "生成齿轮。",
                    "ready_to_plan": True,
                },
                {
                    "updates": {"part_type": {"value": "cup", "source": "user", "status": "confirmed"}},
                    "questions": [],
                    "message": "生成杯子。",
                    "ready_to_plan": True,
                },
            ],
            "plan": [GEAR_PLAN, cup_plan],
            "repair": [GEAR_PLAN],
        }
    )
    session = AgentSession(settings=settings, llm=llm)
    r1 = session.handle("做一个齿轮")
    assert r1.status.value == "model_ready"
    assert r1.plan.part == "gear"

    # Parameter edit on custom part re-evaluates check expressions (=2 * R).
    r2 = session.apply_params({"R": 40.0})
    assert r2.status.value == "model_ready", r2.message
    by_id = {c.id: c for c in r2.plan.checks}
    assert by_id["bbox_x"].expected == 80.0

    # Switching to a brand-new part mid-session resets part_type cleanly.
    r3 = session.handle("做一个马克杯")
    assert r3.status.value == "model_ready", r3.message
    assert r3.plan.part == "cup"
    assert [f.op for f in r3.plan.features] == ["loft", "shell", "sweep", "union"]


def test_known_part_preserves_custom_llm_feature_graph_and_repairs(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    # v1 intentionally has wrong expected bbox_x to trigger one repair.
    bad_flange = {
        "part": "flange_plate",
        "summary": "6 孔倒角法兰盘",
        "params": {"R": 40, "T": 8, "bore_r": 10, "bolt_r": 28, "bolt_hole_r": 3.5},
        "features": [
            {"id": "disk", "op": "cylinder", "args": {"radius": "$R", "height": "$T"}},
            {"id": "bore", "op": "cylinder", "args": {"radius": "$bore_r", "height": "=T + 2", "bottom_face_center": [0, 0, -1]}},
            {"id": "bolt_proto", "op": "cylinder", "args": {"radius": "$bolt_hole_r", "height": "=T + 2", "bottom_face_center": ["$bolt_r", 0, -1]}},
            {"id": "bolts", "op": "radial_pattern", "target": "bolt_proto", "args": {"count": 6}},
            {"id": "drilled", "op": "cut", "inputs": ["disk", "bore", "bolts"]},
            {"id": "body", "op": "chamfer", "target": "drilled", "args": {"distance": 0.6, "edges": "top"}},
        ],
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
            {"id": "bbox_x", "kind": "requirement", "expected": 50.0, "tol": 0.5, "unit": "mm"},
        ],
    }
    good_flange = dict(bad_flange)
    good_flange["checks"] = [
        {"id": "solid_valid", "kind": "geometry", "expected": True},
        {"id": "volume_positive", "kind": "geometry", "expected": True},
        {"id": "bbox_x", "kind": "requirement", "expected": 80.0, "tol": 0.5, "unit": "mm"},
    ]
    llm = SequentialScriptedLLM(
        {
            "clarify": [{"updates": {}, "questions": [], "message": "ok", "ready_to_plan": True}],
            "plan": [bad_flange],
            "repair": [good_flange],
        }
    )
    session = AgentSession(settings=settings, llm=llm)
    resp = session.handle("做一个 6 孔倒角圆形法兰盘")
    assert resp.status.value == "model_ready", resp.message
    assert resp.repair_count == 1
    assert [f.op for f in resp.plan.features] == [
        "cylinder", "cylinder", "cylinder", "radial_pattern", "cut", "chamfer"
    ]


def test_compound_multi_part_export_and_model_table(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    cup_with_lid = {
        "part": "cup_with_lid",
        "summary": "带分离盖子的圆杯",
        "params": {"R": 30, "H": 80, "wall": 3, "lid_h": 8, "lid_gap": 15},
        "features": [
            {"id": "cup_raw", "op": "cylinder", "args": {"radius": "$R", "height": "$H"}},
            {
                "id": "cup_body",
                "op": "shell",
                "target": "cup_raw",
                "args": {"thickness": "$wall", "open_faces": "top"},
                "note": "杯身",
            },
            {
                "id": "lid",
                "op": "cylinder",
                "args": {
                    "radius": "=R + 2",
                    "height": "$lid_h",
                    "bottom_face_center": [0, 0, "=H + lid_gap"],
                },
                "note": "独立杯盖",
            },
            {"id": "asm", "op": "compound", "inputs": ["cup_body", "lid"]},
        ],
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
            {"id": "solid_count", "kind": "geometry", "expected": 2},
        ],
    }
    llm = ScriptedLLM(
        {
            "clarify": {
                "updates": {"part_type": {"value": "cup_with_lid", "source": "user", "status": "confirmed"}},
                "questions": [],
                "message": "ok",
                "ready_to_plan": True,
            },
            "plan": cup_with_lid,
            "repair": cup_with_lid,
        }
    )
    session = AgentSession(settings=settings, llm=llm)
    resp = session.handle("做一个带分离盖子的圆杯")
    assert resp.status.value == "model_ready", resp.message
    assert resp.validation is not None and resp.validation.passed

    metrics = json.loads((tmp_path / "runs" / session.session_id / f"v{resp.version}" / "metrics.json").read_text(encoding="utf-8"))
    parts = extract_model_parts(resp.plan, metrics)
    by_id = {p["id"]: p for p in parts}
    assert by_id["cup_body"]["kind"] == "独立部件"
    assert by_id["lid"]["kind"] == "独立部件"
    assert by_id["cup_body"]["stl"] and by_id["lid"]["stl"]
    assert "lid_h" in by_id["lid"]["params"]
    assert "wall" in by_id["cup_body"]["params"]


def test_failed_response_provides_recovery_options_and_continues(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        max_repairs=0,
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    bad_plan = {
        "part": "bracket",
        "summary": "bad",
        "params": {"W": 40, "T": 10},
        "features": [
            {"id": "a", "op": "box", "args": {"width": "$W", "height": "$T", "depth": "$T"}},
            {"id": "b", "op": "box", "args": {"width": "$W", "height": "$T", "depth": "$T", "bottom_face_center": [0, 0, 50]}},
            {"id": "u", "op": "union", "inputs": ["a", "b"]},
        ],
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
        ],
    }
    good_plan = {
        "part": "bracket",
        "summary": "good",
        "params": {"W": 40, "T": 10},
        "features": [
            {"id": "a", "op": "box", "args": {"width": "$W", "height": "$T", "depth": "$T"}},
            {"id": "b", "op": "box", "args": {"width": "$W", "height": "$T", "depth": "$T", "bottom_face_center": [0, 0, 50]}},
            {"id": "u", "op": "compound", "inputs": ["a", "b"]},
        ],
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
            {"id": "solid_count", "kind": "geometry", "expected": 2},
        ],
    }
    llm = SequentialScriptedLLM(
        {
            "clarify": [{"updates": {"part_type": {"value": "bracket", "source": "user", "status": "confirmed"}}, "questions": [], "message": "ok", "ready_to_plan": True}],
            "plan": [bad_plan, good_plan],
            "repair": [good_plan],
        }
    )
    session = AgentSession(settings=settings, llm=llm)
    r1 = session.handle("做一个分体支架")
    assert r1.status.value == "failed"
    assert r1.questions and "继续自动修复" in r1.questions[0].options
    assert "union" in r1.message or "compound" in r1.message

    r2 = session.handle("继续自动修复")
    assert r2.status.value == "model_ready", r2.message


def test_sca_script_assembly_with_colors_and_live_param_edit(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    script_payload = {
        "part": "gear_pair",
        "summary": "渐开线直齿轮副（SimpleCADAPI Assembly）",
        "params": {"m": 2.0, "z1": 16.0, "z2": 20.0, "T": 10.0, "bore_r": 4.0},
        "code": """
m, z1, z2, T, bore_r = P["m"], int(round(P["z1"])), int(round(P["z2"])), P["T"], P["bore_r"]
# ---- part: gear1 ----
g1_solid = scad.cut_rsolid(
    scad.std.gear.make_spur_gear_rsolid(n_teeth=z1, module=m, gear_height=T),
    scad.make_cylinder_rsolid(bore_r, T + 2.0, bottom_face_center=(0, 0, -1.0)),
)
g1 = scad.set_body_appearance_rpart(scad.make_part_rpart("gear1", g1_solid, name="主动轮"), color=(0.2, 0.5, 0.9), name="主动轮")
# ---- part: gear2 ----
g2_solid = scad.cut_rsolid(
    scad.std.gear.make_spur_gear_rsolid(n_teeth=z2, module=m, gear_height=T),
    scad.make_cylinder_rsolid(bore_r, T + 2.0, bottom_face_center=(0, 0, -1.0)),
)
g2 = scad.set_body_appearance_rpart(scad.make_part_rpart("gear2", g2_solid, name="从动轮"), color=(0.9, 0.45, 0.15), name="从动轮")
phase = math.radians((1 - z2 % 2) * 180.0 / z2)
cd = m * (z1 + z2) / 2.0
asm = scad.make_assembly_rassembly("gear_pair", name="啮合齿轮副")
asm = scad.add_component_rassembly(asm, g1, "gear1", scad.identity_placement_rplacement(), name="主动轮")
asm = scad.add_component_rassembly(asm, g2, "gear2", scad.make_placement_rplacement((cd, 0, 0), x_axis=(math.cos(phase), math.sin(phase), 0), y_axis=(-math.sin(phase), math.cos(phase), 0)), name="从动轮")
RESULT = asm
""",
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
            {"id": "solid_count", "kind": "geometry", "expected": 2},
        ],
    }
    llm = SequentialScriptedLLM(
        {
            "clarify": [{"updates": {"part_type": {"value": "gear_pair", "source": "user", "status": "confirmed"}}, "questions": [], "message": "ok", "ready_to_plan": True}],
            "plan": [script_payload],
            "repair": [script_payload],
        }
    )
    session = AgentSession(settings=settings, llm=llm)
    r1 = session.handle("做一对啮合齿轮")
    assert r1.status.value == "model_ready", r1.message
    assert r1.validation is not None and r1.validation.passed

    metrics = json.loads((tmp_path / "runs" / session.session_id / f"v{r1.version}" / "metrics.json").read_text(encoding="utf-8"))
    assert len(metrics["parts"]) == 2
    assert metrics["parts"][0]["color"] == [0.2, 0.5, 0.9]
    parts = extract_model_parts(r1.plan, metrics)
    by_id = {p["id"]: p for p in parts}
    assert "z1" in by_id["gear1"]["params"]
    assert "z2" in by_id["gear2"]["params"]

    # Parameter edit updates model without calling LLM
    r2 = session.apply_params({"T": 14.0})
    assert r2.status.value == "model_ready", r2.message
