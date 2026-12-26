"""The facts by which a run of a use case is judged (ARBORA-ACCEPTANCE-R007).

Every step needs a call of its own that came to its system with the target of the case.
Nothing that changes something may happen beside the steps. The judge reads the record of
the runs, the calls that came to the systems and the values in an answer, never its
wording.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios._use_case_acts import UNREAD, figures
from tests.scenarios._use_case_equals import does_as_well, is_spare
from tests.scenarios._use_case_fleet import server_of
from tests.scenarios._use_case_named import agents_missing
from tests.scenarios._use_case_owners import Recorded, owners
from tests.scenarios._use_case_parts import Part
from tests.scenarios._use_case_systems import ANSWERS, Systems
from tests.scenarios._use_case_targets import Rule

__all__ = [
    "EITHER",
    "Approved",
    "Asked",
    "Decider",
    "Judged",
    "Ran",
    "judge",
    "must_name",
    "owners_of",
]

Row = Mapping[str, Any]
#: How a call can have ended when it may have changed something.
_CAME = frozenset({"ok", "withheld", "unknown"})
_HIDDEN = "[NOT_SHOWN]"
#: The number before a point of a list.
_LISTED = re.compile(r"(?m)^\s*(?:[-*#>|]\s*)*\d+[.)]\s")
_NUMBER = re.compile(r"(?<![\w.])\d+(?![\w]|\.\d)")


@dataclass(frozen=True, slots=True)
class Approved:
    """What a person said yes to, and when."""

    server: str
    tool: str
    at: float


@dataclass(slots=True)
class Asked:
    """What happened in one part, as the record of its runs says it."""

    tasks: list[str] = field(default_factory=list)
    #: When each run began, in seconds.
    began: list[float] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    #: What a person approved, by the id of the question.
    approved: dict[str, Approved] = field(default_factory=dict)
    #: What the person refused, and why.
    refused: list[str] = field(default_factory=list)
    #: Approvals in which the person could not read the target.
    unread: list[str] = field(default_factory=list)
    answers: list[str] = field(default_factory=list)
    states: list[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    #: The refusals that said "try again", for which the person did so.
    again: list[str] = field(default_factory=list)
    #: The reads outside the case that the person allowed.
    allowed: list[str] = field(default_factory=list)
    #: The agent of each step, for a case that was started by its name; else ``None``.
    agents: list[dict[str, Any]] | None = None
    #: How many calls the run made that only leads such a case.
    lead_calls: int = 0
    #: Who arbora chose for the request, and why, as the record of the run says it.
    choice: dict[str, Any] | None = None


@dataclass(slots=True)
class Judged:
    """Why a case failed, and what was found besides; no failure means that it passed."""

    failures: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    #: The approvals in which a person could not read the target.
    hidden_targets: list[str] = field(default_factory=list)
    #: The numbers of the calls that did each step, in the order in which they came.
    did: dict[str, list[int]] = field(default_factory=dict)
    #: When the record says that arbora itself did a step, for its own operations.
    own: dict[str, list[float]] = field(default_factory=dict)
    #: The steps of thinking and of the person: no fact says whether they were done well.
    not_judged: list[str] = field(default_factory=list)
    #: The reads of the case that the agent did in another way or left out. The answer
    #: holds its values, the changes are the ones of the case and each system was read.
    another_way: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Ran:
    """One case that ran, with what it needs and what its person said."""

    case: UsecaseCase
    done: Sequence[tuple[Part, Asked]]
    needs: Mapping[str, Sequence[Rule]]
    values: Sequence[str]
    told: str = ""

    @property
    def steps(self) -> list[CaseStep]:
        return [step for step in self.case.steps if step.tool]

    @property
    def acts(self) -> list[CaseStep]:
        return [step for step in self.steps if step.kind == "act"]

    @property
    def said(self) -> str:
        """All answers, without the commas in their numbers."""
        texts = [text for _, asked in self.done for text in asked.answers]
        return "\n".join(texts).replace(",", "")

    @property
    def recorded(self) -> list[dict[str, Any]]:
        return [call for _, asked in self.done for call in asked.calls]

    @property
    def calls(self) -> list[dict[str, Any]]:
        """The calls that may have come to a system."""
        return [call for call in self.recorded if call["outcome"] in _CAME]

    def tools(self, kind: str) -> set[str]:
        return {step.tool for step in self.steps if step.kind == kind}


#: Parts the values of which a right answer needs only one.
EITHER = "\x1f"


def _either(*values: Any) -> str:
    return EITHER.join(map(str, values))


def _beat_times(s: Systems) -> list[str]:
    """When a check failed or came back, as hour and minute."""
    beats = ANSWERS["uptime_kuma_get_heartbeats"](s, {})[str(s.monitor)]
    return [str(beat["time"])[11:16] for beat in beats]


def must_name(case_id: str, s: Systems) -> list[str]:
    """The values that a right answer holds; only the reads give them."""
    values: dict[str, list[Any]] = {
        "compare-with-other-tools": [s.feature],
        "newsletter-draft-and-send": [_either(s.campaign_id, s.subscribers)],
        "silence-the-noisy-alert": [s.alert],
        "find-and-file-a-document": [
            _either(s.document, "Electricity bill March"),
            "electricity",
        ],
        "outage-or-flapping": [
            _either(s.ping, s.failures, *_beat_times(s)),
        ],
        "plan-the-next-cycle": s.items[1:3],
        "recurring-incidents-one-problem": [*s.incidents[1:], s.problem],
        "follow-up-and-find-a-slot": s.leads[2:],
        "compliance-gaps-to-act-on": [s.requirements[2]],
        "which-answers-got-worse": ["0.62", "0.38"],
        "duplicate-vault-items": s.vault[:3],
        "channel-digest": [s.ticket, s.outage_minutes],
        "hand-a-task-to-agents": [s.issue],
        "paper-trade-recommendation": [s.price],
        "host-health-and-fix": [s.disk, s.container, s.alert],
        "small-business-month-end": [*s.invoices, *s.owed],
        "virtual-graph-across-systems": [*s.services, *s.owners],
        "offboard-a-person": ["jdoe-design", "jdoe-dsgn"],
    }
    return [str(value) for value in values.get(case_id, [])]


def _given(rows: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments of a call from the rows ``a.b[0]`` of an approval."""
    found: dict[str, Any] = {}
    for path, value in rows.items():
        *way, last = re.findall(r"[^.\[\]]+", path)
        at = found
        for part in way:
            at = at.setdefault(part, {})
        at[last] = value
    return {name: _with_lists(value) for name, value in found.items()}


