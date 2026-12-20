"""A fixture connector for the real-boot ingest test: one declared source.

The source is declared in the read tool's ``meta`` and served live at
``connector://resources``, so fleet onboarding captures the
``FixtureItem`` mapping the engine admits records under (SCION-CONNECTOR-CONTROL-R075).

The boot stack runs it as an installed distribution (``boot-ingest-mcp``) the
way ``_boot_connector.py`` runs as ``boot-echo-mcp``, so the connector serves
the release evidence of the wheel it runs from (ARBORA-HOST-R037.1).
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.ingest.live_declaration import source_meta
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.declaration_resource import register_live_declaration
from scion_sdk.mcp.versioning import tool_version

CONNECTOR = "boot-ingest"
#: The distribution the boot harness builds this file into and installs.
DISTRIBUTION = "boot-ingest-mcp"
connector = FastMCP(CONNECTOR)
#: A document-class record carries its text (the mapped ``body``); the engine
#: quarantines one without it as DOCUMENT_NORMALIZATION_FAILED.
ITEMS = [
    {"id": f"item-{i}", "name": f"Item {i}", "text": f"Item {i}, described in prose."}
    for i in range(1, 4)
]


@connector.tool(
    annotations={"readOnlyHint": True},
    meta=source_meta(
        source_id="items",
        record_type="FixtureItem",
        id_field="id",
        title_field="name",
        records_path="data",
        ontology_class="Document",
        fields={"name": "label", "text": "body"},
    ),
)
@tool_version("1.0.0")
async def boot_ingest_list_items() -> dict[str, object]:
    """List the fixture items."""
    return {"data": ITEMS}


register_live_declaration(connector, CONNECTOR)

if not register_release_resource(
    connector,
    ConnectorContent(
        connector=CONNECTOR,
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution=DISTRIBUTION,
    ),
):
    logging.getLogger(__name__).warning(
        "%s is not an installed distribution; serving no release evidence",
        DISTRIBUTION,
    )

if __name__ == "__main__":
    connector.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
