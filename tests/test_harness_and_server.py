"""Tests for Agent Harness (read_doc + probe + trace), zero-token guards, and FastAPI Studio."""

from __future__ import annotations

import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from cadagent import desktop, server
from cadagent.config import PROJECT_ROOT, Settings
from cadagent.harness import run_sca_harness
from cadagent.llm import LLMClient, LLMResult, OpenAICompatClient
from cadagent.orchestrator import AgentSession
from cadagent.sca_docs import list_catalog_ops, load_teacher_skill_batch, read_skill_page
from cadagent.schemas import AgentStatus
from cadagent.web import build_demo


class SequentialScriptedLLM(LLMClient):
    """Return queued responses per task for multi-step Harness testing."""

    def __init__(self, queues: dict[str, list[dict]]):
        self.queues = {k: list(v) for k, v in queues.items()}

    def complete(self, messages, *, task, context=None, temperature=0.2):
        queue = self.queues[task]
        payload = queue.pop(0) if len(queue) > 1 else queue[0]
        return LLMResult(
            text=json.dumps(payload, ensure_ascii=False),
            model="sequential-scripted",
            usage={},
            latency_ms=1,
        )


def test_sca_harness_read_doc_probe_and_submit(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="test-key",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {
                        "part_type": {"value": "bracket_block", "status": "confirmed"},
                        "width": {"value": "60mm", "status": "suggested"},
                    },
                    "next_questions": [],
                    "ready_to_plan": True,
                }
            ],
            "plan": [
                {
                    "action": "read_doc",
                    "names": ["make_sketch_rsketch", "add_point_rsketch"],
                },
                {
                    "action": "probe",
                    "params": {"W": 60, "D": 40, "H": 12},
                    "code": (
                        "b = scad.make_box_rsolid(P['W'], P['D'], P['H'])\n"
                        "print('probe_solid', repr(b))\n"
                    ),
                },
                {
                    "action": "submit_model",
                    "part": "bracket_block",
                    "summary": "Harness 探针验证块体",
                    "params": {"W": 60, "D": 40, "H": 12},
                    "features": [
                        {
                            "id": "body",
                            "op": "sca_script",
                            "args": {
                                "code": "RESULT = scad.make_box_rsolid(P['W'], P['D'], P['H'])\n"
                            },
                        }
                    ],
                    "checks": [
                        {"id": "solid_valid", "kind": "geometry", "expected": True},
                        {"id": "volume_positive", "kind": "geometry", "expected": True},
                        {"id": "bbox_x", "kind": "requirement", "expected": "$W", "tol": 1.0, "unit": "mm"},
                        {"id": "bbox_y", "kind": "requirement", "expected": "$D", "tol": 1.0, "unit": "mm"},
                        {"id": "bbox_z", "kind": "requirement", "expected": "$H", "tol": 1.0, "unit": "mm"},
                    ],
                    "assumptions": ["默认厚 12mm"],
                },
            ],
        }
    )

    session = AgentSession(settings=settings, llm=llm)
    resp = session.handle("做一个60x40x12的支架块")
    assert resp.status == AgentStatus.MODEL_READY, resp.message

    actions = [ev.get("action") for ev in session.trace_events]
    assert "read_doc" in actions
    assert "probe" in actions
    assert "submit_model" in actions

    probe_events = [ev for ev in session.trace_events if ev.get("action") == "probe"]
    assert probe_events and probe_events[0].get("ok") is True, probe_events
    assert "probe_solid" in (probe_events[0].get("stdout") or "")

    vdir = session.session_dir / f"v{session.version}"
    assert (vdir / "model.step").stat().st_size > 0
    assert (vdir / "model.stl").stat().st_size > 0


def test_zero_token_positive_guard_in_apply_params(tmp_path):
    settings = Settings(
        provider="mock",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {"part_type": {"value": "spacer", "status": "confirmed"}},
                    "next_questions": [],
                    "ready_to_plan": True,
                }
            ],
            "plan": [
                {
                    "part": "spacer",
                    "summary": "圆柱垫环",
                    "params": {"R": 20, "T": 8, "bore_r": 5, "chamfer_size": 0.5},
                    "features": [
                        {"id": "outer", "op": "cylinder", "args": {"radius": "$R", "height": "$T"}},
                        {
                            "id": "inner",
                            "op": "cylinder",
                            "args": {"radius": "$bore_r", "height": "=T + 2", "bottom_face_center": [0, 0, -1]},
                        },
                        {"id": "spacer", "op": "cut", "inputs": ["outer", "inner"]},
                    ],
                    "checks": [
                        {"id": "solid_valid", "kind": "geometry", "expected": True},
                        {"id": "volume_positive", "kind": "geometry", "expected": True},
                    ],
                    "assumptions": [],
                }
            ],
        }
    )

    session = AgentSession(settings=settings, llm=llm)
    first = session.handle("做一个垫环")
    assert first.status == AgentStatus.MODEL_READY

    bad_zero = session.apply_params({"bore_r": 0.0})
    assert bad_zero.status == AgentStatus.FAILED
    assert "零 Token 参数守卫拦截" in bad_zero.message

    bad_neg = session.apply_params({"T": -4.0})
    assert bad_neg.status == AgentStatus.FAILED
    assert "零 Token 参数守卫拦截" in bad_neg.message
    # Previous valid plan values must remain untouched
    assert session.plan is not None and session.plan.params["T"] == 8

    # Zero is permitted for chamfer/fillet/angle/gap/offset style tokens
    ok_zero = session.apply_params({"chamfer_size": 0.0})
    assert ok_zero.status == AgentStatus.MODEL_READY


def test_comparison_versions_skip_failed_and_missing_models(tmp_path):
    session = AgentSession(settings=Settings(provider="mock", runs_dir=tmp_path))
    session.version = 10
    for number in (1, 2, 3, 4, 10, 11):
        directory = session.session_dir / f"v{number}"
        directory.mkdir(parents=True)
        if number != 3:
            (directory / "model.stl").write_bytes(b"mesh")
        if number != 1:  # Legacy preview without a report
            (directory / "validation.json").write_text(json.dumps({"passed": number != 2}))
    (session.session_dir / "v1" / "plan.json").write_text("broken")
    (session.session_dir / "v1" / "params.json").write_text('{"angle": 60}')
    (session.session_dir / "v4" / "preview.glb").write_bytes(b"preview")
    (session.session_dir / "v4" / "plan.json").write_text(
        '{"summary": "angle", "params": {"angle": 72, "enabled": true}}'
    )
    rows = server._comparison_versions(session, "resumed")
    assert [row["version"] for row in rows] == [1, 4, 10]
    assert rows[0]["params"] == {"angle": 60}
    assert rows[0]["model_url"] == "/api/session/resumed/artifact/v1/model.stl"
    assert rows[1]["params"] == {"angle": 72}
    assert rows[1]["model_url"] == "/api/session/resumed/artifact/v4/preview.glb"


def test_fastapi_studio_routes_and_static_assets(tmp_path, monkeypatch):
    test_settings = Settings(
        provider="mock",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)

    # Index and vendored Three.js assets serve offline (with no-store on UI files & CORS enabled)
    idx_res = client.get("/", headers={"Origin": "http://localhost:5173"})
    assert idx_res.status_code == 200
    for direction in ("vertical", "horizontal", "radial"):
        assert f'data-explode="{direction}"' in idx_res.text
    assert 'id="collapseAssembly"' in idx_res.text
    for control in ("compareLeft", "compareRight", "swapVersions", "comparisonChanges",
                    "editLeftVersion", "editRightVersion", "returnToLatest", "showGrid"):
        assert f'id="{control}"' in idx_res.text
    assert idx_res.text.count('id="scenery"') == 1
    assert 'id="backgroundTrigger"' not in idx_res.text
    for divider in ("chatDivider", "sidebarDivider", "inspectorDivider"):
        assert f'id="{divider}"' in idx_res.text
    assert idx_res.headers.get("cache-control") == "no-store"
    assert idx_res.headers.get("access-control-allow-origin") == "http://localhost:5173"

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    for asset in (
        "/static/app.js",
        "/static/chat-history.js",
        "/static/mist.js",
        "/static/workspace.js",
        "/static/workspace.css",
        "/static/sail.svg",
        "/static/pane-layout.js",
        "/static/exploded-view.js",
        "/static/version-comparison.js",
        "/static/model-inspector.js",
        "/static/style.css",
        "/static/vendor/three/three.module.min.js",
        "/static/vendor/three/OrbitControls.js",
        "/static/vendor/three/GLTFLoader.js",
        "/static/vendor/three/STLLoader.js",
        "/static/vendor/three/BufferGeometryUtils.js",
    ):
        resp = client.get(asset)
        assert resp.status_code == 200, f"missing static asset: {asset}"
        if not asset.startswith("/static/vendor/"):
            assert resp.headers.get("cache-control") == "no-store"

    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert cfg.json()["provider"] == "mock"

    sess_res = client.post("/api/session")
    assert sess_res.status_code == 200
    sid = sess_res.json()["session_id"]

    chat_res = client.post(f"/api/session/{sid}/chat", json={"message": "做个正常大小的手机支架"})
    assert chat_res.status_code == 200
    snap1 = chat_res.json()
    assert snap1["status"] == "model_ready"
    assert snap1["version"] == 1
    assert snap1["model_url"]
    assert client.get(snap1["model_url"]).status_code == 200
    assert client.get(snap1["artifacts"]["step"]).status_code == 200
    assert snap1["artifacts"]["views_4panel"]
    assert client.get(snap1["artifacts"]["views_4panel"]).status_code == 200
    assert snap1["param_specs"]

    # Simulate a server restart before reopening the conversation from history.
    run_id = snap1["run_id"]
    archive = test_settings.runs_dir / run_id
    checkpoint = (archive / "session.json").read_bytes()
    server.SESSIONS.clear()
    assert client.get(f"/api/session/{sid}").status_code == 404
    reopened = client.post("/api/session/resume", json={"run_id": run_id})
    assert reopened.status_code == 200, reopened.text
    restored = reopened.json()
    sid = restored["session_id"]
    assert restored["run_id"] == run_id
    assert restored["version"] == 1
    assert restored["versions"][0]["model_url"] == restored["model_url"]
    assert restored["param_specs"] == snap1["param_specs"]
    assert client.get(restored["model_url"]).status_code == 200
    assert (archive / "session.json").read_bytes() == checkpoint
    assert client.post("/api/session/resume", json={"run_id": run_id}).json()["session_id"] == sid

    param_res = client.post(
        f"/api/session/{sid}/params",
        json={"patch": {"angle": 72.0}, "note": "pytest slider"},
    )
    assert param_res.status_code == 200
    snap2 = param_res.json()
    assert snap2["status"] == "model_ready"
    assert snap2["version"] == 2
    assert snap2["prev_version"] == 1
    assert snap2["prev_model_url"]
    assert [item["model_url"] for item in snap2["versions"]] == [
        snap2["prev_model_url"], snap2["model_url"]
    ]
    assert snap2["versions"][-1]["params"]["angle"] == 72.0
    assert client.get(snap2["versions"][0]["model_url"]).status_code == 200
    assert snap2["model_py"]
    assert snap2["run_id"] == run_id

    # Legacy Gradio builder should also remain constructible without error
    assert build_demo() is not None


def test_desktop_backend_thread_starts_and_stops(tmp_path, monkeypatch):
    test_settings = Settings(
        provider="mock",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    port = server._find_free_port(17860)
    uv_server, thread, url = desktop.start_backend_thread(port)
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=2.0) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["status"] == "ok"
    finally:
        desktop.stop_backend_thread(uv_server, thread)
    assert not thread.is_alive()


def test_model_settings_switch_between_codex_auth_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", Settings(runs_dir=tmp_path))
    monkeypatch.setattr(server, "SESSIONS", {})
    with TestClient(server.app) as client:
        sid = client.post("/api/session").json()["session_id"]
        config = client.get("/api/config").json()
        presets = {preset["key"]: preset for preset in config["providers"]}
        assert len(presets["codex"]["models"]) > 1
        assert not presets["codex"]["needs_key"]
        assert presets["codex-api"]["needs_key"]
        req = {"provider": "codex-api", "model": "gpt-6-luna", "session_id": sid}
        test = client.post("/api/model/test", json=req)
        assert test.json()["ok"] is False
        assert "API Key" in test.json()["message"]
        assert client.post("/api/model/apply", json=req).status_code == 422

        key = "local-test-api-key"
        applied = client.post("/api/model/apply", json={**req, "api_key": key})
        assert applied.is_success and key not in applied.text
        assert server.SESSIONS[sid].settings.api_key == key
        switched = client.post("/api/model/apply", json={**req, "provider": "codex"})
        assert switched.is_success and key not in switched.text
        assert server.SESSIONS[sid].settings.api_key == ""
        assert client.post("/api/model/apply", json=req).is_success
        assert server.SESSIONS[sid].settings.api_key == key
        for path in tmp_path.rglob("*.json*"):
            assert key not in path.read_text(encoding="utf-8")


def test_studio_reports_progress_while_model_request_owns_session_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", Settings(provider="mock", runs_dir=tmp_path))
    building = Event()
    release = Event()
    original_handle = AgentSession.handle

    def pause_after_probe(session, text):
        session._record_trace({"step": 1, "action": "read_doc", "ok": True})
        session.set_stage("probe")
        building.set()
        assert release.wait(5)
        return original_handle(session, text)

    monkeypatch.setattr(AgentSession, "handle", pause_after_probe)
    with TestClient(server.app) as client, ThreadPoolExecutor(max_workers=2) as threads:
        sid = client.post("/api/session").json()["session_id"]
        url = f"/api/session/{sid}"
        chat = threads.submit(client.post, f"{url}/chat", json={"message": "未知零件", "operation_id": "turn-1"})
        try:
            assert building.wait(3)
            progress = threads.submit(client.get, f"{url}/progress").result(timeout=2)
            assert not chat.done()
            assert progress.headers["Cache-Control"] == "no-store"
            assert progress.json()["operation_id"] == "turn-1"
            assert progress.json()["stage"] == "probe"
            assert progress.json()["trace"][-1]["action"] == "read_doc"
        finally:
            release.set()
        assert chat.result(timeout=5).is_success
        assert client.get(f"{url}/progress").json()["stage"] is None


def test_real_llm_mouse_routes_through_sca_script(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="test-key",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {"part_type": {"value": "mouse", "status": "confirmed"}},
                    "next_questions": [],
                    "ready_to_plan": True,
                }
            ],
            "plan": [
                {
                    "action": "submit_model",
                    "part": "mouse",
                    "summary": "SimpleCADAPI 多部件鼠标",
                    "params": {"length": 115.0, "width": 62.0, "height": 38.0, "wheel_r": 9.0},
                    "features": [
                        {
                            "id": "body",
                            "op": "sca_script",
                            "args": {
                                "code": (
                                    "shell = scad.make_box_rsolid(P['length'], P['width'], P['height'] * 0.7)\n"
                                    "wheel = scad.make_cylinder_rsolid(P['wheel_r'], 8.0, bottom_face_center=(-P['length']*0.2, 0.0, P['height']*0.5))\n"
                                    "p_shell = scad.set_body_appearance_rpart(scad.make_part_rpart('mouse_shell', shell, name='鼠标上壳'), color=(0.2, 0.22, 0.28), name='鼠标上壳')\n"
                                    "p_wheel = scad.set_body_appearance_rpart(scad.make_part_rpart('scroll_wheel', wheel, name='滚轮'), color=(0.9, 0.4, 0.15), name='滚轮')\n"
                                    "asm = scad.make_assembly_rassembly('mouse_asm', name='鼠标')\n"
                                    "asm = scad.add_component_rassembly(asm, p_shell, 'mouse_shell', scad.identity_placement_rplacement(), name='鼠标上壳')\n"
                                    "asm = scad.add_component_rassembly(asm, p_wheel, 'scroll_wheel', scad.identity_placement_rplacement(), name='滚轮')\n"
                                    "RESULT = asm\n"
                                )
                            },
                        }
                    ],
                    "checks": [
                        {"id": "solid_valid", "kind": "geometry", "expected": True},
                        {"id": "volume_positive", "kind": "geometry", "expected": True},
                    ],
                    "assumptions": [],
                }
            ],
        }
    )

    session = AgentSession(settings=settings, llm=llm)
    resp = session.handle("做一个鼠标")
    assert resp.status == AgentStatus.MODEL_READY, resp.message
    assert session.plan is not None
    assert session.plan.features[0].op == "sca_script"
    assert not session._uses_builder

    # Adjusting slider must stay in sca_script instead of falling back to legacy mouse builder
    resp2 = session.apply_params({"length": 120.0})
    assert resp2.status == AgentStatus.MODEL_READY, resp2.message
    assert session.plan.features[0].op == "sca_script"
    assert session.plan.params["length"] == 120.0


