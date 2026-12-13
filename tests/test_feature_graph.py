from pathlib import Path

from cadagent.cases import load_case, run_case
from cadagent.compiler import compile_plan
from cadagent.config import PROJECT_ROOT, Settings
from cadagent.feature_graphs import GENERIC_PLAN_BUILDERS
from cadagent.llm import MockLLM


def test_generic_compiler_emits_feature_graph(tmp_path: Path):
    plan = GENERIC_PLAN_BUILDERS["open_box"]()
    result = compile_plan(plan, tmp_path)
    code = result.code
    assert "ops.box(" in code
    assert "ops.cut(" in code
    assert "bottom_face_center" in code
    assert result.params_json.exists()


def test_generic_cases_end_to_end(tmp_path: Path):
    settings = Settings(runs_dir=tmp_path / "runs", project_root=PROJECT_ROOT)
    for case_id in ("case06_l_bracket", "case07_flange_plate", "case08_open_box"):
        case = load_case(PROJECT_ROOT / "cases" / case_id)
        result = run_case(case, settings=settings, llm=MockLLM())
        assert result.success, (case_id, result.model_dump())
        assert result.repairs == 0, (case_id, result.model_dump())
        assert result.status == "model_ready", (case_id, result.model_dump())
