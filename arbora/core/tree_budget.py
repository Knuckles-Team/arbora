"""The budget of a whole tree of agents, as plain values (ARBORA-A2A-R043.4).

A person gives a run a budget, or the operator does for each run that names none. The run
and every run below it spend from it. Before a model request a run reserves what the
request can use, and afterwards the reservation becomes what it did use. Nothing here reads
or writes: each function gives the next record of the account.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "NO_LIMIT",
    "Account",
    "Amount",
    "Holder",
    "ModelPrice",
    "Reservation",
    "TreeBudget",
    "began_with",
    "limit_shown",
]

#: What a record and a preview say about a tree without a budget.
NO_LIMIT = "no limit set"
_MICRO = 1_000_000


class TreeBudget(BaseModel):
    """What a tree of agents may use; a part that is not named has no limit."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={"examples": [{"tokens": 200_000}]},
    )

    #: Input and output tokens of all model requests together.
    tokens: int | None = Field(default=None, ge=1, strict=True)
    #: The cost of all model requests, in the currency of the prices of the models.
    cost: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    #: Seconds in which models and tools work, added up over all agents.
    seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _names_a_limit(self) -> TreeBudget:
        if not self.limits():
            raise ValueError("a budget names tokens, cost or seconds")
        return self

    def kept(self) -> dict[str, Any]:
        """The named parts only, as a record keeps them."""
        return self.model_dump(exclude_none=True)

    def limits(self) -> dict[str, float]:
        """The named limits in the units of the account."""
        named = {
            "tokens": self.tokens,
            "cost_micros": None if self.cost is None else round(self.cost * _MICRO),
            "seconds": self.seconds,
        }
        return {name: limit for name, limit in named.items() if limit is not None}

    def within(self, most: TreeBudget) -> TreeBudget:
        """This budget under the operator's maximum, which also bounds what is not named.

        Raises:
            ValueError: a named limit is higher; the text is its name.
        """
        named = self.kept()
        for name, limit in most.kept().items():
            if named.setdefault(name, limit) > limit:
                raise ValueError(name)
        return TreeBudget(**named)

    def raised_by(self, more: TreeBudget) -> TreeBudget:
        """This budget with the higher limits of ``more``.

        Raises:
            ValueError: ``more`` lowers a limit, or limits what had no limit.
        """
        named = more.kept()
        for name, limit in named.items():
            before = getattr(self, name)
            if before is None or limit <= before:
                raise ValueError(name)
        return self.model_copy(update=named)


