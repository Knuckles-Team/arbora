"""Files that only the user of this process may read."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def write_private_mapping(path: Path, document: dict[str, Any]) -> None:
    """Write ``document`` as JSON to ``path`` atomically with mode ``0600``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
    os.replace(temp, path)
