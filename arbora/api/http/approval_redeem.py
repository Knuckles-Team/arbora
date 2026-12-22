"""``POST /ops/approvals.redeem``: a connector redeems the proof of an approval.

The route has its own admission: the token of a connector's workload, and no other
(ARBORA-IDENTITY-R017.10). It mints no session. It is no registered operation, so no
agent finds it, no fleet call reaches it and no journal replays its answer
(ARBORA-FLEET-R103.2).
"""

from __future__ import annotations

import logging
from secrets import token_hex
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from arbora.api.domain.fleet.approval_proof_models import ProofRefused, RedeemRequest
from arbora.security.auth import parse_bearer_authorization
from arbora.security.connector_identity import (
    ConnectorEntry,
    ConnectorIdentities,
    ConnectorIdentityRefused,
)

from .routes import error_response

__all__ = ["REDEEM_OP", "mount_approval_redeem_route"]

REDEEM_OP = "approvals.redeem"
_MAX_BODY_BYTES = 16_384

logger = logging.getLogger(__name__)


async def _connector(
    request: Request, identities: ConnectorIdentities
) -> ConnectorEntry:
    try:
        token = parse_bearer_authorization(
            [
                value
                for key, value in request.scope.get("headers", ())
                if key.lower() == b"authorization"
            ]
        )
    except PermissionError:
        raise ConnectorIdentityRefused("UNAUTHENTICATED") from None
    return await identities.verify(token or "")


async def _body(request: Request) -> RedeemRequest:
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > _MAX_BODY_BYTES:
            raise ProofRefused("APPROVAL_REQUIRED", "the request is too large")
    try:
        return RedeemRequest.model_validate_json(bytes(raw))
    except ValidationError:
        raise ProofRefused("APPROVAL_REQUIRED", "the request is malformed") from None


def mount_approval_redeem_route(
    app: FastAPI, *, digest: str, identities: ConnectorIdentities, proofs: Any
) -> None:
    """Add the redemption route to ``app``."""

    async def approval_redeem(request: Request) -> JSONResponse:
        request_id = token_hex(12)
        who = "an unknown caller"
        try:
            entry = await _connector(request, identities)
            who = entry.connector
            answer = await proofs.redeem(entry, await _body(request))
        except (ConnectorIdentityRefused, ProofRefused) as refused:
            logger.warning(
                "approval redemption by %s refused: %s (%s, %s)",
                who,
                refused.code,
                getattr(refused, "reason", "not a connector"),
                request_id,
            )
            return error_response(
                refused.code, digest=digest, op=REDEEM_OP, request_id=request_id
            )
        logger.info("approval redeemed by %s (%s)", who, request_id)
        return JSONResponse(
            {
                "ok": True,
                "result": answer.as_result(),
                "meta": {"request_id": request_id, "registry_digest": digest},
            },
            headers={"Cache-Control": "no-store"},
        )

    app.add_api_route(
        f"/ops/{REDEEM_OP}", approval_redeem, methods=["POST"], include_in_schema=False
    )
