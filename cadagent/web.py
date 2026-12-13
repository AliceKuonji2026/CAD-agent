"""Gradio web frontend: chat + parameter editing + live STL preview.

The UI only talks to ``AgentSession.handle()`` / ``apply_params()``; all CAD,
validation and sandbox logic stays in the package.  This keeps the frontend
replaceable (Streamlit/React later) without touching the agent core.
"""

from __future__ import annotations

import uuid
from typing import Any

try:
    import gradio as gr
except ImportError as exc:  # pragma: no cover - only hit without the ui extra
    raise SystemExit('缺少 UI 依赖，请先运行：pip install -e ".[ui]"') from exc

from .config import load_settings
from .llm import build_llm
from .orchestrator import AgentSession
from .schemas import AgentResponse

SETTINGS = load_settings()
LLM = build_llm(SETTINGS)
SESSIONS: dict[str, AgentSession] = {}


def _new_session() -> AgentSession:
    return AgentSession(settings=SETTINGS, llm=LLM)


def _session_for(session_id: str | None) -> tuple[AgentSession, str]:
    if session_id and session_id in SESSIONS:
        return SESSIONS[session_id], session_id
    session_id = uuid.uuid4().hex
    SESSIONS[session_id] = _new_session()
    return SESSIONS[session_id], session_id


def _assistant_text(response: AgentResponse) -> str:
    parts = [response.message]
    if response.questions:
        parts.append("\n".join(f"- {question.text}" for question in response.questions))
    if response.validation and not response.validation.passed:
        parts.append(
            "校验失败：\n"
            + "\n".join(f"- {failure.message}" for failure in response.validation.failures[:3])
        )
    return "\n\n".join(part for part in parts if part)


def _status_markdown(response: AgentResponse, session: AgentSession) -> str:
    provider = "MockLLM（离线）" if SETTINGS.using_mock else f"{SETTINGS.provider} / {SETTINGS.model}"
    lines = [
        f"**LLM**：{provider}",
        f"**状态**：`{response.status.value}`",
    ]
    if response.plan:
        lines.append(f"**零件**：`{response.plan.part}`")
    lines.extend(
        [
            f"**版本**：v{response.version} · 修复 {response.repair_count} 次",
            f"**运行目录**：`{session.session_dir}`",
        ]
    )
    if response.validation:
        mark = "✅ 通过" if response.validation.passed else "❌ 未通过"
        lines.append(f"**校验**：{mark} · {len(response.validation.checks)} 项 · {response.validation.runtime_ms} ms")
    return "\n\n".join(lines)


def _patch(response: AgentResponse, session: AgentSession, history: list[dict[str, Any]]):
    params = response.plan.params if response.plan else {}
    artifacts = response.artifacts
    model_value = gr.update(value=artifacts.stl) if artifacts.stl else gr.update()
    before_value = (
        gr.update(value=artifacts.viewport_before) if artifacts.viewport_before else gr.update()
    )
    after_value = (
        gr.update(value=artifacts.viewport_after) if artifacts.viewport_after else gr.update()
    )
    validation_value = (
        gr.update(value=response.validation.model_dump())
        if response.validation
        else gr.update()
    )
    plan_value = gr.update(value=response.plan.model_dump()) if response.plan else gr.update()
    part = response.plan.part if response.plan else ""
    if part == "phone_stand":
        stand_updates = (
            gr.update(value=params.get("angle", 65), interactive=True),
            gr.update(value=params.get("base_w", 120), interactive=True),
            gr.update(value=params.get("support_h", 72), interactive=True),
            gr.update(value=params.get("lip_h", 14), interactive=True),
            gr.update(value=params.get("notch_w", 0), interactive=True),
        )
        mouse_updates = tuple(gr.update(interactive=False) for _ in range(4))
    elif part == "mouse":
        stand_updates = tuple(gr.update(interactive=False) for _ in range(5))
        mouse_updates = (
            gr.update(value=params.get("length", 115), interactive=True),
            gr.update(value=params.get("width", 62), interactive=True),
            gr.update(value=params.get("height", 38), interactive=True),
            gr.update(value=params.get("slot_w", 10), interactive=True),
        )
    else:
        stand_updates = tuple(gr.update(interactive=False) for _ in range(5))
        mouse_updates = tuple(gr.update(interactive=False) for _ in range(4))
    return (
        "",
        history,
        session,
        model_value,
        before_value,
        after_value,
        validation_value,
        plan_value,
        *stand_updates,
        *mouse_updates,
        _status_markdown(response, session),
        gr.update(value=artifacts.step) if artifacts.step else gr.update(),
        gr.update(value=artifacts.stl) if artifacts.stl else gr.update(),
        str(session.session_dir),
    )


