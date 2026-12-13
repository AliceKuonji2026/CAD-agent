"""Gradio web frontend: clean CAD workstation with dynamic parameter tuning.

Talks exclusively to ``AgentSession.handle()`` / ``apply_params()`` / ``set_llm()``;
all CAD, validation and sandbox logic stays in the core package.
"""

from __future__ import annotations

import html
import uuid
from pathlib import Path
from typing import Any

try:
    import gradio as gr
except ImportError as exc:  # pragma: no cover - only hit without the ui extra
    raise SystemExit('缺少 UI 依赖，请先运行：pip install -e ".[ui]"') from exc

from . import providers
from .config import Settings, load_settings
from .llm import build_llm
from .orchestrator import ALLOWED_PATCHES_BY_PART, MOUSE_RANGES, PARAM_RANGES, AgentSession
from .schemas import AgentResponse

SETTINGS = load_settings()
ACTIVE_SETTINGS: Settings = SETTINGS
LLM = build_llm(SETTINGS)
SESSIONS: dict[str, AgentSession] = {}

MAX_PARAM_SLIDERS = 12

THEME = gr.themes.Soft(
    primary_hue="blue",
    secondary_hue="slate",
    neutral_hue="slate",
    radius_size="md",
    font=["Inter", "ui-sans-serif", "system-ui", "Segoe UI", "PingFang SC", "sans-serif"],
)

CSS = """
.gradio-container {
  background: #f1f5f9 !important;
  max-width: 1520px !important;
  margin: 0 auto !important;
  padding-top: 12px !important;
}
.cg-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 18px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, .04);
  margin-bottom: 10px;
}
.cg-brand {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.cg-brand h1 {
  margin: 0;
  font-size: 19px;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.01em;
}
.cg-brand span {
  font-size: 12.5px;
  color: #64748b;
}
.cg-topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.cg-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #334155;
  white-space: nowrap;
}
.cg-pill.live {
  background: #ecfdf5;
  border-color: #a7f3d0;
  color: #065f46;
}
.cg-pill.mock {
  background: #fffbeb;
  border-color: #fde68a;
  color: #92400e;
}
.cg-panel {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  padding: 12px 14px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, .04);
}
.cg-chat {
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  --background-fill-primary: #ffffff;
  --background-fill-secondary: #f8fafc;
  --block-background-fill: #ffffff;
  --body-text-color: #0f172a;
  --body-text-color-subdued: #64748b;
  --border-color-primary: #e2e8f0;
  --color-accent: #2563eb;
  --color-accent-soft: #eff6ff;
}
.cg-chat .bubble-wrap,
.cg-chat .panel-wrap { background: #ffffff !important; }
.cg-status {
  font-size: 12.5px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 8px 12px;
  font-variant-numeric: tabular-nums;
}
.cg-model-hint {
  font-size: 13px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 10px 13px;
}
.cg-table table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
}
.cg-table th, .cg-table td {
  padding: 6px 8px;
  border-bottom: 1px solid #e2e8f0;
  text-align: left;
}
.cg-table th {
  color: #64748b;
  font-weight: 600;
  background: #f8fafc;
}
.cg-primary button { font-weight: 600; }
"""

# Keep Gradio in light mode so the 3D canvas and chat bubbles never render dark.
FORCE_LIGHT_JS = """
() => {
  const setLight = () => {
    document.documentElement.classList.remove('dark');
    if (document.body) document.body.classList.remove('dark');
    document.documentElement.style.colorScheme = 'light';
  };
  setLight();
  const url = new URL(window.location.href);
  if (url.searchParams.get('__theme') !== 'light') {
    url.searchParams.set('__theme', 'light');
    window.location.replace(url.toString());
    return;
  }
  new MutationObserver(setLight).observe(document.documentElement, {
    attributes: true, attributeFilter: ['class'],
  });
}
"""


def _new_session() -> AgentSession:
    return AgentSession(settings=ACTIVE_SETTINGS, llm=build_llm(ACTIVE_SETTINGS))


def _session_for(session_id: str | None) -> tuple[AgentSession, str]:
    if session_id and session_id in SESSIONS:
        return SESSIONS[session_id], session_id
    session_id = uuid.uuid4().hex
    SESSIONS[session_id] = _new_session()
    return SESSIONS[session_id], session_id


def _llm_label(settings: Settings) -> str:
    if settings.using_mock:
        return "Mock（离线规则）"
    return f"{settings.preset.label} · {settings.model}"


def _fallback_reason(llm: Any) -> str:
    return str(getattr(llm, "fallback_reason", "") or "")


