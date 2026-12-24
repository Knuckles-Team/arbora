"""What the engine refused, kept with the digest of what it refused (ARBORA-FLEET-R041.17.10).

A pack that breaks a rule of the engine breaks it again at the next start. So arbora keeps
the refusal and does not send the same content to the same engine twice. The record can
only keep a pack out: a missing, damaged or outdated one means that the pack is tried.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from collections.abc import (
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import asdict, dataclass, field
from importlib.metadata import version as package_version
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from arbora.fleet.onboarding_steps import (
    CATALOG_STEP,
    IMPORT_STEP,
    OnboardingStepRefused,
    step_refusal,
)
from arbora.fleet.stored_bodies import BODIES_NAMESPACE
from arbora.semantic_provisioning import bind_session_graph, catalog_content_digest
from arbora.version import __version__

if TYPE_CHECKING:
    from arbora.fleet.catalog_write import CatalogWrite

logger = logging.getLogger(__name__)

#: What stopped each connector.
type Faults = dict[str, Exception]
#: Sends catalogs and answers which of them the engine refused.
type SendCatalogs = Callable[[Sequence[CatalogWrite]], Awaitable[Faults]]

#: Where the record lies in the key-value store.
_WHERE: Final = MappingProxyType(
    {"namespace": BODIES_NAMESPACE, "key": "refused-packs"}
)
#: Refusals that rest on the content of the pack and on the engine alone.
OF_THE_CONTENT: Final = frozenset(
    {
        "CONTRACT_SHACL_VIOLATION",
        "INVALID_ANNOTATION",
        "INVALID_COMPONENT",
        "INVALID_FACTS",
        "MALFORMED_BODY",
        "MISSING_TOOL_SCHEMA",
        "OBJECT_MODEL_INVALID",
        "ONTOLOGY_CORE_CONFLICT",
        "ONTOLOGY_INCONSISTENT",
        "ONTOLOGY_INVALID",
        "PACK_TOO_LARGE",
        "PROMPT_BLUEPRINT_INVALID",
        "SEED_BULK_DATA",
        "SEED_INVALID",
        "SEED_SHACL_VIOLATION",
        "SEED_TOO_LARGE",
        "SHACL_VIOLATION",
        "SHAPES_INVALID",
    }
)
#: Refusals that another pack can lift, so they count until another one is imported. Every
#: refused catalog is one too: it is judged beside what the other packs declare.
OF_THE_FLEET: Final = frozenset({"UNRESOLVED_REFERENCE"})


@dataclass(frozen=True, slots=True)
class Refusal:
    """One refusal of the engine, with what it was given for."""

    #: The digest of the refused content.
    content: str
    step: str
    code: str
    detail: str
    #: Whether another pack can lift it.
    of_the_fleet: bool = False
    #: The engine's code of each violation of a rejected pack.
    violations: tuple[str, ...] = ()


def content_key(pack: Any) -> str:
    """The digest of everything that an import sends of a pack."""
    server = pack.archive.server
    shown = server.model_dump(mode="json") if hasattr(server, "model_dump") else server
    text = json.dumps(
        [shown, catalog_content_digest(pack)], sort_keys=True, default=str
    )
    return hashlib.sha256(text.encode()).hexdigest()


def kept_form(
    content: Callable[[], str], step: str, fault: Exception
) -> Refusal | None:
    """The refusal to keep; ``None`` for one that may be gone the next time.

    A fault, a refused permission, a decision of the policy and a rule about stored data
    are not kept. Neither is a refusal with a part that is not listed here.
    """
    seen = step_refusal(step, fault)
    if seen is None:
        return None
    # A rejected pack without a list of violations keeps its own code, which is not listed.
    codes = set(seen.violations or (seen.code,))
    if not codes <= OF_THE_CONTENT | OF_THE_FLEET:
        return None
    alone = step == IMPORT_STEP and codes <= OF_THE_CONTENT
    return Refusal(
        content(), step, seen.code, seen.detail, not alone, tuple(seen.violations)
    )


@dataclass(slots=True)
class KeptRefusals:
    """The kept refusals of one tenant, by step and connector."""

    _kept: dict[str, Refusal] = field(default_factory=dict)
    _stored: dict[str, Refusal] = field(default_factory=dict)
    _engine: str = ""
    _read: bool = False

    async def load(self, connect: Callable[[], tuple[Any, str]]) -> None:
        """Read the record once per process, if this engine and this arbora wrote it."""
        if self._read:
            return
        self._read = True
        try:
            client, graph = connect()
            with bind_session_graph(graph):
                self._engine = await _engine_identity(client, graph)
                self._stored = await _stored(client, graph, self._engine)
        except Exception:  # without the record every pack is tried
            logger.warning("the kept refusals are not used", exc_info=True)
            return
        self._kept = dict(self._stored) | self._kept

    def of(
        self, step: str, connector: str, content: Callable[[], str]
    ) -> OnboardingStepRefused | None:
        """The refusal of exactly this content, if it still counts."""
        kept = self._kept.get(f"{step}:{connector}")
        if kept is None or kept.content != content():
            return None
        refusal = OnboardingStepRefused(kept.step, kept.code, kept.detail)
        refusal.violations = kept.violations
        return refusal

    async def write(self, writes: Sequence[CatalogWrite], send: SendCatalogs) -> Faults:
        """Send the catalogs that this engine did not refuse before; name every refusal."""
        kept = {
            w.connector: self.of(CATALOG_STEP, w.connector, w.whole) for w in writes
        }
        again: Faults = {
            name: fault for name, fault in kept.items() if fault is not None
        }
        sent = [write for write in writes if write.connector not in again]
        refused = again | await send(sent)
        for write in sent:
            fault = refused.get(write.connector)
            self.note(CATALOG_STEP, write.connector, write.whole, fault)
        return refused

    @contextlib.contextmanager
    def noting(self, connector: str, content: Callable[[], str]) -> Iterator[None]:
        """Keep how the import of a pack ends."""
        try:
            yield
        except Exception as fault:
            self.note(IMPORT_STEP, connector, content, fault)
            raise
        self.note(IMPORT_STEP, connector, content, None)

    def note(
        self,
        step: str,
        connector: str,
        content: Callable[[], str],
        fault: Exception | None,
    ) -> None:
        """Keep how a step ended: a lasting refusal, or nothing.

        An imported pack can lift what stopped another one.
        """
        key = f"{step}:{connector}"
        self._kept.pop(key, None)
        if fault is not None:
            kept = kept_form(content, step, fault)
            self._kept |= {key: kept} if kept else {}
        elif step == IMPORT_STEP:
            self._kept = {k: v for k, v in self._kept.items() if not v.of_the_fleet}

    async def save(self, connect: Callable[[], tuple[Any, str]]) -> None:
        """Write the record when it changed; it is never what fails a pass."""
        from medulla.generated.storage import send_kv_put

        if self._kept == self._stored or not self._engine:
            return
        kept = {key: asdict(refusal) for key, refusal in sorted(self._kept.items())}
        value = json.dumps({"engine": self._engine, "refusals": kept}).encode()
        try:
            client, graph = connect()
            with bind_session_graph(graph):
                await send_kv_put(client, {**_WHERE, "value": value}, graph)
        except Exception:  # it costs a later start only one more try
            logger.warning("the refusals are not kept", exc_info=True)
            return
        self._stored = dict(self._kept)


async def _engine_identity(client: Any, graph: str) -> str:
    """The digest of what judges a pack: the engine, its client and arbora."""
    from medulla.generated.cluster import (
        decode_engine_capabilities,
        send_engine_capabilities,
    )

    report = decode_engine_capabilities(
        await send_engine_capabilities(client, {}, graph)
    )
    parts = [report.model_dump_json(), package_version("medulla"), __version__]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


async def _stored(client: Any, graph: str, engine: str) -> dict[str, Refusal]:
    from medulla.generated.storage import decode_kv_get, send_kv_get

    entry = decode_kv_get(await send_kv_get(client, dict(_WHERE), graph))
    record = {} if entry is None else json.loads(bytes(entry.value))
    if not isinstance(record, Mapping) or record.get("engine") != engine:
        return {}
    return dict(_refusals(record["refusals"].items()))


def _refusals(rows: Iterable[tuple[str, Any]]) -> Iterable[tuple[str, Refusal]]:
    return ((key, _refusal(**row)) for key, row in rows)


def _refusal(*, violations: Iterable[str] = (), **row: Any) -> Refusal:
    """One stored refusal; the record holds its violations as a list."""
    return Refusal(**row, violations=tuple(violations))
