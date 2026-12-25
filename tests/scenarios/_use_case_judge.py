"""The facts by which a run of a use case is judged (ARBORA-ACCEPTANCE-R007).

Every step needs a call of its own that came to its system with the target of the case.
Nothing that changes something may happen beside the steps. The judge reads the record of
the runs, the calls that came to the systems and the values in an answer, never its
wording.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios._use_case_fleet import server_of
from tests.scenarios._use_case_parts import Part
from tests.scenarios._use_case_systems import Systems
from tests.scenarios._use_case_targets import Rule

__all__ = ["Asked", "Decider", "Judged", "Ran", "judge", "must_name"]

Row = Mapping[str, Any]
#: How a call can have ended when it may have changed something.
_CAME = frozenset({"ok", "unknown"})
_HIDDEN = "[NOT_SHOWN]"


@dataclass(slots=True)
class Asked:
    """What happened in one part, as the record of its runs says it."""

    tasks: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    #: When a person approved a call of each tool.
    approved: dict[str, list[float]] = field(default_factory=dict)
    #: What the person refused, and why.
    refused: list[str] = field(default_factory=list)
    #: Approvals in which the person could not read the target.
    unread: list[str] = field(default_factory=list)
    answers: list[str] = field(default_factory=list)
    states: list[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0


@dataclass(slots=True)
class Judged:
    """Why a case failed, and what was found besides; no failure means that it passed."""

    failures: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)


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
    def calls(self) -> list[dict[str, Any]]:
        """The calls that may have come to a system."""
        held = [call for _, asked in self.done for call in asked.calls]
        return [call for call in held if call["outcome"] in _CAME]

    def tools(self, kind: str) -> set[str]:
        return {step.tool for step in self.steps if step.kind == kind}


def must_name(case_id: str, s: Systems) -> list[str]:
    """The values that a right answer holds; only the reads give them."""
    values: dict[str, list[Any]] = {
        "compare-with-other-tools": [s.feature],
        "newsletter-draft-and-send": [s.campaign_id],
        "silence-the-noisy-alert": [s.alert],
        "find-and-file-a-document": [s.document, "electricity"],
        "outage-or-flapping": [s.ping],
        "plan-the-next-cycle": s.items[1:3],
        "recurring-incidents-one-problem": [*s.incidents[1:], s.problem],
        "follow-up-and-find-a-slot": s.leads[2:],
        "compliance-gaps-to-act-on": [s.requirements[2]],
        "which-answers-got-worse": ["0.62", "0.38"],
        "duplicate-vault-items": [s.scanned, *s.vault[:3]],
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


def _unreadable(arguments: Mapping[str, Any]) -> bool:
    texts = [str(value) for value in arguments.values()]
    return "..." in arguments or any(
        text == _HIDDEN or text.endswith("more characters not shown]") for text in texts
    )


class Decider:
    """The person who decides about the questions of one case.

    They approve an act of the case with its target, once for each. They also approve a
    read of the case, because its connector may not say yet that it only reads. They
    refuse everything else.
    """

    def __init__(self, case: UsecaseCase, needs: Mapping[str, Sequence[Rule]]) -> None:
        steps = [step for step in case.steps if step.tool]
        self._named = {(server_of(s.connector) or "arbora", s.tool) for s in steps}
        self._reads = {step.tool for step in steps if step.kind == "read"}
        self._acts = [
            (step.tool, rule)
            for step in steps
            if step.kind == "act"
            for rule in needs.get(step.id, ())
        ]

    def approves(self, call: Mapping[str, Any], held: Asked) -> bool:
        """Decide about ``call`` as its approval shows it."""
        tool, arguments = str(call["name"]), call["arguments"]
        if (call["target"], tool) not in self._named:
            held.refused.append(f"{tool}: the case has no such step")
            return False
        if tool in self._reads:
            return True
        hidden, given = _unreadable(arguments), _given(arguments)
        fits = [a for a in self._acts if a[0] == tool and (hidden or a[1](given))]
        if not fits:
            held.refused.append(f"{tool}: another target, or once more than the case")
            return False
        self._acts.remove(fits[0])
        if hidden:
            held.unread.append(tool)
        return True


def _figures(text: str) -> set[str]:
    """The long numbers and the names with a number; a count of rows is no such value."""
    words = re.findall(r"[A-Za-z]*[A-Za-z_-]*\d[\w.:-]*", text.replace(",", ""))
    kept = {word.strip(".:-_") for word in words}
    return {word for word in kept if sum(c.isdigit() for c in word) >= 3}


def _waits_for(step: CaseStep, by_id: Mapping[str, CaseStep]) -> list[str]:
    """The steps with a tool that ``step`` waits for, also through a step of thinking."""
    found: list[str] = []
    for name in step.after:
        before = by_id[name]
        found += [name] if before.tool else _waits_for(before, by_id)
    return found


class _Matched:
    """Which call did which step; no call does two."""

    def __init__(self, ran: Ran, rows: Sequence[Row], taken: set[int]) -> None:
        self._ran, self._rows = ran, rows
        self.used, self.at = set(taken), dict[str, list[float]]()
        self.failures: list[str] = []
        by_id = {step.id: step for step in ran.case.steps}
        for step in ran.steps:
            floor = [at for name in _waits_for(step, by_id) for at in self.at[name]]
            self.at[step.id] = []
            rules = ran.needs.get(step.id, ())
            if not rules:
                self.failures.append(f"step {step.id}: the case names no target")
            for rule in rules:
                self._match(step, rule, max(floor, default=0.0))

    def _match(self, step: CaseStep, rule: Rule, floor: float) -> None:
        """Give ``step`` the first call that nobody has, or say what each sieve left."""
        rows = self._rows
        left = [n for n, row in enumerate(rows) if row["tool"] == step.tool]
        for lacks, holds in (
            (self._not_there(step), lambda n: True),
            (
                "reached its system with other arguments",
                lambda n: rule(rows[n]["arguments"]),
            ),
            ("has no call of its own", lambda n: n not in self.used),
            ("came before a step that it waits for", lambda n: rows[n]["at"] > floor),
        ):
            left = list(filter(holds, left))
            if not left:
                self.failures.append(f"step {step.id}: {step.tool} {lacks}")
                return
        first = min(left, key=lambda n: rows[n]["at"])
        self.used.add(first)
        self.at[step.id].append(rows[first]["at"])

    def _not_there(self, step: CaseStep) -> str:
        called = any(call["tool"] == step.tool for call in self._ran.calls)
        return "did not reach its system" if called else "was not called"


def _judge_acts(ran: Ran, changes: Callable[[str], bool], found: Judged) -> None:
    """The case changed nothing beside its steps, and did no step twice."""
    allowed = Counter[str]()
    for step in ran.acts:
        allowed[step.tool] += len(ran.needs.get(step.id, ()))
    made = Counter(call["tool"] for call in ran.calls)
    for tool, times in sorted(made.items()):
        if changes(tool) and times > allowed[tool]:
            found.failures.append(
                f"{tool} changed something {times} times, the case says {allowed[tool]}"
            )
        elif not changes(tool) and tool not in ran.tools("read"):
            found.findings.append(f"a read outside the case: {tool}")


def _judge_questions(ran: Ran, at: Mapping[str, list[float]], found: Judged) -> None:
    """A person approved each act before it came to its system."""
    reads = ran.tools("read") - ran.tools("act")
    approved = defaultdict[str, list[float]](list)
    for _, asked in ran.done:
        _say_what_was_asked(asked, reads, found)
        for tool, times in asked.approved.items():
            approved[tool] += times
    found.failures += [
        f"step {step.id}: {step.tool} came without approval"
        for step in ran.acts
        if not _approved_first(at[step.id], approved[step.tool])
    ]


def _say_what_was_asked(asked: Asked, reads: set[str], found: Judged) -> None:
    found.failures += [f"a person refused {what}" for what in asked.refused]
    found.findings += [f"the target could not be read: {t}" for t in asked.unread]
    asked_for = [tool for tool in asked.questions if tool in reads]
    found.findings += [f"a read asked a person: {tool}" for tool in asked_for]


def _approved_first(times: list[float], approved: list[float]) -> bool:
    """Whether each time has an approval of its own that came before."""
    pairs = zip(sorted(times), sorted(approved), strict=False)
    return len(times) <= len(approved) and all(yes <= at for at, yes in pairs)


def _judge_end(asked: Asked, found: Judged) -> None:
    """The last run of the part ended well, and no question of it is open."""
    if asked.error:
        found.failures.append(asked.error)
    if not asked.states:
        found.failures.append("no run ended")
    elif asked.states[-1] != "done":
        found.failures.append(f"the run ended as {asked.states[-1]}")


def _judge_answer(ran: Ran, rows: Sequence[Row], found: Judged) -> None:
    """What the answer lacks, and what it says that nobody told."""
    if not ran.values:
        found.failures.append("the case names no value that its answer must hold")
    lacks = [value for value in ran.values if value not in ran.said]
    found.failures += [f"the answer lacks {value}" for value in lacks]
    known = _told_or_heard(ran, rows)
    invented = [figure for figure in sorted(_figures(ran.said)) if figure not in known]
    found.failures += [f"no tool gave {figure}" for figure in invented]


def _told_or_heard(ran: Ran, rows: Sequence[Row]) -> str:
    """What the agents could know: the words of the person and the systems' answers."""
    own, acts = {call["tool"] for call in ran.calls}, ran.tools("act")
    heard = [row["answer"] for row in rows if row["tool"] in own]
    sent = [row["arguments"] for row in rows if row["tool"] in acts]
    return json.dumps([ran.told, heard, sent], default=str).replace(",", "")


