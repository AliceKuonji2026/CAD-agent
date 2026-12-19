"""LLM provider presets for the model adapter.

A preset only carries *metadata*: display label, OpenAI-compatible base URL,
suggested model IDs, the environment variable that usually holds the key, and
whether the endpoint reliably supports ``response_format=json_object``.

No secrets live here.  Keys are read from the environment / ``.env`` or typed
into the web UI at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    key: str
    label: str
    base_url: str
    default_model: str
    models: tuple[str, ...] = ()
    api_key_env: str = ""
    api_key_fallback_env: str = ""
    needs_key: bool = True
    codex_cli: bool = False
    json_mode: bool = False
    note: str = ""

    def configured_key(self, keys: dict[str, str]) -> str:
        return keys.get(self.api_key_env, "") or keys.get(self.api_key_fallback_env, "")


CODEX_MODELS = (
    "gpt-6.2-sol",
    "gpt-6.3-astra",
    "gpt-6.2-astra",
    "gpt-6.1-terra",
    "gpt-6-luna",
)
CODEX_KEY_REQUIRED = "请填写 OpenAI API Key，或在本机设置 CODEX_API_KEY / OPENAI_API_KEY。"


PROVIDERS: dict[str, ProviderPreset] = {
    "mock": ProviderPreset(
        key="mock",
        label="Mock（离线规则）",
        base_url="",
        default_model="mock",
        models=("mock",),
        needs_key=False,
        note="不调用网络，用内置规则跑通完整流程，适合演示和测试。",
    ),
    "codex": ProviderPreset(
        key="codex",
        label="Codex（ChatGPT 登录）",
        base_url="",
        default_model="gpt-6.2-sol",
        models=CODEX_MODELS,
        needs_key=False,
        codex_cli=True,
        note="使用本机 Codex CLI 已登录的 ChatGPT 账号。可用模型取决于账号权限，点击「测试连接」确认。",
    ),
    "codex-api": ProviderPreset(
        key="codex-api",
        label="Codex（OpenAI API Key）",
        base_url="",
        default_model="gpt-6.2-sol",
        models=CODEX_MODELS,
        api_key_env="CODEX_API_KEY",
        api_key_fallback_env="OPENAI_API_KEY",
        codex_cli=True,
        note="使用 OpenAI API 项目额度。填写 Key 后可测试所选模型，网页填写的 Key 仅保存到当前服务进程。",
    ),
    "deepseek": ProviderPreset(
        key="deepseek",
        label="DeepSeek",
        base_url="https://api.deepseek.com",
        default_model="deepseek-chat",
        models=("deepseek-chat", "deepseek-reasoner"),
        api_key_env="DEEPSEEK_API_KEY",
        json_mode=True,
        note="deepseek-chat 支持 JSON 模式；deepseek-reasoner 推理更慢但更稳。",
    ),
    "openai": ProviderPreset(
        key="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        models=("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"),
        api_key_env="OPENAI_API_KEY",
        json_mode=True,
    ),
    "gemini": ProviderPreset(
        key="gemini",
        label="Google Gemini（支持视觉审图）",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-2.5-pro",
        models=("gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"),
        api_key_env="GEMINI_API_KEY",
        json_mode=True,
        note="原生支持多模态视觉审图（自动查看四视图检查造型与装配错位）。",
    ),
    "zhipu": ProviderPreset(
        key="zhipu",
        label="智谱 GLM",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4-flash",
        models=("glm-4-flash", "glm-4-air", "glm-4-plus"),
        api_key_env="ZHIPU_API_KEY",
    ),
    "dashscope": ProviderPreset(
        key="dashscope",
        label="通义千问（DashScope）",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
        models=("qwen-plus", "qwen-max", "qwen-turbo"),
        api_key_env="DASHSCOPE_API_KEY",
    ),
    "moonshot": ProviderPreset(
        key="moonshot",
        label="Moonshot Kimi",
        base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
        models=("moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"),
        api_key_env="MOONSHOT_API_KEY",
    ),
    "ollama": ProviderPreset(
        key="ollama",
        label="本地 Ollama",
        base_url="http://localhost:11434/v1",
        default_model="qwen2.5:7b",
        models=("qwen2.5:7b", "qwen2.5:14b", "llama3.1:8b", "deepseek-r1:7b"),
        needs_key=False,
        note="本机需先运行 `ollama serve` 并 pull 对应模型。",
    ),
    "custom": ProviderPreset(
        key="custom",
        label="自定义（OpenAI 兼容）",
        base_url="",
        default_model="",
        models=(),
        api_key_env="CUSTOM_API_KEY",
        needs_key=False,
        note="任何兼容 /chat/completions 的服务；自填 base_url 和模型名。",
    ),
}


def get_provider(key: str | None) -> ProviderPreset:
    """Return a known preset; unknown names fall back to ``custom``."""
    return PROVIDERS.get((key or "").strip().lower(), PROVIDERS["custom"])


def choices() -> list[tuple[str, str]]:
    """``(label, value)`` pairs for a Gradio dropdown."""
    return [(preset.label, key) for key, preset in PROVIDERS.items()]


def model_options(key: str | None) -> list[str]:
    preset = get_provider(key)
    return list(preset.models) or [preset.default_model or "your-model-id"]
