"""Hardcoded-URL smell: a URL string literal that is not already a named constant."""

from __future__ import annotations

import re

from desloppify_ts.languages.typescript.syntax.nodes import FUNCTIONS, same
from desloppify_ts.languages.typescript.syntax.queries import descendants, string_value
from desloppify_ts.languages.typescript.syntax.tree import ParsedSource

from .detector_core import _emit, _node_line, _parsed

_URL_LITERAL = re.compile(r"""['"](https?://[^\s'"]+)['"]""")
_CONSTANT_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")

# Identifiers that are spelled as URLs but name a vocabulary, never a place to call.
_VOCABULARY = re.compile(
    r"https?://(?:"
    r"www\.w3\.org/(?:\d{4}/|ns/|XML/1998/namespace)"  # XML, SVG, XHTML, RDF namespaces
    r"|schema\.org(?:/|$)"  # JSON-LD and microdata terms
    r"|json-schema\.org/"  # JSON Schema dialects
    r"|purl\.org/|w3id\.org/"  # persistent identifiers (Dublin Core, RSS modules, security)
    r"|xmlns\.com/|ogp\.me/ns"  # FOAF, Open Graph
    r"|www\.sitemaps\.org/schemas/"
    r")"
)
# Keys whose value names a vocabulary whatever the host.
_VOCABULARY_KEY = re.compile(r"xmlns(?::[\w.-]+)?|@context|\$schema")
_VOCABULARY_KEY_BEFORE = re.compile(
    r"""(?:\bxmlns(?::[\w.-]+)?\s*=\s*\{?|['"]?(?:xmlns(?::[\w.-]+)?|@context|\$schema)['"]?\s*:)\s*\[?\s*$"""
)
# `$1` and `$<name>` make the string a regex replacement template.
_CAPTURE_REFERENCE = re.compile(r"\$(?:\d|<\w+>)")
# RFC 6761: a name under .invalid never resolves, so it only stands in for a URL.
_PLACEHOLDER_HOST = re.compile(r"https?://[^/?#]*\.invalid(?:[:/?#]|$)")

_URL_PARSERS = frozenset({"URL.parse", "URL.canParse"})
_URL_PARSER_BEFORE = re.compile(r"(?:\bnew\s+URL|\bURL\.(?:parse|canParse))\s*$")
_CLASSES = frozenset({"class", "class_declaration", "abstract_class_declaration"})
_SCOPE_OPENER = re.compile(r"=>|\b(?:function|class)\b")
_CONSTANT_START = re.compile(
    r"^[ \t]*(?:export\s+)?(?:declare\s+)?(?:const|let|var)\s+[A-Z_][A-Z0-9_]*\s*"
    r"(?::[^=;\n]*)?=(?![=>])",
    re.MULTILINE,
)
_CONTINUES_BEFORE = frozenset("=+-*/%&|^?:,.<!~")
_CONTINUES_AFTER = re.compile(r"[.?:+\-*/%&|^,=<>)\]}]|(?:as|satisfies)\b")
_MAX_LOOKBACK = 2000


