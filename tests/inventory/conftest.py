"""The suite's engine doubles: installed for every test in this directory."""

from __future__ import annotations

import pytest

from tests.inventory._doubles import MACHINE_DOUBLES


@pytest.fixture(autouse=True)
def machine_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the released machine functions the 3.3.5 pin lacks."""
    import medulla.engine as engine

    for name, double in MACHINE_DOUBLES.items():
        monkeypatch.setattr(engine, name, double, raising=False)
