from cadagent.cases import load_case, run_case
from cadagent.config import PROJECT_ROOT, Settings
from cadagent.llm import MockLLM


def test_case01_end_to_end(tmp_path):
    settings = Settings(
        runs_dir=tmp_path / "runs",
        project_root=PROJECT_ROOT,
    )
    case = load_case(PROJECT_ROOT / "cases" / "case01_phone_stand")
    result = run_case(case, settings=settings, llm=MockLLM())
    assert result.success, result.model_dump()
    assert result.repairs == 0
    assert result.status == "model_ready"
