"""Reproducible Infra A/B benchmark: baseline vs optimized (Skill routing, compact payloads, Cell cache, zero-token edits)."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from cadagent.config import PROJECT_ROOT, load_settings
from cadagent.llm import build_llm
from cadagent.orchestrator import AgentSession
from cadagent.schemas import AgentStatus


@contextmanager
def _env_var(name: str, value: str) -> Iterator[None]:
    prev = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = prev


def _run_trial(
    mode: str,
    prompt: str,
    edit_prompt: str,
    *,
    runs_dir: Path,
    use_mock: bool,
) -> dict[str, Any]:
    settings = load_settings()
    if use_mock:
        settings = settings.with_model(provider="mock")
    settings.runs_dir = runs_dir
    llm = build_llm(settings)
    t0 = time.perf_counter()
    with _env_var("CADAGENT_INFRA_MODE", mode):
        session = AgentSession(settings=settings, llm=llm)
        r1 = session.handle(prompt)
        r2 = session.handle(edit_prompt) if r1.status == AgentStatus.MODEL_READY else None
    elapsed_s = round(time.perf_counter() - t0, 3)
    passed = bool(
        r1.status == AgentStatus.MODEL_READY
        and r2 is not None
        and r2.status == AgentStatus.MODEL_READY
    )
    return {
        "mode": mode,
        "provider": settings.provider,
        "model": settings.model,
        "session_id": session.session_id,
        "passed": passed,
        "elapsed_s": elapsed_s,
        "token_usage": dict(session.token_usage),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run baseline vs optimized Infra A/B benchmark.")
    parser.add_argument("--runs", type=int, default=3, help="Number of paired trials per mode")
    parser.add_argument(
        "--prompt",
        default="手机带壳约 160x78x12 mm，横竖都能放，角度 65 度，做一个手机支架",
        help="Initial modeling prompt",
    )
    parser.add_argument("--edit", default="把支撑角度改成 70 度", help="Second-turn parameter edit prompt")
    parser.add_argument("--mock", action="store_true", help="Run smoke benchmark with MockLLM")
    parser.add_argument("--out", default="", help="Optional Markdown summary output path")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="cad_infra_ab_") as tmp:
        runs_dir = Path(tmp) / "runs"
        trials: list[dict[str, Any]] = []
        for _ in range(max(1, args.runs)):
            trials.append(_run_trial("baseline", args.prompt, args.edit, runs_dir=runs_dir, use_mock=args.mock))
            trials.append(_run_trial("optimized", args.prompt, args.edit, runs_dir=runs_dir, use_mock=args.mock))

    by_mode: dict[str, list[dict[str, Any]]] = {"baseline": [], "optimized": []}
    for t in trials:
        by_mode[t["mode"]].append(t)

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "count": len(rows),
            "passed": sum(1 for r in rows if r["passed"]),
            "avg_elapsed_s": round(statistics.mean(r["elapsed_s"] for r in rows), 3),
            "avg_input_tokens": round(statistics.mean(r["token_usage"]["input_tokens"] for r in rows), 1),
            "avg_output_tokens": round(statistics.mean(r["token_usage"]["output_tokens"] for r in rows), 1),
            "avg_total_tokens": round(statistics.mean(r["token_usage"]["total_tokens"] for r in rows), 1),
        }

    b_agg = _agg(by_mode["baseline"])
    o_agg = _agg(by_mode["optimized"])
    tok_drop = (
        round((b_agg["avg_total_tokens"] - o_agg["avg_total_tokens"]) / b_agg["avg_total_tokens"] * 100.0, 2)
        if b_agg["avg_total_tokens"] > 0
        else 0.0
    )
    time_drop = (
        round((b_agg["avg_elapsed_s"] - o_agg["avg_elapsed_s"]) / b_agg["avg_elapsed_s"] * 100.0, 2)
        if b_agg["avg_elapsed_s"] > 0
        else 0.0
    )
    report = {
        "baseline": b_agg,
        "optimized": o_agg,
        "token_reduction_pct": tok_drop,
        "latency_reduction_pct": time_drop,
        "trials": trials,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Infra 优化前后 A/B 对照评测报告",
            "",
            f"- 配对轮次：每组 {args.runs} 次（共 {args.runs * 2} 次）",
            f"- 总 Token 降幅：**{tok_drop}%** | 平均耗时降幅：**{time_drop}%**",
            "",
            "| 模式 | 通过/总数 | 平均输入 Token | 平均输出 Token | 平均总 Token | 平均耗时 (s) |",
            "|---|---|---:|---:|---:|---:|",
            f"| baseline（全量 Skill + 无缓存 + 全 LLM 改参） | {b_agg['passed']}/{b_agg['count']} | {b_agg['avg_input_tokens']} | {b_agg['avg_output_tokens']} | {b_agg['avg_total_tokens']} | {b_agg['avg_elapsed_s']} |",
            f"| optimized（按需路由 + 精简返回 + Cell 缓存 + 零 Token 改参） | {o_agg['passed']}/{o_agg['count']} | {o_agg['avg_input_tokens']} | {o_agg['avg_output_tokens']} | {o_agg['avg_total_tokens']} | {o_agg['avg_elapsed_s']} |",
        ]
        out_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if b_agg["passed"] == b_agg["count"] and o_agg["passed"] == o_agg["count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