def _detect_hardcoded_urls(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find URL string literals, one issue per line.

    Not reported: a URL inside the initializer of an UPPER_CASE constant (it
    already has a name), the base argument of ``new URL(input, base)``, a
    regex replacement template, a vocabulary or namespace identifier and a
    ``.invalid`` placeholder. On the syntax tree when tree-sitter is
    available; otherwise on the lexed text, where a function inside a
    constant's initializer ends the exemption for the rest of it.
    """
    if "http" not in ctx.content:
        return
    parsed = _parsed(ctx)
    found = _urls_text(ctx) if parsed is None else _urls_tree(parsed)
    for line, content in sorted(found.items()):
        _emit(smell_counts, "hardcoded_url", ctx, line, content)


def _names_no_endpoint(url: str) -> bool:
    return (
        _VOCABULARY.match(url) is not None
        or _CAPTURE_REFERENCE.search(url) is not None
        or _PLACEHOLDER_HOST.match(url) is not None
    )


# ── syntax tree ──────────────────────────────────────────────


def _urls_tree(parsed: ParsedSource) -> dict[int, str]:
    found: dict[int, str] = {}
    for node in descendants(parsed.root, ("string",)):
        if _URL_LITERAL.fullmatch(parsed.text(node)) is None:
            continue
        if (
            _names_no_endpoint(string_value(parsed, node))
            or _is_url_base(parsed, node)
            or _has_vocabulary_key(parsed, node)
            or _in_named_constant(parsed, node)
        ):
            continue
        line, content = _node_line(parsed, node)
        found.setdefault(line, content)
    return found


def _is_url_base(parsed: ParsedSource, node) -> bool:
    """``node`` is the base in ``new URL(input, base)``, ``input`` not itself a literal."""
    arguments = node.parent
    call = arguments.parent if arguments is not None else None
    if call is None or arguments.type != "arguments":
        return False
    if call.type == "new_expression":
        callee = call.child_by_field_name("constructor")
        if callee is None or parsed.text(callee) != "URL":
            return False
    elif call.type == "call_expression":
        callee = call.child_by_field_name("function")
        if callee is None or parsed.text(callee) not in _URL_PARSERS:
            return False
    else:
        return False
    values = [child for child in arguments.named_children if child.type != "comment"]
    return (
        len(values) == 2
        and same(values[1], node)
        and values[0].type not in ("string", "template_string")
    )


def _has_vocabulary_key(parsed: ParsedSource, node) -> bool:
    """``node`` is the value of ``xmlns``, ``@context`` or ``$schema``, alone or in a list."""
    holder = node.parent
    while holder is not None and holder.type in ("array", "jsx_expression"):
        holder = holder.parent
    if holder is None:
        return False
    if holder.type == "pair":
        key = holder.child_by_field_name("key")
    elif holder.type == "jsx_attribute":
        key = holder.named_children[0] if holder.named_children else None
    else:
        return False
    return (
        key is not None
        and _VOCABULARY_KEY.fullmatch(parsed.text(key).strip("'\"")) is not None
    )


def _in_named_constant(parsed: ParsedSource, node) -> bool:
    """``node`` is part of an UPPER_CASE constant's initializer, outside any function or class in it."""
    current = node.parent
    while current is not None:
        if current.type in FUNCTIONS or current.type in _CLASSES:
            return False
        if current.type == "variable_declarator":
            name = current.child_by_field_name("name")
            return (
                name is not None
                and name.type == "identifier"
                and _CONSTANT_NAME.fullmatch(parsed.text(name)) is not None
            )
        current = current.parent
    return False


# ── lexed text (no tree-sitter) ──────────────────────────────


def _urls_text(ctx) -> dict[int, str]:
    source = ctx.source
    code = ""
    constants: list[tuple[int, int]] = []
    found: dict[int, str] = {}
    for index, line in enumerate(ctx.lines):
        if "http" not in line:
            continue
        for match in _URL_LITERAL.finditer(line):
            offset = source.line_starts[index] + match.start()
            if source.starts(offset) != "string":
                continue
            if _names_no_endpoint(match.group(1)) or _VOCABULARY_KEY_BEFORE.search(
                source.uncommented_lines[index][: match.start()]
            ):
                continue
            if not code:
                code = _code_with_literal_marks(source)
                constants = _constant_initializers(code)
            if _is_url_base_text(source, code, offset) or any(
                start <= offset < end and not _SCOPE_OPENER.search(code, start, offset)
                for start, end in constants
            ):
                continue
            found.setdefault(index + 1, line.strip()[:100])
            break
    return found


def _code_with_literal_marks(source) -> str:
    """The code text, with a ``"`` where each string, template or regex literal starts."""
    chars = list(source.code)
    for start, _end, kind in source.spans:
        if kind in ("string", "template", "regex"):
            chars[start] = '"'
    return "".join(chars)


def _is_url_base_text(source, code: str, offset: int) -> bool:
    """The literal at ``offset`` is the second argument of ``new URL(``, the first not a literal."""
    depth = 0
    comma = -1
    for position in range(offset - 1, max(offset - _MAX_LOOKBACK, 0) - 1, -1):
        char = code[position]
        if char in ")]}":
            depth += 1
        elif char in "([{":
            if depth:
                depth -= 1
                continue
            if char != "(" or comma < 0 or code[comma + 1 : offset].strip():
                return False
            first = _next_token(code, position + 1)
            return (
                _URL_PARSER_BEFORE.search(code, max(position - 40, 0), position)
                is not None
                and first < comma
                and source.starts(first) not in ("string", "template")
            )
        elif depth == 0 and char == ",":
            if comma >= 0:
                return False
            comma = position
        elif depth == 0 and char == ";":
            return False
    return False


def _constant_initializers(code: str) -> list[tuple[int, int]]:
    """``(start, end)`` offsets of each UPPER_CASE constant's initializer."""
    return [
        (match.end(), _initializer_end(code, match.end()))
        for match in _CONSTANT_START.finditer(code)
    ]


def _initializer_end(code: str, start: int) -> int:
    depth = 0
    last = ""
    for position in range(start, len(code)):
        char = code[position]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                return position
            depth -= 1
        elif depth == 0 and char in ";,":
            return position
        elif depth == 0 and char == "\n":
            if (
                last
                and last not in _CONTINUES_BEFORE
                and not _CONTINUES_AFTER.match(code, _next_token(code, position))
            ):
                return position
        if not char.isspace():
            last = char
    return len(code)


def _next_token(code: str, position: int) -> int:
    while position < len(code) and code[position].isspace():
        position += 1
    return position


__all__ = ["_detect_hardcoded_urls"]
