"""List the refusal codes that a medulla checkout can send, for arbora's own table.

Usage: python scripts/list_engine_codes.py <medulla checkout> > tests/api/engine_codes.json

The engine's wheel does not name its codes yet, so the list is read from the source at
the commit that the lock names. `tests/api/test_engine_code_table.py` compares arbora's
table with it. Run it again for each new engine version.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib

_ROUTING = "crates/medulla-capabilities/src/error_routing.rs"
_SERVER = "crates/medulla-types-contract/src/contract/server_error_code.rs"
_CODE = re.compile(r'"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)"')
_REFUSAL = re.compile(r'RefusalCode::new\(\s*"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)"')


def _git(root: str, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", "-C", root, *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _without_tests(source: str) -> str:
    return source.split("#[cfg(test)]", 1)[0]


def _declared(root: str) -> set[str]:
    """The codes of the wire contract and of the typed refusals."""
    routed = _git(root, "show", f"HEAD:{_ROUTING}") + _git(
        root, "show", f"HEAD:{_SERVER}"
    )
    codes = set(_CODE.findall(_without_tests(routed)))
    files = _git(
        root, "grep", "-l", "RefusalCode::new", "HEAD", "--", "crates/*/src/*.rs"
    )
    for name in files.split():
        if "test" not in name:
            codes.update(_REFUSAL.findall(_without_tests(_git(root, "show", name))))
    return codes


def main(root: str) -> None:
    manifest = tomllib.loads(_git(root, "show", "HEAD:Cargo.toml"))
    json.dump(
        {
            "medulla": manifest["package"]["version"],
            "commit": _git(root, "rev-parse", "HEAD").strip(),
            "codes": sorted(_declared(root)),
        },
        sys.stdout,
        indent=1,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main(sys.argv[1])