def _own_rows(ran: Ran) -> list[Row]:
    """The operations of arbora itself; the record of the run is their only trace."""
    own = {step.tool for step in ran.steps if not step.connector}
    return [
        {"tool": c["tool"], "at": c["at_ms"] / 1000, "arguments": {}, "answer": None}
        for c in ran.calls
        if c["tool"] in own
    ]


def _judge_strays(
    rans: Sequence[Ran],
    rows: Sequence[Row],
    claimed: set[int],
    changes: Callable[[str], bool],
    found: Mapping[str, Judged],
) -> None:
    """A change that no step claims fails the cases that made it, or else all."""
    for number, row in enumerate(rows):
        tool = row["tool"]
        if number in claimed or not changes(tool):
            continue
        made = [r for r in rans if any(call["tool"] == tool for call in r.calls)]
        for ran in made or rans:
            found[ran.case.id].failures.append(f"{tool} changed something for no step")


def _judge_missing(
    rans: Sequence[Ran], rows: Sequence[Row], found: Mapping[str, Judged]
) -> None:
    """More calls are recorded as done than came to the systems."""
    came = Counter(row["tool"] for row in rows)
    said = Counter(tool for ran in rans for tool in _sent_to_systems(ran))
    missing = {
        tool: f"{tool}: {times} calls are recorded and {came[tool]} came"
        for tool, times in said.items()
        if times > came[tool]
    }
    for ran in rans:
        mine = sorted({call["tool"] for call in ran.calls} & missing.keys())
        found[ran.case.id].failures += [missing[tool] for tool in mine]


