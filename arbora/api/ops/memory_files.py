"""Versioned memory file models and outcome mapping (ARBORA-OPS-R024.4.1).

The engine owns content, revisions and conflicts. These models carry the
request fields of the engine methods ``ReadMemorySnapshot``,
``ListMemorySnapshots`` and ``SyncMemorySnapshot`` and map the engine's reply to
the served result. Arbora never merges and never keeps a copy.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_validator

from arbora.api.ops._common import Params

_DIGEST = r"^[0-9a-f]{64}$"
#: The engine takes names of 256 bytes; the owner's part needs 39 of them.
_NAME_BYTES = 217


class MemoryFilesRead(Params):
    """Read the head of one document, or one retained revision."""

    doc_id: str = Field(min_length=1, max_length=_NAME_BYTES)
    revision: int | None = Field(default=None, ge=0)


class MemoryFilesList(Params):
    """List document heads under a prefix, in document order."""

    prefix: str = Field(default="", max_length=_NAME_BYTES)
    cursor: str | None = Field(default=None, max_length=1024)
    limit: int = Field(default=50, ge=1, le=200)


class MemoryFilesSave(Params):
    """Submit new content, or resolve a retained conflict."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "doc_id": "notes/example",
                    "content": "example",
                    "content_digest": hashlib.sha256(b"example").hexdigest(),
                }
            ]
        },
    )

    action: Literal["submit", "resolve"] = "submit"
    doc_id: str = Field(min_length=1, max_length=_NAME_BYTES)
    content: str | None = None
    content_digest: str | None = Field(default=None, pattern=_DIGEST)
    expected_revision: int | None = Field(default=None, ge=0)
    candidate_revision: int | None = Field(default=None, ge=0)
    expected_head_revision: int | None = Field(default=None, ge=0)
    resolution: Literal["keep_head", "take_candidate", "merged"] | None = None

    @model_validator(mode="after")
    def _shape(self) -> MemoryFilesSave:
        if self.action == "submit":
            if self.content is None or self.content_digest is None:
                raise ValueError("submit needs content and content_digest")
            if (
                self.candidate_revision,
                self.expected_head_revision,
                self.resolution,
            ) != (None, None, None):
                raise ValueError("submit takes no resolution fields")
        else:
            if (
                self.candidate_revision is None
                or self.expected_head_revision is None
                or self.resolution is None
            ):
                raise ValueError("resolve needs both revisions and a resolution")
            if (self.resolution == "merged") != (self.content is not None):
                raise ValueError("only a merged resolution carries content")
            if self.resolution == "merged" and self.content_digest is None:
                raise ValueError("a merged resolution needs content_digest")
        return self


def digest_matches(content: str, digest: str) -> bool:
    """Whether ``digest`` is the SHA-256 of the UTF-8 ``content``."""
    return hashlib.sha256(content.encode()).hexdigest() == digest


def sync_request(
    params: Mapping[str, Any], request_id: str, document: str
) -> dict[str, Any]:
    """The engine ``SyncRequest`` for one save of the engine's ``document``."""
    if params["action"] == "submit":
        action: dict[str, Any] = {
            "action": "submit",
            "content": params["content"],
            "content_digest": params["content_digest"],
        }
        if params.get("expected_revision") is not None:
            action["expected_revision"] = params["expected_revision"]
    else:
        resolution: dict[str, Any] = {"resolution": params["resolution"]}
        if params["resolution"] == "merged":
            resolution["content"] = params["content"]
            resolution["content_digest"] = params["content_digest"]
        action = {
            "action": "resolve",
            "candidate_revision": params["candidate_revision"],
            "expected_head_revision": params["expected_head_revision"],
            "resolution": resolution,
        }
    return {
        "request": {
            "action": action,
            "doc_id": document,
            "request_id": request_id,
        }
    }


def sync_outcome(outcome: Mapping[str, Any]) -> dict[str, Any]:
    """Map the engine outcome to the served result.

    A refused save carries no code and no head, so a denied request for an
    existing document, an absent one and a creation attempt look identical.
    """
    kind = outcome["outcome"]
    if kind == "refused":
        return {"outcome": "refused"}
    return {key: value for key, value in outcome.items() if key != "code"}


def own_prefix(context: Any) -> str:
    """Where the caller's own documents live in the engine (ARBORA-OPS-R024.4.4).

    The engine keeps one set of document names per tenant. The verified tenant
    and principal are part of every name, as a digest, so two people never meet
    at one name and no request can reach another one's.
    """
    owner = f"{context.caller.tenant}\x00{context.caller.principal}"
    return f"files/{hashlib.sha256(owner.encode()).hexdigest()[:32]}/"


def own_document(context: Any, doc_id: str) -> str:
    """The engine's name of one of the caller's documents."""
    from arbora.api.invoke.pipeline import OperationRefused

    parts = doc_id.split("/")
    if "\x00" in doc_id or any(part in ("", ".", "..") for part in parts):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "doc_id"})
    return own_prefix(context) + doc_id


def shown(context: Any, head: Mapping[str, Any]) -> dict[str, Any]:
    """One head under the name the caller gave the document."""
    name = str(head["doc_id"]).removeprefix(own_prefix(context))
    return {**head, "doc_id": name}


def shown_page(context: Any, page: Mapping[str, Any]) -> dict[str, Any]:
    """One page of heads under the names the caller gave."""
    return {**page, "heads": [shown(context, head) for head in page["heads"]]}
