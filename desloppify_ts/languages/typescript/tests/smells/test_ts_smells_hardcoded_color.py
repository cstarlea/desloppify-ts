"""``hardcoded_color`` reports hex colours in UI code, but not palettes or pixel data.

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


def _color_lines(tmp_path: Path, content: str, name: str) -> list[int]:
    (tmp_path / name).write_text(content)
    entries, _ = detect_smells(tmp_path)
    return sorted(
        match["line"]
        for entry in entries
        if entry["id"] == "hardcoded_color"
        for match in entry["matches"]
    )


# ── reported: colours styling UI ─────────────────────────────


def test_inline_style_in_component(tmp_path, mode):
    content = "export const Badge = () => <span style={{ color: '#ff0000' }} />\n"
    assert _color_lines(tmp_path, content, "badge.tsx") == [1]


def test_style_object_in_plain_module(tmp_path, mode):
    content = "export const styles = {\n  color: '#336699',\n  padding: 4,\n}\n"
    assert _color_lines(tmp_path, content, "styles.ts") == [2]


def test_svg_attribute_in_component(tmp_path, mode):
    content = 'export const Logo = () => <svg><rect fill="#123abc" /></svg>\n'
    assert _color_lines(tmp_path, content, "logo.tsx") == [1]


def test_exported_object_with_other_values(tmp_path, mode):
    content = (
        "export const CARD = { border: '#223344', radius: 8 }\n"
        "export const Card = () => <div className='card' />\n"
    )
    assert _color_lines(tmp_path, content, "card.tsx") == [1]


def test_local_colour_map_not_exported(tmp_path, mode):
    content = (
        "const TONES = { fill: '#445566' }\n"
        "export const Dot = () => <i className='dot' />\n"
    )
    assert _color_lines(tmp_path, content, "dot.tsx") == [1]


# ── not reported: palettes and non-UI modules ────────────────


def test_as_const_palette(tmp_path, mode):
    content = (
        "const WIDGET_COLORS = {\n"
        "  surface: '#141a21',\n"
        "  border: '#212a34',\n"
        "  // text on the surface\n"
        "  text: 'rgb(238, 241, 244)',\n"
        "} as const\n"
        "export const Widget = () => <div className='widget' />\n"
    )
    assert _color_lines(tmp_path, content, "widget.tsx") == []


def test_exported_nested_palette(tmp_path, mode):
    content = (
        "export const SAMPLE_THEME = {\n"
        "  light: { background: '#ffffff', stroke: '#cccccc' },\n"
        "  dark: { background: '#000000', stroke: 'transparent' },\n"
        "}\n"
        "export const Frame = () => <div className='frame' />\n"
    )
    assert _color_lines(tmp_path, content, "frame.tsx") == []


def test_image_library_option(tmp_path, mode):
    content = (
        "export async function toJpeg(image: Img) {\n"
        "  return image.flatten({ background: '#ffffff' }).jpeg().toBuffer()\n"
        "}\n"
    )
    assert _color_lines(tmp_path, content, "convert.ts") == []
