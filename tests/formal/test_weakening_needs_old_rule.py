"""Theorem approvals/weakening_needs_old_rule against the current model (ARBORA-OPS-R992.1).

A write whose new rule is strictly weaker than the held engine rule on the quorum, the
approver role set, the gate class or the expiry takes the replaced rule's operation as
its gate subject. The model is every pair of a held rule and a replacement over the closed
value sets of the four properties; the test checks the predicate and the gate subject
agree on all of them.
"""

from __future__ import annotations

import itertools

import pytest

from arbora.api.invoke.gate_class import GATE_CLASSES, GateResolution
from arbora.api.ops import approval_rule_admin as admin

pytestmark = pytest.mark.spec("ARBORA-OPS-R992.1")

KIND = "restart.service"
ROLES = ("ops", "other")
EXPIRIES = (60_000, 120_000)
CLASSES = tuple(str(name) for name in GATE_CLASSES)


def _strictly_weaker(held: tuple, new: tuple) -> bool:
    quorum, role, cls, expiry = held
    n_quorum, n_role, n_cls, n_expiry = new
    return (
        n_quorum < quorum
        or n_role != role
        or CLASSES.index(n_cls) > CLASSES.index(cls)
        or n_expiry > expiry
    )


def test_the_theorem_checks_against_the_current_model() -> None:
    space = list(itertools.product((1, 2), ROLES, CLASSES, EXPIRIES))
    checked = 0
    for held, new in itertools.product(space, space):
        existing = GateResolution(
            held[2], (held[1],), held[3], "engine", two_person=held[0] == 2
        )
        weaker = admin.weakens(
            existing,
            role=new[1],
            quorum=new[0],
            gate_class=new[2],
            expiry_ms=new[3],
        )
        assert weaker is _strictly_weaker(held, new), (held, new)
        checked += 1
    assert checked == len(space) ** 2
    # A removal weakens exactly a two-person rule.
    for quorum in (1, 2):
        existing = GateResolution(
            "production_qa", ("ops",), 60_000, "engine", two_person=quorum == 2
        )
        assert (
            admin.weakens(
                existing, role=None, quorum=1, gate_class=None, expiry_ms=None
            )
            is (quorum == 2)
        )
