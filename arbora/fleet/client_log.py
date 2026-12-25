"""What the MCP client library may write to the log (ARBORA-FLEET-R103.5).

At the level DEBUG its transports log whole messages, so also the voucher that opens a call
and the arguments of the call. These records are dropped, whatever level is set and
whoever set it. All others stay.
"""

from __future__ import annotations

import logging

__all__ = ["TRANSPORTS", "keep_messages_out_of_the_log"]

TRANSPORTS = ("mcp.client.streamable_http", "mcp.client.sse")


def _is_no_message(record: logging.LogRecord) -> bool:
    return record.levelno > logging.DEBUG


def keep_messages_out_of_the_log() -> None:
    """Drop the debug records of the client transports; a second call changes nothing."""
    for name in TRANSPORTS:
        logging.getLogger(name).addFilter(_is_no_message)
