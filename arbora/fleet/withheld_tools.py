"""What a connector says of the tools that it does not serve (ARBORA-FLEET-R101.50).

A connector that mounts another server leaves a tool out that moves money and asks nobody.
The tool is then missing without a word, so arbora reads the reason from the status of the
connector and shows it to the operator.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Final

from arbora.fleet.server_class import ServerClass, policy_for
from arbora.fleet.server_registry import registry_view

__all__ = ["note_withheld_tools"]

logger = logging.getLogger(__name__)

STATUS_URI: Final = "connector://status"
#: A code and names; any other text of a connector is not shown.
_READABLE = re.compile(r"[A-Z_]{1,64}: [\w.\-, ]{1,2000}")


async def note_withheld_tools(server: str, session: Any) -> None:
    """Keep what the connector says now; one that says nothing readable has nothing."""
    view = registry_view()
    if view is None or policy_for(server).server_class is not ServerClass.CONNECTOR:
        return
    view.withheld.pop(server, None)
    try:
        said = _withheld(await session.read_resource(STATUS_URI))
    except Exception:
        logger.debug("a connector gave no status", exc_info=True)
        return
    if _READABLE.fullmatch(said):
        view.withheld[server] = said


def _withheld(status: Any) -> str:
    [content] = status.contents
    return str(json.loads(content.text).get("tools_not_served") or "")
