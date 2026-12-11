"""The FUSE binding and console wiring of the mounted view (R008, R008.6).

L2: the rollup proof drives the ``mount`` subcommand at the console entry
with an injected binding double against a stub transport — the session lists,
reads and reads an attribute, and the mount closes. The adapter proof drives
:class:`arbora.client.catalog_mount.MountOperations` over the same double.
No real kernel mount runs in the suite (``research.md`` records why): the
binding double keeps the binding's contract and records what the adapter did.

Known-bad cases: an operation outside the five served ones fails the rollup;
an open for writing refuses ``EROFS``; a view refusal reaches the binding as
its errno. Every test fails on an empty fixture: the stated universe produces
content the session must observe.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from arbora.client import catalog_mount, catalog_view, tools_cli
from arbora.client._models import registry_digest
from tests.client._catalog_door import SERVED_OPS, _Door, _item, _universe
from tests.client._fake_fuse import FakeBinding, FUSEError
from tests.client._stub_transport import StubTransport, identity_reader

# spec: ARBORA-CATALOG-PROJECTION-R008
# spec: ARBORA-CATALOG-PROJECTION-R008.6


class _Ctx:
    """The binding's request-context double."""

    uid = 1000
    gid = 1000


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008.6")
async def test_the_fuse_adapter_maps_view_calls() -> None:
    door = _universe()
    view = door.views()
    binding = FakeBinding()
    ops = catalog_mount.MountOperations(view, binding)
    ctx = _Ctx()

    # The root: a read-only directory with the window's entry timeouts.
    root = await ops.getattr(binding.ROOT_INODE)
    assert stat.S_ISDIR(root.st_mode)
    assert root.st_mode & 0o777 == 0o555
    assert root.st_ino == binding.ROOT_INODE

    # Dot lookups resolve to the parent itself and its parent.
    dot = await ops.lookup(binding.ROOT_INODE, b".", ctx)
    assert dot.st_ino == root.st_ino
    parent = await ops.lookup(binding.ROOT_INODE, b"..", ctx)
    assert parent.st_ino == root.st_ino

    # lookup/getattr map one-to-one: member, kind, then the item.
    member = await ops.lookup(binding.ROOT_INODE, b"m1", ctx)
    assert stat.S_ISDIR(member.st_mode) and member.st_ino != root.st_ino
    kind = await ops.lookup(member.st_ino, b"resource", ctx)
    assert stat.S_ISDIR(kind.st_mode)
    item = await ops.lookup(kind.st_ino, b"a%2Fb", ctx)
    assert stat.S_ISREG(item.st_mode)
    assert item.st_mode & 0o777 == 0o444
    assert (await ops.getattr(item.st_ino)).st_size == 0

    # opendir/readdir map onto the view's children; a file refuses ENOTDIR.
    handle = await ops.opendir(kind.st_ino, ctx)
    token: list[tuple[bytes, Any, int]] = []
    await ops.readdir(handle, 0, token)
    assert sorted(name for name, _, _ in token) == [b"a%2Fb", b"doc"]
    await ops.releasedir(handle)
    with pytest.raises(FUSEError) as not_dir:
        await ops.opendir(item.st_ino, ctx)
    assert not_dir.value.code == errno.ENOTDIR

    # A content open reads the verified bytes with direct I/O; the handle
    # holds them for one open.
    info = await ops.open(item.st_ino, os.O_RDONLY, ctx)
    assert info.direct_io
    assert await ops.read(info.fh, 0, 5) == b"slash"
    assert await ops.read(info.fh, 0, 100) == b"slash text"
    await ops.release(info.fh)

    # The extended attributes map onto the view's xattrs.
    assert await ops.getxattr(item.st_ino, b"user.arbora.member") == b"m1"
    assert await ops.getxattr(item.st_ino, b"user.arbora.kind") == b"resource"
    # The binding's contract: one name per element, no zero bytes; the
    # binding joins them for the kernel.
    listing = await ops.listxattr(item.st_ino)
    assert b"user.arbora.member" in listing
    assert b"user.arbora.kind" in listing
    assert all(b"\0" not in name for name in listing)

    # Known-bad: an open for writing refuses EROFS.
    with pytest.raises(FUSEError) as write_open:
        await ops.open(item.st_ino, os.O_WRONLY, ctx)
    assert write_open.value.code == errno.EROFS
    with pytest.raises(FUSEError) as trunc_open:
        await ops.open(item.st_ino, os.O_RDWR | os.O_TRUNC, ctx)
    assert trunc_open.value.code == errno.EROFS

    # Known-bad: a view refusal reaches the binding as its errno.
    with pytest.raises(FUSEError) as missing:
        await ops.lookup(kind.st_ino, b"absent", ctx)
    assert missing.value.code == errno.ENOENT
    with pytest.raises(FUSEError) as no_attr:
        await ops.getxattr(item.st_ino, b"user.arbora.absent")
    assert no_attr.value.code == errno.ENODATA

    # The attribute record of an unread content file is never cached: its
    # attr timeout is zero until a read binds the size. ``doc`` was never
    # read in this test; ``item`` was read above, so it is already bound.
    doc = await ops.lookup(kind.st_ino, b"doc", ctx)
    assert (await ops.getattr(doc.st_ino)).attr_timeout == 0.0
    doc_info = await ops.open(doc.st_ino, os.O_RDONLY, ctx)
    assert await ops.read(doc_info.fh, 0, 100) == b"doc text"
    await ops.release(doc_info.fh)
    assert (await ops.getattr(doc.st_ino)).attr_timeout == catalog_view.WINDOW_S

    # Every read the adapter served went through a served operation only.
    assert {op for op, _ in door.calls} <= SERVED_OPS


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008")
def test_the_mount_entry_serves_the_view_over_served_reads(
    tmp_path: Path,
) -> None:
    # Universe: two members, one tool, one resource and one skill.
    door = _Door(
        ["m1", "m2"],
        {
            "m1": [
                {
                    "items": [
                        _item("m1", "tool", "alpha"),
                        _item("m1", "resource", "doc"),
                        _item("m1", "skill", "ship"),
                    ],
                    "next_cursor": None,
                }
            ],
            "m2": [{"items": [], "next_cursor": None}],
        },
        texts={
            ("m1", "doc"): "doc text",
            ("m1", "skill://ship/SKILL.md"): "skill body",
        },
    )
    stub = _door_transport(door)
    binding = FakeBinding(session=_make_session())

    code = tools_cli.main(
        ["mount", str(tmp_path)],
        transport=stub,
        binding=binding,
        read=identity_reader(),
    )
    assert code == 0
    # The mount is read-only at the mount itself and closes with the session.
    assert len(binding.mounts) == 1
    _ops, mountpoint, options = binding.mounts[0]
    assert mountpoint == str(tmp_path)
    assert "ro" in options
    assert binding.closed

    observations = binding.observations
    # The session listed the root, read a resource and a skill file through
    # the mount, and read an attribute.
    assert observations["root_names"] == [b"m1", b"m2"]
    assert observations["doc"] == b"doc text"
    assert observations["skill"] == b"skill body"
    assert observations["digest"].startswith(b"sha256:")
    assert b"user.arbora.member" in observations["names"]
    # Known-bad: an open for writing refused EROFS inside the session.
    assert observations["write_errno"] == errno.EROFS

    # Known-bad: every served call is one of the five served operations; an
    # operation outside them — a catalog.projection.* read included — fails.
    called = {op for op, _, _ in stub.calls}
    assert called <= SERVED_OPS
    assert "fleet.catalog.list" in called
    assert "fleet.resources.read" in called
    assert not called & {
        "catalog.projection.list",
        "catalog.projection.search",
        "fleet.call",
    }

    # A mountpoint that is not a directory exits 2 before the binding loads.
    assert (
        tools_cli.main(
            ["mount", str(tmp_path / "missing")],
            transport=stub,
            binding=FakeBinding(),
            read=identity_reader(),
        )
        == 2
    )
    file_path = tmp_path / "a-file"
    file_path.write_text("not a directory")
    assert (
        tools_cli.main(
            ["mount", str(file_path)],
            transport=stub,
            binding=FakeBinding(),
            read=identity_reader(),
        )
        == 2
    )

    # A host that cannot mount refuses FUSE_UNAVAILABLE with exit 4.
    class _BrokenBinding(FakeBinding):
        def init(self, ops: Any, mountpoint: str, options: set[str]) -> None:
            raise OSError("mount failed")

    assert (
        tools_cli.main(
            ["mount", str(tmp_path)],
            transport=_door_transport(door),
            binding=_BrokenBinding(),
            read=identity_reader(),
        )
        == 4
    )


