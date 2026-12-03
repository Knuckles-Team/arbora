"""The ``arbora-evals`` console script: ``coverage``, ``run``, ``replay``, ``report``, ``schema``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx

from arbora.core.environment import read_reference
from arbora.evals.coverage import (
    EvalCoverageIncomplete,
    check_coverage,
    load_exemptions,
)
from arbora.evals.profile import EvalError, Profile, load_profile, resolve_endpoint
from arbora.evals.replay import replay_report
from arbora.evals.report import Report, dump_report, load_report, report_schema
from arbora.evals.score import Universe
from arbora.evals.tasks import SUITE_ROOT, TaskInvalid, load_suite, task_file_schema


def _universe() -> Universe:
    from arbora.api.mcp.verbs import VERBS
    from arbora.api.ops.registry_factory import get_registry

    registry = get_registry()
    return Universe(
        tools=frozenset(VERBS), ops=frozenset({op.id for op in registry} | {"catalog"})
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arbora-evals")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("coverage", help="fail when a family or area has no task")
    commands.add_parser("schema", help="print the task and report JSON schemas")
    run = commands.add_parser("run", help="run the suite against the sandbox")
    run.add_argument("--profile", default="reference")
    run.add_argument("--door", required=True, help="the sandbox door's MCP URL")
    run.add_argument("--health-url", required=True, help="the sandbox health read")
    run.add_argument("--reset-url", required=True, help="resets the sandbox seed state")
    run.add_argument("--record", type=Path, help="store each transcript here")
    run.add_argument("--baseline", type=Path, help="the last release's report.json")
    run.add_argument("--previous", type=Path, help="the previous run's report.json")
    run.add_argument("--out", type=Path, help="write report.json here")
    for name in ("replay", "report"):
        sub = commands.add_parser(name, help=f"{name} recorded transcripts, no model")
        sub.add_argument("directory", type=Path)
        sub.add_argument("--baseline", type=Path)
        sub.add_argument("--previous", type=Path)
        sub.add_argument("--out", type=Path)
    return parser


def _read_report(path: Path | None) -> Report | None:
    return load_report(path.read_text(encoding="utf-8")) if path else None


def _emit(report: Report, out: Path | None) -> None:
    text = dump_report(report)
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8")


def _engine_version() -> str:
    from arbora.version import __version__

    return __version__


def _coverage() -> int:
    from arbora.api.ops.registry_factory import get_registry

    try:
        check_coverage(get_registry(), load_suite(), load_exemptions())
    except EvalCoverageIncomplete as refused:
        sys.stderr.write(f"{refused}\n")
        return 2
    return 0


def _replay(args: argparse.Namespace) -> int:
    report = replay_report(
        args.directory,
        load_suite(),
        _universe(),
        engine_version=_engine_version(),
        baseline=_read_report(args.baseline),
        previous=_read_report(args.previous),
    )
    _emit(report, args.out)
    return 0


def _endpoint(profile: Profile) -> str:
    """The endpoint the profile's variable holds, read through the accessor."""
    held = {profile.endpoint_env: read_reference(profile.endpoint_env) or ""}
    return resolve_endpoint(profile, held)


def _api_key(profile: Profile) -> str:
    return read_reference(profile.api_key_env) or ""


async def _run(args: argparse.Namespace) -> int:
    from arbora.evals.client import ChatModel, McpDoor
    from arbora.evals.run import run_suite

    profile = load_profile(args.profile)
    endpoint = _endpoint(profile)
    door = McpDoor(args.door)

    async def health() -> dict[str, object]:
        async with httpx.AsyncClient(timeout=30) as http:
            answer = await http.get(args.health_url)
        answer.raise_for_status()
        body = answer.json()
        return body if isinstance(body, dict) else {}

    async def reset() -> None:
        async with httpx.AsyncClient(timeout=60) as http:
            (await http.post(args.reset_url)).raise_for_status()

    report = await run_suite(
        suite=load_suite(),
        profile=profile,
        health=health,
        door=door,
        model=ChatModel(endpoint, _api_key(profile), profile),
        reset=reset,
        universe=_universe(),
        engine_version=_engine_version(),
        record_dir=args.record,
        baseline=_read_report(args.baseline),
        previous=_read_report(args.previous),
    )
    _emit(report, args.out)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "coverage":
            return _coverage()
        if args.command == "schema":
            body = {"task_file": task_file_schema(), "report": report_schema()}
            sys.stdout.write(json.dumps(body, sort_keys=True, indent=2) + "\n")
            return 0
        if args.command in ("replay", "report"):
            return _replay(args)
        return asyncio.run(_run(args))
    except (EvalError, TaskInvalid) as refused:
        sys.stderr.write(f"{refused}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = ["SUITE_ROOT", "main"]
