"""The model profile of an eval run: the endpoint is never written in the repository (ARBORA-FLEET-R094.1)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from arbora.core.environment import read_reference

EVAL_PROFILE_INVALID = "EVAL_PROFILE_INVALID"
EVAL_ENDPOINT_UNSET = "EVAL_ENDPOINT_UNSET"
REFERENCE_PROFILE = "reference"
_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]{1,127}$")
#: A value that is an address, not the name of a variable.
_ADDRESS = re.compile(r"(://|^\d{1,3}(\.\d{1,3}){3}|[/:@])")


class EvalProfileInvalid(ValueError):
    code = EVAL_PROFILE_INVALID

    def __init__(self, field: str, reason: str) -> None:
        self.field = field
        super().__init__(f"{EVAL_PROFILE_INVALID}: {field}: {reason}")


class EvalEndpointUnset(RuntimeError):
    code = EVAL_ENDPOINT_UNSET

    def __init__(self, variable: str) -> None:
        self.variable = variable
        super().__init__(f"{EVAL_ENDPOINT_UNSET}: {variable} is empty")


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    model_id: str = Field(min_length=1, max_length=256)
    endpoint_env: str
    api_key_env: str
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    seed: int = 0
    max_output_tokens: int = Field(ge=1, le=65536)
    max_turns: int = Field(ge=1, le=100)

    @field_validator("endpoint_env", "api_key_env")
    @classmethod
    def _names_a_variable(cls, value: str) -> str:
        if not _VARIABLE.match(value) or _ADDRESS.search(value):
            raise ValueError("must be the name of an environment variable")
        return value


def parse_profile(raw: object) -> Profile:
    try:
        return Profile.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(p) for p in first["loc"]) or "(profile)"
        raise EvalProfileInvalid(field, str(first["msg"])) from exc


def load_profile(root: Path, name: str = REFERENCE_PROFILE) -> Profile:
    """The profile ``<root>/profiles/<name>.yaml``."""
    path = root / "profiles" / f"{name}.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise EvalProfileInvalid("(file)", f"{path.name} is unreadable") from exc
    return parse_profile(raw)


def resolve_endpoint(profile: Profile, environ: Mapping[str, str] | None = None) -> str:
    """The endpoint URL held in the named variable; empty refuses ``EVAL_ENDPOINT_UNSET``."""
    value = (
        environ.get(profile.endpoint_env, "")
        if environ is not None
        else str(read_reference(profile.endpoint_env) or "")
    )
    if not value.strip():
        raise EvalEndpointUnset(profile.endpoint_env)
    return value.strip()