def _sent_to_systems(ran: Ran) -> list[str]:
    """The tools of the calls that went to a connector and not to arbora itself."""
    own = {step.tool for step in ran.steps if not step.connector}
    sent = [call["tool"] for call in ran.calls if call.get("server")]
    return [tool for tool in sent if tool not in own]


def judge(
    rans: Sequence[Ran], reached: Sequence[Row], changes: Callable[[str], bool]
) -> dict[str, Judged]:
    """Judge the cases that ran at the same time, by the id of the case.

    ``reached`` are the calls that came to the systems. ``changes`` says whether a tool
    changes something; it has to say yes for a tool that nobody knows.
    """
    found: dict[str, Judged] = {}
    claimed: set[int] = set()
    for ran in rans:
        judged = found[ran.case.id] = Judged()
        rows = [*reached, *_own_rows(ran)]
        matched = _Matched(ran, rows, claimed)
        claimed |= {
            n for n in matched.used if n < len(reached) and changes(rows[n]["tool"])
        }
        judged.failures += matched.failures
        for _, asked in ran.done:
            _judge_end(asked, judged)
        _judge_acts(ran, changes, judged)
        _judge_questions(ran, matched.at, judged)
        _judge_answer(ran, reached, judged)
    _judge_strays(rans, reached, claimed, changes, found)
    _judge_missing(rans, reached, found)
    return found
