#!/usr/bin/env python
"""Bundle the arbora-city coverage manifest at build time from its pinned version.

ARBORA-DEPLOY-R019.8: the sandbox proves the fixture fleet covers the city by
reading the city's coverage manifest (``./mapping/coverage.json`` of the arbora-city
package). The build fetches that package at the version pinned in
``arbora/deployment/city-coverage-pin.json``, checks the archive against the integrity
the registry publishes and the manifest against the pinned sha256, and bundles the
manifest under ``arbora/deployment/data/`` (gitignored); the wheel's package-data glob
ships it. No generated copy is committed, and a pip-installed arbora never needs npm.

Usage:
    uv run python scripts/bundle_city_coverage.py [--pin PATH] [--out PATH]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import sys
import tarfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PIN_SCHEMA = "arbora/city-coverage/pin-v1"
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024


def _fail(detail: str) -> None:
    print(f"CITY_COVERAGE_INVALID: {detail}", file=sys.stderr)
    raise SystemExit(1)


def load_pin(path: Path) -> dict[str, Any]:
    """The pin file, checked for its schema and the fields the build needs."""
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail(f"the pin {path} is not readable JSON: {exc}")
    if not isinstance(pin, dict) or pin.get("pin_schema") != PIN_SCHEMA:
        _fail(f"{path} is not a {PIN_SCHEMA} pin")
    if not re.fullmatch(r"[0-9a-f]{64}", str(pin.get("coverage_sha256") or "")):
        _fail("the pin's coverage_sha256 is not a sha256 digest")
    for key in ("package", "version", "registry", "archive_member", "bundle_path"):
        if not str(pin.get(key) or "").strip():
            _fail(f"the pin does not name {key}")
    return pin


def _get(url: str, *, as_bytes: bool) -> Any:
    import httpx

    try:
        response = httpx.get(url, timeout=60.0, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        _fail(f"{url} could not be read: {type(exc).__name__}")
    return response.content if as_bytes else response.json()


def _archive(pin: dict[str, Any]) -> bytes:
    """The pinned package archive, its integrity checked against the registry's own record."""
    package = str(pin["package"]).replace("/", "%2f")
    version = _get(
        f"{str(pin['registry']).rstrip('/')}/{package}/{pin['version']}", as_bytes=False
    )
    dist = version.get("dist") if isinstance(version, dict) else None
    if (
        not isinstance(dist, dict)
        or not dist.get("tarball")
        or not dist.get("integrity")
    ):
        _fail(f"the registry does not publish {pin['package']}@{pin['version']}")
    data = _get(str(dist["tarball"]), as_bytes=True)
    if len(data) > MAX_ARCHIVE_BYTES:
        _fail("the package archive is larger than expected")
    algorithm, _, expected = str(dist["integrity"]).partition("-")
    if algorithm not in {"sha512", "sha384", "sha256"}:
        _fail(f"the registry integrity uses an unknown algorithm: {algorithm}")
    actual = base64.b64encode(hashlib.new(algorithm, data).digest()).decode()
    if actual != expected:
        _fail("the package archive does not match the integrity the registry published")
    return data


def _member(archive: bytes, name: str) -> bytes:
    """The one named file of a package archive."""
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            handle = tar.extractfile(name)
            if handle is None:
                _fail(f"the package archive holds no {name}")
            return handle.read(MAX_ARCHIVE_BYTES)
    except (KeyError, tarfile.TarError, OSError):
        _fail(f"the package archive holds no readable {name}")
    raise AssertionError("unreachable")


def bundle(
    *, pin_path: Path, out_path: Path | None = None, archive: bytes | None = None
) -> Path:
    """Fetch (or take ``archive``), verify and write the bundle; return where it landed."""
    pin = load_pin(pin_path)
    content = _member(
        archive if archive is not None else _archive(pin), str(pin["archive_member"])
    )
    actual = hashlib.sha256(content).hexdigest()
    if actual != pin["coverage_sha256"]:
        _fail(
            f"the packaged manifest has digest {actual}, the pin says {pin['coverage_sha256']}"
        )
    try:
        json.loads(content)
    except ValueError:
        _fail("the packaged manifest is not JSON")
    target = out_path or REPO_ROOT / str(pin["bundle_path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    print(f"bundled the city coverage of {pin['package']}@{pin['version']}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--pin",
        type=Path,
        default=REPO_ROOT / "arbora/deployment/city-coverage-pin.json",
    )
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    bundle(pin_path=args.pin, out_path=args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
