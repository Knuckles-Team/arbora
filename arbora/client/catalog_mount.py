"""The FUSE binding and console wiring of the mounted view (R008.6).

The binding is ``pyfuse3`` under its asyncio layer, installed by the arbora
``fuse`` extra, which names ``scion-sdk[fuse]``: the SDK owns that binding
and its version. :class:`MountOperations` maps each kernel call one-to-one
onto :class:`~arbora.client.catalog_view.CatalogView` and adds only inode
numbers, open handles and attribute records. It mounts with ``ro``, declares
no write call and refuses an open for writing with ``EROFS``; content opens
use direct I/O and the handle holds the verified bytes of one open.

The binding is imported only when a mount is served: a host without it
exits with ``FUSE_UNAVAILABLE``. A mountpoint that is not a directory is a
usage error before the binding loads.
"""

from __future__ import annotations

import errno
import importlib
import os
import stat
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn

from arbora.client.catalog_view import CatalogNode, CatalogView, ViewRefused

__all__ = ["MountOperations", "MountUnavailable", "serve_mount"]

#: The mount options: read-only at the mount itself, plus the view's own name.
#: The default options (kernel-side permission checks) stay on.
_MOUNT_EXTRA_OPTIONS = ("ro", "fsname=arbora-catalog")

#: The open flags that mean a write; every one of them refuses ``EROFS``.
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


class MountUnavailable(Exception):
    """The host cannot serve the mount: exit with ``FUSE_UNAVAILABLE``."""


def _import_binding() -> Any:
    """The binding module, imported only when a mount is served (R008.6).

    A host without the binding — or without the headers it builds against —
    refuses here with :class:`MountUnavailable`; the other ``tools``
    subcommands never import it.
    """
    try:
        module = importlib.import_module("pyfuse3")
        asyncio_layer = importlib.import_module("pyfuse3.asyncio")
    except ImportError as error:
        raise MountUnavailable() from error
    asyncio_layer.enable()
    return module


@dataclass
class _Handle:
    """One open handle: the path it serves and its verified bytes (R008.6)."""

    path: str
    data: bytes | None = None


