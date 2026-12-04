"""Tests for tree-sitter parsing, the parse cache, and responsibility cohesion."""

from __future__ import annotations

import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import desloppify_ts.languages._framework.treesitter as ts_mod
from desloppify_ts.base.runtime_state import make_runtime_context, runtime_scope
from desloppify_ts.languages._framework.treesitter import TYPESCRIPT_SPEC, is_available
from desloppify_ts.languages._framework.treesitter.cache import (
    current_parse_tree_cache,
    disable_parse_cache,
    enable_parse_cache,
)
from desloppify_ts.languages._framework.treesitter.cohesion import (
    detect_responsibility_cohesion,
    make_cohesion_phase,
)
from desloppify_ts.languages._framework.treesitter.parsing import _get_parser
from desloppify_ts.languages.typescript.detectors.deps.imports import ImportExtractor
from desloppify_ts.languages.typescript.syntax.tree import (
    get_parser,
    parse_text,
    parsed_file,
)
from desloppify_ts.languages.typescript.syntax.validation import count_syntax_errors

needs_treesitter = pytest.mark.skipif(
    not is_available(), reason="tree-sitter-language-pack not installed"
)


@pytest.fixture
def ts_file(tmp_path: Path) -> str:
    f = tmp_path / "sample.ts"
    f.write_text("export function add(a: number, b: number) {\n  return a + b;\n}\n")
    return str(f)


def _write(tmp_path: Path, name: str, code: str) -> str:
    f = tmp_path / name
    f.write_text(code)
    return str(f)


def test_is_available_false_when_flag_cleared(monkeypatch) -> None:
    monkeypatch.setattr(ts_mod, "_AVAILABLE", False)
    assert ts_mod.is_available() is False


@needs_treesitter
class TestParseTreeCache:
    def test_cache_hit(self, ts_file):
        parser, _language = _get_parser("tsx")
        with runtime_scope(make_runtime_context()):
            enable_parse_cache()
            try:
                cache = current_parse_tree_cache()
                result1 = cache.get_or_parse(ts_file, parser, "tsx")
                result2 = cache.get_or_parse(ts_file, parser, "tsx")
                assert result1 is not None
                assert result2 is not None
                assert result1[1] is result2[1]
            finally:
                disable_parse_cache()

    def test_cache_disabled(self, ts_file):
        parser, _language = _get_parser("tsx")
        with runtime_scope(make_runtime_context()):
            disable_parse_cache()
            cache = current_parse_tree_cache()
            result1 = cache.get_or_parse(ts_file, parser, "tsx")
            result2 = cache.get_or_parse(ts_file, parser, "tsx")
            assert result1 is not None
            assert result2 is not None
            assert result1[1] is not result2[1]

    def test_cache_cleanup(self):
        with runtime_scope(make_runtime_context()):
            enable_parse_cache()
            cache = current_parse_tree_cache()
            assert cache._enabled
            disable_parse_cache()
            assert not cache._enabled
            assert cache._trees == {}


# Big enough that a parse outlasts the interpreter's thread switch interval,
# so two threads really are inside the parser at the same time.
_LARGE_SOURCE = (
    'import { f } from "./f";\n'
    + "export const values = [\n"
    + "".join(f"  f({i}, (x: number) => x + {i}),\n" for i in range(3000))
    + "];\n"
)


def _on_two_threads(work):
    """Run ``work()`` on two threads at once, the way the scan's prefetch does.

    Returns both results; a thread's exception is re-raised here.
    """
    start = threading.Barrier(2)

    def call():
        start.wait(timeout=30)
        return work()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(contextvars.copy_context().run, call) for _ in range(2)]
        return [future.result(timeout=120) for future in futures]


