"""The sealed file for connected accounts without a secret store (ARBORA-IDENTITY-R059.4)."""

from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

import pytest

from arbora.security import private_store
from arbora.security.private_store import STORE_FILE, PrivateStore, PrivateStoreRefused

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.4")

KEY = "connected-accounts.key"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "access"
    path.mkdir(mode=0o700)
    return path


def test_an_entry_survives_a_restart_and_is_sealed(folder: Path) -> None:
    PrivateStore(folder).set("token", "very secret")
    assert PrivateStore(folder).get("token") == "very secret"
    assert PrivateStore(folder).get("other") is None
    held = {path.name: path for path in folder.iterdir()}
    modes = {stat.S_IMODE(held[name].stat().st_mode) for name in (STORE_FILE, KEY)}
    assert modes == {0o600}
    assert b"very secret" not in held[STORE_FILE].read_bytes()
    assert not [name for name in held if name.endswith(".new")]


def test_an_entry_changes_only_from_what_is_expected(folder: Path) -> None:
    store = PrivateStore(folder)
    assert store.set_if_absent("a", "1")
    assert not store.set_if_absent("a", "2")
    assert not store.compare_and_set("a", "2", "3")
    assert store.compare_and_set("a", "1", "3")
    assert store.set_if_absent("b", "1")
    assert (store.delete("a"), store.delete("a")) == (True, False)
    assert (store.get("a"), store.get("b")) == (None, "1")


def test_changes_at_the_same_time_are_all_kept(folder: Path) -> None:
    names = [f"k{number}" for number in range(12)]
    threads = [
        threading.Thread(target=PrivateStore(folder).set, args=(name, name))
        for name in names
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [PrivateStore(folder).get(name) for name in names] == names


def _open_to_others(folder: Path) -> None:
    (folder / STORE_FILE).chmod(0o640)


def _open_key(folder: Path) -> None:
    (folder / KEY).chmod(0o604)


def _open_folder(folder: Path) -> None:
    folder.chmod(0o750)


def _link(folder: Path) -> None:
    real = folder.parent / "elsewhere"
    (folder / STORE_FILE).rename(real)
    (folder / STORE_FILE).symlink_to(real)


def _no_key(folder: Path) -> None:
    (folder / KEY).unlink()


def _short_key(folder: Path) -> None:
    (folder / KEY).write_bytes(b"short")


def _other_key(folder: Path) -> None:
    (folder / KEY).write_bytes(os.urandom(32))


def _damaged(folder: Path) -> None:
    (folder / STORE_FILE).write_bytes(b"x" * 40)


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (_open_to_others, "mode 0600"),
        (_open_key, "mode 0600"),
        (_open_folder, "mode 0700"),
        (_link, "plain file"),
        (_no_key, "its key"),
        (_short_key, "its key"),
        (_other_key, "with the key of this installation"),
        (_damaged, "with the key of this installation"),
    ],
)
def test_a_file_that_is_not_ours_alone_is_refused_and_kept(
    folder: Path, spoil: object, said: str
) -> None:
    store = PrivateStore(folder)
    store.set("token", "kept")
    spoil(folder)  # type: ignore[operator]
    before = (folder / STORE_FILE).read_bytes()
    for use in (lambda: store.get("token"), lambda: store.set("token", "new")):
        with pytest.raises(PrivateStoreRefused, match=said) as refused:
            use()
        assert "kept" not in str(refused.value)
    assert (folder / STORE_FILE).read_bytes() == before


def test_a_file_of_another_user_is_refused(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    PrivateStore(folder).set("token", "kept")
    info = (folder / STORE_FILE).stat()
    monkeypatch.setattr(private_store.os, "getuid", lambda: info.st_uid + 1)
    assert not private_store._own_only(info)


def test_a_write_that_breaks_leaves_the_old_file(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PrivateStore(folder)
    store.set("token", "old")

    def full(_handle: int) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(private_store.os, "fsync", full)
    with pytest.raises(OSError, match="no space"):
        store.set("token", "new")
    monkeypatch.undo()
    assert store.get("token") == "old"
    assert not list(folder.glob("*.new"))
