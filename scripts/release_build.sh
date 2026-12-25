#!/usr/bin/env bash
# Build the release wheel and sdist from one commit, never from the working tree, and prove the build twice.
# Usage: scripts/release_build.sh <commit> <out-dir>
# The commit is exported with `git archive`; the shared reproducible-build step (pipelines-hook) copies it twice,
# bundles the city coverage manifest, prepares what a start only reads, builds the finished pack of arbora's content, builds the wheel and the sdist in each copy, normalizes the sdist and
# refuses unless both builds are byte-identical.
set -euo pipefail
commit="${1:?commit}"
out="${2:?out-dir}"
repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
sha="$(git -C "$repo" rev-parse --verify "${commit}^{commit}")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git -C "$repo" archive "$sha" | tar -x -C "$work"
pipelines-hook reproducible-build build --source "$work" --out "$out" --command \
  'python3 scripts/bundle_city_coverage.py && uv run --frozen --no-dev python scripts/prepare_start.py && uv run --frozen --no-dev connector-release-pack . --content && uv build --wheel --sdist --out-dir {out}'
echo "built from $sha"