@needs_treesitter
class TestConcurrentParsing:
    """tree-sitter 0.27 raises "the parser is already in use" when two threads
    parse with one Parser; a scan parses on the main and a prefetch thread."""

    def test_parse_text_on_two_threads(self):
        first, second = _on_two_threads(
            lambda: [parse_text(_LARGE_SOURCE, "values.ts") for _ in range(10)]
        )
        for parsed in first + second:
            assert parsed is not None
            assert not parsed.root.has_error

    def test_parsed_file_on_two_threads(self, tmp_path):
        files = [
            _write(tmp_path, f"values{i}.ts", f"{_LARGE_SOURCE}export const n = {i};\n")
            for i in range(8)
        ]
        with runtime_scope(make_runtime_context()):
            enable_parse_cache()
            try:
                first, second = _on_two_threads(
                    lambda: [parsed_file(filepath) for filepath in files]
                )
            finally:
                disable_parse_cache()
        for filepath, mine, theirs in zip(files, first, second, strict=True):
            assert mine is not None and theirs is not None
            assert mine.source == theirs.source == Path(filepath).read_bytes()
            assert not mine.root.has_error
            assert str(mine.root) == str(theirs.root)
            # Each thread reads its own Tree object.
            assert mine.tree is not theirs.tree

    def test_shared_helpers_on_two_threads(self):
        extractor = ImportExtractor()

        def work():
            return [
                (
                    [ref.specifier for ref in extractor.extract_text(_LARGE_SOURCE)],
                    count_syntax_errors(_LARGE_SOURCE, "values.ts"),
                )
                for _ in range(5)
            ]

        first, second = _on_two_threads(work)
        assert first + second == [(["./f"], 0)] * 10

    def test_each_thread_has_its_own_parser(self):
        mine = get_parser("tsx")
        assert mine is not None
        assert get_parser("tsx") is mine
        with ThreadPoolExecutor(max_workers=1) as pool:
            theirs = pool.submit(get_parser, "tsx").result(timeout=30)
        assert theirs is not None
        assert theirs is not mine

    def test_cached_tree_is_copied_for_another_thread(self, ts_file):
        with runtime_scope(make_runtime_context()):
            enable_parse_cache()
            try:
                mine = parsed_file(ts_file)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    theirs, theirs_again = pool.submit(
                        contextvars.copy_context().run,
                        lambda: (parsed_file(ts_file), parsed_file(ts_file)),
                    ).result(timeout=30)
                assert parsed_file(ts_file).tree is mine.tree
            finally:
                disable_parse_cache()
        assert theirs.tree is not mine.tree
        assert theirs.tree is theirs_again.tree
        assert theirs.source is mine.source
        assert str(theirs.root) == str(mine.root)


@needs_treesitter
class TestResponsibilityCohesion:
    def test_cohesive_file_no_flags(self, tmp_path):
        code = ""
        for i in range(10):
            next_fn = f"fn{i + 1}" if i < 9 else "fn0"
            code += f"function fn{i}() {{\n  {next_fn}();\n  const x = {i};\n  return x;\n}}\n\n"
        path = _write(tmp_path, "cohesive.ts", code)

        entries, checked = detect_responsibility_cohesion(
            [path], TYPESCRIPT_SPEC, min_loc=5
        )

        assert entries == []
        assert checked == 1

    def test_disconnected_singletons_not_flagged(self, tmp_path):
        code = ""
        for i in range(10):
            code += f"function isolated{i}() {{\n  const x = {i};\n  const y = {i * 2};\n  return x + y;\n}}\n\n"
        path = _write(tmp_path, "toolkit.ts", code)

        entries, checked = detect_responsibility_cohesion(
            [path], TYPESCRIPT_SPEC, min_loc=5
        )

        assert entries == []
        assert checked == 1

    def test_mixed_responsibilities_flagged(self, tmp_path):
        groups = [
            ("auth", ["Login", "Validate", "Hash"]),
            ("db", ["Connect", "Query", "Parse"]),
            ("http", ["Serve", "Route", "Respond"]),
        ]
        code = ""
        for prefix, names in groups:
            for name, nxt in zip(names, [*names[1:], None], strict=True):
                call = f"{prefix}{nxt}();" if nxt else "return 1;"
                code += f"function {prefix}{name}() {{ {call} }}\n"
            code += "\n"
        code += (
            "const utilA = () => { return 1; };\nconst utilB = () => { return 2; };\n"
        )
        path = _write(tmp_path, "mixed.ts", code)

        entries, checked = detect_responsibility_cohesion(
            [path], TYPESCRIPT_SPEC, min_loc=5
        )

        assert len(entries) == 1
        assert entries[0]["component_count"] >= 5
        assert checked == 1


def test_make_cohesion_phase_label() -> None:
    assert make_cohesion_phase(TYPESCRIPT_SPEC).label == "Responsibility cohesion"


def test_make_cohesion_phase_run_with_entries(tmp_path) -> None:
    phase = make_cohesion_phase(TYPESCRIPT_SPEC)
    lang = SimpleNamespace(file_finder=lambda _path: ["src/big.ts"])
    entry = {
        "file": "src/big.ts",
        "component_count": 6,
        "function_count": 14,
        "families": ["auth", "db", "http"],
    }
    with patch(
        "desloppify_ts.languages._framework.treesitter.cohesion.detect_responsibility_cohesion",
        return_value=([entry], 1),
    ):
        issues, potentials = phase.run(tmp_path, lang)

    assert potentials["responsibility_cohesion"] == 1
    assert issues[0]["detector"] == "responsibility_cohesion"
    assert issues[0]["detail"]["families"] == ["auth", "db", "http"]
