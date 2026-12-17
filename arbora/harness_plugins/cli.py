"""``arbora plugin`` (ARBORA-HARNESS-PLUGINS-R001.4, R002.2, R003.2, R005.4, R007).

Sub-commands: ``bundle``, ``install``, ``status``, ``remove``, ``login``, ``hook``
and ``statusline``. :func:`arbora.console.main` dispatches here before any
server configuration loads. A refusal exits 2 and writes no file; ``hook``
always exits 0.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import webbrowser
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.core.environment import read_env
from arbora.core.harness_profiles import (
    HarnessProfile,
    Lifecycle,
    profile,
    profile_ids,
)
from arbora.harness_plugins import install as inst
from arbora.harness_plugins.compose import (
    DOOR_URL_PLACEHOLDER,
    HOSTED_FILES,
    AgentDef,
    SkillMissing,
    compose_bundle,
    installed_skill_roots,
)
from arbora.harness_plugins.layers import (
    Layer,
    LayerRefused,
    door_url,
    file_layers,
    groups_off,
    resolve,
    served_layers,
)
from arbora.harness_plugins.render import TreeRefused, render


class BundleRefusal(StrEnum):
    HARNESS_UNKNOWN = "HARNESS_UNKNOWN"
    ENDPOINT_UNSET = "ENDPOINT_UNSET"
    SKILL_UNKNOWN = "SKILL_UNKNOWN"
    DUPLICATE_DOOR = "DUPLICATE_DOOR"
    TREE_REFUSED = "TREE_REFUSED"
    CONNECTOR_UNKNOWN = "CONNECTOR_UNKNOWN"
    LAYER_REMOVES_ENTRY = "LAYER_REMOVES_ENTRY"
    LAYER_LOOSENS_POLICY = "LAYER_LOOSENS_POLICY"
    LAYER_MALFORMED = "LAYER_MALFORMED"
    LAYERS_UNAVAILABLE = "LAYERS_UNAVAILABLE"
    PERSONA_UNKNOWN = "PERSONA_UNKNOWN"
    PERSONA_UNAVAILABLE = "PERSONA_UNAVAILABLE"
    HOSTED_ENDPOINT_UNREACHABLE = "HOSTED_ENDPOINT_UNREACHABLE"
    HOSTED_CLIENT_UNSET = "HOSTED_CLIENT_UNSET"
    HOSTED_HARNESS = "HOSTED_HARNESS"


class Refused(Exception):
    def __init__(self, code: BundleRefusal, detail: str = "") -> None:
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code


def _home() -> Path:
    return Path(read_env("HOME") or Path.home())


def _cache_root() -> Path:
    return Path(read_env("XDG_CACHE_HOME") or _home() / ".cache") / "arbora" / "plugins"


def _endpoint(arg: str | None, config: inst.PluginsConfig) -> str:
    value = arg or config.endpoint or read_env("ARBORA_PUBLIC_URL", "")
    if not value.startswith(("http://", "https://")):
        raise Refused(BundleRefusal.ENDPOINT_UNSET)
    return value.rstrip("/")


def _configured_endpoint(arg: str | None, config: inst.PluginsConfig) -> str | None:
    """The remote door endpoint of ``--endpoint`` or the plugin config, or ``None``.

    With none, the bundle runs the local stdio door (ARBORA-HARNESS-PLUGINS-R016.1).
    """
    value = arg or config.endpoint or ""
    if not value:
        return None
    return _endpoint(value, config)


def _endpoint_or_empty(config: inst.PluginsConfig) -> str:
    """The configured remote door endpoint, or empty for the local door."""
    return _configured_endpoint(None, config) or ""


def _require_hosted_endpoint(endpoint: str | None) -> None:
    """A hosted bundle needs a remote door and the hosted client."""
    if endpoint is None:
        raise Refused(BundleRefusal.ENDPOINT_UNSET)
    _require_hosted_client()


def _require_hosted_client() -> None:
    """A hosted bundle names the hosted client, which exists only when configured."""
    from arbora.identity.client_contract import configured_contract_config

    config = configured_contract_config()
    if config is None or not config.hosted_redirect_uris:
        raise Refused(BundleRefusal.HOSTED_CLIENT_UNSET, "hosted_redirect_uris")


def _refuse_hosted_install(endpoint: str) -> None:
    """A hosted agent runs on a vendor cloud: nothing is installed locally."""
    print(
        f"{BundleRefusal.HOSTED_HARNESS.value}: a hosted agent is not installed on this machine.\n"
        f"  1. Run `arbora plugin bundle --harness hosted --endpoint {endpoint}`.\n"
        "  2. Paste connection.md into the vendor connector settings.\n"
        "  3. Paste playbook.md into the vendor agent instructions.",
        file=sys.stderr,
    )
    raise Refused(BundleRefusal.HOSTED_HARNESS)


def _skill_roots(args: argparse.Namespace) -> list[Path] | None:
    roots = list(args.skills_root or [])
    env = read_env("ARBORA_PLUGIN_SKILL_ROOTS", "")
    roots += [Path(p) for p in env.split(os.pathsep) if p]
    return roots or None


def _agents(config_path: Path) -> list[AgentDef]:
    if not config_path.is_file():
        return []
    raw = json.loads(config_path.read_text(encoding="utf-8")).get("agents") or []
    return [
        AgentDef(name=a["name"], description=a["description"], profile_id=a["profile"])
        for a in raw
    ]


def _door_token(prof: HarnessProfile) -> str | None:
    from arbora.harness_plugins.door import bearer
    from arbora.harness_plugins.login import TokenStore

    return bearer(prof, TokenStore())


def _persona_set(
    persona: str, prof: HarnessProfile, endpoint: str
) -> tuple[list[str], str]:
    """The engine's load set for ``persona``: its skills and the set's digest."""
    from arbora.harness_plugins.door import DoorRefused, call

    token = _door_token(prof)
    if token is None:
        raise Refused(BundleRefusal.PERSONA_UNAVAILABLE, "sign in first")
    try:
        value = call(endpoint, "skills.persona.get", {"persona": persona}, token)
    except DoorRefused as exc:
        if exc.mentions("PERSONA_UNKNOWN"):
            raise Refused(BundleRefusal.PERSONA_UNKNOWN, persona) from exc
        raise Refused(BundleRefusal.PERSONA_UNAVAILABLE, exc.code) from exc
    records = value.get("records") if isinstance(value, dict) else None
    answer = None
    if records:
        answer = ((records[0] or {}).get("answer") or {}).get("value")
    if not isinstance(answer, dict):
        raise Refused(BundleRefusal.PERSONA_UNAVAILABLE, "malformed load set")
    skills = answer.get("skills")
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        raise Refused(BundleRefusal.PERSONA_UNAVAILABLE, "malformed load set")
    digest = hashlib.sha256(
        json.dumps(
            {"skills": skills, "tiered": answer.get("tiered_skills") or []},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return skills, digest


def _file_layer_set() -> list[Layer]:
    from arbora.core.settings import config_dir

    try:
        return file_layers(Path.cwd(), config_dir())
    except LayerRefused as exc:
        raise Refused(BundleRefusal.LAYER_MALFORMED, exc.detail) from exc


def _served_layer_set(prof: HarnessProfile, endpoint: str | None) -> list[Layer]:
    """The served company, team and user layers; none without a remote door or sign-in."""
    from arbora.harness_plugins.door import DoorRefused, call

    token = _door_token(prof) if endpoint else None
    if endpoint is None or token is None:
        return []
    try:
        return served_layers(call(endpoint, "config.layers.get", {}, token))
    except DoorRefused as exc:
        raise Refused(BundleRefusal.LAYERS_UNAVAILABLE, exc.code) from exc


def _layers(prof: HarnessProfile, endpoint: str | None) -> list[Layer]:
    """The six-layer inputs: served company and team, then the client's files."""
    served = _served_layer_set(prof, endpoint)
    # The served user layer applies with the user's own files.
    before = [layer for layer in served if layer.name != "user"]
    after = [layer for layer in served if layer.name == "user"]
    return [*before, *_file_layer_set(), *after]


