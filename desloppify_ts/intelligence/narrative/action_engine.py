"""Action computation engine used by narrative query generation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from desloppify_ts.engine._scoring.detection import merge_potentials
from desloppify_ts.engine._scoring.results.core import compute_score_impact
from desloppify_ts.intelligence.narrative._constants import DETECTOR_TOOLS
from desloppify_ts.intelligence.narrative.action_engine_routing import (
    _annotate_with_clusters,
    _append_debt_action,
    _append_refactor_actions,
    _append_reorganize_actions,
    _assign_priorities,
    _dimension_name,
)
from desloppify_ts.intelligence.narrative.action_models import ActionContext, ActionItem
from desloppify_ts.languages.framework import autofix_command, fixer_for_issue
from desloppify_ts.state_io import StateModel


def open_by_fixer(issues: Mapping[str, Any]) -> dict[str, dict[str, int]]:
    """Count open findings per fixer that handles them: ``{detector: {fixer: n}}``."""
    counts: dict[str, dict[str, int]] = {}
    for issue in issues.values():
        if issue.get("status") != "open" or issue.get("suppressed"):
            continue
        fixer = fixer_for_issue(issue)
        if fixer:
            by_fixer = counts.setdefault(issue.get("detector", ""), {})
            by_fixer[fixer] = by_fixer.get(fixer, 0) + 1
    return counts


def largest_first(counts: dict[str, int]) -> list[tuple[str, int]]:
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def _state_issues(state: StateModel) -> Mapping[str, Any]:
    return state.get("work_items") or state.get("issues", {})


def _impact_calculator(
    dimension_scores: dict[str, dict[str, Any]],
    state: StateModel,
) -> Callable[[str, int], float]:
    """Build an impact estimator closure keyed by detector and count."""
    merged_potentials = merge_potentials(state.get("potentials", {}))
    if not merged_potentials or not dimension_scores:
        return lambda _detector, _count: 0.0

    scoring_view = {
        name: {
            "score": values["score"],
            "tier": values.get("tier", 3),
            "detectors": values.get("detectors", {}),
        }
        for name, values in dimension_scores.items()
    }

    def _impact(detector: str, count: int) -> float:
        return compute_score_impact(scoring_view, merged_potentials, detector, count)

    return _impact


def _append_auto_fix_actions(
    actions: list[ActionItem],
    by_detector: dict[str, int],
    by_fixer: dict[str, dict[str, int]],
    impact_for: Callable[[str, int], float],
) -> None:
    """Append one auto-fix action per fixer, and a manual one for the rest.

    A detector's fixers may cover only some of its findings, so each action
    counts the findings its fixer handles.
    """
    for detector, tool_info in DETECTOR_TOOLS.items():
        if tool_info["action_type"] != "auto_fix":
            continue
        count = by_detector.get(detector, 0)
        if count == 0:
            continue

        fixable = 0
        for fixer, fixer_count in largest_first(by_fixer.get(detector, {})):
            fixable += fixer_count
            command = autofix_command(fixer)
            actions.append(
                {
                    "type": "auto_fix",
                    "detector": detector,
                    "count": fixer_count,
                    "description": (
                        f"{fixer_count} {detector} issues — run "
                        f"`{command}` to preview, then apply"
                    ),
                    "command": command,
                    "impact": round(impact_for(detector, fixer_count), 1),
                    "dimension": _dimension_name(detector),
                }
            )

        manual = count - fixable
        if manual > 0:
            actions.append(
                {
                    "type": "manual_fix",
                    "detector": detector,
                    "count": manual,
                    "description": (
                        f"{manual} {detector} issues — inspect with "
                        "`desloppify-ts next` and fix manually"
                    ),
                    "command": f"desloppify-ts show {detector} --status open",
                    "impact": round(impact_for(detector, manual), 1),
                    "dimension": _dimension_name(detector),
                }
            )


def compute_actions(ctx: ActionContext) -> list[ActionItem]:
    """Compute prioritized action list with tool mapping."""
    actions: list[ActionItem] = []
    impact_for = _impact_calculator(ctx.dimension_scores, ctx.state)
    by_fixer = ctx.by_fixer
    if by_fixer is None:
        by_fixer = open_by_fixer(_state_issues(ctx.state))

    _append_auto_fix_actions(actions, ctx.by_detector, by_fixer, impact_for)
    _append_reorganize_actions(actions, ctx.by_detector, impact_for)
    _append_refactor_actions(actions, ctx.by_detector, impact_for)
    _append_debt_action(actions, ctx.debt)

    prioritized = _assign_priorities(actions)
    _annotate_with_clusters(prioritized, ctx.clusters)
    return prioritized