def _topbar_html(settings: Settings) -> str:
    tone = "mock" if settings.using_mock else "live"
    mode = "离线" if settings.using_mock else ("JSON" if settings.preset.json_mode else "Compat")
    return f"""
<div class="cg-topbar">
  <div class="cg-brand">
    <h1>CAD Agent</h1>
    <span>自然语言参数化建模工作台</span>
  </div>
  <div class="cg-topbar-right">
    <span class="cg-pill {tone}">● {html.escape(_llm_label(settings))}</span>
    <span class="cg-pill">{html.escape(mode)}</span>
  </div>
</div>
"""


def _model_hint(settings: Settings, llm: Any | None = None) -> str:
    if settings.using_mock:
        reason = _fallback_reason(llm) if llm is not None else ""
        return "⚠️ " + (reason or "当前使用 MockLLM（离线规则），无需 API Key。")
    note = settings.preset.note
    return (
        f"✅ 已配置 **{settings.preset.label}** · `{html.escape(settings.model)}`"
        f" — {html.escape(settings.base_url)}"
        + (f"\n\n{note}" if note else "")
    )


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
    parts = [f"**模式**：`{_llm_label(session.settings)}`"]
    if response.plan:
        parts.append(f"**零件**：`{response.plan.part}`")
    parts.append(f"**版本**：v{response.version}（修复 {response.repair_count} 次）")
    if response.validation:
        mark = "✅ 通过" if response.validation.passed else "❌ 未通过"
        parts.append(
            f"**校验**：{mark}（{len(response.validation.checks)} 项 · {response.validation.runtime_ms} ms）"
        )
    reason = _fallback_reason(session.llm)
    line = " ｜ ".join(parts)
    if session.settings.using_mock and reason:
        line += f"\n\n> ⚠️ {reason}"
    return line


def _validation_summary_md(response: AgentResponse, session: AgentSession) -> str:
    if not response.validation:
        return "尚未运行建模校验。"
    report = response.validation
    badge = "✅ 全部通过" if report.passed else "❌ 存在未通过项"
    lines = [
        f"### {badge}（v{response.version} · {report.runtime_ms} ms）",
        "",
        "| 检查项 | 类型 | 期望值 | 实测值 | 容差 | 结果 |",
        "|---|---|---|---|---|---|",
    ]
    for c in report.checks:
        exp = f"{c.expected:.3g}" if isinstance(c.expected, float) else str(c.expected)
        act = f"{c.actual:.3f}" if isinstance(c.actual, float) else str(c.actual)
        tol = f"±{c.tol:g}{c.unit or ''}" if c.tol is not None else "—"
        ok = "✅" if c.ok else "❌"
        lines.append(f"| `{c.id}` | {c.kind} | {exp} | {act} | {tol} | {ok} |")
    if response.plan and response.plan.assumptions:
        lines.append("\n**假设与说明**\n" + "\n".join(f"- {a}" for a in response.plan.assumptions))
    if session.last_error_log:
        lines.append("\n**最近执行日志（stderr）**\n```text\n" + session.last_error_log[-1200:] + "\n```")
    return "\n".join(lines)


def _param_range(part: str, key: str, value: float) -> tuple[float, float, float]:
    known = (
        ALLOWED_PATCHES_BY_PART.get(part, {}).get(key)
        or (PARAM_RANGES.get(key) if part == "phone_stand" else None)
        or (MOUSE_RANGES.get(key) if part == "mouse" else None)
    )
    if known:
        lo, hi = known
        step = 0.5 if (hi - lo) <= 30 else 1.0
        return lo, hi, step
    if value <= 0:
        return min(value * 2.0, -10.0), max(abs(value) * 2.0, 20.0), 0.5
    lo = 0.0 if key in {"notch_w", "slot_w", "fillet_r", "chamfer_d"} else round(max(0.5, value * 0.2), 1)
    hi = round(max(value * 2.5, value + 20.0), 1)
    step = 0.5 if hi <= 30 else 1.0
    return lo, hi, step