def test_sca_helpers_floating_part_validator_and_4panel(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="test-key",
        max_repairs=1,
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    floating_plan = {
        "action": "submit_model",
        "part": "bracket_asm",
        "summary": "带悬浮零件的装配测试",
        "params": {"W": 50.0, "H": 10.0, "gap": 60.0},
        "features": [
            {
                "id": "body",
                "op": "sca_script",
                "args": {
                    "code": (
                        "b1 = H.rounded_box(P['W'], P['W'], P['H'], radius=3.0)\n"
                        "b1 = H.safe_fillet(b1, 1.0)\n"
                        "b2 = scad.make_cylinder_rsolid(8.0, 12.0)\n"
                        "p1 = H.color_part('base', b1, (0.3, 0.4, 0.5), '底座')\n"
                        "p2 = H.color_part('pin', b2, (0.9, 0.4, 0.1), '销轴')\n"
                        "RESULT = H.assemble_parts('asm', [('base', p1, None), ('pin', p2, H.placement((0, 0, P['gap'])))], name='装配')\n"
                    )
                },
            }
        ],
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
        ],
        "assumptions": [],
    }
    connected_plan = dict(floating_plan)
    connected_plan["params"] = {"W": 50.0, "H": 10.0, "gap": 10.0}

    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {"part_type": {"value": "bracket_asm", "status": "confirmed"}},
                    "next_questions": [],
                    "ready_to_plan": True,
                }
            ],
            "plan": [floating_plan],
            "repair": [connected_plan],
        }
    )

    session = AgentSession(settings=settings, llm=llm)
    resp = session.handle("做一个底座与销轴配合的支架装配体")
    assert resp.status == AgentStatus.MODEL_READY, resp.message
    # Validator caught the floating pin on v1 and repaired to v2!
    assert resp.repair_count == 1
    assert session.version == 2

    vdir = session.session_dir / "v2"
    assert (vdir / "views_4panel.png").stat().st_size > 0
    metrics = json.loads((vdir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["assembly_diagnostics"]["floating_parts"] == []
    assert len(metrics["parts"]) == 2
    assert all(len(p["bbox"]) == 6 for p in metrics["parts"])


def test_verify_gate_nudges_complex_probe_first(tmp_path):
    calls: list[dict] = []
    responses = [
        {"action": "submit_model", "part": "arm", "params": {"W": 20}, "code": "RESULT = scad.make_box_rsolid(P['W'], 10, 10)"},
        {"action": "probe", "params": {"W": 20}, "code": "b = H.rounded_box(P['W'], 10, 10, radius=1.5)\nH.probe_summary(b)"},
        {"action": "submit_model", "part": "arm", "params": {"W": 20}, "code": "RESULT = H.rounded_box(P['W'], 10, 10, radius=1.5)"},
    ]

    def fake_complete(msgs):
        calls.append({"n_msgs": len(msgs)})
        return responses.pop(0), {"model": "scripted", "latency_ms": 1}

    trace: list[dict] = []
    out = run_sca_harness(
        llm_complete=fake_complete,
        initial_messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "arm"}],
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=25,
        on_trace=trace.append,
        require_probe=True,
    )
    assert out["part"] == "arm"
    actions = [ev["action"] for ev in trace]
    assert actions == ["verify_gate", "probe", "submit_model"]
    assert trace[1]["ok"] is True
    assert "PROBE_SUMMARY" in (trace[1].get("stdout") or "")


def test_teacher_skill_batch_and_catalog_ops():
    batch = load_teacher_skill_batch("做一个四连杆装配体", task="plan")
    assert "core-rules" in batch
    assert "assembly-positioning" in batch
    assert "R6" in batch

    recipes = read_skill_page("ql-recipes.md")
    assert recipes and "QL Recipes" in recipes

    ops_txt = list_catalog_ops("spline")
    assert "make_interpolated_spline_rwire" in ops_txt


def test_cad_helpers_survives_height_H_and_dead_param_pruning(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="test-key",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    code = (
        "L, W, H = P['length'], P['width'], P['height']\n"
        "box = cad_helpers.rounded_box(L, W, H * 0.6, radius=3.0)\n"
        "box = cad_helpers.safe_fillet(box, 1.0)\n"
        "p1 = cad_helpers.color_part('body', box, (0.2, 0.4, 0.7), '主体')\n"
        "RESULT = cad_helpers.assemble_parts('demo', [('body', p1, None, '主体')], name='测试')\n"
    )
    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {"part_type": {"value": "mouse", "status": "confirmed"}},
                    "next_questions": [],
                    "ready_to_plan": True,
                }
            ],
            "plan": [
                {
                    "action": "probe",
                    "params": {"length": 100.0, "width": 60.0, "height": 36.0, "shell_thickness": 2.0},
                    "code": code + "cad_helpers.probe_summary(RESULT)\n",
                },
                {
                    "action": "submit_model",
                    "part": "mouse",
                    "summary": "cad_helpers 兼容 H 变量与死参数裁剪测试",
                    "params": {"length": 100.0, "width": 60.0, "height": 36.0, "shell_thickness": 2.0},
                    "features": [{"id": "body", "op": "sca_script", "args": {"code": code}}],
                    "checks": [
                        {"id": "solid_valid", "kind": "geometry", "expected": True},
                        {"id": "volume_positive", "kind": "geometry", "expected": True},
                    ],
                    "assumptions": [],
                },
            ],
        }
    )

    session = AgentSession(settings=settings, llm=llm)
    resp = session.handle("做一个鼠标")
    assert resp.status == AgentStatus.MODEL_READY, resp.message

    probe_events = [ev for ev in session.trace_events if ev.get("action") == "probe"]
    assert probe_events and probe_events[0]["ok"] is True
    assert "PROBE_SUMMARY" in (probe_events[0].get("stdout") or "")

    assert session.plan is not None
    assert set(session.plan.params.keys()) == {"length", "width", "height"}

    vdir = session.session_dir / f"v{session.version}"
    assert (vdir / "views_4panel.png").stat().st_size > 0
    metrics = json.loads((vdir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["step_schema"] == "AP242DIS"


def test_harness_list_ops_action(tmp_path):
    responses = [
        {"action": "list_ops", "query": "spline"},
        {"action": "submit_model", "part": "block", "params": {"W": 20}, "code": "RESULT = scad.make_box_rsolid(P['W'], 10, 10)"},
    ]
    seen_msgs: list[list[dict[str, str]]] = []

    def fake_complete(msgs):
        seen_msgs.append(list(msgs))
        return responses.pop(0), {"model": "scripted", "latency_ms": 1}

    trace: list[dict] = []
    out = run_sca_harness(
        llm_complete=fake_complete,
        initial_messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "block"}],
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=25,
        on_trace=trace.append,
    )
    assert out["part"] == "block"
    assert [ev["action"] for ev in trace] == ["list_ops", "submit_model"]
    assert "make_interpolated_spline_rwire" in seen_msgs[1][-1]["content"]


def test_openai_compat_streaming_updates_thinking_and_content(monkeypatch):
    sse_lines = [
        b'data: {"model":"deepseek-v4-pro","choices":[{"delta":{"reasoning_content":"step1 "}}]}\n',
        b'data: {"choices":[{"delta":{"reasoning_content":"step2"}}]}\n',
        b'data: {"choices":[{"delta":{"content":"{\\"ok\\": "}}]}\n',
        b'data: {"choices":[{"delta":{"content":"true}"}}],"usage":{"total_tokens":12}}\n',
        b"data: [DONE]\n",
    ]

    class _FakeHeaders:
        def get(self, key, default=""):
            return "text/event-stream; charset=utf-8" if key.lower() == "content-type" else default

    class _FakeResp:
        headers = _FakeHeaders()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __iter__(self):
            return iter(sse_lines)

    monkeypatch.setattr("cadagent.llm.urllib.request.urlopen", lambda req, timeout=60: _FakeResp())

    settings = Settings(provider="deepseek", model="deepseek-v4-pro", api_key="sk-test")
    client = OpenAICompatClient(settings)
    events: list[tuple[str, str]] = []
    res = client.complete(
        [{"role": "user", "content": "hi"}],
        task="plan",
        on_stream=lambda kind, chunk: events.append((kind, chunk)),
    )
    assert res.text == '{"ok": true}'
    assert res.model == "deepseek-v4-pro"
    assert res.usage == {"total_tokens": 12}
    assert ("thinking", "step1 ") in events
    assert ("thinking", "step2") in events
    assert ("content", '{"ok": ') in events


def test_server_config_and_progress_fields(tmp_path, monkeypatch):
    test_settings = Settings(
        provider="mock",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)
    cfg = client.get("/api/config").json()
    assert "vision_enabled" in cfg
    assert any(p["key"] == "gemini" for p in cfg["providers"])

    sid = client.post("/api/session").json()["session_id"]
    prog = client.get(f"/api/session/{sid}/progress").json()
    assert set(prog.keys()) >= {"operation_id", "stage", "elapsed_ms", "thinking", "stream_chars", "trace"}


def test_check_assembly_interference_detects_collision():
    import simplecadapi as scad
    from cadagent.sca_workspace import check_assembly_interference

    a = scad.make_box_rsolid(20.0, 20.0, 10.0, bottom_face_center=(0.0, 0.0, 0.0))
    b_hit = scad.make_box_rsolid(20.0, 20.0, 10.0, bottom_face_center=(10.0, 0.0, 0.0))
    b_clear = scad.make_box_rsolid(20.0, 20.0, 10.0, bottom_face_center=(25.0, 0.0, 0.0))

    hits = check_assembly_interference(
        [{"id": "a", "name": "A", "solid": a}, {"id": "b", "name": "B", "solid": b_hit}]
    )
    assert len(hits) == 1
    assert hits[0]["volume_mm3"] > 900.0
    assert hits[0]["severe"] is True

    clear = check_assembly_interference(
        [{"id": "a", "name": "A", "solid": a}, {"id": "b", "name": "B", "solid": b_clear}]
    )
    assert clear == []


