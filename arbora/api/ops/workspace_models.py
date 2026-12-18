"""Closed request and result records of the served workspace operations (ARBORA-OPS-R946.1).

Every record carries ``schema_version`` and refuses an unknown field. The workspace host
answers one of these or one refusal; arbora checks each host answer against the closed
model and refuses ``RECORD_INVALID`` when the answer breaks it. A record holds ids, paths,
sizes and codes. It never holds a credential.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.ops._common import Params

WorkspaceId = Annotated[str, Field(min_length=1, max_length=128)]
RepoPath = Annotated[str, Field(min_length=1, max_length=4096)]
ChannelKind = Literal["watch", "terminal", "lsp", "dap", "task", "collab", "presence"]


class Record(BaseModel):
    """A host answer: closed, versioned and frozen."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]


class OpenRecord(Record):
    """A record whose fields the host contract owns beyond ``schema_version``."""

    model_config = ConfigDict(extra="allow", frozen=True)


class Workspace(Record):
    workspace_id: WorkspaceId
    name: str = Field(max_length=256)
    location: str = Field(max_length=32)
    state: str = Field(max_length=32)
    trust: str = Field(default="Untrusted", max_length=32)
    owner: str | None = Field(default=None, max_length=256)
    repo: str | None = Field(default=None, max_length=512)
    branch: str | None = Field(default=None, max_length=256)


class WorkspacePage(Record):
    workspaces: tuple[Workspace, ...] = Field(max_length=500)
    next_cursor: str | None = None


class FileEntry(Record):
    path: RepoPath
    kind: Literal["file", "directory", "symlink"]
    size: int = Field(ge=0)
    rev: str | None = Field(default=None, max_length=128)
    modified_at: str | None = Field(default=None, max_length=64)


class FilePage(Record):
    entries: tuple[FileEntry, ...] = Field(max_length=1000)
    next_cursor: str | None = None


class FileRead(Record):
    path: RepoPath
    rev: str = Field(max_length=128)
    size: int = Field(ge=0)
    media_type: str = Field(max_length=128)
    content_base64: str


class FileWriteResult(Record):
    path: RepoPath
    rev: str = Field(max_length=128)
    size: int = Field(ge=0)


class CheckRun(Record):
    check_id: str = Field(max_length=128)
    state: str = Field(max_length=32)
    verdict: str | None = Field(default=None, max_length=32)
    task: str | None = Field(default=None, max_length=256)


class Hunk(Record):
    hunk_id: str = Field(max_length=128)
    path: RepoPath
    state: str = Field(max_length=32)


class DraftChangeset(Record):
    id: str = Field(max_length=128)
    repo: str = Field(max_length=512)
    branch: str = Field(max_length=256)
    workspace_id: str | None = Field(default=None, max_length=128)
    state: str = Field(max_length=32)
    hunk_counts: dict[str, int] = Field(default_factory=dict)
    message: str = Field(default="", max_length=65536)
    created_at: str = Field(max_length=64)


class DraftPage(Record):
    drafts: tuple[DraftChangeset, ...] = Field(max_length=100)


