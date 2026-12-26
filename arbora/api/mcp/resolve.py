"""Intent resolution over already-authorized operation and fleet descriptors.

The caller filters descriptors through scope, principal and Eunomia policy before
passing them here. An order can select an operation, but it cannot authorize it.
The order is the ranking port's (ARBORA-FLEET-R083.2): medulla chooses it, and the
lexical floor answers when the engine cannot. This module scores nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections import Counter, OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from arbora.api.domain.fleet.ranking import (
    FLOOR_ONLY,
    RankCandidate,
    Ranked,
    RankingPort,
)
from arbora.core.answer_json import answer_default

_WORDS = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an the of for to in on with and or is are be do what how why my me i you your please".split()
    # ARBORA-FLEET-R014.2: request verbs say how to answer, not what to run.
    + "show display tell give across".split()
    # ARBORA-FLEET-R014.3: question and function words name no operation.
    + "which who whom whose where when there that this these those it its as at by"
    " from into no any can could should would does did has have".split()
)
_READ_VERBS = frozenset({"ask", "why", "find"})
_VERBS = _READ_VERBS | {"write", "act", "manage"}
#: Catalog, glossary, stewardship, lineage, prompt-candidate and virtual-graph
#: source questions. The engine models these as graph entities
#: (MEDULLA-TYPED-PACKS-R106/R108, MEDULLA-DECISION-ENGINE-R814, MEDULLA-FEDERATED-QUERY-R722)
#: and answers them through its query planner (ARBORA-OPS-R855.4).
_GRAPH_QUESTION = re.compile(
    r"\b(catalog|glossary|steward\w*|lineage|upstream|downstream|virtual[ -]graph"
    r"|who owns|owner of|(connector|data) sources?|prompt candidates?"
    r"|system[ -]prompt candidates?)\b"
)
_GRAPH_OPS = ("query.nl", "query.uql")
#: The Agent Library is the engine's own record (ARBORA-FLEET-R052.4.3): a
#: question about it is read from the engine's ``AgentLibrary`` method under
#: ``agent:library-read``, never from the fleet catalog, which holds no agents.
_AGENT_LIBRARY_QUESTION = re.compile(r"\bagent library\b")
_AGENT_LIBRARY_OP = "eg.storage.AgentLibrary"
#: ARBORA-FLEET-R055: ``how can I execute task <iri>`` is the engine's composed answer.
_EXECUTE_TASK_QUESTION = re.compile(
    r"^\W*how can i execute task\s+(\S+)", re.IGNORECASE
)
#: ARBORA-FLEET-R055.1: any other question how something can be done shows its plan.
_HOW_QUESTION = re.compile(
    r"^\W*how (can|could|do|should|would) (i|we)\b", re.IGNORECASE
)
#: One that names its connector ("... with container-manager") asks for the tools of that
#: connector, which the graph answers (ARBORA-FLEET-R052.4.2).
_NAMES_CONNECTOR = re.compile(r"\bwith\s+[a-z0-9]+(-[a-z0-9]+)+\b", re.IGNORECASE)
_PLAN_OP = "agents.plan"
_EXECUTION_ANSWER_OP = re.compile(r"^eg\.[a-z_]+\.AgentExecutionAnswer$")
#: ARBORA-OPS-R988.3: a question about one fact is the engine's
#: ``ExplainFact`` -- asserted, entailed or linked, with its confidence, proof
#: tree and the source spans at every leaf. Arbora composes none of it.
_EXPLAIN_FACT_OP = re.compile(r"^eg\.[a-z_]+\.ExplainFact$")
#: A delegation names the fleet, not an operation word: ``act`` with an intent
#: that opens with the verb ``delegate`` reaches ``fleet.call`` (ARBORA-FLEET-R052.4.6).
_DELEGATION = re.compile(r"^\W*delegate\b")
_DELEGATE_OP = "fleet.call"
#: The share of a plain question's content terms an op must match to answer it
#: instead of the engine planner (ARBORA-FLEET-R014.3).
_PLAIN_QUESTION_COVERAGE = 0.5
_CACHE_LIMIT = 256
_MIN_EVIDENCE = 0.05
#: How far the best candidate must score above the next to resolve alone
#: (knob ``intent_margin``, ARBORA-FLEET-R092.3).
INTENT_MARGIN = 0.25
#: The most candidates an ambiguous intent returns.
MAX_CANDIDATES = 5
#: The clamp of ``top_k``, applied after the port's order (ARBORA-FLEET-R083.2).
_TOP_K_CLAMP = 20
_RANK_QUESTION = "catalog.operation_rank"


def _tokens(value: str) -> Counter[str]:
    return Counter(word for word in _WORDS.findall(value.lower()) if word not in _STOP)


def routing_words(value: str) -> frozenset[str]:
    """The words of a text that can name an operation or a tool."""
    return frozenset(_tokens(value))


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=answer_default
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _verb(value: object) -> str:
    return str(getattr(value, "value", value)).lower()


def _first_str(item: Mapping[str, Any], *keys: str, default: str = "") -> str:
    """The first truthy value among ``keys``, read from an untrusted mapping."""

    for key in keys:
        value = item.get(key)
        if value:
            return str(value)
    return default


def _str_tuple(item: Mapping[str, Any], key: str) -> tuple[str, ...]:
    return tuple(str(value) for value in item.get(key, ()))


@dataclass(frozen=True)
class Descriptor:
    """A generated op descriptor or one visible fleet catalog item."""

    id: str
    verb: str
    summary: str
    examples: tuple[str, ...] = ()
    domain: str = ""
    tags: tuple[str, ...] = ()
    kind: str = "op"
    params_schema: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, item: Mapping[str, Any]) -> Descriptor:
        """Accept registry descriptors and fleet catalog projections uniformly."""
        identifier = _first_str(item, "op", "id")
        if not identifier:
            raise ValueError("A routing descriptor requires an op or id")
        return cls(
            id=identifier,
            verb=_verb(item.get("verb", "act")),
            summary=_first_str(item, "summary", "description"),
            examples=_str_tuple(item, "examples"),
            domain=_first_str(item, "domain"),
            tags=_str_tuple(item, "tags"),
            kind=_first_str(item, "kind", default="op"),
            params_schema=item.get("params_schema") or {},
        )


@dataclass(frozen=True)
class Candidate:
    descriptor: Descriptor
    score: float
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class Resolution:
    """Routing decision; ``preview`` requires the invocation layer's plan lease."""

    op: str | None
    params: Mapping[str, Any]
    preview: bool
    missing_required: tuple[str, ...]
    alternatives: tuple[str, ...]
    why: str
    fallback: bool = False
    #: Set when no candidate led by the margin: ``scored`` then holds the ranked
    #: ``(op, score)`` pairs, at most five, and nothing runs (ARBORA-FLEET-R092.3).
    ambiguous: bool = False
    scored: tuple[tuple[str, float], ...] = ()


