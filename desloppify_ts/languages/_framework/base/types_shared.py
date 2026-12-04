"""Shared dataclasses and typed records for language framework configs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

CoverageStatus = Literal["full", "reduced"]


class DetectorCoverageRecord(TypedDict, total=False):
    """Persisted detector-level coverage confidence metadata."""

    detector: str
    status: CoverageStatus
    confidence: float
    summary: str
    impact: str
    remediation: str
    tool: str
    reason: str


class DetectorEntry(TypedDict):
    """Shared normalized detector-entry shape across framework boundaries."""

    file: str
    tier: int
    confidence: str
    summary: str
    line: NotRequired[int]
    detail: NotRequired[dict[str, Any]]
    name: NotRequired[str]


class ScanCoverageRecord(TypedDict, total=False):
    """Persisted scan-level coverage snapshot for one language run."""

    status: CoverageStatus
    confidence: float
    detectors: dict[str, DetectorCoverageRecord]
    warnings: list[DetectorCoverageRecord]
    updated_at: str


@dataclass(frozen=True)
class DetectorCoverageStatus:
    """Coverage-confidence metadata for a detector in the current scan."""

    detector: str
    status: CoverageStatus
    confidence: float = 1.0
    summary: str = ""
    impact: str = ""
    remediation: str = ""
    tool: str = ""
    reason: str = ""


@dataclass(frozen=True)
class LangSecurityResult:
    """Normalized return shape for language-specific security hooks."""

    entries: list[DetectorEntry]
    files_scanned: int
    coverage: DetectorCoverageStatus | None = None


@dataclass
class FixResult:
    """Return type for fixer wrappers that need to carry metadata."""

    entries: list[dict]
    skip_reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class FixerConfig:
    """Configuration for an auto-fixer."""

    label: str
    detect: Callable[[Path], list[dict]]
    fix: Callable[..., FixResult]
    detector: str  # issue detector name (for state resolution)
    verb: str = "Fixed"
    dry_verb: str = "Would fix"
    # Signature: (path, state, prev_score, dry_run, *, lang=None) -> None
    post_fix: Callable[..., None] | None = None
    # Known to produce broken or behavior-changing edits on some inputs.
    # Unsafe fixers only write with ``--unsafe`` and are never suggested.
    unsafe: bool = False
    # Issue ``detail`` values a finding of ``detector`` must carry for this
    # fixer to handle it. Empty: the fixer handles every finding of ``detector``.
    detail_match: dict[str, str] = field(default_factory=dict)

    def handles(self, issue: Mapping[str, Any]) -> bool:
        """True when this fixer acts on the given finding."""
        if issue.get("detector") != self.detector:
            return False
        detail = issue.get("detail")
        if not isinstance(detail, Mapping):
            return not self.detail_match
        return all(detail.get(key) == value for key, value in self.detail_match.items())


@dataclass(frozen=True)
class LangValueSpec:
    """Typed language option/setting schema entry."""

    type: type
    default: object
    description: str = ""


__all__ = [
    "CoverageStatus",
    "DetectorEntry",
    "DetectorCoverageRecord",
    "DetectorCoverageStatus",
    "FixerConfig",
    "FixResult",
    "LangSecurityResult",
    "LangValueSpec",
    "ScanCoverageRecord",
]
