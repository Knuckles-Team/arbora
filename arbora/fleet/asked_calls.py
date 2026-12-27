"""Which connector calls a person approves one by one (ARBORA-OPS-R918.28).

A tool that destroys, administers or does not say what it does asks by its own effect. This
module adds the calls that ask although the tool declares less: a writing tool of an
external server, a money tool of an earlier connector release, a tool that changes
credentials or rights, and the servers that the operator lists.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.access.fixed_values import FixedValues
from arbora.access.rights_tools import changes_of
from arbora.access.shown_targets import TargetNotShown, names_its_target, target_values
from arbora.api.domain.finance.order_outlet import moves_money, only_cancels
from arbora.api.domain.finance.released_money_tools import (
    asks_as_money,
    books_a_document,
    is_stop,
    keeps_books,
    moves_nothing,
)
from arbora.api.domain.fleet.call_class import CallClass, CallFacts, CallKind, class_of
from arbora.api.registry import Confirm, Effect, FreeInRun, PrincipalRule
from arbora.core.capability_definitions import MONEY_CAPABILITIES
from arbora.core.payment_facts import holds_payment_facts
from arbora.core.request_kinds import is_statement_or_request
from arbora.core.rights_words import names_rights
from arbora.core.tool_words import (
    carries_spending,
    changes_by_arguments,
    choices_in,
    chooses_to_destroy,
    has_other_sense,
    is_open_batch,
    may_name_spending,
    named_as_batch,
    named_as_spending,
    only_looks,
    passes_on,
    reads_and_spends,
    runs_anything,
    statements_of,
)
from arbora.fleet.listed_servers import require_direct
from arbora.fleet.money_tools import MoneyTools
from arbora.fleet.not_ready import is_stopped, refuse_not_ready
from arbora.fleet.program_arguments import (
    brings_a_program,
    is_fixed_command,
    without_cmd,
)
from arbora.fleet.server_class import (
    ServerClass,
    call_needs_approval,
    policy_for,
)
from arbora.fleet.source_access import OPEN, SourceAccess
from arbora.security.run_limits import run_limits, tool_name

__all__ = ["UNLISTED", "AskedCalls", "shown_target"]

#: The reasons for a question that no connector answers in the place of the person.
_NEVER_LEFT = frozenset({"money", "word", "foreign", "unproven", "old_pack"})
_GRAVE = frozenset({Effect.DESTRUCTIVE, Effect.ADMIN})
#: What an accepted pack calls a tool that is no read (``tool_effects``).
_WRITING = frozenset({"irreversible"})


def _agent_asks(server: str, tool: str) -> bool:
    """Whether the guardrail of the running agent asks a person for this tool."""
    return tool_name(server, tool) in run_limits().asks


class AskedCalls:
    """The effect that arbora judges a call by, and whether it has the built-in rule."""

    def __init__(
        self,
        level: Callable[[str], str],
        declarations: Any,
        marked: Callable[[str], bool] = lambda _server: False,
        secret: Callable[[str], bool] = lambda _server: False,
        access: SourceAccess = OPEN,
    ) -> None:
        self._level = level
        self._declarations = declarations
        #: The payment systems that the operator names.
        self._marked = marked
        #: The systems that the fleet file marks as holding secrets.
        self._secret = secret
        #: Who may read and who may change something at a server with one login.
        self._access = access
        self._money_tools = MoneyTools()

    def _listed_asks(self, server: str, effect: Effect) -> bool:
        level = self._level(server)
        return level == "all" or (level == "changes" and effect is not Effect.READ)

    def holds_secrets(self, server: str) -> bool:
        """Whether the operator says so: in the fleet file, or by the level ``all``."""
        return any((self._level(server) == "all", self._secret(server)))

    def unmarked_secret_systems(self) -> list[str]:
        """The connectors that change credentials and are not said to hold secrets."""
        held = self._declarations
        named = () if held is None else held.changing_credentials()
        return sorted(name for name in named if not self.holds_secrets(name))

    def require_direct(self, server: str, caller: Any) -> None:
        """Refuse whom the server does not name, and an answer with secrets to anything else.

        Each call, prompt and resource comes through here before anything else is told.
        """
        self._access.require_open(server, caller)
        direct = caller is not None and caller.direct
        require_direct(server, self._level(server), direct=direct)

    def require_named(
        self, server: str, tool: str, call: tuple[Effect, Any], caller: Any
    ) -> None:
        """Refuse a read of no reader and a change of no writer (ARBORA-IDENTITY-R047).

        ``call`` is the declared effect of the tool and the arguments.
        """
        kind = self.call_class(server, tool, *call).kind
        self._access.require(server, caller, reads=kind is CallKind.READ)

    def may_open(self, server: str, caller: Any) -> bool:
        """Whether the caller may see what this server shows."""
        return self._access.may_open(server, caller)

    def told_openly(
        self, found: Mapping[str, str | None], caller: Any
    ) -> dict[str, str | None]:
        """What this caller sees of ``found``: no closed server, and no text with secrets."""
        return {
            name: None if self.holds_secrets(name) else text
            for name, text in found.items()
            if self.may_open(name, caller)
        }

    def judged(
        self,
        server: str,
        tool: str,
        declared: tuple[Effect, Confirm, PrincipalRule],
        arguments: Any = None,
    ) -> tuple[Effect, Confirm, PrincipalRule]:
        """``declared``, or destructive with a plan when a person has to approve the call."""
        if self._runs_at_once(server, tool, declared[0], arguments):
            return Effect.WRITE, Confirm.NONE, declared[2]
        return self._asked(server, tool, declared, arguments)

    def _asked(
        self,
        server: str,
        tool: str,
        declared: tuple[Effect, Confirm, PrincipalRule],
        arguments: Any,
    ) -> tuple[Effect, Confirm, PrincipalRule]:
        effect, _, principals = declared
        if effect in _GRAVE:
            return declared
        asks = (
            self._listed_asks(server, effect),
            self._single_by_itself(server, tool, effect, arguments),
            _asks_by_itself(server, tool, arguments),
            self.pays(server, tool, arguments, effect),
            not is_read(tool, arguments, effect)
            and self._is_undecided(server, tool, arguments),
            # An agent's guardrail makes a call ask; a bypass treats it like any question
            # of this tool, because ``only_a_person`` does not look at it.
            _agent_asks(server, tool),
        )
        if any(asks):
            return Effect.DESTRUCTIVE, Confirm.PLAN, principals
        return declared

    def call_class(
        self, server: str, tool: str, effect: Effect, arguments: Any
    ) -> CallClass:
        """Whether the call reads, changes something or has its own question (R867.24).

        ``effect`` is the declared one. The question, the plan, the bypass and the count of
        changes in a program all read this answer.
        """
        held = self._declarations
        own = _own_connector(server)
        return class_of(
            CallFacts(
                declared=effect,
                reads=is_read(tool, arguments, effect),
                harmless=self._is_reviewed(server, tool, effect, arguments),
                pays=self.pays(server, tool, arguments, effect),
                general=self._is_undecided(server, tool, arguments),
                destroying_word=chooses_to_destroy(arguments),
                own=own,
                proven=own and self._proven(server),
                stated=held.stated_effect(server, tool) if held else None,
                consequences=held.consequences_of(server, tool) if held else None,
            )
        )

    def connector_may_judge(self, server: str, tool: str, arguments: Any) -> bool:
        """Whether arbora leaves the effect of this call to its connector (R867.6).

        Only a statement for a database, a GraphQL request and a raw request of an own
        proven connector are left to it. A command is not, and neither is a call that
        pays, that names an act that destroys, or that somebody wants to be asked about.
        """
        found = self.call_class(server, tool, Effect.DESTRUCTIVE, arguments)
        stays = (
            "general" not in found.why,
            not _NEVER_LEFT.isdisjoint(found.why),
            not is_statement_or_request(tool, arguments),
            self._listed_asks(server, Effect.DESTRUCTIVE),
            _asks_by_itself(server, tool, arguments),
            _agent_asks(server, tool),
        )
        return not any(stays)

    def _is_reviewed(
        self, server: str, tool: str, effect: Effect, arguments: Any
    ) -> bool:
        """A reviewed stop, or a look or a cancel of an order that a proven pack holds."""
        known = any(
            (
                _is_known_stop(tool, arguments),
                only_cancels(self._declarations, server, tool),
            )
        )
        stops = self._runs_at_once(server, tool, effect, arguments)
        return stops or (known and self._proven(server))

    def _single_by_itself(
        self, server: str, tool: str, effect: Effect, arguments: Any
    ) -> bool:
        """Whether the class asks where the declared effect alone would not.

        Another server's plain write is asked about by the operator's own choice for it. A
        destroying word asks everywhere (R867.25).
        """
        if chooses_to_destroy(arguments):
            return True
        found = self.call_class(server, tool, effect, arguments)
        return found.kind is CallKind.SINGLE and "foreign" not in found.why

    def _runs_at_once(
        self, server: str, tool: str, effect: Effect, arguments: Any
    ) -> bool:
        """Whether the call is a reviewed stop of an own connector (R918.29).

        A brake that waits is none, so it needs no proof of the release and no person. Only
        the operator's own list and the guardrail of the running agent still hold it.
        """
        return is_stop(tool, arguments) and all(
            (
                effect is not Effect.READ,
                _own_connector(server),
                not self._listed_asks(server, effect),
                not _agent_asks(server, tool),
            )
        )

    def free_in_run(self, server: str, tool: str, arguments: Any) -> FreeInRun | None:
        """A reviewed stop also runs at once for an agent run (ARBORA-OPS-R867.14)."""
        stops = self._runs_at_once(server, tool, Effect.WRITE, arguments)
        return FreeInRun.ALWAYS if stops else None

    def require_pack(self, server: str, effect: Effect) -> None:
        """Ask nobody about a grave call while the pack of the server is being read.

        After a start arbora holds the proof of a connector before it has read again what
        the connector declares. Nothing was sent, and the same call can come again. The
        same holds when the import of its pack ended before the pack counted; the call
        then says why.
        """
        if effect in _GRAVE and any(
            (self._is_being_read(server), self._is_left_unsettled(server))
        ):
            refuse_not_ready(server)

    def _is_left_unsettled(self, server: str) -> bool:
        """Whether a pack was imported and its last check did not pass."""
        from arbora.fleet.settled_effects import is_settled

        held = self._declarations
        known = held is not None and held.deployed_pack(server) is not None
        return known and is_stopped(server) and not is_settled(server)

    def _is_being_read(self, server: str) -> bool:
        from arbora.fleet.release_proof import proven_evidence
        from arbora.fleet.settled_effects import is_settled

        held = self._declarations
        if held is None or not _own_connector(server):
            return False
        known = held.deployed_pack(server) is not None
        current = held.evidence_of(server) == proven_evidence(server)
        # Between the import and the settling of a pack each tool still counts as unknown.
        through = all((known, current, is_settled(server)))
        return not through and held.being_read(server)

    def built_in(
        self, server: str, tool: str, effect: Effect, arguments: Any = None
    ) -> bool:
        """Whether a person can approve the call without a stored rule.

        A call that pays has this rule as well, because money always asks a person and is
        not refused; its item is one of money, with the rules for money. An order, a
        transfer and what the connector declares under a money capability have none: they
        stay refused until the administrator stores a rule.
        """
        return effect in _GRAVE and not moves_money(
            self._declarations, server, tool, arguments
        )

    def only_a_person(
        self, server: str, tool: str, destroys: Any, arguments: Any
    ) -> bool:
        """Whether nothing but a person may approve the call (ARBORA-OPS-R918.29).

        ``destroys`` is the tool's own ``destructiveHint``. A call is left to the bypass
        only when an own connector with a readable declaration says what the tool does.
        """
        left = (
            self._runs_at_once(server, tool, Effect.WRITE, arguments),
            self._is_covered(server, tool, destroys, arguments),
        )
        return not any(left)

    def _is_covered(
        self, server: str, tool: str, destroys: Any, arguments: Any
    ) -> bool:
        said = (
            self._proven(server),
            self._says_it_writes(server, tool) and isinstance(destroys, bool),
            not self._level(server),
            self._takes_standing(server, tool),
            not self._stays_general(server, tool, arguments),
            self._costs_nothing(server, tool, destroys, arguments),
            not names_rights(tool, arguments),
        )
        return all(said)

    def pays(
        self,
        server: str,
        tool: str,
        arguments: Any,
        effect: Effect = Effect.DESTRUCTIVE,
    ) -> bool:
        """Whether the call pays, as far as anybody says (ARBORA-OPS-R918.72).

        The declared class of the tool, what its pack says that it leads to, and its words
        each count by themselves. Every rule about money reads this one answer. A tool that
        calls itself a read is believed unless one of them says otherwise.
        """
        held = self._declarations
        said = None if held is None else held.consequences_of(server, tool)
        says = (
            moves_money(held, server, tool, arguments),
            "money" in (said or ()),
            self._says_by_words(server, tool, arguments, effect),
            asks_as_money(tool, arguments),
        )
        stops = self._runs_at_once(server, tool, Effect.WRITE, arguments)
        return any(says) and not stops

    def _says_by_words(
        self, server: str, tool: str, arguments: Any, effect: Effect
    ) -> bool:
        if is_read(tool, arguments, effect):
            return self._reads_and_spends(server, tool, arguments)
        books = self._keeps_books(server, tool)
        return all((not books, self._changes_money(server, tool, arguments, effect)))

    def _keeps_books(self, server: str, tool: str) -> bool:
        """Whether an own connector only writes a figure down in its own system.

        Its entries name amounts, accounts and transfers, and pay none of them. The proven
        pack has to name the connector and the tool. What the operator, the pack or a
        capability says of money still counts.
        """
        held = self._declarations
        books = (
            keeps_books(str(self._declaration(server).get("connector")), tool),
            held is not None and tool in held.tools_of(server),
            self._proven(server),
            not self.is_payment_system(server),
        )
        return all(books)

    def _changes_money(
        self, server: str, tool: str, arguments: Any, effect: Effect
    ) -> bool:
        """Whether a call that is no read is about spending.

        Its words, its arguments and its server each count. A name that only looks excuses
        no tool that declares a change (``Effect.WRITE``); one that says nothing, or that
        its connector marks because it does not know better, asks for that mark.
        """
        may_look = effect is not Effect.WRITE
        return any(
            (
                self._spends(server, tool, arguments, may_look),
                carries_spending(tool, arguments),
                self._changes_a_payment_system(server, tool, arguments, may_look),
                self._names_a_payment(server, tool, arguments),
            )
        )

    def _names_a_payment(self, server: str, tool: str, arguments: Any) -> bool:
        """Whether the arguments of the call name a payment.

        A tool for any document is judged by the kind of the document alone. Beside a tool
        for money, any other tool for anything counts too when nothing says what it does.
        """
        if names_its_target(tool):
            return books_a_document(arguments)
        beside_money = (
            self._is_open(server, tool, arguments),
            self._has_money_tools(server),
            may_name_spending(tool, arguments),
        )
        return holds_payment_facts(arguments) or all(beside_money)

    def _has_money_tools(self, server: str) -> bool:
        held = self._declarations
        return held is not None and any(
            (
                self.is_payment_system(server),
                held.names_money(server),
                self._money_tools.has_listed(held, server),
            )
        )

    def _changes_a_payment_system(
        self, server: str, tool: str, arguments: Any, may_look: bool
    ) -> bool:
        """Whether the server moves money and no proven pack says that this tool does not."""
        excused = self._proven(server) and any(
            (_is_known_stop(tool, arguments), self._rules_money_out(server, tool))
        )
        milder = excused or all((may_look, only_looks(tool)))
        return not milder and self.is_payment_system(server)

    def is_payment_system(self, server: str) -> bool:
        """Whether moving money is what the server is for.

        It declares a money capability, it has a reviewed tool that orders or transfers, or
        the operator names it in ``FLEET_PAYMENT_SERVERS``. What a pack or the table says of
        any other single tool counts for that tool alone.
        """
        held = self._declarations
        if self._marked(server) or held is None:
            return self._marked(server)
        rows = self._declaration(server).get("capabilities")
        declared = {
            str(row.get("id"))
            for row in (rows if isinstance(rows, list) else ())
            if isinstance(row, Mapping)
        }
        return any(
            (
                not MONEY_CAPABILITIES.isdisjoint(declared),
                self._money_tools.has_orders(held, server),
            )
        )

    def _reads_and_spends(self, server: str, tool: str, arguments: Any) -> bool:
        """The same for a tool that calls itself a read: an act of spending is none."""
        excused = self._proven(server) and any(
            (
                _is_known_stop(tool, arguments),
                all((has_other_sense(tool), self._rules_money_out(server, tool))),
            )
        )
        return reads_and_spends({True: "", False: tool}[excused], arguments)

    def _costs_nothing(
        self, server: str, tool: str, destroys: Any, arguments: Any
    ) -> bool:
        """Whether the call can not cost money, as far as anybody says (R103.8).

        No name of the call may be about spending, whatever the pack says. For a tool that
        destroys the accepted pack has to say it as well; an empty list is enough.
        """
        held = self._declarations
        said = None if held is None else held.consequences_of(server, tool)
        silent = destroys is True and said is None
        effect = {True: Effect.WRITE, False: Effect.DESTRUCTIVE}[destroys is False]
        return not any((silent, self.pays(server, tool, arguments, effect)))

    def _spends(self, server: str, tool: str, arguments: Any, may_look: bool) -> bool:
        """Whether the names of the call are about spending.

        A name only makes a call stricter; no word and no beginning of a name makes it
        milder. What the arguments choose is judged by its words all the same.
        """
        excused = self._proven(server) and any(
            (
                _is_known_stop(tool, arguments),
                all((has_other_sense(tool), self._rules_money_out(server, tool))),
                only_cancels(self._declarations, server, tool),
                self._declarations.effect_class(server, tool) == "read_only",
            )
        )
        name = {True: "", False: tool}[excused]
        return named_as_spending(name, arguments, may_look=may_look)

    def _is_open(self, server: str, tool: str, arguments: Any) -> bool:
        """Whether the arguments decide what the call does."""
        connector = str(self._declaration(server).get("connector") or "")
        batch = named_as_batch(tool) and is_open_batch(tool, connector, arguments)
        return batch or passes_on(tool, arguments)

    def _is_undecided(self, server: str, tool: str, arguments: Any) -> bool:
        """Whether nobody can tell from outside what the call does (R867.24).

        The word ``cmd`` alone does not say so for a tool that our own proven pack states as
        a plain write, when no argument of it is a text that is carried out.
        """
        if not self._is_open(server, tool, arguments):
            return False
        held = self._declarations
        fixed = held is not None and all(
            (
                is_fixed_command(tool),
                _own_connector(server) and self._proven(server),
                held.stated_effect(server, tool) == "write",
                held.consequences_of(server, tool) == (),
                held.takes_no_program(server, tool),
                not brings_a_program(arguments),
                not self._is_open(server, without_cmd(tool), arguments),
            )
        )
        return not fixed

    def _stays_general(self, server: str, tool: str, arguments: Any) -> bool:
        """A tool whose arguments decide whether it moves money, or one that does.

        One call for many things of one kind is as grave as its declaration says, once the
        proven pack rules money out.
        """
        connector = str(self._declaration(server).get("connector") or "")
        known = (
            self._proven(server),
            self._rules_money_out(server, tool),
            not is_open_batch(tool, connector, arguments),
        )
        names = (
            names_its_target(tool),
            passes_on(tool, arguments),
            named_as_batch(tool) and not all(known),
        )
        return any(names) or asks_as_money(tool, arguments)

    def _declaration(self, server: str) -> Mapping[str, Any]:
        held = self._declarations
        said = None if held is None else held.declaration_of(server)
        return said if isinstance(said, Mapping) else {}

    def _rules_money_out(self, server: str, tool: str) -> bool:
        """Whether the pack says what the calls of the tool lead to, and no money."""
        held = self._declarations
        said = None if held is None else held.consequences_of(server, tool)
        return said is not None and "money" not in said

    def _takes_standing(self, server: str, tool: str) -> bool:
        """Whether the connector itself did not refuse an approval of arbora before."""
        held = self._declarations
        return held is not None and held.takes_standing(server, tool)

    def _says_it_writes(self, server: str, tool: str) -> bool:
        """Whether the accepted pack names the tool, and as no read.

        A tool that only the running server names, or that the pack calls a read, waits.
        """
        held = self._declarations
        return held is not None and held.effect_class(server, tool) in _WRITING

    def _proven(self, server: str) -> bool:
        """Whether an own connector still runs the release whose pack arbora holds.

        A pack from before the proof was dropped or renewed says nothing of what runs now.
        """
        from arbora.fleet.release_proof import proven_evidence

        held = self._declarations
        if held is None or held.deployed_pack(server) is None:
            return False
        read_under = held.evidence_of(server)
        return all(
            (
                _own_connector(server),
                bool(read_under) and read_under == proven_evidence(server),
                isinstance(held.declaration_of(server), Mapping),
            )
        )


def is_read(tool: str, arguments: Any, effect: Effect) -> bool:
    """Whether the call only reads: it says so, and nothing in it can change something."""
    from arbora.api.ops.sql_read_only import change_in

    return effect is Effect.READ and not any(
        (
            runs_anything(tool),
            changes_by_arguments(tool, arguments),
            any(map(change_in, statements_of(tool, arguments))),
        )
    )


def _own_connector(server: str) -> bool:
    return policy_for(server).server_class is ServerClass.CONNECTOR


def _is_known_stop(tool: str, arguments: Any) -> bool:
    """The reviewed tool with exactly a free action, and nothing else that chooses."""
    return moves_nothing(tool, arguments) and choices_in(arguments) == 1


def _asks_by_itself(server: str, tool: str, arguments: Any) -> bool:
    """A writing tool of an external server, or one that is known by its name."""
    return any(
        (
            changes_of(tool) is not None,
            asks_as_money(tool, arguments),
            call_needs_approval(server, tool),
        )
    )


def shown_target(tool: str, arguments: Any) -> FixedValues:
    """What the call acts on, for a tool whose name does not say it (R918.28)."""
    try:
        return target_values(tool, arguments)
    except TargetNotShown as missing:
        from arbora.api.invoke.pipeline import OperationRefused

        raise OperationRefused(
            "INVALID_ARGUMENT",
            {
                "field": f"arguments.{missing.argument}",
                "reason": "the person who approves has to read this value; "
                "give it as one line of at most 140 characters",
            },
        ) from None


#: No server is listed; the called tools ask by what they declare.
UNLISTED = AskedCalls(lambda _server: "", None)
