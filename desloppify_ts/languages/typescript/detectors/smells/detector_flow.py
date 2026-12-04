"""Control-flow and function-shape TypeScript smell detectors."""

from __future__ import annotations

import os
import re
from typing import NamedTuple

from desloppify_ts.languages.typescript.syntax.nodes import FUNCTIONS, node_key
from desloppify_ts.languages.typescript.syntax.queries import definitions, descendants
from desloppify_ts.languages.typescript.syntax.tree import (
    ParsedSource,
    parse_text,
    parsed_file,
)

from .detector_core import (
    _ELSE_CONT,
    _ERROR_HANDLER_BASENAMES,
    _HANDLED_RE,
    _HIGH_CYCLOMATIC_THRESHOLD,
    _IF_START,
    _MONSTER_FUNCTION_LOC,
    _MULTI_ELSE_IF_OPEN,
    _MULTI_ELSE_OPEN,
    _MULTI_IF_OPEN,
    _NESTED_CLOSURE_THRESHOLD,
    _PRECEDING_SKIP_PATTERNS,
    _SINGLE_EMPTY_ELSE,
    _SINGLE_EMPTY_ELSE_IF,
    _SINGLE_EMPTY_IF,
    _compute_ts_cyclomatic_complexity,
    _emit,
    _extract_function_body,
    _find_function_start,
    _find_opening_brace_line,
    _node_line,
    _parsed,
    _text_closure_nesting,
    _tree_closure_nesting,
    _tree_cyclomatic_complexity,
)
from .helpers import (
    _code_text,
    _extract_block_body,
    _strip_ts_comments,
    _track_brace_body,
)


class _Function(NamedTuple):
    """A named function for the function-shape smells.

    ``line`` and ``end_line`` are 0-based; ``body`` is the text inside the
    body braces, or a concise arrow's expression (``block`` False).
    ``complexity`` is the cyclomatic count from the syntax tree, None without one.
    ``closure_depth`` is how deep the closures in it nest and ``deepest_line``
    the 1-based line of the deepest one, both None without a syntax tree.
    """

    name: str
    line: int
    end_line: int | None
    body: str | None
    block: bool = True
    is_async: bool = False
    is_generator: bool = False
    awaits: bool = False
    stub_exempt: bool = False
    object_member: bool = False
    returns_promise: bool = False
    fills_contract: bool = False
    complexity: int | None = None
    closure_depth: int | None = None
    deepest_line: int | None = None


_LAST: list = [
    None,
    [],
    False,
]  # (ctx, functions, from_tree): detectors run one file at a time


def _functions(ctx) -> list[_Function]:
    """The file's named functions from the syntax tree, else from line regexes."""
    if _LAST[0] is not ctx:
        parsed = parsed_file(ctx.filepath) or parse_text(ctx.content, ctx.filepath)
        if parsed is None:
            _LAST[:] = [ctx, _functions_regex(ctx), False]
        else:
            _LAST[:] = [ctx, _functions_tree(parsed), True]
    return _LAST[1]


def _functions_tree(parsed: ParsedSource) -> list[_Function]:
    found = []
    found_definitions = definitions(parsed)
    # Each named function is measured on its own, so its branches do not also
    # count toward the function around it. An anonymous callback is never
    # reported, so its branches count toward the function it is written in.
    separate = frozenset(node_key(d.function.node) for d in found_definitions)
    for definition in found_definitions:
        info = definition.function
        body = info.body_node
        if body is None:
            continue
        block = not info.expression_body
        start, end = (
            (body.start_byte + 1, body.end_byte - 1)
            if block
            else (body.start_byte, body.end_byte)
        )
        quiet_async = info.is_async and not info.is_generator and not _awaits(body)
        closure_depth, deepest = _tree_closure_nesting(body)
        found.append(
            _Function(
                name=definition.name,
                line=definition.line - 1,
                end_line=info.span.end_line - 1,
                body=parsed.source[start:end].decode("utf-8", "replace"),
                block=block,
                is_async=info.is_async,
                is_generator=info.is_generator,
                awaits=info.is_async and not quiet_async,
                # Parameter properties need a constructor; decorated members
                # are framework hooks.
                stub_exempt=(info.kind == "method" and info.name == "constructor")
                or _decorated(info.node),
                object_member=definition.object_member,
                returns_promise=quiet_async and _returns_promise(body, block),
                fills_contract=quiet_async and _fills_contract(info.node),
                complexity=_tree_cyclomatic_complexity(body, separate),
                closure_depth=closure_depth,
                deepest_line=None if deepest is None else parsed.line(deepest),
            )
        )
    return found