def _persona_inputs(
    args: argparse.Namespace, prof: HarnessProfile, endpoint: str | None
) -> tuple[str | None, list[str], str | None]:
    """The persona, its skills and its load-set digest; a persona needs a remote door."""
    persona = getattr(args, "persona", None)
    if not persona:
        return None, [], None
    if endpoint is None:
        raise Refused(
            BundleRefusal.ENDPOINT_UNSET, "a persona is read from a remote door"
        )
    skills, digest = _persona_set(persona, prof, endpoint)
    return persona, skills, digest


def _place(spec: Any, prof: HarnessProfile, out: str | None) -> tuple[str, Path]:
    """Render ``spec`` into staging, then into its cache or ``--out`` target."""
    staging = Path(tempfile.mkdtemp(prefix="arbora-plugin-"))
    try:
        digest = render(spec, staging / "tree")
    except TreeRefused as exc:
        if exc.code == BundleRefusal.HOSTED_ENDPOINT_UNREACHABLE.value:
            raise Refused(BundleRefusal.HOSTED_ENDPOINT_UNREACHABLE, exc.path) from exc
        raise Refused(BundleRefusal.TREE_REFUSED, str(exc)) from exc
    target = Path(out) if out else _cache_root() / prof.id / digest
    if not (target / (prof.manifest or HOSTED_FILES[0])).is_file() or out:
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        # The staging root may sit on another filesystem than the target (a
        # tmpfs /tmp, a runner workspace volume): move renames when it can and
        # copies otherwise, never failing on a cross-device link.
        shutil.move(staging / "tree", target)
    shutil.rmtree(staging, ignore_errors=True)
    return digest, target.resolve()


