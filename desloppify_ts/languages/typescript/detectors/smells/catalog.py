"""Catalog metadata for TypeScript smell checks."""

from __future__ import annotations

# A line pattern counts where its match starts in code, or with an
# ``anchor``, where it opens a string literal or is in a comment (see
# ``SourceText.search``). Checks without a pattern have their own detectors.
# ``skip_in_tests`` drops a check's matches in test-zone files, where it is
# the normal idiom: fixture URLs and colours, mocks cast through
# ``unknown``, ``!`` on known results, expected type errors.
# ``skip_in_scripts`` does the same for script-zone files (CLIs, tools).
TS_SMELL_CHECKS = [
    {
        "id": "empty_catch",
        "label": "Empty catch blocks",
        "pattern": None,
        "severity": "high",
    },
    {
        "id": "any_type",
        "label": "Explicit `any` types",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "ts_ignore",
        "label": "@ts-ignore suppressions",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "ts_expect_error_undocumented",
        "label": "@ts-expect-error without an explanation",
        "pattern": None,
        "severity": "low",
        "skip_in_tests": True,
    },
    {
        "id": "ts_nocheck",
        "label": "@ts-nocheck disables all type checking",
        "pattern": r"^\s*//\s*@ts-nocheck",
        "anchor": "comment",
        "severity": "high",
    },
    {
        "id": "non_null_assert",
        "label": "Non-null assertions (`!`)",
        "pattern": None,
        "severity": "low",
        "skip_in_tests": True,
    },
    {
        "id": "hardcoded_color",
        "label": "Hardcoded color values",
        "pattern": r"""(?:color|background|border|fill|stroke)\s*[:=]\s*['"]#[0-9a-fA-F]{3,8}['"]""",
        "severity": "medium",
        "skip_in_tests": True,
    },
    {
        "id": "hardcoded_rgb",
        "label": "Hardcoded rgb/rgba",
        "pattern": r"rgba?\(\s*\d+",
        "severity": "medium",
    },
    {
        "id": "async_no_await",
        "label": "Async functions without await",
        "pattern": None,
        "severity": "medium",
        # Test stubs and fakes mirror async interfaces with plain values.
        "skip_in_tests": True,
    },
    {
        "id": "magic_number",
        "label": "Magic numbers (>1000 in logic)",
        "pattern": None,
        "severity": "low",
        "skip_in_tests": True,
    },
    {
        "id": "console_error_no_throw",
        "label": "console.error without throw/return",
        "pattern": None,
        "severity": "medium",
        # A CLI reports to stderr by design; a test mocks console.error.
        "skip_in_tests": True,
        "skip_in_scripts": True,
    },
    {
        "id": "empty_if_chain",
        "label": "Empty if/else chains",
        "pattern": None,
        "severity": "high",
    },
    {
        "id": "dead_useeffect",
        "label": "useEffect with empty body",
        "pattern": None,
        "severity": "high",
    },
    {
        "id": "swallowed_error",
        "label": "Catch blocks that only log (swallowed errors)",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "hardcoded_url",
        "label": "Hardcoded URL in source code",
        "pattern": r"""(?:['\"])https?://[^\s'\"]+(?:['\"])""",
        "anchor": "literal",
        "severity": "medium",
        "skip_in_tests": True,
    },
    {
        "id": "todo_fixme",
        "label": "TODO/FIXME/HACK comments",
        "pattern": r"//\s*(?:TODO|FIXME|HACK|XXX)",
        "anchor": "comment",
        "severity": "low",
    },
    {
        "id": "debug_tag",
        "label": "Vestigial debug tag in log/print",
        "pattern": r"""(?:['"`])\[([A-Z][A-Z0-9_]{2,})\]\s""",
        "anchor": "literal",
        "severity": "low",
    },
    {
        "id": "monster_function",
        "label": "Monster function (>150 LOC)",
        "pattern": None,
        "severity": "high",
    },
    {
        "id": "stub_function",
        "label": "Stub function (body is empty/return-only)",
        "pattern": None,
        "severity": "low",
    },
    {
        "id": "voided_symbol",
        "label": "Dead internal code (void-suppressed unused symbol)",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "window_global",
        "label": "Window global escape hatch (window.__*)",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "workaround_tag",
        "label": "Workaround tag in comment ([PascalCaseTag])",
        "pattern": r"//.*\[([A-Z][a-z]+(?:[A-Z][a-z]+)+)\]",
        "anchor": "comment",
        "severity": "low",
    },
    {
        "id": "catch_return_default",
        "label": "Catch block returns default object (silent failure)",
        "pattern": None,
        "severity": "high",
    },
    {
        "id": "as_any_cast",
        "label": "`as any` type casts",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "double_cast",
        "label": "Double casts through `unknown` (`as unknown as T`)",
        "pattern": None,
        "severity": "medium",
        "skip_in_tests": True,
    },
    {
        "id": "sort_no_comparator",
        "label": ".sort() without comparator function",
        "pattern": None,
        "severity": "medium",
        "skip_in_tests": True,
    },
    {
        "id": "switch_no_default",
        "label": "Switch without default case",
        "pattern": None,
        "severity": "low",
    },
    {
        "id": "nested_closure",
        "label": "Closures nested 4+ deep — name the inner functions and move them out",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "high_cyclomatic_complexity",
        "label": "High cyclomatic complexity (>15 branches)",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "css_monolith",
        "label": "Large stylesheet file (300+ LOC)",
        "pattern": None,
        "severity": "medium",
    },
    {
        "id": "css_important_overuse",
        "label": "Heavy !important usage in stylesheet",
        "pattern": None,
        "severity": "low",
    },
    {
        "id": "docs_scripts_drift",
        "label": "README missing key package scripts",
        "pattern": None,
        "severity": "low",
    },
]

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

__all__ = ["SEVERITY_ORDER", "TS_SMELL_CHECKS"]
