"""The contract an ingest binding names, shared by every writer that builds one."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

__all__ = ["binding_contract"]


def binding_contract(
    connector: str, declaration: Mapping[str, Any] | str | None
) -> tuple[str, str]:
    """``(contract_iri, contract_digest)`` for a connector's declaration.

    The digest is the sha256 of the declaration's canonical JSON (or of the
    JSON text itself). A connector with no captured declaration is named by
    its own name, so the digest is never empty.
    """
    if isinstance(declaration, str):
        text = declaration
    else:
        text = json.dumps(
            declaration if declaration is not None else {"connector": connector},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    return f"contract:{connector}", hashlib.sha256(text.encode()).hexdigest()
