"""Tests for TypeScript import extraction and the edges it puts in the graph."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import desloppify_ts.languages.typescript.detectors.deps as deps_detector_mod
import desloppify_ts.languages.typescript.detectors.deps.imports as imports_mod
import desloppify_ts.languages.typescript.detectors.deps.resolve as deps_resolve_mod
from desloppify_ts.base.discovery.source import find_ts_and_js_files
from desloppify_ts.engine.detectors.graph import detect_cycles
from desloppify_ts.languages.typescript.detectors.deps.imports import (
    DYNAMIC,
    DYNAMIC_PREFIX,
    GLOB,
    MOCK,
    REFERENCE,
    REQUIRE,
    RESOLVE,
    SIDE_EFFECT,
    STATIC,
    URL,
    ImportExtractor,
    ImportRef,
    extract_imports_regex,
    strip_query,
)

_TREESITTER = ImportExtractor().uses_treesitter
needs_treesitter = pytest.mark.skipif(
    not _TREESITTER, reason="needs tree-sitter with the tsx grammar"
)


@pytest.fixture(autouse=True)
def _root(tmp_path, set_project_root, monkeypatch):
    deps_resolve_mod.load_tsconfig_paths_cached.cache_clear()


def _write(root: Path, name: str, content: str = "export const x = 1;\n") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def _key(root: Path, name: str) -> str:
    return str((root / name).resolve())


# ── extraction ───────────────────────────────────────────────


@needs_treesitter
def test_extractor_classifies_every_import_form(tmp_path):
    source = _write(
        tmp_path,
        "all.tsx",
        "\n".join(
            [
                '/// <reference path="./globals.d.ts" />',
                "import './side';",
                "import type { A } from './a';",
                "import { type B, type C } from './b';",
                "import D, { type E } from './d';",
                "import F = require('./f');",
                "import type G = require('./g');",
                "export type { I } from './i';",
                "export * as K from './k';",
                "export { type L } from './l';",
                "const m = await import('./m');",
                "const n = require('./n');",
                "vi.mock('./o');",
                "jest.mock(`./p`);",
                "// import { Q } from './q';",
                "const s = \"import { R } from './r'\";",
                "const t = (x: string) => import(`./t/${x}`);",
                "import.meta.glob(['./pages/*.tsx', '!./pages/_*.tsx']);",
            ]
        ),
    )
    refs = ImportExtractor().extract(str(source))
    assert refs == [
        ImportRef("./globals.d.ts", REFERENCE),
        ImportRef("./side", SIDE_EFFECT),
        ImportRef("./a", STATIC, type_only=True),
        ImportRef("./b", STATIC, type_only=True),
        ImportRef("./d", STATIC),
        ImportRef("./f", STATIC),
        ImportRef("./g", STATIC, type_only=True),
        ImportRef("./i", STATIC, type_only=True),
        ImportRef("./k", STATIC),
        ImportRef("./l", STATIC, type_only=True),
        ImportRef("./m", DYNAMIC),
        ImportRef("./n", REQUIRE),
        ImportRef("./o", MOCK),
        ImportRef("./p", MOCK),
        ImportRef("./t/", DYNAMIC_PREFIX),
        ImportRef("./pages/*.tsx", GLOB),
    ]


def test_regex_fallback_skips_comments_and_keeps_type_only():
    refs = extract_imports_regex(
        "import type { A } from './a';\n"
        "// import { B } from './b';\n"
        "/* import { C } from './c'; */\n"
        "import { D } from './d';\n"
        "const url = 'https://example.com'; import './e';\n"
    )
    by_spec = {ref.specifier: ref for ref in refs}
    assert set(by_spec) == {"./a", "./d"}
    assert by_spec["./a"].type_only
    assert not by_spec["./d"].type_only


# ── graph edges ──────────────────────────────────────────────


@needs_treesitter
def test_type_only_cycle_is_not_an_import_cycle(tmp_path):
    _write(tmp_path, "a.ts", "import type { B } from './b';\nexport const a = 1;\n")
    _write(tmp_path, "b.ts", "import { a } from './a';\nexport type B = typeof a;\n")
    graph = deps_detector_mod.build_dep_graph(tmp_path)

    assert _key(tmp_path, "b.ts") in graph[_key(tmp_path, "a.ts")]["imports"]
    assert _key(tmp_path, "b.ts") in graph[_key(tmp_path, "a.ts")]["deferred_imports"]
    cycles, _ = detect_cycles(graph)
    assert cycles == []


@needs_treesitter
def test_value_and_type_import_of_same_module_is_a_runtime_edge(tmp_path):
    _write(
        tmp_path,
        "a.ts",
        "import type { T } from './b';\nimport { b } from './b';\nexport const a = b;\n",
    )
    _write(
        tmp_path,
        "b.ts",
        "import { a } from './a';\nexport const b = 1;\nexport type T = typeof a;\n",
    )
    cycles, _ = detect_cycles(deps_detector_mod.build_dep_graph(tmp_path))
    assert [c["length"] for c in cycles] == [2]


@pytest.mark.parametrize("treesitter", [True, False], ids=["treesitter", "regex"])
def test_imports_in_comments_create_no_edges(tmp_path, monkeypatch, treesitter):
    if treesitter and not _TREESITTER:
        pytest.skip("needs tree-sitter with the tsx grammar")
    if not treesitter:
        monkeypatch.setattr(imports_mod, "_parser", lambda: None)
    _write(tmp_path, "legacy.ts")
    _write(
        tmp_path,
        "main.ts",
        "// import { x } from './legacy';\n"
        "/* import { x } from './legacy'; */\n"
        "export const sample = 1;\n",
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "legacy.ts")]["importers"] == set()


@needs_treesitter
def test_import_inside_a_string_creates_no_edge(tmp_path):
    _write(tmp_path, "legacy.ts")
    _write(
        tmp_path, "main.ts", "export const sample = \"import { x } from './legacy'\";\n"
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "legacy.ts")]["importers"] == set()


@needs_treesitter
def test_dynamic_and_mock_imports_are_deferred_edges(tmp_path):
    _write(tmp_path, "lazy.ts")
    _write(tmp_path, "mocked.ts")
    _write(
        tmp_path,
        "main.test.ts",
        "vi.mock('./mocked');\nexport const load = () => import('./lazy');\n",
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    main = graph[_key(tmp_path, "main.test.ts")]
    targets = {_key(tmp_path, "lazy.ts"), _key(tmp_path, "mocked.ts")}
    assert targets <= main["imports"]
    assert targets <= main["deferred_imports"]


@needs_treesitter
def test_import_meta_glob_links_every_match(tmp_path):
    _write(tmp_path, "src/widgets/Clock.tsx")
    _write(tmp_path, "src/widgets/nested/Deep.tsx")
    _write(tmp_path, "src/widgets/helper.ts")
    _write(
        tmp_path,
        "src/main.ts",
        "import.meta.glob('./widgets/**/*.tsx', { eager: true });\n",
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    main = graph[_key(tmp_path, "src/main.ts")]
    assert main["imports"] == {
        _key(tmp_path, "src/widgets/Clock.tsx"),
        _key(tmp_path, "src/widgets/nested/Deep.tsx"),
    }


@needs_treesitter
def test_vite_root_relative_glob(tmp_path):
    _write(tmp_path, "src/pages/Home.tsx")
    _write(tmp_path, "src/router.ts", "import.meta.glob('/src/pages/*.tsx');\n")
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "src/router.ts")]["imports"] == {
        _key(tmp_path, "src/pages/Home.tsx")
    }


@needs_treesitter
def test_template_literal_dynamic_import_links_files_under_prefix(tmp_path):
    _write(tmp_path, "src/locales/en.ts")
    _write(tmp_path, "src/locales/fr.ts")
    _write(tmp_path, "src/other.ts")
    _write(
        tmp_path,
        "src/i18n.ts",
        "export const load = (lang: string) => import(`./locales/${lang}.ts`);\n",
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "src/i18n.ts")]["imports"] == {
        _key(tmp_path, "src/locales/en.ts"),
        _key(tmp_path, "src/locales/fr.ts"),
    }


@pytest.mark.parametrize("treesitter", [True, False], ids=["treesitter", "regex"])
def test_require_resolve_is_a_deferred_reference(monkeypatch, treesitter):
    if treesitter and not _TREESITTER:
        pytest.skip("needs tree-sitter with the tsx grammar")
    text = (
        "export default { theme: require.resolve('./theme.js'), x: require('./x') };\n"
    )
    if treesitter:
        refs = ImportExtractor().extract_text(text)
    else:
        refs = extract_imports_regex(text)
    assert sorted(refs, key=lambda r: r.specifier) == [
        ImportRef("./theme.js", RESOLVE),
        ImportRef("./x", REQUIRE),
    ]


@needs_treesitter
def test_require_resolve_target_is_not_orphaned_by_the_graph(tmp_path):
    _write(tmp_path, "theme.js", "module.exports = {};\n")
    _write(
        tmp_path,
        "site.config.ts",
        "export default { theme: require.resolve('./theme.js') };\n",
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    theme = _key(tmp_path, "theme.js")
    assert graph[theme]["importers"] == {_key(tmp_path, "site.config.ts")}
    assert theme in graph[_key(tmp_path, "site.config.ts")]["deferred_imports"]


# ── resolution candidates ────────────────────────────────────


@pytest.mark.parametrize(
    ("specifier", "target"),
    [
        ("./links.mjs", "links.mts"),
        ("./config.cjs", "config.cts"),
        ("./view.jsx", "view.tsx"),
    ],
)
def test_specifier_extensions_map_to_typescript_sources(tmp_path, specifier, target):
    _write(tmp_path, target)
    _write(tmp_path, "main.ts", f"import {{ x }} from '{specifier}';\n")
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "main.ts")]["imports"] == {_key(tmp_path, target)}


def test_directory_import_uses_package_json_entry(tmp_path):
    _write(
        tmp_path, "vendor/chart/package.json", json.dumps({"types": "./src/chart.ts"})
    )
    _write(tmp_path, "vendor/chart/src/chart.ts")
    _write(tmp_path, "main.ts", "import { x } from './vendor/chart';\n")
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "main.ts")]["imports"] == {
        _key(tmp_path, "vendor/chart/src/chart.ts")
    }


def test_declaration_and_minified_files_are_not_sources(tmp_path):
    names = (
        "a.ts",
        "b.mts",
        "c.cts",
        "d.tsx",
        "e.d.ts",
        "f.d.mts",
        "g.d.cts",
        "h.js",
        "i.jsx",
        "j.mjs",
        "k.cjs",
        "l.min.js",
        "m.min.mjs",
    )
    for name in names:
        _write(tmp_path, name)
    found = {Path(f).name for f in find_ts_and_js_files(tmp_path)}
    assert found == {
        "a.ts",
        "b.mts",
        "c.cts",
        "d.tsx",
        "h.js",
        "i.jsx",
        "j.mjs",
        "k.cjs",
    }


@pytest.mark.parametrize(
    ("specifier", "target"),
    [("./helpers", "helpers.js"), ("./view", "view.jsx"), ("./lib", "lib/index.js")],
)
def test_extensionless_specifiers_reach_javascript_files(tmp_path, specifier, target):
    _write(tmp_path, target)
    _write(tmp_path, "main.ts", f"import {{ x }} from '{specifier}';\n")
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "main.ts")]["imports"] == {_key(tmp_path, target)}


def test_typescript_source_wins_over_a_javascript_file_of_the_same_name(tmp_path):
    _write(tmp_path, "util.ts")
    _write(tmp_path, "util.js")
    _write(tmp_path, "main.ts", "import { x } from './util';\n")
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "main.ts")]["imports"] == {_key(tmp_path, "util.ts")}


# ── query strings and URL references ─────────────────────────


@pytest.mark.parametrize("treesitter", [True, False], ids=["treesitter", "regex"])
def test_query_and_url_forms_are_extracted(monkeypatch, treesitter):
    if treesitter and not _TREESITTER:
        pytest.skip("needs tree-sitter with the tsx grammar")
    text = (
        "import raw from './a.js?raw';\n"
        "const b = (n) => import(`../src/b.mjs?copy=${n}`);\n"
        "const c = (n) => import(`./c.mjs#${n}`);\n"
        "const d = new URL('./d.js', import.meta.url);\n"
        "const e = new URL(`../e.wasm`, import.meta.url);\n"
        "const f = new URL('https://example.com/f.js', import.meta.url);\n"
        "const g = new URL('./g.js', other);\n"
    )
    if treesitter:
        refs = ImportExtractor().extract_text(text)
    else:
        refs = extract_imports_regex(text)
    assert set(refs) == {
        ImportRef("./a.js?raw", STATIC),
        ImportRef("../src/b.mjs", DYNAMIC),
        ImportRef("./c.mjs", DYNAMIC),
        ImportRef("./d.js", URL),
        ImportRef("../e.wasm", URL),
    }
    assert not any(ref.runtime for ref in refs if ref.kind == URL)


@pytest.mark.parametrize(
    ("specifier", "expected"),
    [
        ("./a.js?raw", "./a.js"),
        ("./a.js#frag", "./a.js"),
        ("./a.js?x=1#y", "./a.js"),
        ("#internal/a", "#internal/a"),
        ("#internal/a?raw", "#internal/a"),
        ("./a.js", "./a.js"),
    ],
)
def test_strip_query(specifier, expected):
    assert strip_query(specifier) == expected


@pytest.mark.parametrize("treesitter", [True, False], ids=["treesitter", "regex"])
def test_specifier_query_strings_still_resolve(tmp_path, monkeypatch, treesitter):
    if treesitter and not _TREESITTER:
        pytest.skip("needs tree-sitter with the tsx grammar")
    if not treesitter:
        monkeypatch.setattr(imports_mod, "_parser", lambda: None)
    _write(tmp_path, "src/raw.ts")
    _write(tmp_path, "src/fresh.mjs")
    _write(
        tmp_path,
        "src/main.ts",
        "import text from './raw.js?raw';\n"
        "export const load = (n) => import(`./fresh.mjs?copy=${n}`);\n",
    )
    graph = deps_detector_mod.build_dep_graph(tmp_path)
    assert graph[_key(tmp_path, "src/main.ts")]["imports"] == {
        _key(tmp_path, "src/raw.ts"),
        _key(tmp_path, "src/fresh.mjs"),
    }
