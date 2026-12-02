"""Type stubs for dynamically generated medulla.generated.models types.

These types are generated at build time from medulla's spec system and
are not available as Python source in the installed package. This stub
file allows mypy to resolve them without type: ignore suppressions.
"""
from __future__ import annotations

class IrreversibilityClass:
    IRREVERSIBLE: str = "irreversible"
    REVERSIBLE: str = "reversible"


class AutonomyRequest:
    irreversibility: str

    def __init__(self, *, irreversibility: str) -> None:
        ...

    def model_dump(self, *, mode: str) -> dict: ...


class FamilyAnswerAutonomyValue:
    verdict: object


class FamilyAnswerAutonomy:
    value: FamilyAnswerAutonomyValue

    def __init__(self, **kwargs: object) -> None:
        ...

    @classmethod
    def model_validate(cls, obj: object) -> FamilyAnswerAutonomy: ...

