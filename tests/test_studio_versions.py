"""Exercises the same checkout and edit routes as the Studio version toolbar."""
from fastapi.testclient import TestClient

from cadagent import server
from cadagent.config import PROJECT_ROOT, Settings


def test_select_resume_branch_chat_and_params(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ACTIVE_SETTINGS",
                        Settings(provider="mock", runs_dir=tmp_path, project_root=PROJECT_ROOT))
    monkeypatch.setattr(server, "SESSIONS", {})
    client = TestClient(server.app)
    start = client.post("/api/session").json()
    url = "/api/session/" + start["session_id"]
    archive = tmp_path / start["run_id"]

    def post(action, **kwargs):
        response = client.post(f"{url}/{action}", json=kwargs)
        assert response.status_code == 200, response.text[:200]
        return response.json()

    first = post("chat", message="做个正常大小的手机支架")
    assert first["status"] == "model_ready"
    for angle in (70, 71, 72):
        assert post("params", patch={"angle": angle})["status"] == "model_ready"
    saved = {path: path.read_bytes() for path in archive.glob("v[1-4]/*") if path.is_file()}
    assert client.post(url + "/versions/42/edit", json={}).status_code == 404
    assert client.get(url).json()["version"] == 4
    old = post("versions/1/edit", expected_version=4)
    assert old["plan"] == first["plan"]
    assert old["version"] == 1 and old["latest_version"] == 4
    assert old["validation"] == first["validation"]
    assert old["param_specs"] == first["param_specs"]
    assert old["artifacts"] == first["artifacts"]
    assert [v["version"] for v in old["versions"]] == [1, 2, 3, 4]
    stale = client.post(url + "/params", json={"patch": {"angle": 75}, "expected_version": 4})
    assert stale.status_code == 409
    invalid = post("params", patch={"angle": 120}, expected_version=1)
    assert invalid["version"] == 1 and invalid["status"] == "failed"
    assert not (archive / "v5").exists()

    server.SESSIONS.clear()
    resumed = client.post("/api/session/resume", json={"run_id": start["run_id"]}).json()
    url = "/api/session/" + resumed["session_id"]
    assert resumed["version"] == 1 and resumed["latest_version"] == 4
    assert len(resumed["versions"]) == 4
    assert client.get(resumed["versions"][3]["model_url"]).status_code == 200
    session = server.SESSIONS[resumed["session_id"]]
    with session.lock, session.append_build():
        assert session._context()["version"] == 1
        assert session._context()["plan"] == first["plan"]
    branch = post("chat", message="把缺口宽度改成 18 毫米", expected_version=1)
    assert branch["status"] == "model_ready" and branch["version"] == 5
    assert branch["plan"]["params"]["angle"] == first["plan"]["params"]["angle"]
    assert branch["plan"]["params"]["notch_w"] == 18
    assert session._context()["version"] == 5
    assert branch["versions"][-1]["parent_version"] == 1
    assert post("versions/4/edit", expected_version=5)["plan"]["params"]["angle"] == 72
    second = post("params", patch={"notch_w": 19}, expected_version=4)
    assert second["version"] == 6 and second["plan"]["params"]["angle"] == 72
    assert second["versions"][-1]["parent_version"] == 4
    assert [v["version"] for v in second["versions"]] == [1, 2, 3, 4, 5, 6]
    assert all(path.read_bytes() == original for path, original in saved.items())
