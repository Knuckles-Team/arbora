"""What may be remembered (ARBORA-FLEET-R170.7)."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)

from arbora.core.kept_text import DELETED
from arbora.core.run_sources import current_sources, note_source, run_sources
from arbora.ecosystem.memory_rules import NOTICE, foreign_sources, text_refusal

pytestmark = pytest.mark.spec("ARBORA-FLEET-R170.7")


@pytest.mark.parametrize(
    "text",
    [
        "my password is hunter-22",
        "api_key=abcdef",
        "Mein Passwort lautet hase",
        "the pin: 4711",
        "Bearer abcdefghijklmnop1234",
        "I have diabetes",
        "my salary is 100",
        "Mein Gehalt ist hoch",
        "I live in Springfield",
        "meet me at 48.1371, 11.5753",
    ],
)
def test_a_secret_and_a_protected_topic_are_refused(text: str) -> None:
    refusal = text_refusal(text)
    assert refusal and text not in refusal


def test_a_private_key_is_refused() -> None:
    made = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    assert "secret" in text_refusal(f"keep this: {made.decode()}")


@pytest.mark.parametrize(
    "text",
    ["I like my tea without sugar", "A meeting should end at noon", "Antworte kurz"],
)
def test_a_plain_preference_is_kept(text: str) -> None:
    assert text_refusal(text) == ""


def test_the_sources_of_a_run_decide_by_a_closed_list() -> None:
    names = {"ecosystem.lookup", "memories.recall"}
    assert foreign_sources(names, ()) == []
    # What nobody thought of is foreign.
    assert foreign_sources({*names, "an.operation.of.tomorrow"}, ()) == [
        "an.operation.of.tomorrow"
    ]
    asked = {*names, "connector:bank", "connector:wiki"}
    assert foreign_sources(asked, ()) == ["connector:bank", "connector:wiki"]
    assert foreign_sources(asked, ("wiki",)) == ["connector:bank"]


def test_a_run_answers_for_what_the_runs_below_it_read() -> None:
    note_source("graph.nodes.list", {})  # outside of a run nothing is noted
    assert current_sources() is None
    with run_sources("arbora", "run-1", known=True) as first:
        with run_sources("scout", "run-2", known=True) as second:
            note_source("fleet.call", {"server": "bank"})
        note_source("ecosystem.brief", {})
        assert current_sources() is first
    assert second.names == {"connector:bank"}
    assert first.names == {"connector:bank", "ecosystem.brief"}
    assert current_sources() is None


def test_the_notice_says_what_is_true_of_a_deletion_and_where_the_switch_is() -> None:
    assert DELETED == (
        "Deleted: no search or run finds it any more. "
        "A copy stays in the store's journal file."
    )
    assert DELETED in NOTICE
    for said in ("memories.switch", "administrator", "can miss a word"):
        assert said in NOTICE