class IntentResolver:
    """Bounded router: the ranking port orders, the scope-partitioned cache bounds."""

    def __init__(
        self,
        *,
        cache_limit: int = _CACHE_LIMIT,
        ranking: RankingPort = FLOOR_ONLY,
        intent_margin: float = INTENT_MARGIN,
    ) -> None:
        if cache_limit < 1:
            raise ValueError("cache_limit must be positive")
        self._secret = secrets.token_bytes(32)
        self._cache_limit = cache_limit
        self._margin = intent_margin
        self._cache: OrderedDict[
            tuple[str, ...], tuple[tuple[Candidate, ...], Ranked]
        ] = OrderedDict()
        #: Medulla chooses the order; the lexical floor answers when it cannot.
        self._ranking: RankingPort = ranking

    def scope_ref(
        self,
        tenant: str,
        policy_revision: str,
        *,
        audience: str = "",
        scopes: Sequence[str] = (),
    ) -> str:
        """Opaque process-local reference for verified authority, never caller hints."""
        if not tenant or not policy_revision:
            raise ValueError("Verified tenant and policy revision are required")
        authority = json.dumps(
            [tenant, policy_revision, audience, sorted(scopes)], separators=(",", ":")
        ).encode()
        return hmac.digest(self._secret, authority, "sha256").hex()

    def _pool(
        self,
        verb: str,
        intent: str,
        descriptors: Sequence[Descriptor | Mapping[str, Any]],
        scope_ref: str | None,
        top_k: int,
    ) -> tuple[tuple[Descriptor, ...], tuple[str, ...], int]:
        if verb not in _VERBS:
            raise ValueError(f"Unknown intent verb: {verb}")
        visible = tuple(_coerce(item) for item in descriptors)
        limit = max(1, min(top_k, _TOP_K_CLAMP))
        key = (
            verb,
            _digest(" ".join(intent.lower().split())),
            _digest([_fingerprint(item) for item in visible]),
            scope_ref or "unverified",
            str(limit),
        )
        pool = tuple(item for item in visible if verb == "find" or item.verb == verb)
        return pool, key, limit

    def _cached(
        self, key: tuple[str, ...]
    ) -> tuple[tuple[Candidate, ...], Ranked] | None:
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
        return cached

    def _keep(
        self, key: tuple[str, ...], result: tuple[Candidate, ...], ranked: Ranked
    ) -> None:
        """Cache an engine order, or a floor order when no engine is bound at all."""
        if ranked.source == "medulla" or not getattr(
            self._ranking, "configured", False
        ):
            self._cache[key] = (result, ranked)
            self._cache.move_to_end(key)
            _evict_oldest(self._cache, self._cache_limit)

    def arrange(
        self,
        verb: str,
        intent: str,
        descriptors: Sequence[Descriptor | Mapping[str, Any]],
        *,
        scope_ref: str | None,
        top_k: int = 5,
    ) -> tuple[Candidate, ...]:
        """Order only the visible input snapshot; unseen items never enter cache."""
        pool, key, limit = self._pool(verb, intent, descriptors, scope_ref, top_k)
        cached = self._cached(key)
        if cached is not None:
            return cached[0]
        ordered = _port_outcome(self._ranking, intent, pool)
        result = _candidates_in_order(pool, ordered, intent, limit)
        self._keep(key, result, ordered)
        return result

    async def arrange_sourced(
        self,
        verb: str,
        intent: str,
        descriptors: Sequence[Descriptor | Mapping[str, Any]],
        *,
        scope_ref: str | None,
        top_k: int = 5,
    ) -> tuple[tuple[Candidate, ...], Ranked]:
        """The order of one request awaiting an engine ask, and who produced it."""
        pool, key, limit = self._pool(verb, intent, descriptors, scope_ref, top_k)
        cached = self._cached(key)
        if cached is not None:
            return cached
        ordered = await _port_outcome_async(self._ranking, intent, pool)
        result = _candidates_in_order(pool, ordered, intent, limit)
        self._keep(key, result, ordered)
        return result, ordered

    async def arrange_async(
        self,
        verb: str,
        intent: str,
        descriptors: Sequence[Descriptor | Mapping[str, Any]],
        *,
        scope_ref: str | None,
        top_k: int = 5,
    ) -> tuple[Candidate, ...]:
        """:meth:`arrange` awaiting an engine ask (the served path)."""
        result, _ = await self.arrange_sourced(
            verb, intent, descriptors, scope_ref=scope_ref, top_k=top_k
        )
        return result

    def resolve(
        self,
        verb: str,
        intent: str,
        descriptors: Sequence[Descriptor | Mapping[str, Any]],
        *,
        scope_ref: str | None,
        params: Mapping[str, Any] | None = None,
    ) -> Resolution:
        """Select an NL op; mutations always require a reviewed preview first."""
        ranked = self.arrange(verb, intent, descriptors, scope_ref=scope_ref)
        supplied = dict(params or {})
        graph_question = bool(_GRAPH_QUESTION.search(intent.lower()))
        if verb == "find":
            ids = tuple(candidate.descriptor.id for candidate in ranked)
            if graph_question:
                visible = {_coerce(item).id for item in descriptors}
                first = tuple(op for op in _GRAPH_OPS if op in visible)
                ids = (*first, *(i for i in ids if i not in first))
            return Resolution(
                None,
                supplied,
                False,
                (),
                ids,
                "Discovery results; no operation executed",
            )
        routed = _routed_resolution(verb, intent, supplied, descriptors, graph_question)
        if routed is not None:
            return routed
        if verb == "ask" and not supplied and _nl_visible(descriptors):
            answering = _plain_question_answers(ranked, intent)
            if not answering:
                return replace(
                    _ask_fallback(verb, intent, supplied, descriptors),
                    alternatives=tuple(c.descriptor.id for c in ranked),
                )
            ranked = answering
        winner = ranked[0] if ranked else None
        if winner is None or winner.score < _MIN_EVIDENCE:
            return _ask_fallback(verb, intent, supplied, descriptors)
        if verb == "ask" and _missing_required(
            winner.descriptor.params_schema, supplied
        ):
            # ARBORA-FLEET-R014.1: a plain question cannot fill a required
            # parameter, so an op that needs one does not win `ask`. The next
            # runnable match does; with none, the NL planner answers.
            runnable = next(
                (
                    candidate
                    for candidate in ranked
                    if candidate.score >= _MIN_EVIDENCE
                    and not _missing_required(
                        candidate.descriptor.params_schema, supplied
                    )
                ),
                None,
            )
            if runnable is None:
                fallback = _ask_fallback(verb, intent, supplied, descriptors)
                if fallback.op is not None:
                    return replace(
                        fallback,
                        alternatives=tuple(c.descriptor.id for c in ranked),
                    )
            else:
                winner = runnable
        return self._settle(verb, winner, ranked, supplied)

    def _settle(
        self,
        verb: str,
        winner: Candidate,
        ranked: Sequence[Candidate],
        supplied: dict[str, Any],
    ) -> Resolution:
        """The winner's resolution, or the ranked candidates when none leads."""
        unclear = _unclear(winner, _able(verb, ranked, supplied), self._margin)
        if unclear is not None:
            return unclear
        selected = winner.descriptor
        return Resolution(
            op=selected.id,
            params=supplied,
            preview=verb not in _READ_VERBS,
            missing_required=_missing_required(selected.params_schema, supplied),
            alternatives=tuple(
                candidate.descriptor.id
                for candidate in ranked
                if candidate.descriptor.id != selected.id
            ),
            why=f"Matched {', '.join(winner.matched_terms) or 'semantic similarity'}",
        )

    async def resolve_async(
        self,
        verb: str,
        intent: str,
        descriptors: Sequence[Descriptor | Mapping[str, Any]],
        *,
        scope_ref: str | None,
        params: Mapping[str, Any] | None = None,
    ) -> Resolution:
        """:meth:`resolve` after awaiting the engine's order (the served path).

        The awaited order lands in the scope-partitioned cache, which the
        synchronous resolution then reads; a floor answer is never cached when an
        engine is bound, so the resolution recomputes the same floor order.
        """
        await self.arrange_async(verb, intent, descriptors, scope_ref=scope_ref)
        return self.resolve(
            verb, intent, descriptors, scope_ref=scope_ref, params=params
        )


