"""What the bypass covers, in one place for every door (ARBORA-OPS-R918.29.3).

Every door that would ask a person describes its act here: an approval, a held call in a
program, a step in a folder, a call that leaves. The answer says only whether the mode may
cover such an act. Whether it is on for this person and this session is asked beside it,
new for each call (:meth:`arbora.access.bypass_approvals.BypassApprovals.lets`).
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Act", "bypass_covers"]


@dataclass(frozen=True, slots=True)
class Act:
    """What a door knows about one act; each fact here can keep it with the person."""

    #: It moves money, or nobody says that it does not.
    pays: bool = False
    #: Two people decide about it, or the rule can not be read.
    two_people: bool = False
    #: Its operation or its tool is a person's own act, for example rights, an unknown
    #: tool, or one that does whatever its arguments say.
    persons_own: bool = False
    #: It sends words to the open web or to an address that the agent chose.
    leaves: bool = False
    #: The session read a file with secrets before.
    after_secrets: bool = False


def bypass_covers(act: Act) -> bool:
    """Whether arbora may answer for the person while the mode is on."""
    stays = (
        act.pays,
        act.two_people,
        act.persons_own,
        act.leaves and act.after_secrets,
    )
    return not any(stays)
