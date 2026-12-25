"""What the build prepares counts only for exactly its origin (ARBORA-HOST-R010.10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.core.prepared import read_prepared, write_prepared

ORIGIN = {"a-library": "1.0"}


@pytest.mark.spec("ARBORA-HOST-R010.10")
def test_a_value_is_read_for_the_versions_that_it_was_made_from(tmp_path: Path) -> None:
    write_prepared("thing", ORIGIN, [1, {"b": None}], tmp_path)
    assert read_prepared("thing", ORIGIN, tmp_path) == [1, {"b": None}]
    assert read_prepared("thing", {"a-library": "1.1"}, tmp_path) is None
    assert read_prepared("thing", {}, tmp_path) is None


@pytest.mark.spec("ARBORA-HOST-R010.10")
@pytest.mark.parametrize("text", ["", "{", "[]", "null", '{"origin": {}}', "\x00"])
def test_a_broken_file_is_named_and_the_start_works_it_out(
    tmp_path: Path, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "thing.json").write_text(text)
    assert read_prepared("thing", ORIGIN, tmp_path) is None
    assert "thing" in caplog.text


@pytest.mark.spec("ARBORA-HOST-R010.10")
@pytest.mark.parametrize("key", ["origin", "value"])
def test_a_changed_file_does_not_count(
    tmp_path: Path, key: str, caplog: pytest.LogCaptureFixture
) -> None:
    path = write_prepared("thing", {"a-library": "0.9"}, {"x": 1}, tmp_path)
    document = json.loads(path.read_text())
    document[key] = ORIGIN if key == "origin" else {"x": 2}
    path.write_text(json.dumps(document))
    origin = ORIGIN if key == "origin" else {"a-library": "0.9"}
    assert read_prepared("thing", origin, tmp_path) is None
    assert "damaged" in caplog.text


@pytest.mark.spec("ARBORA-HOST-R010.10")
def test_a_missing_file_is_no_fault(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert read_prepared("thing", ORIGIN, tmp_path) is None
    assert caplog.text == ""
