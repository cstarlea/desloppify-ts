"""Shared helpers and constants for TypeScript smell detectors."""

from __future__ import annotations

import re

from desloppify_ts.languages.typescript.syntax.nodes import FUNCTIONS, node_key
from desloppify_ts.languages.typescript.syntax.scanner import scan_code
from desloppify_ts.languages.typescript.syntax.tree import (
    ParsedSource,
    parse_text,
    parsed_file,
)

from .helpers import (
    _code_text,
    _find_block_end,
    _strip_ts_comments,
)

_MONSTER_FUNCTION_LOC = 150
_HIGH_CYCLOMATIC_THRESHOLD = 15
_NESTED_CLOSURE_THRESHOLD = 3
_CATCH_DEFAULT_FIELD_THRESHOLD = 2
_SWITCH_CASE_MINIMUM = 2

_MAX_CATCH_BODY = 1000
_MAX_SWITCH_BODY_SCAN = 5000

# Files whose job is logging or reporting errors.
_ERROR_HANDLER_BASENAMES = (
    "logger",
    "logging",
    "errorhandler",
    "errorreport",
    "errorpresent",
)
_PRECEDING_SKIP_PATTERNS = re.compile(
    r"componentDidCatch|import\.meta\.env\.DEV|process\.env\.NODE_ENV"
)
# What counts as handling the error after console.error: leaving (throw,
# return, rethrow, ``process.exitCode =``, ``process.exit(``), telling the
# user (toast, toast.error), recording it in state (setError) or passing it
# to a handler or reporter by the usual names (handleError, presentError,
# reportError, Sentry's captureException).
_HANDLED_RE = re.compile(
    r"\b(?:throw|return)\b|\btoast\s*[.(]|rethrow"
    r"|\bprocess\.exit(?:Code\s*=(?!=)|\s*\()"
    r"|\b\w*(?:[Hh]andle|[Pp]resent|[Rr]eport|[Nn]otify|[Ss]how|[Ss]et|[Ll]og)\w*Error\s*\("
    r"|\bcapture(?:Exception|Error)\s*\("
)

_FUNC_RE = re.compile(r"\bfunction\b\s*\*?\s*[\w(]")
_ARROW_RE = re.compile(r"=>\s*\{")

# Regex fallback for the cyclomatic count, used without a syntax tree. A
# keyword after ``.`` is a property (``promise.catch(``, ``Symbol.for(``).
_TS_BRANCH_PATTERNS = (
    re.compile(r"(?<![.$\w])if\s*\("),
    re.compile(r"(?<![.$\w])case\s+"),
    re.compile(r"(?<![.$\w])catch\s*[({]"),
    re.compile(r"(?<![.$\w])for(?:\s+await)?\s*\("),
    re.compile(r"(?<![.$\w])while\s*\("),
)

# ``&&``, ``||`` and ``??`` (and their assignment forms) once each, and a
# ternary's ``?``. Not ``?.``, and not the ``?`` of an optional parameter,
# property or tuple element, which ``:``, ``,``, ``)`` or ``]`` follows.
_OPERATOR_BRANCH_RE = re.compile(r"&&|\|\||\?\?|\?(?!\.(?!\d)|\s*[:,)\]])")

_SHORT_CIRCUIT_OPERATORS = frozenset({"&&", "||", "??", "&&=", "||=", "??="})
_SHORT_CIRCUIT_NODES = frozenset(
    {"binary_expression", "augmented_assignment_expression"}
)
# ``else if`` is an if_statement inside an else_clause, ``for…of`` a
# for_in_statement, and ``default:`` a switch_default, which is not a branch.
_BRANCH_NODES = frozenset(
    {
        "if_statement",
        "ternary_expression",
        "switch_case",
        "catch_clause",
        "for_statement",
        "for_in_statement",
        "while_statement",
        "do_statement",
    }
)

_IF_START = re.compile(r"(?:else\s+)?if\s*\(")
_SINGLE_EMPTY_IF = re.compile(r"(?:else\s+)?if\s*\([^)]*\)\s*\{\s*\}\s*$")
_SINGLE_EMPTY_ELSE_IF = re.compile(r"else\s+if\s*\([^)]*\)\s*\{\s*\}\s*$")
_SINGLE_EMPTY_ELSE = re.compile(r"(?:\}\s*)?else\s*\{\s*\}\s*$")
_MULTI_IF_OPEN = re.compile(r"(?:else\s+)?if\s*\([^)]*\)\s*\{\s*$")
_MULTI_ELSE_IF_OPEN = re.compile(r"\}\s*else\s+if\s*\([^)]*\)\s*\{\s*$")
_MULTI_ELSE_OPEN = re.compile(r"\}\s*else\s*\{\s*$")
_ELSE_CONT = re.compile(r"else\s")


def _emit(
    smell_counts: dict[str, list[dict]],
    key: str,
    ctx,
    line: int,
    content: str,
) -> None:
    """Append a smell issue."""
    smell_counts[key].append({"file": ctx.filepath, "line": line, "content": content})


def _parsed(ctx) -> ParsedSource | None:
    """The file's syntax tree, or None without tree-sitter."""
    return parsed_file(ctx.filepath) or parse_text(ctx.content, ctx.filepath)


def _node_line(parsed: ParsedSource, node) -> tuple[int, str]:
    """``(1-based line, stripped line text[:100])`` where ``node`` starts."""
    return parsed.line(node), parsed.line_text(node).strip()[:100]


