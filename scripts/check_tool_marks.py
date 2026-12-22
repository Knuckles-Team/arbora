"""Name the listed tools whose connector now marks them itself (ARBORA-OPS-R918.28).

``arbora/access/rights_tools.py`` lists tools that released connectors call a plain write.
Give this check the tool list of each supported version, one JSON object with ``tool`` and
``destructiveHint`` in a line. It fails for a name that every version marks as destructive:
that name leaves the table.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arbora.access.rights_tools import LISTED


def _lines(paths: Iterable[str]) -> Iterable[Mapping[str, Any]]:
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                yield json.loads(line)


def marked_everywhere(rows: Iterable[Mapping[str, Any]]) -> list[str]:
    """The listed tools that ``rows`` name and always mark as destructive."""
    marks: dict[str, bool] = {}
    for row in rows:
        tool = str(row["tool"])
        marks[tool] = marks.get(tool, True) and row.get("destructiveHint") is True
    return sorted(tool for tool in LISTED if marks.get(tool))


def main(paths: list[str]) -> int:
    if not paths:
        print("usage: check_tool_marks.py <tools.jsonl> ...")
        return 2
    done = marked_everywhere(_lines(paths))
    for tool in done:
        print(f"{tool}: each given version marks it; remove it from the table")
    return 1 if done else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