def _door_base(args: argparse.Namespace, endpoint: str | None) -> str | None:
    """The door base URL: the URL setting for a published package, else the endpoint.

    A published package names the door URL setting, never a URL
    (ARBORA-HARNESS-PLUGINS-R020.1); the layers still read the configured
    endpoint only.
    """
    return DOOR_URL_PLACEHOLDER if getattr(args, "door_setting", False) else endpoint


def build(
    harness: str, args: argparse.Namespace, config: inst.PluginsConfig
) -> tuple[str, Path]:
    """Compose and render one tree; returns ``(digest, tree path)``."""
    try:
        prof = profile(harness)
    except KeyError as exc:
        raise Refused(BundleRefusal.HARNESS_UNKNOWN, harness) from exc
    endpoint = _configured_endpoint(getattr(args, "endpoint", None), config)
    if prof.id == "hosted":
        _require_hosted_endpoint(endpoint)
    persona, persona_skills, load_set_digest = _persona_inputs(args, prof, endpoint)
    roots = _skill_roots(args)
    try:
        layers = _layers(prof, endpoint)
        spec = compose_bundle(
            prof,
            base_url=_door_base(args, endpoint),
            door_url=door_url(layers),
            groups_off=groups_off(layers),
            skills=[*config.skills, *(getattr(args, "skill", None) or [])],
            agents=_agents(inst.config_path()),
            skill_roots=roots,
            persona=persona,
            persona_skills=persona_skills,
            load_set_digest=load_set_digest,
        )
        spec = resolve(
            layers,
            spec,
            installed_skill_roots() if roots is None else roots,
        )
    except SkillMissing as exc:
        raise Refused(BundleRefusal.SKILL_UNKNOWN, str(exc)) from exc
    except LayerRefused as exc:
        raise Refused(BundleRefusal(exc.code), exc.detail) from exc
    return _place(spec, prof, getattr(args, "out", None))


def bundle_command(args: argparse.Namespace) -> int:
    digest, path = build(args.harness, args, inst.load_config())
    print(
        str(path)
        if args.print_path
        else json.dumps({"harness": args.harness, "digest": digest, "path": str(path)})
    )
    return 0


