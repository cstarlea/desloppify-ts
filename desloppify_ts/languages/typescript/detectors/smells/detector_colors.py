"""Hardcoded-colour smell: a hex colour given to a style property."""

from __future__ import annotations

import re
from pathlib import Path

from desloppify_ts.languages.typescript.syntax.queries import descendants
from desloppify_ts.languages.typescript.syntax.tree import ParsedSource

from .detector_core import _emit, _parsed
from .helpers import _find_block_end, _regex_line_matches, _strip_ts_comments

_COLOR_PROPERTY = re.compile(
    r"""(?:color|background|border|fill|stroke)\s*[:=]\s*['"]#[0-9a-fA-F]{3,8}['"]"""
)
# What makes a file UI code, where a colour is styling: JSX, or a style
# object, class name, styled component or CSS-in-JS call.
_UI_SUFFIXES = frozenset({".tsx", ".jsx", ".vue", ".svelte", ".astro"})
_STYLE_USE = re.compile(r"(?i)style|classname|\bcss|\bsx\b")
_JSX_NODES = ("jsx_element", "jsx_self_closing_element", "jsx_fragment")

_COLOR_VALUE = re.compile(
    r"#[0-9a-fA-F]{3,8}"
    r"|(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\([^()]*\)"
    r"|transparent|currentColor",
)
_OBJECT_WRAPPERS = frozenset(
    {"as_expression", "satisfies_expression", "parenthesized_expression"}
)

# Without a syntax tree: a ``const`` whose initializer opens an object, and
# what a palette object holds once its keys, colour strings, nested object
# braces, commas and comments are taken out.
_CONST_OBJECT = re.compile(
    r"^[ \t]*(export\s+)?const\s+[\w$]+\s*(?::[^=;\n]*)?=\s*\{", re.MULTILINE
)
_KEY = r"""(?:[\w$]+|'[^'\n]*'|"[^"\n]*")\s*:\s*"""
_PALETTE_PARTS = re.compile(
    rf"""{_KEY}(?:'(?:{_COLOR_VALUE.pattern})'|"(?:{_COLOR_VALUE.pattern})"|\{{)"""
    r"""|[{},\s]|//[^\n]*|/\*.*?\*/""",
    re.DOTALL,
)
_AS_CONST_AFTER = re.compile(r"\s*as\s+const\b")


def _detect_hardcoded_colors(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find hex colours given to ``color``/``background``/``border``/``fill``/
    ``stroke``, one issue per line.

    Not reported: a file that is not UI code (no JSX, no style object or
    class name: an image-library option such as ``flatten({ background })``),
    and a palette, an exported or ``as const`` object literal whose values
    are all colour strings.
    """
    matches = list(_regex_line_matches(ctx, _COLOR_PROPERTY.pattern))
    if not matches:
        return
    parsed = _parsed(ctx)
    if not _is_ui_code(ctx, parsed):
        return
    palettes = _palette_lines_text(ctx) if parsed is None else _palette_lines(parsed)
    for index, line in matches:
        if index + 1 not in palettes:
            _emit(smell_counts, "hardcoded_color", ctx, index + 1, line.strip()[:100])


def _is_ui_code(ctx, parsed: ParsedSource | None) -> bool:
    if Path(ctx.filepath).suffix.lower() in _UI_SUFFIXES:
        return True
    if _STYLE_USE.search(_strip_ts_comments(ctx.content)):
        return True
    return parsed is not None and any(
        True for _ in descendants(parsed.root, _JSX_NODES)
    )


def _palette_lines(parsed: ParsedSource) -> set[int]:
    """1-based lines of palette object literals."""
    lines: set[int] = set()
    for node in descendants(parsed.root, ("object",)):
        outer = node
        as_const = False
        while outer.parent is not None and outer.parent.type in _OBJECT_WRAPPERS:
            outer = outer.parent
            if outer.type == "as_expression":
                as_const = as_const or parsed.text(outer).endswith("const")
        parent = outer.parent
        exported = (
            parent is not None
            and parent.type == "variable_declarator"
            and parent.parent is not None
            and parent.parent.type == "lexical_declaration"
            and parsed.text(parent.parent).startswith("const")
            and parent.parent.parent is not None
            and parent.parent.parent.type == "export_statement"
        )
        if (as_const or exported) and _all_colors(parsed, node):
            lines.update(range(parsed.line(node), parsed.end_line(node) + 1))
    return lines


def _all_colors(parsed: ParsedSource, obj) -> bool:
    """Whether every value in an object literal, nested objects included, is
    a colour string."""
    members = obj.named_children
    if not members:
        return False
    for member in members:
        if member.type == "comment":
            continue
        if member.type != "pair":
            return False
        value = member.child_by_field_name("value")
        if value is None:
            return False
        if value.type == "object":
            if not _all_colors(parsed, value):
                return False
        elif value.type != "string" or not _COLOR_VALUE.fullmatch(
            parsed.text(value)[1:-1].strip()
        ):
            return False
    return True


def _palette_lines_text(ctx) -> set[int]:
    """``_palette_lines`` on the text, for exported or ``as const`` objects
    declared by a ``const`` statement."""
    code = ctx.content
    lines: set[int] = set()
    for match in _CONST_OBJECT.finditer(code):
        start = match.end() - 1
        end = _find_block_end(code, start)
        if end is None:
            continue
        body = code[start + 1 : end]
        if not body.strip() or _PALETTE_PARTS.sub("", body):
            continue
        if match.group(1) or _AS_CONST_AFTER.match(code, end + 1):
            first = code.count("\n", 0, start) + 1
            lines.update(range(first, first + body.count("\n") + 1))
    return lines


__all__ = ["_detect_hardcoded_colors"]
