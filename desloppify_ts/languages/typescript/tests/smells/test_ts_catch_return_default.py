"""``catch_return_default`` reports catch blocks that hand back defaults as a
result, not those that return a failure result.

Each case runs on the syntax tree and again with tree-sitter switched off.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import desloppify_ts.languages.typescript.syntax.tree as tree_mod
from desloppify_ts.languages.typescript.detectors.smells import detect_smells

HAS_TREESITTER = importlib.util.find_spec("tree_sitter_language_pack") is not None


@pytest.fixture(autouse=True)
def _root(tmp_path, set_project_root):
    """Point PROJECT_ROOT at the tmp directory via RuntimeContext."""


@pytest.fixture(params=["tree", "fallback"])
def mode(request, monkeypatch):
    if request.param == "tree" and not HAS_TREESITTER:
        pytest.skip("needs tree-sitter")
    if request.param == "fallback":
        monkeypatch.setattr(tree_mod, "get_parser", lambda grammar: None)
        assert tree_mod.parse_text("x;", "a.ts") is None
    return request.param


def _catch_lines(tmp_path: Path, catch_body: str) -> list[int]:
    content = (
        "export async function load() {\n"
        "  try {\n"
        "    return await fetchWidgets()\n"
        f"  }} catch (err) {{\n{catch_body}\n  }}\n"
        "}\n"
    )
    (tmp_path / "load.ts").write_text(content)
    entries, _ = detect_smells(tmp_path)
    return sorted(
        match["line"]
        for entry in entries
        if entry["id"] == "catch_return_default"
        for match in entry["matches"]
    )


@pytest.mark.parametrize(
    "catch_body",
    [
        "    return { items: [], total: 0, loading: false }",
        "    return { success: false, data: null, error: null }",
        "    return { ok: false, data: null, count: 0 }",
    ],
    ids=["defaults", "null-error", "no-reason"],
)
def test_defaults_are_reported(tmp_path, mode, catch_body):
    assert _catch_lines(tmp_path, catch_body) == [4]


@pytest.mark.parametrize(
    "catch_body",
    [
        "    return { ok: false, error: err instanceof Error ? err.name : 'offline',"
        " retryable: false }",
        "    console.error('load failed', err)\n"
        "    return { ok: false, message: 'Could not load', rejected: false }",
        "    return { status: 'failed', reason: 'timeout', data: null, count: 0 }",
        "    return { data: null, total: 0, cause: err }",
    ],
    ids=["uses-error", "message", "status-reason", "error-as-cause"],
)
def test_failure_results_are_not_reported(tmp_path, mode, catch_body):
    assert _catch_lines(tmp_path, catch_body) == []