def install_command(args: argparse.Namespace) -> int:
    config = inst.load_config()
    if args.endpoint:
        config.endpoint = args.endpoint.rstrip("/")
    prof = profile(args.harness) if args.harness in profile_ids() else None
    if prof is None:
        raise Refused(BundleRefusal.HARNESS_UNKNOWN, args.harness)
    endpoint = _endpoint_or_empty(config)
    if prof.id == "hosted":
        _refuse_hosted_install(endpoint)
    doors = inst.find_duplicate_doors(prof, _home(), endpoint, [Path.cwd()])
    if doors:
        print(
            f"{BundleRefusal.DUPLICATE_DOOR.value}: remove each entry, then rerun install.",
            file=sys.stderr,
        )
        for door in doors:
            print(f"  {door.entry} in {door.path}: {door.removal}", file=sys.stderr)
        return 2
    digest, tree = build(args.harness, args, config)
    previous = config.installs.get(args.harness)
    state = previous.state if previous else inst.INITIAL
    if state in (inst.InstallState.ABSENT, inst.InstallState.REMOVED):
        state = inst.transition(state, inst.InstallEvent.GENERATE)
    elif state is inst.InstallState.INSTALLED:
        state = inst.transition(state, inst.InstallEvent.DRIFT)
    record = inst.InstallRecord(
        harness=args.harness, digest=digest, place="", state=state
    )
    if args.harness == "claude-code":
        record.files = inst.place_claude_code(record, inst.run_harness_cli)
    else:
        record.files = inst.place_tree(prof, tree, _home(), record)
    record.state = inst.transition(state, inst.InstallEvent.INSTALL)
    config.installs[args.harness] = record
    inst.save_config(config)
    print(
        json.dumps(
            {
                "harness": args.harness,
                "state": record.state.value,
                "digest": digest,
                "place": record.place,
            }
        )
    )
    return 0


def status_command(args: argparse.Namespace) -> int:
    config = inst.load_config()
    rows = {}
    for harness in args.harness or profile_ids():
        record: inst.InstallRecord | None = config.installs.get(harness)
        if record is None:
            rows[harness] = {"state": inst.InstallState.ABSENT.value}
            continue
        if record.state is inst.InstallState.INSTALLED:
            fresh, _ = build(
                harness,
                argparse.Namespace(
                    out=None, endpoint=None, skills_root=args.skills_root, skill=None
                ),
                config,
            )
            if fresh != record.digest:
                record.state = inst.transition(record.state, inst.InstallEvent.DRIFT)
        rows[harness] = {
            "state": record.state.value,
            "digest": record.digest,
            "place": record.place,
        }
    inst.save_config(config)
    print(json.dumps(rows, indent=2, sort_keys=True))
    return 0


def remove_command(args: argparse.Namespace) -> int:
    config = inst.load_config()
    record: inst.InstallRecord | None = config.installs.get(args.harness)
    if record is None or record.state is inst.InstallState.REMOVED:
        print(json.dumps({"harness": args.harness, "state": "absent"}))
        return 0
    inst.unplace(record, inst.run_harness_cli)
    record.state = inst.transition(record.state, inst.InstallEvent.REMOVE)
    record.files = []
    inst.save_config(config)
    print(json.dumps({"harness": args.harness, "state": record.state.value}))
    return 0


def login_command(args: argparse.Namespace) -> int:
    from arbora.harness_plugins.login import TokenStore, authorize

    config = inst.load_config()
    if profile(args.harness).id == "hosted":
        _refuse_hosted_install(_endpoint(args.endpoint, config))
    credential = authorize(
        profile(args.harness),
        _endpoint(args.endpoint, config),
        store=TokenStore(),
        open_url=lambda url: (print(f"Open to sign in: {url}"), webbrowser.open(url)),
    )
    print(json.dumps({"harness": args.harness, "state": credential.state.value}))
    return 0


