from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from cadagent import providers
from cadagent.config import Settings, load_settings
from cadagent.llm import (
    CodexCLIClient,
    LLMError,
    MockLLM,
    OpenAICompatClient,
    build_llm,
    is_vision_configured,
    parse_json,
)


def test_unknown_provider_falls_back_to_custom():
    preset = providers.get_provider("something-else")
    assert preset.key == "custom"


def test_with_model_fills_preset_defaults():
    base = Settings()
    settings = base.with_model(provider="deepseek")
    assert settings.provider == "deepseek"
    assert settings.model == "deepseek-chat"
    assert settings.base_url == "https://api.deepseek.com"
    # No key configured -> the adapter would serve the offline mock.
    assert settings.using_mock is True


def test_with_model_uses_provider_env_key():
    base = Settings(api_keys={"OPENAI_API_KEY": "sk-test"})
    settings = base.with_model(provider="openai")
    assert settings.api_key == "sk-test"
    assert settings.using_mock is False
    assert isinstance(build_llm(settings), OpenAICompatClient)


def test_ollama_needs_no_key():
    settings = Settings().with_model(provider="ollama")
    assert settings.using_mock is False
    llm = build_llm(settings)
    assert isinstance(llm, OpenAICompatClient)
    assert llm.base_url == "http://localhost:11434/v1"


def test_codex_uses_chatgpt_login_without_api_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-api-key")
    monkeypatch.setenv("CODEX_API_KEY", "test-codex-key")
    monkeypatch.setattr(CodexCLIClient, "_binary", lambda self: "test-codex")
    login_stdout = "Logged in using ChatGPT"

    def run(args, **kwargs):
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert "CODEX_API_KEY" not in kwargs["env"]
        if args[1:3] == ["login", "status"]:
            return CompletedProcess(args, 0, stdout=login_stdout, stderr="")
        assert args[args.index("--sandbox") + 1] == "read-only"
        assert args[args.index("--disable") + 1] == "shell_tool"
        assert "测试" in kwargs["input"]
        Path(args[args.index("--output-last-message") + 1]).write_text('{"ok": true}')
        return CompletedProcess(args, 0, stdout='{"type":"turn.completed","usage":{"output_tokens":5}}')

    monkeypatch.setattr("cadagent.llm.subprocess.run", run)
    settings = Settings(api_key="old-key").with_model(provider="codex")
    assert not settings.using_mock
    assert settings.api_key == settings.base_url == ""
    client = build_llm(settings)
    messages = [{"role": "user", "content": "测试"}]
    result = client.complete(messages, task="ping")
    assert parse_json(result.text) == {"ok": True}
    assert result.usage == {"output_tokens": 5}

    login_stdout = "Logged in using an API key"
    with pytest.raises(LLMError, match="需要用 ChatGPT 登录"):
        client.complete(messages, task="ping")


def test_codex_uses_api_key_for_only_this_cli_invocation(monkeypatch, tmp_path):
    saved_home = tmp_path / "local-codex-home"
    monkeypatch.setenv("CODEX_HOME", str(saved_home))
    monkeypatch.setenv("OPENAI_API_KEY", "other-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unrelated.example/v1")
    monkeypatch.setattr(CodexCLIClient, "_binary", lambda self: "test-codex")

    def run(args, **kwargs):
        assert "exec" in args and "login" not in args
        assert kwargs["env"]["CODEX_API_KEY"] == "selected-key"
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert "OPENAI_BASE_URL" not in kwargs["env"]
        assert kwargs["env"]["CODEX_HOME"] == kwargs["cwd"] != str(saved_home)
        assert not (Path(kwargs["cwd"]) / "auth.json").exists()
        assert args[args.index("--model") + 1] == "gpt-6-luna"
        Path(args[args.index("--output-last-message") + 1]).write_text('{"ok": true}')
        return CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr("cadagent.llm.subprocess.run", run)
    settings = Settings().with_model(provider="codex-api", model="gpt-6-luna", api_key="selected-key")
    result = build_llm(settings).complete([{"role": "user", "content": "测试"}], task="ping")
    assert parse_json(result.text) == {"ok": True}
    assert result.model == "gpt-6-luna"
    assert not saved_home.exists()
    with pytest.raises(LLMError, match="请填写 OpenAI API Key"):
        build_llm(Settings().with_model(provider="codex-api")).complete([], task="ping")

    def retrying_unauthorized(args, **kwargs):
        assert kwargs["timeout"] == 45
        raise TimeoutExpired(args, kwargs["timeout"], stderr=b"retrying stream http_status_code=401")

    monkeypatch.setattr("cadagent.llm.subprocess.run", retrying_unauthorized)
    with pytest.raises(LLMError, match="未通过认证"):
        build_llm(settings).complete([], task="ping")


