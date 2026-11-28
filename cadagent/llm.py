"""
LLM 提供程序适配器加上基于离线规则的 MockLLM。代理核心只知道``LLMClient.complete(...)``。
``MockLLM`` 使基本对话 + 建模流程无需任何 API 密钥即可运行；
通过设置 LLM_PROVIDER LLM_API_KEY LLM_BASE_URL 切换到真正的 OpenAI 兼容端点。
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from .config import Settings


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0


class LLMClient(ABC):
    @abstractmethod
    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        task: str,
        context: dict[str, Any] | None = None,
        temperature: float = 0.2,
    ) -> LLMResult:
        """Return raw model text. ``task`` is clarify/plan/repair."""


def strip_json_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def parse_json(text: str) -> dict[str, Any]:
    obj = json.loads(strip_json_fence(text))
    if not isinstance(obj, dict):
        raise ValueError("LLM output must be a JSON object")
    return obj


# ---------------------------------------------------------------------------
# Mock LLM: enough Chinese patterns to demo the whole loop offline.
# ---------------------------------------------------------------------------

_CONFIRM = re.compile(r"^(可以|好|好的|行|没问题|默认|你定|用建议值|同意)[。.!！]*$")
_NEGATIVE = re.compile(r"(不需要|不要|不用|去掉|取消)")


def _slot(slots: dict[str, Any], name: str) -> dict[str, Any]:
    value = slots.get(name)
    return value if isinstance(value, dict) else {}


def _slot_value(slots: dict[str, Any], name: str, default: Any = None) -> Any:
    value = _slot(slots, name).get("value")
    return default if value is None else value


def _slot_status(slots: dict[str, Any], name: str) -> str:
    return str(_slot(slots, name).get("status", "missing"))


class MockLLM(LLMClient):
    """Rule-based stand-in for a real model.

    It is deliberately small: the goal is a reproducible basic flow, not
    general language understanding.
    """

    model = "mock"
    fallback_reason = ""

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        task: str,
        context: dict[str, Any] | None = None,
        temperature: float = 0.2,
    ) -> LLMResult:
        started = time.perf_counter()
        context = context or {}
        if task == "clarify":
            payload = self._clarify(context)
        elif task == "plan":
            payload = self._plan(context)
        elif task == "repair":
            payload = self._repair(context)
        elif task == "ping":
            payload = {"ok": True, "model": self.model}
        else:
            raise LLMError(f"unknown mock task: {task}")
        return LLMResult(
            text=json.dumps(payload, ensure_ascii=False),
            model=self.model,
            usage={},
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    # -- clarify -----------------------------------------------------------
    def _clarify(self, context: dict[str, Any]) -> dict[str, Any]:
        text = str(context.get("user_text", ""))
        slots = dict(context.get("slots", {}))
        updates: dict[str, Any] = {}

        m = re.search(
            r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*"
            r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*"
            r"(\d+(?:\.\d+)?)",
            text,
        )
        if m:
            updates["device_size"] = {
                "value": [float(m.group(1)), float(m.group(2)), float(m.group(3))],
                "unit": "mm",
                "source": "user",
                "status": "confirmed",
            }

        if re.search(r"(横竖|竖横|都放|都可以|横放.*竖放|竖放.*横放)", text):
            updates["orientation"] = {"value": "both", "source": "user", "status": "confirmed"}
        elif "竖" in text:
            updates["orientation"] = {"value": "portrait", "source": "user", "status": "confirmed"}
        elif "横" in text:
            updates["orientation"] = {"value": "landscape", "source": "user", "status": "confirmed"}

        angle = re.search(r"(\d+(?:\.\d+)?)\s*(?:°|度)", text)
        if angle:
            updates["support_angle"] = {
                "value": float(angle.group(1)),
                "unit": "deg",
                "source": "user",
                "status": "confirmed",
            }

        if re.search(r"(充电|插线|数据线|缺口|避让)", text):
            updates["charging"] = {
                "value": not bool(_NEGATIVE.search(text)),
                "source": "user",
                "status": "confirmed",
            }
        elif _NEGATIVE.search(text) and "充" in text:
            updates["charging"] = {"value": False, "source": "user", "status": "confirmed"}
        elif re.search(r"不需要|不要", text) and _slot_status(slots, "charging") != "confirmed":
            updates["charging"] = {"value": False, "source": "user", "status": "confirmed"}

        if re.search(r"(一体|一体式|固定式)", text):
            updates["structure"] = {
                "value": "one-piece",
                "source": "user",
                "status": "confirmed",
            }

        if _CONFIRM.match(text.strip()):
            for name in ("support_angle", "charging", "structure"):
                current = _slot(slots, name)
                if current.get("status") == "suggested":
                    current = dict(current)
                    current["status"] = "confirmed"
                    updates[name] = current

        merged = _merge_slots(slots, updates)
        questions = self._questions(merged)
        ready = all(
            _slot_status(merged, name) == "confirmed"
            for name in ("device_size", "orientation", "support_angle", "charging")
        )
        message = "条件已齐，开始规划模型。" if ready else "我需要再确认几个条件："
        return {"updates": updates, "questions": questions, "message": message, "ready_to_plan": ready}

    def _questions(self, slots: dict[str, Any]) -> list[dict[str, Any]]:
        questions: list[dict[str, Any]] = []
        if _slot_status(slots, "device_size") != "confirmed":
            questions.append(
                {
                    "slot": "device_size",
                    "text": "需要承托什么设备？请给出大约长×宽×厚（mm），例如 160×78×12。",
                }
            )
        if _slot_status(slots, "orientation") != "confirmed":
            questions.append(
                {
                    "slot": "orientation",
                    "text": "手机是横放、竖放，还是都可以？",
                    "options": ["横放", "竖放", "都可以"],
                }
            )
        if questions:
            return questions[:2]

        if _slot_status(slots, "support_angle") != "confirmed":
            questions.append(
                {
                    "slot": "support_angle",
                    "text": "支撑角度建议 65°，可以吗？也可以直接给一个角度。",
                    "options": ["65°", "70°", "75°"],
                }
            )
        if _slot_status(slots, "charging") != "confirmed":
            questions.append(
                {
                    "slot": "charging",
                    "text": "需要预留充电线缺口吗？",
                    "options": ["需要", "不需要"],
                }
            )
        return questions[:2]

    # -- plan --------------------------------------------------------------
    def _plan(self, context: dict[str, Any]) -> dict[str, Any]:
        slots = context.get("slots", {})
        device = _slot_value(slots, "device_size", [160.0, 78.0, 12.0])
        if isinstance(device, str):
            nums = re.findall(r"\d+(?:\.\d+)?", device)
            device = [float(x) for x in nums[:3]] or [160.0, 78.0, 12.0]
        device = list(device)
        while len(device) < 3:
            device.append(12.0)

        angle = float(_slot_value(slots, "support_angle", 65.0))
        angle = max(30.0, min(85.0, angle))
        charging = bool(_slot_value(slots, "charging", False))

        longest = max(float(device[0]), float(device[1]))
        base_w = round(min(140.0, max(100.0, longest * 0.75)), 1)
        support_h = round(min(90.0, max(60.0, longest * 0.45)), 1)
        base_d, base_t, support_t = 80.0, 4.0, 4.0
        lip_h, lip_t = 14.0, 4.0
        notch_w, notch_h = (20.0, 12.0) if charging else (0.0, 0.0)

        params = {
            "base_w": base_w,
            "base_d": base_d,
            "base_t": base_t,
            "support_h": support_h,
            "support_t": support_t,
            "angle": angle,
            "lip_h": lip_h,
            "lip_t": lip_t,
            "notch_w": notch_w,
            "notch_h": notch_h,
        }
        features = [{"op": "stand_body", "note": "侧面轮廓拉伸成一体式支架"}]
        if notch_w > 0:
            features.append({"op": "cut_charging_notch", "note": "底部托唇切出充电避让缺口"})

        checks = [
            {"id": "solid_valid", "kind": "geometry", "expected": True},
            {"id": "volume_positive", "kind": "geometry", "expected": True},
            {"id": "bbox_x", "kind": "requirement", "expected": base_w, "tol": 0.5, "unit": "mm"},
            {
                "id": "bbox_z",
                "kind": "requirement",
                "expected": round(base_t + support_h, 1),
                "tol": 0.5,
                "unit": "mm",
            },
            {
                "id": "support_angle",
                "kind": "requirement",
                "expected": angle,
                "tol": 2.0,
                "unit": "deg",
            },
        ]
        if notch_w > 0:
            checks.append(
                {
                    "id": "notch_width",
                    "kind": "requirement",
                    "expected": notch_w,
                    "tol": 0.5,
                    "unit": "mm",
                }
            )

        return {
            "part": "phone_stand",
            "summary": "桌面手机支架：底板、后支撑、前托唇，可选充电缺口。",
            "params": params,
            "features": features,
            "checks": checks,
            "assumptions": [
                "设备长边决定支架宽度，默认留出余量。",
                "支撑角度由用户确认；未给角度时建议 65°。",
                "圆角、阵列等特征留作后续扩展。",
            ],
        }

    # -- repair ------------------------------------------------------------
    def _repair(self, context: dict[str, Any]) -> dict[str, Any]:
        plan = dict(context.get("plan", {}))
        plan["params"] = dict(plan.get("params", {}))
        plan["features"] = [dict(f) for f in plan.get("features", [])]
        report = context.get("validation", {}) or {}
        params = plan["params"]
        for failure in report.get("failures", []):
            cid = failure.get("id")
            expected = failure.get("expected")
            if cid == "support_angle" and expected is not None:
                params["angle"] = float(expected)
            elif cid == "notch_width" and expected is not None:
                params["notch_w"] = float(expected)
            elif cid == "bbox_x" and expected is not None:
                params["base_w"] = float(expected)
            elif cid == "bbox_z" and expected is not None:
                params["support_h"] = max(1.0, float(expected) - float(params.get("base_t", 4.0)))
        if float(params.get("notch_w", 0.0)) > 0 and not any(
            f.get("op") == "cut_charging_notch" for f in plan["features"]
        ):
            plan["features"].append({"op": "cut_charging_notch", "note": "repair: 补上缺口"})
        return plan


def _merge_slots(slots: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    merged = {name: dict(value) for name, value in slots.items() if isinstance(value, dict)}
    for name, value in updates.items():
        if isinstance(value, dict):
            merged[name] = dict(value)
    return merged


# ---------------------------------------------------------------------------
# Real provider: OpenAI-compatible chat completions over stdlib HTTP.
# ---------------------------------------------------------------------------

class OpenAICompatClient(LLMClient):
    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = settings.base_url.rstrip("/")
        self.model = settings.model

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        task: str,
        context: dict[str, Any] | None = None,
        temperature: float = 0.2,
    ) -> LLMResult:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(1, 4):
            started = time.perf_counter()
            try:
                request = urllib.request.Request(
                    self.base_url + "/chat/completions",
                    data=data,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {self.settings.api_key}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=90) as response:
                    body = json.loads(response.read().decode("utf-8"))
                text = body["choices"][0]["message"]["content"]
                return LLMResult(
                    text=text,
                    model=body.get("model", self.model),
                    usage=body.get("usage", {}),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:800]
                last_error = LLMError(f"HTTP {exc.code}: {detail}")
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except Exception as exc:  # network errors
                last_error = exc
            time.sleep(1.2 * attempt)
        raise LLMError(f"LLM request failed: {last_error}")


def build_llm(settings: Settings) -> LLMClient:
    if settings.using_mock:
        mock = MockLLM()
        if settings.provider.lower() != "mock" and not settings.api_key:
            mock.fallback_reason = "LLM_API_KEY 为空，已回退到 MockLLM。"
        return mock
    return OpenAICompatClient(settings)
