"""Edit a saved Studio model without replacing later build directories.

The caller must hold the session lock. The normal checkpoint tracks the active
model. A separate index preserves the highest allocated number across restarts.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .cadlib import GENERIC_OPS
from .orchestrator import AgentSession, KNOWN_PARTS
from .schemas import Artifacts, CheckSpec, ModelPlan, RequirementState, Slot, SlotStatus, ValidationReport


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def latest_version(session: AgentSession) -> int:
    index = session.session_dir / "studio" / "latest.json"
    if not index.is_file():
        return session.version
    return max(session.version, int(json.loads(index.read_text(encoding="utf-8"))["version"]))


def context_path(session: AgentSession, version: int) -> Path:
    return session.session_dir / "studio" / f"v{version}.json"


def _remember(session: AgentSession, parent: int | None = None) -> None:
    path = context_path(session, session.version)
    if path.is_file() or not session.plan or session.last_failed:
        return
    _save(path, {
        "parent_version": parent,
        "state": session.state.model_dump(mode="json"),
        "uses_builder": session._uses_builder,
        "raw_checks": [check.model_dump(mode="json") for check in session._raw_checks],
        "repair_count": session.repair_count,
    })


def select_version(session: AgentSession, number: int) -> None:
    """Restore plan, validation and build inputs, never execute a historical script on selection."""
    folder = session.session_dir / f"v{number}"
    raw = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw.get("part") or not isinstance(raw.get("params"), dict):
        raise ValueError("missing plan")
    plan = ModelPlan.model_validate(raw)
    if plan.features and plan.features[0].op == "sca_notebook":
        from .compiler import resolve_notebook_workspace

        relocated = resolve_notebook_workspace(plan.features[0].args, folder, session.session_dir)
        if relocated:
            plan.features[0].args["workspace"] = relocated
    report_file = folder / "validation.json"
    report = ValidationReport.model_validate_json(report_file.read_bytes()) if report_file.is_file() else None
    if report and not report.passed:
        raise ValueError("failed validation")

    context = context_path(session, number)
    if context.is_file():
        saved = json.loads(context.read_text(encoding="utf-8"))
        state = RequirementState.model_validate(saved["state"])
        builder = saved["uses_builder"]
        checks = [CheckSpec.model_validate(item) for item in saved["raw_checks"]]
        repairs = int(saved["repair_count"])
    else:
        # Older runs have only the resolved plan. Do not borrow a later model's
        # slots or validation expressions, even if its part has the same name.
        state = RequirementState(ready_to_plan=True)
        state.slots["part_type"] = Slot(name="part_type", value=plan.part, status=SlotStatus.CONFIRMED)
        if plan.part == "phone_stand" and "angle" in plan.params:
            state.slots["support_angle"] = Slot(name="support_angle", value=plan.params["angle"],
                                                unit="deg", status=SlotStatus.CONFIRMED)
        builder = (plan.part in KNOWN_PARTS and not any(f.op in {"sca_script", "sca_notebook"} for f in plan.features)
                   and (any(f.op not in GENERIC_OPS for f in plan.features)
                        or bool(session.plan and session.plan.part == plan.part and session._uses_builder)))
        checks, repairs = [], 0

    def artifact(name: str) -> str | None:
        path = folder / name
        return str(path) if path.is_file() else None

    artifacts = Artifacts(step=artifact("model.step"), stl=artifact("model.stl"),
                          model_py=artifact("model.py"), params_json=artifact("params.json"),
                          viewport_after=artifact("viewport.png"), log_dir=str(folder))
    latest = latest_version(session)
    _remember(session)
    _save(session.session_dir / "studio" / "latest.json", {"version": latest})
    fields = dict(version=number, plan=plan, state=state, last_validation=report, repair_count=repairs,
                  last_artifacts=artifacts, last_success_viewport=artifacts.viewport_after,
                  last_failed=False, last_error_log="", pending_questions=[], _last_request="",
                  _uses_builder=builder, _raw_checks=checks)
    original = {key: getattr(session, key) for key in fields}
    try:
        for key, value in fields.items():
            setattr(session, key, value)
        session._persist()
    except Exception:
        for key, value in original.items():
            setattr(session, key, value)
        raise


class StudioSession(AgentSession):
    """Distinguish the model being edited from the counter for new build files."""

    _edit_origin: tuple[int, int] | None = None

    def _model_version(self) -> int:
        if self._edit_origin and self.version == self._edit_origin[1]:
            return self._edit_origin[0]
        return self.version

    def _context(self, user_text: str = "") -> dict:
        context = super()._context(user_text)
        context["version"] = self._model_version()
        return context

    def _record_trace(self, event: dict) -> None:
        super()._record_trace({"version": self._model_version(), **event})

    @contextmanager
    def append_build(self) -> Iterator[None]:
        """Reserve new probe and model numbers after the tip, including across holes."""
        base = self.version
        latest = latest_version(self)
        self._edit_origin = (base, latest)
        self.version = latest
        try:
            yield
        finally:
            self._edit_origin = None
            if self.version > latest:
                if self.last_validation and self.last_validation.passed and not self.last_failed:
                    _remember(self, base or None)
            elif base != latest:
                # A clarification or invalid patch did not create a version.
                self.version = base
                self._persist()