def _door_transport(door: _Door) -> StubTransport:
    """The stub transport of the rollup: it answers through the fake door."""

    class _DoorTransport(StubTransport):
        async def invoke(
            self,
            op_id: str,
            params: Any,
            headers: Any = None,
        ) -> Any:
            self.calls.append((op_id, dict(params), headers))
            value = await door(op_id, dict(params))
            return {
                "ok": True,
                "result": {"value": value},
                "meta": {"registry_digest": registry_digest()},
            }

    return _DoorTransport()


def _make_session() -> Any:
    """The scripted session the injected binding's ``main`` runs."""

    async def session(binding: FakeBinding, ops: Any) -> None:
        ctx = _Ctx()
        root = await ops.getattr(binding.ROOT_INODE)
        assert stat.S_ISDIR(root.st_mode)
        handle = await ops.opendir(binding.ROOT_INODE, ctx)
        token: list[tuple[bytes, Any, int]] = []
        await ops.readdir(handle, 0, token)
        binding.observations["root_names"] = sorted(name for name, _, _ in token)
        await ops.releasedir(handle)

        member = await ops.lookup(binding.ROOT_INODE, b"m1", ctx)
        resources = await ops.lookup(member.st_ino, b"resource", ctx)
        doc = await ops.lookup(resources.st_ino, b"doc", ctx)
        info = await ops.open(doc.st_ino, os.O_RDONLY, ctx)
        binding.observations["doc"] = await ops.read(info.fh, 0, 1000)
        await ops.release(info.fh)

        skills = await ops.lookup(member.st_ino, b"skill", ctx)
        skill = await ops.lookup(skills.st_ino, b"ship", ctx)
        info = await ops.open(skill.st_ino, os.O_RDONLY, ctx)
        binding.observations["skill"] = await ops.read(info.fh, 0, 1000)
        await ops.release(info.fh)

        binding.observations["digest"] = await ops.getxattr(
            doc.st_ino, b"user.arbora.digest"
        )
        binding.observations["names"] = await ops.listxattr(doc.st_ino)

        # Known-bad: an open for writing refuses EROFS.
        try:
            await ops.open(doc.st_ino, os.O_WRONLY, ctx)
        except FUSEError as error:
            binding.observations["write_errno"] = error.code

    return session
