"""Runtime configuration and version recording."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import providers
from .schemas import Versions

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_UI_PREFERENCES: dict[str, Any] = {
    "theme": "mist",
    "grid": "auto",
    "wireframe": False,
}
_VALID_THEMES = {"mist", "obsidian", "paper", "blueprint"}
_VALID_GRIDS = {"auto", "on", "off"}


def normalize_ui_preferences(raw: Any) -> dict[str, Any]:
    """Normalize persisted UI appearance preferences."""
    src = raw if isinstance(raw, dict) else {}
    theme = str(src.get("theme") or DEFAULT_UI_PREFERENCES["theme"]).strip().lower()
    if theme not in _VALID_THEMES:
        theme = "mist"
    grid = str(src.get("grid") or DEFAULT_UI_PREFERENCES["grid"]).strip().lower()
    if grid not in _VALID_GRIDS:
        grid = "auto"
    return {
        "theme": theme,
        "grid": grid,
        "wireframe": bool(src.get("wireframe", False)),
    }


def _win_no_window() -> dict[str, Any]:
    """Suppress console window flashes for child subprocesses on Windows."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def console_python_executable() -> str:
    """Return python.exe sibling when running under pythonw.exe so child probes have stdio."""
    exe = sys.executable or "python"
    p = Path(exe)
    if p.name.lower() == "pythonw.exe":
        sibling = p.with_name("python.exe")
        if sibling.is_file():
            return str(sibling)
    return exe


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
            **_win_no_window(),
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
    clarify_provider: str = ""
    clarify_model: str = ""
    clarify_api_key: str = ""
    clarify_base_url: str = ""
    # Per-provider saved overrides (key/base_url/model) persisted locally.
    provider_configs: dict[str, dict[str, str]] = field(default_factory=dict)
    # Persisted workbench UI preferences (theme, grid visibility, wireframe).
    ui_preferences: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_UI_PREFERENCES))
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
        saved_entry = dict(self.provider_configs.get(preset.key, {}))
        key = self.api_key if api_key is None and preset.key == self.provider else (api_key or "").strip()
        key = key or saved_entry.get("api_key", "") or preset.configured_key(self.api_keys)
        chosen_model = (model or "").strip() or saved_entry.get("model", "") or preset.default_model or self.model
        # base_url=None means "use the preset/saved default"; an explicit empty
        # string is kept (useful for an incomplete custom configuration).
        if base_url is None:
            chosen_url = saved_entry.get("base_url") or preset.base_url or self.base_url
        else:
            chosen_url = base_url.strip()
        api_keys = self.api_keys
        provider_configs = {k: dict(v) for k, v in self.provider_configs.items()}
        if preset.codex_cli:
            chosen_url = ""
            if not preset.needs_key:
                key = ""
            elif key:
                api_keys = {**api_keys, preset.api_key_env: key}
        if preset.key != "mock" and not (preset.codex_cli and not preset.needs_key):
            entry = dict(provider_configs.get(preset.key, {}))
            if key:
                entry["api_key"] = key
            if chosen_url:
                entry["base_url"] = chosen_url
            if chosen_model:
                entry["model"] = chosen_model
            if entry:
                provider_configs[preset.key] = entry
        elif preset.codex_cli and chosen_model:
            entry = dict(provider_configs.get(preset.key, {}))
            entry["model"] = chosen_model
            provider_configs[preset.key] = entry
        return replace(
            self,
            provider=preset.key,
            model=chosen_model,
            api_key=key,
            api_keys=api_keys,
            provider_configs=provider_configs,
            base_url=chosen_url,
            temperature=self.temperature if temperature is None else float(temperature),
        )

    def for_task(self, task: str) -> "Settings":
        """Return a task-specific Settings when ``clarify`` or ``vision`` overrides are set."""
        if task == "clarify" and self.clarify_provider:
            preset = providers.get_provider(self.clarify_provider)
            saved_entry = self.provider_configs.get(preset.key, {})
            key = self.clarify_api_key or saved_entry.get("api_key", "") or preset.configured_key(self.api_keys)
            url = self.clarify_base_url or saved_entry.get("base_url", "") or preset.base_url
            return self.with_model(
                provider=preset.key,
                model=self.clarify_model or None,
                api_key=key or None,
                base_url=None if preset.codex_cli else url,
            )
        if task == "vision" and (self.vision_provider or self.vision_model):
            v_prov = self.vision_provider or self.provider
            preset = providers.get_provider(v_prov)
            saved_entry = self.provider_configs.get(preset.key, {})
            key = self.vision_api_key or saved_entry.get("api_key", "") or preset.configured_key(self.api_keys)
            url = self.vision_base_url or saved_entry.get("base_url", "") or preset.base_url
            return self.with_model(
                provider=preset.key,
                model=self.vision_model or None,
                api_key=key or None,
                base_url=None if preset.codex_cli else url,
            )
        return self

    def with_task_configs(
        self,
        *,
        vision: dict[str, Any] | None = None,
        clarify: dict[str, Any] | None = None,
    ) -> "Settings":
        """Update per-task (``vision`` / ``clarify``) overrides and saved provider credentials."""
        provider_configs = {k: dict(v) for k, v in self.provider_configs.items()}
        updates: dict[str, Any] = {}

        if isinstance(vision, dict):
            if not vision.get("enabled"):
                updates.update(
                    vision_provider="",
                    vision_model="",
                    vision_api_key="",
                    vision_base_url="",
                )
            else:
                vp = providers.get_provider(str(vision.get("provider") or self.vision_provider or self.provider))
                prev = dict(provider_configs.get(vp.key, {}))
                v_model = str(vision.get("model") or prev.get("model") or vp.default_model).strip()
                v_url = str(vision.get("base_url") if vision.get("base_url") is not None else (prev.get("base_url") or vp.base_url)).strip()
                v_key = str(vision.get("api_key") or "").strip() or self.vision_api_key or prev.get("api_key", "") or vp.configured_key(self.api_keys)
                if vp.key != "mock":
                    prev.setdefault("base_url", v_url)
                    prev.setdefault("model", v_model)
                    if v_key and not prev.get("api_key"):
                        prev["api_key"] = v_key
                    provider_configs[vp.key] = prev
                updates.update(
                    vision_provider=vp.key,
                    vision_model=v_model,
                    vision_api_key=v_key,
                    vision_base_url=v_url,
                )

        if isinstance(clarify, dict):
            if not clarify.get("enabled"):
                updates.update(
                    clarify_provider="",
                    clarify_model="",
                    clarify_api_key="",
                    clarify_base_url="",
                )
            else:
                cp = providers.get_provider(str(clarify.get("provider") or self.clarify_provider or self.provider))
                prev = dict(provider_configs.get(cp.key, {}))
                c_model = str(clarify.get("model") or prev.get("model") or cp.default_model).strip()
                c_url = str(clarify.get("base_url") if clarify.get("base_url") is not None else (prev.get("base_url") or cp.base_url)).strip()
                c_key = str(clarify.get("api_key") or "").strip() or self.clarify_api_key or prev.get("api_key", "") or cp.configured_key(self.api_keys)
                if cp.key != "mock":
                    prev.setdefault("base_url", c_url)
                    prev.setdefault("model", c_model)
                    if c_key and not prev.get("api_key"):
                        prev["api_key"] = c_key
                    provider_configs[cp.key] = prev
                updates.update(
                    clarify_provider=cp.key,
                    clarify_model=c_model,
                    clarify_api_key=c_key,
                    clarify_base_url=c_url,
                )

        updates["provider_configs"] = provider_configs
        return replace(self, **updates)

    def with_ui_preferences(self, prefs: dict[str, Any]) -> "Settings":
        """Merge and normalize UI appearance preferences."""
        merged = dict(self.ui_preferences)
        if isinstance(prefs, dict):
            for k in ("theme", "grid", "wireframe"):
                if k in prefs and prefs[k] is not None:
                    merged[k] = prefs[k]
        return replace(self, ui_preferences=normalize_ui_preferences(merged))

    def local_config_path(self) -> Path:
        env_cfg = os.environ.get("CADAGENT_API_CONFIG_FILE", "").strip()
        if env_cfg:
            return Path(env_cfg)
        return self.project_root / ".cadagent_api_config.json"

    def save_local_config(self) -> Path:
        """Persist modeling, per-task API settings, and UI preferences locally."""
        path = self.local_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "provider": self.provider,
            "model": self.model,
            "api_key": self.api_key,
            "base_url": self.base_url,
            "temperature": self.temperature,
            "provider_configs": self.provider_configs,
            "vision": {
                "provider": self.vision_provider,
                "model": self.vision_model,
                "api_key": self.vision_api_key,
                "base_url": self.vision_base_url,
            },
            "clarify": {
                "provider": self.clarify_provider,
                "model": self.clarify_model,
                "api_key": self.clarify_api_key,
                "base_url": self.clarify_base_url,
            },
            "ui": normalize_ui_preferences(self.ui_preferences),
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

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
    local_cfg: dict[str, Any] = {}
    if env_file is None:
        env_cfg = os.environ.get("CADAGENT_API_CONFIG_FILE", "").strip()
        cfg_file = Path(env_cfg) if env_cfg else (PROJECT_ROOT / ".cadagent_api_config.json")
        if cfg_file.is_file() and (env_cfg or not os.environ.get("PYTEST_CURRENT_TEST")):
            try:
                loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    local_cfg = loaded
            except (OSError, ValueError):
                local_cfg = {}

    saved_provider_configs: dict[str, dict[str, str]] = {}
    raw_pconfigs = local_cfg.get("provider_configs")
    if isinstance(raw_pconfigs, dict):
        for pk, pv in raw_pconfigs.items():
            if isinstance(pv, dict):
                saved_provider_configs[str(pk)] = {
                    str(k): str(v) for k, v in pv.items() if isinstance(v, (str, int, float))
                }
                p_preset = providers.get_provider(str(pk))
                if pv.get("api_key") and p_preset.api_key_env and p_preset.api_key_env not in api_keys:
                    api_keys[p_preset.api_key_env] = str(pv["api_key"])

    saved_vision = local_cfg.get("vision") if isinstance(local_cfg.get("vision"), dict) else {}
    saved_clarify = local_cfg.get("clarify") if isinstance(local_cfg.get("clarify"), dict) else {}
    saved_ui = normalize_ui_preferences(local_cfg.get("ui"))

    settings = Settings(
        provider=provider.key,
        model=pick("LLM_MODEL", provider.default_model or "deepseek-chat"),
        api_key=api_key,
        base_url="" if provider.codex_cli else pick("LLM_BASE_URL", provider.base_url),
        temperature=float(pick("LLM_TEMPERATURE", "0.2")),
        timeout_s=int(pick("SCA_TIMEOUT_S", "60")),
        codex_bin=pick("CADAGENT_CODEX_BIN", ""),
        codex_timeout_s=int(pick("CADAGENT_CODEX_TIMEOUT_S", "120")),
        max_repairs=int(pick("MAX_REPAIRS", "2")),
        vision_provider=pick("CADAGENT_VISION_PROVIDER", str(saved_vision.get("provider") or "")),
        vision_model=pick("CADAGENT_VISION_MODEL", str(saved_vision.get("model") or "")),
        vision_api_key=(
            pick("CADAGENT_VISION_API_KEY", "")
            or _read_secret_file(pick("CADAGENT_VISION_API_KEY_FILE", ""))
            or str(saved_vision.get("api_key") or "")
        ),
        vision_base_url=pick("CADAGENT_VISION_BASE_URL", str(saved_vision.get("base_url") or "")),
        clarify_provider=str(saved_clarify.get("provider") or ""),
        clarify_model=str(saved_clarify.get("model") or ""),
        clarify_api_key=str(saved_clarify.get("api_key") or ""),
        clarify_base_url=str(saved_clarify.get("base_url") or ""),
        provider_configs=saved_provider_configs,
        ui_preferences=saved_ui,
        api_keys=api_keys,
        runs_dir=runs_dir,
    )

    if local_cfg and "LLM_PROVIDER" not in os.environ and local_cfg.get("provider"):
        saved_prov = providers.get_provider(str(local_cfg.get("provider")))
        saved_entry = saved_provider_configs.get(saved_prov.key, {})
        saved_key = (
            str(local_cfg.get("api_key") or "")
            or saved_entry.get("api_key", "")
            or saved_prov.configured_key(api_keys)
        )
        saved_url = (
            ""
            if saved_prov.codex_cli
            else str(local_cfg.get("base_url") or saved_entry.get("base_url") or saved_prov.base_url)
        )
        saved_temp = local_cfg.get("temperature")
        settings = settings.with_model(
            provider=saved_prov.key,
            model=str(local_cfg.get("model") or saved_entry.get("model") or saved_prov.default_model),
            api_key=saved_key,
            base_url=saved_url,
            temperature=float(saved_temp) if saved_temp is not None else None,
        )

    return settings
