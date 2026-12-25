"""Where arbora keeps the keys that it makes for itself (ARBORA-IDENTITY-R056).

One list: ``arbora.identity.own_keys`` makes and reads the keys, and
``arbora.security.own_secrets`` never gives them to a server. A key that is added here is
made, kept and guarded.
"""

from __future__ import annotations

from pathlib import Path

__all__ = [
    "ISSUER_KEY_RING_PATH",
    "KEPT_KEYS",
    "PLAN_SEAL_KEY_PATH",
    "SESSION_KEY_PATH",
    "kept_key_folder",
]

#: The ring that signs arbora's own tokens.
ISSUER_KEY_RING_PATH = "arbora/identity/issuer-signing-keys"
#: Seals the sign-in cookie of the browser.
SESSION_KEY_PATH = "arbora/identity/web-session-key"
#: Kept, because a restart must not lose a call that a person has approved.
PLAN_SEAL_KEY_PATH = "arbora/identity/plan-seal-key"
#: The place of each key in the vault; without a vault its last part names the file.
KEPT_KEYS = (ISSUER_KEY_RING_PATH, SESSION_KEY_PATH, PLAN_SEAL_KEY_PATH)


def kept_key_folder() -> Path:
    """The folder of the key files, for an installation without a vault."""
    from arbora.core.settings import data_dir

    return data_dir() / "identity" / "keys"