def hook_command(args: argparse.Namespace) -> int:
    from arbora.harness_plugins.hook_runner import run
    from arbora.harness_plugins.login import TokenStore

    try:
        prof = profile(args.harness)
        config = inst.load_config()
        output = run(
            Lifecycle(args.point),
            prof,
            sys.stdin.read(),
            base_url=_endpoint(None, config),
            store=TokenStore(),
        )
    except Exception:
        logging.getLogger(__name__).debug(
            "a hook always exits 0 and never blocks", exc_info=True
        )
        output = ""
    if output:
        print(output)
    return 0


def statusline_command(args: argparse.Namespace) -> int:
    """One line: the install and credential state. No network call."""
    from arbora.harness_plugins.login import TokenStore

    try:
        json.loads(sys.stdin.read() or "{}")
    except ValueError:
        pass
    config = inst.load_config()
    record: inst.InstallRecord | None = config.installs.get(args.harness)
    credential = TokenStore().load(args.harness)
    install_state = record.state.value if record else "absent"
    cred_state = credential.state.value if credential else "door sign-in"
    line = f"arbora {install_state} | {cred_state}"
    print(line)
    return 0


def connector_command(args: argparse.Namespace) -> int:
    """``arbora plugin connector add|remove|list``: stdio children of the local door."""
    from arbora.core.settings import mcp_config_path
    from arbora.harness_plugins import connectors as conn

    path = mcp_config_path()
    if args.action != "list" and not args.name:
        raise Refused(BundleRefusal.CONNECTOR_UNKNOWN, "a connector name is required")
    try:
        if args.action == "add":
            conn.add_child(args.name, path, conn.registered_connectors())
            print(json.dumps({"connector": args.name, "state": "added"}))
        elif args.action == "remove":
            removed = conn.remove_child(args.name, path)
            state = "removed" if removed else "absent"
            print(json.dumps({"connector": args.name, "state": state}))
        else:
            print(json.dumps(conn.list_children(path), indent=2, sort_keys=True))
    except conn.ConnectorRefused as exc:
        raise Refused(BundleRefusal(exc.code), str(exc).split(": ", 1)[-1]) from exc
    return 0


def targets_command(args: argparse.Namespace) -> int:
    """Print the harness target and version matrix (ARBORA-HOST-R008.6)."""
    from arbora.core.harness_profiles import TARGET_MATRIX

    print(json.dumps(list(TARGET_MATRIX), indent=2))
    return 0


PACKAGE_SCOPE = "@knuckles-team"
PACKAGE_HARNESSES = ("claude-code", "opencode")


def package_name(harness: str) -> str:
    return f"{PACKAGE_SCOPE}/arbora-plugin-{harness}"


#: How each harness installs its package from the registry (ARBORA-HARNESS-PLUGINS-R020.3).
PACKAGE_INSTALL = MappingProxyType(
    {
        "claude-code": (
            "Install it through a marketplace that lists the package with an `npm` source, for\n"
            "example a directory holding `.claude-plugin/marketplace.json`:\n\n"
            "```json\n"
            '{{"name": "arbora", "owner": {{"name": "arbora"}}, "plugins": [{{"name": "arbora",\n'
            ' "source": {{"source": "npm", "package": "{package}"}}}}]}}\n'
            "```\n\n"
            "```bash\n"
            "claude plugin marketplace add ./arbora-marketplace\n"
            "claude plugin install arbora@arbora\n"
            "```"
        ),
        "opencode": ("```bash\nopencode plugin add {package}\n```"),
    }
)


def package_readme(harness: str) -> str:
    """The package README: the deployed door first, then the local door's settings."""
    from importlib import resources

    template = (
        resources.files("arbora.harness_plugins")
        .joinpath("templates/package/README.md")
        .read_text(encoding="utf-8")
    )
    name = package_name(harness)
    install = PACKAGE_INSTALL[harness].format(package=name)
    return template.format(package=name, harness=harness, install=install)


