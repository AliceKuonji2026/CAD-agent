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

