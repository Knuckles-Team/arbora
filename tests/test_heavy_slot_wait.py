"""A busy host costs one slot wait per worker, not one per module (ARBORA-RELEASE-R001.4)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from arbora.deployment import file_lock
from tests import test_real_boot as boot


@pytest.mark.spec("ARBORA-RELEASE-R001.4")
def test_after_one_expired_wait_the_next_boot_does_not_wait_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slot = tmp_path / "slot"
    holder = os.open(slot, os.O_CREAT | os.O_RDWR, 0o600)
    assert file_lock.lock_exclusive(holder, blocking=False)
    monkeypatch.setattr(boot, "HEAVY_SLOT_WAIT_S", 0.2)
    monkeypatch.setattr(boot, "_SLOT_WAIT_EXPIRED", False)
    waiter = os.open(slot, os.O_RDWR)
    try:
        with pytest.raises(pytest.fail.Exception):
            boot._acquire_heavy_slot(waiter, slot)
        monkeypatch.setattr(boot, "HEAVY_SLOT_WAIT_S", 3600.0)
        with pytest.raises(pytest.fail.Exception):
            boot._acquire_heavy_slot(waiter, slot)  # returns at once, not after 3600 s
    finally:
        os.close(waiter)
        file_lock.unlock(holder)
        os.close(holder)