def _able(
    verb: str, ranked: Sequence[Candidate], supplied: Mapping[str, Any]
) -> Sequence[Candidate]:
    """The candidates that the question can run as it is; all of them when none can.

    One that lacks a required parameter can not win `ask` (ARBORA-FLEET-R014.1), so it
    does not make the choice unclear either.
    """
    if verb != "ask":
        return ranked
    able = [
        candidate
        for candidate in ranked
        if not _missing_required(candidate.descriptor.params_schema, supplied)
    ]
    return able or ranked


def _unclear(
    winner: Candidate, ranked: Sequence[Candidate], margin: float
) -> Resolution | None:
    """The ranked candidates when none leads by ``margin``, else ``None``."""
    rivals = [
        c
        for c in ranked
        if c.descriptor.id != winner.descriptor.id and c.score >= _MIN_EVIDENCE
    ]
    if not rivals or winner.score - max(c.score for c in rivals) >= margin:
        return None
    top = [winner, *rivals][:MAX_CANDIDATES]
    return Resolution(
        None,
        {},
        False,
        (),
        tuple(c.descriptor.id for c in top),
        "Several operations match; name one or add detail",
        ambiguous=True,
        scored=tuple((c.descriptor.id, c.score) for c in top),
    )


def _coerce(item: Descriptor | Mapping[str, Any]) -> Descriptor:
    return item if isinstance(item, Descriptor) else Descriptor.from_mapping(item)