def _param_slider_updates(response: AgentResponse) -> tuple[list[str], list[Any], Any, Any]:
    if not response.plan or not response.plan.params:
        updates = [gr.update(visible=False) for _ in range(MAX_PARAM_SLIDERS)]
        return (
            [],
            updates,
            gr.update(value="生成模型后，这里会自动显示该零件的全部可调参数。", visible=True),
            gr.update(interactive=False, visible=False),
        )
    part = response.plan.part
    items = [
        (k, float(v))
        for k, v in response.plan.params.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ][:MAX_PARAM_SLIDERS]
    keys = [k for k, _ in items]
    updates: list[Any] = []
    for idx in range(MAX_PARAM_SLIDERS):
        if idx < len(items):
            key, val = items[idx]
            lo, hi, step = _param_range(part, key, val)
            lo = min(lo, val)
            hi = max(hi, val)
            updates.append(
                gr.update(
                    label=key,
                    minimum=lo,
                    maximum=hi,
                    step=step,
                    value=val,
                    visible=True,
                    interactive=True,
                )
            )
        else:
            updates.append(gr.update(visible=False))
    hint = f"当前零件 `{part}` 共 {len(keys)} 个可调参数；修改后点击下方按钮，将跳过 LLM 直接重编译并校验。"
    return (
        keys,
        updates,
        gr.update(value=hint, visible=True),
        gr.update(interactive=True, visible=True),
    )


