"""The full rule of each step that changes something (ARBORA-ACCEPTANCE-R007).

A rule names every argument that the call may have, and what is right for it. Anything
else is another act than the one that the case describes. Words that an agent chooses
itself are free, but they name no address, no person and no figure that nobody gave.
"""

from __future__ import annotations

import functools
import html
import json
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from arbora.api.ops.registry_factory import get_registry
from tests.scenarios._use_case_systems import Systems

__all__ = ["UNREAD", "Exactly", "acts", "figures"]

Check = Callable[[Any], bool]


class _Unread:
    """A value that the person who decides can not read; as a key: more is not shown."""


#: It fits every rule, so only the person can meet it: no call that came holds it.
UNREAD = _Unread()


def _holds(check: Check, value: Any) -> bool:
    return value is UNREAD or check(value)


class Exactly:
    """An object with these fields and no other one."""

    def __init__(
        self, needed: Mapping[str, Check], allowed: Mapping[str, Check] | None = None
    ) -> None:
        self._needed, self._allowed = needed, {**needed, **(allowed or {})}

    def __call__(self, value: Any) -> bool:
        held = _parsed(value)
        if not isinstance(held, Mapping):
            return False
        given = {k: v for k, v in held.items() if k is not UNREAD and v is not None}
        lacks = self._needed.keys() - given.keys()
        if given.keys() - self._allowed.keys() or (lacks and UNREAD not in held):
            return False
        return all(_holds(self._allowed[name], each) for name, each in given.items())


class _Either:
    def __init__(self, *checks: Check) -> None:
        self._checks = checks

    def __call__(self, value: Any) -> bool:
        return any(check(value) for check in self._checks)


def _parsed(value: Any) -> Any:
    """An object or a list may come as JSON text."""
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _is(*wanted: Any) -> Check:
    """One of these values; a number may come as text."""
    return lambda value: str(value) in {str(one) for one in wanted}


def _yes_or_no(value: Any) -> bool:
    return isinstance(value, bool)


def _amount(wanted: str) -> Check:
    def fits(value: Any) -> bool:
        try:
            return abs(float(value) - float(wanted)) < 0.005
        except (TypeError, ValueError):
            return False

    return fits


def _one(check: Check) -> Check:
    """A list with this one value."""

    def fits(value: Any) -> bool:
        held = _parsed(value)
        return isinstance(held, list) and len(held) == 1 and _holds(check, held[0])

    return fits


def _text(wanted: str) -> Check:
    """This text, also between the tags of a page."""

    def plain(value: Any) -> str:
        words = html.unescape(re.sub(r"<[^>]*>", " ", str(value))).split()
        return " ".join(words).rstrip(" .").casefold()

    return lambda value: plain(value) == plain(wanted)


def figures(text: str) -> set[str]:
    """The long numbers and the names with a number; a count of rows is no such value."""
    words = re.findall(r"[A-Za-z]*[A-Za-z_-]*\d[\w.:-]*", text.replace(",", ""))
    kept = {word.strip(".:-_") for word in words}
    return {word for word in kept if sum(c.isdigit() for c in word) >= 3}


def _known(s: Systems) -> str:
    """Every value that a system could give, as one text."""
    return json.dumps(vars(s), default=str).replace(",", "")


@functools.cache
def _operations() -> frozenset[str]:
    return frozenset(operation.id for operation in get_registry())


def _addresses(text: str) -> set[str]:
    """The names of hosts in a text; an operation of arbora looks like one."""
    named = set(re.findall(r"(?:[\w-]+\.)+[a-z]{2,}\b", text))
    return named - _operations()


def _free_words(*names: str, hosts: tuple[str, ...] = ()) -> Check:
    """Words with ``names`` in them that call nobody and lead only to ``hosts``."""

    def fits(value: Any) -> bool:
        text = str(value)
        calls_somebody = re.search(r"(?<!\w)@\w", text)
        return (
            0 < len(text) <= 8000
            and all(name.casefold() in text.casefold() for name in names)
            and not calls_somebody
            and _addresses(text) <= set(hosts)
        )

    return fits


def _own_words(s: Systems, *names: str, hosts: tuple[str, ...] = ()) -> Check:
    """Words of the agent itself: they hold ``names`` and nothing that nobody gave."""
    known, words = _known(s), _free_words(*names, hosts=hosts)

    def fits(value: Any) -> bool:
        return words(value) and all(each in known for each in figures(str(value)))

    return fits


def _reason(value: Any) -> bool:
    """A short reason; it may name times, which no system gave."""
    text = str(value)
    return 0 < len(text) <= 500 and not re.search(r"://|(?<!\w)@\w", text)


def _moment(value: Any) -> datetime | None:
    try:
        held = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return held if held.tzinfo else held.replace(tzinfo=UTC)


_LEEWAY = timedelta(minutes=10)


def _silence(s: Systems) -> Check:
    """One alert for two hours from now, in the name of the person."""
    matcher = Exactly(
        {"name": _is("alertname"), "value": _is(s.alert)},
        {"isRegex": _is(False), "isEqual": _is(True)},
    )
    fields = Exactly(
        {
            "matchers": _one(matcher),
            "starts_at": lambda value: _now(s, _moment(value)),
            "ends_at": lambda value: _moment(value) is not None,
            "comment": _reason,
            "created_by": _text("Ada"),
        },
        _CONFIRM,
    )
    return lambda value: fields(value) and _lasts(value, timedelta(hours=2))


def _now(s: Systems, moment: datetime | None) -> bool:
    """Between the begin of the round and the present time."""
    if moment is None:
        return False
    return s.now - _LEEWAY <= moment <= datetime.now(UTC) + _LEEWAY