class MountOperations:
    """The kernel-call mapping over the view (R008.6).

    Every method maps one kernel call onto one operations-layer call and
    adds only the inode number, the open handle and the attribute record.
    A view refusal reaches the kernel as its errno; a handler the view does
    not serve refuses ``ENOSYS``, so the kernel handles it itself.
    """

    supports_dot_lookup: bool = True
    enable_writeback_cache: bool = False
    enable_acl: bool = False

    def __init__(self, view: CatalogView, binding: Any) -> None:
        self._view = view
        self._binding = binding
        self._root_inode = int(getattr(binding, "ROOT_INODE", 1))
        self._paths: dict[int, str] = {self._root_inode: ""}
        # The root is known from the start, so ``..`` at the root answers root.
        self._inodes: dict[str, int] = {"": self._root_inode}
        self._handles: dict[int, _Handle] = {}
        self._next_inode = self._root_inode + 1
        self._next_fh = 1

    # -- inode and handle bookkeeping ------------------------------------------

    def _path_for(self, inode: int) -> str:
        path = self._paths.get(int(inode))
        if path is None:
            raise self._binding.FUSEError(errno.ENOENT)
        return path

    def _register(self, node: CatalogNode) -> int:
        """The inode of one node, allocated on first sight."""
        known = self._inodes.get(node.path)
        if known is not None:
            return known
        inode = self._next_inode
        self._next_inode += 1
        self._paths[inode] = node.path
        self._inodes[node.path] = inode
        return inode

    def _fuse(self, error: ViewRefused) -> Any:
        return self._binding.FUSEError(error.code)

    # -- the kernel calls (R008.6) ---------------------------------------------

    def init(self) -> None:
        """The binding calls this just before serving; the view needs no init."""

    async def getattr(self, inode: int, ctx: Any = None) -> Any:
        return await self._attributes(inode, ctx)

    async def _attributes(self, inode: int, ctx: Any = None) -> Any:
        path = self._path_for(inode)
        try:
            node = await self._view.stat(path)
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        entry = self._binding.EntryAttributes()
        attrs = await self._view.attributes(node.path)
        entry.st_ino = int(inode)
        entry.st_mode = (
            stat.S_IFDIR | node.mode if node.is_dir else stat.S_IFREG | node.mode
        )
        entry.st_size = attrs.size
        entry.st_nlink = 1
        entry.entry_timeout = attrs.entry_timeout
        entry.attr_timeout = attrs.attr_timeout
        uid = getattr(ctx, "uid", None)
        gid = getattr(ctx, "gid", None)
        entry.st_uid = int(uid) if uid is not None else os.getuid()
        entry.st_gid = int(gid) if gid is not None else os.getgid()
        now = time.time_ns()
        entry.st_atime_ns = now
        entry.st_mtime_ns = now
        entry.st_ctime_ns = now
        return entry

    async def lookup(self, parent_inode: int, name: bytes, ctx: Any) -> Any:
        if name == b".":
            return await self._attributes(parent_inode, ctx)
        if name == b"..":
            grandparent = _parent_path(self._path_for(parent_inode))
            inode = self._inodes.get(grandparent)
            if inode is None:
                raise self._binding.FUSEError(errno.ENOENT)
            return await self._attributes(inode, ctx)
        parent_path = self._path_for(parent_inode)
        try:
            node = await self._view.lookup(parent_path, _decode(name))
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        except UnicodeDecodeError:
            raise self._binding.FUSEError(errno.ENOENT) from None
        self._register(node)
        return await self._attributes(self._inodes[node.path], ctx)

    async def opendir(self, inode: int, ctx: Any) -> int:
        path = self._path_for(inode)
        try:
            node = await self._view.stat(path)
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        if not node.is_dir:
            raise self._binding.FUSEError(errno.ENOTDIR)
        handle = self._next_fh
        self._next_fh += 1
        self._handles[handle] = _Handle(path)
        return handle

    async def readdir(self, fh: int, start_id: int, token: Any) -> None:
        handle = self._handles.get(int(fh))
        if handle is None:
            raise self._binding.FUSEError(errno.ENOENT)
        try:
            children = await self._view.readdir(handle.path)
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        position = 0
        for name, node in children:
            position += 1
            if position <= start_id:
                continue
            inode = self._register(node)
            entry = await self._entry(inode, node)
            self._binding.readdir_reply(token, _encode(name), entry, position)

    async def _entry(self, inode: int, node: CatalogNode) -> Any:
        """The attribute record of a known node, for a directory reply."""
        attrs = await self._view.attributes(node.path)
        entry = self._binding.EntryAttributes()
        entry.st_ino = inode
        entry.st_mode = (
            stat.S_IFDIR | node.mode if node.is_dir else stat.S_IFREG | node.mode
        )
        entry.st_size = attrs.size
        entry.st_nlink = 1
        entry.entry_timeout = attrs.entry_timeout
        entry.attr_timeout = attrs.attr_timeout
        now = time.time_ns()
        entry.st_atime_ns = now
        entry.st_mtime_ns = now
        entry.st_ctime_ns = now
        return entry

    async def open(self, inode: int, flags: int, ctx: Any) -> Any:
        path = self._path_for(inode)
        if flags & _WRITE_FLAGS:
            raise self._binding.FUSEError(errno.EROFS)
        try:
            node = await self._view.stat(path)
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        if node.is_dir:
            raise self._binding.FUSEError(errno.EISDIR)
        try:
            content = await self._view.read(path)
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        handle = self._next_fh
        self._next_fh += 1
        self._handles[handle] = _Handle(path, content)
        return self._binding.FileInfo(fh=handle, direct_io=True, keep_cache=False)

    async def read(self, fh: int, off: int, size: int) -> bytes:
        handle = self._handles.get(int(fh))
        if handle is None or handle.data is None:
            raise self._binding.FUSEError(errno.ENOENT)
        return handle.data[off : off + size]

    async def release(self, fh: int) -> None:
        self._handles.pop(int(fh), None)

    async def releasedir(self, fh: int) -> None:
        self._handles.pop(int(fh), None)

    async def flush(self, fh: int) -> None:
        """A read-only mount flushes nothing."""

    async def fsync(self, fh: int, _datasync: bool) -> None:
        """A read-only mount syncs nothing; the binding passes the flag."""

    async def fsyncdir(self, fh: int, _datasync: bool) -> None:
        """A read-only mount syncs nothing; the binding passes the flag."""

    async def forget(self, entries: Any = None) -> None:
        """The kernel dropping an inode; the view keeps no inode state."""

    async def getxattr(self, inode: int, name: bytes, ctx: Any = None) -> bytes:
        path = self._path_for(inode)
        try:
            return await self._view.getxattr(path, _decode(name))
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        except UnicodeDecodeError:
            raise self._binding.FUSEError(errno.ENODATA) from None

    async def listxattr(self, inode: int, ctx: Any = None) -> Sequence[bytes]:
        """The attribute names of one node; the binding joins them for the kernel."""
        path = self._path_for(inode)
        try:
            names = await self._view.listxattr(path)
        except ViewRefused as refusal:
            raise self._fuse(refusal) from None
        return [_encode(name) for name in names]

    async def statfs(self, ctx: Any) -> Any:
        stats_class = getattr(self._binding, "StatvfsData", None)
        if stats_class is None:
            raise self._binding.FUSEError(errno.ENOSYS)
        stats = stats_class()
        stats.f_bsize = 4096
        stats.f_frsize = 4096
        stats.f_blocks = 1
        stats.f_bfree = 1
        stats.f_bavail = 1
        stats.f_files = 1
        stats.f_ffree = 1
        stats.f_favail = 1
        stats.f_namemax = 255
        return stats

    def __getattr__(self, name: str) -> Callable[..., NoReturn]:
        """A handler the view does not serve refuses ``ENOSYS`` (R008.6)."""
        if name.startswith("_"):
            raise AttributeError(name)

        def _refuse(*_args: Any, **_kwargs: Any) -> NoReturn:
            raise self._binding.FUSEError(errno.ENOSYS)

        return _refuse


def _decode(name: bytes) -> str:
    return name.decode("utf-8")


def _encode(name: str) -> bytes:
    return name.encode("utf-8")


def _parent_path(path: str) -> str:
    return path.rpartition("/")[0]


async def serve_mount(view: CatalogView, mountpoint: str, binding: Any = None) -> None:
    """Serve the mounted view until the mount closes (R008.6).

    ``binding`` overrides the binding module for a test double; the console
    entry never injects it. The mount is read-only at the mount itself; the
    command blocks until the mount closes, then answers success.
    """
    module = binding if binding is not None else _import_binding()
    operations = MountOperations(view, module)
    options = set(getattr(module, "default_options", frozenset()))
    options.update(_MOUNT_EXTRA_OPTIONS)
    init_errors: tuple[type[BaseException], ...] = (OSError, RuntimeError)
    fuse_error = getattr(module, "FUSEError", None)
    if isinstance(fuse_error, type) and issubclass(fuse_error, BaseException):
        init_errors = (OSError, fuse_error)
    try:
        module.init(operations, mountpoint, options)
    except init_errors as error:
        raise MountUnavailable() from error
    try:
        await module.main()
    finally:
        module.close()
