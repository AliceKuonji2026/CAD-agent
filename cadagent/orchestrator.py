"""Agent state machine: clarify -> plan -> compile -> execute -> validate -> repair."""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .compiler import CompileError, compile_plan
from .config import Settings
from .llm import LLMClient, LLMError, build_llm, parse_json
from .sandbox import execute
from .schemas import (
    AgentResponse,
    AgentStatus,
    Artifacts,
    CheckSpec,
    Feature,
    ModelPlan,
    Question,
    RequirementState,
    Slot,
    SlotSource,
    SlotStatus,
    ValidationReport,
)
from .validator import validate

REQUIRED_SLOTS = ("device_size", "orientation", "support_angle", "charging")
ALLOWED_PATCHES: dict[str, tuple[float, float]] = {
    "angle": (30.0, 85.0),
    "notch_w": (0.0, 60.0),
    "base_w": (60.0, 220.0),
    "support_h": (30.0, 120.0),
    "lip_h": (5.0, 30.0),
}


def parse_modification(text: str) -> dict[str, float] | None:
    """Small deterministic NL->parameter patch parser for the offline demo."""
    patch: dict[str, float] = {}
    patterns: dict[str, list[str]] = {
        "angle": [
            r"角度\s*(?:改成|调整为|改为|换成|设为|调到|到)?\s*(\d+(?:\.\d+)?)",
            r"(\d+(?:\.\d+)?)\s*(?:°|度)",
        ],
        "notch_w": [
            r"缺口[^0-9]{0,12}(\d+(?:\.\d+)?)",
            r"缺口.{0,6}宽[^0-9]{0,6}(\d+(?:\.\d+)?)",
        ],
        "base_w": [r"底座[^0-9]{0,12}宽[^0-9]{0,6}(\d+(?:\.\d+)?)"],
        "support_h": [r"支撑[^0-9]{0,12}高[^0-9]{0,6}(\d+(?:\.\d+)?)"],
        "lip_h": [r"托唇[^0-9]{0,12}高[^0-9]{0,6}(\d+(?:\.\d+)?)"],
    }
    for key, alternatives in patterns.items():
        for pattern in alternatives:
            match = re.search(pattern, text)
            if match:
                patch[key] = float(match.group(1))
                break
    if re.search(r"(去掉|不要|取消).{0,4}缺口", text):
        patch["notch_w"] = 0.0
    elif "缺口" in text and "notch_w" not in patch:
        patch["notch_w"] = 20.0
    return patch or None


