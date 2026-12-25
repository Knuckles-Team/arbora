#!/usr/bin/env python
"""Work out at build time what every start would otherwise work out again.

ARBORA-HOST-R010.10: writes ``arbora/_prepared/owner_environment.json`` (gitignored; the
wheel's package data ships it). It names the versions that it was made from; a start with
other versions works the value out itself. The release build runs this before ``uv build``.

Usage:
    uv run python scripts/prepare_start.py
"""

from __future__ import annotations

from arbora.core.environment_manifest import (
    PREPARED_OWNERS,
    owner_rows,
    owner_versions,
)
from arbora.core.prepared import write_prepared


def main() -> None:
    rows = owner_rows()
    path = write_prepared(PREPARED_OWNERS, owner_versions(), rows)
    print(f"{path.name}: {len(rows)} declarations of {owner_versions()}")


if __name__ == "__main__":
    main()
