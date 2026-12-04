"""high_cyclomatic_complexity counts paths, not question marks."""

from __future__ import annotations

import importlib.util

import pytest

import desloppify_ts.languages.typescript.detectors.smells.detector_flow as flow_mod
from desloppify_ts.languages.typescript.detectors.smells.detector_flow import (
    _detect_high_cyclomatic_complexity,
)
from desloppify_ts.languages.typescript.detectors.smells.helpers import _file_context

HAS_TREESITTER = importlib.util.find_spec("tree_sitter_language_pack") is not None
needs_treesitter = pytest.mark.skipif(
    not HAS_TREESITTER, reason="the syntax-tree count needs tree-sitter"
)


@pytest.fixture
def no_tree(monkeypatch):
    """Count on the regex fallback, as without tree-sitter."""
    monkeypatch.setattr(flow_mod, "parsed_file", lambda _path: None)
    monkeypatch.setattr(flow_mod, "parse_text", lambda _text, _path: None)


@pytest.fixture(params=["tree", "regex"])
def counter(request, monkeypatch):
    """Both counters: the syntax tree and the regex fallback must agree."""
    if request.param == "tree":
        if not HAS_TREESITTER:
            pytest.skip("the syntax-tree count needs tree-sitter")
    else:
        request.getfixturevalue("no_tree")
    return request.param


def _complexities(content: str) -> dict[str, int | None]:
    functions = flow_mod._functions(_file_context("test.ts", content))
    return {f.name: flow_mod._cyclomatic_complexity(f) for f in functions}


def _reported(content: str) -> list[tuple[int, str]]:
    counts: dict[str, list[dict]] = {"high_cyclomatic_complexity": []}
    _detect_high_cyclomatic_complexity(_file_context("test.ts", content), counts)
    return [(m["line"], m["content"]) for m in counts["high_cyclomatic_complexity"]]


def _wrap(statement: str) -> str:
    return f"function pick(a: Shape, c: Shape) {{\n  {statement}\n}}\n"


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("return a ?? c;", 2),
        ("return a?.b;", 1),
        ("return a?.b ?? c;", 2),
        ("return a?.b?.(c)?.[0];", 1),
        ("const read = function (x?: string) {};", 1),
        ("const row: { id?: string; label?: string } = a;", 1),
        ("const pair: [number, string?] = a;", 1),
        ("if (a) {\n    c();\n  } else if (c) {\n    a();\n  }", 3),
        ("if (a) {\n    c();\n  } else if (c) {\n    a();\n  } else if (a.b) {}", 4),
        ("return a ? 1 : c ? 2 : 3;", 3),
        ("return a?.b ? a?.c : c?.d;", 2),
        ("return (a && c) || a.b;", 3),
        ("a.b ??= 1;\n  a.c ||= 2;\n  a.d &&= 3;", 4),
        ("switch (a) {\n    case 1:\n    case 2:\n      break;\n    default:\n  }", 3),
        ("try {\n    a();\n  } catch (error) {\n    c(error);\n  }", 2),
        ("try {\n    a();\n  } catch {\n    c();\n  }", 2),
        ("for (const x of a) {}\n  for (const k in a) {}", 3),
        ("for (let i = 0; i < 3; i++) {}\n  while (a) {}", 3),
        ("do {\n    a();\n  } while (c);", 2),
        ("return a.load().catch(c);", 1),
        ("return Symbol.for(a);", 1),
        ("// if (a) { return a ? 1 : 2; }\n  return c;", 1),
    ],
)
def test_each_branch_counts_once(counter, statement, expected):
    assert _complexities(_wrap(statement))["pick"] == expected


EXAMPLE = (
    "function toRow(entry: Entry) {\n"
    "  return {\n"
    "    id: entry?.id ?? null,\n"
    "    label: entry?.label ?? '',\n"
    "    group: entry?.group?.label ?? null,\n"
    "    points: entry?.points ?? 0,\n"
    "    place: entry?.place ?? null,\n"
    "  }\n"
    "}\n"
)


def test_object_of_optional_reads_is_not_complex(counter):
    assert _complexities(EXAMPLE) == {"toRow": 6}
    assert _reported(EXAMPLE) == []


def test_sixteen_paths_are_reported_and_fifteen_are_not(counter):
    def chain(branches: int) -> str:
        arms = " else ".join(
            f"if (x === {i}) {{\n    return {i};\n  }}" for i in range(branches)
        )
        return f"function pick(x: number) {{\n  {arms}\n  return -1;\n}}\n"

    assert _reported(chain(14)) == []
    assert _reported(chain(15)) == [(1, "pick() — cyclomatic complexity 16")]


@needs_treesitter
class TestOnSyntaxTree:
    def test_conditional_type_is_not_a_ternary(self):
        content = _wrap(
            "type Pick<T> = T extends string ? 1 : 2;\n  return a as Pick<a>;"
        )
        assert _complexities(content)["pick"] == 1

    def test_optional_method_and_mapped_modifier_are_not_branches(self):
        content = _wrap(
            "type Loose<T> = { [K in keyof T]?: T[K] };\n"
            "  interface Hooks { done?(): void }\n"
            "  return a as Loose<Hooks>;"
        )
        assert _complexities(content)["pick"] == 1

    def test_operators_in_strings_and_regexes_are_not_branches(self):
        content = _wrap("return '?? || && ?' + `if (x) ${a}` + /a?|b/.source;")
        assert _complexities(content)["pick"] == 1

    def test_named_nested_function_keeps_its_own_branches(self):
        content = (
            "function outer(xs: number[]) {\n"
            "  function inner(x: number) {\n"
            "    if (x > 1) {\n"
            "      return 1;\n"
            "    }\n"
            "    return x ? 2 : 3;\n"
            "  }\n"
            "  const half = (x: number) => (x ? x / 2 : 0);\n"
            "  const table = {\n"
            "    read(x: number) {\n"
            "      return x || 1;\n"
            "    },\n"
            "  };\n"
            "  return xs.length ? [inner, half, table] : [];\n"
            "}\n"
        )
        assert _complexities(content) == {
            "outer": 2,
            "inner": 3,
            "half": 2,
            "table.read": 2,
        }

    def test_anonymous_callback_counts_toward_the_function_around_it(self):
        content = (
            "function outer(xs: number[]) {\n"
            "  return xs\n"
            "    .filter((x) => x > 0 && x < 9)\n"
            "    .map(function (x) {\n"
            "      if (x > 4) {\n"
            "        return 1;\n"
            "      }\n"
            "      return 0;\n"
            "    });\n"
            "}\n"
        )
        assert _complexities(content) == {"outer": 3}

    def test_concise_arrow_body_is_counted_from_its_root(self):
        content = "const pick = (x?: number) => (x ? x?.toFixed() ?? '' : '');\n"
        assert _complexities(content) == {"pick": 3}


def test_regex_fallback_counts_nested_functions_with_the_outer_one(no_tree):
    content = (
        "function outer(xs: number[]) {\n"
        "  function inner(x: number) {\n"
        "    return x ? 2 : 3;\n"
        "  }\n"
        "  return xs.length ? inner : null;\n"
        "}\n"
    )
    assert _complexities(content)["outer"] == 3
