"""Whether the connector of a template is proven at the start of its agent (R096)."""

from __future__ import annotations

__all__ = ["require_agent_connector"]


def require_agent_connector(connector: str) -> None:
    """Refuse a connector without a proof, and one that can not be judged yet.

    The second is refused as every call of that connector is, with its present state.
    """
    from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
    from arbora.fleet.not_ready import Reading, reading, refuse_not_ready
    from arbora.fleet.release_proof import is_unread, proven_evidence

    if proven_evidence(connector):
        return
    if is_unread(connector) and reading(connector).state is not Reading.REFUSED:
        refuse_not_ready(connector)
    raise AgentStartRefused("agent_connector_not_proven")
