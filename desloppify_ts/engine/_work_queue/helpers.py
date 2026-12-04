"""Predicates and small utilities for work queue items."""

from __future__ import annotations

import re
from fnmatch import fnmatch
from typing import Any

from desloppify_ts.base.enums import issue_status_tokens
from desloppify_ts.base.registry import DETECTORS
from desloppify_ts.engine._plan.cluster_semantics import (
    ACTION_TYPE_AUTO_FIX,
    ACTION_TYPE_MANUAL_FIX,
)
from desloppify_ts.engine._plan.constants import is_triage_id
from desloppify_ts.engine._state.issue_semantics import (
    is_assessment_request,
    is_review_finding,
)
from desloppify_ts.engine._work_queue.types import WorkQueueItem
from desloppify_ts.languages.framework import autofix_command

ALL_STATUSES = set(issue_status_tokens(include_all=True))
ACTION_TYPE_PRIORITY = {"auto_fix": 0, "refactor": 1, "manual_fix": 2, "reorganize": 3}
ATTEST_EXAMPLE = (
    "I have actually [DESCRIBE THE CONCRETE CHANGE YOU MADE] "
    "and I am not gaming the score by resolving without fixing."
)
SKIP_ATTEST_EXAMPLE = (
    "I have reviewed this against the code and I am not gaming the score "
    "by skipping a real defect."
)


def detail_dict(item: WorkQueueItem | dict[str, Any]) -> dict[str, Any]:
    """Return issue detail as a dict; tolerate legacy/non-dict payloads."""
    detail = item.get("detail")
    return detail if isinstance(detail, dict) else {}


def status_matches(item_status: str, status_filter: str) -> bool:
    return status_filter == "all" or item_status == status_filter


def is_subjective_issue(item: WorkQueueItem | dict[str, Any]) -> bool:
    return is_assessment_request(item)


def is_review_issue(item: WorkQueueItem | dict[str, Any]) -> bool:
    return is_review_finding(item)


def is_subjective_queue_item(item: WorkQueueItem | dict[str, Any]) -> bool:
    """True for subjective work items, including collapsed subjective clusters."""
    if item.get("kind") == "subjective_dimension":
        return True
    if item.get("kind") == "cluster":
        members = item.get("members", [])
        return bool(members) and all(
            m.get("kind") == "subjective_dimension" for m in members
        )
    return False


def is_auto_fix_item(item: WorkQueueItem | dict[str, Any]) -> bool:
    """Return True when a queue item semantically represents auto-fix work."""
    action_type = str(item.get("action_type") or "").strip()
    if action_type:
        return action_type == ACTION_TYPE_AUTO_FIX
    command = str(item.get("primary_command") or "").strip()
    return command.startswith("desloppify-ts autofix ") and "--dry-run" in command


def review_issue_weight(item: WorkQueueItem | dict[str, Any]) -> float:
    """Return review issue weight aligned with issues list ordering."""
    confidence = str(item.get("confidence", "low")).lower()
    weight_by_confidence = {
        "high": 1.0,
        "medium": 0.7,
        "low": 0.3,
    }
    weight = weight_by_confidence.get(confidence, 0.3)
    if detail_dict(item).get("holistic"):
        weight *= 10.0
    return float(weight)


def scope_matches(item: WorkQueueItem | dict[str, Any], scope: str | None) -> bool:
    """Apply show-style pattern matching against a queue item."""
    if not scope:
        return True

    item_id = item.get("id", "")
    detector = item.get("detector", "")
    filepath = item.get("file", "")
    summary = item.get("summary", "")
    dimension = detail_dict(item).get("dimension_name", "")
    kind = item.get("kind", "")

    if "*" in scope:
        return any(
            fnmatch(candidate, scope)
            for candidate in (item_id, filepath, detector, dimension, summary)
        )

    if "::" in scope:
        return item_id.startswith(scope)

    lowered = scope.lower()
    if kind == "subjective_dimension":
        return (
            lowered in item_id.lower()
            or lowered in dimension.lower()
            or lowered in summary.lower()
        )

    # Hash suffix: 8+ hex chars matches the tail segment of a issue ID.
    if len(lowered) >= 8 and re.fullmatch(r"[0-9a-f]+", lowered):
        return item_id.lower().endswith("::" + lowered)

    return (
        detector == scope
        or filepath == scope
        or filepath.startswith(scope.rstrip("/") + "/")
    )


def workflow_stage_name(item: WorkQueueItem | dict[str, Any]) -> str:
    """Resolve the triage stage name from an item, with fallbacks."""
    stage_name = str(item.get("stage_name", "")).strip()
    if stage_name:
        return stage_name

    stage_name = str(detail_dict(item).get("stage", "")).strip()
    if stage_name:
        return stage_name

    item_id = str(item.get("id", "")).strip()
    if is_triage_id(item_id):
        return item_id.split("::", 1)[1]
    return ""


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", text.lower()).strip("_")


def action_type_for_issue(
    item: WorkQueueItem | dict[str, Any], fixer: str | None
) -> str:
    """Action type of one finding: auto-fix only when a fixer handles it."""
    if fixer:
        return ACTION_TYPE_AUTO_FIX
    meta = DETECTORS.get(item.get("detector", ""))
    if meta is None or meta.action_type == ACTION_TYPE_AUTO_FIX:
        return ACTION_TYPE_MANUAL_FIX
    return meta.action_type


def primary_command_for_issue(item: WorkQueueItem, *, fixer: str | None = None) -> str:
    if fixer:
        return autofix_command(fixer)
    if is_assessment_request(item):
        dim_key = (item.get("detail") or {}).get("dimension", "")
        if dim_key:
            return f"desloppify-ts review --prepare --dimensions {dim_key}"
        return "desloppify-ts review --prepare"
    return f'desloppify-ts plan resolve "{item.get("id", "")}" --note "<what you did>" --confirm'


__all__ = [
    "ALL_STATUSES",
    "ATTEST_EXAMPLE",
    "action_type_for_issue",
    "SKIP_ATTEST_EXAMPLE",
    "detail_dict",
    "is_auto_fix_item",
    "is_review_issue",
    "is_subjective_issue",
    "is_subjective_queue_item",
    "primary_command_for_issue",
    "review_issue_weight",
    "scope_matches",
    "slugify",
    "status_matches",
    "workflow_stage_name",
]
