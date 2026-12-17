#!/usr/bin/env python
"""Bundle the use-case catalogue at build time from its pinned version.

ARBORA-FLEET-R099.5: arbora's build fetches the catalogue from the page that
publishes it, at the version pinned in ``arbora/usecase/catalogue-pin.json``,
and bundles it into the package. No generated copy is committed: the bundle
lands under ``arbora/usecase/data/`` (gitignored) and the wheel's package-data
glob ships it.

The page publishes one versioned document (``usecase-catalogue/2``) and the JSON
Schema that describes it. The document is validated against that schema as
fetched at the pin, then cross-checked (step graph, approvals, connector and
agent references), and arbora's own agents are checked against it from this side
(ARBORA-FLEET-R099.4, R102): a built-in agent no case names, or a case that names
an arbora agent that does not exist, fails the build with ``CATALOGUE_INVALID``.
A pin whose version has not published the contract fails the same way, by name.
The release workflow's build job runs this before ``uv build``.

Usage:
    uv run python scripts/bundle_usecase_catalogue.py [--pin PATH] [--out PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from arbora.usecase.catalogue import (
    BUNDLE_SCHEMA,
    CatalogueInvalidError,
    catalogue_from_document,
    uncovered_builtin_agents,
    unknown_arbora_agents,
    validate_document,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASE_URL = "https://raw.githubusercontent.com"


def _fail(code: str, detail: str) -> None:
    print(f"{code}: {detail}", file=sys.stderr)
    raise SystemExit(1)


def _load_pin(path: Path) -> dict[str, Any]:
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail("CATALOGUE_INVALID", f"the pin {path} is not readable JSON: {exc}")
    if not isinstance(pin, dict) or pin.get("pin_schema") != (
        "knuckles-ecosystem/usecase-catalogue/pin-v2"
    ):
        _fail("CATALOGUE_INVALID", f"{path} is not a use-case catalogue pin-v2")
    ref = str(pin.get("ref") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", ref):
        _fail(
            "CATALOGUE_INVALID",
            f"the pin's ref {ref!r} is not a full commit SHA; pin a version",
        )
    for key in ("repository", "catalogue_path", "schema_path", "bundle_path"):
        if not str(pin.get(key) or "").strip():
            _fail("CATALOGUE_INVALID", f"the pin does not name {key}")
    return pin


def fetch(base_url: str, pin: dict[str, Any], path: str) -> str:
    """One file of the pinned version, read over HTTPS."""
    import httpx

    url = f"{base_url}/{pin['repository']}/{pin['ref']}/{path}"
    try:
        response = httpx.get(url, timeout=30.0, follow_redirects=True)
        response.raise_for_status()
        return response.text
    except httpx.HTTPStatusError as exc:
        _fail(
            "CATALOGUE_INVALID",
            f"{url} answered HTTP {exc.response.status_code}; the pinned version "
            f"does not publish {path}; bump the pin when the page ships it",
        )
    except (httpx.HTTPError, OSError) as exc:
        _fail("CATALOGUE_INVALID", f"{url} could not be read: {exc}")
    raise AssertionError("unreachable")


def _json(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as exc:
        _fail("CATALOGUE_INVALID", f"the {what} is not JSON: {exc}")
    raise AssertionError("unreachable")


def bundle(
    *,
    pin_path: Path,
    out_path: Path | None = None,
    base_url: str = DEFAULT_BASE_URL,
    prompts_dir: Path | None = None,
) -> Path:
    """Fetch, validate and write the bundle; return where it landed."""
    pin = _load_pin(pin_path)
    schema = _json(fetch(base_url, pin, str(pin["schema_path"])), "catalogue schema")
    document = _json(fetch(base_url, pin, str(pin["catalogue_path"])), "catalogue")
    upstream = {
        k: pin[k] for k in ("repository", "ref", "catalogue_path", "schema_path")
    }
    try:
        validate_document(document, schema)
        catalogue = catalogue_from_document(document, upstream=upstream)
    except CatalogueInvalidError as exc:
        _fail(exc.code, exc.detail)
    uncovered = uncovered_builtin_agents(catalogue, prompts_dir)
    if uncovered:
        _fail(
            "CATALOGUE_INVALID",
            f"built-in agents with no use case: {', '.join(uncovered)}",
        )
    unknown = unknown_arbora_agents(catalogue, prompts_dir)
    if unknown:
        _fail(
            "CATALOGUE_INVALID",
            "use cases name arbora agents that do not exist: "
            + ", ".join(f"{case} -> {agent}" for case, agent in unknown),
        )
    target = out_path or REPO_ROOT / str(pin["bundle_path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "bundle_schema": BUNDLE_SCHEMA,
                "upstream": upstream,
                "catalogue_schema": schema,
                "catalogue": document,
            },
            indent=1,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        f"bundled {len(catalogue.cases)} use cases from {pin['repository']}@{pin['ref'][:12]}"
    )
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--pin",
        type=Path,
        default=REPO_ROOT / "arbora/usecase/catalogue-pin.json",
        help="the pin file (default: arbora/usecase/catalogue-pin.json)",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="override the bundle output path"
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="raw content base URL (default: raw.githubusercontent.com)",
    )
    args = parser.parse_args(argv)
    bundle(pin_path=args.pin, out_path=args.out, base_url=args.base_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
