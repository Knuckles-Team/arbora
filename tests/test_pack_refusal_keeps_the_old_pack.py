"""A pack that does not fit never takes the place of the stored one (ARBORA-HOST-R001.10)."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from scion_sdk.artifacts.content_pack import (
    CONTENT_PACK_DIGEST_FILE,
    CONTENT_PACK_FILE,
)
from scion_sdk.artifacts.delivered_pack import (
    DeliveredPackError,
    document_pin,
    pack_file,
)
from scion_sdk.mcp.content import ConnectorContent
from scion_sdk.testing.content_release import build_content_document
from scion_sdk.testing.release_pack import PackBuildError

from arbora import semantic_provisioning
from arbora.security.session import use_session
from tests.fleet.test_stale_receipt_renewal import SESSION


def _content(root: Path, name: str, seed: str) -> ConnectorContent:
    part = root / name / "seed" / "catalog"
    part.mkdir(parents=True)
    (part / "facts.ttl").write_text(seed)
    return ConnectorContent(
        connector=name, package_root=root / name, package_version="1.0.0"
    )


def _release(content: ConnectorContent) -> ConnectorContent:
    """Bring the finished pack along, as the release of the package does."""
    document = build_content_document(content)
    (content.package_root / CONTENT_PACK_FILE).write_bytes(pack_file(document))
    pin = content.package_root / CONTENT_PACK_DIGEST_FILE
    pin.write_text(document_pin(document))
    return content


def _same(content: Any) -> Any:
    return content


async def _provision(monkeypatch: pytest.MonkeyPatch, *contents: Any) -> list[str]:
    """Provision with the real reader; returns the packs that went to the engine."""
    graph = str(SESSION.graph)
    imported: list[str] = []

    async def base(**_kwargs: Any) -> dict[str, bool]:
        return {graph: False, semantic_provisioning.CONTROL_GRAPH: False}

    async def nothing(*_args: Any, **_kwargs: Any) -> tuple[str, ...]:
        return ()

    async def bring_in(*_args: Any, pack: Any, **_kwargs: Any) -> Any:
        imported.append(pack.connector)
        return SimpleNamespace(result="imported")

    monkeypatch.setattr(semantic_provisioning, "ensure_base_graphs", base)
    monkeypatch.setattr(semantic_provisioning, "ensure_registrations", nothing)
    monkeypatch.setattr(semantic_provisioning, "import_attested_pack", bring_in)
    monkeypatch.setattr(semantic_provisioning, "_project_all", nothing)
    monkeypatch.setattr(semantic_provisioning, "verify_semantic_content", nothing)
    view = SimpleNamespace(async_client=object())
    engine = SimpleNamespace(graph_compute=SimpleNamespace(for_graph=lambda _g: view))
    try:
        with use_session(SESSION):
            await semantic_provisioning.provision_semantic_content(
                engine=engine,
                session=SESSION,
                served_url="http://127.0.0.1:9/mcp",
                action_policies=cast(Any, None),
                pack_import_authority=lambda *_args: None,
                providers=[partial(_same, content) for content in contents],
            )
    except DeliveredPackError as refused:
        return [*imported, f"refused {refused}"]
    return imported


@pytest.mark.spec("ARBORA-HOST-R001.10")
async def test_a_pack_without_its_seed_reaches_no_engine_and_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = _release(_content(tmp_path, "good", ""))
    assert await _provision(monkeypatch, good) == ["good"]

    # No release brings a pack of a seed that cannot be built.
    broken = _content(tmp_path, "broken", "this is no turtle")
    with pytest.raises(PackBuildError, match="broken"):
        _release(broken)
    [refused] = await _provision(monkeypatch, good, broken)
    assert refused.startswith("refused PACK_MISSING: broken: ")


@pytest.mark.spec("ARBORA-FLEET-R078.1")
@pytest.mark.parametrize("change", ["pack", "content"])
async def test_a_pack_that_is_not_of_these_files_reaches_no_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, change: str
) -> None:
    own = _release(_content(tmp_path, "own", ""))
    if change == "pack":
        (own.package_root / CONTENT_PACK_DIGEST_FILE).write_text("other")
    else:
        (own.package_root / "seed" / "catalog" / "facts.ttl").write_text("# more")
    code = {"pack": "PACK_DIGEST_MISMATCH", "content": "PACK_STALE"}[change]
    [refused] = await _provision(monkeypatch, own)
    assert refused.startswith(f"refused {code}: own: ")