def _append_history(history: list[dict[str, Any]] | None, user: str, assistant: str):
    messages = list(history or [])
    messages.append({"role": "user", "content": user})
    messages.append({"role": "assistant", "content": assistant})
    return messages


def chat_fn(message: str, history: list[dict[str, Any]] | None, session_id: str | None):
    if not message or not message.strip():
        raise gr.Error("请输入建模需求。")
    session, session_id = _session_for(session_id)
    response = session.handle(message)
    history = _append_history(history, message, _assistant_text(response))
    outputs = _patch(response, session, history)
    return (outputs[0], outputs[1], session_id, *outputs[3:])


def apply_fn(
    angle: float,
    base_w: float,
    support_h: float,
    lip_h: float,
    notch_w: float,
    history: list[dict[str, Any]] | None,
    session_id: str | None,
):
    session, session_id = _session_for(session_id)
    patch = {
        "angle": float(angle),
        "base_w": float(base_w),
        "support_h": float(support_h),
        "lip_h": float(lip_h),
        "notch_w": float(notch_w),
    }
    response = session.apply_params(patch, note="Gradio 参数面板")
    user_text = "参数修改：" + ", ".join(f"{key}={value:g}" for key, value in patch.items())
    history = _append_history(history, user_text, _assistant_text(response))
    outputs = _patch(response, session, history)
    return (outputs[0], outputs[1], session_id, *outputs[3:])


def apply_mouse_fn(
    length: float,
    width: float,
    height: float,
    slot_w: float,
    history: list[dict[str, Any]] | None,
    session_id: str | None,
):
    session, session_id = _session_for(session_id)
    patch = {
        "length": float(length),
        "width": float(width),
        "height": float(height),
        "slot_w": float(slot_w),
    }
    response = session.apply_params(patch, note="Gradio 鼠标参数面板")
    user_text = "鼠标参数修改：" + ", ".join(f"{key}={value:g}" for key, value in patch.items())
    history = _append_history(history, user_text, _assistant_text(response))
    outputs = _patch(response, session, history)
    return (outputs[0], outputs[1], session_id, *outputs[3:])


def reset_fn(session_id: str | None):
    if session_id:
        SESSIONS.pop(session_id, None)
    return (
        "",
        [],
        None,
        gr.update(value=None),
        gr.update(value=None),
        gr.update(value=None),
        None,
        None,
        gr.update(value=65, interactive=False),
        gr.update(value=120, interactive=False),
        gr.update(value=72, interactive=False),
        gr.update(value=14, interactive=False),
        gr.update(value=0, interactive=False),
        gr.update(value=115, interactive=False),
        gr.update(value=62, interactive=False),
        gr.update(value=38, interactive=False),
        gr.update(value=10, interactive=False),
        "已重置。下一条消息会创建新会话。",
        None,
        None,
        "",
    )


def example_fn() -> str:
    return (
        "手机带壳约 160×78×12 mm，横竖都能放，角度 65 度，"
        "竖放要能插充电线，底部托唇留个缺口"
    )


