"""nested_closure measures how deep closures nest, not how many there are."""

from __future__ import annotations

import importlib.util

import pytest

import desloppify_ts.languages.typescript.detectors.smells.detector_flow as flow_mod
from desloppify_ts.languages.typescript.detectors.smells.detector_core import (
    _text_closure_nesting,
)
from desloppify_ts.languages.typescript.detectors.smells.detector_flow import (
    _detect_nested_closures,
)
from desloppify_ts.languages.typescript.detectors.smells.helpers import _file_context

HAS_TREESITTER = importlib.util.find_spec("tree_sitter_language_pack") is not None
needs_treesitter = pytest.mark.skipif(
    not HAS_TREESITTER, reason="the syntax-tree depth needs tree-sitter"
)


@pytest.fixture
def no_tree(monkeypatch):
    """Measure on the bracket-tracking fallback, as without tree-sitter."""
    monkeypatch.setattr(flow_mod, "parsed_file", lambda _path: None)
    monkeypatch.setattr(flow_mod, "parse_text", lambda _text, _path: None)


@pytest.fixture(params=["tree", "text"])
def measure(request):
    """Both measures: the syntax tree and the text fallback must agree."""
    if request.param == "tree":
        if not HAS_TREESITTER:
            pytest.skip("the syntax-tree depth needs tree-sitter")
    else:
        request.getfixturevalue("no_tree")
    return request.param


def _reported(content: str, filename: str = "test.ts") -> list[tuple[int, str]]:
    counts: dict[str, list[dict]] = {"nested_closure": []}
    _detect_nested_closures(_file_context(filename, content), counts)
    return [(m["line"], m["content"]) for m in counts["nested_closure"]]


def _depths(content: str, filename: str = "test.ts") -> dict[str, int]:
    ctx = _file_context(filename, content)
    return {
        f.name: flow_mod._closure_nesting(ctx, f)[0] for f in flow_mod._functions(ctx)
    }


def test_sibling_callbacks_in_a_hook_are_not_nesting(measure):
    content = (
        "export function usePanel() {\n"
        "  const [open, setOpen] = useState(false)\n"
        "  const show = useCallback(() => { setOpen(true) }, [])\n"
        "  const hide = useCallback(() => { setOpen(false) }, [])\n"
        "  const flip = useCallback(() => { setOpen((was) => !was) }, [])\n"
        "  useEffect(() => { track(open) }, [open])\n"
        "  return { open, show, hide, flip }\n"
        "}\n"
    )
    assert _reported(content) == []
    assert _depths(content)["usePanel"] == 2


def test_sibling_mocks_are_not_nesting(measure):
    content = (
        "function fakeStore() {\n"
        "  const load = vi.fn(() => {\n    return rows\n  })\n"
        "  const save = vi.fn(() => {\n    saved += 1\n  })\n"
        "  const drop = vi.fn(() => {\n    saved = 0\n  })\n"
        "  const peek = vi.fn(() => {\n    return saved\n  })\n"
        "  return { load, save, drop, peek }\n"
        "}\n"
    )
    assert _reported(content) == []
    assert _depths(content)["fakeStore"] == 1


_FOUR_DEEP = (
    "function sync(shelves) {\n"
    "  shelves.forEach((shelf) => {\n"
    "    shelf.boxes.forEach(function (box) {\n"
    "      box.items.forEach((item) => {\n"
    "        item.tags.forEach((tag) => {\n"
    "          record(shelf, box, item, tag)\n"
    "        })\n"
    "      })\n"
    "    })\n"
    "  })\n"
    "}\n"
)
_THREE_DEEP = (
    "function sync(shelves) {\n"
    "  shelves.forEach((shelf) => {\n"
    "    shelf.boxes.forEach(function (box) {\n"
    "      box.items.forEach((item) => {\n"
    "        record(shelf, box, item)\n"
    "      })\n"
    "    })\n"
    "  })\n"
    "  shelves.forEach((shelf) => {\n    count(shelf)\n  })\n"
    "}\n"
)


def test_four_levels_are_reported_with_the_deepest_line(measure):
    assert _reported(_FOUR_DEEP) == [
        (1, "sync() — closures nested 4 deep (deepest at line 5)")
    ]


def test_three_levels_are_not_reported(measure):
    assert _reported(_THREE_DEEP) == []
    assert _depths(_THREE_DEEP)["sync"] == 3


def test_expression_bodies_nest_like_blocks(measure):
    content = (
        "function available(shelves, wanted) {\n"
        "  return shelves.filter((shelf) =>\n"
        "    shelf.boxes.some((box) =>\n"
        "      box.items.every((item) =>\n"
        "        wanted.some((want) => want.id === item.id),\n"
        "      ),\n"
        "    ),\n"
        "  )\n"
        "}\n"
    )
    assert _reported(content) == [
        (1, "available() — closures nested 4 deep (deepest at line 5)")
    ]


