"""The arguments that name what a general tool acts on (ARBORA-OPS-R918.28).

One tool can change a note or post a payment: its document type and its method decide that.
Such a tool is listed here with the arguments that an approver has to read, because its
connector does not say which of its values are secret. A call that leaves one out, or gives
one that is no short plain text, is refused and not asked about.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from arbora.access.fixed_values import FixedValues
from arbora.core.tool_names import row_of

__all__ = ["TargetNotShown", "names_its_target", "target_values"]

_MAX_TEXT = 140
_DOCUMENT = ("doctype", "name")
_TARGETS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "erpnext_amend_document": _DOCUMENT,
        "erpnext_call_method": ("method",),
        "erpnext_cancel_document": _DOCUMENT,
        "erpnext_create_document": ("doctype",),
        "erpnext_delete_document": _DOCUMENT,
        "erpnext_make_mapped_document": ("method", "source_name"),
        "erpnext_rename_document": ("doctype", "old_name", "new_name"),
        "erpnext_run_document_method": (*_DOCUMENT, "method"),
        "erpnext_set_value": (*_DOCUMENT, "fieldname"),
        "erpnext_submit_document": _DOCUMENT,
        "erpnext_update_document": _DOCUMENT,
    }
)


class TargetNotShown(Exception):
    """An argument that names the target is missing or can not be shown."""

    def __init__(self, argument: str) -> None:
        super().__init__(argument)
        self.argument = argument


def names_its_target(tool: str) -> bool:
    """Whether an approver reads what a call of ``tool`` acts on."""
    return row_of(tool, _TARGETS) is not None


def _is_plain(value: Any) -> bool:
    """Short text of one line that looks to the approver as it is."""
    return (
        isinstance(value, str) and 0 < len(value) <= _MAX_TEXT and value.isprintable()
    )


def target_values(tool: str, arguments: Any) -> FixedValues:
    """The values that name the target of the call; empty for a tool that is not listed.

    Raises:
        TargetNotShown: an approver could not read what the call acts on.
    """
    given = arguments if isinstance(arguments, Mapping) else {}
    names = row_of(tool, _TARGETS) or ()
    for name in names:
        if not _is_plain(given.get(name)):
            raise TargetNotShown(name)
    return frozenset((name, json.dumps(given[name])) for name in names)
