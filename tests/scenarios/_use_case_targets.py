"""What each step of a use case has to reach (ARBORA-ACCEPTANCE-R007).

A step is done when a call with the target that the case names came to its system. Each
rule compares every argument of such a call, and refuses one that it does not know. One
step can need more than one call, for example when it reads each of two runs.

``_use_case_reads`` has the rules of the steps that read, and ``_use_case_acts`` those of
the steps that change something. The person who approves uses the latter as well.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from tests.scenarios._use_case_acts import acts
from tests.scenarios._use_case_reads import reads
from tests.scenarios._use_case_systems import Systems

__all__ = ["Rule", "needs"]

#: Whether a call with these arguments has the target of the step.
Rule = Callable[[Mapping[str, Any]], bool]


def needs(case_id: str, s: Systems) -> dict[str, list[Rule]]:
    """The calls that each step of the case needs, by the id of the step."""
    return {**reads(case_id, s), **acts(case_id, s)}
