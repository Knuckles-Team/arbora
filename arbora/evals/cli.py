"""``arbora-evals``: coverage, run, replay and report (ARBORA-FLEET-R093.2, R094)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

DEFAULT_ROOT = Path("evals") / "mcp-first-try"


def _known_ops() -> set[str]:
    from arbora.api.ops.registry_factory import get_registry

    return {str(op.id) for op in get_registry()}


def _baseline(path: str | None):  # type: ignore[no-untyped-def]
    from arbora.evals.report import Report

    if not path:
        return None
    return Report.model_validate_json(Path(path).read_text(encoding="utf-8"))


def _coverage(root: Path) -> int:
    from arbora.api.ops.registry_factory import get_registry
    from arbora.evals.coverage import (
        EvalCoverageIncomplete,
        check_coverage,
        load_exemptions,
        registry_families,
    )
    from arbora.evals.tasks import load_suite

    suite = load_suite(root)
    exempt = load_exemptions(root / "exempt.yaml")
    try:
        check_coverage(registry_families(get_registry()), suite, exempt)
    except EvalCoverageIncomplete as refused:
        print(str(refused), file=sys.stderr)
        return 1
    print(json.dumps({"tasks": len(suite.tasks), "exempt": len(exempt)}))
    return 0


def _replay(root: Path, directory: Path, baseline: str | None, out: str | None) -> int:
    from arbora.evals.replay import EvalTranscriptStale, replay_bytes
    from arbora.evals.tasks import load_suite

    try:
        body = replay_bytes(
            directory, load_suite(root), _known_ops(), baseline=_baseline(baseline)
        )
    except EvalTranscriptStale as stale:
        print(str(stale), file=sys.stderr)
        return 1
    if out:
        Path(out).write_bytes(body)
    else:
        sys.stdout.write(body.decode("utf-8"))
    return 0


def _health(path: str) -> dict[str, object]:
    """The sandbox health the ``arbora-sandbox up`` summary carries."""
    summary = json.loads(Path(path).read_text(encoding="utf-8"))
    health = summary.get("health", summary) if isinstance(summary, dict) else {}
    return health if isinstance(health, dict) else {}


def _run(args: argparse.Namespace) -> int:
    from arbora.evals.adapters import ChatCompletionsModel, McpDoor
    from arbora.evals.profile import load_profile
    from arbora.evals.report import render_report
    from arbora.evals.run import run_suite
    from arbora.evals.tasks import load_suite

    root = Path(args.root)
    run = asyncio.run(
        run_suite(
            load_profile(root, args.profile),
            load_suite(root),
            read_health=lambda: _health(args.health),
            make_door=lambda: McpDoor(args.door),
            make_model=lambda profile, endpoint: ChatCompletionsModel(
                profile, endpoint
            ),
            known_ops=_known_ops(),
            engine_version=args.engine_version,
            record_dir=Path(args.record) if args.record else None,
            baseline=_baseline(args.baseline),
        )
    )
    if run.report is None:
        print(f"{run.refusal}: the run is {run.state.value}", file=sys.stderr)
        return 1
    body = render_report(run.report)
    if args.out:
        Path(args.out).write_bytes(body)
    else:
        sys.stdout.write(body.decode("utf-8"))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="arbora-evals")
    parser.add_argument("--root", default=str(DEFAULT_ROOT))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("coverage")
    run = sub.add_parser("run")
    run.add_argument("--profile", default="reference")
    run.add_argument("--door", required=True)
    run.add_argument("--health", required=True, help="the arbora-sandbox up summary")
    run.add_argument("--engine-version", default="unknown")
    run.add_argument("--record")
    run.add_argument("--baseline")
    run.add_argument("--out")
    for name in ("replay", "report"):
        replay = sub.add_parser(name)
        replay.add_argument("directory")
        replay.add_argument("--baseline")
        replay.add_argument("--out")
    args = parser.parse_args(argv)
    if args.command == "coverage":
        return _coverage(Path(args.root))
    if args.command == "run":
        return _run(args)
    return _replay(Path(args.root), Path(args.directory), args.baseline, args.out)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
