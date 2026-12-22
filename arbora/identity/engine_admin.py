"""Engine-backed identity administration port (ARBORA-IDENTITY-R018.1).

One call sends one engine ``Identity`` request over the caller-bound client and
returns the reply value. Arbora holds no identity record; every answer is the
engine's own. An engine refusal is passed on as its wire code so a handler can
name it for the console.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Mapping
from typing import Any

from .engine import IdentityUnavailable, _text


class IdentityRefused(Exception):
    """The engine refused an identity request with this wire code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class EngineIdentityAdmin:
    """Sends ``Identity`` and ``AuditVerify`` requests for the admin operations."""

    def __init__(self, *, graph: str, timeout_s: float = 5.0) -> None:
        self._graph = _text(graph)
        self._timeout = timeout_s

    async def identity(
        self,
        client: Any,
        claims: Mapping[str, Any],
        family: str,
        op: str,
        request: Mapping[str, Any] | None = None,
        *,
        expect: str,
    ) -> Any:
        """Send one ``Identity`` op and return the value of the ``expect`` reply."""
        from medulla.client import EngineResponseError
        from medulla.generated.security import decode_identity, send_identity

        from arbora.core.claims import claim_values
        from arbora.security.anonymous import client_scope

        operation: dict[str, Any] = {"family": family, "op": op}
        if request is not None:
            operation["request"] = dict(request)
        try:
            async with asyncio.timeout(self._timeout):
                with client_scope(client, claim_values(claims)):
                    response = await send_identity(
                        client, {"op": operation}, self._graph
                    )
            decode_identity(response)
        except EngineResponseError as error:
            if str(error.code).startswith(("IDENTITY_", "MFA_")) or error.code in {
                "ACCESS_DENIED",
                "CONFLICT",
            }:
                raise IdentityRefused(str(error.code)) from None
            logging.getLogger(__name__).warning(
                "the engine did not answer %s.%s: %s", family, op, error.code
            )
            raise IdentityUnavailable("identity operation unavailable") from None
        except Exception:
            logging.getLogger(__name__).warning(
                "identity authority unavailable", exc_info=True
            )
            raise IdentityUnavailable("identity operation unavailable") from None
        payload = response.payload
        if not isinstance(payload, Mapping) or payload.get("kind") != expect:
            raise IdentityUnavailable("identity response kind disagrees")
        return payload["value"]

    async def record(
        self,
        client: Any,
        claims: Mapping[str, Any],
        op: str,
        status: str,
        request_id: str,
        evidence: Mapping[str, str],
    ) -> None:
        """Append one event of a host command to the engine's audit chain, or raise.

        ``evidence`` holds identifiers and counts, never a credential.
        """
        from arbora.core.claims import claim_values
        from arbora.security.anonymous import client_scope

        text = json.dumps(dict(evidence), sort_keys=True)
        async with asyncio.timeout(self._timeout):
            with client_scope(client, claim_values(claims)):
                await client.admin.audit_append(
                    op=op,
                    surface="host",
                    params_sha256=hashlib.sha256(text.encode()).hexdigest(),
                    status=status,
                    request_id=request_id,
                    audit_class="identity_chain",
                    evidence=dict(evidence),
                )

    async def audit_verify(self, client: Any, claims: Mapping[str, Any]) -> Any:
        """Read the engine audit chain verdict (``AuditVerify``)."""
        from medulla.generated.security import decode_audit_verify, send_audit_verify

        from arbora.core.claims import claim_values
        from arbora.security.anonymous import client_scope

        try:
            async with asyncio.timeout(self._timeout):
                with client_scope(client, claim_values(claims)):
                    response = await send_audit_verify(client, {}, self._graph)
            report = decode_audit_verify(response)
        except Exception:
            logging.getLogger(__name__).warning(
                "identity authority unavailable", exc_info=True
            )
            raise IdentityUnavailable("audit verification unavailable") from None
        return report.model_dump(mode="json")