def build_demo() -> gr.Blocks:
    provider = "MockLLM（离线规则）" if SETTINGS.using_mock else f"{SETTINGS.provider} / {SETTINGS.model}"
    with gr.Blocks(title="CAD Agent") as demo:
        gr.Markdown(
            "# CAD Agent\n"
            f"当前 LLM：**{provider}** · 输入需求开始对话；模型生成后可用右侧参数面板做确定性修改。"
        )
        with gr.Row():
            with gr.Column(scale=5):
                chatbot = gr.Chatbot(label="对话", height=500)
                with gr.Row():
                    msg = gr.Textbox(
                        label="需求",
                        placeholder="例如：做一个鼠标模型，正常大小；或做一个看视频的小支架",
                        scale=5,
                    )
                    send = gr.Button("发送", variant="primary", scale=1)
                with gr.Row():
                    example = gr.Button("手机支架示例")
                    example_mouse = gr.Button("鼠标示例")
                    reset = gr.Button("新会话")
                status = gr.Markdown("就绪。")
            with gr.Column(scale=6):
                with gr.Tabs():
                    with gr.Tab("3D 预览"):
                        model3d = gr.Model3D(label="STL 实时预览", height=430)
                        with gr.Row():
                            before_image = gr.Image(label="修改前", type="filepath", height=240)
                            after_image = gr.Image(label="修改后", type="filepath", height=240)
                    with gr.Tab("支架参数"):
                        angle = gr.Slider(30, 85, value=65, step=1, label="支撑角度 (°)")
                        base_w = gr.Slider(60, 220, value=120, step=1, label="底座宽 (mm)")
                        support_h = gr.Slider(30, 120, value=72, step=1, label="支撑高 (mm)")
                        lip_h = gr.Slider(5, 30, value=14, step=1, label="托唇高 (mm)")
                        notch_w = gr.Slider(0, 60, value=0, step=1, label="缺口宽 (mm)")
                        apply_btn = gr.Button("应用支架参数", variant="secondary")
                        gr.Markdown("参数修改是确定性的：只改数值，不经过 LLM，保留其他参数。")
                    with gr.Tab("鼠标参数"):
                        mouse_length = gr.Slider(60, 200, value=115, step=1, label="长度 (mm)")
                        mouse_width = gr.Slider(30, 120, value=62, step=1, label="宽度 (mm)")
                        mouse_height = gr.Slider(15, 80, value=38, step=1, label="高度 (mm)")
                        mouse_slot_w = gr.Slider(0, 30, value=10, step=1, label="滚轮槽宽 (mm)")
                        apply_mouse_btn = gr.Button("应用鼠标参数", variant="secondary")
                        gr.Markdown("鼠标参数同样是确定性重跑；滚轮槽宽设为 0 可去掉滚轮槽。")
                    with gr.Tab("校验 / 计划"):
                        validation = gr.JSON(label="ValidationReport", open=False)
                        plan = gr.JSON(label="ModelPlan", open=False)
                    with gr.Tab("下载"):
                        step_file = gr.File(label="STEP")
                        stl_file = gr.File(label="STL")
                        log_dir = gr.Textbox(label="运行目录", interactive=False)

        session_state = gr.State(None)
        outputs = [
            msg,
            chatbot,
            session_state,
            model3d,
            before_image,
            after_image,
            validation,
            plan,
            angle,
            base_w,
            support_h,
            lip_h,
            notch_w,
            mouse_length,
            mouse_width,
            mouse_height,
            mouse_slot_w,
            status,
            step_file,
            stl_file,
            log_dir,
        ]
        send.click(chat_fn, inputs=[msg, chatbot, session_state], outputs=outputs)
        msg.submit(chat_fn, inputs=[msg, chatbot, session_state], outputs=outputs)
        apply_btn.click(
            apply_fn,
            inputs=[angle, base_w, support_h, lip_h, notch_w, chatbot, session_state],
            outputs=outputs,
        )
        apply_mouse_btn.click(
            apply_mouse_fn,
            inputs=[mouse_length, mouse_width, mouse_height, mouse_slot_w, chatbot, session_state],
            outputs=outputs,
        )
        reset.click(reset_fn, inputs=[session_state], outputs=outputs)
        example.click(lambda: "做一个放在桌上看视频的小支架，正常大小", outputs=msg)
        example_mouse.click(lambda: "做一个鼠标模型，正常大小", outputs=msg)
    return demo


def main() -> None:
    SETTINGS.runs_dir.mkdir(parents=True, exist_ok=True)
    build_demo().launch(
        server_name="127.0.0.1",
        server_port=7860,
        show_error=True,
        allowed_paths=[str(SETTINGS.runs_dir)],
    )


if __name__ == "__main__":
    main()
