"""Renew the catalog receipt at start from the content arbora serves itself.

The publication gate refuses a receipt past the age bound. The onboarding renews one,
but it starts only after the first publication. A restart past the bound therefore
renews it here (ARBORA-FLEET-R027.11). The engine alone issues the receipt, on an
attest of a pack it already holds unchanged; arbora's own content needs no child.
"""

from __future__ import annotations

import logging
from typing import Any

from arbora.semantic_content import default_content_providers

logger = logging.getLogger(__name__)

__all__ = ["renew_receipt_from_own_content"]


async def renew_receipt_from_own_content(
    *,
    engine: Any,
    session: Any,
    declarations: Any,
    action_policies: Any,
    served_url: str,
) -> bool:
    """Attest one unchanged own pack again; return whether the engine renewed the receipt.

    Content that differs from the engine's head is an upgrade that was not provisioned.
    It is never attested here, so an unprovisioned release cannot publish a catalog.
    """
    from scion_sdk.artifacts.pack import build_connector_content_pack

    from arbora.fleet.onboarding import FleetOnboarding
    from arbora.fleet.onboarding_capture import FleetEndpoint

    onboarding = FleetOnboarding(
        engine=engine,
        session=session,
        declarations=declarations,
        action_policies=action_policies,
    )
    for provider in default_content_providers():
        pack = await build_connector_content_pack(provider())
        endpoint = FleetEndpoint(name=pack.connector, url=served_url)
        if not await onboarding.pack_unchanged(endpoint, pack):
            continue
        # The attest needs a live registration; a long stop lets the lease lapse.
        await onboarding.renew(
            await onboarding.self_endpoints((pack.connector,), served_url)
        )
        return await onboarding.renew_stale_receipt(pack)
    logger.warning("no own content is unchanged; provision it to renew the receipt")
    return False