def _awaits(body) -> bool:
    """Whether a function body awaits, outside the functions nested in it."""
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type == "await_expression" or (
            node.type == "for_in_statement"
            and any(c.type == "await" for c in node.children)
        ):
            return True
        stack.extend(c for c in node.named_children if c.type not in FUNCTIONS)
    return False


_PROMISE_WRAPPERS = frozenset(
    {
        "parenthesized_expression",
        "as_expression",
        "satisfies_expression",
        "non_null_expression",
    }
)


def _promise_like(node) -> bool:
    """A call (``.then`` chains, ``Promise.all``, a passthrough), ``new Promise``
    or a ternary of them."""
    while node.type in _PROMISE_WRAPPERS and node.named_children:
        node = node.named_children[0]
    if node.type == "call_expression":
        return True
    if node.type == "new_expression":
        constructor = node.child_by_field_name("constructor")
        return constructor is not None and constructor.text == b"Promise"
    if node.type == "ternary_expression":
        branches = [
            node.child_by_field_name("consequence"),
            node.child_by_field_name("alternative"),
        ]
        return all(b is not None and _promise_like(b) for b in branches)
    return False


def _returns_promise(body, block: bool) -> bool:
    """Whether the function returns a promise on every path that returns a value.

    ``async`` on such a function only turns a synchronous throw into a
    rejection; there is nothing to await. A bare ``return;`` is allowed
    beside them, a plain value is not.
    """
    if not block:
        return _promise_like(body)
    values = []
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type == "return_statement":
            value = next((c for c in node.named_children if c.type != "comment"), None)
            if value is not None:
                values.append(value)
            continue
        stack.extend(c for c in node.named_children if c.type not in FUNCTIONS)
    return bool(values) and all(_promise_like(v) for v in values)


def _fills_contract(node) -> bool:
    """A class method marked ``override`` or in a class that ``implements`` an
    interface: the signature, async included, comes from the contract."""
    if node.parent is not None and node.parent.type == "public_field_definition":
        node = node.parent
    if any(c.type == "override_modifier" for c in node.children):
        return True
    body = node.parent
    if body is None or body.type != "class_body" or body.parent is None:
        return False
    return any(
        clause.type == "implements_clause"
        for heritage in body.parent.children
        if heritage.type == "class_heritage"
        for clause in heritage.children
    )


def _decorated(node) -> bool:
    """Whether a class member has decorators (a method's sit before it in the class body)."""
    if node.parent is not None and node.parent.type == "public_field_definition":
        node = node.parent
    previous = node.prev_named_sibling
    while previous is not None and previous.type == "comment":
        previous = previous.prev_named_sibling
    return (previous is not None and previous.type == "decorator") or any(
        child.type == "decorator" for child in node.children
    )


def _functions_regex(ctx) -> list[_Function]:
    found = []
    for index, line in enumerate(ctx.lines):
        name = _find_function_start(line, ctx.lines[index + 1 : index + 3])
        if not name:
            continue
        brace_line = _find_opening_brace_line(ctx.lines, index, window=5)
        end_line = (
            None
            if brace_line is None
            else _track_brace_body(ctx.lines, brace_line, max_scan=2000)
        )
        found.append(
            _Function(
                name=name,
                line=index,
                end_line=end_line,
                body=_extract_function_body(ctx.lines, index),
                stub_exempt=index > 0 and ctx.lines[index - 1].strip().startswith("@"),
            )
        )
    return found


