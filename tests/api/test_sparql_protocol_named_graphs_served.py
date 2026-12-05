"""Each graph store verb addresses one named graph over HTTP (ARBORA-OPS-R978.3)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI

from arbora.api.errors import EngineRefusal
from arbora.api.http import sparql as sparql_http

NT = {"Content-Type": "application/n-triples"}
A = "urn:graph:a"
B = "http://example.org/g%2Fb#frag"
DENIED = "urn:graph:denied"


class _Store:
    """The engine's graph store: one triple set per graph, an ACL over the graphs."""

    def __init__(self) -> None:
        self.graphs: dict[str | None, str] = {None: "<urn:d> <urn:p> 'default' ."}

    async def invoke(
        self, op: str, params: dict[str, Any], caller: Any, surface: Any, **_: Any
    ) -> Any:
        if op == sparql_http.UPDATE_OP:
            event = json.loads(params["query"])
            graph = event.get("graph")
            if graph == DENIED:
                return EngineRefusal("GRAPH_ACCESS_DENIED")
            if event["mode"] == "replace":
                self.graphs[graph] = event["body"]
            elif event["mode"] == "merge":
                self.graphs[graph] = (
                    self.graphs.get(graph, "") + event["body"]
                ).strip()
            else:
                self.graphs.pop(graph, None)
            return SimpleNamespace(value={"operations": 1})
        graph = params.get("graph")
        if graph == DENIED:
            return EngineRefusal("GRAPH_ACCESS_DENIED")
        if graph not in self.graphs:
            return EngineRefusal("GRAPH_NOT_FOUND")
        return SimpleNamespace(value={"graph_body": self.graphs[graph]})


def _call(app: FastAPI, method: str, path: str, **kwargs: Any) -> httpx.Response:
    async def go() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://graph"
        ) as http:
            return await http.request(method, path, **kwargs)

    return asyncio.run(go())


@pytest.mark.spec("ARBORA-OPS-R978.3")
def test_each_graph_store_verb_addresses_one_named_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla.generated import models

    # The released engine wheel does not carry `graph` yet (MEDULLA-FEDERATED-QUERY-R740.5);
    # declare it here and drop this patch when the pinned wheel does.
    monkeypatch.setattr(
        models.MethodSparqlParams,
        "model_fields",
        {
            **models.MethodSparqlParams.model_fields,
            "graph_media_type": object(),
            "graph": object(),
        },
    )
    store = _Store()

    async def authenticate(_request: Any) -> Any:
        return SimpleNamespace(request_id="req-1", session=None)

    app = FastAPI()
    sparql_http.mount_sparql_protocol(
        app,
        services=SimpleNamespace(registry=SimpleNamespace(digest="digest")),
        authenticate=authenticate,
        invoke=store.invoke,
        max_result_bytes=1_000_000,
    )

    def url(iri: str) -> str:
        return f"/sparql/graphs?graph={quote(iri, safe='')}"

    assert (
        _call(
            app, "PUT", url(A), content="<urn:s> <urn:p> 'a' .", headers=NT
        ).status_code
        == 204
    )
    assert (
        _call(
            app, "PUT", url(B), content="<urn:s> <urn:p> 'b' .", headers=NT
        ).status_code
        == 204
    )
    read_a = _call(app, "GET", url(A)).text
    read_b = _call(app, "GET", url(B)).text
    assert read_a == "<urn:s> <urn:p> 'a' ." and read_b == "<urn:s> <urn:p> 'b' ."
    assert read_a != read_b
    assert B in store.graphs  # the # and %2F reached the engine byte for byte

    _call(app, "POST", url(B), content="<urn:s> <urn:q> 'c' .", headers=NT)
    assert "'b'" in _call(app, "GET", url(B)).text  # merged, not replaced
    assert _call(app, "DELETE", url(B)).status_code == 204
    assert (
        _call(app, "GET", url(B)).status_code == 404
    )  # GRAPH_NOT_FOUND passes through
    assert _call(app, "GET", url(A)).text == "<urn:s> <urn:p> 'a' ."
    assert (
        _call(app, "GET", "/sparql/graphs?default").text
        == "<urn:d> <urn:p> 'default' ."
    )

    denied = _call(app, "GET", url(DENIED))
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "GRAPH_ACCESS_DENIED"
