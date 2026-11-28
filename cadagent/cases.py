"""Run a scripted case and produce one metrics row."""

from __future__ import annotations

import csv
import time
from pathlib import Path

from .config import Settings
from .llm import LLMClient
from .orchestrator import AgentSession
from .schemas import AgentStatus, CaseResult, CaseSpec
from .validator import max_dim_error


def load_case(path: str | Path) -> CaseSpec:
    path = Path(path)
    if path.is_dir():
        path = path / "case.json"
    return CaseSpec.model_validate_json(path.read_text(encoding="utf-8"))


def _failure_category(session: AgentSession) -> str:
    report = session.last_validation
    if report is None:
        return "no_validation"
    if not report.checks:
        return "no_checks"
    ids = {failure.id for failure in report.failures}
    for prefix, category in (
        ("process_", "runtime_error"),
        ("step_", "export_error"),
        ("solid", "geometry_invalid"),
        ("volume", "geometry_invalid"),
        ("bbox_", "dimension_out_of_tol"),
        ("support_angle", "dimension_out_of_tol"),
        ("notch_", "dimension_out_of_tol"),
    ):
        if any(item.startswith(prefix) for item in ids):
            return category
    return "validation_failed"


def run_case(
    case: CaseSpec,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
) -> CaseResult:
    settings = settings or Settings()
    session = AgentSession(settings=settings, llm=llm, acceptance=[])
    started = time.perf_counter()
    responses = []
    for index, turn in enumerate(case.turns):
        # Acceptance describes the final deliverable; intermediate turns are
        # validated against the plan's own dynamic checks.
        session.acceptance = case.acceptance if index == len(case.turns) - 1 else []
        responses.append(session.handle(turn))
    runtime_s = time.perf_counter() - started
    final = responses[-1] if responses else None

    if case.expect_status == "need_clarification":
        asked = {
            question.slot
            for response in responses
            for question in response.questions
        }
        success = bool(asked.intersection(case.questions_include or case.required_slots))
        category = "none" if success else "clarification_missing"
        max_error = None
    else:
        success = bool(
            final
            and final.status == AgentStatus.MODEL_READY
            and final.validation
            and final.validation.passed
        )
        category = "none" if success else _failure_category(session)
        max_error = max_dim_error(session.last_validation)

    return CaseResult(
        case=case.id,
        success=success,
        first_pass=success and session.repair_count == 0,
        repairs=session.repair_count,
        runtime_s=round(runtime_s, 3),
        max_dim_error=round(max_error, 4) if max_error is not None else None,
        status=final.status.value if final else "",
        failure_category=category,
        note=final.message if final else "",
    )


def append_metrics(result: CaseResult, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    fieldnames = list(result.model_dump().keys())
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        if new_file:
            writer.writeheader()
        writer.writerow(result.model_dump())
