#!/usr/bin/env bash
# Repository-local pre-commit hooks that need prerequisites a fresh clone may
# lack (the synced test environment that scripts/bootstrap.sh provisions; every
# dependency installs from PyPI, so no sibling source checkout is needed).
#
#   scripts/local_hook.sh pytest [pytest args...]   full test suite
#   scripts/local_hook.sh mypy-env                  mypy against the locked environment
#   scripts/local_hook.sh dependency-readiness      release-tag index readiness
#
# A missing prerequisite prints "SKIPPED (<gate>): <reason>" and exits 0
# locally; with $CI set it prints "<gate>: CANNOT RUN: <reason>" and exits 2,
# so hosted CI never passes a gate that did not run.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

gate="${1:-}"
shift || true

unavailable() {
  case "${CI:-}" in
    "" | 0 | false | no)
      echo "SKIPPED ($gate): $1; run ${2:-scripts/bootstrap.sh}" >&2
      exit 0
      ;;
    *)
      echo "$gate: CANNOT RUN: $1" >&2
      exit 2
      ;;
  esac
}

require_synced_env() {
  [ -x .venv/bin/python ] || unavailable "the locked test environment (.venv) is not synced"
}

case "$gate" in
  mypy-env)
    require_synced_env
    exec uv run --no-sync mypy arbora tests
    ;;
  pytest)
    require_synced_env
    # The published medulla wheel carries the numeric kernel.
    .venv/bin/python -c "import medulla.numeric" 2>/dev/null \
      || unavailable "the locked medulla wheel is not installed"
    # The full suite (no explicit paths) runs in two steps. The light tests run
    # on six xdist workers: about 3.5 minutes instead of 14 on a ten-core
    # runner, inside the pull-request cap. Then the modules that boot a full
    # engine stack (marker heavy_engine) run serially, one engine at a time and
    # never under xdist, because several engines starting together slow each
    # other past the 180 s readiness bound. CI and the local gate share this
    # one wiring (ARBORA-RELEASE-R001.5).
    if [ "$#" -eq 0 ]; then
      uv run --no-sync python -m pytest -n 6 -m "not heavy_engine"
      exec uv run --no-sync python -m pytest -n 0 -m heavy_engine
    fi
    exec uv run --no-sync python -m pytest "$@"
    ;;
  dependency-readiness)
    source=""
    for candidate in .uv-workspace-siblings/repository-manager ../repository-manager; do
      if [ -e "$candidate/pyproject.toml" ]; then
        source="$candidate"
        break
      fi
    done
    [ -n "$source" ] || unavailable "no repository-manager checkout at .uv-workspace-siblings/repository-manager or ../repository-manager"
    # --no-sources: the readiness tool's own meristem requirement
    # resolves from PyPI, never from a sibling source path it declares.
    exec uv run --no-project --no-sources --python 3.14 --prerelease=allow --with "$source" \
      python -m repository_manager.dependency_readiness .
    ;;
  *)
    echo "usage: scripts/local_hook.sh {mypy-env|pytest|dependency-readiness} [args...]" >&2
    exit 2
    ;;
esac