def _read_model_py(path: str | None) -> str:
    if not path:
        return ""
    p = Path(path)
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def _patch(response: AgentResponse, session: AgentSession, history: list[dict[str, Any]]):
    artifacts = response.artifacts
    model_value = gr.update(value=artifacts.stl) if artifacts.stl else gr.update()
    has_after = bool(artifacts.viewport_after)
    has_before = bool(artifacts.viewport_before)
    compare_row = gr.update(visible=has_after or has_before)
    before_value = gr.update(value=artifacts.viewport_before, visible=has_before)
    after_value = gr.update(value=artifacts.viewport_after, visible=has_after)

    validation_value = response.validation.model_dump() if response.validation else None
    plan_value = response.plan.model_dump() if response.plan else None
    keys, slider_updates, param_hint_upd, apply_btn_upd = _param_slider_updates(response)

    return (
        "",
        history,
        session,
        keys,
        model_value,
        compare_row,
        before_value,
        after_value,
        _validation_summary_md(response, session),
        _read_model_py(artifacts.model_py),
        validation_value,
        plan_value,
        param_hint_upd,
        *slider_updates,
        apply_btn_upd,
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


def apply_dynamic_params_fn(
    param_keys: list[str] | None,
    *rest,
):
    *slider_vals, history, session_id = rest
    session, session_id = _session_for(session_id)
    keys = list(param_keys or [])
    if not keys:
        raise gr.Error("当前没有可修改的模型参数。")
    patch = {
        key: float(slider_vals[idx])
        for idx, key in enumerate(keys)
        if idx < len(slider_vals) and slider_vals[idx] is not None
    }
    response = session.apply_params(patch, note="Gradio 参数微调")
    user_text = "参数微调：" + ", ".join(f"{k}={v:g}" for k, v in patch.items())
    history = _append_history(history, user_text, _assistant_text(response))
    outputs = _patch(response, session, history)
    return (outputs[0], outputs[1], session_id, *outputs[3:])


# -- model configuration -----------------------------------------------------

def _provider_key_hint(preset: providers.ProviderPreset) -> str:
    if preset.key == "mock":
        return "离线 Mock 不需要密钥"
    if ACTIVE_SETTINGS.provider == preset.key and ACTIVE_SETTINGS.api_key:
        return "已从环境变量 / 密钥文件读取，留空即可"
    if ACTIVE_SETTINGS.api_keys.get(preset.api_key_env, ""):
        return f"已从环境变量 {preset.api_key_env} 读取，留空即可"
    if not preset.needs_key:
        return "本地服务通常无需密钥"
    if preset.api_key_env:
        return f"填写 API Key，或设置环境变量 {preset.api_key_env}"
    return "填写 API Key"


def provider_change_fn(provider: str):
    preset = providers.get_provider(provider)
    key_hint = _provider_key_hint(preset)
    return (
        gr.update(
            choices=providers.model_options(preset.key),
            value=preset.default_model,
            interactive=True,
        ),
        gr.update(value=preset.base_url, interactive=preset.key != "mock"),
        gr.update(value="", placeholder=key_hint, interactive=preset.key != "mock"),
        preset.note or key_hint,
    )


def _settings_from_form(
    provider: str,
    model: str,
    api_key: str | None,
    base_url: str,
    temperature: float,
) -> Settings:
    same_provider = provider == ACTIVE_SETTINGS.provider
    typed_key = (api_key or "").strip()
    key_arg: str | None = typed_key or (None if same_provider else "")
    return ACTIVE_SETTINGS.with_model(
        provider=provider,
        model=model,
        api_key=key_arg,
        base_url=base_url or "",
        temperature=temperature,
    )


def apply_model_fn(
    provider: str,
    model: str,
    api_key: str | None,
    base_url: str,
    temperature: float,
    session_id: str | None,
):
    global ACTIVE_SETTINGS
    settings = _settings_from_form(provider, model, api_key, base_url, temperature)
    ACTIVE_SETTINGS = settings
    llm = build_llm(settings)
    hint = _model_hint(settings, llm)
    session = SESSIONS.get(session_id) if session_id else None
    if session is not None:
        session.set_llm(settings, llm=llm)
        hint += f"\n\n已应用到当前会话 `{session.session_id}`；后续新会话同样使用该配置。"
    else:
        hint += "\n\n下一条消息创建的新会话将使用该配置。"
    return _topbar_html(settings), hint


def test_model_fn(
    provider: str,
    model: str,
    api_key: str | None,
    base_url: str,
    temperature: float,
):
    settings = _settings_from_form(provider, model, api_key, base_url, temperature)
    llm = build_llm(settings)
    if settings.using_mock:
        return _model_hint(settings, llm)
    try:
        result = llm.complete(
            [{"role": "user", "content": '只回复一个 JSON 对象：{"ok": true}'}],
            task="ping",
            temperature=0.0,
        )
    except Exception as exc:
        return f"❌ 连接失败：`{type(exc).__name__}` · {html.escape(str(exc))[:500]}"
    return (
        f"✅ 连接成功 · `{html.escape(result.model)}` · {result.latency_ms} ms\n\n"
        f"返回：`{html.escape(result.text.strip()[:120])}`"
    )


def reset_fn(session_id: str | None):
    if session_id:
        SESSIONS.pop(session_id, None)
    hidden_sliders = [gr.update(visible=False) for _ in range(MAX_PARAM_SLIDERS)]
    return (
        "",
        [],
        None,
        [],
        gr.update(value=None),
        gr.update(visible=False),
        gr.update(value=None, visible=False),
        gr.update(value=None, visible=False),
        "尚未运行建模校验。",
        "",
        None,
        None,
        gr.update(value="生成模型后，这里会自动显示该零件的全部可调参数。", visible=True),
        *hidden_sliders,
        gr.update(interactive=False, visible=False),
        f"**模式**：`{_llm_label(ACTIVE_SETTINGS)}` ｜ 就绪，输入需求开始建模。",
        None,
        None,
        "",
    )


def build_demo() -> gr.Blocks:
    with gr.Blocks(title="CAD Agent · 自然语言建模", fill_width=True) as demo:
        topbar = gr.HTML(_topbar_html(ACTIVE_SETTINGS))

        with gr.Row(equal_height=False):
            with gr.Column(scale=5, elem_classes="cg-panel"):
                chatbot = gr.Chatbot(
                    label="对话",
                    height=540,
                    layout="bubble",
                    show_label=False,
                    placeholder="描述零件类型与关键尺寸（如：带 20 齿和轮毂的直齿轮、渐变壁厚马克杯、倒角六角螺母）。",
                    elem_classes="cg-chat",
                )
                with gr.Row():
                    msg = gr.Textbox(
                        show_label=False,
                        placeholder="输入建模需求，Enter 发送；生成后可直接对话改参或加特征",
                        scale=5,
                    )
                    send = gr.Button("发送", variant="primary", scale=1, elem_classes="cg-primary")
                with gr.Row():
                    status = gr.Markdown(
                        f"**模式**：`{_llm_label(ACTIVE_SETTINGS)}` ｜ 就绪，输入需求开始建模。",
                        elem_classes="cg-status",
                        scale=5,
                    )
                    reset = gr.Button("✨ 新会话", size="sm", scale=1)

            with gr.Column(scale=6, elem_classes="cg-panel"):
                with gr.Tabs():
                    with gr.Tab("🧊 3D 预览"):
                        model3d = gr.Model3D(
                            label="STL 实时交互预览",
                            height=480,
                            clear_color=(0.95, 0.96, 0.99, 1.0),
                        )
                        with gr.Row(visible=False) as compare_row:
                            before_image = gr.Image(
                                label="修改前渲染", type="filepath", height=210, visible=False
                            )
                            after_image = gr.Image(
                                label="当前渲染", type="filepath", height=210, visible=False
                            )

                    with gr.Tab("🎛️ 参数微调"):
                        param_hint = gr.Markdown(
                            "生成模型后，这里会自动显示该零件的全部可调参数。"
                        )
                        param_sliders = [
                            gr.Slider(0, 100, value=10, step=1, label=f"param_{i}", visible=False)
                            for i in range(MAX_PARAM_SLIDERS)
                        ]
                        apply_params_btn = gr.Button(
                            "应用参数（跳过 LLM 快速重建）",
                            variant="primary",
                            interactive=False,
                            visible=False,
                            elem_classes="cg-primary",
                        )

                    with gr.Tab("📋 校验与代码"):
                        validation_md = gr.Markdown(
                            "尚未运行建模校验。", elem_classes="cg-table"
                        )
                        model_code = gr.Code(
                            label="生成的 model.py", language="python", interactive=False
                        )
                        with gr.Accordion("原始 JSON（ValidationReport / ModelPlan）", open=False):
                            validation_json = gr.JSON(label="ValidationReport", open=False)
                            plan_json = gr.JSON(label="ModelPlan", open=False)

                    with gr.Tab("⬇️ 导出"):
                        step_file = gr.File(label="STEP（工程交付）")
                        stl_file = gr.File(label="STL（网格预览/3D 打印）")
                        log_dir = gr.Textbox(label="运行目录", interactive=False)

                    with gr.Tab("⚙️ 模型"):
                        gr.Markdown(
                            "支持 **DeepSeek / OpenAI / 智谱 GLM / 通义千问 / Kimi / 本地 Ollama** "
                            "及任意 OpenAI 兼容端点。切换后点 **应用模型**，当前会话立即生效，密钥不落盘。"
                        )
                        provider_dd = gr.Dropdown(
                            choices=providers.choices(),
                            value=ACTIVE_SETTINGS.provider,
                            label="服务商",
                            filterable=False,
                        )
                        model_dd = gr.Dropdown(
                            choices=providers.model_options(ACTIVE_SETTINGS.provider),
                            value=ACTIVE_SETTINGS.model,
                            label="模型",
                            allow_custom_value=True,
                            info="下拉选择预设，或直接输入模型 ID",
                        )
                        with gr.Row():
                            api_key_tb = gr.Textbox(
                                label="API Key",
                                type="password",
                                placeholder=_provider_key_hint(ACTIVE_SETTINGS.preset),
                                scale=3,
                            )
                            base_url_tb = gr.Textbox(
                                label="Base URL",
                                value=ACTIVE_SETTINGS.base_url,
                                scale=4,
                            )
                        temperature_sl = gr.Slider(
                            0, 1.5,
                            value=ACTIVE_SETTINGS.temperature,
                            step=0.1,
                            label="Temperature（越低越稳定）",
                        )
                        with gr.Row():
                            test_btn = gr.Button("测试连接", variant="secondary")
                            apply_model_btn = gr.Button(
                                "应用模型", variant="primary", elem_classes="cg-primary"
                            )
                        model_hint = gr.Markdown(
                            _model_hint(ACTIVE_SETTINGS, LLM),
                            elem_classes="cg-model-hint",
                        )

        session_state = gr.State(None)
        param_keys_state = gr.State([])
        outputs = [
            msg,
            chatbot,
            session_state,
            param_keys_state,
            model3d,
            compare_row,
            before_image,
            after_image,
            validation_md,
            model_code,
            validation_json,
            plan_json,
            param_hint,
            *param_sliders,
            apply_params_btn,
            status,
            step_file,
            stl_file,
            log_dir,
        ]
        send.click(chat_fn, inputs=[msg, chatbot, session_state], outputs=outputs)
        msg.submit(chat_fn, inputs=[msg, chatbot, session_state], outputs=outputs)
        apply_params_btn.click(
            apply_dynamic_params_fn,
            inputs=[param_keys_state, *param_sliders, chatbot, session_state],
            outputs=outputs,
        )
        reset.click(reset_fn, inputs=[session_state], outputs=outputs)

        provider_dd.change(
            provider_change_fn,
            inputs=[provider_dd],
            outputs=[model_dd, base_url_tb, api_key_tb, model_hint],
        )
        test_btn.click(
            test_model_fn,
            inputs=[provider_dd, model_dd, api_key_tb, base_url_tb, temperature_sl],
            outputs=[model_hint],
        )
        apply_model_btn.click(
            apply_model_fn,
            inputs=[provider_dd, model_dd, api_key_tb, base_url_tb, temperature_sl, session_state],
            outputs=[topbar, model_hint],
        )
    return demo


def main() -> None:
    SETTINGS.runs_dir.mkdir(parents=True, exist_ok=True)
    build_demo().launch(
        server_name="127.0.0.1",
        server_port=7860,
        show_error=True,
        allowed_paths=[str(SETTINGS.runs_dir)],
        theme=THEME,
        css=CSS,
        js=FORCE_LIGHT_JS,
    )


if __name__ == "__main__":
    main()
