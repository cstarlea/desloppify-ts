"""Fixer registry assembly for TypeScript."""

from __future__ import annotations

import importlib

import desloppify_ts.languages.typescript.detectors.logs as logs_detector_mod
import desloppify_ts.languages.typescript.detectors.smells as smells_detector_mod
import desloppify_ts.languages.typescript.detectors.unused as unused_detector_mod
from desloppify_ts.engine._state.filtering import issue_id
from desloppify_ts.languages._framework.base.types import FixerConfig
from desloppify_ts.languages._framework.issue_factories import unused_issue_name

_FIXERS_MODULE = "desloppify_ts.languages.typescript.fixers"


def _ts_fixers_mod():
    return importlib.import_module(_FIXERS_MODULE)


def _det_unused(cat):
    """Create a detector function for a specific unused category."""

    def f(path):
        entries = unused_detector_mod.detect_unused(path, category=cat)[0]
        for entry in entries:
            entry["issue_id"] = issue_id(
                "unused", entry["file"], unused_issue_name(entry)
            )
        return entries

    return f


def _det_logs(path):
    """Detect tagged debug logs."""
    entries = logs_detector_mod.detect_logs(path).entries
    for entry in entries:
        entry["issue_id"] = issue_id("logs", entry["file"], entry["tag"])
    return entries


def _det_smell(smell_id):
    """Create a detector function for a specific smell ID."""

    def f(path):
        matches = next(
            (
                e.get("matches", [])
                for e in smells_detector_mod.detect_smells(path)[0]
                if e["id"] == smell_id
            ),
            [],
        )
        for match in matches:
            match["smell_id"] = smell_id
            match["issue_id"] = issue_id("smells", match["file"], smell_id)
        return matches

    return f


def _fix_vars(entries, *, dry_run=False):
    """Fix unused vars, returning FixResult."""
    return _ts_fixers_mod().fix_unused_vars(entries, dry_run=dry_run)


def _fix_logs(entries, *, dry_run=False):
    """Fix debug logs, normalizing result keys."""
    result = _ts_fixers_mod().fix_debug_logs(entries, dry_run=dry_run)
    for r in result.entries:
        r["removed"] = r.get("tags", r.get("removed", []))
    return result


def _unused_fixer(label, category, fix, verb, dry_verb) -> FixerConfig:
    """A fixer for the ``unused`` findings of one category."""
    return FixerConfig(
        label,
        _det_unused(category),
        fix,
        "unused",
        verb,
        dry_verb,
        detail_match={"category": category},
    )


def _smell_fixer(label, smell_id, fix, verb, dry_verb) -> FixerConfig:
    """A fixer for the ``smells`` findings of one smell ID."""
    return FixerConfig(
        label,
        _det_smell(smell_id),
        fix,
        "smells",
        verb,
        dry_verb,
        detail_match={"smell_id": smell_id},
    )


def get_ts_fixers() -> dict[str, FixerConfig]:
    """Build the TypeScript fixer registry (lazy-loaded).

    This is the only place that says which findings a fixer handles: the
    category or smell ID given here selects the entries the fixer runs on and
    is what ``FixerConfig.handles`` matches a finding against.
    """
    fixers_mod = _ts_fixers_mod()
    removed, would_remove = "Removed", "Would remove"
    return {
        "unused-imports": _unused_fixer(
            "unused imports",
            "imports",
            fixers_mod.fix_unused_imports,
            removed,
            would_remove,
        ),
        "debug-logs": FixerConfig(
            "tagged debug logs",
            _det_logs,
            _fix_logs,
            "logs",
            removed,
            would_remove,
        ),
        "unused-vars": _unused_fixer(
            "unused vars", "vars", _fix_vars, removed, would_remove
        ),
        "unused-params": _unused_fixer(
            "unused params",
            "params",
            fixers_mod.fix_unused_params,
            "Prefixed",
            "Would prefix",
        ),
        "dead-useeffect": _smell_fixer(
            "dead useEffect calls",
            "dead_useeffect",
            fixers_mod.fix_dead_useeffect,
            removed,
            would_remove,
        ),
        "empty-if-chain": _smell_fixer(
            "empty if/else chains",
            "empty_if_chain",
            fixers_mod.fix_empty_if_chain,
            removed,
            would_remove,
        ),
    }


__all__ = ["get_ts_fixers"]