def test_named_inner_functions_are_levels_and_not_reported_again(measure):
    content = (
        "function build() {\n"
        "  function attach(node) {\n"
        "    node.on('ready', () => {\n"
        "      node.parts.forEach((part) => {\n"
        "        part.on('ready', () => {\n"
        "          part.pins.forEach((pin) => wire(pin))\n"
        "        })\n"
        "      })\n"
        "    })\n"
        "  }\n"
        "  return attach\n"
        "}\n"
    )
    assert _depths(content) == {"build": 5, "attach": 4}
    assert _reported(content) == [
        (1, "build() — closures nested 5 deep (deepest at line 6)")
    ]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # An IIFE runs where it is written.
        ("(async () => {\n    list.map((row) => row.id)\n  })()", 1),
        ("(function () {\n    list.map((row) => row.id)\n  })()", 1),
        # A returned function is the next stage: an effect's cleanup, a
        # factory's product, a curried argument.
        ("useEffect(() => {\n    return () => {\n      stop()\n    }\n  }, [])", 1),
        ("return (name) => {\n    list.map((row) => row[name])\n  }", 1),
        ("return function (name) {\n    list.map((row) => row[name])\n  }", 1),
        ("const pick = (a) => (b) => (c) => list.map((row) => row[a][b][c])", 2),
        # A promise executor runs where it is written.
        (
            "return new Promise((resolve) => {\n    setTimeout(() => resolve(1), 5)\n  })",
            1,
        ),
        ("return new Promise<void>((resolve) => {\n    wait(() => resolve())\n  })", 1),
        # Test blocks nest by design.
        (
            "describe('rows', () => {\n    it('loads', async () => {\n"
            "      list.map((row) => row.id)\n    })\n  })",
            1,
        ),
        (
            "it.each(rows)('loads %s', (row) => {\n      list.map((r) => r.id)\n    })",
            1,
        ),
        ("beforeEach(() => {\n    list.forEach((row) => row.reset())\n  })", 1),
        # A promise chain is flat; a callback inside a callback is not.
        ("return load().then((a) => a.rows).then((rows) => rows.length)", 1),
        (
            "return load().then((a) => {\n    return a.rows.map((row) => row.id)\n  })",
            2,
        ),
        # Object members and methods are functions like any other.
        (
            "source.subscribe({\n    next(value) {\n      seen.map((s) => s(value))\n    },\n  })",
            2,
        ),
        ("return {\n    stop: () => {\n      seen.forEach((s) => s())\n    },\n  }", 2),
        # Blocks, calls and types are not functions.
        (
            "if (a) {\n    for (const row of list) {\n      while (row.next()) {}\n    }\n  }",
            0,
        ),
        ("const text = `${list.map((row) => `${row.id}`)}`", 1),
        ("// rows.map((row) => row.cells.map((cell) => cell.id))\n  return 1", 0),
    ],
)
def test_what_counts_as_a_level(measure, body, expected):
    content = f"function outer(list) {{\n  {body}\n}}\n"
    assert _depths(content)["outer"] == expected


def test_typed_declarations_are_not_levels(measure):
    content = (
        "function outer(list) {\n"
        "  const done: (value: number) => void = (value) => {\n"
        "    list.forEach((row) => row.set(value))\n"
        "  }\n"
        "  return done\n"
        "}\n"
    )
    assert _depths(content)["outer"] == 2


def test_jsx_attributes_do_not_end_an_arrow(measure):
    content = (
        "function Rows({ rows }) {\n"
        '  return rows.map((row) => <Row key={row.id} name="r" pick={() => choose(row)} />)\n'
        "}\n"
    )
    assert _depths(content, "rows.tsx")["Rows"] == 2


def test_jsx_handlers_are_levels(measure):
    content = (
        "function Board({ shelves }) {\n"
        "  return (\n"
        "    <ul>\n"
        "      {shelves.map((shelf) => (\n"
        "        <li key={shelf.id}>\n"
        "          {shelf.boxes.map((box) => (\n"
        "            <button\n"
        "              onClick={() => {\n"
        "                box.items.forEach((item) => pick(shelf, box, item))\n"
        "              }}\n"
        "            />\n"
        "          ))}\n"
        "        </li>\n"
        "      ))}\n"
        "    </ul>\n"
        "  )\n"
        "}\n"
    )
    assert _reported(content, "board.tsx") == [
        (1, "Board() — closures nested 4 deep (deepest at line 9)")
    ]


@needs_treesitter
def test_tree_sees_what_the_text_cannot():
    content = (
        "function outer(list): Array<() => void> {\n"
        "  const first = (() => list.map((row) => row.id))()\n"
        "  return (\n"
        "    (name: string): number[] => list.map((row): number => row[name])\n"
        "  )\n"
        "}\n"
    )
    assert _depths(content) == {"outer": 1}


def test_text_fallback_limits():
    # A function with a return type is not seen ...
    assert _text_closure_nesting("run(function (): void {\n  a(() => b)\n})") == (1, 1)
    # ... and a function type reads as an arrow function.
    assert _text_closure_nesting("let stop: Array<() => void>") == (1, 0)