def _extract_async_declaration_body(lines: list[str], index: int) -> str | None:
    """Extract an async declaration body without mistaking typed parameter braces for it."""
    fragment = "\n".join(lines[index : index + 2000])
    code = _code_text(fragment)
    opening_paren = code.find("(")
    if opening_paren == -1:
        return None

    paren_depth = 0
    closing_paren = None
    for cursor in range(opening_paren, len(code)):
        char = code[cursor]
        if char == "(":
            paren_depth += 1
        elif char == ")":
            paren_depth -= 1
            if paren_depth == 0:
                closing_paren = cursor
                break
    if closing_paren is None:
        return None

    cursor = closing_paren + 1
    while cursor < len(code) and code[cursor].isspace():
        cursor += 1
    has_return_type = cursor < len(code) and code[cursor] == ":"
    if has_return_type:
        cursor += 1
        while cursor < len(code) and code[cursor].isspace():
            cursor += 1
    direct_object_return = (
        has_return_type and cursor < len(code) and code[cursor] == "{"
    )

    angle_depth = 0
    square_depth = 0
    type_brace_depth = 0
    for body_cursor in range(cursor, len(code)):
        char = code[body_cursor]
        if char == "<" and type_brace_depth == 0:
            angle_depth += 1
        elif char == ">" and angle_depth > 0 and type_brace_depth == 0:
            angle_depth -= 1
        elif char == "[" and type_brace_depth == 0:
            square_depth += 1
        elif char == "]" and square_depth > 0 and type_brace_depth == 0:
            square_depth -= 1
        elif char == "{" and angle_depth == 0 and square_depth == 0:
            if direct_object_return or type_brace_depth > 0:
                type_brace_depth += 1
                direct_object_return = False
            else:
                return _extract_block_body(
                    fragment, body_cursor, max_scan=len(fragment) - body_cursor
                )
        elif char == "}" and type_brace_depth > 0:
            type_brace_depth -= 1
    return None


