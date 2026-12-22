"""A stored action rule that cannot be read holds what it may cover."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora.access import action_policy as ap
from arbora.access.action_rules import (
    PAGE,
    judged_rows,
    rule_effect,
    stored_rules,
)
from arbora.mcp_server.action_rule_probe import action_rules_probe
from arbora.security.session import current_session
from tests._eg_fakes import service_session

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.34")


class Store:
    """The engine's answer to the process; the caller sees none of these records."""

    def __init__(self, *rules: dict[str, Any], fails_on: int = 0) -> None:
        self.rules = sorted(rules, key=lambda rule: rule["id"])
        self.fails_on = fails_on
        self.requests = 0

    def query_cypher(self, query: str, params: Any = None) -> list[Any]:
        assert "governance_rule" not in query
        return [{"n": 0}] if "count(" in query else []

    def process_cypher(self, query: str, params: Any = None) -> list[Any]:
        assert "governance_rule" in query
        self.requests += 1
        if self.requests == self.fails_on:
            raise ConnectionError("the engine does not answer")
        later = [{"r": rule} for rule in self.rules if rule["id"] > params["after"]]
        return later[:PAGE]

    def create_node(self, *_args: Any) -> bool:
        return True


def rule(number: int, **content: Any) -> dict[str, Any]:
    whole = {"kind": "restart", "target": f"host-{number}", "tier": "forbidden"}
    return {"id": f"rule:{number:04}", "scope": "action_policy", **whole, **content}


def decided(store: Any, kind: str = "restart", target: str = "host-1") -> Any:
    policy = ap.ActionPolicy(engine=store)
    return policy.evaluate(ap.ActionRequest(kind=kind, target=target, source="test"))


ALLOW = {"tier": "auto"}


def test_a_healthy_store_of_250_rules_decides_by_every_rule() -> None:
    store = Store(*(rule(number) for number in range(249)), rule(249, **ALLOW))
    assert len(stored_rules(store).rules) == 250
    assert store.requests == 2
    assert decided(store, target="host-248").reason == "tier forbidden"
    assert decided(store, target="host-249").decision == ap.DECISION_ALLOW


@pytest.mark.parametrize("page", [1, 2])
def test_rules_that_cannot_be_read_hold_every_action(page: int) -> None:
    rules = [rule(number, **ALLOW) for number in range(PAGE + 1)]
    held = decided(Store(*rules, fails_on=page))
    assert "cannot be read" in held.reason
    assert held.decision == ap.DECISION_UNAVAILABLE


@pytest.mark.parametrize("content", ["", "rules: none", "rules: [", None])
def test_a_rule_file_that_cannot_be_read_holds_every_action(
    tmp_path: Path, content: str | None
) -> None:
    path = tmp_path / "rules.yaml"
    if content is not None:
        path.write_text(content)
    policy = ap.ActionPolicy(engine=Store(rule(1, **ALLOW)), policy_path=path)
    asked = ap.ActionRequest(kind="restart", target="host-1", source="test")
    assert "ACTION_POLICY_PATH" in policy.evaluate(asked).reason
    path.write_text("rules: []")
    assert policy.evaluate(asked).decision == ap.DECISION_ALLOW


def test_an_engine_without_the_reading_of_the_process_holds_every_action() -> None:
    assert not stored_rules(object()).readable
    assert stored_rules(None).readable


DAMAGE: dict[str, dict[str, Any]] = {
    "an unknown tier": {"tier": "forbiden"},
    "a tier that is no text": {"tier": ["forbidden"]},
    "a limit in words": {"rate_limit": "five"},
    "a priority in words": {"priority": "high"},
    "a window that is no time": {"maintenance_window": "at night"},
    "a window outside the day": {"maintenance_window": "22:00-29:00"},
    "a number of actions in words": {"rate_limit": {"max": "five"}},
    "a limit without a number": {"rate_limit": {"window_s": 60}},
    "a limit without time": {"rate_limit": {"max": 5, "window_s": 0}},
    "a number of targets in words": {"blast_radius": {"max_targets": "few"}},
}


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE)
def test_a_damaged_rule_holds_only_what_it_names(damage: dict[str, Any]) -> None:
    store = Store(rule(1, **damage), rule(2, **ALLOW))
    held = decided(store)
    assert held.decision != ap.DECISION_ALLOW
    assert "'rule:0001'" in held.reason
    assert decided(store, target="host-2").decision == ap.DECISION_ALLOW


