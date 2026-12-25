"""The model route and the business profile that role runs follow (ARBORA-OPS-R918.75).

Both decide what a role run does: which model gets its content and which rules of the
business hold. An editor may write shared records at the engine, so neither stands there.
Arbora's own process keeps them, and an administrator sets them here. A record of the same
name in the shared space is never read.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.person_records import Kept, TenantRecords
from arbora.api.registry import Effect, OpSpec

Record = Literal["model_route", "business_profile"]
_Text = Annotated[str, Field(min_length=1, max_length=512)]
_Texts = Annotated[tuple[_Text, ...], Field(max_length=256)]

ROUTE_NAMESPACE = "model.route"
PROFILE_NAMESPACE = "business.profile"
#: Where each record stands. The reference of a role run names it like this.
PLACES: Mapping[str, tuple[str, str]] = MappingProxyType(
    {
        "model_route": (ROUTE_NAMESPACE, "route"),
        "business_profile": (PROFILE_NAMESPACE, "profile"),
    }
)


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LocalModel(_Closed):
    """The tenant's own model."""

    endpoint: _Text

    @field_validator("endpoint")
    @classmethod
    def _plain_address(cls, value: str) -> str:
        """An approver reads the address, so it holds no credential."""
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("not a web address")
        if "@" in parts.netloc or parts.query or parts.fragment:
            raise ValueError("the address holds more than host and path")
        return value


class Escalation(_Closed):
    """Which roles may use the hosted model, and for which reasons."""

    policy_id: _Text
    roles: _Texts
    reasons: _Texts


class ModelRoute(_Closed):
    local: LocalModel | None = None
    escalation: Escalation | None = None


class BusinessProfile(_Closed):
    entity: Any = None
    brand: Any = None
    products: Any = None
    policies: Any = None
    owners: Any = None
    approval_matrix: Any = None
    claim_rules: Any = None


_SHAPES: Mapping[str, type[BaseModel]] = MappingProxyType(
    {"model_route": ModelRoute, "business_profile": BusinessProfile}
)


class RoleSettingsGetParams(Params):
    record: Record


class RoleSettingsSetParams(Params):
    record: Record
    #: An empty value removes what was set.
    value: dict[str, Any]
    #: The version that was read; 0 while nothing was ever set.
    expected_version: int = Field(ge=0)


class RoleSettingsResult(Params):
    value: dict[str, Any]


def _records(context: Any, record: str) -> tuple[TenantRecords, str]:
    namespace, name = PLACES[record]
    return TenantRecords(context, namespace), name


async def role_setting(context: Any, record: str) -> Kept:
    """What an administrator set, or no value."""
    records, name = _records(context, record)
    kept = await records.read(name)
    return Kept(kept.value or None, kept.version)


def _checked(record: str, value: Mapping[str, Any]) -> dict[str, Any]:
    """``value`` with exactly the fields that arbora reads."""
    try:
        shaped = _SHAPES[record].model_validate(dict(value))
    except ValidationError as wrong:
        where = ".".join(map(str, ("value", *wrong.errors()[0]["loc"])))
        raise OperationRefused("INVALID_ARGUMENT", {"field": where}) from None
    return shaped.model_dump(mode="json", exclude_unset=True)


async def handle_role_settings_get(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    kept = await role_setting(context, params["record"])
    return {"value": {"value": dict(kept.value or {}), "version": kept.version}}


async def handle_role_settings_set(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    value = _checked(params["record"], params["value"])
    records, name = _records(context, params["record"])
    expected = params["expected_version"]
    written = await records.swap(name, value, expected)
    if written.value is None:
        raise OperationRefused("REVISION_CONFLICT", {"expected_version": expected})
    return {"value": {"value": value, "version": written.version}}


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="roles.settings.get",
            summary="Read the model route or the business profile that role runs follow",
            examples=("which model do our role runs use",),
            params=RoleSettingsGetParams,
            result=RoleSettingsResult,
            handler="arbora.api.ops.role_settings.handle_role_settings_get",
            scope="ops:admin",
        ),
        build_write_op(
            op_id="roles.settings.set",
            summary="Set the model route or the business profile that role runs follow",
            examples=("set the business profile for our roles",),
            params=RoleSettingsSetParams,
            result=RoleSettingsResult,
            handler="arbora.api.ops.role_settings.handle_role_settings_set",
            scope="ops:admin",
            effect=Effect.ADMIN,
        ),
    )


specs = operations

__all__ = [
    "PLACES",
    "RoleSettingsGetParams",
    "RoleSettingsSetParams",
    "handle_role_settings_get",
    "handle_role_settings_set",
    "operations",
    "role_setting",
]