class ModelPrice(BaseModel):
    """What the operator says that a model costs; nobody else knows it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: The cost of a million tokens. A model that costs nothing says ``0``.
    input_per_million: float = Field(ge=0, allow_inf_nan=False)
    output_per_million: float = Field(ge=0, allow_inf_nan=False)

    def cost_micros(self, tokens_in: int, tokens_out: int) -> int:
        return math.ceil(
            tokens_in * self.input_per_million + tokens_out * self.output_per_million
        )


def began_with(limit: Mapping[str, Any] | None) -> dict[str, Any]:
    """The budget that a tree gets at its start, as a person reads it."""
    return {"text": NO_LIMIT} if limit is None else {"limit": dict(limit)}


def limit_shown(budget: TreeBudget | None) -> dict[str, Any]:
    """The budget that a start would get, as a person reads it before."""
    return began_with(None if budget is None else budget.kept())


@dataclass(frozen=True, slots=True)
class Amount:
    """What was used, or what a request can use."""

    tokens: int = 0
    cost_micros: int = 0
    seconds: float = 0.0
    #: Requests to a model without a price; their cost is not known and never zero.
    unpriced: int = 0

    def __bool__(self) -> bool:
        return self != Amount()

    def plus(self, other: Amount) -> Amount:
        return Amount(
            self.tokens + other.tokens,
            self.cost_micros + other.cost_micros,
            round(self.seconds + other.seconds, 3),
            self.unpriced + other.unpriced,
        )


@dataclass(frozen=True, slots=True)
class Holder:
    """The run that holds a reservation, under the claim with which it works."""

    item_id: str
    fencing_token: int


@dataclass(frozen=True, slots=True)
class Reservation:
    """What one model request can use, until its use is known."""

    id: str
    holder: Holder
    amount: Amount


@dataclass(frozen=True, slots=True)
class Account:
    """What a tree used of its budget, and what its open requests can still use."""

    budget: TreeBudget
    spent: Amount = Amount()
    open: Mapping[str, Reservation] = field(default_factory=dict)
    #: The most output tokens of one request; the next one can write as much.
    longest_output: int = 0
    #: The limit that refused a request; no further one starts until a person raises it.
    used_up: str = ""

    def lacks(self, amount: Amount) -> str:
        """The limit that ``amount`` does not fit under, or nothing."""
        held = self.spent
        for one in self.open.values():
            held = held.plus(one.amount)
        after = held.plus(amount)
        return next(
            (
                name
                for name, limit in self.budget.limits().items()
                if getattr(after, name) > limit or getattr(held, name) >= limit
            ),
            "",
        )

    def left(self) -> dict[str, float]:
        """What no request used or holds, for each limit; the unused rest at the end."""
        held = self.spent
        for one in self.open.values():
            held = held.plus(one.amount)
        limits = self.budget.limits().items()
        return {name: max(0, limit - getattr(held, name)) for name, limit in limits}

    def reserved(self, new: Reservation) -> Account:
        """With ``new``; the same id again changes nothing."""
        return replace(self, open={**self.open, new.id: new})

    def settled(self, name: str, used: Amount, output: int = 0) -> Account:
        """With ``used`` in the place of the reservation ``name``.

        One that is not open any more was settled before, so it counts once.
        """
        if name not in self.open:
            return self
        left = {key: one for key, one in self.open.items() if key != name}
        longest = max(self.longest_output, output)
        spent = self.spent.plus(used)
        return replace(self, spent=spent, open=left, longest_output=longest)

    def earlier_of(self, holder: Holder) -> frozenset[Holder]:
        """The same run under earlier claims: its process then is gone."""
        return frozenset(
            one.holder
            for one in self.open.values()
            if one.holder.item_id == holder.item_id
            and one.holder.fencing_token < holder.fencing_token
        )

    def without(self, dead: frozenset[Holder]) -> Account:
        """With the reservations of ``dead`` runs spent in full: nobody knows their use."""
        account = self
        for name, one in self.open.items():
            if one.holder in dead:
                account = account.settled(name, one.amount)
        return account

    def refused(self, limit: str) -> Account:
        return replace(self, used_up=limit)

    def raised(self, more: TreeBudget) -> Account:
        """With a higher budget, so that requests start again."""
        return replace(self, budget=self.budget.raised_by(more), used_up="")

    def also(self, used: Amount) -> Account:
        """With what was used outside a reservation; it counts even over the budget."""
        return replace(self, spent=self.spent.plus(used))

    def goes_on(self, budget: TreeBudget) -> Account:
        """The account of a tree that goes on from this one, which has ended."""
        ended = self.without(frozenset(one.holder for one in self.open.values()))
        return replace(ended, budget=budget, used_up="")

    def record(self) -> dict[str, Any]:
        return {**asdict(self), "budget": self.budget.kept()}

    @classmethod
    def of_record(cls, kept: Mapping[str, Any]) -> Account:
        """The account as it was written.

        Raises:
            ValueError: it is not one that arbora wrote.
        """
        try:
            opened = {
                name: Reservation(
                    one["id"], Holder(**one["holder"]), Amount(**one["amount"])
                )
                for name, one in kept["open"].items()
            }
            return cls(
                TreeBudget(**kept["budget"]),
                Amount(**kept["spent"]),
                opened,
                int(kept["longest_output"]),
                str(kept["used_up"]),
            )
        except (AttributeError, KeyError, TypeError) as broken:
            raise ValueError("the account of the tree is not readable") from broken