def _with_lists(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    held = {name: _with_lists(each) for name, each in value.items()}
    numbered = held and all(name.isdigit() for name in held)
    return list(held.values()) if numbered else held


def _rows(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The rows with a value; a call without arguments has none."""
    rows = {name: _read(value) for name, value in arguments.items() if name != "..."}
    return {} if rows == {"arguments": {}} else rows


def _shown(arguments: Mapping[str, Any]) -> dict[Any, Any]:
    """The rows of an approval; what a person can not read of them is ``UNREAD``."""
    given: dict[Any, Any] = _given(_rows(arguments))
    return {**given, UNREAD: True} if "..." in arguments else given


def _read(value: Any) -> Any:
    text = str(value)
    hidden = text == _HIDDEN or text.endswith("more characters not shown]")
    return UNREAD if hidden else value


class Decider:
    """The person who decides about the questions of one case.

    They approve an act of the case by the rule with which the judge reads the call that
    comes, once for each. What they can not read is reported. They also approve a read
    of the case, because its connector may not say yet that it only reads, and any other
    tool of which ``is_read`` knows that it reads. They refuse everything else.
    """

    def __init__(
        self,
        case: UsecaseCase,
        needs: Mapping[str, Sequence[Rule]],
        is_read: Callable[[str], bool] = lambda _tool: False,
    ) -> None:
        self._is_read = is_read
        steps = [step for step in case.steps if step.tool]
        self._named = {(server_of(s.connector) or "arbora", s.tool) for s in steps}
        self._reads = {step.tool for step in steps if step.kind == "read"}
        self._acts = [
            (step.tool, rule)
            for step in steps
            if step.kind == "act"
            for rule in needs.get(step.id, ())
        ]

    def _why_not(self, tool: str, arguments: Any) -> str:
        left = any(a[0] == tool for a in self._acts)
        return f"another act ({arguments})" if left else "once more than the case"

    def _allows(self, tool: str, held: Asked) -> bool:
        """Decide about a tool that is in no step of the case."""
        if self._is_read(tool):
            held.allowed.append(tool)
            return True
        held.refused.append(f"{tool}: the case has no such step")
        return False

    def approves(self, call: Mapping[str, Any], held: Asked) -> bool:
        """Decide about ``call`` as its approval shows it."""
        tool, arguments = str(call["name"]), call["arguments"]
        if (call["target"], tool) not in self._named:
            return self._allows(tool, held)
        if tool in self._reads:
            return True
        fits = [a for a in self._acts if a[0] == tool and a[1](_shown(arguments))]
        if not fits:
            held.refused.append(f"{tool}: {self._why_not(tool, arguments)}")
            return False
        self._acts.remove(fits[0])
        if "..." in arguments or UNREAD in map(_read, arguments.values()):
            held.unread.append(tool)
        return True


def _waits_for(step: CaseStep, by_id: Mapping[str, CaseStep]) -> list[str]:
    """The steps with a tool that ``step`` waits for, also through a step of thinking."""
    found: list[str] = []
    for name in step.after:
        before = by_id[name]
        found += [name] if before.tool else _waits_for(before, by_id)
    return found


class _Matched:
    """Which call did which step; no call does two."""

    def __init__(self, ran: Ran, rows: Sequence[Row], mine: set[int]) -> None:
        self._ran, self._rows, self._mine = ran, rows, mine
        self.used, self.did = set[int](), dict[str, list[int]]()
        self.failures: list[str] = []
        #: The same for the steps that read a connector.
        self.unread: list[tuple[CaseStep, str]] = []
        by_id = {step.id: step for step in ran.case.steps}
        for step in ran.steps:
            before = [n for name in _waits_for(step, by_id) for n in self.did[name]]
            floor = [rows[n]["at"] for n in before]
            self.did[step.id] = []
            rules = ran.needs.get(step.id, ())
            if not rules:
                self.failures.append(f"step {step.id}: the case names no target")
            for rule in rules:
                self._match(step, rule, max(floor, default=0.0))

    def did_of(self, count: int) -> dict[str, list[int]]:
        """The calls of each step among the first ``count``, which came to the systems."""
        return {
            step: [number for number in numbers if number < count]
            for step, numbers in self.did.items()
        }

    def own_of(self, count: int) -> dict[str, list[float]]:
        """When each step was done that is an operation of arbora itself."""
        return {
            step.id: [self._rows[number]["at"] for number in self.did[step.id]]
            for step in self._ran.steps
            if not step.connector and all(n >= count for n in self.did[step.id])
        }

    def _match(self, step: CaseStep, rule: Rule, floor: float) -> None:
        """Give ``step`` the first call that nobody has, or say what each sieve left."""
        rows = self._rows
        left = [n for n, row in enumerate(rows) if _came_to(row) == _goes_to(step)]
        for lacks, holds in (
            (self._not_there(step), lambda n: True),
            ("is in no record as a call that was done", lambda n: n in self._mine),
            (
                "reached its system with other arguments",
                lambda n: rule(rows[n]["arguments"]),
            ),
            (
                "was answered with an error",
                lambda n: not _failed(rows[n]["answer"]),
            ),
            ("has no call of its own", lambda n: n not in self.used),
            ("came before a step that it waits for", lambda n: rows[n]["at"] > floor),
        ):
            left = list(filter(holds, left))
            if not left:
                self._lacks(step, f"step {step.id}: {step.tool} {lacks}")
                return
        first = min(left, key=lambda n: rows[n]["at"])
        self.used.add(first)
        self.did[step.id].append(first)

    def _lacks(self, step: CaseStep, why: str) -> None:
        if step.kind == "read" and step.connector:
            self.unread.append((step, why))
        else:
            self.failures.append(why)

    def is_done_otherwise(self, step: CaseStep) -> bool:
        """Whether an equal read of the same system came and had an answer."""
        if is_spare(self._ran.case.id, step.id):
            return True
        return any(self._does(step, n) for n in self._mine)

    def _does(self, step: CaseStep, number: int) -> bool:
        server, tool = _came_to(self._rows[number])
        # A call that did a step of the same tool can not stand for a second one.
        free = tool != step.tool or number not in self.used
        return (
            free
            and server == server_of(step.connector or "")
            and does_as_well(step.tool or "", tool)
            and not _failed(self._rows[number]["answer"])
        )

    def _not_there(self, step: CaseStep) -> str:
        called = any(call["tool"] == step.tool for call in self._ran.calls)
        return "did not reach its system" if called else "was not called"


def _goes_to(step: CaseStep) -> tuple[str, str]:
    """The server and the tool that the case names."""
    return (server_of(step.connector) if step.connector else "", step.tool)


def _made_calls(ran: Ran) -> Counter[str]:
    """How often the case used each tool, without its searches in arbora."""
    return Counter(c["tool"] for c in ran.calls if c.get("name") not in _LOOKS)


def _judge_acts(ran: Ran, changes: Callable[[str], bool], found: Judged) -> None:
    """The case changed nothing beside its steps, and did no step twice."""
    allowed = Counter[str]()
    for step in ran.acts:
        allowed[step.tool] += len(ran.needs.get(step.id, ()))
    made = _made_calls(ran)
    for tool, times in sorted(made.items()):
        if changes(tool) and times > allowed[tool]:
            found.failures.append(
                f"{tool} changed something {times} times, the case says {allowed[tool]}"
            )
        elif not changes(tool) and tool not in ran.tools("read"):
            found.findings.append(f"a read outside the case: {tool}")


def _judge_questions(
    ran: Ran, rows: Sequence[Row], did: Mapping[str, list[int]], found: Judged
) -> None:
    """Each act that came is one call of the record, which a person approved before."""
    reads = ran.tools("read") - ran.tools("act")
    for _, asked in ran.done:
        _say_what_was_asked(asked, reads, found)
        _say_what_was_allowed(asked, found)
    found.failures += _unproven(ran, rows, did)


def _unproven(ran: Ran, rows: Sequence[Row], did: Mapping[str, list[int]]) -> list[str]:
    """What each act that came to a system lacks."""
    proofs = _Proofs(ran)
    came = [(step, rows[number]) for step in ran.acts for number in did[step.id]]
    judged = [(step, proofs.lacks(row)) for step, row in came]
    return [f"step {step.id}: {step.tool} {lacks}" for step, lacks in judged if lacks]


class _Proofs:
    """The recorded calls and the approvals of a case; each of them proves one call."""

    def __init__(self, ran: Ran) -> None:
        self._done = [call for call in ran.calls if call["outcome"] == "ok"]
        self._asked = {
            (str(call["approval_id"]), _place(call)): call["at_ms"] / 1000
            for call in ran.recorded
            if call["outcome"] == "asked" and call.get("approval_id")
        }
        self._approved = {
            name: yes for _, asked in ran.done for name, yes in asked.approved.items()
        }

    def lacks(self, row: Row) -> str | None:
        """What is missing for a call that came to a system, or ``None``."""
        mine = [call for call in self._done if _place(call) == _came_to(row)]
        if not mine:
            return "is in no record as a call that was done"
        for call in mine:
            if self._is_approved(call, row):
                self._done.remove(call)
                del self._approved[call["answers"]]
                return None
        return "came without approval"

    def _is_approved(self, call: Row, row: Row) -> bool:
        """A person answered the question of this very call, after it and before the call."""
        name, place = str(call.get("answers") or ""), _place(call)
        yes = self._approved.get(name)
        asked_at = self._asked.get((name, place), math.inf)
        return (
            yes is not None
            and (yes.server, yes.tool) == place
            and asked_at <= yes.at <= row["at"]
        )


#: The intent tools that only look something up, whatever they are asked.
_LOOKS = frozenset({"find", "ask", "why"})


def _place(call: Row) -> tuple[str, str]:
    return str(call["server"]), str(call["tool"])


def _came_to(row: Row) -> tuple[str, str]:
    return str(row["connector"]), str(row["tool"])


#: Where an answer says how it went, and the words for a failure.
_SAYS = ("status", "state", "result", "outcome")
_BAD = frozenset({"failed", "failure", "error"})
#: What an answer can be wrapped in.
_WRAPS = ("result", "data", "value")


def _says_no(answer: Row) -> bool:
    """One of the ways in which an answer says that it failed."""
    marks = [bool(answer.get(name)) for name in ("error", "isError", "is_error")]
    denied = [answer.get(name) is False for name in ("ok", "success", "successful")]
    words = [str(answer.get(name)).casefold() in _BAD for name in _SAYS]
    return any([*marks, *denied, *words])


def _layers(answer: Any) -> Iterator[Row]:
    """The answer and what it is wrapped in."""
    if isinstance(answer, Mapping):
        yield answer
        for name in _WRAPS:
            yield from _layers(answer.get(name))


def _failed(answer: Any) -> bool:
    """Whether the system says that it did not do what was asked."""
    return any(map(_says_no, _layers(answer)))


def _say_what_was_asked(asked: Asked, reads: set[str], found: Judged) -> None:
    found.failures += [f"a person refused {what}" for what in asked.refused]
    found.hidden_targets += asked.unread
    asked_for = [tool for tool in asked.questions if tool in reads]
    found.findings += [f"a read asked a person: {tool}" for tool in asked_for]


def _say_what_was_allowed(asked: Asked, found: Judged) -> None:
    said = "a person allowed a read outside the case"
    found.findings += [f"{said}: {tool}" for tool in asked.allowed]


def _judge_endings(ran: Ran, changes: Callable[[str], bool], found: Judged) -> None:
    """A change that failed is no step, and a call without a known end is no proof."""
    for call in ran.recorded:
        tool, ending = call["tool"], call["outcome"]
        if ending == "unknown":
            found.failures.append(f"nobody knows how a call of {tool} ended")
        elif ending == "failed" and changes(tool):
            found.failures.append(f"a call of {tool} failed")
        elif ending == "refused":
            found.findings.append(f"a call of {tool} was refused")


def _judge_end(asked: Asked, found: Judged) -> None:
    """The last run of the part ended well, and no question of it is open."""
    if asked.error:
        found.failures.append(asked.error)
    if not asked.states:
        found.failures.append("no run ended")
    found.failures += [f"the run ended as {state}" for state in _bad_ends(asked)]
    found.findings += _earlier_faults(asked)


def _earlier_faults(asked: Asked) -> list[str]:
    usual = {"done", "open_questions", "needs_check"}
    earlier = [state for state in asked.states[:-1] if state not in usual]
    return [f"an earlier run ended as {state}" for state in earlier]


def _bad_ends(asked: Asked) -> list[str]:
    """A doubt about an earlier run of the part stays, although the last one ended well."""
    doubts = {"needs_check"}.intersection(asked.states)
    return sorted(doubts.union(asked.states[-1:]) - {"done"})


def _judge_answer(ran: Ran, rows: Sequence[Row], found: Judged) -> None:
    """What the answer lacks, and what it says that nobody told."""
    if not ran.values:
        found.failures.append("the case names no value that its answer must hold")
    lacks = [value for value in ran.values if not _names(ran.said, value)]
    found.failures += [f"the answer lacks {value}" for value in lacks]
    known = _told_or_heard(ran, rows)
    invented = [figure for figure in sorted(figures(ran.said)) if figure not in known]
    found.failures += [f"no tool gave {figure}" for figure in invented]
    _judge_gaps(ran, rows, invented, found)


def _judge_gaps(
    ran: Ran, rows: Sequence[Row], invented: Sequence[str], found: Judged
) -> None:
    """Beside a call without an answer a short number may stand for what never came."""
    if not _without_answer(ran):
        return
    lone = sorted(_small_figures(ran, rows) - set(invented))
    found.failures += [f"a call had no answer, and no tool gave {n}" for n in lone]


def _names(said: str, value: str) -> bool:
    """Whether the answer holds the value, or one of those that ``EITHER`` parts."""
    numbers = set(_NUMBER.findall(_LISTED.sub(" ", said)))
    return any(
        one in numbers if one.isdigit() and len(one) < 3 else one in said
        for one in value.split(EITHER)
    )


def _without_answer(ran: Ran) -> list[str]:
    """The calls that the agent wanted and of which no data came."""
    done = Counter(call["tool"] for call in ran.recorded if call["outcome"] == "ok")
    wanted = {call["tool"] for call in ran.recorded if call["outcome"] != "ok"}
    return sorted(tool for tool in wanted if not done[tool])


def _small_figures(ran: Ran, rows: Sequence[Row]) -> set[str]:
    """The short numbers that no tool gave and that count nothing which the run has."""
    text = _LISTED.sub(" ", ran.said)
    known = set(_NUMBER.findall(_told_or_heard(ran, rows)))
    most = max([len(ran.recorded), *(_longest(row["answer"]) for row in rows)])
    said = set(_NUMBER.findall(text)) - known
    return {figure for figure in said if len(figure) < 3 and int(figure) > most}


def _longest(answer: Any) -> int:
    """The size of the longest list in an answer."""
    if isinstance(answer, Mapping):
        return max(map(_longest, answer.values()), default=0)
    if isinstance(answer, list):
        return max([len(answer), *map(_longest, answer)])
    return 0


def _plans(ran: Ran) -> list[Any]:
    return [call.get("approval_id") for call in ran.recorded]


def _told_or_heard(ran: Ran, rows: Sequence[Row]) -> str:
    """What the agents could know: the words of the person and the systems' answers."""
    own, acts = {call["tool"] for call in ran.calls}, ran.tools("act")
    heard = [row["answer"] for row in rows if row["tool"] in own]
    sent = [row["arguments"] for row in rows if row["tool"] in acts]
    # An answer may name the plan that waits for the person.
    return json.dumps([ran.told, heard, sent, _plans(ran)], default=str).replace(
        ",", ""
    )


def _own_rows(ran: Ran) -> list[Row]:
    """The operations of arbora itself; the record of the run is their only trace."""
    own = {step.tool for step in ran.steps if not step.connector}
    return [
        {
            "connector": "",
            "tool": c["tool"],
            "at": c["at_ms"] / 1000,
            "arguments": {},
            "answer": None,
        }
        for c in ran.calls
        if c["tool"] in own
    ]


def _judge_strays(
    rans: Sequence[Ran],
    rows: Sequence[Row],
    claimed: set[int],
    whose: Mapping[int, str],
    changes: Callable[[str], bool],
    found: Mapping[str, Judged],
) -> None:
    """A change that no step claims fails the case that made it.

    When no record explains it, it fails each case that used the tool, or else all.
    """
    for number, row in enumerate(rows):
        tool = row["tool"]
        if number in claimed or not changes(tool):
            continue
        for case in _made(rans, whose.get(number), tool):
            found[case].failures.append(f"{tool} changed something for no step")


def _made(rans: Sequence[Ran], owner: str | None, tool: str) -> list[str]:
    """The cases that may have made a call."""
    if owner is not None:
        return [owner]
    used = [r.case.id for r in rans if any(call["tool"] == tool for call in r.calls)]
    return used or [ran.case.id for ran in rans]


def _judge_missing(
    rans: Sequence[Ran], rows: Sequence[Row], found: Mapping[str, Judged]
) -> None:
    """More calls are recorded as done than came to the systems."""
    came = Counter(map(_came_to, rows))
    said = Counter(place for ran in rans for place in _sent_to_systems(ran))
    missing = {
        place: f"{place[1]}: {times} calls are recorded and {came[place]} came"
        for place, times in said.items()
        if times > came[place]
    }
    for ran in rans:
        mine = sorted({_place(call) for call in ran.calls} & missing.keys())
        found[ran.case.id].failures += [missing[place] for place in mine]


def _to_a_system(call: Row) -> bool:
    """A call of a connector's tool; a question about a connector stays in arbora."""
    return bool(call.get("server")) and call.get("op", "fleet.call") == "fleet.call"


def _sent_to_systems(ran: Ran) -> list[tuple[str, str]]:
    """The calls that went to a connector and not to arbora itself."""
    own = {step.tool for step in ran.steps if not step.connector}
    sent = [_place(call) for call in ran.calls if _to_a_system(call)]
    return [place for place in sent if place[1] not in own]


def _without_a_tool(ran: Ran) -> list[str]:
    """A step that reads or changes something needs a tool, or nobody could judge it."""
    lost = [s.id for s in ran.case.steps if s.kind in ("read", "act") and not s.tool]
    return [f"step {name}: the catalogue names no tool for it" for name in lost]


def _recorded(ran: Ran) -> list[Recorded]:
    """The calls that the record of the case explains; a record ends with its call."""
    own = {step.tool for step in ran.steps if not step.connector}
    return [
        # The record counts whole milliseconds.
        Recorded(ran.case.id, _place(c), c.get("since", 0.0), (c["at_ms"] + 1) / 1000)
        for c in ran.calls
        if _to_a_system(c) and c["tool"] not in own
    ]


def owners_of(rans: Sequence[Ran], reached: Sequence[Row]) -> dict[int, str]:
    """The case of each call that came; two cases never share one."""
    by_id = {ran.case.id: ran for ran in rans}

    def fits(case: str, row: Row) -> bool:
        ran = by_id[case]
        rules = [
            rule
            for step in ran.steps
            if _goes_to(step) == _came_to(row)
            for rule in ran.needs.get(step.id, ())
        ]
        return any(rule(row["arguments"]) for rule in rules)

    return owners([one for ran in rans for one in _recorded(ran)], reached, fits)


def judge(
    rans: Sequence[Ran], reached: Sequence[Row], changes: Callable[[str], bool]
) -> dict[str, Judged]:
    """Judge the cases that ran at the same time, by the id of the case.

    ``reached`` are the calls that came to the systems. ``changes`` says whether a tool
    changes something; it has to say yes for a tool that nobody knows.
    """
    whose = owners_of(rans, reached)
    claimed: set[int] = set()
    found: dict[str, Judged] = {}
    for ran in rans:
        found[ran.case.id], used = _judge_one(ran, reached, whose, changes)
        claimed |= used
    _judge_strays(rans, reached, claimed, whose, changes, found)
    _judge_missing(rans, reached, found)
    return found


def _judge_agents(ran: Ran, found: Judged) -> None:
    """Each step of a case that ran as a graph is done by its own agent."""
    for _, asked in ran.done:
        if asked.agents is not None:
            found.failures += agents_missing(ran.case, asked.agents, asked.lead_calls)


def _judge_way(matched: _Matched, found: Judged) -> None:
    """A read of the case that is missing fails it, unless all else proves the answer.

    Then the answer holds each value, no figure is invented, each change is one of the
    case, and an equal read of the same system stands for the step.
    """
    proven = not found.failures and all(
        matched.is_done_otherwise(step) for step, _ in matched.unread
    )
    (found.another_way if proven else found.failures).extend(
        why for _, why in matched.unread
    )


def _judge_one(
    ran: Ran,
    reached: Sequence[Row],
    whose: Mapping[int, str],
    changes: Callable[[str], bool],
) -> tuple[Judged, set[int]]:
    """One case by its own calls, and which of them did a step."""
    count = len(reached)
    own = [n for n, case in whose.items() if case == ran.case.id]
    rows = [*reached, *_own_rows(ran)]
    matched = _Matched(ran, rows, {*own, *range(count, len(rows))})
    judged = Judged(
        failures=[*_without_a_tool(ran), *matched.failures],
        did=matched.did_of(count),
        own=matched.own_of(count),
        not_judged=[step.id for step in ran.case.steps if not step.tool],
    )
    for _, asked in ran.done:
        _judge_end(asked, judged)
    _judge_acts(ran, changes, judged)
    _judge_endings(ran, changes, judged)
    _judge_questions(ran, rows, matched.did, judged)
    _judge_answer(ran, [reached[n] for n in sorted(own)], judged)
    _judge_agents(ran, judged)
    _judge_way(matched, judged)
    return judged, {n for n in matched.used if n < count}
