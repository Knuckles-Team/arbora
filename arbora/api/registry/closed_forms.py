"""The texts that are certainly harmless, each as one closed form (ARBORA-OPS-R867.13).

Nothing here looks for a dangerous word. A text either has the one form that is described
below, token by token, or it does not count as harmless. So a writing that nobody thought of
asks a person once too often, and never once too little. Where two readers of a language
could end a string or a comment at different places, the text is not accepted either.
"""

from __future__ import annotations

import re

__all__ = ["inserts_only", "reads_only"]

#: Blanks and comments of a SPARQL text.
_GAP = r"(?:[ \t\r\n]|\#[^\r\n]*+)*+"
_IRI = r'<[^\x00-\x20<>"{}|^`\\]*+>'
_ESCAPED = r"""\\[tbnrf"'\\]"""
_STRING = rf'''(?:
      """(?:"{{0,2}}(?:[^"\\]|{_ESCAPED}))*+"""
    | \'\'\'(?:'{{0,2}}(?:[^'\\]|{_ESCAPED}))*+\'\'\'
    | (?!""")"(?:[^"\\\r\n]|{_ESCAPED})*+"
    | (?!\'\'\')'(?:[^'\\\r\n]|{_ESCAPED})*+'
)'''
#: Triples. A comment, an address and a string are one token, whatever they hold.
_TRIPLES = rf"""(?:[^<>"'\#{{}}\\]|\#[^\r\n]*+|{_IRI}|{_STRING})*+"""
#: Prefixes, then exactly one ``INSERT DATA`` with its triples and graphs, then nothing.
_INSERT_DATA = re.compile(
    rf"""{_GAP}
    (?:(?:BASE|PREFIX{_GAP}(?:[A-Za-z][\w.-]*+)?:){_GAP}{_IRI}{_GAP})*+
    INSERT{_GAP}DATA{_GAP}
    \{{{_TRIPLES}(?:\{{{_TRIPLES}\}}{_TRIPLES})*+\}}{_GAP}""",
    re.VERBOSE | re.IGNORECASE | re.ASCII,
)
#: The engine turns a letter written as its number into the letter before it reads anything.
_NUMBERED = re.compile(r"\\u", re.IGNORECASE)


def inserts_only(text: str) -> bool:
    """Whether a SPARQL update is one ``INSERT DATA`` and nothing else."""
    return _NUMBERED.search(text) is None and _INSERT_DATA.fullmatch(text) is not None


_GRAPHQL_TOKEN = re.compile(
    r"""(?P<skipped>[ \t\r\n,]|\#[^\r\n]*+|"(?:[^"\\\r\n]|\\.)*+")
    |(?P<open>[({[])|(?P<close>[)}\]])
    |(?P<word>[$@]?[A-Za-z_][A-Za-z0-9_]*+)
    |(?P<other>[-+!:=|&.0-9])""",
    re.VERBOSE,
)
#: Two readers end these at different places: a lone carriage return, three quotes.
_GRAPHQL_UNSURE = re.compile(r'\r(?!\n)|"""')
_PAIRS = frozenset({"()", "{}", "[]"})
_DIRECTIVES = r"(?:@\w+[ ](?:\(\)[ ])?)*+"
#: One query, and fragments, by what stands outside every bracket.
_GRAPHQL_READ = re.compile(
    rf"""(?:fragment[ ]\w+[ ]on[ ]\w+[ ]{_DIRECTIVES}\{{\}}[ ])*+
    (?:query[ ](?:\w+[ ])?(?:\(\)[ ])?{_DIRECTIVES})?\{{\}}[ ]
    (?:fragment[ ]\w+[ ]on[ ]\w+[ ]{_DIRECTIVES}\{{\}}[ ])*+""",
    re.VERBOSE | re.ASCII,
)


class _Outside:
    """What a GraphQL text holds outside its brackets; ``broken`` when it can not be read."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.opened: list[str] = []
        self.broken = False

    def close(self, bracket: str) -> None:
        pair = (self.opened.pop() if self.opened else "") + bracket
        self.broken |= pair not in _PAIRS
        self.keep(pair)

    def keep(self, part: str) -> None:
        if not self.opened:
            self.parts.append(part + " ")

    def take(self, kind: str, token: str) -> None:
        if kind == "open":
            self.opened.append(token)
        elif kind == "close":
            self.close(token)
        elif kind != "skipped" or token[0] == '"':
            self.keep(token)


def _outside(text: str) -> str:
    """The outer form of a GraphQL text, or empty when a token is not known."""
    held, at = _Outside(), 0
    while (found := _GRAPHQL_TOKEN.match(text, at)) is not None:
        held.take(str(found.lastgroup), found[0])
        at = found.end()
    readable = at == len(text) and not held.opened and not held.broken
    return "".join(held.parts) if readable else ""


def reads_only(text: str) -> bool:
    """Whether a GraphQL text is one query with its fragments and nothing else."""
    unsure = _GRAPHQL_UNSURE.search(text) is not None
    return not unsure and _GRAPHQL_READ.fullmatch(_outside(text)) is not None