def package_lock(manifest: dict[str, Any]) -> dict[str, Any]:
    """The lockfile of a package with no dependencies.

    The pipelines npm workflow installs frozen (``npm ci``), which needs a
    lockfile; npm never publishes ``package-lock.json``, so the published
    package still holds only the tree and ``package.json``.
    """
    root = {key: manifest[key] for key in ("name", "version", "license")}
    return {
        "lockfileVersion": 3,
        "name": manifest["name"],
        "packages": {"": root},
        "requires": True,
        "version": manifest["version"],
    }


def package_command(args: argparse.Namespace) -> int:
    """``arbora plugin package``: an npm package directory holding the rendered tree.

    The tree names the door URL setting, never a URL (R020.1), so the package is the
    same for every user; ``package.json``, ``README.md`` and a dependency-free
    lockfile sit beside it.
    """
    from arbora.version import __version__

    if args.harness not in PACKAGE_HARNESSES:
        raise Refused(BundleRefusal.HARNESS_UNKNOWN, args.harness)
    args.endpoint = None
    args.persona = None
    args.door_setting = True
    digest, tree = build(args.harness, args, inst.PluginsConfig())
    from arbora.harness_plugins.validate import validate_tree

    problems = validate_tree(args.harness, tree)
    if problems:
        raise Refused(BundleRefusal.TREE_REFUSED, "; ".join(problems))
    path = tree / "package.json"
    # A harness whose manifest is package.json (opencode) keeps its own fields.
    manifest = json.loads(path.read_text()) if path.is_file() else {}
    manifest.pop("private", None)
    manifest |= {
        "name": package_name(args.harness),
        "version": __version__,
        "description": f"The arbora plugin for {args.harness}.",
        "license": "MIT",
        "arbora": {"bundleDigest": digest},
    }
    path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (tree / "README.md").write_text(package_readme(args.harness), encoding="utf-8")
    (tree / "package-lock.json").write_text(
        json.dumps(package_lock(manifest), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"package": manifest["name"], "path": str(tree)}))
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="arbora plugin",
        description="Generate and install the arbora harness plugins.",
    )
    sub = top.add_subparsers(dest="command", required=True)
    for name in ("bundle", "install", "status"):
        cmd = sub.add_parser(name)
        if name == "status":
            cmd.add_argument("--harness", action="append")
        else:
            cmd.add_argument("--harness", required=True)
        cmd.add_argument("--skills-root", type=Path, action="append")
        if name != "status":
            cmd.add_argument("--endpoint")
            cmd.add_argument("--skill", action="append")
            cmd.add_argument("--out")
        if name == "bundle":
            cmd.add_argument("--print-path", action="store_true")
            cmd.add_argument("--persona")
    sub.add_parser("targets")
    package = sub.add_parser("package")
    package.add_argument("--harness", required=True)
    package.add_argument("--out", required=True)
    package.add_argument("--skills-root", type=Path, action="append")
    package.add_argument("--skill", action="append")
    connector = sub.add_parser("connector")
    connector.add_argument("action", choices=("add", "remove", "list"))
    connector.add_argument("name", nargs="?")
    remove = sub.add_parser("remove")
    remove.add_argument("--harness", required=True)
    login = sub.add_parser("login")
    login.add_argument("--harness", required=True)
    login.add_argument("--endpoint")
    hook = sub.add_parser("hook")
    hook.add_argument("point", choices=[p.value for p in Lifecycle])
    hook.add_argument("--harness", required=True)
    line = sub.add_parser("statusline")
    line.add_argument("--harness", default="claude-code")
    return top


COMMANDS = MappingProxyType(
    {
        "targets": targets_command,
        "connector": connector_command,
        "package": package_command,
        "bundle": bundle_command,
        "install": install_command,
        "status": status_command,
        "remove": remove_command,
        "login": login_command,
        "hook": hook_command,
        "statusline": statusline_command,
    }
)


def main(argv: Sequence[str]) -> int:
    args = parser().parse_args(list(argv))
    if args.command == "install":
        args.out = None
    try:
        return COMMANDS[args.command](args)
    except Refused as exc:
        print(str(exc), file=sys.stderr)
        return 2


__all__ = ["BundleRefusal", "build", "main", "parser"]
