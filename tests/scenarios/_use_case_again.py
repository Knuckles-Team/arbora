"""Judge a kept round once more, from its report alone (ARBORA-ACCEPTANCE-R007).

The report holds the seed of the values, what the person said, the record of each run and
the calls that came with their answers. The packs and the catalogue have their digests in
the same report.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from arbora.usecase.catalogue import UsecaseCase
from tests.scenarios._use_case_judge import (
    Approved,
    Asked,
    Judged,
    Ran,
    judge,
    must_name,
)
from tests.scenarios._use_case_orders import changes_something
from tests.scenarios._use_case_parts import split_by
from tests.scenarios._use_case_report import file_digest
from tests.scenarios._use_case_systems import Systems
from tests.scenarios._use_case_targets import needs

__all__ = ["judged_again", "keep"]

#: What a round draws anew, so the next one would write over it.
_DRAWN = ("seed", "orders.json", "service-map.sqlite", "owner-register.sqlite")


def keep(room: Path, name: str) -> dict[str, Any]:
    """Copy what a round worked with into a folder of its own; the digest of each file."""
    folder = room / name
    folder.mkdir()
    for file in _DRAWN:
        shutil.copy2(room / file, folder / file)
    return {"folder": name, "files": {f: file_digest(folder / f) for f in _DRAWN}}


def judged_again(
    told: Mapping[str, Any], cases: Sequence[UsecaseCase], packs: Path
) -> dict[str, Judged]:
    """The verdicts of a round of the report."""
    systems = Systems(told["seed"])
    systems.now = datetime.fromisoformat(told["drawn_at"])
    rans = [_ran(told, case, packs, systems) for case in cases]
    rows = [{**row, "connector": row["server"]} for row in told["arrived"]]
    return judge(rans, rows, changes_something)


def _ran(
    told: Mapping[str, Any], case: UsecaseCase, packs: Path, systems: Systems
) -> Ran:
    held = map(_asked, told["runs"][case.id])
    asked = split_by(told.get("question_only", False))(case, packs)
    done = list(zip(asked, held, strict=True))
    values = must_name(case.id, systems)
    return Ran(case, done, needs(case.id, systems), values, told["told"][case.id])


def _asked(run: Mapping[str, Any]) -> Asked:
    approved = {name: Approved(**yes) for name, yes in run["approved"].items()}
    return Asked(**{**run, "approved": approved})