def _text(item: Descriptor) -> str:
    return " ".join((item.summary, *item.examples, item.domain, *item.tags))


def _port_candidates(pool: Sequence[Descriptor]) -> list[RankCandidate]:
    return [RankCandidate(item.id, item.id, _text(item), "operation") for item in pool]


def _port_outcome(
    ranking: RankingPort, intent: str, pool: Sequence[Descriptor]
) -> Ranked:
    candidates = _port_candidates(pool)
    ordered = getattr(ranking, "ordered", None)
    if ordered is not None:
        return ordered(_RANK_QUESTION, intent, candidates)
    return Ranked(ranking.rank(_RANK_QUESTION, intent, candidates), "medulla")


async def _port_outcome_async(
    ranking: RankingPort, intent: str, pool: Sequence[Descriptor]
) -> Ranked:
    candidates = _port_candidates(pool)
    ordered = getattr(ranking, "aordered", None)
    if ordered is not None:
        return await ordered(_RANK_QUESTION, intent, candidates)
    return Ranked(ranking.rank(_RANK_QUESTION, intent, candidates), "medulla")


def _evidenced(
    item: Descriptor, wanted: frozenset[str], engine_first: bool
) -> Candidate:
    """One candidate scored by the share of the request's routing terms it names.

    A candidate that covers more of the request leads one that covers a part
    (ARBORA-FLEET-R092.3); the engine's first choice is fully evidenced.
    """
    shared = wanted & (set(_WORDS.findall(item.id.lower())) | set(_tokens(_text(item))))
    coverage = len(shared) / len(wanted) if wanted else 0.0
    return Candidate(item, 1.0 if engine_first else coverage, tuple(sorted(shared)))


