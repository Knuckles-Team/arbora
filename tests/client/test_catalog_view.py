"""The mounted view's filesystem meanings (ARBORA-CATALOG-PROJECTION-R008).

L1: :class:`arbora.client.catalog_view.CatalogView` is pure and transport
injected. These tests drive it with a fake served door — one ``invoke``
callable answering the served operations from a stated universe — and an
injected clock, so every assertion is about the view's own meanings: the
escaped layout, the modes, the errno refusals, the digest-verified content,
the extended attributes and the lazy per-member loading. No real kernel mount
runs in the suite; the adapter tests inject a binding double instead.

Every test fails on an empty fixture: each asserts its stated universe
actually produced content, so a broken universe fails instead of passing.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
from typing import Any

import pytest

from arbora.client import catalog_view
from arbora.client.http import OperationError
from tests.client._catalog_door import SERVED_OPS, _Door, _item, _universe

# spec: ARBORA-CATALOG-PROJECTION-R008.1
# spec: ARBORA-CATALOG-PROJECTION-R008.2
# spec: ARBORA-CATALOG-PROJECTION-R008.4
# spec: ARBORA-CATALOG-PROJECTION-R008.5


async def _refused(call: Any, code: int) -> None:
    """One refusal of the view: it must answer exactly ``code``."""
    with pytest.raises(catalog_view.ViewRefused) as caught:
        await call
    assert caught.value.code == code


async def _assert_read_only_layout(view: catalog_view.CatalogView) -> None:
    """The root lists the census members; every node is read-only."""
    # The root lists the members of the served census; every node is
    # read-only: directories 0555, content files 0444, tool files 0555.
    root = await view.stat("")
    assert root.is_dir and root.mode == 0o555
    children = await view.readdir("")
    assert [name for name, _ in children] == ["m1", "m2"]
    assert all(node.is_dir and node.mode == 0o555 for _, node in children)

    kinds = await view.readdir("m1")
    assert [name for name, _ in kinds] == ["prompt", "resource", "skill", "tool"]


async def _assert_escaped_item_paths(view: catalog_view.CatalogView) -> None:
    """Each item path is the escaped ``<member>/<kind>/<name>``."""
    # a name with a slash stays one file, and never reads as "." or "..".
    resources = await view.readdir("m1/resource")
    assert [name for name, _ in resources] == ["a%2Fb", "doc"]
    slash = await view.lookup("m1/resource", "a%2Fb")
    assert slash.path == "m1/resource/a%2Fb"
    assert not slash.is_dir and slash.mode == 0o444
    assert slash.name == "a/b"
    tool = await view.lookup("m1/tool", "alpha")
    assert tool.mode == 0o555 and not tool.is_dir
    beta = await view.stat("m2/tool/beta")
    assert beta.member == "m2" and beta.kind == "tool" and beta.name == "beta"


async def _assert_kernel_timeouts_equal_the_window(
    view: catalog_view.CatalogView,
) -> None:
    """Kernel entry and attribute timeouts equal the listing window."""
    attrs = await view.attributes("m1")
    assert attrs.entry_timeout == catalog_view.WINDOW_S
    assert attrs.attr_timeout == catalog_view.WINDOW_S


async def _assert_errno_refusals(view: catalog_view.CatalogView) -> None:
    """The errno refusals: unknown path, wrong-kind operations."""
    # unknown path ENOENT, readdir on a file ENOTDIR,
    # read on a directory EISDIR, lookup under a file ENOTDIR.
    await _refused(view.stat("m1/nope"), errno.ENOENT)
    await _refused(view.stat("m9/tool/x"), errno.ENOENT)
    await _refused(view.stat("m1/resource/doc/deeper"), errno.ENOENT)
    await _refused(view.readdir("m1/resource/doc"), errno.ENOTDIR)
    await _refused(view.read("m1"), errno.EISDIR)
    await _refused(view.lookup("m1/resource/doc", "x"), errno.ENOTDIR)


async def _assert_served_refusals_map_to_errno() -> None:
    """A served refusal maps to the kernel errno it must answer."""
    # A served NOT_FOUND maps to ENOENT, an auth or scope refusal to EACCES,
    # every other refusal to EIO.
    for served_code, expected in (
        ("NOT_FOUND", errno.ENOENT),
        ("UNAUTHENTICATED", errno.EACCES),
        ("SCOPE_REQUIRED", errno.EACCES),
        ("UNAVAILABLE", errno.EIO),
    ):
        fresh = _universe()
        fresh.errors[("fleet.catalog.list", "m2")] = OperationError(served_code)
        await _refused(fresh.views().readdir("m2"), expected)


async def _assert_colliding_pair_refuses_eio() -> None:
    """One raw name never maps to two namespace entries."""
    # Known-bad: a colliding pair refuses EIO.
    colliding = _Door(
        ["m1"],
        {
            "m1": [
                {
                    "items": [
                        _item("m1", "resource", "dup"),
                        _item("m1", "resource", "dup", description="second"),
                    ],
                    "next_cursor": None,
                }
            ]
        },
    )
    await _refused(colliding.views().readdir("m1"), errno.EIO)


async def _assert_repeated_cursor_refuses_eio() -> None:
    """A repeated cursor refuses EIO, never loops."""
    repeated = _Door(
        ["m1"],
        {
            "m1": [
                {"items": [_item("m1", "resource", "one")], "next_cursor": "0"},
                {"items": [_item("m1", "resource", "two")], "next_cursor": "0"},
            ]
        },
    )
    await _refused(repeated.views().readdir("m1"), errno.EIO)


async def _assert_caps_refuse_eoverflow() -> None:
    """The member and item caps refuse EOVERFLOW, never truncate."""
    # The caps: more than 1000 members or 2000 items of one member refuse
    # EOVERFLOW, never a truncated listing.
    many_members = _Door([f"m{i}" for i in range(catalog_view.MAX_MEMBERS + 1)], {})
    await _refused(many_members.views().readdir(""), errno.EOVERFLOW)
    many_items = _Door(
        ["m1"],
        {
            "m1": [
                {
                    "items": [
                        _item("m1", "resource", f"item{i}")
                        for i in range(catalog_view.MAX_MEMBER_ITEMS + 1)
                    ],
                    "next_cursor": None,
                }
            ]
        },
    )
    await _refused(many_items.views().readdir("m1"), errno.EOVERFLOW)


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008.1")
async def test_the_view_lays_out_the_projection_read_only() -> None:
    door = _universe()
    view = door.views()

    await _assert_read_only_layout(view)
    await _assert_escaped_item_paths(view)
    await _assert_kernel_timeouts_equal_the_window(view)
    await _assert_errno_refusals(view)
    await _assert_served_refusals_map_to_errno()
    await _assert_colliding_pair_refuses_eio()
    await _assert_repeated_cursor_refuses_eio()
    await _assert_caps_refuse_eoverflow()

    # Every read the view made went through a served operation only.
    assert {op for op, _ in door.calls} <= SERVED_OPS
    assert door.calls, "the universe must produce served reads"


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008.2")
async def test_content_reads_are_digest_verified() -> None:
    door = _universe()
    view = door.views()

    # A resource file reads through fleet.resources.read with its URI; a
    # skill file reads the same way through its skill:// URI; a prompt file
    # renders through fleet.prompts.get with no arguments.
    assert await view.read("m1/resource/doc") == b"doc text"
    assert await view.read("m1/skill/ship") == b"skill body"
    prompt_bytes = await view.read("m1/prompt/greet")
    assert b'"name": "greet"' in prompt_bytes
    reads = [params for op, params in door.calls if op == "fleet.resources.read"]
    assert any(params.get("uri") == "doc" for params in reads)
    assert any(params.get("uri") == "skill://ship/SKILL.md" for params in reads)
    assert any(
        op == "fleet.prompts.get" and params.get("name") == "greet"
        for op, params in door.calls
    )

    # The first read binds the sha256 and size for the listing window; the
    # digest attribute answers the bound digest.
    digest = await view.getxattr("m1/resource/doc", "user.arbora.digest")
    assert digest == ("sha256:" + hashlib.sha256(b"doc text").hexdigest()).encode()
    assert "user.arbora.digest" in await view.listxattr("m1/resource/doc")

    # Known-bad: changed served bytes within one window refuse EIO — the
    # view never serves bytes that disagree with the digest it showed.
    door.texts[("m1", "doc")] = "changed text"
    await _refused(view.read("m1/resource/doc"), errno.EIO)

    # A clock past the window binds the new digest afresh.
    door.now = catalog_view.WINDOW_S + 1.0
    await view.readdir("m1")
    assert await view.read("m1/resource/doc") == b"changed text"
    digest = await view.getxattr("m1/resource/doc", "user.arbora.digest")
    assert digest == ("sha256:" + hashlib.sha256(b"changed text").hexdigest()).encode()

    # A served value with no text refuses EIO.
    no_text = _Door(
        ["m1"],
        {"m1": [{"items": [_item("m1", "resource", "doc")], "next_cursor": None}]},
        drop_text=True,
    )
    await _refused(no_text.views().read("m1/resource/doc"), errno.EIO)


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008.4")
async def test_metadata_is_exposed_as_extended_attributes() -> None:
    door = _universe()
    # One item carries a served effect: the served effect wins over the
    # registry effect of the action the file enters.
    door.member_pages["m1"][0]["items"].append(
        _item("m1", "tool", "gamma", effect="admin")
    )
    view = door.views()

    # A tool file carries member, kind, the registry effect of fleet.call,
    # its launcher digest and its schema fingerprint.
    tool_names = await view.listxattr("m1/tool/alpha")
    assert tool_names == [
        "user.arbora.member",
        "user.arbora.kind",
        "user.arbora.effect",
        "user.arbora.digest",
        "user.arbora.schema_fingerprint",
    ]
    assert await view.getxattr("m1/tool/alpha", "user.arbora.member") == b"m1"
    assert await view.getxattr("m1/tool/alpha", "user.arbora.kind") == b"tool"
    assert await view.getxattr("m1/tool/alpha", "user.arbora.effect") == b"write"
    assert (
        await view.getxattr("m1/tool/alpha", "user.arbora.schema_fingerprint")
        == b"sha256:alpha"
    )
    launcher = await view.read("m1/tool/alpha")
    assert (
        await view.getxattr("m1/tool/alpha", "user.arbora.digest")
        == ("sha256:" + hashlib.sha256(launcher).hexdigest()).encode()
    )

    # The served effect wins when the item names one.
    assert await view.getxattr("m1/tool/gamma", "user.arbora.effect") == b"admin"

    # Content files carry the effect the registry declares for their action.
    await view.read("m1/resource/doc")
    assert await view.getxattr("m1/resource/doc", "user.arbora.effect") == b"read"

    # Known-bad: an item with no fingerprint lists no fingerprint attribute
    # and reading the attribute refuses ENODATA — never an empty value.
    resource_names = await view.listxattr("m1/resource/doc")
    assert "user.arbora.schema_fingerprint" not in resource_names
    await _refused(
        view.getxattr("m1/resource/doc", "user.arbora.schema_fingerprint"),
        errno.ENODATA,
    )

    # A member directory carries the member; a kind directory the member and
    # kind; the root carries none.
    assert await view.listxattr("m1") == ["user.arbora.member"]
    assert await view.listxattr("m1/tool") == ["user.arbora.member", "user.arbora.kind"]
    assert await view.listxattr("") == []
    await _refused(view.getxattr("", "user.arbora.member"), errno.ENODATA)
    # An absent attribute refuses ENODATA everywhere.
    await _refused(view.getxattr("m1/tool/alpha", "user.arbora.nope"), errno.ENODATA)


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008.5")
async def test_a_hanging_member_blocks_only_itself() -> None:
    member_pages = {
        "fast": [{"items": [_item("fast", "tool", "quick")], "next_cursor": None}],
        "slow": [{"items": [_item("slow", "tool", "wait")], "next_cursor": None}],
    }
    door = _Door(["fast", "slow"], member_pages, hanging={"slow"})
    view = door.views()

    # One member's listing read never returns; the root, the other member's
    # listing and a read under it complete while it hangs.
    hanging = asyncio.create_task(view.readdir("slow"))
    await asyncio.sleep(0)
    assert not hanging.done()

    door.calls.clear()
    root_children = await view.readdir("")
    assert [name for name, _ in root_children] == ["fast", "slow"]
    # The root listing makes no member read: no member-scoped call at all.
    assert not any("servers" in params for _, params in door.calls)

    fast_kinds = await view.readdir("fast")
    assert [name for name, _ in fast_kinds] == ["tool"]
    quick = await view.lookup("fast/tool", "quick")
    assert quick.name == "quick"
    assert not hanging.done(), "the hanging member must not block the others"

    # The hang is bounded by the console's transport wait, never unbounded:
    # cancelling the wait settles it; it never listed empty.
    hanging.cancel()
    with pytest.raises(asyncio.CancelledError):
        await hanging

    # An unreachable member refuses EIO from its own directory and never
    # lists empty.
    unreachable = _Door(["fast", "slow"], member_pages)
    unreachable.errors[("fleet.catalog.list", "slow")] = OperationError("UNAVAILABLE")
    unreachable_view = unreachable.views()
    assert [name for name, _ in await unreachable_view.readdir("fast")] == ["tool"]
    await _refused(unreachable_view.readdir("slow"), errno.EIO)

    # The listing window: a listing is reused for at most the window, then
    # read again.
    calls_before = len(unreachable.calls)
    await unreachable_view.readdir("fast")
    assert len(unreachable.calls) == calls_before, (
        "a fresh listing must reuse the window"
    )
    unreachable.now = catalog_view.WINDOW_S + 1.0
    await unreachable_view.readdir("fast")
    assert len(unreachable.calls) > calls_before, (
        "past the window the listing reads again"
    )
