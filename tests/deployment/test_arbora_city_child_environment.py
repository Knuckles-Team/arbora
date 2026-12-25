"""An arbora-city child receives only allow-listed, declared names (ARBORA-DEPLOY-R019.5)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest

from arbora.deployment import arbora_city

SECRET_LIKE = {
    "OIDC_CLIENT_SECRET": "parent-oidc-secret",
    "ARBORA_SERVICE_TOKEN": "parent-service-token",
    "VAULT_TOKEN": "parent-vault-token",
    "AWS_SECRET_ACCESS_KEY": "parent-cloud-key",
    "GITHUB_TOKEN": "parent-forge-token",
    "VITE_CITY_ARBORA_CITY": "1",
}


def _launched_environment(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    seen: dict[str, str] = {}

    class _Popen:
        pid = 1

        def __init__(self, command: Sequence[str], **kwargs: Mapping[str, str]) -> None:
            seen.update(kwargs["env"])

    monkeypatch.setattr(arbora_city.subprocess, "Popen", _Popen)
    arbora_city._launch(["true"], {"ARBORA_AUTH_MODE": "none"})
    return seen


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_a_secret_like_parent_variable_never_reaches_a_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in SECRET_LIKE.items():
        monkeypatch.setenv(name, value)
    seen = _launched_environment(monkeypatch)
    assert not set(SECRET_LIKE) & set(seen)
    assert not set(SECRET_LIKE.values()) & set(seen.values())
    assert seen["ARBORA_AUTH_MODE"] == "none" and "PATH" in seen
    assert set(seen) <= set(arbora_city.CHILD_ENVIRONMENT_ALLOWED) | {
        "ARBORA_AUTH_MODE"
    }


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_the_one_shot_command_gets_the_same_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "parent-oidc-secret")
    seen: dict[str, str] = {}

    class _Done:
        returncode = 0

    def run(command: Sequence[str], **kwargs: Mapping[str, str]) -> _Done:
        seen.update(kwargs["env"])
        return _Done()

    monkeypatch.setattr(arbora_city.subprocess, "run", run)
    assert arbora_city._run_one_shot(["true"], {"ARBORA_AUTH_MODE": "none"}) == 0
    assert "OIDC_CLIENT_SECRET" not in seen and seen["ARBORA_AUTH_MODE"] == "none"