def test_marimo_workspace_harness_end_to_end_and_cached_param_edit(tmp_path):
    from cadagent.llm import LLMClient, LLMResult
    from cadagent.schemas import AgentStatus

    base_nb = """# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "base"
# revision = "1.0.0"
# ///
import marimo
__generated_with = "0.26.0"
app = marimo.App()

@app.cell
def _():
    import simplecadapi as scad
    return (scad,)

@app.cell
def _():
    W = 50.0
    return (W,)

@app.cell
def _():
    H = 10.0
    return (H,)

@app.cell
def _(scad, W, H):
    sol = scad.make_box_rsolid(W, 30.0, H, bottom_face_center=(0.0, 0.0, 0.0))
    part = scad.set_body_appearance_rpart(
        scad.make_part_rpart("base", sol, name="底座"),
        color=(0.35, 0.42, 0.50),
        name="底座",
    )
    return (part,)

if __name__ == "__main__":
    app.run()
"""
    boss_nb = """# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "boss"
# revision = "1.0.0"
# ///
import marimo
__generated_with = "0.26.0"
app = marimo.App()

@app.cell
def _():
    import simplecadapi as scad
    return (scad,)

@app.cell
def _():
    base_h = 10.0
    return (base_h,)

@app.cell
def _(scad, base_h):
    boss_sol = scad.make_cylinder_rsolid(6.0, 8.0, bottom_face_center=(0.0, 0.0, base_h))
    boss = scad.set_body_appearance_rpart(
        scad.make_part_rpart("boss", boss_sol, name="凸台"),
        color=(0.88, 0.45, 0.18),
        name="凸台",
    )
    return (boss,)

if __name__ == "__main__":
    app.run()
"""
    asm_nb = """# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "demo_asm"
# revision = "1.0.0"
# ///
import marimo
__generated_with = "0.26.0"
app = marimo.App()

@app.cell
def _():
    import simplecadapi as scad
    return (scad,)

@app.cell
def _():
    base_w = 50.0
    return (base_w,)

@app.cell
def _():
    base_h = 10.0
    return (base_h,)

@app.cell
def _(scad, base_w, base_h):
    base = scad.use("base_part.py", W=base_w, H=base_h)
    boss = scad.use("boss_part.py", base_h=base_h)
    asm = scad.make_assembly_rassembly("demo_asm", name="双件装配体")
    asm = scad.add_component_rassembly(asm, base, "base", scad.identity_placement_rplacement(), name="底座")
    asm = scad.add_component_rassembly(asm, boss, "boss", scad.identity_placement_rplacement(), name="凸台")
    return (asm,)

if __name__ == "__main__":
    app.run()
"""
    actions = [
        {"action": "write_file", "path": "base_part.py", "content": base_nb},
        {"action": "run_notebook", "path": "base_part.py", "overrides": {}},
        {"action": "write_file", "path": "boss_part.py", "content": boss_nb},
        {"action": "run_notebook", "path": "boss_part.py", "overrides": {}},
        {"action": "write_file", "path": "demo_asm.py", "content": asm_nb},
        {"action": "run_notebook", "path": "demo_asm.py", "overrides": {}},
        {
            "action": "submit_workspace",
            "entry": "demo_asm.py",
            "part": "demo_asm",
            "summary": "多文件 Marimo 工作区双件装配体",
            "params": {"base_w": 50.0, "base_h": 10.0},
            "checks": [
                {"id": "solid_valid", "kind": "geometry", "expected": True},
                {"id": "volume_positive", "kind": "geometry", "expected": True},
            ],
            "assumptions": ["单位 mm"],
        },
    ]

    class ScriptedWorkspaceLLM(LLMClient):
        def __init__(self):
            self.idx = 0

        def complete(self, messages, *, task, context=None, temperature=0.2):
            if task == "clarify":
                return LLMResult(
                    text=json.dumps(
                        {
                            "updates": {
                                "part_type": {
                                    "value": "demo_asm",
                                    "source": "user",
                                    "status": "confirmed",
                                }
                            },
                            "questions": [],
                        },
                        ensure_ascii=False,
                    ),
                    model="scripted-ws",
                    latency_ms=1,
                )
            payload = actions[self.idx]
            self.idx += 1
            return LLMResult(text=json.dumps(payload, ensure_ascii=False), model="scripted-ws", latency_ms=1)

    settings = Settings(provider="deepseek", api_key="sk-test", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT)
    session = AgentSession(settings=settings, llm=ScriptedWorkspaceLLM())
    res1 = session.handle("做一个双件工作区装配体")
    assert res1.status == AgentStatus.MODEL_READY, res1.message
    v1_dir = session.session_dir / "v1"
    assert (v1_dir / "model.scadpkg").is_file() and (v1_dir / "model.scadpkg").stat().st_size > 0
    assert (v1_dir / "model.step").is_file()
    assert "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING" in (v1_dir / "model.step").read_text(encoding="utf-8", errors="ignore")[:2000]
    assert (v1_dir / "model.stl").is_file()
    assert (v1_dir / "views_4panel.png").is_file()
    metrics1 = json.loads((v1_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics1["step_schema"] == "AP242DIS"
    assert metrics1["assembly_diagnostics"]["interference_pairs"] == []

    # Cached parametric edit via apply_params
    res2 = session.apply_params({"base_w": 80.0})
    assert res2.status == AgentStatus.MODEL_READY, res2.message
    v2_dir = session.session_dir / "v2"
    metrics2 = json.loads((v2_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics2["volume"] > metrics1["volume"] + 8000.0


def test_server_serves_scadpkg_and_workspace_files(tmp_path, monkeypatch):
    from cadagent.sca_workspace import write_workspace_file

    test_settings = Settings(
        provider="mock",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    client.post(f"/api/session/{sid}/chat", json={"message": "做个正常大小的手机支架"})

    session = server.SESSIONS[sid]
    v1_dir = session.session_dir / "v1"
    (v1_dir / "model.scadpkg").write_bytes(b"SCADPKG-TEST")
    write_workspace_file(
        session.session_dir / "workspace",
        "part_a.py",
        "import simplecadapi as scad\n",
    )

    snap = client.get(f"/api/session/{sid}").json()
    assert snap["artifacts"]["scadpkg"] == f"/api/session/{sid}/artifact/v1/model.scadpkg"
    assert any(item["path"] == "part_a.py" for item in snap["workspace_files"])
    dl = client.get(snap["artifacts"]["scadpkg"])
    assert dl.status_code == 200
    assert dl.content == b"SCADPKG-TEST"


def test_openai_compat_native_tool_calls_streaming(monkeypatch):
    import urllib.request
    from cadagent.harness import HARNESS_TOOL_SCHEMAS
    from cadagent.llm import OpenAICompatClient

    sse_lines = [
        b'data: {"model":"deepseek-chat","choices":[{"delta":{"reasoning_content":"plan "}}]}\n',
        b'data: {"model":"deepseek-chat","choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"write_file","arguments":"{\\"path\\": \\"a.py\\", "}}]}}]}\n',
        b'data: {"model":"deepseek-chat","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"content\\": \\"x = 1\\"}"}}]}}]}\n',
        b'data: {"model":"deepseek-chat","usage":{"total_tokens":20},"choices":[{"delta":{}}]}\n',
        b"data: [DONE]\n",
    ]

    class FakeResp:
        headers = {"Content-Type": "text/event-stream"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __iter__(self):
            return iter(sse_lines)

    seen_payloads = []

    def fake_urlopen(req, timeout=60):
        seen_payloads.append(json.loads(req.data.decode("utf-8")))
        return FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = OpenAICompatClient(Settings(provider="deepseek", model="deepseek-chat", api_key="sk-test"))
    res = client.complete(
        [{"role": "user", "content": "hi"}],
        task="plan",
        tools=HARNESS_TOOL_SCHEMAS,
        on_stream=lambda k, c: None,
    )
    assert "tools" in seen_payloads[0]
    assert "response_format" not in seen_payloads[0]
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0]["name"] == "write_file"
    assert res.tool_calls[0]["arguments"] == {"path": "a.py", "content": "x = 1"}


def test_harness_render_preview_with_vlm_feedback(tmp_path):
    from cadagent.harness import run_sca_harness

    nb = """# /// script
# [tool.simplecadapi]
# id = "box_part"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    part = scad.make_part_rpart("box_part", scad.make_box_rsolid(20.0, 20.0, 10.0), name="方块")
    return (part,)
"""
    ws_dir = tmp_path / "workspace"
    turns = [
        {"action": "write_file", "path": "box_part.py", "content": nb},
        {"action": "render_preview", "path": "box_part.py"},
        {"action": "write_file", "path": "box_part.py", "content": nb.replace("10.0", "15.0")},
        {"action": "render_preview", "path": "box_part.py"},
        {"action": "submit_workspace", "entry": "box_part.py", "part": "box_part", "summary": "ok"},
    ]
    vlm_calls = []

    def fake_vlm(img_path, desc):
        vlm_calls.append(img_path.exists())
        if len(vlm_calls) == 1:
            return {"enabled": True, "ok": False, "summary": "太薄", "issues": ["高度偏薄"], "fix_hint": "改为15mm"}
        return {"enabled": True, "ok": True, "summary": "比例协调", "issues": [], "fix_hint": ""}

    idx = {"i": 0}
    seen_msgs = []

    def fake_llm(msgs):
        seen_msgs.append(msgs[-1]["content"])
        p = turns[idx["i"]]
        idx["i"] += 1
        return p, {"model": "mock-ws"}

    plan = run_sca_harness(
        llm_complete=fake_llm,
        initial_messages=[{"role": "user", "content": "build box"}],
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=60,
        workspace_dir=ws_dir,
        visual_review_fn=fake_vlm,
    )
    assert plan["features"][0]["op"] == "sca_notebook"
    assert vlm_calls == [True, True]
    assert any("视觉审图未通过" in m and "改为15mm" in m for m in seen_msgs)


def test_workspace_filters_marimo_cache_and_ignores_geometry_cell_constants(tmp_path):
    from cadagent.sca_workspace import (
        _expand_overrides_for_notebook,
        describe_notebook_params,
        list_workspace_files,
        write_workspace_file,
    )

    ws = tmp_path / "workspace"
    cache_dir = ws / "__marimo__" / "simplecad-native" / "part.py"
    cache_dir.mkdir(parents=True)
    (cache_dir / "deps.json").write_text("{}", encoding="utf-8")

    nb = """# /// script
# [tool.simplecadapi]
# id = "part_a"
# ///
import marimo
app = marimo.App()

@app.cell
def _():
    import simplecadapi as scad
    return (scad,)

@app.cell
def _():
    W = 50.0
    return (W,)

@app.cell
def _(scad, W):
    slot_d = 12.0
    body = scad.make_box_rsolid(W, 20.0, slot_d)
    part = scad.make_part_rpart("part_a", body, name="零件")
    return (part,)
"""
    write_workspace_file(ws, "part_a.py", nb)
    listed = list_workspace_files(ws)
    assert [item["path"] for item in listed] == ["part_a.py"]

    nb_path = ws / "part_a.py"
    defaults, _ = describe_notebook_params(nb_path)
    assert "W" in defaults and defaults["W"] == 50.0
    assert "slot_d" not in defaults
    assert "body" not in defaults

    assert _expand_overrides_for_notebook(nb_path, {"W": 50.0, "slot_d": 12.0}) == {}
    assert _expand_overrides_for_notebook(nb_path, {"W": 60.0, "slot_d": 15.0}) == {"W": 60.0}


def test_harness_parallel_tool_calls_count_as_one_turn(tmp_path):
    from cadagent.harness import MAX_HARNESS_STEPS, run_sca_harness

    ws = tmp_path / "workspace"
    # Simulate 30 queued write_file calls in 1 LLM turn (> MAX_HARNESS_STEPS=24),
    # followed by 1 real submit_workspace turn.
    nb_tpl = """# /// script
# [tool.simplecadapi]
# id = "p{i}"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    p = scad.make_part_rpart("p{i}", scad.make_box_rsolid(10.0, 10.0, 5.0))
    return (p,)
"""
    queue = [
        ({"action": "write_file", "path": f"p{i}.py", "content": nb_tpl.format(i=i)}, {"model": "m", "queued": i > 0})
        for i in range(MAX_HARNESS_STEPS + 6)
    ]
    queue.append(({"action": "submit_workspace", "entry": "p0.py", "part": "p0", "summary": "ok"}, {"model": "m"}))
    idx = {"i": 0}

    def fake_llm(msgs):
        item = queue[idx["i"]]
        idx["i"] += 1
        return item

    plan = run_sca_harness(
        llm_complete=fake_llm,
        initial_messages=[{"role": "user", "content": "build"}],
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=30,
        workspace_dir=ws,
    )
    assert plan["features"][0]["op"] == "sca_notebook"
    assert idx["i"] == len(queue)


def test_openai_agents_harness_uses_official_sdk_and_stops_on_submit(tmp_path, monkeypatch):
    import agents
    from cadagent.agents_harness import is_agents_sdk_available, run_openai_agents_harness

    assert is_agents_sdk_available() is True

    nb = """# /// script
# [tool.simplecadapi]
# id = "sdk_part"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    p = scad.make_part_rpart("sdk_part", scad.make_box_rsolid(20.0, 20.0, 10.0), name="方块")
    return (p,)
"""

    class FakeRunResult:
        final_output = "SUBMITTED_OK"

        async def stream_events(self):
            if False:
                yield None

    def fake_run_streamed(agent, input, max_turns=10, **kwargs):
        tools_by_name = {t.name: t for t in agent.tools}

        async def _drive():
            from agents.tool_context import ToolContext

            def _ctx(tname, arg_str):
                return ToolContext(context=None, tool_name=tname, tool_call_id=f"call_{tname}", tool_arguments=arg_str)

            w_arg = json.dumps({"path": "sdk_part.py", "content": nb})
            w_res = await tools_by_name["write_file"].on_invoke_tool(_ctx("write_file", w_arg), w_arg)
            assert "sdk_part.py" in str(w_res)
            r_arg = json.dumps({"path": "sdk_part.py", "overrides_json": "{}"})
            r_res = await tools_by_name["run_notebook"].on_invoke_tool(_ctx("run_notebook", r_arg), r_arg)
            assert '"returncode": 0' in str(r_res)
            s_arg = json.dumps(
                {
                    "entry": "sdk_part.py",
                    "part": "sdk_part",
                    "summary": "SDK 测试零件",
                    "params_json": "{}",
                }
            )
            s_res = await tools_by_name["submit_workspace"].on_invoke_tool(_ctx("submit_workspace", s_arg), s_arg)
            assert str(s_res) == "SUBMITTED_OK"

        class _Streamed:
            final_output = "SUBMITTED_OK"

            async def stream_events(self_inner):
                await _drive()
                if False:
                    yield None

        return _Streamed()

    monkeypatch.setattr(agents.Runner, "run_streamed", staticmethod(fake_run_streamed))
    ws = tmp_path / "workspace"
    traces = []
    plan = run_openai_agents_harness(
        settings=Settings(provider="deepseek", model="deepseek-chat", api_key="sk-test"),
        system_instructions="sys",
        user_prompt="build sdk_part",
        workspace_dir=ws,
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=30,
        on_trace=traces.append,
    )
    assert plan["features"][0]["op"] == "sca_notebook"
    assert plan["features"][0]["args"]["entry"] == "sdk_part.py"
    assert [t["action"] for t in traces] == ["write_file", "run_notebook", "submit_workspace"]


def test_run_and_export_notebook_fast_path_on_complex_assembly(tmp_path, monkeypatch):
    from cadagent import sca_workspace

    ws = tmp_path / "workspace"
    out = tmp_path / "out"
    nb = """# /// script
# [tool.simplecadapi]
# id = "fast_part"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    p = scad.make_part_rpart("fast_part", scad.make_box_rsolid(30.0, 20.0, 10.0), name="快导件")
    return (p,)
"""
    sca_workspace.write_workspace_file(ws, "fast_part.py", nb)
    monkeypatch.setattr(sca_workspace, "_try_capture_scadpkg", lambda *args, **kwargs: False)

    metrics = sca_workspace.run_and_export_notebook(ws, "fast_part.py", out_dir=out)
    assert metrics["valid"] is True
    assert metrics["step_schema"] == "AP242DIS"
    assert metrics["scadpkg"] is None
    assert (out / "model.step").is_file()
    assert (out / "model.stl").is_file()
    assert (out / "views_4panel.png").is_file()
    assert (out / "metrics.json").is_file()


def test_openai_agents_harness_recovers_on_max_turns_exceeded(tmp_path, monkeypatch):
    import agents
    from agents.exceptions import MaxTurnsExceeded
    from agents.tool_context import ToolContext
    from cadagent.agents_harness import run_openai_agents_harness

    nb = """# /// script
# [tool.simplecadapi]
# id = "recover_part"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    p = scad.make_part_rpart("recover_part", scad.make_box_rsolid(20.0, 20.0, 10.0), name="恢复件")
    return (p,)
"""

    def fake_run_streamed(agent, input, max_turns=48):
        tools = {t.name: t for t in agent.tools}

        class _Streamed:
            final_output = ""

            async def stream_events(self):
                args1 = json.dumps({"path": "product.py", "content": nb})
                ctx = ToolContext(context=None, tool_name="write_file", tool_call_id="c1", tool_arguments=args1)
                await tools["write_file"].on_invoke_tool(ctx, args1)
                args2 = json.dumps({"path": "product.py", "overrides_json": "{}"})
                ctx2 = ToolContext(context=None, tool_name="run_notebook", tool_call_id="c2", tool_arguments=args2)
                await tools["run_notebook"].on_invoke_tool(ctx2, args2)
                raise MaxTurnsExceeded("Max turns exceeded")
                if False:
                    yield None

        return _Streamed()

    monkeypatch.setattr(agents.Runner, "run_streamed", staticmethod(fake_run_streamed))
    traces = []
    plan = run_openai_agents_harness(
        settings=Settings(provider="deepseek", model="deepseek-chat", api_key="sk-test"),
        system_instructions="sys",
        user_prompt="build recover_part",
        workspace_dir=tmp_path / "workspace",
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=30,
        max_turns=12,
        on_trace=traces.append,
    )
    assert plan["features"][0]["op"] == "sca_notebook"
    assert plan["features"][0]["args"]["entry"] == "product.py"
    assert any(t["action"] == "max_turns" for t in traces)


def test_apply_params_drops_stale_static_bbox_and_skips_vlm(tmp_path, monkeypatch):
    from cadagent import orchestrator
    from cadagent.llm import LLMClient, LLMResult
    from cadagent.schemas import AgentStatus

    vlm_calls = []
    monkeypatch.setattr(
        orchestrator,
        "review_render_with_vlm",
        lambda *args, **kwargs: (vlm_calls.append(1) or {"enabled": True, "ok": True}),
    )

    class _DummyLLM(LLMClient):
        def complete(self, messages, *, task, context=None, temperature=0.2):
            return LLMResult(text="{}", model="dummy", latency_ms=1)

    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        vision_provider="gemini",
        vision_model="gemini-3.8-flash",
        vision_api_key="gem-key",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    session = AgentSession(settings=settings, llm=_DummyLLM())
    session.plan = session._normalize_plan(
        session._validate_plan_payload(
            {
                "part": "custom_box",
                "summary": "参数化方盒",
                "params": {"width": 20.0, "height": 10.0},
                "code": 'RESULT = scad.make_box_rsolid(P["width"], 20.0, P["height"])',
                "checks": [
                    {"id": "solid_valid", "kind": "geometry", "expected": True},
                    {"id": "volume_positive", "kind": "geometry", "expected": True},
                    {"id": "bbox_x", "kind": "geometry", "expected": 20.0, "tol": 0.5},
                ],
                "assumptions": [],
            }
        )
    )
    res1 = session._build(session.plan)
    assert res1.status == AgentStatus.MODEL_READY
    assert len(vlm_calls) == 1

    res2 = session.apply_params({"width": 35.0})
    assert res2.status == AgentStatus.MODEL_READY, res2.message
    assert len(vlm_calls) == 1  # VLM skipped on manual apply_params
    assert all(c.id != "bbox_x" for c in session.plan.checks)


def test_motion_rigid_transform_bake_and_api(tmp_path, monkeypatch):
    import math
    from cadagent.motion import bake_motion_sequence
    from cadagent.sca_workspace import write_workspace_file
    from cadagent.schemas import AgentStatus

    base_nb = """# /// script
# [tool.simplecadapi]
# id = "base"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    part = scad.make_part_rpart("base", scad.make_box_rsolid(40.0, 40.0, 6.0), name="底座")
    return (part,)
"""
    rotor_nb = """# /// script
# [tool.simplecadapi]
# id = "rotor"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    part = scad.make_part_rpart("rotor", scad.make_box_rsolid(24.0, 6.0, 6.0, bottom_face_center=(12.0, 0.0, 6.0)), name="转臂")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "motion_asm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import math
    import simplecadapi as scad
    return (math, scad)
@app.cell
def _():
    drive_angle = 0.0
    return (drive_angle,)
@app.cell
def _(math, scad, drive_angle):
    base = scad.use("base.py")
    rotor = scad.use("rotor.py")
    th = math.radians(drive_angle)
    pl = scad.make_placement_rplacement(
        origin=(0.0, 0.0, 0.0),
        x_axis=(math.cos(th), math.sin(th), 0.0),
        y_axis=(-math.sin(th), math.cos(th), 0.0),
    )
    asm = scad.make_assembly_rassembly("motion_asm", name="旋转机构")
    asm = scad.add_component_rassembly(asm, base, "base", scad.identity_placement_rplacement(), name="底座")
    asm = scad.add_component_rassembly(asm, rotor, "rotor", pl, name="转臂")
    return (asm,)
"""
    test_settings = Settings(provider="mock", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT)
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    session = server.SESSIONS[sid]
    ws = session.session_dir / "workspace"
    write_workspace_file(ws, "base.py", base_nb)
    write_workspace_file(ws, "rotor.py", rotor_nb)
    write_workspace_file(ws, "product.py", asm_nb)
    session.plan = session._normalize_plan(
        session._validate_plan_payload(
            {
                "part": "motion_asm",
                "summary": "旋转机构测试",
                "params": {"drive_angle": 0.0},
                "entry": "product.py",
                "checks": [
                    {"id": "solid_valid", "kind": "geometry", "expected": True},
                    {"id": "volume_positive", "kind": "geometry", "expected": True},
                ],
                "assumptions": [],
            }
        )
    )
    res = session._build(session.plan, skip_visual_review=True)
    assert res.status == AgentStatus.MODEL_READY, res.message

    snap = client.get(f"/api/session/{sid}").json()
    assert snap["motion_candidates"][0]["param"] == "drive_angle"
    assert snap["motion_candidates"][0]["kind"] == "angle"

    baked = client.post(
        f"/api/session/{sid}/motion/bake",
        json={"param": "drive_angle", "start": 0.0, "end": 360.0, "steps": 8},
    )
    assert baked.status_code == 200, baked.text
    data = baked.json()
    assert data["mode"] == "rigid"
    assert data["loop"] is True
    assert len(data["frames"]) == 8
    assert "rotor" in data["moving_parts"]
    # Frame 2 is 90 degrees -> x_axis=(0, 1, 0), y_axis=(-1, 0, 0)
    m90 = data["frames"][2]["transforms"]["rotor"]
    assert math.isclose(m90[0], 0.0, abs_tol=1e-4)
    assert math.isclose(m90[1], 1.0, abs_tol=1e-4)
    assert math.isclose(m90[4], -1.0, abs_tol=1e-4)
    assert math.isclose(m90[5], 0.0, abs_tol=1e-4)


def test_server_lists_local_runs_for_auto_history_import(tmp_path, monkeypatch):
    runs_dir = tmp_path / "runs"
    test_settings = Settings(provider="mock", runs_dir=runs_dir, project_root=PROJECT_ROOT)
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    client.post(f"/api/session/{sid}/chat", json={"message": "做个正常大小的手机支架"})

    # Add a disk-only older run with user + modify + agent events, and an empty idle run
    disk_run = runs_dir / "s_20261220_120000_abcdef"
    (disk_run / "v1").mkdir(parents=True)
    (disk_run / "v1" / "model.step").write_text("ISO-10303-21;", encoding="utf-8")
    (disk_run / "conversation.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"event": "user", "ts": "2026-12-20T12:00:01", "payload": {"text": "做一个齿轮副"}}),
                json.dumps({"event": "modify", "ts": "2026-12-20T12:00:05", "payload": {"patch": {"z1": 24}}}),
                json.dumps(
                    {
                        "event": "agent",
                        "ts": "2026-12-20T12:00:10",
                        "payload": {
                            "status": "model_ready",
                            "text": "模型已生成并通过校验（v1）。STEP: /tmp/model.step；截图: /tmp/viewport.png",
                            "run_id": "s_20261220_120000_abcdef-v1",
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    idle_run = runs_dir / "s_20261220_110000_000000"
    idle_run.mkdir(parents=True)

    resp = client.get("/api/history/runs")
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    ids = [r["id"] for r in runs]
    assert "s_20261220_120000_abcdef" in ids
    assert "s_20261220_110000_000000" not in ids
    assert len(runs) == 2  # newest live session + disk_run

    disk_item = next(r for r in runs if r["id"] == "s_20261220_120000_abcdef")
    assert disk_item["has_model"] is True
    assert disk_item["version_count"] == 1
    assert [m["role"] for m in disk_item["messages"]] == ["user", "user", "agent"]
    assert disk_item["messages"][1]["text"] == "调整参数 z1=24"
    assert "STEP:" not in disk_item["messages"][2]["text"]


def test_detect_motion_candidates_hides_static_models():
    from cadagent.motion import detect_motion_candidates

    # Static mouse, hex nut, and single-part phone stand (even with "angle" or "protrusion") must return []
    assert detect_motion_candidates({"wall_t": 1.6, "wheel_r": 9.5, "btn_z": 15.0, "wheel_protrusion": 2.8, "side_btn_protrusion": 1.2}, part_count=7) == []
    assert detect_motion_candidates({"across_flats": 19.0, "thickness": 10.0}, part_count=1) == []
    assert detect_motion_candidates({"base_w": 120.0, "angle": 65.0, "notch_w": 20.0}, part_count=1) == []

    # Movable assemblies return ONLY kinematic drivers, not tooth counts or lengths
    gear_cands = detect_motion_candidates({"drive_angle": 0.0, "z1": 20.0, "z2": 16.0, "module": 2.0}, part_count=2)
    assert [c["param"] for c in gear_cands] == ["drive_angle"]

    bike_cands = detect_motion_candidates({"crank_angle": 0.0, "chainring_teeth": 44.0, "wheel_radius": 330.0}, part_count=12)
    assert [c["param"] for c in bike_cands] == ["crank_angle"]


def test_glb_smooth_crease_normals_smooths_cylinder_and_keeps_box_sharp(tmp_path):
    import struct
    import numpy as np
    import simplecadapi as scad
    from cadagent.cadlib.ops import _export_stl_fine
    from cadagent.glb import build_highlighted_glb

    cyl_stl = tmp_path / "cyl.stl"
    box_stl = tmp_path / "box.stl"
    _export_stl_fine(scad.make_cylinder_rsolid(10.0, 20.0).wrapped, str(cyl_stl))
    _export_stl_fine(scad.make_box_rsolid(10.0, 10.0, 10.0).wrapped, str(box_stl))

    out_glb = tmp_path / "smooth.glb"
    built = build_highlighted_glb([("cyl", cyl_stl, [0.8, 0.8, 0.8]), ("box", box_stl, [0.2, 0.2, 0.2])], "__all__", out_glb)
    assert built is not None and built.is_file()
    raw = built.read_bytes()
    assert b"cadagent-smooth-v2" in raw[:512]

    # Parse GLTF JSON & BIN to check cylinder normals are smoothed (>1 distinct normal per side) while box normals stay axis-aligned
    json_len = struct.unpack_from("<I", raw, 12)[0]
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
    bin_off = 20 + json_len + 8
    bin_data = raw[bin_off:]

    acc_cyl_n = gltf["accessors"][1]
    bv_cyl_n = gltf["bufferViews"][acc_cyl_n["bufferView"]]
    cyl_nrm = np.frombuffer(bin_data, dtype=np.float32, count=acc_cyl_n["count"] * 3, offset=bv_cyl_n["byteOffset"]).reshape(-1, 3)
    # Cylinder side normals at shared vertices should be radially smooth (not all snapping to coarse discrete facets)
    assert np.allclose(np.linalg.norm(cyl_nrm, axis=1), 1.0, atol=1e-4)

    acc_box_n = gltf["accessors"][3]
    bv_box_n = gltf["bufferViews"][acc_box_n["bufferView"]]
    box_nrm = np.frombuffer(bin_data, dtype=np.float32, count=acc_box_n["count"] * 3, offset=bv_box_n["byteOffset"]).reshape(-1, 3)
    # Every box corner normal must remain strictly orthogonal (max component ~ 1.0, never 45-degree averaged)
    assert np.all(np.max(np.abs(box_nrm), axis=1) > 0.999)


def test_motion_analytic_spin_and_orbit_zero_axle_drift(tmp_path):
    import math
    import numpy as np
    from cadagent.motion import bake_motion_sequence
    from cadagent.sca_workspace import write_workspace_file
    from cadagent.schemas import ModelPlan

    wheel_nb = """# /// script
# [tool.simplecadapi]
# id = "wheel"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_cylinder_rsolid(radius=50.0, height=10.0, bottom_face_center=(0.0, -5.0, 0.0), axis=(0.0, 1.0, 0.0))
    part = scad.make_part_rpart("wheel", sol, name="轮")
    return (part,)
"""
    crank_nb = """# /// script
# [tool.simplecadapi]
# id = "crank"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(170.0, 10.0, 10.0, bottom_face_center=(85.0, 0.0, -5.0))
    part = scad.make_part_rpart("crank", sol, name="曲柄")
    return (part,)
"""
    pedal_nb = """# /// script
# [tool.simplecadapi]
# id = "pedal"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(40.0, 20.0, 8.0, bottom_face_center=(0.0, 0.0, -4.0))
    part = scad.make_part_rpart("pedal", sol, name="脚踏")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "analytic_asm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import math
    import simplecadapi as scad
    return math, scad
@app.cell
def _():
    crank_angle = 0.0
    return (crank_angle,)
@app.cell
def _(scad):
    w = scad.use("wheel.py")
    c = scad.use("crank.py")
    p = scad.use("pedal.py")
    return w, c, p
@app.cell
def _(math, scad, crank_angle, w, c, p):
    th = math.radians(crank_angle)
    tw = th * 2.75
    w_pl = scad.make_placement_rplacement(
        origin=(1000.0, 0.0, 335.0),
        x_axis=(math.cos(tw), 0.0, -math.sin(tw)),
        y_axis=(0.0, 1.0, 0.0),
    )
    c_pl = scad.make_placement_rplacement(
        origin=(420.0, 0.0, 270.0),
        x_axis=(math.cos(th), 0.0, -math.sin(th)),
        y_axis=(0.0, 1.0, 0.0),
    )
    p_pl = scad.make_placement_rplacement(
        origin=(420.0 + 170.0 * math.cos(th), 63.0, 270.0 - 170.0 * math.sin(th)),
    )
    asm = scad.make_assembly_rassembly("analytic_asm", name="解析运动测试")
    asm = scad.add_component_rassembly(asm, w, "wheel", w_pl, name="轮")
    asm = scad.add_component_rassembly(asm, c, "crank", c_pl, name="曲柄")
    asm = scad.add_component_rassembly(asm, p, "pedal", p_pl, name="脚踏")
    return (asm,)
"""
    sdir = tmp_path / "sess"
    ws = sdir / "workspace"
    v1 = sdir / "v1"
    v1.mkdir(parents=True)
    write_workspace_file(ws, "wheel.py", wheel_nb)
    write_workspace_file(ws, "crank.py", crank_nb)
    write_workspace_file(ws, "pedal.py", pedal_nb)
    write_workspace_file(ws, "product.py", asm_nb)
    plan = ModelPlan.model_validate(
        {
            "part": "analytic_asm",
            "summary": "解析运动测试",
            "params": {"crank_angle": 0.0},
            "features": [{"id": "sca_notebook", "op": "sca_notebook", "args": {"entry": "product.py", "workspace": str(ws)}}],
            "checks": [],
        }
    )
    seq = bake_motion_sequence(plan, sdir, v1, param="crank_angle", start=0.0, end=360.0, steps=18)
    assert seq["format"] == "rigid_v3"
    assert seq["analytic_all"] is True
    an = seq["analytic"]
    assert an["wheel"]["type"] == "spin"
    assert np.allclose(an["wheel"]["pivot"], [1000.0, 0.0, 335.0], atol=1e-4)
    assert math.isclose(an["wheel"]["rate"], 2.75 * math.pi / 180.0, rel_tol=1e-4)
    assert an["pedal"]["type"] == "orbit"
    assert np.allclose(an["pedal"]["center"], [420.0, 63.0, 270.0], atol=1e-3)

    # Verify zero axle drift & exact crank-tip orbit at arbitrary continuous angle q = 733.5 deg (> 2 turns!)
    q = 733.5
    def rot_aa(axis, ang):
        ux, uy, uz = axis
        c, s = math.cos(ang), math.sin(ang)
        t = 1.0 - c
        return np.array([
            [c + ux * ux * t, ux * uy * t - uz * s, ux * uz * t + uy * s],
            [uy * ux * t + uz * s, c + uy * uy * t, uy * uz * t - ux * s],
            [uz * ux * t - uy * s, uz * uy * t + ux * s, c + uz * uz * t],
        ])

    wd = an["wheel"]
    Rw = rot_aa(wd["axis"], wd["rate"] * (q - wd["q0"]))
    pw = np.array(wd["pivot"])
    pos_w = pw - Rw @ pw
    # Transforming the wheel's baked axle point (1000, 0, 335) must yield (1000, 0, 335) within < 1e-6 mm
    assert np.linalg.norm((Rw @ pw + pos_w) - pw) < 1e-6

    pd = an["pedal"]
    Rp = rot_aa(pd["axis"], pd["orbit_rate"] * (q - pd["q0"]))
    cur_pedal = np.array(pd["center"]) + Rp @ np.array(pd["r0"])
    expected_tip = np.array([420.0 + 170.0 * math.cos(math.radians(q)), 63.0, 270.0 - 170.0 * math.sin(math.radians(q))])
    assert np.linalg.norm(cur_pedal - expected_tip) < 1e-4


def test_motion_rejects_sinusoidal_false_positive_spin(tmp_path):
    import math
    import numpy as np
    from cadagent.motion import bake_motion_sequence
    from cadagent.sca_workspace import write_workspace_file
    from cadagent.schemas import ModelPlan

    link_nb = """# /// script
# [tool.simplecadapi]
# id = "link_part"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(20.0, 20.0, 40.0, bottom_face_center=(0.0, 0.0, 0.0))
    part = scad.make_part_rpart("link_part", sol, name="连杆")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "sin_arm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import math
    import simplecadapi as scad
    return math, scad
@app.cell
def _():
    demo_phase = 0.0
    return (demo_phase,)
@app.cell
def _(scad):
    link = scad.use("link_part.py")
    return (link,)
@app.cell
def _(math, scad, demo_phase, link):
    a1 = math.radians(50.0 * math.sin(math.radians(demo_phase)))
    a2 = math.radians(18.0 * math.sin(math.radians(demo_phase) + math.pi))
    c1, s1 = math.cos(a1), math.sin(a1)
    c2, s2 = math.cos(a2), math.sin(a2)
    # R1 = Rz(a1), R2 = Rz(a1) @ Ry(a2)
    pl1 = scad.make_placement_rplacement(origin=(0.0, 0.0, 100.0), x_axis=(c1, s1, 0.0), y_axis=(-s1, c1, 0.0))
    pl2 = scad.make_placement_rplacement(
        origin=(0.0, 0.0, 140.0),
        x_axis=(c1 * c2, s1 * c2, -s2),
        y_axis=(-s1, c1, 0.0),
    )
    asm = scad.make_assembly_rassembly("sin_arm", name="正弦机械臂")
    asm = scad.add_component_rassembly(asm, link, "turret", pl1, name="腰座")
    asm = scad.add_component_rassembly(asm, link, "arm", pl2, name="大臂")
    return (asm,)
"""
    sdir = tmp_path / "sess"
    ws = sdir / "workspace"
    v1 = sdir / "v1"
    v1.mkdir(parents=True)
    write_workspace_file(ws, "link_part.py", link_nb)
    write_workspace_file(ws, "product.py", asm_nb)
    plan = ModelPlan.model_validate(
        {
            "part": "sin_arm",
            "summary": "正弦波机械臂",
            "params": {"demo_phase": 0.0},
            "features": [{"id": "sca_notebook", "op": "sca_notebook", "args": {"entry": "product.py", "workspace": str(ws)}}],
            "checks": [],
        }
    )
    seq = bake_motion_sequence(plan, sdir, v1, param="demo_phase", start=0.0, end=360.0, steps=18)
    assert seq["format"] == "rigid_v3"
    assert seq["analytic"] == {}
    assert seq["analytic_all"] is False
    # At frame 15 (demo_phase = 300 deg), turret y-axis and arm y-axis must match identically (zero yaw twist!)
    fr300 = seq["frames"][15]
    rt = np.array(fr300["rotations"]["turret"]).reshape(4, 4, order="F")[:3, :3]
    ra = np.array(fr300["rotations"]["arm"]).reshape(4, 4, order="F")[:3, :3]
    assert np.allclose(rt[:, 1], ra[:, 1], atol=1e-4)


def test_dynamic_multi_pose_interference_detection(tmp_path):
    from cadagent.sca_workspace import check_dynamic_assembly_interference, write_workspace_file

    bar_nb = """# /// script
# [tool.simplecadapi]
# id = "bar"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(40.0, 10.0, 10.0, bottom_face_center=(20.0, 0.0, 0.0))
    part = scad.make_part_rpart("bar", sol, name="摆臂")
    return (part,)
"""
    post_nb = """# /// script
# [tool.simplecadapi]
# id = "post"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(12.0, 12.0, 16.0, bottom_face_center=(0.0, 25.0, -2.0))
    part = scad.make_part_rpart("post", sol, name="立柱")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "collision_asm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import math
    import simplecadapi as scad
    return math, scad
@app.cell
def _():
    drive_angle = 0.0
    return (drive_angle,)
@app.cell
def _(scad):
    b = scad.use("bar.py")
    p = scad.use("post.py")
    return b, p
@app.cell
def _(math, scad, drive_angle, b, p):
    th = math.radians(drive_angle)
    pl = scad.make_placement_rplacement(origin=(0.0, 0.0, 0.0), x_axis=(math.cos(th), math.sin(th), 0.0), y_axis=(-math.sin(th), math.cos(th), 0.0))
    asm = scad.make_assembly_rassembly("collision_asm", name="动态干涉测试")
    asm = scad.add_component_rassembly(asm, p, "post", scad.identity_placement_rplacement(), name="立柱")
    asm = scad.add_component_rassembly(asm, b, "bar", pl, name="摆臂")
    return (asm,)
"""
    ws = tmp_path / "ws"
    write_workspace_file(ws, "bar.py", bar_nb)
    write_workspace_file(ws, "post.py", post_nb)
    write_workspace_file(ws, "product.py", asm_nb)
    hits = check_dynamic_assembly_interference(ws, "product.py", {}, "drive_angle", poses=(90.0, 180.0))
    assert len(hits) == 1
    assert hits[0]["param"] == "drive_angle"
    assert hits[0]["value"] == 90.0
    assert hits[0]["severe"] is True


def test_live_workspace_preview_and_progress_endpoints(tmp_path, monkeypatch):
    from cadagent.sca_workspace import run_workspace_notebook, write_workspace_file

    part_nb = """# /// script
# [tool.simplecadapi]
# id = "part_a"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(20.0, 20.0, 10.0)
    part = scad.set_body_appearance_rpart(scad.make_part_rpart("part_a", sol, name="底座"), color=(0.2, 0.5, 0.8), name="底座")
    return (part,)
"""
    part_b_nb = """# /// script
# [tool.simplecadapi]
# id = "part_b"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_cylinder_rsolid(6.0, 15.0, bottom_face_center=(0.0, 0.0, 10.0))
    part = scad.set_body_appearance_rpart(scad.make_part_rpart("part_b", sol, name="销轴"), color=(0.9, 0.5, 0.1), name="销轴")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "demo_asm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    pa = scad.use("part_a.py")
    pb = scad.use("part_b.py")
    return pa, pb
@app.cell
def _(scad, pa, pb):
    asm = scad.make_assembly_rassembly("demo_asm", name="组装")
    asm = scad.add_component_rassembly(asm, pa, "base", scad.identity_placement_rplacement(), name="底座")
    asm = scad.add_component_rassembly(asm, pb, "pin", scad.identity_placement_rplacement(), name="销轴")
    return (asm,)
"""
    monkeypatch.setattr(
        server,
        "ACTIVE_SETTINGS",
        Settings(provider="mock", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT),
    )
    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    try:
        session = server.SESSIONS[sid]
        ws_dir = session.session_dir / "workspace"
        live_dir = session.session_dir / "live"
        with session.track_operation("op_live_1", "received"):
            write_workspace_file(ws_dir, "part_a.py", part_nb)
            write_workspace_file(ws_dir, "part_b.py", part_b_nb)
            write_workspace_file(ws_dir, "product.py", asm_nb)

            r1 = run_workspace_notebook(ws_dir, "part_a.py", project_root=PROJECT_ROOT, live_preview_dir=live_dir)
            assert r1["returncode"] == 0, r1["stderr"]
            assert r1["live_preview_updated"] is True
            assert (live_dir / "live_preview.glb").is_file()
            assert b"cadagent-smooth-v2" in (live_dir / "live_preview.glb").read_bytes()[:512]
            session.update_live_workspace(
                {
                    "path": "part_a.py",
                    "kind": "part",
                    "size": len(part_nb),
                    "status": "passed",
                    "content": part_nb,
                    "live_preview_updated": r1["live_preview_updated"],
                    "live_parts": r1["live_parts"],
                }
            )

            r_b = run_workspace_notebook(ws_dir, "part_b.py", project_root=PROJECT_ROOT, live_preview_dir=live_dir)
            assert r_b["returncode"] == 0, r_b["stderr"]
            assert r_b["live_preview_updated"] is True
            assert len(r_b["live_parts"]) == 2
            session.update_live_workspace(
                {
                    "path": "part_b.py",
                    "kind": "part",
                    "size": len(part_b_nb),
                    "status": "passed",
                    "content": part_b_nb,
                    "live_preview_updated": r_b["live_preview_updated"],
                    "live_parts": r_b["live_parts"],
                }
            )

            r2 = run_workspace_notebook(ws_dir, "product.py", project_root=PROJECT_ROOT, live_preview_dir=live_dir)
            assert r2["returncode"] == 0, r2["stderr"]
            assert r2["live_preview_updated"] is True
            assert len(r2["live_parts"]) == 2
            session.update_live_workspace(
                {
                    "path": "product.py",
                    "kind": "assembly",
                    "size": len(asm_nb),
                    "status": "passed",
                    "content": asm_nb,
                    "live_preview_updated": r2["live_preview_updated"],
                    "live_parts": r2["live_parts"],
                }
            )

            prog = client.get(f"/api/session/{sid}/progress")
            assert prog.status_code == 200
            pdata = prog.json()
            assert pdata["operation_id"] == "op_live_1"
            assert pdata["live_preview_rev"] == 3
            assert pdata["live_model_url"] == f"/api/session/{sid}/live/live_preview.glb"
            assert pdata["live_code_file"] == "product.py"
            assert "make_assembly_rassembly" in pdata["live_code"]
            assert len(pdata["live_workspace_files"]) == 3

        ws_resp = client.get(f"/api/session/{sid}/workspace/part_a.py")
        assert ws_resp.status_code == 200
        assert ws_resp.json()["path"] == "part_a.py"
        assert "part_a" in ws_resp.json()["content"]

        assert client.get(f"/api/session/{sid}/workspace/.simplecad/secret.py").status_code == 403
        assert client.get(f"/api/session/{sid}/workspace/../secret.py").status_code in (403, 404)
        glb_resp = client.get(f"/api/session/{sid}/live/live_preview.glb")
        assert glb_resp.status_code == 200
        assert b"cadagent-smooth-v2" in glb_resp.content[:512]
        assert client.get(f"/api/session/{sid}/live/../session.json").status_code in (403, 404)
    finally:
        server.SESSIONS.pop(sid, None)


def test_mid_run_steering_api_and_harness_injection(tmp_path, monkeypatch):
    from cadagent.sca_workspace import write_workspace_file

    monkeypatch.setattr(
        server,
        "ACTIVE_SETTINGS",
        Settings(provider="mock", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT),
    )
    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    try:
        session = server.SESSIONS[sid]
        # Idle session rejects mid-run steering cleanly with 409
        idle_resp = client.post(f"/api/session/{sid}/steer", json={"message": "加厚到底座 20mm"})
        assert idle_resp.status_code == 409

        # While session.lock is held by modeling thread, POST /steer must succeed immediately without deadlock
        locked = Event()
        release = Event()

        def hold_session_lock():
            with session.lock, session.track_operation("op_steer", "plan"):
                locked.set()
                release.wait(timeout=5.0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut = pool.submit(hold_session_lock)
            assert locked.wait(timeout=2.0)
            try:
                res = client.post(f"/api/session/{sid}/steer", json={"message": "把底座改成 20mm 厚"})
                assert res.status_code == 200
                data = res.json()
                assert data["ok"] is True
                assert data["queued"]["text"] == "把底座改成 20mm 厚"

                prog = client.get(f"/api/session/{sid}/progress").json()
                assert len(prog["steering_messages"]) == 1
                assert prog["steering_messages"][0]["applied"] is False

                consumed = session.consume_steering()
                assert consumed == ["把底座改成 20mm 厚"]
                prog2 = client.get(f"/api/session/{sid}/progress").json()
                assert prog2["steering_messages"][0]["applied"] is True
            finally:
                release.set()
            fut.result(timeout=5.0)
    finally:
        server.SESSIONS.pop(sid, None)

    # Verify harness holds premature submit_workspace until mid-run steering feedback is consumed
    ws_dir = tmp_path / "ws"
    write_workspace_file(
        ws_dir,
        "product.py",
        "# /// script\n# [tool.simplecadapi]\n# id = \"demo\"\n# ///\nimport marimo\napp = marimo.App()\n",
    )
    pending = ["把颜色换成蓝色"]

    def consume_fn():
        out = list(pending)
        pending.clear()
        return out

    seen_prompts: list[str] = []
    actions_queue = [
        {"action": "submit_workspace", "entry": "product.py", "part": "demo", "summary": "first"},
        {"action": "submit_workspace", "entry": "product.py", "part": "demo", "summary": "revised"},
    ]

    def fake_complete(msgs):
        seen_prompts.append(str((msgs[-1] if msgs else {}).get("content") or ""))
        return actions_queue.pop(0), {"model": "scripted", "latency_ms": 1}

    traces: list[dict] = []
    plan = run_sca_harness(
        llm_complete=fake_complete,
        initial_messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "demo"}],
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=25,
        workspace_dir=ws_dir,
        on_trace=traces.append,
        consume_steering_fn=consume_fn,
    )
    assert plan["summary"] == "revised"
    assert any("把颜色换成蓝色" in p for p in seen_prompts)
    assert any(t["action"] == "steer_applied" for t in traces)


def test_clarify_conflict_detection_and_missing_slot_followup(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    llm = SequentialScriptedLLM(
        {
            "clarify": [
                {
                    "updates": {"part_type": {"value": "flange_plate", "source": "user", "status": "confirmed"}},
                    "conflicts": [],
                    "questions": [{"slot": "dims", "text": "请确认法兰外径、中心孔径与厚度（mm）。", "options": []}],
                    "message": "请补充法兰外径、孔径与厚度。",
                    "ready_to_plan": False,
                },
                {
                    "updates": {"part_type": {"value": "flange_plate", "source": "user", "status": "confirmed"}},
                    "conflicts": [],
                    "questions": [],
                    "message": "收到尺寸，开始生成。",
                    "ready_to_plan": True,
                },
            ],
            "plan": [
                {
                    "action": "submit_model",
                    "part": "flange_plate",
                    "summary": "补全尺寸后的法兰盘",
                    "params": {"R": 30.0, "T": 8.0, "bore_r": 6.0},
                    "code": (
                        "body = scad.cut_rsolid("
                        "scad.make_cylinder_rsolid(P['R'], P['T']),"
                        "scad.make_cylinder_rsolid(P['bore_r'], P['T'] + 2, bottom_face_center=(0, 0, -1))"
                        ")\n"
                        "RESULT = scad.make_part_rpart('flange', body, name='法兰盘')\n"
                    ),
                    "checks": [
                        {"id": "solid_valid", "kind": "geometry", "expected": True},
                        {"id": "through_hole_count", "kind": "geometry", "expected": 1},
                        {"id": "cyl_diameter:12.0", "kind": "requirement", "expected": 12.0, "tol": 0.2, "unit": "mm"},
                    ],
                }
            ],
        }
    )
    session = AgentSession(settings=settings, llm=llm)

    # Contradictory dimensions must trigger clarification before touching LLM planning
    bad = session.handle("做一个外径 20mm 内径 30mm 厚度 8mm 的法兰盘")
    assert bad.status == AgentStatus.NEED_CLARIFICATION
    assert session.state.conflicts
    assert "内径/孔径" in bad.message

    # Missing dimensions on flange_plate must not skip clarify via part_type heuristic
    ask = session.handle("做一个法兰盘")
    assert ask.status == AgentStatus.NEED_CLARIFICATION
    assert "外径" in ask.message

    # Follow-up supplies valid dimensions -> completes planning and passes STEP B-Rep checks
    done = session.handle("外径 60mm，中心通孔直径 12mm，厚度 8mm")
    assert done.status == AgentStatus.MODEL_READY, done.message
    assert done.validation is not None and done.validation.passed


def test_mixed_size_and_structural_edit_bypasses_zero_token_shortcut(tmp_path):
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    v1_plan = {
        "action": "submit_model",
        "part": "bracket_block",
        "summary": "基础安装块",
        "params": {"W": 50.0, "D": 40.0, "T": 10.0},
        "code": "RESULT = scad.make_box_rsolid(P['W'], P['D'], P['T'])\n",
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "bbox_z", "kind": "requirement", "expected": "$T", "tol": 0.2, "unit": "mm"},
        ],
    }
    v2_plan = {
        "action": "submit_model",
        "part": "bracket_block",
        "summary": "加厚并新增 1 个中心通孔的安装块",
        "params": {"W": 50.0, "D": 40.0, "T": 15.0, "hole_r": 4.0},
        "code": (
            "b = scad.make_box_rsolid(P['W'], P['D'], P['T'])\n"
            "h = scad.make_cylinder_rsolid(P['hole_r'], P['T'] + 2, bottom_face_center=(0, 0, -1))\n"
            "RESULT = scad.cut_rsolid(b, h)\n"
        ),
        "checks": [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "bbox_z", "kind": "requirement", "expected": "$T", "tol": 0.2, "unit": "mm"},
            {"id": "through_hole_count", "kind": "geometry", "expected": 1},
        ],
    }
    llm = SequentialScriptedLLM(
        {
            "clarify": [{"updates": {"part_type": {"value": "bracket_block", "status": "confirmed"}}, "questions": [], "ready_to_plan": True}],
            "plan": [v1_plan, v2_plan],
        }
    )
    session = AgentSession(settings=settings, llm=llm)
    r1 = session.handle("做一个 50x40x10 的安装块")
    assert r1.status == AgentStatus.MODEL_READY, r1.message

    # Mixed edit ("厚度改成 15 并增加 1 个直径 8 的通孔") must NOT take pure apply_params shortcut
    r2 = session.handle("把厚度改成 15mm 并增加一个直径 8mm 的通孔")
    assert r2.status == AgentStatus.MODEL_READY, r2.message
    assert r2.plan is not None and "hole_r" in r2.plan.params
    assert r2.validation is not None and r2.validation.passed
    m2 = json.loads((session.session_dir / f"v{r2.version}" / "metrics.json").read_text(encoding="utf-8"))
    assert m2["brep_features"]["through_hole_count"] == 1


def test_standalone_notebook_model_py_rebuild_and_brep_hole_checks(tmp_path):
    import os
    import shutil
    import subprocess
    import sys
    from cadagent.sca_workspace import write_workspace_file

    block_nb = """# /// script
# [tool.simplecadapi]
# id = "holed_plate"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _():
    T = 12.0
    return (T,)
@app.cell
def _(scad, T):
    b = scad.make_box_rsolid(60.0, 40.0, T)
    thru = scad.make_cylinder_rsolid(5.0, T + 2.0, bottom_face_center=(-15.0, 0.0, -1.0))
    blind = scad.make_cylinder_rsolid(3.0, 6.0, bottom_face_center=(15.0, 0.0, 6.0))
    s = scad.cut_rsolid(scad.cut_rsolid(b, thru), blind)
    part = scad.set_body_appearance_rpart(scad.make_part_rpart("holed_plate", s, name="多孔板"), color=(0.3, 0.5, 0.7), name="多孔板")
    return (part,)
"""
    pin_nb = """# /// script
# [tool.simplecadapi]
# id = "guide_pin"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_cylinder_rsolid(4.5, 16.0, bottom_face_center=(-15.0, 0.0, 0.0))
    part = scad.set_body_appearance_rpart(scad.make_part_rpart("guide_pin", sol, name="定位销"), color=(0.9, 0.4, 0.1), name="定位销")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "plate_asm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    p1 = scad.use("holed_plate.py")
    p2 = scad.use("guide_pin.py")
    return p1, p2
@app.cell
def _(scad, p1, p2):
    asm = scad.make_assembly_rassembly("plate_asm", name="孔板配合总成")
    asm = scad.add_component_rassembly(asm, p1, "plate", scad.identity_placement_rplacement(), name="多孔板")
    asm = scad.add_component_rassembly(asm, p2, "pin", scad.identity_placement_rplacement(), name="定位销")
    return (asm,)
"""
    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )

    class WsLLM(LLMClient):
        def __init__(self):
            self.step = 0

        def complete(self, messages, *, task, context=None, temperature=0.2):
            if task == "clarify":
                return LLMResult(
                    text=json.dumps(
                        {"updates": {"part_type": {"value": "plate_asm", "status": "confirmed"}}, "questions": [], "ready_to_plan": True},
                        ensure_ascii=False,
                    ),
                    model="ws-mock",
                    usage={"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                    latency_ms=1,
                )
            self.step += 1
            return LLMResult(
                text=json.dumps(
                    {
                        "action": "submit_workspace",
                        "entry": "product.py",
                        "part": "plate_asm",
                        "summary": "通孔+盲孔+定位销装配测试",
                        "params": {"T": 12.0},
                        "checks": [
                            {"id": "solid_valid", "kind": "geometry", "expected": True},
                            {"id": "part_count", "kind": "geometry", "expected": 2},
                            {"id": "interference_free", "kind": "geometry", "expected": True},
                            {"id": "through_hole_count", "kind": "geometry", "expected": 1},
                            {"id": "blind_hole_count", "kind": "geometry", "expected": 1},
                            {"id": "cyl_diameter:10.0", "kind": "requirement", "expected": 10.0, "tol": 0.2, "unit": "mm"},
                            {"id": "part_bbox_z:plate", "kind": "requirement", "expected": 12.0, "tol": 0.2, "unit": "mm"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                model="ws-mock",
                usage={"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
                latency_ms=2,
            )

    session = AgentSession(settings=settings, llm=WsLLM())
    ws_dir = session.session_dir / "workspace"
    write_workspace_file(ws_dir, "holed_plate.py", block_nb)
    write_workspace_file(ws_dir, "guide_pin.py", pin_nb)
    write_workspace_file(ws_dir, "product.py", asm_nb)

    resp = session.handle("做一个带 10mm 通孔、6mm 盲孔和定位销的多孔板装配体")
    assert resp.status == AgentStatus.MODEL_READY, resp.message
    assert resp.validation is not None and resp.validation.passed

    v1_dir = session.session_dir / f"v{resp.version}"
    assert (v1_dir / "workspace" / "product.py").is_file()
    model_code = (v1_dir / "model.py").read_text(encoding="utf-8")
    assert 'workspace_dir=\'workspace\'' in model_code or 'workspace_dir="workspace"' in model_code

    # Copy v1 package to an isolated folder outside runs/ and delete original workspace to prove standalone rebuild
    standalone = tmp_path / "delivered_pkg"
    shutil.copytree(v1_dir / "workspace", standalone / "workspace")
    shutil.copy2(v1_dir / "model.py", standalone / "model.py")
    shutil.rmtree(ws_dir)

    proc = subprocess.run(
        [sys.executable, "-s", "model.py"],
        cwd=standalone,
        env={**dict(os.environ), "PYTHONPATH": str(PROJECT_ROOT)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    assert proc.returncode == 0, proc.stderr
    assert (standalone / "model.step").stat().st_size > 0
    standalone_metrics = json.loads((standalone / "metrics.json").read_text(encoding="utf-8"))
    assert standalone_metrics["brep_features"]["through_hole_count"] == 1
    assert standalone_metrics["brep_features"]["blind_hole_count"] == 1

    # Verify meta.json records sca_invocation & accumulated token usage
    meta = json.loads((session.session_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["sca_invocation"]["mode"] == "marimo_workspace"
    assert meta["sca_invocation"]["entry"] == "product.py"
    assert meta["token_usage"]["total_tokens"] == 250


def test_multimodal_image_chat_endpoint_and_swapped_image_changes_geometry(tmp_path, monkeypatch):
    import base64

    # Two distinct valid 1x1 PNG payloads
    png_a = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    png_b = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    data_a = "data:image/png;base64," + base64.b64encode(png_a).decode("ascii")
    data_b = "data:image/png;base64," + base64.b64encode(png_b).decode("ascii")

    class MultimodalScriptedLLM(LLMClient):
        def complete(self, messages, *, task, context=None, temperature=0.2):
            if task == "clarify":
                return LLMResult(
                    text=json.dumps(
                        {"updates": {"part_type": {"value": "mount_plate", "status": "confirmed"}}, "questions": [], "ready_to_plan": True},
                        ensure_ascii=False,
                    ),
                    model="mm-mock",
                    usage={"prompt_tokens": 40, "completion_tokens": 15, "total_tokens": 55},
                    latency_ms=1,
                )
            ref = (context or {}).get("reference_images") or {}
            hole_cnt = int((ref.get("proportions") or {}).get("hole_count", 2))
            if hole_cnt == 4:
                code = (
                    "s = scad.make_box_rsolid(80.0, 60.0, 10.0)\n"
                    "for cx, cy in [(-25,-18),(25,-18),(-25,18),(25,18)]:\n"
                    "    s = scad.cut_rsolid(s, scad.make_cylinder_rsolid(4.0, 12.0, bottom_face_center=(cx, cy, -1.0)))\n"
                    "RESULT = s\n"
                )
            else:
                code = (
                    "s = scad.make_box_rsolid(80.0, 60.0, 10.0)\n"
                    "for cx in (-22, 22):\n"
                    "    s = scad.cut_rsolid(s, scad.make_cylinder_rsolid(4.0, 12.0, bottom_face_center=(cx, 0.0, -1.0)))\n"
                    "RESULT = s\n"
                )
            return LLMResult(
                text=json.dumps(
                    {
                        "action": "submit_model",
                        "part": "mount_plate",
                        "summary": f"{hole_cnt} 孔参考图安装板",
                        "params": {"L": 80.0, "W": 60.0, "T": 10.0},
                        "code": code,
                        "checks": [
                            {"id": "solid_valid", "kind": "geometry", "expected": True},
                            {"id": "through_hole_count", "kind": "geometry", "expected": hole_cnt},
                        ],
                    },
                    ensure_ascii=False,
                ),
                model="mm-mock",
                usage={"prompt_tokens": 90, "completion_tokens": 45, "total_tokens": 135},
                latency_ms=2,
            )

    def fake_extractor(_settings, img_paths, _text):
        raw = img_paths[0].read_bytes()
        cnt = 4 if raw == png_b else 2
        return {
            "enabled": True,
            "shape_family": "mount_plate",
            "visual_features": [f"平板带 {cnt} 个对称安装通孔"],
            "proportions": {"hole_count": cnt},
            "color_palette": ["银灰"],
            "modeling_brief": f"请生成 80x60x10mm 安装板，按图片开 {cnt} 个通孔",
            "model": "vlm-mock",
            "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
            "latency_ms": 3,
        }

    monkeypatch.setattr(
        server,
        "ACTIVE_SETTINGS",
        Settings(provider="deepseek", api_key="sk-test", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT),
    )
    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    try:
        session = server.SESSIONS[sid]
        session.set_llm(Settings(provider="deepseek", api_key="sk-test", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT), llm=MultimodalScriptedLLM())
        session._image_extractor = fake_extractor

        # Same text prompt + image A -> 2 holes
        r1 = client.post(
            f"/api/session/{sid}/chat",
            json={"message": "按参考图做一个安装板", "images": [{"name": "two_holes.png", "data_url": data_a}]},
        )
        assert r1.status_code == 200, r1.text
        s1 = r1.json()
        assert s1["status"] == "model_ready"
        m1 = json.loads((session.session_dir / f"v{s1['version']}" / "metrics.json").read_text(encoding="utf-8"))
        assert m1["brep_features"]["through_hole_count"] == 2
        assert any(t["action"] == "vision_extract" and t["ok"] for t in s1["trace"])

        # Same prompt concept + swapped image B -> 4 holes
        r2 = client.post(
            f"/api/session/{sid}/chat",
            json={"message": "按参考图重新做一个安装板", "images": [{"name": "four_holes.png", "data_url": data_b}]},
        )
        assert r2.status_code == 200, r2.text
        s2 = r2.json()
        assert s2["status"] == "model_ready"
        m2 = json.loads((session.session_dir / f"v{s2['version']}" / "metrics.json").read_text(encoding="utf-8"))
        assert m2["brep_features"]["through_hole_count"] == 4
        assert len(list((session.session_dir / "inputs").glob("*.png"))) >= 2
    finally:
        server.SESSIONS.pop(sid, None)


def test_infra_mode_toggle_and_verify_deliverables_script(tmp_path, monkeypatch):
    from cadagent.compiler import compile_plan
    from cadagent.sca_docs import is_baseline_infra, load_all_teacher_skills, load_teacher_skill_batch
    from cadagent.sca_workspace import write_workspace_file
    from cadagent.schemas import ModelPlan
    from scripts.verify_deliverables import audit_session_dir

    # Optimized skill routing must stay substantially smaller than unrouted full-skill baseline
    full_skills = load_all_teacher_skills(max_chars=18000)
    routed_skills = load_teacher_skill_batch("做一个四连杆机构装配体", task="plan")
    assert len(full_skills) > len(routed_skills)

    ws_dir = tmp_path / "ws"
    write_workspace_file(
        ws_dir,
        "product.py",
        "# /// script\n# [tool.simplecadapi]\n# id = \"demo\"\n# ///\nimport marimo\napp = marimo.App()\n",
    )
    plan = ModelPlan.model_validate(
        {
            "part": "demo",
            "summary": "demo",
            "params": {"W": 20.0},
            "features": [{"id": "nb", "op": "sca_notebook", "args": {"entry": "product.py", "workspace": str(ws_dir)}}],
            "checks": [],
        }
    )

    monkeypatch.setenv("CADAGENT_INFRA_MODE", "baseline")
    assert is_baseline_infra() is True
    c_base = compile_plan(plan, tmp_path / "v_base")
    assert "cache=False" in c_base.code

    monkeypatch.setenv("CADAGENT_INFRA_MODE", "optimized")
    assert is_baseline_infra() is False
    c_opt = compile_plan(plan, tmp_path / "v_opt")
    assert "cache=True" in c_opt.code

    # Deliverable audit smoke check against a real MockLLM session
    s = AgentSession(settings=Settings(provider="mock", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT))
    resp = s.handle("做个正常大小的手机支架")
    assert resp.status == AgentStatus.MODEL_READY
    audit = audit_session_dir(s.session_dir)
    assert audit["ok"] is True
    assert audit["standalone_rebuild_ok"] is True
    assert audit["vol_diff_pct"] <= 0.5


def test_motion_track_analytic_chain_links(tmp_path):
    import math
    import numpy as np
    from cadagent.motion import bake_motion_sequence
    from cadagent.sca_workspace import write_workspace_file
    from cadagent.schemas import ModelPlan

    gear_nb = """# /// script
# [tool.simplecadapi]
# id = "gear"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_cylinder_rsolid(radius=30.0, height=4.0, bottom_face_center=(0.0, -2.0, 0.0), axis=(0.0, 1.0, 0.0))
    part = scad.make_part_rpart("gear", sol, name="链轮")
    return (part,)
"""
    link_nb = """# /// script
# [tool.simplecadapi]
# id = "chain_link"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(8.0, 6.0, 4.0, bottom_face_center=(0.0, 0.0, -2.0))
    part = scad.make_part_rpart("chain_link", sol, name="链节")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "track_asm"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import math
    import simplecadapi as scad
    return math, scad
@app.cell
def _():
    crank_angle = 0.0
    return (crank_angle,)
@app.cell
def _(scad):
    gear = scad.use("gear.py")
    link = scad.use("chain_link.py")
    return gear, link
@app.cell
def _(math, scad, crank_angle, gear, link):
    th = math.radians(crank_angle)
    R = 32.0
    N = 16
    L = 2.0 * math.pi * R
    ds = R * th
    c, s = math.cos(th), math.sin(th)
    g_pl = scad.make_placement_rplacement(origin=(0.0, 0.0, 0.0), x_axis=(c, 0.0, -s), y_axis=(0.0, 1.0, 0.0))
    asm = scad.make_assembly_rassembly("track_asm", name="链条同步测试")
    asm = scad.add_component_rassembly(asm, gear, "gear", g_pl, name="链轮")
    for k in range(N):
        sk = (k * (L / N) + ds) % L
        phi = 0.5 * math.pi - sk / R
        px, pz = R * math.cos(phi), R * math.sin(phi)
        tx, tz = math.sin(phi), -math.cos(phi)
        l_pl = scad.make_placement_rplacement(origin=(px, 0.0, pz), x_axis=(tx, 0.0, tz), y_axis=(0.0, 1.0, 0.0))
        asm = scad.add_component_rassembly(asm, link, f"chain_link_{k}", l_pl, name=f"链节 {k+1}")
    return (asm,)
"""
    sdir = tmp_path / "sess"
    ws = sdir / "workspace"
    v1 = sdir / "v1"
    v1.mkdir(parents=True)
    write_workspace_file(ws, "gear.py", gear_nb)
    write_workspace_file(ws, "chain_link.py", link_nb)
    write_workspace_file(ws, "product.py", asm_nb)
    plan = ModelPlan.model_validate(
        {
            "part": "track_asm",
            "summary": "链条同步测试",
            "params": {"crank_angle": 0.0},
            "features": [{"id": "sca_notebook", "op": "sca_notebook", "args": {"entry": "product.py", "workspace": str(ws)}}],
            "checks": [],
        }
    )
    seq = bake_motion_sequence(plan, sdir, v1, param="crank_angle", start=0.0, end=360.0, steps=18)
    assert seq["format"] == "rigid_v3"
    assert seq["analytic_all"] is True
    assert seq["tracks"]["chain_link"]["count"] == 16
    assert seq["analytic"]["chain_link_0"]["type"] == "track"

    # Evaluate link 0 at continuous crank_angle = 517.3 deg
    q = 517.3
    d0 = seq["analytic"]["chain_link_0"]
    tr = seq["tracks"][d0["track_id"]]
    n_tr = tr["count"]
    u = (d0["index"] + d0["rate"] * (q - d0["q0"])) % n_tr
    i0 = int(math.floor(u)) % n_tr
    frac = u - math.floor(u)
    p0 = np.array(tr["origins"][i0])
    p1 = np.array(tr["origins"][(i0 + 1) % n_tr])
    approx_pt = (1.0 - frac) * p0 + frac * p1
    phi_exp = 0.5 * math.pi - math.radians(q)
    exp_pt = np.array([32.0 * math.cos(phi_exp), 0.0, 32.0 * math.sin(phi_exp)])
    assert np.linalg.norm(approx_pt - exp_pt) < 0.7


def test_motion_four_bar_dense_catmull_rom_no_pin_drift(tmp_path):
    import math
    import numpy as np
    from cadagent.motion import bake_motion_sequence
    from cadagent.sca_workspace import write_workspace_file
    from cadagent.schemas import ModelPlan

    bar_nb = """# /// script
# [tool.simplecadapi]
# id = "bar"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_box_rsolid(20.0, 8.0, 6.0, bottom_face_center=(10.0, 0.0, -3.0))
    part = scad.make_part_rpart("bar", sol, name="连杆")
    return (part,)
"""
    pin_nb = """# /// script
# [tool.simplecadapi]
# id = "pin"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    sol = scad.make_cylinder_rsolid(radius=3.0, height=12.0, bottom_face_center=(0.0, 0.0, -6.0))
    part = scad.make_part_rpart("pin", sol, name="销轴")
    return (part,)
"""
    asm_nb = """# /// script
# [tool.simplecadapi]
# id = "four_bar_mini"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import math
    import simplecadapi as scad
    return math, scad
@app.cell
def _():
    crank_angle = 0.0
    return (crank_angle,)
@app.cell
def _(scad):
    bar = scad.use("bar.py")
    pin = scad.use("pin.py")
    return bar, pin
@app.cell
def _(math, scad, crank_angle, bar, pin):
    ground_len, crank_len, coupler_len, rocker_len = 120.0, 40.0, 100.0, 80.0
    th2 = math.radians(crank_angle)
    ax, ay = crank_len * math.cos(th2), crank_len * math.sin(th2)
    dx, dy = ground_len - ax, -ay
    dist = math.hypot(dx, dy)
    alpha = math.atan2(dy, dx)
    cos_b = max(-1.0, min(1.0, (coupler_len ** 2 + dist ** 2 - rocker_len ** 2) / (2.0 * coupler_len * dist)))
    th3 = alpha + math.acos(cos_b)
    bx, by = ax + coupler_len * math.cos(th3), ay + coupler_len * math.sin(th3)
    th4 = math.atan2(by, bx - ground_len)

    def _pl(origin, ang):
        return scad.make_placement_rplacement(origin=origin, x_axis=(math.cos(ang), math.sin(ang), 0.0), y_axis=(-math.sin(ang), math.cos(ang), 0.0))

    asm = scad.make_assembly_rassembly("four_bar_mini", name="四连杆")
    asm = scad.add_component_rassembly(asm, bar, "crank", _pl((0.0, 0.0, 0.0), th2), name="曲柄")
    asm = scad.add_component_rassembly(asm, bar, "coupler", _pl((ax, ay, 8.0), th3), name="连杆")
    asm = scad.add_component_rassembly(asm, bar, "rocker", _pl((ground_len, 0.0, 0.0), th4), name="摇杆")
    asm = scad.add_component_rassembly(asm, pin, "pin_a", scad.make_placement_rplacement(origin=(ax, ay, 0.0)), name="销轴A")
    asm = scad.add_component_rassembly(asm, pin, "pin_b", scad.make_placement_rplacement(origin=(bx, by, 0.0)), name="销轴B")
    return (asm,)
"""
    sdir = tmp_path / "sess"
    ws = sdir / "workspace"
    v1 = sdir / "v1"
    v1.mkdir(parents=True)
    write_workspace_file(ws, "bar.py", bar_nb)
    write_workspace_file(ws, "pin.py", pin_nb)
    write_workspace_file(ws, "product.py", asm_nb)
    plan = ModelPlan.model_validate(
        {
            "part": "four_bar_mini",
            "summary": "四连杆",
            "params": {"crank_angle": 0.0},
            "features": [{"id": "sca_notebook", "op": "sca_notebook", "args": {"entry": "product.py", "workspace": str(ws)}}],
            "checks": [],
        }
    )
    seq = bake_motion_sequence(plan, sdir, v1, param="crank_angle", start=0.0, end=360.0, steps=72)
    assert seq["analytic_all"] is False
    frames = seq["frames"]
    assert len(frames) == 72

    def cr_xy(p0, p1, p2, p3, t=0.5):
        t2, t3 = t * t, t * t * t
        return 0.5 * ((2.0 * p1) + (-p0 + p2) * t + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2 + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3)

    # Check pin_a vs coupler origin XY drift AND pin_b vs true analytical B across all mid-frames
    max_drift = 0.0
    n = len(frames)
    for i in range(n):
        ip = (i - 1 + n) % n
        i1 = (i + 1) % n
        i2 = (i + 2) % n
        pa_mid = cr_xy(
            np.array(frames[ip]["origins"]["pin_a"][:2]),
            np.array(frames[i]["origins"]["pin_a"][:2]),
            np.array(frames[i1]["origins"]["pin_a"][:2]),
            np.array(frames[i2]["origins"]["pin_a"][:2]),
        )
        cp_mid = cr_xy(
            np.array(frames[ip]["origins"]["coupler"][:2]),
            np.array(frames[i]["origins"]["coupler"][:2]),
            np.array(frames[i1]["origins"]["coupler"][:2]),
            np.array(frames[i2]["origins"]["coupler"][:2]),
        )
        max_drift = max(max_drift, float(np.linalg.norm(pa_mid - cp_mid)))

        pb_mid = cr_xy(
            np.array(frames[ip]["origins"]["pin_b"][:2]),
            np.array(frames[i]["origins"]["pin_b"][:2]),
            np.array(frames[i1]["origins"]["pin_b"][:2]),
            np.array(frames[i2]["origins"]["pin_b"][:2]),
        )
        q_mid = frames[i]["value"] + 2.5
        th2 = math.radians(q_mid)
        ax, ay = 40.0 * math.cos(th2), 40.0 * math.sin(th2)
        dx, dy = 120.0 - ax, -ay
        dist = math.hypot(dx, dy)
        cos_b = max(-1.0, min(1.0, (100.0 ** 2 + dist ** 2 - 80.0 ** 2) / (2.0 * 100.0 * dist)))
        th3 = math.atan2(dy, dx) + math.acos(cos_b)
        b_exact = np.array([ax + 100.0 * math.cos(th3), ay + 100.0 * math.sin(th3)])
        max_drift = max(max_drift, float(np.linalg.norm(pb_mid - b_exact)))

    assert max_drift < 0.02, f"mid-frame pin drift too large: {max_drift:.4f} mm"


def test_design_playbooks_match_casual_prompts_and_inject(tmp_path, monkeypatch):
    from cadagent.design_playbooks import match_design_playbook

    for prompt, expected_id in [
        ("生成一个山地自行车模型，有链条齿轮传动功能", "bicycle"),
        ("做一个四连杆", "four_bar"),
        ("做一个手机支架", "phone_stand"),
        ("做一个机械臂", "robot_arm"),
        ("做一个无线鼠标", "mouse"),
    ]:
        pid, body = match_design_playbook(prompt)
        assert pid == expected_id
        assert len(body) > 80

    # MockLLM must NOT inject SCA playbooks; baseline infra also skips playbook injection
    s_mock = AgentSession(settings=Settings(provider="mock", runs_dir=tmp_path / "r1", project_root=PROJECT_ROOT))
    assert "自动领域工程设计蓝图" not in s_mock._messages("plan", "做一个手机支架")[0]["content"]

    monkeypatch.setenv("CADAGENT_INFRA_MODE", "optimized")
    s_live = AgentSession(
        settings=Settings(provider="deepseek", model="deepseek-chat", api_key="sk-test", runs_dir=tmp_path / "r2", project_root=PROJECT_ROOT)
    )
    sys_msg = s_live._messages("plan", "做一个山地自行车")[0]["content"]
    assert "自动领域工程设计蓝图（bicycle" in sys_msg
    assert "chain_link.py" in sys_msg

    monkeypatch.setenv("CADAGENT_INFRA_MODE", "baseline")
    sys_base = s_live._messages("plan", "做一个山地自行车")[0]["content"]
    assert "自动领域工程设计蓝图" not in sys_base


def test_agents_harness_recovers_from_length_behavior_error(tmp_path, monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace
    from cadagent.agents_harness import run_openai_agents_harness

    class FakeModelBehaviorError(Exception):
        pass

    class FakeMaxTurnsExceeded(Exception):
        pass

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            pass

        async def close(self):
            return None

    attempts = {"count": 0}
    prompts_seen = []

    class FakeRunner:
        @staticmethod
        def run_streamed(agent, *, input, max_turns=48):
            prompts_seen.append(input)
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise FakeModelBehaviorError(
                    "Chat Completions stream terminated with finish_reason='length' but produced no assistant text, tool call, or refusal."
                )

            class _Res:
                final_output = '{"part": "recovered_part", "summary": "ok", "params": {"W": 20.0}, "code": "RESULT = scad.make_box_rsolid(P[\'W\'], 10.0, 5.0)", "checks": []}'
                context_wrapper = SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15, requests=1))
                raw_responses = []

                async def stream_events(self):
                    if False:
                        yield None

            return _Res()

    fake_agents = ModuleType("agents")
    fake_agents.Agent = lambda **kw: SimpleNamespace(**kw)
    fake_agents.ModelSettings = lambda **kw: SimpleNamespace(**kw)
    fake_agents.OpenAIChatCompletionsModel = lambda **kw: SimpleNamespace(**kw)
    fake_agents.RawResponsesStreamEvent = type("RawResponsesStreamEvent", (), {})
    fake_agents.Runner = FakeRunner
    fake_agents.ToolsToFinalOutputResult = lambda **kw: SimpleNamespace(**kw)
    fake_agents.function_tool = lambda fn: fn
    fake_agents.set_tracing_disabled = lambda flag: None

    fake_exc = ModuleType("agents.exceptions")
    fake_exc.MaxTurnsExceeded = FakeMaxTurnsExceeded
    fake_exc.ModelBehaviorError = FakeModelBehaviorError

    fake_openai = ModuleType("openai")
    fake_openai.AsyncOpenAI = FakeAsyncOpenAI

    monkeypatch.setitem(sys.modules, "agents", fake_agents)
    monkeypatch.setitem(sys.modules, "agents.exceptions", fake_exc)
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    traces = []
    settings = Settings(provider="deepseek", model="deepseek-chat", api_key="sk-test", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT)
    plan = run_openai_agents_harness(
        settings=settings,
        system_instructions="sys",
        user_prompt="做一个山地自行车",
        workspace_dir=tmp_path / "ws",
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=30,
        on_trace=traces.append,
    )
    assert attempts["count"] == 2
    assert plan["part"] == "recovered_part"
    assert any(t["action"] == "length_retry" for t in traces)
    assert "续接执行指令" in prompts_seen[1]


def test_diagnostic_hints_cover_std_gear_and_forbidden_import():
    from cadagent.harness import _diagnostic_hint_from_stderr

    gear_hint = _diagnostic_hint_from_stderr("AttributeError: module 'simplecadapi' has no attribute 'make_spur_gear_rsolid'")
    assert "scad.std.gear.make_spur_gear_rsolid" in gear_hint

    imp_hint = _diagnostic_hint_from_stderr("source rejected: forbidden import: time")
    assert "禁止导入" in imp_hint


def test_check_notebook_interference_safe_survives_hung_worker(tmp_path, monkeypatch):
    import subprocess
    from cadagent import sca_workspace

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "product.py").write_text("# dummy", encoding="utf-8")

    def _fake_hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd=["python"],
            timeout=6.0,
            output=(
                b'random stdout\n'
                b'__INTER_PAIR__:{"a":"crankset","b":"cog","a_name":"c","b_name":"g","volume_mm3":12.5,"ratio":0.03,"severe":true}\n'
            ),
        )

    monkeypatch.setattr(sca_workspace.subprocess, "run", _fake_hang)
    hits = sca_workspace.check_notebook_interference_safe(ws, "product.py", time_budget_s=2.0)
    assert len(hits) == 1
    assert hits[0]["a"] == "crankset"
    assert hits[0]["b"] == "cog"
    assert hits[0]["severe"] is True


def test_agents_harness_blocks_scratch_file_and_part_collapse(tmp_path, monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace
    from cadagent import agents_harness
    from cadagent.sca_workspace import (
        count_part_families,
        is_scratch_notebook_name,
        select_best_workspace_entry,
        write_workspace_file,
    )

    assert is_scratch_notebook_name("q2.py") is True
    assert is_scratch_notebook_name("t_a.py") is True
    assert is_scratch_notebook_name("p1.py") is True
    assert is_scratch_notebook_name("product.py") is False
    assert count_part_families(["frame", "fork", "chain_link_0", "chain_link_1", "chain_link_2"]) == 3

    ws = tmp_path / "ws"
    box_nb = """# /// script
# [tool.simplecadapi]
# id = "part_box"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    part = scad.make_part_rpart("part_box", scad.make_box_rsolid(10.0, 10.0, 10.0), name="块")
    return (part,)
"""
    asm_small = """# /// script
# [tool.simplecadapi]
# id = "small_main"
# ///
import marimo
app = marimo.App()
@app.cell
def _():
    import simplecadapi as scad
    return (scad,)
@app.cell
def _(scad):
    b = scad.use("part_box.py")
    asm = scad.make_assembly_rassembly("small_main", name="精简版")
    asm = scad.add_component_rassembly(asm, b, "fork", scad.identity_placement_rplacement(), name="前叉")
    asm = scad.add_component_rassembly(asm, b, "wheel_f", scad.make_placement_rplacement(origin=(25.0, 0.0, 0.0)), name="前轮")
    return (asm,)
"""
    write_workspace_file(ws, "part_box.py", box_nb)
    write_workspace_file(ws, "product.py", asm_small)
    write_workspace_file(ws, "small_main.py", asm_small)
    write_workspace_file(ws, "q2.py", asm_small)

    assert select_best_workspace_entry(ws, [("q2.py", "Assembly", 2)], preferred_entry="product.py") == "product.py"

    class FakeModelBehaviorError(Exception):
        pass

    class FakeMaxTurnsExceeded(Exception):
        pass

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            pass

        async def close(self):
            return None

    tool_feedback = {}

    class FakeRunner:
        @staticmethod
        def run_streamed(agent, *, input, max_turns=24):
            tools_by_name = {fn.__name__: fn for fn in agent.tools}
            tool_feedback["scratch"] = tools_by_name["submit_workspace"](
                entry="q2.py", part="q2", summary="temp"
            )
            tool_feedback["collapse"] = tools_by_name["submit_workspace"](
                entry="small_main.py", part="small_main", summary="collapsed"
            )
            raise FakeMaxTurnsExceeded("max turns")

    fake_agents = ModuleType("agents")
    fake_agents.Agent = lambda **kw: SimpleNamespace(**kw)
    fake_agents.ModelSettings = lambda **kw: SimpleNamespace(**kw)
    fake_agents.OpenAIChatCompletionsModel = lambda **kw: SimpleNamespace(**kw)
    fake_agents.RawResponsesStreamEvent = type("RawResponsesStreamEvent", (), {})
    fake_agents.Runner = FakeRunner
    fake_agents.ToolsToFinalOutputResult = lambda **kw: SimpleNamespace(**kw)
    fake_agents.function_tool = lambda fn: fn
    fake_agents.set_tracing_disabled = lambda flag: None

    fake_exc = ModuleType("agents.exceptions")
    fake_exc.MaxTurnsExceeded = FakeMaxTurnsExceeded
    fake_exc.ModelBehaviorError = FakeModelBehaviorError

    fake_openai = ModuleType("openai")
    fake_openai.AsyncOpenAI = FakeAsyncOpenAI

    monkeypatch.setitem(sys.modules, "agents", fake_agents)
    monkeypatch.setitem(sys.modules, "agents.exceptions", fake_exc)
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    settings = Settings(provider="deepseek", model="deepseek-chat", api_key="sk-test", runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT)
    recovered = agents_harness.run_openai_agents_harness(
        settings=settings,
        system_instructions="sys",
        user_prompt="修复自行车",
        workspace_dir=ws,
        probe_root=tmp_path / "probes",
        project_root=PROJECT_ROOT,
        timeout_s=30,
        preferred_entry="product.py",
        min_part_families=5,
    )
    assert "临时调试" in tool_feedback["scratch"]
    assert "大幅删减了核心结构" in tool_feedback["collapse"]
    assert recovered["features"][0]["args"]["entry"] == "product.py"


def test_ui_preferences_persist_in_local_config_and_endpoints(tmp_path, monkeypatch):
    cfg_file = tmp_path / "api_cfg.json"
    monkeypatch.setenv("CADAGENT_API_CONFIG_FILE", str(cfg_file))
    from fastapi.testclient import TestClient
    from cadagent import server as srv
    from cadagent.config import load_settings

    old_settings = srv.ACTIVE_SETTINGS
    try:
        srv.ACTIVE_SETTINGS = Settings(
            provider="mock",
            model="mock",
            runs_dir=tmp_path / "runs",
            project_root=PROJECT_ROOT,
        )
        client = TestClient(srv.app)
        res = client.post(
            "/api/ui/preferences",
            json={"theme": "obsidian", "grid": "on", "wireframe": True},
        )
        assert res.status_code == 200
        assert res.json()["ui"] == {"theme": "obsidian", "grid": "on", "wireframe": True}

        saved = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert saved["ui"] == {"theme": "obsidian", "grid": "on", "wireframe": True}

        reloaded = load_settings()
        assert reloaded.ui_preferences == {"theme": "obsidian", "grid": "on", "wireframe": True}

        cfg_res = client.get("/api/config")
        assert cfg_res.status_code == 200
        assert cfg_res.json()["ui"] == {"theme": "obsidian", "grid": "on", "wireframe": True}
    finally:
        srv.ACTIVE_SETTINGS = old_settings


def test_runs_stats_cleanup_and_enriched_history_with_chat_json(tmp_path):
    from fastapi.testclient import TestClient
    from cadagent import server as srv

    runs_dir = tmp_path / "runs"
    empty_dir = runs_dir / "s_20261227_010101_aaaaaa"
    empty_dir.mkdir(parents=True)
    (empty_dir / "conversation.jsonl").write_text("", encoding="utf-8")

    real_dir = runs_dir / "s_20261227_020202_bbbbbb"
    (real_dir / "v1").mkdir(parents=True)
    (real_dir / "v1" / "model.step").write_text("STEP", encoding="utf-8")
    (real_dir / "v1" / "viewport.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (real_dir / "live" / "parts").mkdir(parents=True)
    (real_dir / "live" / "parts" / "dup.stl").write_bytes(b"0" * 4096)
    (real_dir / "probes_v1").mkdir(parents=True)
    (real_dir / "probes_v1" / "p.stl").write_bytes(b"0" * 2048)
    (real_dir / "workspace" / "__marimo__").mkdir(parents=True)
    (real_dir / "workspace" / "__marimo__" / "cache.json").write_text("{}", encoding="utf-8")
    (real_dir / "workspace" / "product.py").write_text("# keep me\n", encoding="utf-8")
    (real_dir / "chat.json").write_text(
        json.dumps(
            {
                "schema": "cadagent-chat-v1",
                "id": real_dir.name,
                "part": "bicycle",
                "version": 1,
                "llm_model": "deepseek-chat",
                "messages": [
                    {"role": "user", "text": "做一辆自行车", "error": False, "time": 1735265700000},
                    {"role": "agent", "text": "模型已生成并通过校验（v1）。", "error": False, "time": 1735265760000},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    old_settings = srv.ACTIVE_SETTINGS
    try:
        srv.ACTIVE_SETTINGS = Settings(
            provider="mock",
            model="mock",
            runs_dir=runs_dir,
            project_root=PROJECT_ROOT,
        )
        client = TestClient(srv.app)

        hist = client.get("/api/history/runs")
        assert hist.status_code == 200
        items = hist.json()["runs"]
        assert len(items) == 1
        assert items[0]["id"] == real_dir.name
        assert items[0]["part"] == "bicycle"
        assert items[0]["llm_model"] == "deepseek-chat"
        assert items[0]["thumbnail_url"] == f"/api/history/runs/{real_dir.name}/thumbnail"

        stats = client.get("/api/runs/stats").json()
        assert stats["empty_dir_count"] == 1
        assert stats["cache_dir_count"] == 3

        clean = client.post("/api/runs/cleanup").json()
        assert clean["removed_empty_dirs"] == 1
        assert clean["removed_cache_dirs"] == 3
        assert not empty_dir.exists()
        assert not (real_dir / "live").exists()
        assert not (real_dir / "probes_v1").exists()
        assert not (real_dir / "workspace" / "__marimo__").exists()
        assert (real_dir / "v1" / "model.step").is_file()
        assert (real_dir / "workspace" / "product.py").is_file()
        assert (real_dir / "chat.json").is_file()
    finally:
        srv.ACTIVE_SETTINGS = old_settings


def test_desktop_console_python_executable_and_windowless_import(tmp_path, monkeypatch):
    import subprocess
    import sys
    from pathlib import Path
    from cadagent.config import console_python_executable

    fake_dir = tmp_path / "Scripts"
    fake_dir.mkdir()
    py_exe = fake_dir / "python.exe"
    pyw_exe = fake_dir / "pythonw.exe"
    py_exe.write_bytes(b"")
    pyw_exe.write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(pyw_exe))
    assert console_python_executable() == str(py_exe)

    # Simulate windowless pythonw.exe startup where stdout/stderr are None and import marimo via server.
    if sys.platform == "win32":
        real_pyw = Path(PROJECT_ROOT) / ".venv" / "Scripts" / "pythonw.exe"
        if real_pyw.is_file():
            flag_file = tmp_path / "windowless_ok.txt"
            code = (
                "import sys, traceback\n"
                "from pathlib import Path\n"
                "sys.stdin = None; sys.__stdin__ = None; sys.stdout = None; sys.stderr = None; sys.__stdout__ = None; sys.__stderr__ = None\n"
                "try:\n"
                "    import cadagent.desktop, cadagent.server\n"
                f"    Path({str(flag_file)!r}).write_text('OK:' + str(sys.stdout.encoding), encoding='utf-8')\n"
                "except BaseException:\n"
                f"    Path({str(flag_file)!r}).write_text(traceback.format_exc(), encoding='utf-8')\n"
            )
            subprocess.run(
                [str(real_pyw), "-c", code],
                cwd=PROJECT_ROOT,
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                check=False,
            )
            import time
            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline and not flag_file.is_file():
                time.sleep(0.2)
            assert flag_file.is_file(), "pythonw windowless import test did not write flag"
            result = flag_file.read_text(encoding="utf-8")
            assert result.startswith("OK:"), result


def test_parametric_source_zip_export_and_cross_machine_workspace_relocation(tmp_path, monkeypatch):
    import io
    import zipfile
    from pathlib import Path
    from cadagent.compiler import resolve_notebook_workspace

    runs_dir = tmp_path / "runs"
    test_settings = Settings(provider="mock", runs_dir=runs_dir, project_root=PROJECT_ROOT)
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)
    sid = client.post("/api/session").json()["session_id"]
    client.post(f"/api/session/{sid}/chat", json={"message": "做个正常大小的手机支架"})

    snap = client.get(f"/api/session/{sid}").json()
    src_url = snap["artifacts"]["source"]
    assert src_url == f"/api/session/{sid}/source/v{snap['version']}/parametric_source.zip"

    resp = client.get(src_url)
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        names = set(zf.namelist())
    assert "model.py" in names
    assert "params.json" in names
    assert "README_REBUILD.txt" in names

    # Cross-machine relocation: nonexistent foreign absolute path falls back to local snapshot workspace.
    v1_dir = server.SESSIONS[sid].session_dir / f"v{snap['version']}"
    local_ws = v1_dir / "workspace"
    local_ws.mkdir(parents=True, exist_ok=True)
    (local_ws / "product.py").write_text("# relocated\n", encoding="utf-8")
    relocated = resolve_notebook_workspace(
        {"entry": "product.py", "workspace": r"D:\NonExistentUser\runs\s_xxx\workspace"},
        v1_dir,
    )
    assert Path(relocated).resolve() == local_ws.resolve()

    # Verify colloquial Chinese parameter edit aliases map cleanly to zero-token patches.
    from cadagent.orchestrator import parse_modification

    assert parse_modification("把轴加粗到 28 毫米", "shaft_bushing", {"shaft_d": 20.0, "clearance": 0.4}) == {"shaft_d": 28.0}
    assert parse_modification("配合间隙改成 0.6", "shaft_bushing", {"shaft_d": 20.0, "clearance": 0.4}) == {"clearance": 0.6}


def test_history_serves_and_backfills_uploaded_reference_images(tmp_path, monkeypatch):
    runs_dir = tmp_path / "runs"
    run_id = "s_20261231_120000_cafe01"
    run_dir = runs_dir / run_id
    inputs_dir = run_dir / "inputs"
    inputs_dir.mkdir(parents=True)
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-content"
    img_file = inputs_dir / "img_1_deadbeef.png"
    img_file.write_bytes(png_bytes)

    # Simulate an older chat.json written before images metadata existed.
    (run_dir / "chat.json").write_text(
        json.dumps(
            {
                "schema": "cadagent-chat-v1",
                "id": run_id,
                "part": "flange_plate",
                "version": 1,
                "messages": [
                    {"role": "user", "text": "照着图做一个安装件", "error": False, "time": 1735617600000},
                    {"role": "agent", "text": "已完成", "error": False, "time": 1735617620000},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "conversation.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"ts": "2026-12-31T12:00:00.000", "event": "user", "payload": {"text": "照着图做一个安装件", "has_images": True}}),
                json.dumps({"ts": "2026-12-31T12:00:00.100", "event": "user_images", "payload": {"images": [{"path": str(img_file), "name": "sketch.png", "sha256": "deadbeef"}]}}),
            ]
        ),
        encoding="utf-8",
    )

    test_settings = Settings(provider="mock", runs_dir=runs_dir, project_root=PROJECT_ROOT)
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    client = TestClient(server.app)

    hist = client.get("/api/history/runs")
    assert hist.status_code == 200
    items = hist.json()["runs"]
    assert len(items) == 1
    assert items[0]["has_images"] is True
    msg_imgs = items[0]["messages"][0]["images"]
    assert len(msg_imgs) == 1
    assert msg_imgs[0]["name"] == "sketch.png"
    assert msg_imgs[0]["url"] == f"/api/history/runs/{run_id}/inputs/img_1_deadbeef.png"

    img_resp = client.get(msg_imgs[0]["url"])
    assert img_resp.status_code == 200
    assert img_resp.content == png_bytes

    # Path traversal and invalid extension must be rejected.
    assert client.get(f"/api/history/runs/{run_id}/inputs/..%2Fchat.json").status_code in (400, 403, 404)
    assert client.get(f"/api/history/runs/{run_id}/inputs/evil.py").status_code == 400


def test_validator_interference_free_lists_colliding_pairs():
    from types import SimpleNamespace
    from cadagent.schemas import CheckSpec
    from cadagent.validator import _evaluate

    spec = CheckSpec(id="interference_free", kind="geometry", expected=True)
    inspection = SimpleNamespace(valid=True, volume=1000.0, bounding_box=[0, 0, 0, 10, 10, 10], counts={"solid": 2})
    metrics = {
        "assembly_diagnostics": {
            "interference_pairs": [
                {
                    "a": "arm_turret",
                    "b": "arm_hyd_cyl_l",
                    "a_name": "回转台支架",
                    "b_name": "升降液压缸-左",
                    "volume_mm3": 15878.29,
                    "ratio": 0.0273,
                    "severe": True,
                }
            ]
        }
    }
    res = _evaluate(spec, inspection, metrics)
    assert res.ok is False
    assert "arm_turret" in res.message
    assert "arm_hyd_cyl_l" in res.message
    assert "15878.3mm³" in res.message
    assert "2.7%" in res.message


def test_orchestrator_fallback_to_hard_valid_version_when_visual_repair_regresses(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from cadagent import orchestrator as orch
    from cadagent.sandbox import ExecutionResult
    from cadagent.schemas import Artifacts, CheckResult, Feature, ModelPlan, ValidationReport

    settings = Settings(
        provider="deepseek",
        api_key="sk-test",
        max_repairs=1,
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    session = AgentSession(settings=settings, llm=object())
    session._last_request = "六轴机械臂"

    feat = Feature(id="base", op="box", args={"w": 10.0, "d": 10.0, "h": 10.0})
    plan_v1 = ModelPlan(part="arm_v1", summary="valid v1", params={"h": 10.0}, features=[feat], checks=[])
    plan_v2 = ModelPlan(part="arm_v2", summary="broken v2", params={"h": 10.0}, features=[feat], checks=[])
    calls = {"exec": 0}

    def fake_compile(plan, run_dir):
        mp = run_dir / "model.py"
        mp.write_text("# dummy\n", encoding="utf-8")
        return SimpleNamespace(model_py=mp)

    def fake_execute(model_py, run_dir, project_root, timeout_s):
        calls["exec"] += 1
        vp = run_dir / "viewport.png"
        vp.write_bytes(b"PNG")
        (run_dir / "model.step").write_text("STEP", encoding="utf-8")
        (run_dir / "model.stl").write_text("STL", encoding="utf-8")
        return ExecutionResult(
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=10,
            run_dir=run_dir,
            artifacts=Artifacts(
                step=str(run_dir / "model.step"),
                stl=str(run_dir / "model.stl"),
                model_py=str(model_py),
                viewport_after=str(vp),
                log_dir=str(run_dir),
            ),
        )

    def fake_validate(plan, execution, acceptance):
        if plan.part == "arm_v1":
            return ValidationReport(passed=True, checks=[], failures=[], runtime_ms=5)
        return ValidationReport(
            passed=False,
            checks=[],
            failures=[CheckResult(id="interference_free", kind="geometry", ok=False, message="arm_turret <-> arm_hyd_cyl_l")],
            runtime_ms=5,
        )

    monkeypatch.setattr(orch, "compile_plan", fake_compile)
    monkeypatch.setattr(orch, "execute", fake_execute)
    monkeypatch.setattr(orch, "validate", fake_validate)
    monkeypatch.setattr(orch, "is_vision_configured", lambda _s: True)
    monkeypatch.setattr(
        orch,
        "review_render_with_vlm",
        lambda *_a, **_kw: {"enabled": True, "ok": False, "summary": "adjust cyl", "issues": ["align"], "fix_hint": "shift cyl"},
    )
    monkeypatch.setattr(session, "_complete_json", lambda task, msg="": plan_v2.model_dump())

    resp = session._build(plan_v1)
    assert resp.status == AgentStatus.MODEL_READY
    assert session.version == 1
    assert session.plan.part == "arm_v1"
    assert any(ev.get("action") == "fallback_valid" for ev in session.trace_events)










