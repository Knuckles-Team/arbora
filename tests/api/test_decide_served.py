"""decide.commit served through the real invoke pipeline (ARBORA-OPS-R021.1)."""

from __future__ import annotations

import pytest

from tests.test_served_operation_api import _call, served  # noqa: F401


@pytest.mark.spec("ARBORA-OPS-R021.1")
def test_a_person_without_the_right_commits_nothing(served) -> None:  # noqa: F811
    http, _client = served
    refused = _call(
        http,
        "decide.commit",
        {"request": {"record": {"record_id": "r1"}}},
        **{"Idempotency-Key": "decide-1"},
    )
    assert refused.status_code == 403, refused.text
    assert "SCOPE_REQUIRED" in refused.text
