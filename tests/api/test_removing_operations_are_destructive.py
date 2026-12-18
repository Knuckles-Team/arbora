"""An operation that removes something declares at least the destructive effect (ARBORA-OPS-R009)."""

from __future__ import annotations

import re

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect

#: The last word of an operation id that names a removal.
_REMOVING = re.compile(
    r"(^|[._])(delete|remove|revoke|purge|drop|destroy|erase|wipe|forget|unregister|retire)(_[a-z_]+)?$"
)
_STRONG = {Effect.DESTRUCTIVE, Effect.ADMIN}


@pytest.mark.spec("ARBORA-OPS-R009")
def test_an_operation_that_removes_declares_a_destructive_or_admin_effect() -> None:
    weak = sorted(
        op.id
        for op in get_registry()
        if _REMOVING.search(op.id) and op.effect not in _STRONG
    )
    assert weak == [], f"removing operations declare a weaker effect: {weak}"
