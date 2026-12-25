#!/usr/bin/env python3
"""Write the lock file of the packages that the base connectors of arbora-city need.

``arbora/deployment/arbora_city_packages.json`` names each package that arbora does not
install itself, with the digest of each of its wheels (ARBORA-DEPLOY-R019.15). Run this
when an entry of ``base`` in the fleet profile changes its version::

    python scripts/lock_arbora_city_packages.py

``--index`` and ``--find-links`` lock packages that are not published yet, from a local
index. The result of such a run is for a test and is never committed.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import urllib.request
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename

from arbora.deployment.arbora_city_fleet import load_arbora_city_profile
from arbora.deployment.arbora_city_packages import LOCK_PATH, LOCK_VERSION
from arbora.fleet.release_record import PACKAGE_INDEX

ROOT = Path(__file__).resolve().parents[1]
#: The versions arbora supports; the oldest one decides what is resolved.
PYTHONS = ("312", "313", "314")


def resolve(requirements: Iterable[str], options: list[str]) -> dict[str, str]:
    """Name and version of each package that the requirements bring."""
    listed = subprocess.run(  # nosec B603 B607 - fixed argv, no shell
        ["uv", "pip", "compile", "--quiet", "--no-header", "--no-annotate"]
        + ["--python-version", f"3.{PYTHONS[0][1:]}", *options, "-"],
        input="\n".join([f"arbora @ {ROOT.as_uri()}", *requirements]),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    found = {}
    for line in listed.splitlines():
        need = Requirement(line)
        pins = [pin.version for pin in need.specifier]
        found[canonicalize_name(need.name)] = pins[0] if pins else ""
    return found


def fits(filename: str) -> bool:
    """Whether a supported Python can load the wheel."""
    return any(
        tag.interpreter.startswith("py")
        or tag.abi == "abi3"
        or tag.abi in {f"cp{python}" for python in PYTHONS}
        for tag in parse_wheel_filename(filename)[3]
    )


def locked(name: str, version: str, answer: Mapping[str, Any]) -> dict[str, Any]:
    """The lock entry of one package from what the index says about its release."""
    wheels = [
        {
            "filename": file["filename"],
            "sha256": file["digests"]["sha256"],
            "size": file["size"],
        }
        for file in answer["urls"]
        if file["packagetype"] == "bdist_wheel"
        and not file["yanked"]
        and fits(file["filename"])
    ]
    if not wheels:
        raise SystemExit(f"{name} {version} has no wheel for a supported Python")
    wheels.sort(key=lambda wheel: wheel["filename"])
    return {"name": name, "version": version, "wheels": wheels}


def _release(index: str, name: str, version: str) -> dict[str, Any]:
    address = f"{index.rstrip('/')}/{name}/{version}/json"
    with urllib.request.urlopen(address, timeout=60) as answer:  # nosec B310
        return dict(json.load(answer))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--index", default=PACKAGE_INDEX)
    parser.add_argument("--find-links", action="append", default=[])
    parser.add_argument("--override")
    parser.add_argument("--output", type=Path, default=LOCK_PATH)
    given = parser.parse_args(argv)
    options = [part for link in given.find_links for part in ("--find-links", link)]
    options += ["--override", given.override] if given.override else []
    base = [f"{e.package}=={e.version}" for e in load_arbora_city_profile().base]
    own, together = resolve([], options), resolve(base, options)
    packages = [
        locked(name, version, _release(given.index, name, version))
        for name, version in sorted(together.items())
        if name not in own
    ]
    document = {"version": LOCK_VERSION, "packages": packages}
    given.output.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    print(f"{len(packages)} packages in {given.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
