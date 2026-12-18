"""REST route for schema_context (ARBORA-DATA-MARKET-R005, GDM-03).

Mounts ``POST {prefix}/graph/schema/context`` and invokes the served
``schema.context`` operation as the verified caller of the request, the same
operation the MCP door serves (SC-05: the two surfaces never drift because
they are one operation). The operation sends the engine's ``SchemaContext``
method and refuses ``UNAVAILABLE`` when the engine has no approved catalog
(ARBORA-OPS-R996).
"""

from __future__ import annotations

import logging
from types import MappingProxyType
from typing import Any

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

SCHEMA_CONTEXT_PATH = "/graph/schema/context"

__all__ = ["SCHEMA_CONTEXT_PATH", "register_schema_context_routes"]


#: Refusal codes of the served operation mapped to the route's HTTP statuses.
_REFUSAL_STATUS = MappingProxyType(
    {
        "UNAVAILABLE": 503,
        "NOT_FOUND": 404,
        "UNAUTHENTICATED": 401,
        "SCOPE_REQUIRED": 403,
    }
)


async def _schema_context_endpoint(request: Request) -> JSONResponse:
    from arbora.api.domain.gateway.schemas.schema_context import SchemaContextRequest
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.gateway.state import gateway_of

    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(
            {"status": "error", "message": "invalid JSON body"}, status_code=400
        )
    if not isinstance(body, dict):
        return JSONResponse(
            {"status": "error", "message": "object body required"}, status_code=400
        )
    try:
        parsed = SchemaContextRequest.model_validate(body)
    except ValidationError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    try:
        result = (
            await gateway_of(request)
            .application()
            .invoke_operation(
                "schema.context", parsed.model_dump(by_alias=True), request=request
            )
        )
    except OperationRefused as exc:
        return JSONResponse(
            {"status": "error", "code": exc.code},
            status_code=_REFUSAL_STATUS.get(exc.code, 400),
        )
    payload: Any = result["value"] if set(result) == {"value"} else result
    return JSONResponse({"status": "success", "result": payload})


def register_schema_context_routes(app: Any, prefix: str = "/api") -> None:
    """Mount the schema-context REST route onto ``app`` (idempotent)."""

    path = f"{prefix}{SCHEMA_CONTEXT_PATH}"
    if any(
        getattr(route, "path", None) == path for route in getattr(app, "routes", [])
    ):
        return
    if hasattr(app, "add_api_route"):  # FastAPI
        app.add_api_route(
            path,
            _schema_context_endpoint,
            methods=["POST"],
            name="graph_schema_context",
            summary="Query schema context for a table or object.",
        )
    else:  # plain Starlette
        app.add_route(path, _schema_context_endpoint, methods=["POST"])
    logger.info("Mounted schema-context REST route at %s", path)
