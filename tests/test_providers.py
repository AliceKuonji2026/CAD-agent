from cadagent import providers
from cadagent.config import Settings
from cadagent.llm import MockLLM, OpenAICompatClient, build_llm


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
