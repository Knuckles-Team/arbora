#!/usr/bin/env python
"""Bundle the use-case catalogue at build time from its pinned version.

ARBORA-FLEET-R099.5: arbora's build fetches the catalogue from its published
source (the organisation catalogue repository) at the version pinned in
``arbora/usecase/catalogue-pin.json`` and bundles it into the package. No
generated copy is committed: the bundle lands under ``arbora/usecase/data/``
(gitignored) and the wheel's package-data glob ships it.

Every question is validated against the provider's own
``contracts/usecase-question.schema.json`` (ORG-CATALOGUE-R012.3) as fetched
at the pin — a catalogue that fails that validation fails the build with
``CATALOGUE_INVALID``, and a pin whose version has not published the contract
fails the same way, by name. The release workflow's build job runs this before
``uv build``; run it by hand after bumping the pin.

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

from pydantic import ValidationError

from arbora.usecase.catalogue import BUNDLE_SCHEMA, UsecaseQuestion

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASE_URL = "https://raw.githubusercontent.com"
_QUESTION_BLOCK_RE = re.compile(r"```json\s*\n(.*?)```", re.S)


def _fail(code: str, detail: str) -> None:
    print(f"{code}: {detail}", file=sys.stderr)
    raise SystemExit(1)


def _load_pin(path: Path) -> dict[str, Any]:
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail("CATALOGUE_INVALID", f"the pin {path} is not readable JSON: {exc}")
    if not isinstance(pin, dict) or pin.get("pin_schema") != (
        "knuckles-ecosystem/usecase-catalogue/pin-v1"
    ):
        _fail("CATALOGUE_INVALID", f"{path} is not a use-case catalogue pin-v1")
    ref = str(pin.get("ref") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", ref):
        _fail(
            "CATALOGUE_INVALID",
            f"the pin's ref {ref!r} is not a full commit SHA — pin a version",
        )
    for key in ("repository", "question_schema_path", "questions_path", "bundle_path"):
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
        status = exc.response.status_code
        _fail(
            "CATALOGUE_INVALID",
            f"{url} answered HTTP {status} — the pinned version does not "
            f"publish {path}; bump the pin when the provider ships it",
        )
    except (httpx.HTTPError, OSError) as exc:
        _fail("CATALOGUE_INVALID", f"{url} could not be read: {exc}")
    raise AssertionError("unreachable")


def parse_questions(markdown: str) -> list[dict[str, Any]]:
    """The machine-readable blocks of the catalogue's questions document."""
    blocks: list[dict[str, Any]] = []
    for match in _QUESTION_BLOCK_RE.finditer(markdown):
        try:
            entry = json.loads(match.group(1))
        except ValueError as exc:
            _fail("CATALOGUE_INVALID", f"a question block is not JSON: {exc}")
        if not isinstance(entry, dict):
            _fail("CATALOGUE_INVALID", "a question block is not a JSON object")
        blocks.append(entry)
    if not blocks:
        _fail("CATALOGUE_INVALID", "the questions document holds no question block")
    return blocks


def bundle(
    *, pin_path: Path, out_path: Path | None = None, base_url: str = DEFAULT_BASE_URL
) -> Path:
    """Fetch, validate and write the bundle; return where it landed."""
    pin = _load_pin(pin_path)
    schema_text = fetch(base_url, pin, str(pin["question_schema_path"]))
    try:
        question_schema = json.loads(schema_text)
    except ValueError as exc:
        _fail("CATALOGUE_INVALID", f"the question schema is not JSON: {exc}")
    questions_text = fetch(base_url, pin, str(pin["questions_path"]))
    questions = parse_questions(questions_text)

    from jsonschema import Draft202012Validator, SchemaError

    try:
        Draft202012Validator.check_schema(question_schema)
        validator = Draft202012Validator(question_schema)
    except (SchemaError, TypeError, ValueError) as exc:
        _fail("CATALOGUE_INVALID", f"the pinned question schema is invalid: {exc}")
    for entry in questions:
        question_id = entry.get("id")
        errors = sorted(
            validator.iter_errors(entry), key=lambda error: list(error.path)
        )
        if errors:
            first = errors[0]
            location = "/".join(str(part) for part in first.path) or "<root>"
            _fail(
                "CATALOGUE_INVALID",
                f"question {question_id!r} at {location}: {first.message} "
                "(ORG-CATALOGUE-R012.3)",
            )
        try:
            UsecaseQuestion.model_validate(entry)
        except ValidationError as exc:
            _fail("CATALOGUE_INVALID", f"question {question_id!r}: {exc}")

    target = out_path or REPO_ROOT / str(pin["bundle_path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "bundle_schema": BUNDLE_SCHEMA,
        "upstream": {
            "repository": pin["repository"],
            "ref": pin["ref"],
            "question_schema_path": pin["question_schema_path"],
            "questions_path": pin["questions_path"],
        },
        "question_schema": question_schema,
        "questions": questions,
    }
    target.write_text(
        json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(
        f"bundled {len(questions)} questions from {pin['repository']}@{pin['ref'][:12]}"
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
