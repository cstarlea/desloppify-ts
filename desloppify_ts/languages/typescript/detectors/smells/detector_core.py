"""Shared helpers and constants for TypeScript smell detectors."""

from __future__ import annotations

import re

from desloppify_ts.languages.typescript.syntax.nodes import FUNCTIONS, node_key, same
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
_NESTED_CLOSURE_THRESHOLD = 4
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

# Functions that are not one more level of nesting to keep in mind: they run
# where they are written (an IIFE, a ``new Promise`` executor), are the next
# stage of the function around them (returned, or a concise arrow's body:
# currying, a factory's product, an effect's cleanup), or are test structure
# (``describe`` / ``it`` blocks and their hooks).
_CLOSURE_WRAPPERS = frozenset(
    {
        "parenthesized_expression",
        "as_expression",
        "satisfies_expression",
        "non_null_expression",
    }
)
_TEST_BLOCKS = frozenset(
    {"describe", "it", "test", "beforeEach", "afterEach", "beforeAll", "afterAll"}
)

# Regex fallback for the closure depth, used without a syntax tree.
_FUNCTION_KEYWORD_RE = re.compile(r"(?<![.$\w])function\b")
_BLOCK_KEYWORDS = frozenset({"if", "for", "while", "switch", "catch", "with", "await"})
_WORD_BEFORE_RE = re.compile(r"[\w$]+\s*$")
_ASYNC_BEFORE_RE = re.compile(r"(?<![.$\w])async\s*$")
_STAGE_BEFORE_RE = re.compile(r"(?:(?<![.$\w])return|=>)\s*$")
_EXECUTOR_BEFORE_RE = re.compile(r"(?<![.$\w])new\s+Promise\s*(?:<[^()]*>)?\s*\(\s*$")
_TEST_BLOCK_BEFORE_RE = re.compile(
    r"(?<![.$\w])(?:{})(?:\s*\.\s*\w+)*(?:\s*\([^()]*\))?\s*\(\s*,?\s*$".format(
        "|".join(sorted(_TEST_BLOCKS))
    )
)
_CALLED_AFTER_RE = re.compile(r"\s*\)\s*\(")
_OPENERS = {"(": ")", "[": "]", "{": "}"}
_CLOSERS = frozenset(_OPENERS.values())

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


def _adds_closure_level(node) -> bool:
    """Whether a function written inside another is one more level of nesting."""
    if node.type == "class_static_block":
        return False
    inner, parent = node, node.parent
    while parent is not None and parent.type in _CLOSURE_WRAPPERS:
        inner, parent = parent, parent.parent
    if parent is None:
        return True
    if parent.type == "return_statement":
        return False
    if parent.type == "arrow_function":
        return not same(parent.child_by_field_name("body"), inner)
    if parent.type == "call_expression":
        return not same(parent.child_by_field_name("function"), inner)
    if parent.type != "arguments" or parent.parent is None:
        return True
    call = parent.parent
    if call.type == "new_expression":
        constructor = call.child_by_field_name("constructor")
        return constructor is None or constructor.text != b"Promise"
    return _callee_root(call.child_by_field_name("function")) not in _TEST_BLOCKS


def _callee_root(callee) -> str | None:
    """``it`` for ``it(``, ``it.only(`` and ``it.each(rows)(``."""
    while callee is not None:
        if callee.type == "identifier":
            return callee.text.decode("utf-8", "replace")
        field = {"member_expression": "object", "call_expression": "function"}.get(
            callee.type
        )
        if field is None:
            return None
        callee = callee.child_by_field_name(field)
    return None


def _tree_closure_nesting(body) -> tuple[int, object | None]:
    """``(depth, deepest function node)`` of the closures in a function body.

    The depth is the longest chain of functions written one inside the
    other, whether their bodies are blocks or expressions; functions side by
    side do not add up. The node is the first function at that depth.
    """
    depth, deepest = 0, None
    stack = [(body, 0)]
    while stack:
        node, level = stack.pop()
        if node.type in FUNCTIONS and _adds_closure_level(node):
            level += 1
            if level > depth:
                depth, deepest = level, node
        stack.extend((child, level) for child in reversed(node.named_children))
    return depth, deepest


def _matching_brackets(code: str) -> dict[int, int]:
    """Each bracket's partner, both ways, by offset."""
    pairs: dict[int, int] = {}
    stack: list[int] = []
    for index, char in enumerate(code):
        if char in _OPENERS:
            stack.append(index)
        elif char in _CLOSERS and stack and _OPENERS[code[stack[-1]]] == char:
            start = stack.pop()
            pairs[start] = index
            pairs[index] = start
    return pairs


def _function_start(code: str, index: int) -> int:
    """``index``, or where the ``async`` before it starts."""
    match = _ASYNC_BEFORE_RE.search(code, 0, index)
    return match.start() if match else index


