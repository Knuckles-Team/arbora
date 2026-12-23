"""Pure port-allocation regressions: no sockets or native processes are started."""

from __future__ import annotations

from typing import Any

import pytest

from tests import test_real_boot as boot


class _RecyclingSockets:
    """Immediately reuse released ports, exposing sequential allocation bugs."""

    def __init__(self) -> None:
        self.sockets: list[_Socket] = []
        self.bound: set[int] = set()
        self.simultaneous: list[int] = []

    def __call__(self, family: int, kind: int) -> _Socket:
        assert (family, kind) == (boot.socket.AF_INET, boot.socket.SOCK_STREAM)
        sock = _Socket(self)
        self.sockets.append(sock)
        return sock


class _Socket:
    def __init__(self, owner: _RecyclingSockets) -> None:
        self.owner = owner
        self.port: int | None = None
        self.closed = False

    def __enter__(self) -> _Socket:
        return self

    def __exit__(self, *_: Any) -> None:
        self.closed = True
        if self.port is not None:
            self.owner.bound.remove(self.port)

    def bind(self, address: tuple[str, int]) -> None:
        host, port = address
        assert host == "127.0.0.1" and port in boot._FIXTURE_PORTS
        if port in self.owner.bound:
            raise OSError("fixture bind failed")
        self.port = port
        self.owner.bound.add(self.port)
        self.owner.simultaneous.append(len(self.owner.bound))

    def getsockname(self) -> tuple[str, int]:
        assert self.port is not None
        return "127.0.0.1", self.port


def _allocate(
    monkeypatch: pytest.MonkeyPatch, sockets: _RecyclingSockets, ports: list[int]
) -> None:
    """The next ports that the random choice offers, on the doubled sockets."""
    monkeypatch.setattr(boot.socket, "socket", sockets)
    monkeypatch.setattr(boot.random, "sample", lambda _range, _count: list(ports))


def test_ports_are_distinct_and_reservations_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sockets = _RecyclingSockets()
    _allocate(monkeypatch, sockets, [21000, 21001, 21002])

    assert boot._free_ports(3) == (21000, 21001, 21002)
    assert sockets.simultaneous == [1, 2, 3]
    assert not sockets.bound
    assert all(sock.closed for sock in sockets.sockets)


def test_without_a_free_port_every_reservation_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sockets = _RecyclingSockets()
    _allocate(monkeypatch, sockets, [21000])  # the second time it is taken

    with pytest.raises(RuntimeError, match="^no port is free$"):
        boot._free_ports(2)
    assert len(sockets.sockets) == 2
    assert not sockets.bound
    assert all(sock.closed for sock in sockets.sockets)


def test_single_port_keeps_existing_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    sockets = _RecyclingSockets()
    _allocate(monkeypatch, sockets, [21000])

    assert boot._free_port() == 21000
    assert len(sockets.sockets) == 1
    assert sockets.sockets[0].closed
