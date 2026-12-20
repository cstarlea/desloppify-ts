"""Helper utilities shared by detector phase runners."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from desloppify_ts.base.coercions import coerce_confidence
from desloppify_ts.base.discovery.paths import get_project_root
from desloppify_ts.base.discovery.source import DEFAULT_EXCLUSIONS
from desloppify_ts.base.output.fallbacks import warn_best_effort
from desloppify_ts.base.output.terminal import log
from desloppify_ts.engine._state.filtering import make_issue
from desloppify_ts.engine.policy.zones import should_skip_issue
from desloppify_ts.languages._framework.base.types import (
    DetectorCoverageStatus,
    DetectorEntry,
    LangRuntimeContract,
)
from desloppify_ts.state_io import Issue


def _filter_boilerplate_entries_by_zone(
    entries: list[DetectorEntry],
    zone_map,
) -> list[DetectorEntry]:
    """Keep only in-scope, zone-allowed boilerplate clusters."""
    if zone_map is None:
        return entries

    known_files = set(zone_map.all_files())
    filtered: list[DetectorEntry] = []
    skipped = 0
    for entry in entries:
        locations = entry.get("locations", [])
        kept_locations = [
            loc
            for loc in locations
            if loc.get("file") in known_files
            and not should_skip_issue(
                zone_map,
                loc.get("file", ""),
                "boilerplate_duplication",
            )
        ]
        distinct_files = {loc["file"] for loc in kept_locations}
        if len(distinct_files) < 2:
            skipped += 1
            continue

        normalized = dict(entry)
        normalized["locations"] = sorted(
            kept_locations,
            key=lambda item: (item.get("file", ""), item.get("line", 0)),
        )
        normalized["distinct_files"] = len(distinct_files)
        filtered.append(normalized)

    if skipped:
        log(f"         zones: {skipped} boilerplate clusters excluded")
    if entries and not any(
        loc.get("file") in known_files
        for entry in entries
        for loc in entry.get("locations", [])
    ):
        warn_best_effort(
            f"Boilerplate duplication: none of the {len(entries)} jscpd clusters "
            "point at a scanned file; their paths don't match the scan. "
            "Duplication is not measured."
        )
    return filtered


def _enclosing_git_root(start: Path) -> Path | None:
    for directory in (start, *start.parents):
        if (directory / ".git").exists():
            return directory
    return None


def _external_test_roots(path_root: Path, project_root: Path) -> list[Path]:
    """Directories whose test folders may hold tests for the scanned path.

    The project root, plus every ancestor of the scan path up to the enclosing
    git root (or the project root, outside git): a sub-folder scan still finds
    the repository's ``test/`` for its modules. The git root bounds the walk.
    """
    roots = [project_root]
    resolved_root = project_root.resolve()
    start = path_root if path_root.is_dir() else path_root.parent
    boundary = _enclosing_git_root(start)
    if boundary is None and start.is_relative_to(resolved_root):
        boundary = resolved_root
    if boundary is None:
        return roots
    for directory in start.parents:
        if not directory.is_relative_to(boundary):
            break
        if directory != resolved_root:
            roots.append(directory)
    return roots


def _find_external_test_files(
    path: Path,
    lang: LangRuntimeContract,
    *,
    get_project_root_fn: Callable[[], Path] = get_project_root,
) -> set[str]:
    """Find test files in standard locations outside the scanned path."""
    extra = set()
    path_root = path.resolve()
    project_root = get_project_root_fn()
    test_dirs = getattr(lang, "external_test_dirs", None) or ["tests", "test"]
    exts = tuple(getattr(lang, "test_file_extensions", None) or lang.extensions)
    for base in _external_test_roots(path_root, project_root):
        for test_dir in test_dirs:
            directory = base / test_dir
            if not directory.is_dir():
                continue
            if directory.resolve().is_relative_to(path_root):
                continue
            for root, dirnames, files in os.walk(directory):
                dirnames[:] = [d for d in dirnames if d not in DEFAULT_EXCLUSIONS]
                for filename in files:
                    if any(filename.endswith(ext) for ext in exts):
                        extra.add(os.path.join(root, filename))
    return extra


def _entries_to_issues(
    detector: str,
    entries: list[DetectorEntry],
    *,
    default_name: str = "",
    include_zone: bool = False,
    zone_map=None,
) -> list[Issue]:
    """Convert detector entries to normalized issues."""
    results: list[Issue] = []
    for entry in entries:
        issue = make_issue(
            detector,
            entry["file"],
            entry.get("name", default_name),
            tier=entry["tier"],
            confidence=entry["confidence"],
            summary=entry["summary"],
            detail=entry.get("detail", {}),
        )
        if include_zone and zone_map is not None:
            zone = zone_map.get(entry["file"])
            if zone is not None:
                issue["zone"] = zone.value
        results.append(issue)
    return results


def _log_phase_summary(
    label: str,
    results: list[Issue],
    potential: int,
    unit: str,
    *,
    log_fn: Callable[[str], None] = log,
) -> None:
    """Emit standardized shared-phase summary logging."""
    if results:
        log_fn(f"         {label}: {len(results)} issues ({potential} {unit})")
    else:
        log_fn(f"         {label}: clean ({potential} {unit})")


def _coverage_to_dict(coverage: DetectorCoverageStatus) -> dict[str, Any]:
    return {
        "detector": coverage.detector,
        "status": coverage.status,
        "confidence": round(coerce_confidence(coverage.confidence), 2),
        "summary": coverage.summary,
        "impact": coverage.impact,
        "remediation": coverage.remediation,
        "tool": coverage.tool,
        "reason": coverage.reason,
    }


def _merge_detector_coverage(
    existing: dict[str, Any],
    incoming: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(existing)
    merged["status"] = (
        "reduced"
        if str(existing.get("status", "full")) == "reduced"
        or str(incoming.get("status", "full")) == "reduced"
        else "full"
    )
    merged["confidence"] = round(
        min(
            coerce_confidence(existing.get("confidence")),
            coerce_confidence(incoming.get("confidence")),
        ),
        2,
    )

    for key in ("summary", "impact", "remediation", "tool", "reason"):
        current = str(merged.get(key, "") or "").strip()
        update = str(incoming.get(key, "") or "").strip()
        if update and not current:
            merged[key] = update
        elif update and current and update not in current:
            merged[key] = f"{current} | {update}"
    return merged


def _record_detector_coverage(
    lang: LangRuntimeContract,
    coverage: DetectorCoverageStatus | None,
) -> None:
    if coverage is None:
        return
    normalized = _coverage_to_dict(coverage)
    detector = str(normalized.get("detector", "")).strip()
    if not detector:
        return
    existing = lang.detector_coverage.get(detector)
    if isinstance(existing, dict):
        lang.detector_coverage[detector] = _merge_detector_coverage(
            existing, normalized
        )
    else:
        lang.detector_coverage[detector] = normalized


def record_reduced_coverage(
    lang: LangRuntimeContract,
    coverage: DetectorCoverageStatus | None,
) -> None:
    """Record a detector's degraded coverage and surface it as a scan warning.

    Use this when a detector could not run as intended (missing tool, config
    error) so the gap shows up in scan output instead of reading as clean.
    """
    if coverage is None or coverage.status != "reduced":
        return
    _record_detector_coverage(lang, coverage)
    warnings = getattr(lang, "coverage_warnings", None)
    if isinstance(warnings, list) and not any(
        isinstance(entry, dict) and entry.get("detector") == coverage.detector
        for entry in warnings
    ):
        warnings.append(_coverage_to_dict(coverage))


__all__ = [
    "_coverage_to_dict",
    "_entries_to_issues",
    "_filter_boilerplate_entries_by_zone",
    "_find_external_test_files",
    "_log_phase_summary",
    "_merge_detector_coverage",
    "_record_detector_coverage",
    "record_reduced_coverage",
]