def _candidates_in_order(
    pool: Sequence[Descriptor], ordered: Ranked, intent: str, limit: int
) -> tuple[Candidate, ...]:
    """The port's order, clamped to ``limit`` after it, with its evidence.

    A candidate is evidenced when the engine put it first or the request shares a
    routing term with it; the port, not this function, chose the order.
    """
    wanted = frozenset(_tokens(intent))
    by_id = {item.id: item for item in pool}
    out = [
        _evidenced(by_id[op_id], wanted, ordered.source == "medulla" and index == 0)
        for index, op_id in enumerate(i for i in ordered.order if i in by_id)
    ]
    return tuple(out[:limit])


def _evict_oldest(cache: OrderedDict[Any, Any], limit: int) -> None:
    while len(cache) > limit:
        cache.popitem(last=False)


def _fingerprint(item: Descriptor) -> tuple[object, ...]:
    return (
        item.id,
        item.verb,
        item.summary,
        item.examples,
        item.domain,
        item.tags,
        item.kind,
        item.params_schema,
    )


def _missing_required(
    schema: Mapping[str, Any], params: Mapping[str, Any]
) -> tuple[str, ...]:
    required = schema.get("required", ())
    return tuple(sorted(str(name) for name in required if name not in params))


def _nl_visible(descriptors: Sequence[Descriptor | Mapping[str, Any]]) -> bool:
    return any(
        item.id == "query.nl" and item.verb == "ask"
        for item in (_coerce(entry) for entry in descriptors)
    )


def _engine_method(item: Descriptor) -> bool:
    """A generated engine method op: structured params, never a text answer."""
    return item.domain == "eg" or item.id.startswith("eg.")


def _plain_question_answers(
    ranked: Sequence[Candidate], intent: str
) -> tuple[Candidate, ...]:
    """The ranked ops that may answer a plain question, in rank order.

    ARBORA-FLEET-R014.3: a question with no parameters is a data, catalog,
    lineage or ownership question for the engine planner unless an op names
    it. A generated engine method needs structured parameters, so it never
    answers one. Another op answers only when it matches at least half of the
    question's content terms; one shared word ("agents", "request") is not
    evidence.
    """
    terms = set(_tokens(intent))
    if not terms:
        return ()
    return tuple(
        candidate
        for candidate in ranked
        if not _engine_method(candidate.descriptor)
        and len(set(candidate.matched_terms)) >= _PLAIN_QUESTION_COVERAGE * len(terms)
    )


