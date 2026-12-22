"""What a rendered chart reports, in words (ARBORA-OPS-R933).

The caller hands over the render result it has. The text repeats what the result states,
and it says so when a chart is an approximation.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from arbora.api.ops._common import Params, build_read_op
from arbora.api.registry import OpSpec


class ChartDescribeParams(Params):
    #: The result of a render: ``row_count``, ``lod_tier``, ``exact``, ``reduction``.
    view_result: dict[str, Any] = Field(min_length=1)
    #: The chart's specification; only the kind of its first mark is read.
    spec: dict[str, Any] = Field(default_factory=dict)


class ChartDescription(Params):
    summary: str
    mark: str | None = None
    row_count: int | None = None
    lod_tier: Any = None
    exact: bool | None = None
    reduction: Any = None


def spec_mark(spec: Any) -> Any:
    """The kind of the first mark of a specification, or ``None``."""
    marks = spec.get("marks") if isinstance(spec, dict) else None
    if isinstance(marks, list) and marks and isinstance(marks[0], dict):
        return marks[0].get("kind")
    return None


def summary_parts(vr: Mapping[str, Any], mark: Any) -> list[str]:
    """The plain-language sentences describing what a ``ViewResult`` reports.

    States only what the payload itself carries, and is explicit that a
    non-exact render is an approximation the caller must not read as precise.
    """
    row_count = vr.get("row_count")
    what = f"a {mark} chart" if mark else "a chart"
    parts = [
        f"Rendered {what} from {row_count if row_count is not None else 'an unknown number of'} row(s)."
    ]
    lod_tier = vr.get("lod_tier")
    if lod_tier is not None:
        parts.append(f"LOD tier: {lod_tier}.")
    exact = vr.get("exact")
    if exact is True:
        parts.append(
            "Exact — every row is individually represented; no reduction was applied."
        )
    elif exact is False:
        reduction = vr.get("reduction")
        parts.append(
            f"Approximated (reduction: {reduction or 'unknown'}) — not every row is individually "
            "represented; treat values read off this chart as visual trends, not precise per-row facts."
        )
    wall_time_ms = vr.get("wall_time_ms")
    if wall_time_ms is not None:
        parts.append(f"Rendered in {wall_time_ms} ms.")
    return parts


async def handle_chart_describe(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Describe the chart that the caller handed over; no engine call."""
    del context, op
    view, mark = params["view_result"], spec_mark(params.get("spec"))
    fields = ("row_count", "lod_tier", "exact", "reduction")
    return ChartDescription(
        summary=" ".join(summary_parts(view, mark)),
        mark=None if mark is None else str(mark),
        **{name: view.get(name) for name in fields},
    ).model_dump()


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="charts.describe",
            summary="Say in words what a rendered chart reports",
            examples=("describe this chart",),
            params=ChartDescribeParams,
            result=ChartDescription,
            handler="arbora.api.ops.charts.handle_chart_describe",
            scope="kg:read",
        ),
    )


specs = operations
