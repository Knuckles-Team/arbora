"""The shapes of the texts that the refusal of a waiting operation may carry.

A text without its shape is left out of the answer, so no value of an argument gets there
(ARBORA-OPS-R918.27).
"""

from __future__ import annotations

import re
from types import MappingProxyType

__all__ = ["APPROVAL_TEXTS", "POLICY_TEXTS", "ROLE", "SENTENCE"]

#: A sentence that arbora wrote: letters and plain signs, so no address and no number.
SENTENCE = re.compile(r"[A-Za-z][A-Za-z ,.:_'-]{0,239}")
_APPROVAL = r"action_approval:[A-Za-z0-9:_-]{1,128}"
#: What a refusal by a rule names: the way on, and the engine method that needs its own call.
POLICY_TEXTS = MappingProxyType(
    {"next_step": SENTENCE, "method": re.compile(r"[A-Z][A-Za-z0-9]{1,63}")}
)
ROLE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}")
APPROVAL_TEXTS = MappingProxyType(
    {
        "reason": re.compile(r"[a-z][a-z0-9_]{0,63}|[a-z]{2,16}( [a-z]{2,16}){1,7}"),
        "approval_id": re.compile(_APPROVAL),
        "action_class": re.compile(r"[\x21-\x7e]{1,512}"),
        "where": SENTENCE,
        "next_step": SENTENCE,
        # Without sign-in: the page of this very process, or how to start one.
        "console_url": re.compile(r"/console/approve/" + _APPROVAL),
        "open_command": re.compile(
            r"arbora open --port [0-9]{1,5} --approval " + _APPROVAL
        ),
        "install_command": re.compile(r"pip install 'arbora\[overstory\]'"),
        "start_command": re.compile(
            r"arbora --transport (stdio|streamable-http --host [0-9A-Za-z.:-]{1,253} "
            r"--port [0-9]{1,5} --auth-type none)"
        ),
    }
)
