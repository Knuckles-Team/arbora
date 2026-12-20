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
(ARBORA-FLEET-R099.4, R128): a built-in agent no case names, or a case that names
an arbora agent that does not exist, fails the build with ``CATALOGUE_INVALID``.
A pin whose version has not published the contract fails the same way, by name.
The release workflow's build job runs this before ``uv build``.

Usage:
    uv run python scripts/bundle_usecase_catalogue.py [--pin PATH] [--out PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from arbora.usecase.catalogue import (
    BUNDLE_SCHEMA,
    CatalogueInvalidError,
    catalogue_from_document,
    served_agent_prompts,
    uncovered_builtin_agents,
    unknown_arbora_agents,
    validate_document,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _fail(code: str, detail: str) -> None:
    print(f"{code}: {detail}", file=sys.stderr)
    raise SystemExit(1)


def _pin_fields(pin: dict[str, Any]) -> None:
    for key in ("catalogue_sha256", "schema_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(pin.get(key) or "")):
            _fail(
                "CATALOGUE_INVALID",
                f"the pin's {key} is not a sha256 digest; pin the published content",
            )
    for key in ("site", "catalogue_path", "schema_path", "bundle_path"):
        if not str(pin.get(key) or "").strip():
            _fail("CATALOGUE_INVALID", f"the pin does not name {key}")


def _load_pin(path: Path) -> dict[str, Any]:
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail("CATALOGUE_INVALID", f"the pin {path} is not readable JSON: {exc}")
    if not isinstance(pin, dict) or pin.get("pin_schema") != (
        "knuckles-ecosystem/usecase-catalogue/pin-v3"
    ):
        _fail("CATALOGUE_INVALID", f"{path} is not a use-case catalogue pin-v3")
    _pin_fields(pin)
    return pin


def fetch(site: str, path: str) -> str:
    """One published file of the catalogue's site, read over HTTPS."""
    import httpx

    url = f"{site.rstrip('/')}/{path}"
    try:
        response = httpx.get(url, timeout=30.0, follow_redirects=True)
        response.raise_for_status()
        return response.text
    except httpx.HTTPStatusError as exc:
        _fail(
            "CATALOGUE_INVALID",
            f"{url} answered HTTP {exc.response.status_code}; the site does not "
            f"publish {path} yet",
        )
    except (httpx.HTTPError, OSError) as exc:
        _fail("CATALOGUE_INVALID", f"{url} could not be read: {exc}")
    raise AssertionError("unreachable")


def _verified(text: str, digest: str, what: str) -> str:
    actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if actual != digest:
        _fail(
            "CATALOGUE_INVALID",
            f"the published {what} has digest {actual}, the pin says {digest}",
        )
    return text


def _json(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as exc:
        _fail("CATALOGUE_INVALID", f"the {what} is not JSON: {exc}")
    raise AssertionError("unreachable")


def _published(pin: dict[str, Any], site: str | None) -> tuple[Any, Any]:
    """The schema and the catalogue as published, each checked against its pinned digest."""
    where = site or str(pin["site"])
    schema_text = fetch(where, str(pin["schema_path"]))
    catalogue_text = fetch(where, str(pin["catalogue_path"]))
    schema = _json(
        _verified(schema_text, pin["schema_sha256"], "catalogue schema"),
        "catalogue schema",
    )
    document = _json(
        _verified(catalogue_text, pin["catalogue_sha256"], "catalogue"), "catalogue"
    )
    return schema, document


def bundle(
    *,
    pin_path: Path,
    out_path: Path | None = None,
    site: str | None = None,
    prompts_dir: Path | None = None,
) -> Path:
    """Fetch, validate and write the bundle; return where it landed."""
    pin = _load_pin(pin_path)
    schema, document = _published(pin, site)
    upstream = {
        k: pin[k]
        for k in ("site", "catalogue_sha256", "schema_sha256", "catalogue_path")
    }
    try:
        validate_document(document, schema)
        catalogue = catalogue_from_document(document, upstream=upstream)
    except CatalogueInvalidError as exc:
        _fail(exc.code, exc.detail)
    served_agents = served_agent_prompts(prompts_dir)
    uncovered = uncovered_builtin_agents(catalogue, served_agents)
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
    print(f"bundled {len(catalogue.cases)} use cases from {pin['site']}")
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
        "--site",
        default=None,
        help="serve the catalogue from this site instead of the pinned one",
    )
    args = parser.parse_args(argv)
    bundle(pin_path=args.pin, out_path=args.out, site=args.site)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
