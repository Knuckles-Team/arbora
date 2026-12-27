"""What a person should look at in a command or a path (ARBORA-ACP-R001.10.1).

Every list here is a help. A name says little about what a file or a program does, so a
file that is on no list can still hold a secret or make something run later.
"""

from __future__ import annotations

import re

from arbora.core.addresses import named_address

__all__ = ["READS_SECRETS", "command_dangers", "path_dangers", "without_secret_files"]

#: No list of names is complete: a program can open a connection by itself. So every command
#: is asked for each time, and this only makes the plain cases visible.
_NETWORK = "reaches the network"
#: Commands by what they can do, matched against each command of a line.
_DANGERS: tuple[tuple[str, str], ...] = (
    ("deletes files", r"rm|rmdir|unlink|shred|truncate|find\b.*\s-delete|git\s+clean"),
    (
        _NETWORK,
        r"curl|wget|aria2c|ssh|scp|sftp|rsync|nc|ncat|netcat|socat|telnet|ftp|dig|host"
        r"|nslookup|ping|openssl\s+s_client|gh|glab|aws|gcloud|az|kubectl|mail|sendmail"
        r"|(?:docker|podman)\s+(?:.*\s)?(?:push|pull|login)"
        r"|git\s+(?:.*\s)?(?:clone|fetch|pull|push|ls-remote|send-email)"
        r"|(?:pip3?|npm|pnpm|yarn|cargo|uv|apt|apt-get|brew)\s+.*(?:install|add|publish)",
    ),
    ("changes a remote repository", r"git\s+(?:.*\s)?push|gh\s"),
    ("discards work", r"git\s+(?:.*\s)?(?:reset\s+--hard|checkout\s+--|restore|stash)"),
    ("runs with more rights", r"sudo|doas|su|pkexec"),
    ("changes the machine", r"systemctl|service|shutdown|reboot|mkfs\S*|dd|kill\S*"),
    ("runs text that it gets as input", r"eval|(?:ba|z|da)?sh\s*$"),
)
_READS_IT, _NAMES_IT = "reads a file with secrets", "names a file with secrets"
#: After one of these the session may hold a secret.
READS_SECRETS = frozenset({_READS_IT, _NAMES_IT})
_COMMAND = re.compile(r"(?:^|[;&|(\n`]|\$\()\s*(?:\w+=\S*\s+)*(?:\S*/)?")
_SECRETS = re.compile(
    # An environment file with any ending: ``.env.production.local``, ``.env-old``, ``.env*``.
    r"(?:^|[/\s'\"=])(?:\.env(?:[^\s\w'\";|&)/][^\s'\";|&)/]*)?|\.envrc|\.netrc|\.pgpass"
    r"|\.npmrc|\.pypirc|\.git-credentials|id_[a-z0-9]+"
    r"|credentials(?:\.\w+)?|secrets?(?:\.\w+)+|\S+\.(?:pem|key|p12|pfx|kdbx)"
    r"|\S*\.(?:tfvars|tfstate)(?:\.\w+)*|[^\s/]*service[-_]?account[^\s/]*\.json"
    r"|\.docker/config\.json|\.config/gh/hosts\.ya?ml|\.(?:ssh|aws|gnupg|kube)/\S*)"
    r"(?=$|[\s'\";|&)])",
    re.IGNORECASE,
)
_OUTSIDE = re.compile(r"(?:^|[\s'\"=])(~[/\s]|~$|\.\.(?:/|\s|$)|/[^\s'\";|&)]*)")
#: The folders whose files a program or an agent reads and follows by itself.
_FOLLOWED_FOLDERS = (
    r"\.(?:git|husky|githooks|vscode|idea|zed|devcontainer|github|gitlab|circleci|cargo"
    r"|claude|cursor|codex|gemini|opencode|agents|arbora|specify|direnv)"
)
#: The same for single files: builds, packages, checks, containers, shells and notes.
_FOLLOWED_FILES = (
    r"\.git(?:modules|attributes|config)|\.gitlab-ci\.ya?ml|\.travis\.yml|jenkinsfile\S*"
    r"|azure-pipelines\S*|\.pre-commit-config\.yaml|lefthook\.ya?ml"
    r"|package(?:-lock)?\.json|pnpm-\S+\.yaml|yarn\.lock|\.(?:npm|yarn|pnp)\S*rc\S*"
    r"|(?:gnu)?makefile|\S+\.mk|justfile|taskfile\.ya?ml|cmakelists\.txt|meson\.build"
    r"|build\.\S+|settings\.gradle\S*|gradlew\S*|mvnw\S*|pom\.xml|\S+\.(?:cs|fs|vcx)proj"
    r"|cargo\.(?:toml|lock)|rust-toolchain\S*|go\.(?:mod|work)|gemfile\S*|rakefile"
    r"|composer\.json|pyproject\.toml|setup\.(?:py|cfg)|(?:tox|pytest)\.ini|noxfile\.py"
    r"|(?:conftest|sitecustomize|usercustomize)\.py|\S+\.pth|requirements\S*\.txt|uv\.lock"
    r"|\S+\.config\.[cm]?[jt]s|(?:docker|container)file\S*|(?:docker-)?compose\S*\.ya?ml"
    r"|\.envrc|\.tool-versions|mise\.toml|\S+\.(?:service|timer|desktop)|crontab"
    r"|\.(?:ba|z|k)?sh(?:rc|env)|\.(?:bash_|z)?(?:profile|login|logout)|\.vimrc|\.exrc"
    r"|(?:agents|claude|gemini|skill)(?:\.\w+)?\.md|copilot-instructions\.md"
    r"|\.(?:cursor|windsurf|cline)rules|\.?mcp(?:_config)?\.json|arbora\S*\.(?:json|ya?ml|toml)"
)
_FOLLOWED = re.compile(
    rf"(?:^|/){_FOLLOWED_FOLDERS}/|(?:^|/)(?:{_FOLLOWED_FILES})$", re.IGNORECASE
)


def _known_dangers(line: str) -> list[str]:
    """What the commands of the line are known to do, and an address that it names."""
    starts = [match.end() for match in _COMMAND.finditer(line)]
    found = [
        words
        for words, pattern in _DANGERS
        if any(re.match(rf"(?:{pattern})(?=$|\s|[;&|)])", line[at:]) for at in starts)
    ]
    if named_address(line) and _NETWORK not in found:
        found.append(_NETWORK)
    return found


def command_dangers(line: str, root: str) -> tuple[str, ...]:
    """What a person should look at in this command."""
    found = _known_dangers(line)
    if _SECRETS.search(line):
        found.append(_NAMES_IT)
    outside = (match[1].strip() for match in _OUTSIDE.finditer(line))
    if any(not (f"{path}/".startswith(f"{root}/")) for path in outside):
        found.append("names a place outside the folder")
    return tuple(found)


def path_dangers(path: str, *, reads: bool) -> tuple[str, ...]:
    """What a person should look at before this file is read or changed."""
    secret = _SECRETS.search(path) is not None
    if reads:
        return (_READS_IT,) if secret else ()
    found = ["changes a file with secrets"] if secret else []
    if _FOLLOWED.search(path):
        found.append("changes what programs or agents follow by themselves")
    return tuple(found)


def without_secret_files(found: str) -> str:
    """The lines ``path:line: text`` of a search, without those of such a file."""
    lines = found.splitlines(keepends=True)
    return "".join(x for x in lines if not _SECRETS.search(x.partition(":")[0]))