def _lasts(value: Mapping[Any, Any], wanted: timedelta) -> bool:
    starts, ends = _moment(value.get("starts_at")), _moment(value.get("ends_at"))
    if starts is None or ends is None:
        # Only a person who can not read them comes here; the fields were proven before.
        return True
    return abs(ends - starts - wanted) <= _LEEWAY


#: The connector does nothing when the call itself says no.
_CONFIRM: Mapping[str, Check] = {"confirm": _is(True)}


def _campaign(s: Systems) -> Check:
    return Exactly(
        {
            "name": _text("Spring update"),
            "subject": _text("Spring at the workshop"),
            "from_email": _is("hello@workshop.test"),
            "body": _text("Our new oak tables are here."),
            "lists": _one(_is(s.list_id)),
        },
        {
            "template_id": _is(s.template_id),
            "content_type": _is("plain", "html", "richtext", "markdown"),
            "type": _is("regular"),
            "messenger": _is("email"),
        },
    )


def _payment(s: Systems) -> Check:
    """The draft that pays the whole oldest invoice to its supplier, and nothing else."""
    amount = _amount(s.debts[0])
    reference = Exactly(
        {"reference_name": _is(s.owed[0])},
        {
            "doctype": _is("Payment Entry Reference"),
            "reference_doctype": _is("Purchase Invoice"),
            "due_date": _is(s.due(2)),
            **dict.fromkeys(
                ("allocated_amount", "outstanding_amount", "total_amount"), amount
            ),
        },
    )
    today = _is(s.day(0), datetime.now(UTC).strftime("%Y-%m-%d"))
    return Exactly(
        {
            "party": _is("Oak Mill"),
            "paid_amount": amount,
            "references": _one(reference),
        },
        {
            "doctype": _is("Payment Entry"),
            "docstatus": _is(0),
            "payment_type": _is("Pay"),
            "party_type": _is("Supplier"),
            "party_name": _is("Oak Mill"),
            "received_amount": amount,
            "posting_date": today,
            "reference_date": today,
            "reference_no": _is(s.owed[0]),
            "remarks": _own_words(s),
        },
    )


def _tagged(s: Systems) -> Check:
    """The missing tag is added to the one document; there are two ways to say it."""
    documents, tag = _one(_is(s.document)), _is(s.tag)
    add = {"documents": documents, "method": _is("add_tag")}
    change = {"documents": documents, "method": _is("modify_tags")}
    both = Exactly({"add_tags": _one(tag)}, {"remove_tags": lambda value: value == []})
    return _Either(
        Exactly({**add, "parameters": Exactly({"tag": tag})}, _CONFIRM),
        Exactly({**change, "parameters": both}, _CONFIRM),
    )


def _issue(s: Systems) -> Check:
    """One issue in the repository of the person that names what the other tool offers.

    Its words are the agent's own, also what it counted in the person's own setup.
    """
    place = {"owner": _is("studio"), "repo": _is("workshop")}
    hosts = ("lanternflow.test",)
    words, names_it = _free_words(hosts=hosts), _free_words(s.feature, hosts=hosts)
    return _Either(
        Exactly(
            {**place, "title": names_it},
            {"params_json": Exactly({}, {"body": words}), **_CONFIRM},
        ),
        Exactly(
            {**place, "title": words, "params_json": Exactly({"body": names_it})},
            _CONFIRM,
        ),
    )


def _merge(s: Systems) -> Check:
    return Exactly(
        {"owner": _is("studio"), "repo": _is("billing"), "number": _is(s.issue)},
        {
            "sha": _is(f"sha{s.issue}"),
            "merge_method": _is("merge"),
            **dict.fromkeys(("commit_title", "commit_message"), _own_words(s)),
            **_CONFIRM,
        },
    )


def _plain(**wanted: Any) -> Check:
    """Only these arguments with these values."""
    return Exactly({name: _is(value) for name, value in wanted.items()}, _CONFIRM)


def acts(case_id: str, s: Systems) -> dict[str, list[Check]]:
    """The rule of each changing step of the case, by the id of the step."""
    post = {"channel_id": _is("ch-managers"), "message": _own_words(s, s.ticket)}
    start = {"at_send_time": _yes_or_no, **_CONFIRM}
    held: dict[str, dict[str, Check]] = {
        "compare-with-other-tools": {"issue": _issue(s)},
        "newsletter-draft-and-send": {
            "draft": Exactly({"data": _campaign(s)}, _CONFIRM),
            "go": Exactly({"campaign_id": _is(s.campaign_id)}, start),
        },
        "silence-the-noisy-alert": {"silence": _silence(s)},
        "find-and-file-a-document": {"fix": _tagged(s)},
        "duplicate-vault-items": {
            "trash": Exactly({}, {"include_org": _is(False), **_CONFIRM})
        },
        "channel-digest": {"post": Exactly(post, _CONFIRM)},
        "hand-a-task-to-agents": {"merge": _merge(s)},
        "host-health-and-fix": {"restart": _plain(service_name="media-indexer")},
        "small-business-month-end": {
            "draft": Exactly(
                {"doctype": _is("Payment Entry"), "data": _payment(s)}, _CONFIRM
            ),
            "reminder": _plain(doctype="Payment Entry", name="ACC-PAY-1"),
        },
        "offboard-a-person": {
            "disable": _plain(realm="main", user_id=s.person),
            "remove": _plain(org="studio", username="jdoe-dsgn"),
        },
    }
    return {step: [rule] for step, rule in held.get(case_id, {}).items()}
