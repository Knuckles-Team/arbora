"""How many processor cores this process may use now (ARBORA-HOST-R052.1).

The limit is the smaller of the processor affinity and the CPU quota of each control group
above the process. A quota can change while the process runs, so the limit is read again
after some seconds. A quota that can not be read counts as one core. The health report
shows the limit; arbora computes in one process and starts no worker (ARBORA-HOST-R052).
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path, PurePosixPath

__all__ = ["HEALTH_PROBE", "ComputeCapacity", "cores_of_groups"]

HEALTH_PROBE = "compute_capacity"
#: How long a limit that was read counts, in seconds.
READ_AGAIN_S = 5.0
_GROUPS = Path("/sys/fs/cgroup")
_OWN_GROUP = Path("/proc/self/cgroup")


class _Unreadable(Exception):
    """The quota is there and says nothing that can be used."""


def _own_group(text: str) -> PurePosixPath:
    """The control group of this process below the one hierarchy that is read.

    A host that keeps the processor quota in an older hierarchy of its own counts as
    unreadable, and so does a group outside of what the process can see.
    """
    group = None
    for line in text.splitlines():
        hierarchy, controllers, path = line.split(":", 2)
        if hierarchy == "0":
            group = PurePosixPath(path)
        elif "cpu" in controllers.split(","):
            raise _Unreadable
    if group is None or not group.is_absolute() or ".." in group.parts:
        raise _Unreadable
    return group


def _quota(folder: Path) -> int | None:
    """The whole cores that one group allows; ``None`` without a quota."""
    if not folder.is_dir():
        raise _Unreadable
    try:
        quota, period = (folder / "cpu.max").read_text(encoding="ascii").split()
    except FileNotFoundError:
        return None  # the top group, or one that does not limit the processor
    if quota == "max":
        return None
    if int(quota) <= 0 or int(period) <= 0:
        raise _Unreadable
    return max(1, int(quota) // int(period))


def _quotas(root: Path, group: PurePosixPath) -> Iterator[int]:
    below = group.relative_to("/")
    for level in (below, *below.parents):
        found = _quota(root / level)
        if found is not None:
            yield found


def cores_of_groups(own: Path = _OWN_GROUP, root: Path = _GROUPS) -> int | None:
    """The smallest quota of the groups above this process.

    ``None`` when no group has one. One core when a quota can not be read.
    """
    if not sys.platform.startswith("linux"):
        return None  # another system has no control groups
    try:
        group = _own_group(own.read_text(encoding="utf-8"))
        return min(_quotas(root, group), default=None)
    except (OSError, ValueError, _Unreadable):
        return 1


def _cores_of_affinity() -> int:
    """The cores that the scheduler may give this process."""
    read: Callable[[int], set[int]] | None = getattr(os, "sched_getaffinity", None)
    return len(read(0)) if read is not None else os.cpu_count() or 1


class ComputeCapacity:
    """The cores this process may use now, for the health report."""

    def __init__(
        self,
        *,
        affinity: Callable[[], int] = _cores_of_affinity,
        groups: Callable[[], int | None] = cores_of_groups,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._affinity = affinity
        self._groups = groups
        self._clock = clock
        self._lock = threading.Lock()
        self._read_at: float | None = None
        self._parts: Mapping[str, int] = {}

    def _read(self) -> Mapping[str, int]:
        """What each source allows, read again once the last reading is old."""
        with self._lock:
            now = self._clock()
            if self._read_at is None or now - self._read_at >= READ_AGAIN_S:
                quota = self._groups()
                parts = {"affinity": self._affinity()}
                self._parts = parts if quota is None else {**parts, "quota": quota}
                self._read_at = now
            return self._parts

    def probe(self, _session: object = None) -> dict[str, object]:
        """For the health report: the limit and what it follows from."""
        parts = self._read()
        detail = {"cores": max(1, min(parts.values())), "allowed_by": dict(parts)}
        return {"name": HEALTH_PROBE, "status": "ok", "detail": detail}
