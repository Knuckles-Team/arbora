"""A boot phase logs how long it took (ARBORA-RELEASE-R001.5)."""

from __future__ import annotations

import logging

import pytest

from arbora.observability.boot_phases import boot_phase

pytestmark = pytest.mark.spec("ARBORA-RELEASE-R001.5")


def test_a_phase_logs_its_name_labels_and_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG, logger="arbora.boot.phase"):
        with boot_phase("pack_import", connector="scion-sdk"):
            pass

    (record,) = caplog.records
    assert record.levelno == logging.DEBUG
    message = record.getMessage()
    assert message.startswith("boot phase pack_import took ")
    assert message.endswith(" s connector=scion-sdk")


def test_a_phase_logs_its_time_even_when_it_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG, logger="arbora.boot.phase"):
        with pytest.raises(TimeoutError):
            with boot_phase("engine_ready"):
                raise TimeoutError

    assert [r.getMessage().split(" took ")[0] for r in caplog.records] == [
        "boot phase engine_ready"
    ]


def test_a_mark_logs_its_name_and_the_seconds_since_the_process_started(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from arbora.observability.boot_phases import boot_mark, process_age_s

    with caplog.at_level(logging.DEBUG, logger="arbora.boot.phase"):
        boot_mark("host_context_built")

    (record,) = caplog.records
    message = record.getMessage()
    assert message.startswith("boot mark host_context_built at ")
    assert message.endswith(" s since process start")
    assert process_age_s() > 0.0
