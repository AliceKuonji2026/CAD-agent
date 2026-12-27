"""
LLM 提供程序适配器加上基于离线规则的 MockLLM。代理核心只知道``LLMClient.complete(...)``。
``MockLLM`` 使基本对话 + 建模流程无需任何 API 密钥即可运行；
通过设置 LLM_PROVIDER LLM_API_KEY LLM_BASE_URL 切换到真正的 OpenAI 兼容端点。
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import providers
from .config import Settings
from .feature_graphs import GENERIC_PLAN_BUILDERS

GENERIC_PARTS = set(GENERIC_PLAN_BUILDERS)


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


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
    cleaned = strip_json_fence(text)
    try:
        obj = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        if start < 0:
            raise
        obj, _ = json.JSONDecoder().raw_decode(cleaned, start)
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

        if "鼠标" in text:
            updates["part_type"] = {"value": "mouse", "source": "user", "status": "confirmed"}
        elif re.search(r"(法兰|法兰盘|flange)", text):
            updates["part_type"] = {
                "value": "flange_plate",
                "source": "user",
                "status": "confirmed",
            }
        elif re.search(r"(L\s*型|角码|角铁|直角).{0,8}支架|支架.{0,8}(L\s*型|角码|角铁)", text):
            updates["part_type"] = {
                "value": "l_bracket",
                "source": "user",
                "status": "confirmed",
            }
        elif re.search(r"(收纳盒|开口盒|方盒|盒子)", text):
            updates["part_type"] = {
                "value": "open_box",
                "source": "user",
                "status": "confirmed",
            }
        elif "支架" in text or (
            "手机" in text and re.search(r"(托唇|充电|插线|角度|横竖|竖放|横放)", text)
        ):
            updates["part_type"] = {
                "value": "phone_stand",
                "source": "user",
                "status": "confirmed",
            }

        merged = _merge_slots(slots, updates)
        part = str(_slot_value(merged, "part_type", ""))
        if part == "phone_stand":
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
            elif re.search(r"(不需要|不要).{0,4}(缺口|充电)", text):
                updates["charging"] = {"value": False, "source": "user", "status": "confirmed"}

            if re.search(r"(正常大小|普通大小|常规|随便|你定|照你说的|按你说的|尺寸合适|默认)", text):
                updates.setdefault(
                    "device_size",
                    {
                        "value": [160.0, 78.0, 12.0],
                        "unit": "mm",
                        "source": "agent",
                        "status": "confirmed",
                    },
                )
                updates.setdefault(
                    "orientation",
                    {"value": "both", "source": "agent", "status": "confirmed"},
                )
                updates.setdefault(
                    "support_angle",
                    {"value": 65.0, "unit": "deg", "source": "agent", "status": "confirmed"},
                )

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
        ready = self._ready(merged)
        message = "条件已齐，开始规划模型。" if ready else "我需要再确认几个条件："
        return {"updates": updates, "questions": questions, "message": message, "ready_to_plan": ready}

    def _ready(self, slots: dict[str, Any]) -> bool:
        part = str(_slot_value(slots, "part_type", ""))
        if part == "mouse" or part in GENERIC_PARTS:
            return True
        if part != "phone_stand":
            return False
        return all(
            _slot_status(slots, name) == "confirmed"
            for name in ("device_size", "orientation", "support_angle")
        )

    def _questions(self, slots: dict[str, Any]) -> list[dict[str, Any]]:
        part = str(_slot_value(slots, "part_type", ""))
        if part == "mouse" or part in GENERIC_PARTS:
            return []
        if part != "phone_stand":
            return [
                {
                    "slot": "part_type",
                    "text": (
                        "离线 MockLLM 只内置手机支架、鼠标、L 型支架、法兰盘、开口盒；"
                        "其他零件请到右侧「⚙️ 模型」页连接真实模型。想做哪一种？"
                    ),
                    "options": ["手机支架", "鼠标", "L 型支架", "法兰盘", "开口盒"],
                }
            ]

        questions: list[dict[str, Any]] = []
        if _slot_status(slots, "device_size") != "confirmed":
            questions.append(
                {
                    "slot": "device_size",
                    "text": "承托设备大概多大？可直接说“正常大小”，我按 160×78×12 mm 处理。",
                }
            )
        if _slot_status(slots, "orientation") != "confirmed":
            questions.append(
                {
                    "slot": "orientation",
                    "text": "设备是横放、竖放，还是都可以？不指定我就按都可以。",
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
        return questions[:2]

    # -- plan --------------------------------------------------------------
    def _plan(self, context: dict[str, Any]) -> dict[str, Any]:
        slots = context.get("slots", {})
        part = str(_slot_value(slots, "part_type", "phone_stand"))
        if part in GENERIC_PARTS:
            return GENERIC_PLAN_BUILDERS[part]().model_dump(mode="json")
        if part == "mouse":
            params = {
                "length": 115.0,
                "width": 62.0,
                "height": 38.0,
                "slot_w": 10.0,
                "slot_l": 8.0,
                "slot_d": 12.0,
            }
            return {
                "part": "mouse",
                "summary": "常见尺寸的无线鼠标外壳，顶部带滚轮槽。",
                "params": params,
                "features": [
                    {"op": "mouse_body", "note": "缩放球体 + 平底，形成鼠标外壳"},
                    {"op": "cut_scroll_slot", "note": "顶部切出滚轮槽"},
                ],
                "checks": [
                    {"id": "solid_valid", "kind": "geometry", "expected": True},
                    {"id": "volume_positive", "kind": "geometry", "expected": True},
                    {"id": "bbox_x", "kind": "requirement", "expected": 115.0, "tol": 0.5, "unit": "mm"},
                    {"id": "bbox_y", "kind": "requirement", "expected": 62.0, "tol": 0.5, "unit": "mm"},
                    {"id": "bbox_z", "kind": "requirement", "expected": 38.0, "tol": 0.5, "unit": "mm"},
                ],
                "assumptions": ["按常见无线鼠标尺寸 115×62×38 mm 设计。"],
            }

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
        if plan.get("part") in GENERIC_PARTS:
            # The generic graph examples are already constrained by their
            # builders; keep the plan unchanged and let the caller report the
            # validation failure instead of inventing a bad repair.
            return plan
        if plan.get("part") == "mouse":
            for failure in report.get("failures", []):
                cid = failure.get("id")
                expected = failure.get("expected")
                if cid == "bbox_x" and expected is not None:
                    params["length"] = float(expected)
                elif cid == "bbox_y" and expected is not None:
                    params["width"] = float(expected)
                elif cid == "bbox_z" and expected is not None:
                    params["height"] = float(expected)
            plan["features"] = [{"op": "mouse_body"}]
            if float(params.get("slot_w", 0.0)) > 0:
                plan["features"].append({"op": "cut_scroll_slot"})
            return plan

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
    """Adapter for any OpenAI-compatible ``/chat/completions`` endpoint.

    Works with DeepSeek, OpenAI, Zhipu, DashScope, Moonshot, Ollama and any
    custom gateway.  Provider quirks (JSON mode, no-key local servers) are
    handled from the preset metadata.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.preset = providers.get_provider(settings.provider)
        self.base_url = settings.base_url.rstrip("/")
        self.model = settings.model
        self.json_mode = bool(self.preset.json_mode)
        self.timeout_s = max(10, int(settings.timeout_s or 60))

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        task: str,
        context: dict[str, Any] | None = None,
        temperature: float = 0.2,
        on_stream: Callable[[str, str], None] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResult:
        base_payload: dict[str, Any] = {"model": self.model, "messages": messages}
        is_reasoner = str(self.model).startswith("deepseek-reasoner")
        if not is_reasoner:
            base_payload["temperature"] = temperature

        want_tools = bool(tools) and not is_reasoner
        want_stream = on_stream is not None and task != "ping"
        headers = {"Content-Type": "application/json"}
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"

        def _parse_tool_args(raw_args: str) -> dict[str, Any]:
            raw = (raw_args or "").strip()
            if not raw:
                return {}
            try:
                return parse_json(raw)
            except Exception:
                return {}

        last_error: Exception | None = None
        for attempt in range(1, 4):
            req_payload = dict(base_payload)
            if want_tools:
                req_payload["tools"] = tools
                req_payload["tool_choice"] = "auto"
            elif not is_reasoner and self.json_mode and task in {"clarify", "plan", "repair"}:
                req_payload["response_format"] = {"type": "json_object"}
            if want_stream:
                req_payload["stream"] = True
            data = json.dumps(req_payload, ensure_ascii=False).encode("utf-8")
            started = time.perf_counter()
            try:
                request = urllib.request.Request(
                    self.base_url + "/chat/completions",
                    data=data,
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                    resp_headers = getattr(response, "headers", None)
                    ctype = (resp_headers.get("Content-Type") if resp_headers else "") or ""
                    if want_stream and "text/event-stream" in ctype.lower():
                        content_parts: list[str] = []
                        tc_acc: dict[int, dict[str, Any]] = {}
                        resp_model = self.model
                        resp_usage: dict[str, Any] = {}
                        for raw_line in response:
                            line = raw_line.decode("utf-8", errors="replace").strip()
                            if not line or line.startswith(":") or not line.startswith("data:"):
                                continue
                            chunk_str = line[5:].strip()
                            if chunk_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(chunk_str)
                            except json.JSONDecodeError:
                                continue
                            if chunk.get("model"):
                                resp_model = str(chunk["model"])
                            if isinstance(chunk.get("usage"), dict):
                                resp_usage = chunk["usage"]
                            delta = ((chunk.get("choices") or [{}])[0].get("delta") or {})
                            r_piece = delta.get("reasoning_content")
                            if r_piece:
                                on_stream("thinking", str(r_piece))
                            c_piece = delta.get("content")
                            if c_piece:
                                s_piece = str(c_piece)
                                content_parts.append(s_piece)
                                on_stream("content", s_piece)
                            for tc in delta.get("tool_calls") or []:
                                if not isinstance(tc, dict):
                                    continue
                                idx = int(tc.get("index", 0))
                                slot = tc_acc.setdefault(
                                    idx, {"id": "", "name": "", "arguments_parts": []}
                                )
                                if tc.get("id"):
                                    slot["id"] = str(tc["id"])
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    slot["name"] = str(fn["name"])
                                arg_piece = fn.get("arguments")
                                if arg_piece:
                                    s_arg = str(arg_piece)
                                    slot["arguments_parts"].append(s_arg)
                                    on_stream("content", s_arg)
                        text = "".join(content_parts)
                        parsed_tcs = [
                            {
                                "id": slot["id"],
                                "name": slot["name"],
                                "arguments": _parse_tool_args("".join(slot["arguments_parts"])),
                            }
                            for _, slot in sorted(tc_acc.items())
                            if slot["name"]
                        ]
                        if not text and not parsed_tcs:
                            raise LLMError("模型流式返回了空内容。")
                        return LLMResult(
                            text=text,
                            model=resp_model,
                            usage=resp_usage,
                            latency_ms=int((time.perf_counter() - started) * 1000),
                            tool_calls=parsed_tcs,
                        )

                    body = json.loads(response.read().decode("utf-8"))
                message = (body.get("choices") or [{}])[0].get("message") or {}
                text = message.get("content") or ""
                parsed_tcs = []
                for tc in message.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("function") or {}
                    name = str(fn.get("name") or "")
                    if name:
                        parsed_tcs.append(
                            {
                                "id": str(tc.get("id") or ""),
                                "name": name,
                                "arguments": _parse_tool_args(str(fn.get("arguments") or "")),
                            }
                        )
                if not text and not parsed_tcs:
                    raise LLMError(f"模型返回了空内容：{json.dumps(body, ensure_ascii=False)[:400]}")
                return LLMResult(
                    text=text,
                    model=body.get("model", self.model),
                    usage=body.get("usage", {}),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    tool_calls=parsed_tcs,
                )
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:800]
                last_error = LLMError(f"HTTP {exc.code}: {detail}")
                if exc.code == 400 and want_tools:
                    want_tools = False
                    continue
                if exc.code == 400 and want_stream:
                    want_stream = False
                    continue
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except Exception as exc:  # network errors
                last_error = exc
            time.sleep(1.2 * attempt)
        raise LLMError(f"{self.preset.label} 请求失败：{last_error}")


