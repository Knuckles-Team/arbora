"""The model is a profile parameter; the endpoint is never written (ARBORA-FLEET-R094.1).

A profile file under ``evals/mcp-first-try/profiles/`` names the environment
variables that hold the endpoint and key. It names no host, address or vendor
product.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arbora.evals.tasks import SUITE_ROOT

_ENV_NAME = r"^[A-Z][A-Z0-9_]{1,63}$"
_LITERAL_ENDPOINT = re.compile(r"://|\d{1,3}(?:\.\d{1,3}){3}|\bwww\.", re.IGNORECASE)


class EvalError(ValueError):
    """A typed harness refusal; ``code`` is the closed refusal code."""

    code = "EVAL_ERROR"

    def __init__(self, detail: str) -> None:
        super().__init__(f"{self.code}: {detail}")
        self.detail = detail


class EvalProfileInvalid(EvalError):
    code = "EVAL_PROFILE_INVALID"

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


class EvalEndpointUnset(EvalError):
    code = "EVAL_ENDPOINT_UNSET"

    def __init__(self, variable: str) -> None:
        super().__init__(variable)
        self.variable = variable


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    model_id: str = Field(min_length=1, max_length=128)
    endpoint_env: str = Field(pattern=_ENV_NAME)
    api_key_env: str = Field(pattern=_ENV_NAME)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    seed: int = Field(ge=0)
    max_output_tokens: int = Field(ge=1, le=65536)
    max_turns: int = Field(ge=1, le=256)


SUITE_ROOT_PROFILES = SUITE_ROOT / "profiles"


def profile_path(name: str, root: Path | None = None) -> Path:
    return (root or SUITE_ROOT) / "profiles" / f"{name}.yaml"


def parse_profile(raw: object) -> Profile:
    """Validate one profile document; the first faulty field is named."""
    if not isinstance(raw, Mapping):
        raise EvalProfileInvalid("<root>")
    for key, value in raw.items():
        if isinstance(value, str) and key not in {"endpoint_env", "api_key_env"}:
            if _LITERAL_ENDPOINT.search(value):
                raise EvalProfileInvalid(str(key))
    try:
        return Profile.model_validate(dict(raw))
    except ValidationError as exc:
        loc = exc.errors()[0]["loc"]
        raise EvalProfileInvalid(str(loc[0]) if loc else "<root>") from exc


def load_profile(name: str, root: Path | None = None) -> Profile:
    """Read profile ``name``; a fault names the field."""
    path = profile_path(name, root)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise EvalProfileInvalid("<file>") from exc
    profile = parse_profile(raw)
    if profile.name != name:
        raise EvalProfileInvalid("name")
    return profile


def resolve_endpoint(profile: Profile, env: Mapping[str, str]) -> str:
    """The endpoint URL held by the profile's variable; empty is refused."""
    value = (env.get(profile.endpoint_env) or "").strip()
    if not value:
        raise EvalEndpointUnset(profile.endpoint_env)
    return value
