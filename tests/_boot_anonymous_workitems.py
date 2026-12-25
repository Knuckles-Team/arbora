"""Real WorkItem/effect journal loopback proof; no transport/storage doubles."""

import asyncio
import copy
import json
import logging
import sys
import uuid
from types import SimpleNamespace

from medulla import MedullaClient

from arbora.api.domain.mcp_server.effect_journal import (
    EFFECT_KIND,
    EgEffectJournal,
    request_context,
)
from arbora.core.settings import RuntimeConfig, load_config
from arbora.security.anonymous import session, session_context, validate_startup
from arbora.security.operation_result import OpResult


async def _released(journal, key):
    """An entry that was given back is acquired once more, by one caller only."""
    given = await journal.reserve(key, "synthetic-effect-binding")
    await journal.release(given.reference)
    first = await journal.reserve(key, "synthetic-effect-binding")
    second = await journal.reserve(key, "synthetic-effect-binding")
    assert (first.state, second.state) == ("acquired", "pending"), (first, second)
    await journal.complete(first.reference, OpResult({"proof": key}))


async def _attempts(*attempts):
    """Attempts at once, whose tasks go on after the answers of the journal."""
    answers = asyncio.Queue()

    async def stay(asked):
        await answers.put(await asked)
        await asyncio.Event().wait()

    tasks = [asyncio.create_task(stay(asked)) for asked in attempts]
    return tasks, [await answers.get() for _ in tasks]


async def _taken_over(journal, key):
    """An entry whose attempt was stopped goes to one caller; the old one is fenced out."""
    binding = "synthetic-effect-binding"
    [living], [stopped] = await _attempts(journal.reserve(key, binding))
    assert (await journal.take_over(key, binding)).state == "pending"
    living.cancel()
    await asyncio.wait([living])
    takers, found = await _attempts(
        journal.take_over(key, binding),
        journal.take_over(key, binding),
        journal.take_over(key, binding),
    )
    assert len(takers) == 3
    states = sorted(one.state for one in found)
    assert states == ["acquired", "pending", "pending"], states
    try:
        await journal.complete(stopped.reference, OpResult({"proof": "old"}))
    except RuntimeError:
        logging.getLogger(__name__).info("refused", exc_info=True)
    else:
        raise AssertionError("the stopped attempt wrote over the new one")
    (taken,) = [one for one in found if one.state == "acquired"]
    await journal.complete(taken.reference, OpResult({"proof": key}))
    replay = await journal.reserve(key, binding)
    assert replay.outcome.value == {"proof": key}, replay


async def main():
    load_config()
    validate_startup(
        SimpleNamespace(host="127.0.0.1", auth_type="none"), RuntimeConfig()
    )
    claims = session_context(session())
    client = await MedullaClient.connect(
        auth_mode="none", tcp_addr=sys.argv[1], graph_name="tenant__local"
    )

    async def get_client():
        return client

    journal = EgEffectJournal(get_client, claims=lambda: claims)
    try:
        key = "effect-proof-" + uuid.uuid4().hex
        reservation = await journal.reserve(key, "synthetic-effect-binding")
        assert reservation.state == "acquired", reservation
        await journal.complete(reservation.reference, OpResult({"proof": key}))
        replay = await journal.reserve(key, "synthetic-effect-binding")
        assert replay.state == "completed" and replay.outcome.value == {"proof": key}, (
            replay
        )
        conflict = await journal.reserve(key, "different-binding")
        assert conflict.state == "conflict", conflict
        await _released(journal, key + "-released")
        await _taken_over(journal, key + "-stopped")
        base = {
            "schema_version": "1",
            "context": request_context(claims, client, key),
            "work_item_id": "provenance-" + uuid.uuid4().hex,
            "idempotency_key": "provenance-" + uuid.uuid4().hex,
            "command_digest": "a" * 64,
            "kind": EFFECT_KIND,
            "priority": 0,
            "depends_on": [],
            "input_ref": "synthetic:provenance",
            "policy_digest": "b" * 64,
            "catalog_digest": "c" * 64,
            "model_digest": "none",
            "max_attempts": 1,
            "deadline_unix": None,
            "metadata": {},
            "provenance_refs": [],
            "max_tenant_in_flight": 4096,
        }
        accepted = await client.work_items.submit(base)
        assert accepted.get("created"), accepted
        negatives = []
        for field, value in [
            ("authentication_method", "oidc"),
            ("authentication_method", "local_process"),
            ("subject_id", "forged-subject"),
            ("tenant_id", "forged-tenant"),
        ]:
            request = copy.deepcopy(base)
            request["work_item_id"] = "negative-" + uuid.uuid4().hex
            request["idempotency_key"] = "negative-" + uuid.uuid4().hex
            request["context"][field] = value
            try:
                await client.work_items.submit(request)
            except Exception as exc:
                logging.getLogger(__name__).info("refused", exc_info=True)
                assert "context does not match verified request authority" in str(
                    exc
                ), str(exc)
                negatives.append(field + "=" + value)
            else:
                raise AssertionError("provenance forgery accepted: " + field)
        print(
            json.dumps(
                {
                    "effect_reserve_complete_replay_conflict": True,
                    "none_provenance_accepted": True,
                    "authority_refusals": negatives,
                    "effect_key": key,
                }
            )
        )
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