def _delegate_route(
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route a delegation intent to the governed ``fleet.call`` the caller can see.

    The text names no tool, so the call's ``server`` and ``tool`` stay required
    parameters the caller supplies, from ``find`` or the catalog. Admission,
    the effect authority and the plan gate all run on the op as for any call.
    """
    for item in (_coerce(entry) for entry in descriptors):
        if item.id == _DELEGATE_OP and item.verb == "act":
            return Resolution(
                item.id,
                params,
                False,
                _missing_required(item.params_schema, params),
                (),
                "Delegation: a governed fleet call to the named tool",
            )
    return None


def _agent_library_route(
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route an Agent Library question to the engine's ``AgentLibrary`` read.

    Only the authorized op the caller can see qualifies, so scope and policy
    filtering already happened. A plain question cannot fill the op's required
    parameters, so they come back as ``missing_required``.
    """
    for item in (_coerce(entry) for entry in descriptors):
        if item.id == _AGENT_LIBRARY_OP and item.verb == "ask":
            return Resolution(
                item.id,
                params,
                False,
                _missing_required(item.params_schema, params),
                (),
                "Agent Library question: read from the engine's AgentLibrary method",
            )
    return None


#: The five job, downtime and plan questions of ``MEDULLA-CQ-ORCH-R011`` (ARBORA-FLEET-R056):
#: pattern, engine method, and the request fields the question itself fixes. The engine
#: owns every answer and its provenance; arbora names the method and composes nothing.
_SEED_CHANGES = (
    "SELECT ?part ?outcome ?digest ?revision WHERE { ?r a seed:SeedImportReceipt ; "
    "seed:part ?part ; seed:outcome ?outcome ; seed:digest ?digest ; "
    "seed:graphRevision ?revision } ORDER BY ?part"
)
_DOWNTIME_NEXT = (
    "SELECT ?selection ?chosen ?skipped ?reason WHERE { ?selection a dw:Selection ; "
    "dw:chosen ?chosen . OPTIONAL { ?selection dw:skipped ?skipped } "
    "OPTIONAL { ?selection dw:skipReason ?reason } }"
)
_ORCHESTRATION_QUESTIONS: tuple[tuple[re.Pattern[str], str, Mapping[str, Any]], ...] = (
    (
        re.compile(r"\b(tools?|skills?)\b.*\bloaded?\b.*\bjob\b|\bload set\b"),
        "Decide",
        {"request": {"question": {"kind": "load_set"}}},
    ),
    (
        re.compile(r"\bdowntime jobs?\b.*\bnext\b|\bnext downtime\b"),
        "Sparql",
        {"query": _DOWNTIME_NEXT},
    ),
    (
        re.compile(r"\b(best|kept)\b.*\bquery plan\b"),
        "UnifiedQuery",
        {"explain": True},
    ),
    (
        re.compile(r"\bhow and when should\b.*\buse\b|\busage guidance\b"),
        "Decide",
        {"request": {"question": {"kind": "usage_guidance"}}},
    ),
    (
        re.compile(r"\bseed (facts|changes)\b|\bparts changed at the last connect\b"),
        "Sparql",
        {"query": _SEED_CHANGES},
    ),
)


def _orchestration_route(
    intent: str,
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route a job, downtime or plan question to its engine method (ARBORA-FLEET-R056).

    Only an authorized generated op the caller can see qualifies. The question's own
    fields are filled; every other required field comes back as ``missing_required``.
    """
    text = intent.lower()
    visible = tuple(_coerce(entry) for entry in descriptors)
    for pattern, method, fixed in _ORCHESTRATION_QUESTIONS:
        op = next(
            (
                i
                for i in visible
                if pattern.search(text)
                and i.verb == "ask"
                and re.fullmatch(rf"eg\.[a-z_]+\.{method}", i.id)
            ),
            None,
        )
        if op is not None:
            filled = {**fixed, **params}
            return Resolution(
                op.id,
                filled,
                False,
                _missing_required(op.params_schema, filled),
                (),
                f"Job, downtime or plan question: the engine's {method} answers with its provenance",
            )
    return None


def _asks_for_plan(
    intent: str, descriptors: Sequence[Descriptor | Mapping[str, Any]]
) -> bool:
    """Whether ``intent`` asks how something can be done, and the caller may see a plan."""
    if not _HOW_QUESTION.match(intent) or _NAMES_CONNECTOR.search(intent):
        return False
    return any(_coerce(entry).id == _PLAN_OP for entry in descriptors)


def _plan_route(
    intent: str,
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route ``how can I ...`` to the plan that would run; it starts nothing."""
    if not _asks_for_plan(intent, descriptors):
        return None
    filled = {"question": intent.strip(), **params}
    reason = "How something can be done: the agents and steps that would do it"
    return Resolution(_PLAN_OP, filled, False, (), (), reason)


def _execution_answer_route(
    intent: str,
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route ``how can I execute task <iri>`` to the engine's execution answer.

    The seven parts are the engine's; arbora composes none of them and holds no
    planner. Only the authorized generated op the caller can see qualifies.
    """
    matched = _EXECUTE_TASK_QUESTION.match(intent.strip())
    if matched is None:
        return _orchestration_route(intent, params, descriptors)
    iri = matched.group(1)
    for item in (_coerce(entry) for entry in descriptors):
        if item.verb == "ask" and _EXECUTION_ANSWER_OP.match(item.id):
            request = {**dict(params.get("request") or {}), "task_iri": iri}
            filled = {**params, "request": request}
            return Resolution(
                item.id,
                filled,
                False,
                _missing_required(item.params_schema, filled),
                (),
                "Execution question: the engine's composed AgentExecutionAnswer",
            )
    return None


def _how_route(
    intent: str,
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """The engine's answer for one task by its address, else the plan of its agents."""
    return _execution_answer_route(intent, params, descriptors) or _plan_route(
        intent, params, descriptors
    )


def _fact_question_route(
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route a ``why`` question about one fact to the engine's ``ExplainFact``.

    Only the authorized generated read the caller can see qualifies, so scope
    and policy filtering already happened. A plain question cannot fill the
    fact's required fields, so they come back as ``missing_required``; the
    engine answers with its proof tree and source spans, or with its own
    ``FACT_NOT_FOUND``.
    """
    for item in (_coerce(entry) for entry in descriptors):
        if item.verb == "ask" and _EXPLAIN_FACT_OP.match(item.id):
            return Resolution(
                item.id,
                params,
                False,
                _missing_required(item.params_schema, params),
                (),
                "Fact question: the engine's ExplainFact with its proof tree and source spans",
            )
    return None


def _graph_question_route(
    intent: str,
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """Route a catalog-class question to the engine planner, ahead of ranking.

    Only the authorized ``query.nl`` the caller can see qualifies, so scope and
    policy filtering already happened. The text goes through unchanged and the
    engine binds tenant, row caps and provenance (ARBORA-OPS-R855.4).
    """
    visible = tuple(_coerce(item) for item in descriptors)
    if not any(item.id == "query.nl" and item.verb == "ask" for item in visible):
        return None
    return Resolution(
        "query.nl",
        {**params, "text": intent},
        False,
        (),
        tuple(i.id for i in visible if i.id == "query.uql"),
        "Catalog, lineage or virtual-graph question: answered by the engine planner over its ontology",
    )


def _act_route(
    intent: str,
    supplied: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution | None:
    """The delegation intent of ``act`` (ARBORA-FLEET-R052.4.6)."""
    if _DELEGATION.search(intent.lower()):
        return _delegate_route(supplied, descriptors)
    return None


def _ask_route(
    intent: str,
    supplied: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
    graph_question: bool,
) -> Resolution | None:
    """The dedicated routes of ``ask``, in their settled order."""
    text = intent.lower()
    if _AGENT_LIBRARY_QUESTION.search(text):
        library = _agent_library_route(supplied, descriptors)
        if library is not None:
            return library
    execution = _how_route(intent, supplied, descriptors)
    if execution is not None:
        return execution
    if graph_question and "text" not in supplied:
        return _graph_question_route(intent, supplied, descriptors)
    return None


def _routed_resolution(
    verb: str,
    intent: str,
    supplied: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
    graph_question: bool,
) -> Resolution | None:
    """The intent's dedicated route, settled before ranking (or ``None``)."""
    if verb == "act":
        return _act_route(intent, supplied, descriptors)
    if verb == "ask":
        return _ask_route(intent, supplied, descriptors, graph_question)
    if verb == "why":
        # ARBORA-OPS-R988.3: a fact question resolves to the engine's
        # explanation read before ranking; with the method absent (the pinned
        # wheel) the route never fires and ``why`` behaves as before.
        return _fact_question_route(supplied, descriptors)
    return None


def _ask_fallback(
    verb: str,
    intent: str,
    params: Mapping[str, Any],
    descriptors: Sequence[Descriptor | Mapping[str, Any]],
) -> Resolution:
    visible = tuple(_coerce(item) for item in descriptors)
    has_nl = any(item.id == "query.nl" and item.verb == "ask" for item in visible)
    if verb != "ask" or not has_nl:
        return Resolution(
            None, params, False, (), (), "No matching authorized operation"
        )
    return Resolution(
        "query.nl",
        {**params, "text": intent},
        False,
        (),
        (),
        "Using the authorized engine natural-language planner",
        True,
    )
