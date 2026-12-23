"""What the waiting setup last did, for the readiness report (ARBORA-IDENTITY-R056).

The setup runs in its own process beside arbora, so the two meet in one small file of the
installation. It holds a state and a refusal code, never a setting or a name.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

__all__ = ["read_state", "write_state"]

_STATES = ("running", "done", "failed")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{2,63}")


def _path() -> Path:
    from arbora.core.settings import data_dir

    return data_dir() / "identity" / "setup.json"


def write_state(state: str, code: str = "") -> None:
    """Replace the file in one step, so that a reader never sees half of it."""
    if state not in _STATES:
        raise ValueError("unknown state of the setup")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{os.getpid()}")
    part.write_text(json.dumps({"state": state, "code": code}), encoding="utf-8")
    part.replace(path)


def read_state() -> dict[str, str]:
    """``{"status", "reason"}`` for the report; empty when no setup ran here."""
    try:
        held: Any = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(held, dict) or held.get("state") not in _STATES:
        return {}
    code = str(held.get("code") or "")
    reason = {"reason": code} if _CODE.fullmatch(code) else {}
    return {"status": str(held["state"]), **reason}