class ChannelOpen(Record):
    channel_id: str = Field(min_length=16, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    kind: ChannelKind
    resume_window_ms: int = Field(ge=0)
    max_message_bytes: int = Field(gt=0)
    replay_bytes: int = Field(gt=0)
    last_seq: int = Field(ge=0)


class ChannelLimits(Record):
    max_message_bytes: int = Field(gt=0)
    replay_bytes: int = Field(gt=0)
    resume_window_ms: int = Field(ge=0)


class WorkspaceCapabilities(Record):
    """What one host supports. A feature the host does not declare reads as absent."""

    workspace_id: WorkspaceId
    session_id: str = Field(max_length=128)
    keybinding_profiles: tuple[str, ...] = ()
    reserved_shortcuts: tuple[str, ...] = ()
    focus_rules: tuple[str, ...] = ()
    lsp_version: str | None = Field(default=None, max_length=32)
    dap_version: str | None = Field(default=None, max_length=32)
    channel_kinds: tuple[ChannelKind, ...] = ()
    features: tuple[str, ...] = ()
    max_message_bytes: int | None = Field(default=None, gt=0)
    max_file_bytes: int | None = Field(default=None, gt=0)
    max_channels: int | None = Field(default=None, gt=0)


# ---- parameters -------------------------------------------------------------------------


class NoParams(Params):
    pass


class WorkspaceRef(Params):
    workspace_id: WorkspaceId


class OptionalWorkspaceRef(Params):
    workspace_id: WorkspaceId | None = None


class WorkspaceListParams(Params):
    cursor: str | None = Field(default=None, max_length=512)


class WorkspaceOpenParams(Params):
    name: str = Field(min_length=1, max_length=256)
    location: Literal["local", "remote", "container", "cloud"] = "local"
    repo: str | None = Field(default=None, max_length=512)
    branch: str | None = Field(default=None, max_length=256)


class FilesListParams(Params):
    workspace_id: WorkspaceId | None = None
    path: str = Field(default="", max_length=4096)
    cursor: str | None = Field(default=None, max_length=512)


class FilesPathParams(Params):
    workspace_id: WorkspaceId | None = None
    path: RepoPath


class FilesReadParams(FilesPathParams):
    offset: int = Field(default=0, ge=0)
    length: int | None = Field(default=None, gt=0)


class FilesWriteParams(FilesPathParams):
    content_base64: str = Field(max_length=(16 * 1024 * 1024 // 3 + 1) * 4)
    if_match: str = Field(min_length=1, max_length=128)


class FilesStatParams(Params):
    workspace_id: WorkspaceId
    path: RepoPath


class FilesCreateParams(Params):
    workspace_id: WorkspaceId
    path: RepoPath
    kind: Literal["file", "directory"] = "file"
    content_base64: str | None = Field(
        default=None, max_length=(16 * 1024 * 1024 // 3 + 1) * 4
    )


class FilesRenameParams(Params):
    workspace_id: WorkspaceId
    path: RepoPath
    to_path: RepoPath


class SearchParams(Params):
    workspace_id: WorkspaceId
    pattern: str = Field(min_length=1, max_length=1024)
    glob: str | None = Field(default=None, max_length=512)
    regex: bool = False
    case_sensitive: bool = False
    max_results: int = Field(default=200, gt=0, le=5000)


class TaskRefParams(Params):
    workspace_id: WorkspaceId
    task_id: str = Field(min_length=1, max_length=256)


class TasksRunParams(Params):
    workspace_id: WorkspaceId
    task_id: str = Field(min_length=1, max_length=256)
    args: tuple[str, ...] = Field(default=(), max_length=64)


class TasksCancelParams(Params):
    workspace_id: WorkspaceId
    run_id: str = Field(min_length=1, max_length=256)


class PortParams(Params):
    workspace_id: WorkspaceId
    port: int = Field(ge=1, le=65535)


class TrustSetParams(Params):
    workspace_id: WorkspaceId
    event: Literal["trust", "restrict", "revoke"]


class VcsPathsParams(Params):
    workspace_id: WorkspaceId
    paths: tuple[RepoPath, ...] = Field(default=(), max_length=1000)


class VcsStageParams(Params):
    workspace_id: WorkspaceId
    paths: tuple[RepoPath, ...] = Field(default=(), max_length=1000)
    hunk_ids: tuple[str, ...] = Field(default=(), max_length=1000)


class VcsCommitParams(Params):
    workspace_id: WorkspaceId
    message: str = Field(min_length=1, max_length=65536)


class VcsRefParams(Params):
    workspace_id: WorkspaceId
    ref: str = Field(min_length=1, max_length=256)


class VcsPushParams(Params):
    workspace_id: WorkspaceId
    remote: str = Field(default="origin", max_length=128)
    branch: str | None = Field(default=None, max_length=256)


class ChangesetListParams(Params):
    limit: int = Field(default=100, ge=1, le=100)
    workspace_id: WorkspaceId | None = None
    repo: str | None = Field(default=None, max_length=512)


class ChangesetRefParams(Params):
    draft_id: str = Field(min_length=1, max_length=128)


class ChangesetProposeParams(Params):
    workspace_id: WorkspaceId
    repo: str = Field(min_length=1, max_length=512)
    branch: str = Field(min_length=1, max_length=256)
    base_rev: str = Field(min_length=1, max_length=128)
    message: str = Field(default="", max_length=65536)
    files: tuple[dict[str, Any], ...] = Field(min_length=1, max_length=1000)


class ChangesetImpactParams(Params):
    draft_id: str | None = Field(default=None, max_length=128)
    hunk_ids: tuple[str, ...] = Field(default=(), max_length=1000)
    repo: str | None = Field(default=None, max_length=512)
    branch: str | None = Field(default=None, max_length=256)
    base_rev: str | None = Field(default=None, max_length=128)
    paths: tuple[dict[str, Any], ...] = Field(default=(), max_length=1000)


class AcceptHunksParams(Params):
    draft_id: str = Field(min_length=1, max_length=128)
    hunk_ids: tuple[str, ...] = Field(min_length=1, max_length=1000)
    message: str = Field(min_length=1, max_length=65536)


class ChannelOpenParams(Params):
    workspace_id: WorkspaceId
    kind: str = Field(min_length=1, max_length=32)
    session_id: str | None = Field(default=None, max_length=128)
    last_seq: int | None = Field(default=None, ge=0)
    open_params: dict[str, str | int | bool] = Field(
        default_factory=dict, max_length=16
    )


class ValueResult(Params):
    value: dict[str, Any]