UNNAMED: dict[str, dict[str, Any]] = {
    "no text as the target": {"target": 7},
    "an empty target": {"target": ""},
    "content that is no JSON": {"rule_json": "{"},
    "content that is no rule": {"rule_json": "[]"},
}


@pytest.mark.parametrize("damage", UNNAMED.values(), ids=UNNAMED)
def test_a_damaged_rule_without_a_target_holds_every_decision(
    damage: dict[str, Any],
) -> None:
    store = Store(rule(1, **damage), rule(2, **ALLOW))
    assert "'rule:0001'" in decided(store, target="host-2").reason


def test_a_rule_that_is_switched_off_holds_nothing() -> None:
    store = Store(rule(1, tier="forbiden", active=False), rule(2, **ALLOW))
    assert stored_rules(store).damaged == ()
    assert decided(store, target="host-2").decision == ap.DECISION_ALLOW


def test_the_digest_covers_each_stored_row() -> None:
    rows = [rule(1), rule(2, active=False), rule(3, tier="forbiden")]
    first = judged_rows(rows).digest
    assert judged_rows(rows[::-1]).digest == first
    for number in range(3):
        changed = [{**row} for row in rows]
        changed[number]["note"] = "changed"
        assert judged_rows(changed).digest != first


def test_the_effect_of_a_rule_is_told_in_words() -> None:
    assert rule_effect(rule(1)).startswith(
        "This rule forbids the action 'restart' for the target 'host-1'."
    )
    inside = rule(1, rule_json=json.dumps({"tier": "auto", "target": "*"}))
    assert "allows the action 'restart' for the target '*'" in rule_effect(inside)
    assert "unreadable" in rule_effect(rule(1, rule_json="{"))


@pytest.mark.parametrize(
    ("name", "value", "shown"),
    [
        ("until", "2027-01-01T00:00:00+00:00", '"2027-01-01T00:00:00+00:00"'),
        ("maintenance_window", "22:00-04:00", '"22:00-04:00"'),
        ("rate_limit", {"max": 5}, '{"max": 5}'),
        ("blast_radius", {"max_targets": 3}, '{"max_targets": 3}'),
        ("priority", 7, "7"),
    ],
)
def test_the_effect_names_every_limit_of_a_rule(
    name: str, value: Any, shown: str
) -> None:
    """So a rule that got another limit is not removed under its old words."""
    words = rule_effect(rule(1, **ALLOW, **{name: value}))
    assert f"Its {name} is {shown}." in words
    assert words != rule_effect(rule(1, **ALLOW))


def test_the_rules_come_from_the_tenants_own_graph() -> None:
    """A session that names another graph for a while is held by the same rules."""
    from arbora.mcp_server.served_engine import ServedEngine
    from arbora.security.request_identity import home_graph

    engine = ServedEngine.__new__(ServedEngine)
    engine.pool = None  # type: ignore[assignment]
    engine.door_session = lambda: service_session("process", "control")  # type: ignore[method-assign]
    caller = service_session("t1", "another-graph")
    view = engine._process_view(caller)
    assert view._graph == home_graph(str(caller.tenant)) != "another-graph"


def test_without_sign_in_the_rules_come_from_the_local_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.security import anonymous
    from arbora.security.request_identity import home_graph

    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    assert home_graph("local") == anonymous.session().graph


def test_health_names_a_damaged_rule_by_its_id() -> None:
    session = service_session("t1", "g1")

    class Asked(Store):
        def process_cypher(self, query: str, params: Any = None) -> list[Any]:
            assert current_session() is session
            return super().process_cypher(query, params)

    report = action_rules_probe(Asked(rule(1, tier="forbiden"), rule(2)))(session)
    assert report["status"] == "degraded"
    assert report["detail"] == {"damaged": ["rule:0001"]}
    assert action_rules_probe(Asked(rule(2)))(session)["status"] == "ok"
    assert action_rules_probe(Asked(fails_on=1))(session)["status"] == "degraded"
