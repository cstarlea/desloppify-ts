"""Pure grouping/description/action strategy for plan auto-clustering."""

from __future__ import annotations

from desloppify_ts.base.registry import DetectorMeta
from desloppify_ts.engine._plan.constants import AUTO_PREFIX
from desloppify_ts.engine._state.issue_semantics import (
    is_assessment_request,
    is_review_finding,
)
from desloppify_ts.languages.framework import autofix_command, fixer_for_issue


def grouping_key(issue: dict, meta: DetectorMeta | None) -> str | None:
    """Compute a deterministic grouping key for a issue.

    Returns ``None`` for judgment-required detectors — these flow through the
    review process as mechanical evidence rather than becoming auto-tasks.
    """
    detector = issue.get("detector", "")

    if meta is None:
        return f"detector::{detector}"

    if is_review_finding(issue) or is_assessment_request(issue):
        detail = issue.get("detail") or {}
        dimension = detail.get("dimension", "")
        if dimension:
            return f"review::{dimension}"
        return f"detector::{detector}"

    if meta.needs_judgment:
        return None

    # One cluster per fixer: its action is that fixer's command, so it may
    # only hold the findings that fixer handles.
    fixer = fixer_for_issue(issue)
    if fixer:
        return f"auto::{detector}::{fixer}"

    detail = issue.get("detail") or {}
    kind = detail.get("kind", "")
    if kind:
        return f"detector::{detector}::{kind}"
    return f"detector::{detector}"


def cluster_name_from_key(key: str) -> str:
    """Convert a grouping key to an ``auto/...`` cluster name."""
    parts = key.split("::")
    if len(parts) == 2:
        prefix_type = parts[0]
        if prefix_type == "review":
            return f"{AUTO_PREFIX}review-{parts[1]}"
        return f"{AUTO_PREFIX}{parts[1]}"
    if len(parts) == 3 and parts[0] == "auto":
        return f"{AUTO_PREFIX}{parts[2]}"
    if len(parts) == 3:
        return f"{AUTO_PREFIX}{parts[1]}-{parts[2]}"
    return f"{AUTO_PREFIX}{key.replace('::', '-')}"


def generate_description(
    members: list[dict],
    meta: DetectorMeta | None,
) -> str:
    """Generate a human-readable cluster description."""
    count = len(members)
    detector = members[0].get("detector", "") if members else ""

    if is_review_finding(members[0]) or is_assessment_request(members[0]):
        detail = (members[0].get("detail") or {}) if members else {}
        dimension = detail.get("dimension", detector)
        return f"Address {count} {dimension} review issues"

    display = meta.display if meta else detector

    if members and fixer_for_issue(members[0]):
        return f"Remove {count} {display} issues"

    return f"Fix {count} {display} issues"


def strip_guidance_examples(guidance: str) -> str:
    """Strip subtype examples from guidance text."""
    if " — " in guidance:
        return guidance.split(" — ", 1)[0].strip()
    return guidance


_ACTION_TYPE_TEMPLATES: dict[str, str] = {
    "reorganize": "reorganize with desloppify-ts move",
    "refactor": "review and refactor each issue",
    "manual_fix": "review and fix each issue",
}


def fixer_from_key(key: str) -> str | None:
    """The fixer an ``auto::<detector>::<fixer>`` grouping key stands for."""
    parts = key.split("::")
    if len(parts) == 3 and parts[0] == "auto":
        return parts[2]
    return None


def generate_action(
    meta: DetectorMeta | None,
    subtype: str | None,
    *,
    fixer: str | None = None,
) -> str:
    """Generate an action string from detector metadata.

    ``fixer`` is the fixer that handles every member of the cluster, if any.
    """
    if fixer:
        return autofix_command(fixer)

    if meta is None:
        return "review and fix each issue"

    if meta.tool == "move":
        return "desloppify-ts move"

    if meta.guidance:
        if subtype:
            return strip_guidance_examples(meta.guidance)
        return meta.guidance

    return _ACTION_TYPE_TEMPLATES.get(meta.action_type, "review and fix each issue")


__all__ = [
    "cluster_name_from_key",
    "fixer_from_key",
    "generate_action",
    "generate_description",
    "grouping_key",
    "strip_guidance_examples",
]
