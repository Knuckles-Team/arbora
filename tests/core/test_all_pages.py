"""A list of the engine is read to its end (ARBORA-OPS-R918.1.1)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.core.all_pages import (
    PagesDoNotEnd,
    after_last_row,
    all_pages,
    all_pages_now,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.1.1")


def _page(cursor: Any) -> dict[str, Any]:
    """300 pages; only the last one holds anything."""
    at = int(cursor or 0)
    return {
        "items": ["last"] if at == 299 else [],
        "next_cursor": at + 1 if at < 299 else None,
    }


async def test_an_empty_page_with_a_place_to_go_on_is_not_the_end() -> None:
    async def read(cursor: Any) -> Any:
        return _page(cursor)

    assert [i async for page in all_pages(read) for i in page["items"]] == ["last"]
    assert [i for page in all_pages_now(_page) for i in page["items"]] == ["last"]


async def test_a_place_that_comes_twice_is_refused() -> None:
    async def read(_cursor: Any) -> Any:
        return {"next_cursor": "same"}

    with pytest.raises(PagesDoNotEnd):
        [page async for page in all_pages(read)]


def test_a_list_by_its_last_row_ends_with_the_first_short_page() -> None:
    rows = list(range(1, 8))

    def read(after: int | None) -> list[int]:
        return [row for row in rows if row > (after or 0)][:3]

    follow = after_last_row(3, str)
    pages = all_pages_now(lambda after: read(int(after) if after else None), follow)
    assert [row for page in pages for row in page] == rows
