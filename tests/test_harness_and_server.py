"""Tests for Agent Harness (read_doc + probe + trace), zero-token guards, and FastAPI Studio."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from cadagent import server
from cadagent.config import PROJECT_ROOT, Settings
from cadagent.llm import LLMClient, LLMResult
from cadagent.orchestrator import AgentSession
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

    # Index and vendored Three.js assets serve offline
    assert client.get("/").status_code == 200
    for asset in (
        "/static/app.js",
        "/static/style.css",
        "/static/vendor/three/three.module.min.js",
        "/static/vendor/three/OrbitControls.js",
        "/static/vendor/three/GLTFLoader.js",
        "/static/vendor/three/STLLoader.js",
        "/static/vendor/three/BufferGeometryUtils.js",
    ):
        resp = client.get(asset)
        assert resp.status_code == 200, f"missing static asset: {asset}"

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
    assert snap1["param_specs"]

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
    assert snap2["model_py"]

    # Legacy Gradio builder should also remain constructible without error
    assert build_demo() is not None