def _arrow_start(code: str, arrow: int, pairs: dict[int, int]) -> int:
    """Where the arrow function whose ``=>`` is at ``arrow`` starts."""
    end = len(code[:arrow].rstrip())
    if end and code[end - 1] == ")":
        start = pairs.get(end - 1, end - 1)
    else:
        word = _WORD_BEFORE_RE.search(code, 0, end)
        start = word.start() if word else end
    return _function_start(code, start)


def _text_adds_closure_level(
    code: str, start: int, brace: int | None, pairs: dict[int, int]
) -> bool:
    """``_adds_closure_level`` for the function starting at ``start``, from the
    text before it and, for an IIFE, after the block that ``brace`` opens."""
    before = code[:start]
    if (
        _STAGE_BEFORE_RE.search(before)
        or _EXECUTOR_BEFORE_RE.search(before)
        or _TEST_BLOCK_BEFORE_RE.search(before)
    ):
        return False
    end = pairs.get(brace) if brace is not None else None
    return not (
        end is not None
        and before.rstrip().endswith("(")
        and _CALLED_AFTER_RE.match(code, end + 1)
    )


def _is_method_brace(code: str, brace: int, pairs: dict[int, int]) -> bool:
    """Whether ``{`` follows ``name(…)``, as a method's body does (not ``if (…)``)."""
    close = len(code[:brace].rstrip()) - 1
    if close < 0 or code[close] != ")" or close not in pairs:
        return False
    word = _WORD_BEFORE_RE.search(code, 0, pairs[close])
    return word is not None and word.group().strip() not in _BLOCK_KEYWORDS


def _is_assignment(body: str, index: int) -> bool:
    """A lone ``=``: not part of ``==``, ``=>``, ``<=``, ``>=`` or ``!=``, and
    not a JSX attribute's (``key={id}``, ``name="x"``)."""
    return (
        body[index] == "="
        and body[index + 1 : index + 2] not in ("=", ">", "{", '"', "'")
        and body[index - 1 : index] not in ("=", "<", ">", "!")
    )


def _text_closure_nesting(body: str) -> tuple[int, int]:
    """``(depth, 0-based body line of the deepest closure)`` without a syntax tree.

    Brackets are tracked through the body text. A ``{`` opens a function
    when it follows ``function …(…)``, ``=>`` or a method's ``name(…)``; an
    arrow with an expression body lasts to the ``,``, ``;``, ``=`` or closing
    bracket that ends the expression. The functions ``_adds_closure_level``
    leaves out are recognised by the text before them.

    Limits: a function or method with a return type, and a method with type
    parameters, is not seen; a function type (``() => void``) reads as an
    arrow function; an IIFE with an expression body, a returned function in
    parentheses and an ``x => y = z`` body are off by one level.
    """
    code = _code_text(body)
    pairs = _matching_brackets(code)
    function_braces: dict[int, bool] = {}
    for match in _FUNCTION_KEYWORD_RE.finditer(code):
        close = pairs.get(code.find("(", match.end()))
        if close is None:
            continue
        brace = close + 1
        while brace < len(code) and code[brace].isspace():
            brace += 1
        if code[brace : brace + 1] == "{":
            function_braces[brace] = _text_adds_closure_level(
                code, _function_start(code, match.start()), brace, pairs
            )

    depth, deepest, level = 0, 0, 0
    # Open brackets and expression-bodied arrows ("=>"), with whether each
    # is a level.
    stack: list[tuple[str, bool]] = []
    index = 0
    while index < len(code):
        char = code[index]
        opened = None
        if code.startswith("=>", index):
            start = _arrow_start(code, index, pairs)
            body_start = index + 2
            while body_start < len(code) and code[body_start].isspace():
                body_start += 1
            if code[body_start : body_start + 1] == "{":
                function_braces.setdefault(
                    body_start,
                    _text_adds_closure_level(code, start, body_start, pairs),
                )
            else:
                opened = ("=>", _text_adds_closure_level(code, start, None, pairs))
            index += 1
        elif char == "{":
            counts = function_braces.get(index)
            if counts is None:
                counts = _is_method_brace(code, index, pairs)
            opened = (char, counts)
        elif char in _OPENERS:
            opened = (char, False)
        elif char in _CLOSERS or char in ",;" or _is_assignment(body, index):
            while stack and stack[-1][0] == "=>":
                level -= stack.pop()[1]
            if char in _CLOSERS and stack:
                level -= stack.pop()[1]
        if opened is not None:
            stack.append(opened)
            level += opened[1]
            if level > depth:
                depth, deepest = level, code.count("\n", 0, index)
        index += 1
    return depth, deepest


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
    "_CATCH_DEFAULT_FIELD_THRESHOLD",
    "_ELSE_CONT",
    "_ERROR_HANDLER_BASENAMES",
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
    "_compute_ts_cyclomatic_complexity",
    "_emit",
    "_extract_function_body",
    "_find_function_start",
    "_find_opening_brace_line",
    "_node_line",
    "_parsed",
    "_text_closure_nesting",
    "_tree_closure_nesting",
    "_tree_cyclomatic_complexity",
]
