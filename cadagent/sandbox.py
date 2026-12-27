"""
生成的 model.py 的受限制子进程运行程序。
这是受限制的执行边界（AST 允许列表、隔离的 cwd、超时、最小环境），而不是安全沙箱。
报告应该明确说明这一点。
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .config import console_python_executable
from .schemas import Artifacts

ALLOWED_IMPORT_ROOTS = {"cadagent", "math", "simplecadapi", "marimo"}
FORBIDDEN_CALLS = {"eval", "exec", "open", "__import__", "compile", "input", "breakpoint"}


@dataclass
class ExecutionResult:
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    run_dir: Path
    artifacts: Artifacts


def check_source(source: str, extra_allowed_roots: set[str] | None = None) -> list[str]:
    issues: list[str] = []
    allowed = ALLOWED_IMPORT_ROOTS | (extra_allowed_roots or set())
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"syntax error: {exc}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in allowed:
                    issues.append(f"forbidden import: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 and extra_allowed_roots is not None:
                continue
            root = (node.module or "").split(".")[0]
            if root not in allowed:
                issues.append(f"forbidden import: {node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                issues.append(f"forbidden call: {node.func.id}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen"}:
                issues.append(f"forbidden call: {node.func.attr}")
    return issues


def _artifacts(run_dir: Path) -> Artifacts:
    def maybe(name: str) -> str | None:
        path = run_dir / name
        return str(path) if path.exists() else None

    return Artifacts(
        step=maybe("model.step"),
        stl=maybe("model.stl"),
        model_py=str(run_dir / "model.py"),
        params_json=str(run_dir / "params.json"),
        viewport_after=maybe("viewport.png"),
        log_dir=str(run_dir),
    )


def execute(
    model_py: str | Path,
    run_dir: str | Path,
    project_root: str | Path,
    timeout_s: int = 60,
) -> ExecutionResult:
    model_py = Path(model_py)
    run_dir = Path(run_dir)
    started = time.perf_counter()

    source = model_py.read_text(encoding="utf-8")
    issues = check_source(source)
    if issues:
        return ExecutionResult(
            returncode=-1,
            stdout="",
            stderr="source rejected: " + "; ".join(issues),
            duration_ms=int((time.perf_counter() - started) * 1000),
            run_dir=run_dir,
            artifacts=_artifacts(run_dir),
        )

    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(project_root),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONHASHSEED": "0",
        "MPLBACKEND": "Agg",
        "HOME": os.environ.get("HOME", ""),
    }
    if os.name == "nt":
        for key in ("TEMP", "TMP", "USERPROFILE", "SYSTEMROOT", "WINDIR", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]

    try:
        sub_kwargs: dict[str, object] = {}
        if os.name == "nt":
            sub_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            [console_python_executable(), "-s", model_py.name],
            cwd=run_dir,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            **sub_kwargs,
        )
        returncode, stdout, stderr = proc.returncode, (proc.stdout or ""), (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        returncode = -9
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = f"execution timeout after {timeout_s}s"

    return ExecutionResult(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        duration_ms=int((time.perf_counter() - started) * 1000),
        run_dir=run_dir,
        artifacts=_artifacts(run_dir),
    )
