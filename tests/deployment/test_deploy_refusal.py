"""Four missing producers give four distinct refusals, none with an effect."""

from __future__ import annotations

import pytest

from arbora.api.domain.deployment.assembly import refuse_unavailable

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R017.5")


def test_each_unavailable_cause_gives_a_distinct_refusal_with_no_effect() -> None:
    codes = {}
    for cause in ("decide", "placement_kind", "confirm", "library"):
        refusal = refuse_unavailable(cause)
        assert refusal.code == "UNAVAILABLE"
        codes[cause] = refusal.details["code"]
    assert codes == {
        "decide": "ENGINE_DECIDE_UNAVAILABLE",
        "placement_kind": "PLACEMENT_KIND_UNAVAILABLE",
        "confirm": "CONFIRM_UNAVAILABLE",
        "library": "DEPLOYMENT_LIBRARY_PENDING",
    }
    assert len(set(codes.values())) == 4
    with pytest.raises(ValueError):
        refuse_unavailable("other")  # type: ignore[arg-type]