def _detect_async_no_await(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find async functions that do not use await."""
    found = _functions(ctx)
    if not _LAST[2]:
        _async_no_await_regex(ctx, smell_counts)
        return
    for function in found:
        # An object member fills a slot of the shape its object is passed as,
        # and a contract method's signature comes from the contract; ``async``
        # is how they return the promise asked for. A function that returns
        # a promise has nothing to await.
        if (
            function.object_member
            or function.returns_promise
            or function.fills_contract
        ):
            continue
        if function.is_async and not function.is_generator and not function.awaits:
            _emit(
                smell_counts,
                "async_no_await",
                ctx,
                function.line + 1,
                f"async {function.name} has no await",
            )


def _async_no_await_regex(ctx, smell_counts: dict[str, list[dict]]) -> None:
    async_re = re.compile(r"(?:async\s+function\s+(\w+)|(\w+)\s*=\s*async)")
    for index, line in enumerate(ctx.lines):
        match = async_re.search(line)
        if not match:
            continue
        name = match.group(1) or match.group(2)
        body = (
            _extract_async_declaration_body(ctx.lines, index)
            if match.group(1)
            else _extract_function_body(ctx.lines, index)
        )
        if body is None:
            continue
        code = _code_text(body)
        if not re.search(r"\bawait\b", code) and not _returns_promise_text(code):
            _emit(
                smell_counts,
                "async_no_await",
                ctx,
                index + 1,
                f"async {name or '(anonymous)'} has no await",
            )


# What follows a ``return``: a call (``f(``, ``a.b?.c<T>(``), ``new Promise``,
# or nothing.
_PROMISE_RETURN_RE = re.compile(
    r"\breturn\b(?:\s*(?P<bare>[;}]|$)|\s+new\s+Promise\b"
    r"|\s+[A-Za-z_$][\w$]*(?:\s*\??\.\s*[A-Za-z_$][\w$]*)*\s*(?:<[^;()]*>)?\s*(?:\?\.)?\()",
    re.MULTILINE,
)


def _returns_promise_text(code: str) -> bool:
    """Line-based ``_returns_promise``: every ``return`` is a call or
    ``new Promise`` (or bare), and at least one is not bare."""
    returns = len(re.findall(r"\breturn\b", code))
    matches = list(_PROMISE_RETURN_RE.finditer(code))
    return (
        returns > 0
        and len(matches) == returns
        and any(m.group("bare") is None for m in matches)
    )


def _scan_single_line_chain(
    ctx, index: int, smell_counts: dict[str, list[dict]]
) -> int:
    """Consume a single-line empty if/else-if chain and return next index."""
    cursor = index + 1
    while cursor < len(ctx.lines):
        stripped = ctx.lines[cursor].strip()
        if _SINGLE_EMPTY_ELSE_IF.match(stripped):
            cursor += 1
            continue
        if _SINGLE_EMPTY_ELSE.match(stripped):
            cursor += 1
            continue
        break
    _emit(
        smell_counts, "empty_if_chain", ctx, index + 1, ctx.lines[index].strip()[:100]
    )
    return cursor


def _scan_multi_line_chain(ctx, index: int, smell_counts: dict[str, list[dict]]) -> int:
    """Consume a multi-line empty if/else chain and return next index."""
    chain_all_empty = True
    cursor = index
    while cursor < len(ctx.lines):
        current = ctx.lines[cursor].strip()
        if cursor == index:
            if not _MULTI_IF_OPEN.match(current):
                chain_all_empty = False
                break
        elif _MULTI_ELSE_IF_OPEN.match(current) or _MULTI_ELSE_OPEN.match(current):
            pass
        elif current == "}":
            tail = cursor + 1
            while tail < len(ctx.lines) and ctx.lines[tail].strip() == "":
                tail += 1
            if tail < len(ctx.lines) and _ELSE_CONT.match(ctx.lines[tail].strip()):
                cursor = tail
                continue
            cursor += 1
            break
        elif current == "":
            cursor += 1
            continue
        else:
            chain_all_empty = False
            break
        cursor += 1

    if chain_all_empty and cursor > index + 1:
        _emit(
            smell_counts,
            "empty_if_chain",
            ctx,
            index + 1,
            ctx.lines[index].strip()[:100],
        )
    return max(index + 1, cursor)


def _detect_empty_if_chains(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find if/else chains where every branch is empty (a comment counts as content)."""
    parsed = _parsed(ctx)
    if parsed is None:
        _empty_if_chains_regex(ctx, smell_counts)
        return
    for node in descendants(parsed.root, ("if_statement",)):
        if (
            node.parent is None or node.parent.type != "else_clause"
        ) and _chain_is_empty(node):
            _emit(smell_counts, "empty_if_chain", ctx, *_node_line(parsed, node))


def _chain_is_empty(head) -> bool:
    node = head
    while True:
        if not _empty_branch(node.child_by_field_name("consequence")):
            return False
        alternative = node.child_by_field_name("alternative")
        if alternative is None:
            return True
        branches = alternative.named_children
        if len(branches) != 1:
            return False
        if branches[0].type != "if_statement":
            return _empty_branch(branches[0])
        node = branches[0]


def _empty_branch(branch) -> bool:
    if branch is None:
        return False
    return branch.type == "empty_statement" or (
        branch.type == "statement_block" and branch.named_child_count == 0
    )


def _empty_if_chains_regex(ctx, smell_counts: dict[str, list[dict]]) -> None:
    index = 0
    while index < len(ctx.lines):
        stripped = ctx.lines[index].strip()
        if not _IF_START.match(stripped) or not _starts_in_code(ctx, index):
            index += 1
            continue
        if _SINGLE_EMPTY_IF.match(stripped):
            index = _scan_single_line_chain(ctx, index, smell_counts)
            continue
        if _MULTI_IF_OPEN.match(stripped):
            index = _scan_multi_line_chain(ctx, index, smell_counts)
            continue
        index += 1


def _starts_in_code(ctx, index: int) -> bool:
    """Whether line ``index``'s first non-blank character is code."""
    line = ctx.lines[index]
    return (
        ctx.source.kind_at(
            ctx.source.line_starts[index] + len(line) - len(line.lstrip())
        )
        is None
    )


def _detect_error_no_throw(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find console.error calls not followed by throw/return or handling."""
    basename = os.path.basename(ctx.filepath).lower()
    basename_no_ext = os.path.splitext(basename)[0]
    if any(tag in basename_no_ext for tag in _ERROR_HANDLER_BASENAMES):
        return

    code_lines = ctx.source.code_lines
    for index, code in enumerate(code_lines):
        if "console.error" not in code:
            continue
        preceding = "\n".join(code_lines[max(0, index - 10) : index])
        if _PRECEDING_SKIP_PATTERNS.search(preceding):
            continue
        following = "\n".join(code_lines[index + 1 : index + 4])
        if not _HANDLED_RE.search(following):
            _emit(
                smell_counts,
                "console_error_no_throw",
                ctx,
                index + 1,
                ctx.lines[index].strip()[:100],
            )


def _cyclomatic_complexity(function: _Function) -> int | None:
    """The syntax-tree count, else the regex count of the body text."""
    if function.complexity is not None:
        return function.complexity
    if function.body is None:
        return None
    return _compute_ts_cyclomatic_complexity(function.body)


def _detect_high_cyclomatic_complexity(
    ctx, smell_counts: dict[str, list[dict]]
) -> None:
    """Flag functions with cyclomatic complexity > 15."""
    for function in _functions(ctx):
        complexity = _cyclomatic_complexity(function)
        if complexity is not None and complexity > _HIGH_CYCLOMATIC_THRESHOLD:
            _emit(
                smell_counts,
                "high_cyclomatic_complexity",
                ctx,
                function.line + 1,
                f"{function.name}() — cyclomatic complexity {complexity}",
            )


def _detect_monster_functions(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find functions/components exceeding 150 LOC."""
    for function in _functions(ctx):
        if function.end_line is None:
            continue
        loc = function.end_line - function.line + 1
        if loc > _MONSTER_FUNCTION_LOC:
            _emit(
                smell_counts,
                "monster_function",
                ctx,
                function.line + 1,
                f"{function.name}() — {loc} LOC",
            )


def _closure_nesting(ctx, function: _Function) -> tuple[int, int | None]:
    """``(depth, 1-based line of the deepest closure)``: from the syntax tree,
    else from the brackets of the body text."""
    if function.closure_depth is not None:
        return function.closure_depth, function.deepest_line
    if function.body is None:
        return 0, None
    depth, body_line = _text_closure_nesting(function.body)
    if depth < _NESTED_CLOSURE_THRESHOLD:
        return depth, None
    following = "\n".join(ctx.lines[function.line :])
    body_start = following.find(function.body)
    if body_start == -1:
        return depth, None
    return depth, function.line + following.count("\n", 0, body_start) + body_line + 1


def _detect_nested_closures(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find functions whose closures nest 4 or more deep: a function inside
    a function inside a function inside a function, inside the one reported.

    A function inside a reported one is not reported again.
    """
    reported_end = -1
    for function in _functions(ctx):
        if function.end_line is not None and function.end_line <= reported_end:
            continue
        depth, deepest_line = _closure_nesting(ctx, function)
        if depth < _NESTED_CLOSURE_THRESHOLD:
            continue
        if function.end_line is not None:
            reported_end = function.end_line
        where = "" if deepest_line is None else f" (deepest at line {deepest_line})"
        _emit(
            smell_counts,
            "nested_closure",
            ctx,
            function.line + 1,
            f"{function.name}() — closures nested {depth} deep{where}",
        )


def _detect_stub_functions(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find functions with empty or return-only bodies."""
    for function in _functions(ctx):
        # An empty object member is a no-op implementation (an observer, a mock, an option).
        if (
            function.body is None
            or not function.block
            or function.stub_exempt
            or function.object_member
        ):
            continue
        body_clean = _strip_ts_comments(function.body).strip().rstrip(";")
        if body_clean in ("", "return", "return null", "return undefined"):
            label = body_clean or "empty"
            _emit(
                smell_counts,
                "stub_function",
                ctx,
                function.line + 1,
                f"{function.name}() — body is {label}",
            )


__all__ = [
    "_detect_async_no_await",
    "_detect_empty_if_chains",
    "_detect_error_no_throw",
    "_detect_high_cyclomatic_complexity",
    "_detect_monster_functions",
    "_detect_nested_closures",
    "_detect_stub_functions",
    "_scan_multi_line_chain",
    "_scan_single_line_chain",
]
