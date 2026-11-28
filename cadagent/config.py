"""Runtime configuration and version recording."""

from __future__ import annotations

import importlib.metadata
import os
import platform
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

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
    max_repairs: int = 2
    project_root: Path = field(default_factory=lambda: PROJECT_ROOT)
    runs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "runs")

    @property
    def using_mock(self) -> bool:
        return self.provider.lower() == "mock" or not self.api_key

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

    runs_dir = Path(pick("CADAGENT_RUNS_DIR", str(PROJECT_ROOT / "runs")))
    return Settings(
        provider=pick("LLM_PROVIDER", "mock"),
        model=pick("LLM_MODEL", "deepseek-chat"),
        api_key=pick("LLM_API_KEY", ""),
        base_url=pick("LLM_BASE_URL", "https://api.deepseek.com"),
        temperature=float(pick("LLM_TEMPERATURE", "0.2")),
        timeout_s=int(pick("SCA_TIMEOUT_S", "60")),
        max_repairs=int(pick("MAX_REPAIRS", "2")),
        runs_dir=runs_dir,
    )
