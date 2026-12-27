"""Why a connection of a coding session ended (ARBORA-ACP-R001.11.17)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.acp.carrier_end import ENDED, last_message, over, watched, why_ended
from arbora.security.people import PersonRefused
from arbora.security.session import SessionExpiredError

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.17")


async def _slept(_seconds: float) -> None:
    """The time of these tests is counted and not waited for."""


async def test_the_person_is_asked_about_again_and_an_outage_ends_nothing() -> None:
    answers: list[Any] = [None, "IDENTITY_UNAVAILABLE", None, "PERSON_REFUSED"]

    async def standing() -> None:
        if code := answers.pop(0):
            raise PersonRefused(code)

    looks: list[float] = []

    def left() -> float:
        looks.append(100.0)
        return looks[-1]

    with pytest.raises(PersonRefused) as end:
        await watched(left, standing, _slept)
    assert (end.value.code, answers) == ("PERSON_REFUSED", [])
    # The sign-in itself is looked at before and after each second.
    assert len(looks) == 8


async def test_a_sign_in_that_was_not_renewed_ends_the_connection() -> None:
    async def standing() -> None:
        raise AssertionError("not asked")

    def left() -> float:
        raise SessionExpiredError("over")

    with pytest.raises(SessionExpiredError):
        await watched(left, standing, _slept)


@pytest.mark.parametrize(
    ("end", "lifetime_over", "reason", "setting"),
    [
        (PersonRefused("TOKEN_SUPERSEDED"), False, "TOKEN_SUPERSEDED", None),
        (SessionExpiredError("secret detail"), False, "sign_in_ended", None),
        (TimeoutError(), True, "limit_reached", "ACP_SESSION_SECONDS"),
        (TimeoutError(), False, "limit_reached", "ACP_SESSION_IDLE_SECONDS"),
        (ConnectionError("secret detail"), False, "connection_closed", None),
    ],
)
def test_the_client_reads_the_reason_and_no_detail(
    end: BaseException, lifetime_over: bool, reason: str, setting: str | None
) -> None:
    said = why_ended(end, lifetime_over=lifetime_over)
    assert (said["reason"], said.get("setting")) == (reason, setting)
    frame = last_message(said).decode()
    assert "secret detail" not in frame
    notice = json.loads(frame.partition("data: ")[2])
    assert (notice["method"], notice["params"], "id" in notice) == (ENDED, said, False)


def test_a_limit_names_its_setting() -> None:
    assert over("queued_bytes")["setting"] == "ACP_QUEUED_BYTES"