def test_codex_api_uses_local_openai_key_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER", "codex-api")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "configured-openai-key")
    settings = load_settings(tmp_path / ".env")
    assert settings.api_key == "configured-openai-key"
    assert settings.with_model(provider="codex").api_key == ""
    assert settings.with_model(provider="codex").with_model(provider="codex-api").api_key == settings.api_key


def test_custom_without_base_url_falls_back_to_mock():
    settings = Settings().with_model(provider="custom", model="my-model", base_url="")
    assert settings.using_mock is True
    assert isinstance(build_llm(settings), MockLLM)


def test_missing_key_fallback_explains_itself():
    settings = Settings().with_model(provider="zhipu")
    llm = build_llm(settings)
    assert isinstance(llm, MockLLM)
    assert "ZHIPU_API_KEY" in llm.fallback_reason


def test_explicit_base_url_survives_provider_switch():
    settings = Settings().with_model(
        provider="custom",
        model="local-llm",
        api_key="",
        base_url="http://10.0.0.5:8000/v1",
    )
    assert settings.using_mock is False
    assert settings.base_url == "http://10.0.0.5:8000/v1"


def test_gemini_provider_preset_enables_vision():
    preset = providers.get_provider("gemini")
    assert preset.key == "gemini"
    assert "generativelanguage.googleapis.com" in preset.base_url
    assert preset.api_key_env == "GEMINI_API_KEY"
    settings = Settings(api_keys={"GEMINI_API_KEY": "gem-test-key"}).with_model(provider="gemini")
    assert settings.using_mock is False
    assert is_vision_configured(settings) is True


def test_per_task_api_config_persists_across_reload(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from cadagent import server
    from cadagent.config import load_settings

    runs_dir = tmp_path / "runs"
    cfg_file = tmp_path / "api_config.json"
    monkeypatch.setenv("CADAGENT_RUNS_DIR", str(runs_dir))
    monkeypatch.setenv("CADAGENT_API_CONFIG_FILE", str(cfg_file))
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    test_settings = Settings(provider="mock", runs_dir=runs_dir)
    monkeypatch.setattr(server, "SETTINGS", test_settings)
    monkeypatch.setattr(server, "ACTIVE_SETTINGS", test_settings)
    monkeypatch.setattr(server, "SESSIONS", {})

    client = TestClient(server.app)
    res = client.post(
        "/api/model/apply",
        json={
            "provider": "deepseek",
            "model": "deepseek-reasoner",
            "api_key": "ds-saved-key",
            "base_url": "https://api.deepseek.com",
            "temperature": 0.3,
            "vision": {
                "enabled": True,
                "provider": "gemini",
                "model": "gemini-3.8-flash",
                "api_key": "gem-saved-key",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            },
            "clarify": {
                "enabled": True,
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": "ds-clarify-key",
                "base_url": "https://api.deepseek.com",
            },
        },
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["vision_enabled"] is True
    assert payload["tasks"]["vision"]["model"] == "gemini-3.8-flash"
    assert payload["tasks"]["clarify"]["model"] == "deepseek-chat"
    assert cfg_file.is_file()

    reloaded = load_settings()
    assert reloaded.provider == "deepseek"
    assert reloaded.model == "deepseek-reasoner"
    assert reloaded.api_key == "ds-saved-key"
    assert reloaded.vision_provider == "gemini"
    assert reloaded.vision_model == "gemini-3.8-flash"
    assert reloaded.vision_api_key == "gem-saved-key"
    assert is_vision_configured(reloaded) is True
    assert reloaded.for_task("clarify").model == "deepseek-chat"
    assert reloaded.for_task("vision").model == "gemini-3.8-flash"
