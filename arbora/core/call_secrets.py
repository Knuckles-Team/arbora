"""The secret texts of the calls that are going on, so that nothing shows them again.

A call learns its secrets once, where its tool's declaration was read. Whatever stores or
sends a text afterwards asks :func:`hidden`: an event, a kept result, an error text, a log
line, a message (ARBORA-A2A-R022.5). One run holds the secrets of all its calls together.
"""

from __future__ import annotations

import functools
import json
import threading
from collections.abc import Callable, Coroutine, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

__all__ = [
    "MASK",
    "CallSecrets",
    "call_secrets",
    "current_secrets",
    "hidden",
    "with_call_secrets",
]

#: The word that the connector SDK writes for a declared secret.
MASK = "[REDACTED_SECRET]"
#: A shorter text is masked in its own argument only: it would match inside other words.
_SHORTEST = 4
#: A text below this length is hidden only where it stands as a whole word.
_A_WORD = 8
#: How often JSON text can stand inside JSON text in a kept conversation.
_DEEPEST = 5
#: Where a text begins in the content, its length there, and in how many JSON texts it is.
type Place = tuple[int, int, int]
#: With more texts than this none can be looked for in time, so no text is shown.
_MOST = 8_192


def _forms(secret: str) -> set[str]:
    """A secret as it is, and as it stands inside JSON text."""
    return {
        secret,
        json.dumps(secret)[1:-1],
        json.dumps(secret, ensure_ascii=False)[1:-1],
    }


def _place(text: str, content: str) -> Place | None:
    """The first place of ``text`` in JSON text, which can hold JSON text of its own."""
    forms = {text}
    for depth in range(_DEEPEST):
        for form in sorted(forms):
            if (start := content.find(form)) >= 0:
                return start, len(form), depth
        forms = {deeper for form in forms for deeper in _forms(form)}
    return None


def _text_at(content: str, place: Any) -> str:
    """The text at ``place``, as it was before it stood in JSON text."""
    start, length, depth = place
    fits = 0 <= start < start + length <= len(content) and 0 <= depth < _DEEPEST
    if not fits:
        raise ValueError("a place is outside of the content")
    text = content[start : start + length]
    for _ in range(depth):
        text = str(json.loads(f'"{text}"'))
    return text


def _is_word(text: str, start: int, end: int) -> bool:
    """Whether no letter or digit stands directly before or after this part."""
    return not (text[:start][-1:].isalnum() or text[end : end + 1].isalnum())


def _found(text: str, secrets: Iterable[str]) -> list[tuple[int, int]]:
    """Where each secret stands in ``text``, also where two of them overlap."""
    found = []
    for secret in secrets:
        start = text.find(secret)
        while start >= 0:
            if len(secret) >= _A_WORD or _is_word(text, start, start + len(secret)):
                found.append((start, start + len(secret)))
            start = text.find(secret, start + 1)
    return sorted(found)


def _joined(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """The spans in order, with overlapping ones as one."""
    joined: list[tuple[int, int]] = []
    for start, end in spans:
        if joined and start < joined[-1][1]:
            before = joined.pop()
            start, end = before[0], max(end, before[1])
        joined.append((start, end))
    return joined


class CallSecrets:
    """The secret texts of one run, or of one call outside a run. Tasks share it."""

    def __init__(self) -> None:
        self._texts: frozenset[str] = frozenset()
        self._too_many = False
        self._lock = threading.Lock()

    @property
    def empty(self) -> bool:
        """Whether there is nothing to hide."""
        return not (self._too_many or self._texts)

    def learn(self, secrets: Iterable[str]) -> None:
        """Hide ``secrets`` from now on."""
        found = {
            form for text in secrets if len(text) >= _SHORTEST for form in _forms(text)
        }
        with self._lock:
            self._texts = self._texts | found
            self._too_many = self._too_many or len(self._texts) > _MOST

    @property
    def too_many(self) -> bool:
        """Whether there are more texts than can be looked for."""
        return self._too_many

    def places(self, content: str) -> list[Place]:
        """Where each text stands in ``content``; a text that is not there has no place."""
        found = (_place(text, content) for text in sorted(self._texts))
        return [place for place in found if place is not None]

    def take_up(self, content: str, places: Iterable[Any], too_many: bool) -> None:
        """Hide the texts at these places of ``content`` too, beside those of before.

        Raises:
            ValueError: a place does not fit ``content``.
        """
        texts = frozenset(_text_at(content, place) for place in places)
        with self._lock:
            self._texts = self._texts | texts
            self._too_many = self._too_many or too_many

    def hidden(self, value: Any) -> Any:
        """``value`` with each secret text masked, in names and in values."""
        if self.empty or value is None or isinstance(value, bool):
            return value
        if isinstance(value, Mapping):
            return {
                self.hidden(name): self.hidden(item) for name, item in value.items()
            }
        if isinstance(value, list | tuple):
            return [self.hidden(item) for item in value]
        text = self._masked(str(value))
        return value if text == str(value) else text

    def _masked(self, text: str) -> str:
        if self._too_many:
            return MASK
        for start, end in reversed(_joined(_found(text, self._texts))):
            text = text[:start] + MASK + text[end:]
        return text

    def ready(self, text: str) -> int:
        """How much of a growing ``text`` can go out: whole words and whole secrets."""
        settled = text[: len(text) - self._unfinished(text)]
        cut = max(settled.rfind(mark) for mark in (" ", "\n", "\t")) + 1
        moved = self._start_of_divided(text, cut)
        while moved < cut:
            cut, moved = moved, self._start_of_divided(text, moved)
        return cut

    def _unfinished(self, text: str) -> int:
        """How many characters at the end of ``text`` could be the start of a secret."""
        begins: dict[str, list[str]] = {}
        for secret in self._texts:
            begins.setdefault(secret[0], []).append(secret)
        longest = max(map(len, self._texts), default=0)
        for start in range(max(0, len(text) - longest + 1), len(text)):
            tail = text[start:]
            if any(secret.startswith(tail) for secret in begins.get(text[start], ())):
                return len(tail)
        return 0

    def _start_of_divided(self, text: str, cut: int) -> int:
        """Where the first secret that ``cut`` divides begins, else ``cut``."""
        starts = [
            text.find(secret, max(0, cut - len(secret) + 1), cut + len(secret) - 1)
            for secret in self._texts
        ]
        return min((start for start in starts if 0 <= start < cut), default=cut)


_current: ContextVar[CallSecrets | None] = ContextVar(
    "arbora_call_secrets", default=None
)


@contextmanager
def call_secrets() -> Iterator[CallSecrets]:
    """The secrets of the run around this block, else new ones for the block."""
    held = _current.get()
    if held is not None:
        yield held
        return
    token = _current.set(CallSecrets())
    try:
        yield current_secrets()
    finally:
        _current.reset(token)


def current_secrets() -> CallSecrets:
    """What the call or the run that is going on keeps secret; empty outside of one."""
    held = _current.get()
    return CallSecrets() if held is None else held


def hidden(value: Any) -> Any:
    """``value`` without a secret of the call or of the run that is going on."""
    return current_secrets().hidden(value)


def with_call_secrets[**P, T](
    work: Callable[P, Coroutine[Any, Any, T]],
) -> Callable[P, Coroutine[Any, Any, T]]:
    """Run ``work`` in :func:`call_secrets`."""

    @functools.wraps(work)
    async def kept(*args: P.args, **kwargs: P.kwargs) -> T:
        with call_secrets():
            return await work(*args, **kwargs)

    return kept
