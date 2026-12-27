"""Explicit local stdio backend for tuig; never a second terminal UI."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import replace
from typing import Any

from .limits import AcpLimits

logger = logging.getLogger(__name__)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="arbora-acp",
        description="Internal ACP stdio backend for tuig's explicit local runtime profile.",
    )
    result.add_argument(
        "--local",
        action="store_true",
        help="Explicitly select local execution; never a remote fallback",
    )
    result.add_argument(
        "--model",
        required=True,
        help="Explicit provider:model selected by the operator",
    )
    result.add_argument(
        "--workspace-root",
        required=True,
        help="Exact absolute POSIX client workspace root",
    )
    result.add_argument(
        "--request-limit",
        type=int,
        help="Model requests of one turn; the setting ACP_RUN_REQUESTS otherwise",
    )
    result.add_argument(
        "--timeout-seconds",
        type=float,
        help="Working time of one turn; the setting ACP_RUN_SECONDS otherwise",
    )
    return result


def _run_limits(args: argparse.Namespace, limits: AcpLimits) -> AcpLimits:
    """The settings, and what the command line says about one turn instead."""
    said = {"run_requests": args.request_limit, "run_seconds": args.timeout_seconds}
    return replace(limits, **{k: v for k, v in said.items() if v is not None})


def compose_local(args: argparse.Namespace) -> Any:
    """Compose one ephemeral authority and the existing AU run mechanism.

    Completed text turns use bounded process-local Pydantic history. No disk
    history, engine, fleet or listener is started.
    """
    from meristem.graph import RunRequest, default_run_plan
    from meristem.host_ports import HostPorts

    from arbora.security.session import SessionExpiredError
    from arbora.security.system_session import mint_local_process_session

    from .adapter import HostedACPAgent
    from .folder_instructions import folder_instructions
    from .limits import QUESTION_ROOM, show_thinking
    from .local_history import LocalConversationHistory
    from .session_policy import PrincipalContext

    limits = _run_limits(args, AcpLimits.from_config())
    session = mint_local_process_session()
    history = LocalConversationHistory(
        args.model,
        max_sessions=limits.sessions,
        max_turns=limits.history_turns,
        max_bytes=limits.history_bytes,
    )

    def principal() -> PrincipalContext:
        nonlocal session
        try:
            session.ensure_authority_current(minimum_ttl_seconds=30)
        except SessionExpiredError:
            session = mint_local_process_session()
        session.require_scope("kg:write")
        return PrincipalContext(session.actor.actor_id, session.tenant, session.scopes)

    def plan(value: RunRequest):
        selected = default_run_plan(value, {})
        return replace(
            selected,
            instructions=folder_instructions(args.workspace_root),
            budget=replace(
                selected.budget,
                request_limit=limits.run_requests,
                timeout_seconds=limits.run_seconds,
            ),
            harness=replace(
                selected.harness,
                client_tools=agent.client_tools,
                client_tool_limits=limits.tools,
            ),
        )

    history.bind_ports(HostPorts(decide=plan, run_history=history.read))
    agent = HostedACPAgent(
        principal,
        policy=limits.policy,
        trusted_roots=frozenset({args.workspace_root}),
        request_factory=history.request,
        completed=history.complete,
        closed=history.close,
        max_sessions=limits.sessions,
        max_prompt_bytes=limits.prompt_bytes,
        max_output_bytes=limits.turn_bytes,
        max_answer_bytes=limits.request_bytes,
        max_question_bytes=max(limits.frame_bytes - QUESTION_ROOM, 1),
        show_thinking=show_thinking,
    )
    return agent


def _validate_arguments(
    arguments: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    if not args.local:
        arguments.error(
            "local execution requires --local; select central Arbora in tuig otherwise"
        )
    if ":" not in args.model or not all(args.model.split(":", 1)):
        arguments.error("--model must be an explicit provider:model")
    if not args.workspace_root.startswith("/") or "\\" in args.workspace_root:
        arguments.error("this local profile requires an absolute POSIX workspace root")
    try:
        _run_limits(args, AcpLimits.from_config())
    except ValueError as refusal:
        arguments.error(str(refusal))


def main(argv: list[str] | None = None) -> int:
    arguments = parser()
    args = arguments.parse_args(argv)
    _validate_arguments(arguments, args)
    try:
        from .adapter import serve_acp_stdio

        agent = compose_local(args)
        asyncio.run(serve_acp_stdio(agent))
    except KeyboardInterrupt:
        return 130
    except Exception:  # CLI boundary: one stable operator message, traceback at debug
        logger.debug("local ACP runtime failed", exc_info=True)
        print(
            "Local ACP runtime unavailable; check the installed ACP/AU versions and local configuration.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
