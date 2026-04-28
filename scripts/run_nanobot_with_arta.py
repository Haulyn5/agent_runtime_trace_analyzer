#!/usr/bin/env python3
"""Run nanobot with the ARTA runtime trace hook enabled."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOCAL_NANOBOT = ROOT / "nanobot"
if LOCAL_NANOBOT.exists():
    sys.path.insert(0, str(LOCAL_NANOBOT))

from agent_runtime_trace_analyzer import JSONLTraceSink, RuleBasedPolicy
from agent_runtime_trace_analyzer.nanobot_adapter import RuntimeReviewRequired, RuntimeTraceHook


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start nanobot with ARTA (Agent Runtime Trace Analyzer) enabled."
    )
    parser.add_argument("--message", "-m", help="Run one message and exit.")
    parser.add_argument("--workspace", "-w", help="nanobot workspace directory.")
    parser.add_argument("--config", "-c", help="nanobot config file path.")
    parser.add_argument("--session", "-s", default="cli:arta", help="nanobot session id.")
    parser.add_argument(
        "--trace",
        default="runtime-traces/arta-session.jsonl",
        help="Path to the ARTA JSONL trace file.",
    )
    parser.add_argument("--review-threshold", type=int, default=50)
    parser.add_argument("--block-threshold", type=int, default=90)
    parser.add_argument("--logs", action="store_true", help="Enable nanobot runtime logs.")
    return parser


def _make_agent_loop(args: argparse.Namespace, trace_path: Path):
    from loguru import logger

    from nanobot.agent.loop import AgentLoop
    from nanobot.bus.queue import MessageBus
    from nanobot.cli.commands import _load_runtime_config, _make_provider
    from nanobot.config.paths import is_default_workspace
    from nanobot.cron.service import CronService
    from nanobot.utils.helpers import sync_workspace_templates

    config = _load_runtime_config(args.config, args.workspace)
    sync_workspace_templates(config.workspace_path)
    if is_default_workspace(config.workspace_path):
        # Keep this script read-only with respect to nanobot's optional migrations.
        pass

    if args.logs:
        logger.enable("nanobot")
    else:
        logger.disable("nanobot")

    provider = _make_provider(config)
    bus = MessageBus()
    cron = CronService(config.workspace_path / "cron" / "jobs.json")
    arta_hook = RuntimeTraceHook(
        sink=JSONLTraceSink(trace_path),
        policy=RuleBasedPolicy(
            review_threshold=args.review_threshold,
            block_threshold=args.block_threshold,
        ),
    )

    return AgentLoop(
        bus=bus,
        provider=provider,
        workspace=config.workspace_path,
        model=config.agents.defaults.model,
        max_iterations=config.agents.defaults.max_tool_iterations,
        context_window_tokens=config.agents.defaults.context_window_tokens,
        web_config=config.tools.web,
        context_block_limit=config.agents.defaults.context_block_limit,
        max_tool_result_chars=config.agents.defaults.max_tool_result_chars,
        provider_retry_mode=config.agents.defaults.provider_retry_mode,
        exec_config=config.tools.exec,
        cron_service=cron,
        restrict_to_workspace=config.tools.restrict_to_workspace,
        mcp_servers=config.tools.mcp_servers,
        channels_config=config.channels,
        timezone=config.agents.defaults.timezone,
        unified_session=config.agents.defaults.unified_session,
        disabled_skills=config.agents.defaults.disabled_skills,
        session_ttl_minutes=config.agents.defaults.session_ttl_minutes,
        consolidation_ratio=config.agents.defaults.consolidation_ratio,
        max_messages=config.agents.defaults.max_messages,
        tools_config=config.tools,
        hooks=[arta_hook],
    )


async def _run_message(agent_loop: Any, message: str, session: str) -> None:
    async def on_progress(content: str, **_: Any) -> None:
        if content.strip():
            print(f"[nanobot] {content}")

    try:
        response = await agent_loop.process_direct(
            message,
            session_key=session,
            on_progress=on_progress,
        )
    except RuntimeReviewRequired as exc:
        decision = exc.decision
        print(f"\n[ARTA] {decision.action.upper()}: {decision.reason}")
        print(f"[ARTA] score={decision.score}")
        for finding in decision.findings:
            print(f"[ARTA] - {finding.severity} {finding.rule_id}: {finding.message}")
        return

    if response and response.content:
        print(response.content)


async def _main_async(args: argparse.Namespace) -> None:
    trace_path = Path(args.trace).expanduser().resolve()
    agent_loop = _make_agent_loop(args, trace_path)
    print(f"[ARTA] trace: {trace_path}")
    try:
        if args.message:
            await _run_message(agent_loop, args.message, args.session)
            return

        print("[ARTA] interactive mode. Type exit or Ctrl-D to quit.")
        while True:
            try:
                message = input("You: ").strip()
            except EOFError:
                print()
                break
            if not message:
                continue
            if message.lower() in {"exit", "quit", "/exit", "/quit"}:
                break
            await _run_message(agent_loop, message, args.session)
    finally:
        await agent_loop.close_mcp()


def main() -> None:
    args = _build_parser().parse_args()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