def _find_function_start(line: str, next_lines: list[str]) -> str | None:
    """Return function name for declarations/assignments, else None."""
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.startswith(("interface ", "type ", "enum ", "class ")):
        return None

    declaration_match = re.match(
        r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(",
        stripped,
    )
    if declaration_match:
        return declaration_match.group(1)

    assignment_match = re.match(
        r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\b",
        stripped,
    )
    if not assignment_match:
        return None

    combined = "\n".join(
        [stripped] + [next_line.strip() for next_line in next_lines[:2]]
    )
    eq_pos = combined.find("=", assignment_match.end())
    if eq_pos == -1:
        return None
    after_eq = combined[eq_pos + 1 :].lstrip()
    if re.match(r"(?:async\s+)?\([^)]*\)\s*=>", after_eq):
        return assignment_match.group(1)
    if re.match(r"function\b", after_eq):
        return assignment_match.group(1)
    return None


def _previous_code_char(content: str, pos: int) -> str:
    cursor = pos - 1
    while cursor >= 0:
        if not content[cursor].isspace():
            return content[cursor]
        cursor -= 1
    return ""


def _next_code_char(content: str, pos: int) -> str:
    cursor = pos + 1
    while cursor < len(content):
        if not content[cursor].isspace():
            return content[cursor]
        cursor += 1
    return ""


def _find_opening_brace_line(
    lines: list[str], start: int, *, window: int = 5
) -> int | None:
    for idx in range(start, min(start + window, len(lines))):
        if "{" in lines[idx]:
            return idx
    return None


def _find_function_body_brace(content: str) -> int | None:
    """Find the function body ``{``, ignoring braces in params/defaults/types."""
    paren_depth = 0
    saw_signature_close = False
    for index, ch, in_string in scan_code(content):
        if in_string:
            continue
        if ch == "(":
            paren_depth += 1
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            if paren_depth == 0:
                saw_signature_close = True
            continue
        if ch != "{" or paren_depth != 0 or not saw_signature_close:
            continue
        # ``function f(): { value: string } {`` has a return-type literal
        # before the real body. Keep scanning until the body brace.
        if _previous_code_char(content, index) == ":":
            continue
        # ``function f(): Promise<{ value: string }> {`` nests a type literal
        # inside the return type. Its closing brace is followed by type syntax,
        # not by the next top-level declaration/expression.
        end = _find_block_end(content, index)
        if end is None:
            continue
        if _next_code_char(content, end) in {"{", ">", "|", "&", ","}:
            continue
        return index
    return None


def _extract_function_body(
    lines: list[str],
    start_line: int,
    *,
    max_scan: int = 2000,
) -> str | None:
    """Extract the inner body text of a function starting at start_line."""
    content = "\n".join(lines[start_line : min(start_line + max_scan, len(lines))])
    body_start = _find_function_body_brace(content)
    if body_start is None:
        return None
    body_end = _find_block_end(content, body_start, max_scan=max_scan)
    if body_end is None or body_start >= body_end:
        return None
    return content[body_start + 1 : body_end]


def _count_pattern_in_body(body: str, pattern: re.Pattern[str]) -> int:
    """Count regex matches in body that are not inside string literals."""
    return len(pattern.findall(_code_text(body)))


def _compute_ts_cyclomatic_complexity(body: str) -> int:
    """Cyclomatic complexity of a function body string, without a syntax tree.

    Functions nested in the body are counted with it, and a conditional
    type's ``?`` reads as a ternary: the text does not tell them apart.
    """
    stripped = _strip_ts_comments(body)
    complexity = 1
    for pattern in _TS_BRANCH_PATTERNS:
        complexity += len(pattern.findall(stripped))
    complexity += len(_OPERATOR_BRANCH_RE.findall(stripped))
    return complexity


def _tree_cyclomatic_complexity(body, separate: frozenset = frozenset()) -> int:
    """Cyclomatic complexity of a function from its body node.

    One for the function, plus one per ``if``, ternary, loop, ``case``,
    ``catch`` and short-circuit operator. Optional chaining and type syntax
    add nothing. ``separate`` holds the ``node_key`` of nested functions that
    are measured on their own; their branches are left to them.
    """
    complexity = 1
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type in _BRANCH_NODES:
            complexity += 1
        elif node.type in _SHORT_CIRCUIT_NODES:
            operator = node.child_by_field_name("operator")
            if operator is not None and operator.type in _SHORT_CIRCUIT_OPERATORS:
                complexity += 1
        stack.extend(
            child
            for child in node.named_children
            if not (child.type in FUNCTIONS and node_key(child) in separate)
        )
    return complexity


__all__ = [
    "_ARROW_RE",
    "_CATCH_DEFAULT_FIELD_THRESHOLD",
    "_ELSE_CONT",
    "_ERROR_HANDLER_BASENAMES",
    "_FUNC_RE",
    "_HANDLED_RE",
    "_HIGH_CYCLOMATIC_THRESHOLD",
    "_IF_START",
    "_MAX_CATCH_BODY",
    "_MAX_SWITCH_BODY_SCAN",
    "_MONSTER_FUNCTION_LOC",
    "_MULTI_ELSE_IF_OPEN",
    "_MULTI_ELSE_OPEN",
    "_MULTI_IF_OPEN",
    "_NESTED_CLOSURE_THRESHOLD",
    "_PRECEDING_SKIP_PATTERNS",
    "_SINGLE_EMPTY_ELSE",
    "_SINGLE_EMPTY_ELSE_IF",
    "_SINGLE_EMPTY_IF",
    "_SWITCH_CASE_MINIMUM",
    "_count_pattern_in_body",
    "_compute_ts_cyclomatic_complexity",
    "_emit",
    "_extract_function_body",
    "_find_function_start",
    "_find_opening_brace_line",
    "_node_line",
    "_parsed",
    "_tree_cyclomatic_complexity",
]
