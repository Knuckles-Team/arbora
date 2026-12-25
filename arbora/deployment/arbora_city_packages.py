"""The packages of the base connectors, fetched once at exact digests (ARBORA-DEPLOY-R019.15).

The lock file names what arbora does not install itself: each package, its version and the
digest of each of its wheels. Nothing is resolved here. The packages go into a folder of the
user's cache that is named after the lock file, and only the base connector processes get
that folder on their path.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import httpx
from filelock import FileLock
from packaging.requirements import Requirement
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from arbora.fleet.release_record import PACKAGE_INDEX

LOCK_PATH = Path(__file__).with_name("arbora_city_packages.json")
LOCK_VERSION = 1
_READ_TIMEOUT_S = 60.0
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


class PackagesUnavailable(RuntimeError):
    """The packages can not be fetched now; the run starts without the base connectors."""

    code = "ARBORA_CITY_PACKAGES_UNAVAILABLE"

    def __init__(self, detail: str) -> None:
        super().__init__(f"{self.code}: {detail}")
        self.detail = detail


class PackagesRefused(PackagesUnavailable):
    """A package is not the one the lock file names, or does not fit; nothing is used."""

    code = "ARBORA_CITY_PACKAGES_REFUSED"


@dataclass(frozen=True, slots=True)
class LockedWheel:
    """The one wheel of a locked package that fits this interpreter."""

    name: str
    version: str
    filename: str
    sha256: str
    size: int


def _fitting(package: Mapping[str, Any]) -> LockedWheel:
    order = {tag: rank for rank, tag in enumerate(sys_tags())}
    ranked = []
    for wheel in package["wheels"]:
        ranks = [
            order[t] for t in parse_wheel_filename(wheel["filename"])[3] if t in order
        ]
        if ranks:
            ranked.append((min(ranks), wheel))
    if not ranked:
        raise PackagesRefused(
            f"{package['name']} {package['version']} has no wheel for this Python"
        )
    best = min(ranked, key=lambda item: item[0])[1]
    return LockedWheel(
        package["name"],
        package["version"],
        best["filename"],
        best["sha256"],
        int(best["size"]),
    )


def _lock(path: Path) -> tuple[str, list[LockedWheel]]:
    """The digest of the lock file and its wheels for this interpreter."""
    try:
        text = path.read_bytes()
        document = json.loads(text)
        if document["version"] != LOCK_VERSION:
            raise ValueError("version")
        wheels = [_fitting(package) for package in document["packages"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PackagesRefused("the lock file of the packages is not readable") from exc
    tag = f"{sys.implementation.cache_tag}-{next(iter(sys_tags())).platform}"
    return hashlib.sha256(text + tag.encode()).hexdigest()[:24], wheels


def _allowed(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" or (
        parts.scheme == "http" and parts.hostname in _LOOPBACK
    )


def _address(http: httpx.Client, index: str, wheel: LockedWheel) -> str:
    answer = http.get(f"{index.rstrip('/')}/{wheel.name}/{wheel.version}/json")
    answer.raise_for_status()
    for file in answer.json().get("urls") or ():
        if (file.get("digests") or {}).get("sha256") == wheel.sha256:
            url = str(file.get("url"))
            if _allowed(url):
                return url
    raise PackagesRefused(
        f"the index has no {wheel.name} {wheel.version} with the locked digest"
    )


def _download(http: httpx.Client, index: str, wheel: LockedWheel, target: Path) -> None:
    digest, size = hashlib.sha256(), 0
    with http.stream("GET", _address(http, index, wheel)) as answer:
        answer.raise_for_status()
        with target.open("wb") as out:
            for chunk in answer.iter_bytes():
                size += len(chunk)
                if size > wheel.size:
                    break
                digest.update(chunk)
                out.write(chunk)
    if size != wheel.size or digest.hexdigest() != wheel.sha256:
        raise PackagesRefused(f"{wheel.name} {wheel.version} has another digest")


def _place(member: str) -> PurePosixPath | None:
    """Where a member of a wheel goes, or ``None`` for a file that only an installer uses."""
    path = PurePosixPath(member)
    if path.is_absolute() or ".." in path.parts or "\\" in member:
        raise PackagesRefused("a wheel names a file outside its folder")
    if not path.parts[0].endswith(".data"):
        return path
    if len(path.parts) > 2 and path.parts[1] in {"purelib", "platlib"}:
        return PurePosixPath(*path.parts[2:])
    return None


def _unpack(wheel: Path, folder: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        for member in archive.infolist():
            place = None if member.is_dir() else _place(member.filename)
            if place is None:
                continue
            target = folder / place
            if target.exists():
                raise PackagesRefused(f"two packages hold {place}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as out:
                shutil.copyfileobj(source, out)


def _version(name: str, folder: Path) -> str | None:
    """The version the connector process will find: the folder first, then arbora's own."""
    for found in metadata.distributions(path=[str(folder), *sys.path]):
        if canonicalize_name(found.name or "") == canonicalize_name(name):
            return found.version
    return None


def _conflicts(folder: Path) -> Iterable[str]:
    """Each requirement of a fetched package that the installed versions do not meet."""
    for package in metadata.distributions(path=[str(folder)]):
        for line in package.requires or ():
            need = Requirement(line)
            if need.marker and not need.marker.evaluate({"extra": ""}):
                continue
            found = _version(need.name, folder)
            if found is None or not need.specifier.contains(found, prereleases=True):
                yield f"{package.name} needs {need.name}{need.specifier}, found {found}"


def _fill(folder: Path, wheels: list[LockedWheel], index: str) -> None:
    downloads = folder.parent / "wheels"
    downloads.mkdir()
    try:
        with httpx.Client(timeout=_READ_TIMEOUT_S, follow_redirects=False) as http:
            for wheel in wheels:
                target = downloads / wheel.filename
                _download(http, index, wheel, target)
                _unpack(target, folder)
    except (httpx.HTTPError, OSError, zipfile.BadZipFile, ValueError) as exc:
        raise PackagesUnavailable(
            f"{wheel.name} {wheel.version}: {type(exc).__name__}"
        ) from exc
    conflicts = sorted(_conflicts(folder))
    if conflicts:
        raise PackagesRefused("; ".join(conflicts))


def _cache_root() -> Path:
    import platformdirs

    return Path(platformdirs.user_cache_dir("arbora")) / "arbora-city-packages"


def ensure_packages(
    index: str | None = None, *, lock: Path = LOCK_PATH, cache: Path | None = None
) -> Path:
    """The folder with the locked packages; the first start fetches them and says so.

    :class:`PackagesUnavailable` when the index does not answer; :class:`PackagesRefused`
    when a package is not the locked one or does not fit the installed arbora.
    """
    name, wheels = _lock(lock)
    root = cache or _cache_root()
    folder = root / name
    if folder.is_dir():
        return folder
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(root / f"{name}.lock"):
        if folder.is_dir():
            return folder
        megabytes = sum(wheel.size for wheel in wheels) / 1_000_000
        listed = ", ".join(f"{wheel.name} {wheel.version}" for wheel in wheels)
        print(
            f"first start: fetching {len(wheels)} packages, {megabytes:.1f} MB,"
            f" for the base connectors: {listed}",
            file=sys.stderr,
            flush=True,
        )
        with tempfile.TemporaryDirectory(dir=root, prefix="new-") as made:
            filling = Path(made) / "site"
            filling.mkdir()
            _fill(filling, wheels, index or PACKAGE_INDEX)
            os.replace(filling, folder)
    return folder


__all__ = ["LOCK_PATH", "PackagesRefused", "PackagesUnavailable", "ensure_packages"]
