"""The model is a profile parameter and the endpoint is never in the repository (ARBORA-FLEET-R094.1)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from arbora.evals.profile import (
    EvalEndpointUnset,
    EvalProfileInvalid,
    load_profile,
    parse_profile,
    resolve_endpoint,
)

ROOT = Path(__file__).resolve().parents[2] / "evals" / "mcp-first-try"
GOOD = {
    "name": "reference",
    "model_id": "small-model",
    "endpoint_env": "EVAL_MODEL_ENDPOINT",
    "api_key_env": "EVAL_MODEL_API_KEY",
    "temperature": 0,
    "seed": 3,
    "max_output_tokens": 512,
    "max_turns": 8,
}


@pytest.mark.spec("ARBORA-FLEET-R094.1")
def test_profile_names_env_variables_not_endpoints_and_faults_are_typed() -> None:
    profile = load_profile(ROOT)
    assert profile.name == "reference" and profile.temperature == 0
    text = (ROOT / "profiles" / "reference.yaml").read_text(encoding="utf-8")
    assert not re.search(r"https?://|\d+\.\d+\.\d+\.\d+|\.local\b|\.lan\b", text)

    faults = {
        "endpoint_env": {**GOOD, "endpoint_env": "https://models.example/v1"},
        "api_key_env": {**GOOD, "api_key_env": "lower_case"},
        "max_turns": {**GOOD, "max_turns": 0},
        "temperature": {**GOOD, "temperature": -1},
        "extra": {**GOOD, "extra": 1},
        "seed": {k: v for k, v in GOOD.items() if k != "model_id"},
    }
    for field, body in faults.items():
        with pytest.raises(EvalProfileInvalid) as raised:
            parse_profile(body)
        assert raised.value.code == "EVAL_PROFILE_INVALID"
    assert parse_profile(GOOD).seed == 3

    with pytest.raises(EvalEndpointUnset) as unset:
        resolve_endpoint(parse_profile(GOOD), {"EVAL_MODEL_ENDPOINT": " "})
    assert unset.value.code == "EVAL_ENDPOINT_UNSET"
    assert unset.value.variable == "EVAL_MODEL_ENDPOINT"
    assert (
        resolve_endpoint(parse_profile(GOOD), {"EVAL_MODEL_ENDPOINT": "http://x/v1"})
        == "http://x/v1"
    )


@pytest.mark.spec("ARBORA-FLEET-R094.1")
def test_a_missing_profile_file_is_a_typed_refusal(tmp_path: Path) -> None:
    (tmp_path / "profiles").mkdir()
    with pytest.raises(EvalProfileInvalid):
        load_profile(tmp_path, "absent")
    (tmp_path / "profiles" / "bad.yaml").write_text(
        yaml.safe_dump([1]), encoding="utf-8"
    )
    with pytest.raises(EvalProfileInvalid):
        load_profile(tmp_path, "bad")
