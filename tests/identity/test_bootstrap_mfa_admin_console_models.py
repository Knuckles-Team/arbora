"""Refusal tests for the .1 typed models: R004, R006, R007."""

from typing import Any

import pytest

from arbora.identity.admin_console import AdminConsoleTab
from arbora.identity.bootstrap import LoopbackBootstrapPrincipal
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.mfa import MfaEnrollment


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1"])
def test_bootstrap_accepts_loopback(host: str) -> None:
    assert LoopbackBootstrapPrincipal(bind_host=host).bind_host == host


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
@pytest.mark.parametrize(
    "host", ["10.0.0.5", "0.0.0.0", "::", "192.0.2.7", "localhost", "loopback.example"]
)
def test_bootstrap_refuses_non_loopback_without_acknowledgment(host: str) -> None:
    with pytest.raises(IdentityUnavailable):
        LoopbackBootstrapPrincipal(bind_host=host)


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
def test_bootstrap_has_no_exposure_acknowledgment_escape() -> None:
    """A non-loopback bind is refused in every case; no setting admits one."""
    escape: dict[str, Any] = {  # the escape no longer exists
        "bind_host": "10.0.0.5",
        "exposure_acknowledged": True,
    }
    with pytest.raises(TypeError):
        LoopbackBootstrapPrincipal(**escape)
    assert not hasattr(
        LoopbackBootstrapPrincipal(bind_host="127.0.0.1"), "exposure_acknowledged"
    )


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
def test_bootstrap_refuses_empty_host() -> None:
    with pytest.raises(IdentityUnavailable):
        LoopbackBootstrapPrincipal(bind_host="")


@pytest.mark.spec("ARBORA-IDENTITY-R006.1")
def test_mfa_enrollment_accepts_known_methods() -> None:
    enrollment = MfaEnrollment(principal_id="p1", methods=frozenset({"totp"}))
    assert "totp" in enrollment.methods


@pytest.mark.spec("ARBORA-IDENTITY-R006.1")
def test_mfa_enrollment_refuses_unknown_method() -> None:
    with pytest.raises(IdentityUnavailable):
        MfaEnrollment(principal_id="p1", methods=frozenset({"sms"}))


@pytest.mark.spec("ARBORA-IDENTITY-R006.1")
def test_mfa_enrollment_refuses_required_group_with_no_methods() -> None:
    with pytest.raises(IdentityUnavailable):
        MfaEnrollment(principal_id="p1", required_group="admins")


@pytest.mark.spec("ARBORA-IDENTITY-R007.1")
def test_admin_console_tab_accepts_known_name() -> None:
    assert AdminConsoleTab(name="policy").name == "policy"


@pytest.mark.spec("ARBORA-IDENTITY-R007.1")
def test_admin_console_tab_refuses_unknown_name() -> None:
    with pytest.raises(IdentityUnavailable):
        AdminConsoleTab(name="billing")
