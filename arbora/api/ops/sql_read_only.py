"""Whether one SQL text only reads (ARBORA-OPS-R018.2).

The engine's ``Sql`` method runs a change as readily as a read, while ``query.sql`` is
served as a read: no plan, no approval. So the text is checked before it is sent. The check
does not parse SQL. It admits a small, certain form and refuses whatever it is not sure of.
"""

from __future__ import annotations

import re

#: Text with no effect on the words of a statement: quoted text, quoted names, comments.
_QUIET = re.compile(
    r"""'(?:[^']|'')*+' | "(?:[^"]|"")*+" | --[^\n\r]* | /\*(?:(?!/\*|\*/).)*+\*/""",
    re.VERBOSE | re.DOTALL,
)
#: What the pass above may read differently from the engine: an escape string, a quote or
#: comment that never ends, a nested comment, dollar quoting, a backtick name, a lone CR.
_UNSURE = re.compile(r"['\"`\r\0]|/\*|\*/|\$(?!\d)")
_ESCAPE_STRING = re.compile(r"\b(?:e|u&)$", re.IGNORECASE)
_STARTS = frozenset({"SELECT", "WITH", "VALUES", "EXPLAIN"})
_CHANGES = frozenset(
    "ALTER ATTACH CALL COPY CREATE DECLARE DELETE DO DROP EXECUTE GRANT INSERT INSTALL "
    "INTO LOAD MERGE PRAGMA PREPARE REFRESH REVOKE SET TRUNCATE UPDATE UPSERT".split()
)
#: Functions a SELECT can call that write: they move a stored sequence.
_WRITERS = frozenset({"NEXTVAL", "SETVAL"})


def _bare(text: str) -> str | None:
    """The text without quoted parts and comments, or None when that is not certain."""
    parts, at = [], 0
    for quiet in _QUIET.finditer(text):
        before = text[at : quiet.start()]
        if quiet[0][0] in "'\"" and _ESCAPE_STRING.search(before):
            return None
        parts.append(before)
        if quiet[0][1:-1].upper() in _WRITERS:  # a quoted name still names a function
            parts.append(quiet[0][1:-1])
        at = quiet.end()
    parts.append(text[at:])
    bare = " ".join(parts)
    return None if _UNSURE.search(bare) else bare


#: A letter outside ASCII, or a number that a word follows without a space (``1INTO``).
_UNCLEAR_WORD = re.compile(
    r"[^\x00-\x7f]|(?<![\w$])\d+(?![eE]\d+(?!\w)|[eE][-+]\d)[^\W\d]|\$\d+[^\W\d]",
)


def _words(statement: str) -> list[str]:
    """The words of a statement; none when another reader could split them otherwise."""
    if _UNCLEAR_WORD.search(statement):
        return []
    return [word.upper() for word in re.findall(r"\w+", statement)]


def change_in(text: str) -> str | None:
    """Why ``text`` is not one certain read, or None when it is."""
    bare = _bare(text.replace("\r\n", "\n"))
    if bare is None:
        return "the quoting or a comment of the statement is not certain"
    statement = bare.strip().removesuffix(";")
    if ";" in statement:
        return "only one statement is admitted"
    words = _words(statement)
    if not words or words[0] not in _STARTS:
        return (
            "a read starts with SELECT, WITH, VALUES or EXPLAIN; quote a name with other"
            " letters than a to z, and put a space after a number"
        )
    found = sorted((_CHANGES | _WRITERS).intersection(words))
    return f"{found[0]} is not a read; quote it if it is a name" if found else None
