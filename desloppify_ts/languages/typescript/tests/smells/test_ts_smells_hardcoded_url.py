"""``hardcoded_url`` reports URL literals that are neither a named constant nor an identifier.

Each case runs on the syntax tree and again with tree-sitter switched off.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import desloppify_ts.languages.typescript.syntax.tree as tree_mod
from desloppify_ts.languages.typescript.detectors.smells import detect_smells

HAS_TREESITTER = importlib.util.find_spec("tree_sitter_language_pack") is not None
needs_treesitter = pytest.mark.skipif(not HAS_TREESITTER, reason="needs tree-sitter")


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


def _url_lines(tmp_path: Path, content: str, name: str = "links.ts") -> list[int]:
    (tmp_path / name).write_text(content)
    entries, _ = detect_smells(tmp_path)
    return sorted(
        match["line"]
        for entry in entries
        if entry["id"] == "hardcoded_url"
        for match in entry["matches"]
    )


# ── a URL in a named constant is not hardcoded ───────────────


def test_constant_array_over_several_lines(tmp_path, mode):
    content = (
        "export const SOCIAL_URLS = [\n"
        "  'https://chat.example.com/acme',\n"
        "  'https://video.example.com/company/acme',\n"
        "] as const\n"
    )
    assert _url_lines(tmp_path, content) == []


def test_constant_nested_object_with_satisfies(tmp_path, mode):
    content = (
        "const DOC_LINKS = {\n"
        "  guides: {\n"
        "    start: 'https://docs.example.com/start',\n"
        "    more: ['https://docs.example.com/a', 'https://docs.example.com/b'],\n"
        "  },\n"
        "  // 'https://docs.example.com/in-comment'\n"
        "  status: 'https://status.example.com',\n"
        "} satisfies LinkTree;\n"
    )
    assert _url_lines(tmp_path, content) == []


def test_constant_wrapped_in_a_call(tmp_path, mode):
    content = (
        "export const REGIONS = Object.freeze({\n"
        "  us: 'https://us.example.com',\n"
        "  eu: 'https://eu.example.com',\n"
        "});\n"
        "const MIRRORS: readonly string[] = new Set([\n"
        "  'https://mirror.example.com',\n"
        "]);\n"
    )
    assert _url_lines(tmp_path, content) == []


def test_constant_value_on_the_next_line(tmp_path, mode):
    content = (
        "const FEED_SOURCE =\n"
        "  'https://feeds.example.com/list-one.xml';\n"
        "let FALLBACK_ORIGIN = process.env.ORIGIN\n"
        "  ?? 'https://app.example.com'\n"
    )
    assert _url_lines(tmp_path, content) == []


def test_exemption_ends_with_the_initializer(tmp_path, mode):
    content = (
        "const HOSTS = [\n"
        "  'https://one.example.com',\n"
        "]\n"
        "const mirror = 'https://two.example.com'\n"
        "export const LIMIT = 3;\n"
        "notify('https://hooks.example.com/t/1');\n"
    )
    assert _url_lines(tmp_path, content) == [4, 6]


def test_lower_case_array_over_several_lines_is_reported(tmp_path, mode):
    content = (
        "const socialUrls = [\n"
        "  'https://chat.example.com/acme',\n"
        "  'https://video.example.com/company/acme',\n"
        "]\n"
    )
    assert _url_lines(tmp_path, content) == [2, 3]


def test_function_inside_a_constant_is_reported(tmp_path, mode):
    content = (
        "export const LOADERS = {\n"
        "  user: () => fetch('https://api.example.com/v1/user'),\n"
        "};\n"
        "const SYNC = async () => {\n"
        "  await fetch('https://api.example.com/v1/sync');\n"
        "};\n"
    )
    assert _url_lines(tmp_path, content) == [2, 5]


@needs_treesitter
def test_constant_member_after_a_function_is_exempt_on_the_tree(tmp_path):
    content = (
        "export const CLIENT = {\n"
        "  retry: () => 3,\n"
        "  origin: 'https://api.example.com',\n"
        "};\n"
    )
    assert _url_lines(tmp_path, content) == []


# ── literals that name no endpoint ───────────────────────────


def test_url_parse_base_is_not_reported(tmp_path, mode):
    content = (
        "const url = new URL(request.url ?? '/', 'http://127.0.0.1')\n"
        "const next = new URL(\n"
        "  pathOf(request, [1, 2]),\n"
        "  'http://localhost',\n"
        ")\n"
        "const ok = URL.canParse(input, 'https://base.example.com')\n"
    )
    assert _url_lines(tmp_path, content) == []


def test_other_url_arguments_are_reported(tmp_path, mode):
    content = (
        "const a = new URL('https://api.example.com/v1')\n"
        "const b = new URL('https://api.example.com/v2', base)\n"
        "const c = new URL('/v3/items', 'https://api.example.com')\n"
        "const d = join(path, 'https://api.example.com/v4')\n"
        "const e = new Request(path, 'https://api.example.com/v5')\n"
        "const f = new URL(path, other, 'https://api.example.com/v6')\n"
    )
    assert _url_lines(tmp_path, content) == [1, 2, 3, 4, 5, 6]


def test_regex_replacement_template_is_not_reported(tmp_path, mode):
    content = (
        "const assets = ingest.replace(/^https:\\/\\/(us|eu)\\.i\\.example\\.com$/, 'https://$1-assets.i.example.com')\n"
        "const named = ingest.replace(pattern, 'https://$<region>.example.com')\n"
        "const price = 'https://shop.example.com/?currency=$'\n"
    )
    assert _url_lines(tmp_path, content) == [3]


def test_vocabulary_identifiers_are_not_reported(tmp_path, mode):
    content = (
        "const jsonLd = {\n"
        "  '@context': 'https://schema.org',\n"
        "  availability: inStock ? 'https://schema.org/InStock' : 'https://schema.org/OutOfStock',\n"
        "  '@id': 'https://shop.example.com/#organization',\n"
        "}\n"
        "const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')\n"
        "if (dialect === 'http://json-schema.org/draft-07/schema#') upgrade()\n"
        "const actor = { '@context': ['https://vocab.example.com/ns/social'] }\n"
        "const config = { $schema: 'https://tools.example.com/schemas/1.0/schema.json' }\n"
        "const spec = 'https://www.w3.org/TR/wai-aria-1.2/'\n"
        "const lookalike = 'https://schema.org.example.com/Thing'\n"
    )
    assert _url_lines(tmp_path, content) == [4, 10, 11]


def test_xmlns_attribute_is_not_reported(tmp_path, mode):
    content = (
        "export function Mark() {\n"
        "  return (\n"
        '    <svg xmlns="http://www.w3.org/2000/svg" xmlns:pic="https://ns.example.com/pic">\n'
        '      <a href="https://www.example.com/about">About</a>\n'
        "    </svg>\n"
        "  );\n"
        "}\n"
    )
    assert _url_lines(tmp_path, content, "Mark.tsx") == [4]


def test_invalid_tld_placeholder_is_not_reported(tmp_path, mode):
    content = (
        "const probe = new Request('https://empty.invalid', { method: 'POST' })\n"
        "const real = new Request('https://api.example.com/report.invalid')\n"
    )
    assert _url_lines(tmp_path, content) == [2]


# ── still reported ───────────────────────────────────────────


def test_inline_endpoints_are_reported_once_per_line(tmp_path, mode):
    content = (
        "const res = await fetch('https://api.example.com/v1/items')\n"
        "const client = createClient({\n"
        '  url: "https://api.example.com/graphql",\n'
        "})\n"
        "const pair = ['https://a.example.com', 'https://b.example.com']\n"
        "const text = `see https://docs.example.com`\n"
    )
    assert _url_lines(tmp_path, content) == [1, 3, 5]
