"""Runtime configuration and version recording."""

from __future__ import annotations

import importlib.metadata
import os
import platform
import re
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import providers
from .schemas import Versions

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def _read_secret_file(value: str) -> str:
    """Read a key from a file path, tolerating Windows paths under WSL."""
    raw_path = value.strip().strip('"').strip("'")
    if not raw_path:
        return ""
    path = Path(raw_path)
    if not path.exists() and re.match(r"^[A-Za-z]:[\\/]", raw_path):
        rest = raw_path[2:].lstrip("\\/").replace("\\", "/")
        path = Path(f"/mnt/{raw_path[0].lower()}/{rest}")
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip().strip('"').strip("'")
    except OSError:
        return ""


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=3,
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


@dataclass
class Settings:
    provider: str = "mock"
    model: str = "deepseek-chat"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    temperature: float = 0.2
    timeout_s: int = 60
    codex_bin: str = ""
    codex_timeout_s: int = 120
    max_repairs: int = 2
    vision_provider: str = ""
    vision_model: str = ""
    vision_api_key: str = ""
    vision_base_url: str = ""
    # Keys collected from the environment / .env, keyed by env var name.
    # ``with_model`` falls back to these when the UI field is left empty.
    api_keys: dict[str, str] = field(default_factory=dict)
    project_root: Path = field(default_factory=lambda: PROJECT_ROOT)
    runs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "runs")

    @property
    def preset(self) -> providers.ProviderPreset:
        return providers.get_provider(self.provider)

    @property
    def using_mock(self) -> bool:
        """True when requests would actually be served by the offline mock."""
        if self.preset.key == "mock":
            return True
        if self.preset.codex_cli:
            return False
        if not self.base_url:
            return True
        if not self.preset.needs_key:
            return False
        return not self.api_key

    def with_model(
        self,
        provider: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
    ) -> "Settings":
        """Return a copy pointed at another provider/model.

        Empty ``api_key`` falls back to a key already detected in the
        environment for that provider.  ``api_key=None`` keeps the current key
        (handy when switching model on the same provider).
        """
        preset = providers.get_provider(provider if provider is not None else self.provider)
        key = self.api_key if api_key is None and preset.key == self.provider else (api_key or "").strip()
        key = key or preset.configured_key(self.api_keys)
        chosen_model = (model or "").strip() or preset.default_model or self.model
        # base_url=None means "use the preset default"; an explicit empty
        # string is kept (useful for an incomplete custom configuration).
        if base_url is None:
            chosen_url = preset.base_url or self.base_url
        else:
            chosen_url = base_url.strip()
        api_keys = self.api_keys
        if preset.codex_cli:
            chosen_url = ""
            if not preset.needs_key:
                key = ""
            elif key:
                api_keys = {**api_keys, preset.api_key_env: key}
        return replace(
            self,
            provider=preset.key,
            model=chosen_model,
            api_key=key,
            api_keys=api_keys,
            base_url=chosen_url,
            temperature=self.temperature if temperature is None else float(temperature),
        )

    def versions(self) -> Versions:
        try:
            sca_version = importlib.metadata.version("simplecadapi")
        except importlib.metadata.PackageNotFoundError:
            sca_version = "unknown"
        return Versions(
            python=platform.python_version(),
            simplecadapi=sca_version,
            llm_provider=self.provider,
            llm_model=self.model if not self.using_mock else "mock",
            git_commit=_git_commit(),
        )


def load_settings(env_file: Path | None = None) -> Settings:
    dotenv = _read_dotenv(env_file or (PROJECT_ROOT / ".env"))

    def pick(key: str, default: str) -> str:
        return os.environ.get(key, dotenv.get(key, default))

    provider = providers.get_provider(pick("LLM_PROVIDER", "mock"))

    # Collect every key that is available locally so a UI provider switch can
    # pick up the right one without exposing it in the page.
    api_keys: dict[str, str] = {}
    for preset in providers.PROVIDERS.values():
        for name in filter(None, (preset.api_key_env, preset.api_key_fallback_env)):
            value = os.environ.get(name) or dotenv.get(name, "")
            if value:
                api_keys[name] = value

    api_key = ""
    if not provider.codex_cli or provider.needs_key:
        api_key = pick("LLM_API_KEY", "") or provider.configured_key(api_keys)
        if not api_key:
            api_key = _read_secret_file(pick("LLM_API_KEY_FILE", ""))
        if provider.codex_cli and api_key:
            api_keys[provider.api_key_env] = api_key

    runs_dir = Path(pick("CADAGENT_RUNS_DIR", str(PROJECT_ROOT / "runs")))
    return Settings(
        provider=provider.key,
        model=pick("LLM_MODEL", provider.default_model or "deepseek-chat"),
        api_key=api_key,
        base_url="" if provider.codex_cli else pick("LLM_BASE_URL", provider.base_url),
        temperature=float(pick("LLM_TEMPERATURE", "0.2")),
        timeout_s=int(pick("SCA_TIMEOUT_S", "60")),
        codex_bin=pick("CADAGENT_CODEX_BIN", ""),
        codex_timeout_s=int(pick("CADAGENT_CODEX_TIMEOUT_S", "120")),
        max_repairs=int(pick("MAX_REPAIRS", "2")),
        vision_provider=pick("CADAGENT_VISION_PROVIDER", ""),
        vision_model=pick("CADAGENT_VISION_MODEL", ""),
        vision_api_key=pick("CADAGENT_VISION_API_KEY", "") or _read_secret_file(pick("CADAGENT_VISION_API_KEY_FILE", "")),
        vision_base_url=pick("CADAGENT_VISION_BASE_URL", ""),
        api_keys=api_keys,
        runs_dir=runs_dir,
    )
