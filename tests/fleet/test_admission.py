"""One table says whether a connector may be used, and what ends a refusal."""

from __future__ import annotations

from dataclasses import fields
from itertools import combinations
from typing import Any

import pytest

from arbora.api.errors import _coverage_details
from arbora.fleet.admission import ADMISSION_ORDER, Admission, Facts, admission

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.47")

#: Each fact against a connector with the state it leads to, the strongest first.
TABLE: tuple[tuple[dict[str, Any], Admission], ...] = (
    ({"unreadable": True}, Admission.UNREADABLE),
    ({"removed": True}, Admission.REMOVED),
    ({"pack_withdrawn": True}, Admission.WITHDRAWN),
    ({"part_withdrawn": True}, Admission.PART_WITHDRAWN),
    ({"damaged": True}, Admission.DAMAGED),
    ({"switched_off": True}, Admission.SWITCHED_OFF),
    ({"release": "RELEASE_DIGEST_MISMATCH"}, Admission.RELEASE_REFUSED),
    ({"missing": ("env://TOKEN",)}, Admission.SETTINGS_MISSING),
    ({"address": "ADDRESS_NOT_ALLOWED"}, Admission.ADDRESS_REFUSED),
    ({"listener_key": "LISTENER_KEY_REFUSED"}, Admission.KEY_REFUSED),
)


def test_the_table_names_every_fact_and_every_state() -> None:
    assert [next(iter(fact)) for fact, _ in TABLE] == [f.name for f in fields(Facts)]
    assert [rule.state for rule in ADMISSION_ORDER] == [state for _, state in TABLE]
    assert {state for _, state in TABLE} | {Admission.ADMITTED} == set(Admission)
    assert admission(Facts()).admitted and admission(Facts()).why == ""


@pytest.mark.parametrize(("fact", "state"), TABLE, ids=lambda item: str(item))
def test_each_fact_alone_refuses_and_names_a_way_out(
    fact: dict[str, Any], state: Admission
) -> None:
    found = admission(Facts(**fact))
    assert found.state is state and not found.admitted
    public = _coverage_details(found.details())
    assert public["reason"] and public["next_step"] == found.next_step != ""
    assert "TOKEN" not in str(public)  # the name of a setting is not for a caller


@pytest.mark.parametrize(("first", "second"), list(combinations(TABLE, 2)))
def test_the_stronger_state_counts_whoever_knows_it(first: Any, second: Any) -> None:
    strong, weak = Facts(**first[0]), Facts(**second[0])
    assert admission(strong | weak).state is first[1]
    assert admission(weak | strong).state is first[1]


def test_the_code_of_a_failed_check_reaches_who_may_know_it() -> None:
    found = admission(Facts(release="RELEASE_DIGEST_MISMATCH"))
    assert found.why.endswith(": RELEASE_DIGEST_MISMATCH")
    public = _coverage_details(found.details())
    assert public["cause"] == "release_digest_mismatch"
    assert public["reason"] == "the_release_of_the_connector_does_not_fit"
