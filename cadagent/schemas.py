"""Shared data contracts (v0).

Keep this module dependency-free: everything imports it, it imports nothing
from the rest of the agent.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

SCHEMA_VERSION = "v0"


class SlotSource(str, Enum):
    USER = "user"
    AGENT = "agent"
    DEFAULT = "default"


class SlotStatus(str, Enum):
    MISSING = "missing"
    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    CONFLICTING = "conflicting"


class AgentStatus(str, Enum):
    NEED_CLARIFICATION = "need_clarification"
    MODEL_READY = "model_ready"
    FAILED = "failed"


class Slot(BaseModel):
    name: str
    value: Any = None
    unit: str | None = None
    source: SlotSource = SlotSource.USER
    status: SlotStatus = SlotStatus.MISSING
    note: str | None = None


class Question(BaseModel):
    slot: str
    text: str
    options: list[str] = Field(default_factory=list)


class RequirementState(BaseModel):
    slots: dict[str, Slot] = Field(default_factory=dict)
    missing_required: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    ready_to_plan: bool = False


class Feature(BaseModel):
    """One node in a feature graph.

    ``args`` values may be literals, ``$param`` references, or compile-time
    expressions starting with ``=`` (for example ``"=base_d / 2"``).
    ``target``/``inputs`` reference earlier feature ids.  Legacy ops use only
    ``op`` and read all arguments from ModelPlan.params.
    """

    id: str = ""
    op: str
    args: dict[str, Any] = Field(default_factory=dict)
    target: str | None = None
    inputs: list[str] = Field(default_factory=list)
    when: str | None = None
    note: str | None = None


class CheckSpec(BaseModel):
    id: str
    kind: str = "requirement"  # process | geometry | requirement
    expected: Any = None
    tol: float | None = None
    unit: str | None = None


class ModelPlan(BaseModel):
    part: str = "phone_stand"
    summary: str = ""
    # Raw LLM output may put "=expression" / "$param" strings here; the
    # orchestrator resolves them to floats before compiling.
    params: dict[str, float | str] = Field(default_factory=dict)
    features: list[Feature] = Field(default_factory=list)
    checks: list[CheckSpec] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class CheckResult(BaseModel):
    id: str
    kind: str
    ok: bool
    expected: Any = None
    actual: Any = None
    tol: float | None = None
    unit: str | None = None
    message: str = ""


class ValidationReport(BaseModel):
    passed: bool = False
    checks: list[CheckResult] = Field(default_factory=list)
    failures: list[CheckResult] = Field(default_factory=list)
    suggested_fix: str | None = None
    runtime_ms: int = 0


class Artifacts(BaseModel):
    step: str | None = None
    stl: str | None = None
    model_py: str | None = None
    params_json: str | None = None
    viewport_before: str | None = None
    viewport_after: str | None = None
    log_dir: str | None = None


class AgentResponse(BaseModel):
    status: AgentStatus
    message: str
    questions: list[Question] = Field(default_factory=list)
    slots: dict[str, Slot] = Field(default_factory=dict)
    plan: ModelPlan | None = None
    validation: ValidationReport | None = None
    artifacts: Artifacts = Field(default_factory=Artifacts)
    run_id: str = ""
    version: int = 0
    repair_count: int = 0


class Versions(BaseModel):
    python: str = ""
    simplecadapi: str = ""
    llm_provider: str = ""
    llm_model: str = ""
    prompt_version: str = "v1"
    git_commit: str | None = None


class RunMeta(BaseModel):
    run_id: str
    started_at: str
    versions: Versions
    status: str = ""
    repair_count: int = 0
    artifacts: Artifacts = Field(default_factory=Artifacts)


class CaseSpec(BaseModel):
    id: str
    title: str = ""
    turns: list[str] = Field(default_factory=list)
    required_slots: list[str] = Field(default_factory=list)
    acceptance: list[CheckSpec] = Field(default_factory=list)
    max_repairs: int = 2
    max_runtime_s: int = 120
    expect_status: str | None = None
    questions_include: list[str] = Field(default_factory=list)


class CaseResult(BaseModel):
    case: str
    success: bool
    first_pass: bool
    repairs: int
    runtime_s: float
    max_dim_error: float | None = None
    status: str = ""
    failure_category: str = "none"
    note: str = ""
