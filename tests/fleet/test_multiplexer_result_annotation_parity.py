"""Regression tests for D-CDX-45: child MCP call-result forwarding must
preserve MCP semantic parity — per-content-block ``annotations`` (e.g.
``readOnlyHint``-style hints) and the result-level ``_meta`` — instead of
silently dropping them when converting a child's ``CallToolResult`` into the
host's ``ToolResult``.

Before the fix, ``_make_forwarder``'s ``_forward`` manually reconstructed
``ToolResult(content=..., structuredContent=...)`` and never forwarded
``meta`` at all — a direct call to the child would carry its ``_meta``
faithfully, but the SAME call routed through arbora/the multiplexer
silently dropped it, creating semantic drift between direct-provider and
forwarded calls.
"""

from __future__ import annotations

import mcp.types
import pytest

from arbora.fleet.child_mounts import _make_forwarder
from arbora.fleet.fleet_loader import tool_result_from_child
from arbora.fleet.multiplexer import ToolResult
from tests.fleet.catalog_fixture import (
    bind_governed_forwarder_fixture,
    multiplexer_from_fixture,
)


def _child_result_with_annotations_and_meta() -> mcp.types.CallToolResult:
    return mcp.types.CallToolResult(
        content=[
            mcp.types.TextContent(
                type="text",
                text="hello",
                annotations=mcp.types.Annotations(audience=["assistant"], priority=0.8),
            )
        ],
        is_error=False,
        _meta={"readOnlyHint": True, "child_trace_id": "abc123"},
    )


async def _forward_annotated_result(tmp_path) -> ToolResult:
    """Bind the shared annotated/meta-bearing child fixture and forward
    one call through it, asserting the common dispatch/call-site shape
    both parity tests below check before their own distinct assertion."""
    mux = multiplexer_from_fixture(tmp_path / "mcp_config.json")
    fixture = await bind_governed_forwarder_fixture(
        mux, _child_result_with_annotations_and_meta()
    )

    forwarded: ToolResult = await _make_forwarder(
        lambda: getattr(mux, "_governed_fleet", None), "synthetic__tool"
    )()
    assert fixture.dispatches == ["fleet.call"]
    assert fixture.child_calls == [("synthetic", "tool", {})]
    return forwarded


@pytest.mark.asyncio
async def test_forwarded_result_preserves_content_annotations(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forwarded = await _forward_annotated_result(tmp_path)

    assert len(forwarded.content) == 1
    block = forwarded.content[0]
    assert block.annotations is not None
    assert block.annotations.audience == ["assistant"]
    assert block.annotations.priority == 0.8


@pytest.mark.asyncio
async def test_forwarded_result_preserves_meta(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wire ``_meta`` — including a readOnlyHint-style key — must survive
    the child -> multiplexer -> host conversion, not be silently dropped."""
    forwarded = await _forward_annotated_result(tmp_path)

    assert forwarded.meta == {"readOnlyHint": True, "child_trace_id": "abc123"}


@pytest.mark.asyncio
async def test_direct_vs_forwarded_parity(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A direct wrap of the child's raw result and the multiplexer-forwarded
    result must agree on content, annotations, and meta — no semantic drift
    between calling a child directly and calling it through the fleet
    gateway."""
    mux = multiplexer_from_fixture(tmp_path / "mcp_config.json")
    raw_result = _child_result_with_annotations_and_meta()
    fixture = await bind_governed_forwarder_fixture(mux, raw_result)

    direct = ToolResult.from_mcp_result(raw_result)  # type: ignore[attr-defined]
    forwarded: ToolResult = await _make_forwarder(
        lambda: getattr(mux, "_governed_fleet", None), "synthetic__tool"
    )()
    assert fixture.dispatches == ["fleet.call"]
    assert fixture.child_calls == [("synthetic", "tool", {})]

    assert forwarded.meta == direct.meta  # type: ignore[attr-defined]
    assert [c.annotations for c in forwarded.content] == [
        c.annotations
        for c in direct.content  # type: ignore[attr-defined]
    ]
    assert [getattr(c, "text", None) for c in forwarded.content] == [
        getattr(c, "text", None)
        for c in direct.content  # type: ignore[attr-defined]
    ]


@pytest.mark.asyncio
async def test_structured_content_still_forwarded(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mux = multiplexer_from_fixture(tmp_path / "mcp_config.json")
    fixture = await bind_governed_forwarder_fixture(
        mux,
        mcp.types.CallToolResult(
            content=[mcp.types.TextContent(type="text", text="ok")],
            structured_content={"key": "value"},
            is_error=False,
        ),
    )

    forwarded: ToolResult = await _make_forwarder(
        lambda: getattr(mux, "_governed_fleet", None), "synthetic__tool"
    )()
    assert fixture.dispatches == ["fleet.call"]
    assert fixture.child_calls == [("synthetic", "tool", {})]
    assert forwarded.structured_content == {"key": "value"}


def test_annotation_change_after_reconnect_is_visible_in_forwarded_results() -> None:
    """A content-block annotation that CHANGES between child generations
    (e.g. a tool gains a readOnlyHint-equivalent after recovery) must be
    visible in the forwarded result of the NEW generation, not stuck on the
    stale value from before the reconnect."""
    before = mcp.types.CallToolResult(
        content=[
            mcp.types.TextContent(
                type="text",
                text="v1",
                annotations=mcp.types.Annotations(priority=0.2),
            )
        ],
        is_error=False,
    )
    after = mcp.types.CallToolResult(
        content=[
            mcp.types.TextContent(
                type="text",
                text="v2",
                annotations=mcp.types.Annotations(priority=0.9),
            )
        ],
        is_error=False,
    )

    forwarded_before = tool_result_from_child(before)  # type: ignore[arg-type]
    forwarded_after = tool_result_from_child(after)  # type: ignore[arg-type]

    before_annotations = forwarded_before.content[0].annotations
    after_annotations = forwarded_after.content[0].annotations
    assert before_annotations is not None
    assert after_annotations is not None
    assert before_annotations.priority == 0.2
    assert after_annotations.priority == 0.9


def test_fallback_still_forwards_meta_when_from_mcp_result_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If a future FastMCP version drops ``ToolResult.from_mcp_result  # type: ignore[attr-defined]``, the
    degrade must still explicitly forward ``meta`` rather than silently
    reverting to the old lossy behavior."""
    from arbora.fleet import multiplexer as mux_module

    monkeypatch.delattr(mux_module.ToolResult, "from_mcp_result", raising=True)

    result = _child_result_with_annotations_and_meta()
    forwarded = tool_result_from_child(result)  # type: ignore[arg-type]

    assert forwarded.meta == {"readOnlyHint": True, "child_trace_id": "abc123"}
    annotations = forwarded.content[0].annotations
    assert annotations is not None
    assert annotations.audience == ["assistant"]