class CodexCLIClient(LLMClient):
    """Run Harness prompts through Codex CLI with the selected credential."""

    def __init__(self, settings: Settings):
        self.model = settings.model
        self.timeout_s = max(10, settings.codex_timeout_s)
        self.executable = settings.codex_bin
        self.use_api_key = settings.preset.needs_key
        self.api_key = settings.api_key

    def _binary(self) -> str:
        candidates = (self.executable,) if self.executable else (
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex", "codex",
        )
        for candidate in candidates:
            found = shutil.which(str(Path(candidate).expanduser()))
            if found:
                return found
        raise LLMError("找不到 Codex CLI。可通过 CADAGENT_CODEX_BIN 指定可执行文件。")

    def _api_error(self, *output: str | bytes | None) -> LLMError | None:
        if not self.use_api_key:
            return None
        error = " ".join(
            chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else chunk or ""
            for chunk in output
        ).lower()
        if any(item in error for item in ("401 unauthorized", "http_status_code=401", "invalid_api_key", "incorrect api key")):
            return LLMError("OpenAI API Key 未通过认证，请检查密钥和所属项目。")
        if any(item in error for item in ("insufficient_quota", "exceeded your current quota")):
            return LLMError("OpenAI API 项目额度不足，请检查 API 账单和项目限额。")
        return None

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        task: str,
        context: dict[str, Any] | None = None,
        temperature: float = 0.2,
    ) -> LLMResult:
        if self.use_api_key and not self.api_key:
            raise LLMError(providers.CODEX_KEY_REQUIRED)
        cmd = self._binary()
        # The child process receives only the selected credential.
        env = {name: value for name, value in os.environ.items() if not name.endswith(("_API_KEY", "_API_KEY_FILE"))}
        prompt = (
            "You are the text model for a CAD Agent. Answer the supplied conversation "
            "according to its system message, or its user message if no system message is present. "
            "Any CAD tool actions requested by the system prompt are JSON requests for the outer "
            "harness; do not run tools yourself. Return only the requested JSON object.\n\n"
            + json.dumps(messages, ensure_ascii=False)
        )
        started = time.perf_counter()
        timeout = min(self.timeout_s, 45) if self.use_api_key and task == "ping" else self.timeout_s
        try:
            with tempfile.TemporaryDirectory(prefix="cadagent-codex-") as directory:
                if self.use_api_key:
                    # Start without the user's saved ChatGPT session or a custom API endpoint.
                    env["CODEX_HOME"] = directory
                    env["CODEX_API_KEY"] = self.api_key
                    env.pop("OPENAI_BASE_URL", None)
                else:
                    login = subprocess.run(
                        [cmd, "login", "status"], cwd=directory, env=env, capture_output=True,
                        text=True, encoding="utf-8", errors="replace", timeout=10, check=False,
                    )
                    if login.returncode or "Logged in using ChatGPT" not in login.stdout + login.stderr:
                        raise LLMError("Codex CLI 需要用 ChatGPT 登录，请先在本机完成 codex login。")

                output = Path(directory) / "reply.json"
                run = subprocess.run(
                    [
                        cmd, "-a", "never", "exec", "--sandbox", "read-only",
                        "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                        "--disable", "shell_tool", "-c", 'web_search="disabled"',
                        "--model", self.model, "-c", 'model_reasoning_effort="low"',
                        "--json", "--output-last-message", str(output), "-",
                    ],
                    cwd=directory, env=env, input=prompt, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout, check=False,
                )
                if run.returncode:
                    error = (run.stdout + run.stderr).lower()
                    api_error = self._api_error(error)
                    if api_error:
                        raise api_error
                    if "usage limit" in error or "rate limit" in error:
                        raise LLMError("Codex 达到用量或请求频率限制。")
                    if any(item in error for item in ("not supported", "model_not_found", "do not have access to it")):
                        source = "API 项目" if self.use_api_key else "ChatGPT 账号"
                        raise LLMError(f"当前 {source} 无法使用模型 {self.model}，请选择其他模型。")
                    raise LLMError(f"Codex 请求失败（退出码 {run.returncode}）。")
                text = output.read_text(encoding="utf-8").strip() if output.is_file() else ""
        except subprocess.TimeoutExpired as exc:
            api_error = self._api_error(exc.stdout, exc.stderr)
            if api_error:
                raise api_error from exc
            raise LLMError("等待 Codex 响应超时。") from exc
        except OSError as exc:
            raise LLMError("无法启动 Codex CLI 或读取它的回复。") from exc
        if not text:
            raise LLMError("Codex 没有返回建模内容。")
        usage = {}
        for line in run.stdout.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
        return LLMResult(
            text=text, model=self.model, usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def build_llm(settings: Settings) -> LLMClient:
    preset = providers.get_provider(settings.provider)
    if preset.key == "mock":
        return MockLLM()
    if preset.codex_cli:
        return CodexCLIClient(settings)

    mock = MockLLM()
    if preset.needs_key and not settings.api_key:
        target = f".env 的 {preset.api_key_env}" if preset.api_key_env else "环境变量"
        mock.fallback_reason = (
            f"未配置 {preset.label} 的 API Key（可在 {target} 或网页“模型设置”中填写），"
            "已回退到 MockLLM。"
        )
        return mock
    if not settings.base_url:
        mock.fallback_reason = f"未配置 {preset.label} 的 base_url，已回退到 MockLLM。"
        return mock
    return OpenAICompatClient(settings)


_VISION_MODEL_RE = re.compile(
    r"(gpt-4o|gpt-4\.1|gpt-5|claude-3|claude-sonnet|claude-opus|gemini|qwen.*vl|glm-4v|glm-4\.5v)",
    re.I,
)


def is_vision_configured(settings: Settings) -> bool:
    """True when an explicit VLM or multimodal primary model is configured."""
    if settings.using_mock and not settings.vision_model:
        return False
    if settings.vision_model:
        v_prov = settings.vision_provider or settings.provider
        v_preset = providers.get_provider(v_prov)
        saved_v_key = settings.provider_configs.get(v_preset.key, {}).get("api_key", "")
        return bool(
            settings.vision_api_key
            or saved_v_key
            or v_preset.configured_key(settings.api_keys)
            or (settings.api_key and not settings.preset.codex_cli)
            or settings.vision_base_url
        )
    if settings.preset.codex_cli:
        return False
    return bool(_VISION_MODEL_RE.search(settings.model or ""))


def _resolve_vision_endpoint(
    settings: Settings,
) -> tuple[str, str, str, providers.ProviderPreset] | None:
    """Resolve ``(base_url, api_key, model_id, preset)`` for multimodal VLM calls."""
    if not is_vision_configured(settings):
        return None
    v_provider = settings.vision_provider or settings.provider
    preset = providers.get_provider(v_provider)
    saved_entry = settings.provider_configs.get(preset.key, {})
    v_model = settings.vision_model or settings.model
    v_base = (settings.vision_base_url or saved_entry.get("base_url") or preset.base_url or settings.base_url).rstrip("/")
    v_key = settings.vision_api_key or saved_entry.get("api_key", "")
    if not v_key and not preset.codex_cli:
        v_key = preset.configured_key(settings.api_keys)
    if not v_key and not settings.preset.codex_cli:
        v_key = settings.api_key
    if not v_base or (preset.needs_key and not v_key):
        return None
    return v_base, v_key, v_model, preset


def _image_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    return "image/png"


def extract_features_from_images(
    settings: Settings,
    image_paths: list[Path],
    user_text: str = "",
) -> dict[str, Any]:
    """Extract geometric structure, holes, proportions, and colors from user reference images."""
    paths = [Path(p) for p in image_paths if Path(p).is_file()]
    resolved = _resolve_vision_endpoint(settings) if paths else None
    if not paths or resolved is None:
        return {
            "enabled": False,
            "shape_family": "",
            "visual_features": [],
            "proportions": {},
            "color_palette": [],
            "modeling_brief": "",
            "usage": {},
            "latency_ms": 0,
        }
    v_base, v_key, v_model, preset = resolved
    prompt = (
        "你是工业设计 & CAD 特征识图工程师。用户上传了一组参考图片与简要文字需求。\n"
        f"文字需求：{user_text or '无额外文字说明，请完全依据图片推断零件/装配结构'}\n"
        "请仔细观察图片中**文字没有明说**的关键三维几何细节，仅输出严格 JSON：\n"
        "{\n"
        '  "shape_family": "英文类别，如 flange_plate / bracket / cup / gear_pair / enclosure",\n'
        '  "visual_features": ["从图片看出的特征1（如：方形底座四角共4个沉头通孔）", "特征2（如：顶部带1条贯通U形槽与两侧加强筋）", ...],\n'
        '  "proportions": {"approx_aspect_ratio": "长:宽:高比例", "hole_count": 数值或0, "estimated_dims_mm": "参考合理工业尺寸(如未标注则按图片比例估算)"},\n'
        '  "color_palette": ["主要部件颜色描述"],\n'
        '  "modeling_brief": "给 SimpleCADAPI 建模智能体的清晰中文建模指示（明确底面/孔位分布/凹凸台阶/开口方向/特征参数名）"\n'
        "}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for p in paths[:4]:
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        content.append({"type": "image_url", "image_url": {"url": f"data:{_image_mime(p)};base64,{b64}"}})

    payload: dict[str, Any] = {
        "model": v_model,
        "temperature": 0.1,
        "messages": [{"role": "user", "content": content}],
    }
    if preset.json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if v_key:
        headers["Authorization"] = f"Bearer {v_key}"

    started = time.perf_counter()
    req = urllib.request.Request(
        v_base + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=max(20, int(settings.timeout_s or 60))) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    raw = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "{}"
    parsed = parse_json(raw)
    return {
        "enabled": True,
        "shape_family": str(parsed.get("shape_family") or ""),
        "visual_features": [str(x) for x in (parsed.get("visual_features") or [])],
        "proportions": parsed.get("proportions") if isinstance(parsed.get("proportions"), dict) else {},
        "color_palette": [str(x) for x in (parsed.get("color_palette") or [])],
        "modeling_brief": str(parsed.get("modeling_brief") or ""),
        "model": body.get("model", v_model),
        "usage": body.get("usage") or {},
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


def review_render_with_vlm(
    settings: Settings,
    image_path: str | Path,
    request_text: str,
    part_summary: str = "",
) -> dict[str, Any]:
    """Optional Role 3/4 multimodal VLM visual inspection of rendered 4-view/viewport PNG."""
    path = Path(image_path)
    resolved = _resolve_vision_endpoint(settings) if path.is_file() else None
    if not path.is_file() or resolved is None:
        return {"enabled": False, "ok": True, "summary": "视觉审图未启用或缺少 Key/URL", "issues": [], "fix_hint": ""}

    v_base, v_key, v_model, preset = resolved

    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    prompt = (
        "你是严格的工业设计 & CAD 装配质量评审专家（Role 3/4 Visual Reviewer）。请仔细审视这张四视图/透视图：\n"
        f"用户需求：{request_text}\n"
        f"模型简介：{part_summary}\n"
        "请逐项严格核对（只要存在任何明显缺陷就必须判 ok=false，不要敷衍放行）：\n"
        "1) 外观轮廓与曲面光顺度：是否符合工业产品比例与造型（例如曲面鼠标不应退化成棱角方盒、滚轮不应过大突出、连杆/支架不应过粗过薄）；\n"
        "2) 零件贴合与定位：是否有部件悬浮脱节、侧键/按键/滚轮/盖子与主体明显错位或探出轮廓外；\n"
        "3) 实体穿模与干涉：不同颜色零件之间是否存在明显的非配合穿插或遮挡。\n"
        '仅输出 JSON：{"ok": true或false, "summary": "一句客观中文评价", "issues": ["具体问题1", "..."], "fix_hint": "精确到零件/坐标/尺寸的修改建议（通过则为空字符串）"}'
    )
    payload: dict[str, Any] = {
        "model": v_model,
        "temperature": 0.1,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
    }
    if preset.json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if v_key:
        headers["Authorization"] = f"Bearer {v_key}"

    started = time.perf_counter()
    req = urllib.request.Request(
        v_base + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=max(15, int(settings.timeout_s or 60))) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    raw = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "{}"
    parsed = parse_json(raw)
    return {
        "enabled": True,
        "ok": bool(parsed.get("ok", True)),
        "summary": str(parsed.get("summary") or ""),
        "issues": [str(x) for x in (parsed.get("issues") or [])],
        "fix_hint": str(parsed.get("fix_hint") or ""),
        "model": body.get("model", v_model),
        "usage": body.get("usage") or {},
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