class AgentSession:
    def __init__(
        self,
        settings: Settings | None = None,
        llm: LLMClient | None = None,
        acceptance: list[CheckSpec] | None = None,
    ):
        self.settings = settings or Settings()
        self.llm = llm or build_llm(self.settings)
        self.acceptance = acceptance or []
        self.session_id = "s_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        self.session_dir = self.settings.runs_dir / self.session_id
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.conversation_path = self.session_dir / "conversation.jsonl"
        self.started_at = datetime.now().isoformat(timespec="seconds")

        self.state = RequirementState()
        self._init_slots()
        self.plan: ModelPlan | None = None
        self.version = 0
        self.repair_count = 0
        self.last_artifacts = Artifacts(log_dir=str(self.session_dir))
        self.last_validation: ValidationReport | None = None
        self.last_success_viewport: str | None = None
        self._persist()

    # -- public ------------------------------------------------------------
    def handle(self, text: str) -> AgentResponse:
        text = text.strip()
        self._log_event("user", {"text": text})
        try:
            if self.plan is not None:
                patch = parse_modification(text)
                if patch:
                    return self.apply_params(patch, note=text)
                if self.settings.using_mock:
                    return self._response(
                        AgentStatus.MODEL_READY,
                        "当前模型已生成。本轮只支持参数修改：支撑角度、缺口宽度、底座宽、支撑高、托唇高。"
                        "请给出具体数值，例如“把角度改成 70 度”。",
                    )
                # A real model can handle structural edits; keep existing state
                # as context and re-plan.
                plan_data = self._complete_json("plan", text)
                self.plan = ModelPlan.model_validate(plan_data)
                return self._build(self.plan)

            data = self._complete_json("clarify", text)
            updates = data.get("updates") or {}
            self._apply_updates(updates if isinstance(updates, dict) else {})
            questions = []
            for item in data.get("questions") or []:
                if isinstance(item, dict) and item.get("text"):
                    questions.append(
                        Question(
                            slot=str(item.get("slot", "")),
                            text=str(item["text"]),
                            options=item.get("options") or [],
                        )
                    )
            if not self._compute_ready():
                message = data.get("message") or "我需要再确认几个条件："
                self._log_event("agent", {"text": message, "questions": [q.model_dump() for q in questions]})
                self._persist()
                return self._response(AgentStatus.NEED_CLARIFICATION, message, questions=questions)

            plan_data = self._complete_json("plan", text)
            self.plan = ModelPlan.model_validate(plan_data)
            return self._build(self.plan)
        except (CompileError, LLMError, ValueError, json.JSONDecodeError) as exc:
            self._log_event("error", {"text": str(exc)})
            return self._response(AgentStatus.FAILED, f"处理失败：{exc}")
        except Exception as exc:  # defensive: keep the session alive
            self._log_event("error", {"text": f"{type(exc).__name__}: {exc}"})
            return self._response(AgentStatus.FAILED, f"内部错误：{type(exc).__name__}: {exc}")

    def apply_params(self, patch: dict[str, float], note: str = "") -> AgentResponse:
        if self.plan is None:
            return self._response(AgentStatus.FAILED, "还没有模型，无法修改参数。")
        clean: dict[str, float] = {}
        for key, value in patch.items():
            if key not in ALLOWED_PATCHES:
                continue
            low, high = ALLOWED_PATCHES[key]
            if not (low <= float(value) <= high):
                return self._response(
                    AgentStatus.FAILED,
                    f"参数 {key}={value} 超出允许范围 [{low}, {high}]，请换一个值。",
                )
            clean[key] = float(value)
        if not clean:
            return self._response(AgentStatus.FAILED, "没有识别到可修改的参数。")

        params = dict(self.plan.params)
        params.update(clean)
        features = [f for f in self.plan.features if f.op != "cut_charging_notch"]
        if float(params.get("notch_w", 0.0)) > 0:
            features.append(Feature(op="cut_charging_notch", note="参数修改：保留充电缺口"))
        self.plan = ModelPlan(
            part=self.plan.part,
            summary=self.plan.summary,
            params=params,
            features=features,
            checks=self._sync_checks(params),
            assumptions=self.plan.assumptions,
        )
        if "angle" in clean:
            self.state.slots["support_angle"] = Slot(
                name="support_angle",
                value=params["angle"],
                unit="deg",
                source=SlotSource.USER,
                status=SlotStatus.CONFIRMED,
            )
            self._compute_ready()
        self._log_event("modify", {"patch": clean, "note": note})
        return self._build(self.plan)

    # -- dialogue ----------------------------------------------------------
    def _init_slots(self) -> None:
        self.state.slots = {
            "device_size": Slot(
                name="device_size", unit="mm", source=SlotSource.USER, status=SlotStatus.MISSING
            ),
            "orientation": Slot(
                name="orientation", source=SlotSource.USER, status=SlotStatus.MISSING
            ),
            "support_angle": Slot(
                name="support_angle",
                value=65.0,
                unit="deg",
                source=SlotSource.AGENT,
                status=SlotStatus.SUGGESTED,
            ),
            "charging": Slot(
                name="charging", source=SlotSource.USER, status=SlotStatus.MISSING
            ),
            "structure": Slot(
                name="structure",
                value="one-piece",
                source=SlotSource.AGENT,
                status=SlotStatus.SUGGESTED,
            ),
        }

    def _apply_updates(self, updates: dict[str, Any]) -> None:
        for name, payload in updates.items():
            if not isinstance(payload, dict):
                payload = {"value": payload}
            current = self.state.slots.get(name)
            merged = current.model_dump() if current else {"name": name}
            merged.update(payload)
            merged["name"] = name
            self.state.slots[name] = Slot(**merged)
        self._compute_ready()

    def _compute_ready(self) -> bool:
        missing = [
            name
            for name in REQUIRED_SLOTS
            if name not in self.state.slots
            or self.state.slots[name].status != SlotStatus.CONFIRMED
            or self.state.slots[name].value is None
        ]
        self.state.missing_required = missing
        self.state.ready_to_plan = not missing and not self.state.conflicts
        return self.state.ready_to_plan

    def _sync_checks(self, params: dict[str, float]) -> list[CheckSpec]:
        """Keep derived checks consistent after a deterministic parameter edit."""
        checks: list[CheckSpec] = []
        source_checks = self.plan.checks if self.plan else []
        for check in source_checks:
            updated = check.model_copy(deep=True)
            if check.id == "support_angle":
                updated.expected = float(params["angle"])
            elif check.id == "notch_width":
                updated.expected = float(params["notch_w"])
            elif check.id == "bbox_x":
                updated.expected = float(params["base_w"])
            elif check.id == "bbox_z":
                updated.expected = round(
                    float(params["base_t"]) + float(params["support_h"]), 1
                )
            checks.append(updated)
        notch_w = float(params.get("notch_w", 0.0))
        if notch_w > 0 and not any(check.id == "notch_width" for check in checks):
            checks.append(
                CheckSpec(
                    id="notch_width",
                    kind="requirement",
                    expected=notch_w,
                    tol=0.5,
                    unit="mm",
                )
            )
        if notch_w <= 0:
            checks = [check for check in checks if check.id != "notch_width"]
        return checks

    # -- build / repair ----------------------------------------------------
    def _build(self, plan: ModelPlan) -> AgentResponse:
        self.repair_count = 0
        previous_viewport = self.last_success_viewport
        report: ValidationReport | None = None
        execution = None
        compile_result = None
        run_dir: Path | None = None

        while True:
            self.version += 1
            run_dir = self.session_dir / f"v{self.version}"
            compile_result = compile_plan(plan, run_dir)
            execution = execute(
                compile_result.model_py,
                run_dir,
                self.settings.project_root,
                self.settings.timeout_s,
            )
            report = validate(plan, execution, self.acceptance)
            self.last_validation = report
            (run_dir / "stdout.log").write_text(execution.stdout, encoding="utf-8")
            (run_dir / "stderr.log").write_text(execution.stderr, encoding="utf-8")
            (run_dir / "validation.json").write_text(
                report.model_dump_json(indent=2), encoding="utf-8"
            )
            self._log_event(
                "validation",
                {
                    "version": self.version,
                    "passed": report.passed,
                    "failures": [f.model_dump() for f in report.failures],
                },
            )
            if report.passed or self.repair_count >= self.settings.max_repairs:
                break
            self.repair_count += 1
            repair_data = self._complete_json("repair", "")
            plan = ModelPlan.model_validate(repair_data)
            self.plan = plan

        artifacts = Artifacts(
            step=execution.artifacts.step if execution else None,
            stl=execution.artifacts.stl if execution else None,
            model_py=execution.artifacts.model_py if execution else None,
            params_json=execution.artifacts.params_json if execution else None,
            viewport_before=previous_viewport,
            viewport_after=execution.artifacts.viewport_after if execution else None,
            log_dir=str(run_dir) if run_dir else str(self.session_dir),
        )
        self.last_artifacts = artifacts
        if report.passed and artifacts.viewport_after:
            self.last_success_viewport = artifacts.viewport_after
        self._persist()

        if report.passed:
            message = (
                f"模型已生成并通过校验（v{self.version}）。"
                f"STEP: {artifacts.step}；截图: {artifacts.viewport_after}"
            )
            if self.repair_count:
                message += f"；修复 {self.repair_count} 次后通过"
            return self._response(AgentStatus.MODEL_READY, message, artifacts=artifacts)
        failures = "; ".join(f.message for f in report.failures[:3]) or "未知校验失败"
        return self._response(
            AgentStatus.FAILED,
            f"模型生成失败（v{self.version}，重试 {self.repair_count} 次）：{failures}",
            artifacts=artifacts,
        )

    # -- LLM plumbing ------------------------------------------------------
    def _prompt(self, task: str) -> str:
        path = self.settings.project_root / "cadagent" / "prompts" / f"{task}_v1.md"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return f"Return a JSON object for the {task} step."

    def _messages(self, task: str, text: str) -> list[dict[str, str]]:
        context = self._context(text)
        return [
            {
                "role": "system",
                "content": self._prompt(task)
                + "\n\n当前状态（JSON）：\n"
                + json.dumps(context, ensure_ascii=False, indent=2),
            },
            {"role": "user", "content": text},
        ]

    def _complete_json(self, task: str, text: str) -> dict[str, Any]:
        messages = self._messages(task, text)
        last_error: Exception | None = None
        for attempt in range(2):
            result = self.llm.complete(
                messages,
                task=task,
                context=self._context(text),
                temperature=self.settings.temperature,
            )
            self._log_event(
                "llm",
                {
                    "task": task,
                    "model": result.model,
                    "latency_ms": result.latency_ms,
                    "usage": result.usage,
                },
            )
            try:
                return parse_json(result.text)
            except Exception as exc:
                last_error = exc
                messages = messages + [
                    {"role": "assistant", "content": result.text[:4000]},
                    {
                        "role": "user",
                        "content": "上面的输出不是合法 JSON 对象。只输出一个合法 JSON 对象，不要代码围栏或解释。",
                    },
                ]
        raise ValueError(f"LLM 未返回合法 JSON: {last_error}")

    def _context(self, user_text: str = "") -> dict[str, Any]:
        return {
            "user_text": user_text,
            "slots": {
                name: slot.model_dump(mode="json") for name, slot in self.state.slots.items()
            },
            "plan": self.plan.model_dump(mode="json") if self.plan else None,
            "validation": self.last_validation.model_dump(mode="json") if self.last_validation else None,
            "version": self.version,
        }

    # -- response / logging ------------------------------------------------
    def _run_id(self) -> str:
        return f"{self.session_id}-v{self.version}"

    def _response(
        self,
        status: AgentStatus,
        message: str,
        *,
        questions: list[Question] | None = None,
        artifacts: Artifacts | None = None,
    ) -> AgentResponse:
        response = AgentResponse(
            status=status,
            message=message,
            questions=questions or [],
            slots=self.state.slots,
            plan=self.plan,
            validation=self.last_validation,
            artifacts=artifacts or self.last_artifacts,
            run_id=self._run_id(),
            version=self.version,
            repair_count=self.repair_count,
        )
        self._log_event(
            "agent",
            {
                "status": status.value,
                "text": message,
                "questions": [q.model_dump() for q in response.questions],
                "run_id": response.run_id,
            },
        )
        return response

    def _persist(self) -> None:
        session = {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "state": self.state.model_dump(mode="json"),
            "plan": self.plan.model_dump(mode="json") if self.plan else None,
            "version": self.version,
            "repair_count": self.repair_count,
            "artifacts": self.last_artifacts.model_dump(mode="json"),
            "last_validation": self.last_validation.model_dump(mode="json") if self.last_validation else None,
        }
        (self.session_dir / "session.json").write_text(
            json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        meta = {
            "run_id": self._run_id(),
            "started_at": self.started_at,
            "versions": self.settings.versions().model_dump(mode="json"),
            "status": self.state.ready_to_plan,
            "repair_count": self.repair_count,
        }
        (self.session_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _log_event(self, event: str, payload: dict[str, Any]) -> None:
        record = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "event": event,
            "payload": payload,
        }
        with self.conversation_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
