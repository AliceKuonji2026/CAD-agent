"""Command line entry points: demo / chat / case."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import providers
from .cases import append_metrics, load_case, run_case
from .config import load_settings
from .llm import build_llm
from .orchestrator import AgentSession
from .schemas import AgentResponse, AgentStatus


def _safe_console() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _print_response(response: AgentResponse, *, show_checks: bool = True) -> None:
    print(f"\n[Agent/{response.status.value}] {response.message}")
    for question in response.questions:
        print(f"  ? {question.text}")
        if question.options:
            print("    选项: " + " / ".join(question.options))
    if response.validation and show_checks:
        print(f"  校验: {'通过' if response.validation.passed else '未通过'} "
              f"({len(response.validation.checks)} 项, {response.validation.runtime_ms} ms)")
        for check in response.validation.checks:
            if not check.ok:
                print(f"    ✗ {check.message}")
    if response.plan and response.status == AgentStatus.MODEL_READY:
        params = ", ".join(f"{key}={value:g}" for key, value in response.plan.params.items())
        print(f"  参数: {params}")
    if response.artifacts.step:
        print(f"  STEP: {response.artifacts.step}")
    if response.artifacts.viewport_after:
        print(f"  截图: {response.artifacts.viewport_after}")
    if response.artifacts.log_dir:
        print(f"  日志: {response.artifacts.log_dir}")


def _new_session():
    settings = load_settings()
    llm = build_llm(settings)
    if settings.using_mock:
        print("提示：当前使用 MockLLM（离线规则模式），无需 API key。")
        if getattr(llm, "fallback_reason", ""):
            print(f"      {llm.fallback_reason}")
    session = AgentSession(settings=settings, llm=llm)
    return session


def demo() -> int:
    session = _new_session()
    turns = [
        "做一个放在桌上看视频的小支架",
        "手机带壳约 160×78×12 mm，横竖都能放，角度 65 度，竖放要能插充电线，底部托唇留个缺口",
        "把支撑角度改成 70 度",
    ]
    last_ok = True
    for turn in turns:
        print(f"\n你> {turn}")
        response = session.handle(turn)
        _print_response(response)
        last_ok = response.status != AgentStatus.FAILED
        if not last_ok:
            break
    print("\n演示结束。产物在:", session.session_dir)
    return 0 if last_ok else 1


def chat() -> int:
    session = _new_session()
    print("输入建模需求；/params 查看参数，/reset 新会话，/quit 退出。")
    while True:
        try:
            text = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        if text in {"/quit", "/exit", "quit", "exit"}:
            return 0
        if text == "/reset":
            session = _new_session()
            continue
        if text == "/params":
            if session.plan:
                for key, value in session.plan.params.items():
                    print(f"  {key} = {value:g}")
            else:
                print("  还没有模型。")
            continue
        response = session.handle(text)
        _print_response(response)


def check_llm(
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> int:
    settings = load_settings()
    if provider or model or base_url is not None or api_key:
        target = provider or settings.provider
        same = target == settings.provider
        settings = settings.with_model(
            provider=target,
            model=model,
            api_key=api_key or (None if same else ""),
            base_url=base_url,
        )
    llm = build_llm(settings)
    if settings.using_mock:
        print("当前使用 MockLLM（离线规则模式）。")
        if getattr(llm, "fallback_reason", ""):
            print(f"回退原因：{llm.fallback_reason}")
        print("可用服务商：" + ", ".join(providers.PROVIDERS))
        print("例如：python -m cadagent.cli check-llm --provider deepseek")
    else:
        print(
            f"provider={settings.provider} ({settings.preset.label}) "
            f"model={settings.model} base_url={settings.base_url or '-'}"
        )
        print("API key 已配置（不会打印）。")
    try:
        result = llm.complete(
            [{"role": "user", "content": "只回复一个 JSON 对象：{\"ok\": true}"}],
            task="ping",
        )
        print(f"模型返回：{result.text.strip()[:300]}")
        print(f"model={result.model} latency_ms={result.latency_ms}")
        return 0
    except Exception as exc:
        print(f"LLM 调用失败：{type(exc).__name__}: {exc}")
        return 1


def run_one_case(case_path: str) -> int:
    settings = load_settings()
    llm = build_llm(settings)
    case = load_case(case_path)
    print(f"运行用例 {case.id} ...")
    result = run_case(case, settings=settings, llm=llm)
    print(result.model_dump_json(indent=2))
    append_metrics(result, settings.runs_dir / "metrics.csv")
    print(f"指标已追加到 {settings.runs_dir / 'metrics.csv'}")
    return 0 if result.success else 1


def main(argv: list[str] | None = None) -> int:
    _safe_console()
    parser = argparse.ArgumentParser(description="CAD agent for project 3")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="离线三轮回放：澄清 -> 建模 -> 参数修改")
    sub.add_parser("chat", help="交互式对话建模")
    check_parser = sub.add_parser("check-llm", help="检查 LLM 配置是否可用（可临时切换服务商）")
    check_parser.add_argument("--provider", help="codex / codex-api / deepseek / openai / zhipu / dashscope / moonshot / ollama / custom")
    check_parser.add_argument("--model", help="模型 ID，默认用该服务商的推荐模型")
    check_parser.add_argument("--base-url", help="覆盖 base_url（OpenAI 兼容）")
    check_parser.add_argument("--api-key", help="临时 API Key（不写入磁盘）")
    case_parser = sub.add_parser("case", help="运行一个 case.json")
    case_parser.add_argument("path", help="cases/case01_phone_stand 或 case.json")

    args = parser.parse_args(argv)
    if args.command == "demo":
        return demo()
    if args.command == "chat":
        return chat()
    if args.command == "check-llm":
        return check_llm(
            provider=args.provider,
            model=args.model,
            base_url=args.base_url,
            api_key=args.api_key,
        )
    if args.command == "case":
        return run_one_case(args.path)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
