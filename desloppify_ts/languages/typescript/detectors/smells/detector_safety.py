"""Error-handling and global-state TypeScript smell detectors."""

from __future__ import annotations

import re

from desloppify_ts.languages.typescript.syntax.nodes import FUNCTIONS
from desloppify_ts.languages.typescript.syntax.queries import (
    calls,
    descendants,
    function_info,
    statements,
)
from desloppify_ts.languages.typescript.syntax.tree import ParsedSource, parsed_file

from .detector_core import (
    _CATCH_DEFAULT_FIELD_THRESHOLD,
    _MAX_CATCH_BODY,
    _MAX_SWITCH_BODY_SCAN,
    _SWITCH_CASE_MINIMUM,
    _emit,
    _node_line,
    _parsed,
)
from .helpers import (
    _content_line_info,
    _extract_block_body,
    _strip_ts_comments,
)

_CATCH_RE = re.compile(r"catch\s*\([^)]*\)\s*\{")
_DEFAULT_VALUES = frozenset({"false", "null", "undefined", "0", "''", '""'})
_CONSOLE_LOGGERS = frozenset({"console.error", "console.warn", "console.log"})
# A returned object that reports the failure: a discriminant saying it failed
# (``ok: false``, ``status: 'error'``) beside a field carrying the reason.
_SUCCESS_KEYS = frozenset({"ok", "success", "succeeded", "successful"})
_STATUS_KEYS = frozenset({"status", "state", "result", "outcome", "kind", "type"})
_FAILURE_STATUSES = frozenset({"error", "failed", "failure", "fail", "rejected", "err"})
_REASON_KEY = re.compile(r"(?i)(?:error|message|reason|cause|detail)s?$|^(?:err|msg)$")
_TEXT_FAILURE_DISCRIMINANT = re.compile(
    r"""\b(?:ok|success|succeeded|successful)\s*:\s*false\b"""
    r"""|\b(?:status|state|result|outcome|kind|type)\s*:\s*['"]"""
    r"""(?:error|failed|failure|fail|rejected|err)['"]"""
)
_TEXT_REASON_FIELD = re.compile(
    r"""(?i)\b\w*(?:error|message|reason|cause|detail)s?\s*:"""
    r"""(?!\s*(?:(?:false|null|undefined|0)\b|''|""))"""
    r"""|\b(?:\w*(?:error|message|reason)s?|err|msg)\s*[,}]"""
)
_CATCH_BINDING_RE = re.compile(r"catch\s*\(\s*([A-Za-z_$][\w$]*)")


def _catch_clauses(parsed: ParsedSource) -> list:
    return list(descendants(parsed.root, ("catch_clause",)))


def _detect_catch_return_default(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find catch blocks that return default/no-op object literals."""
    parsed = _parsed(ctx)
    if parsed is None:
        _catch_return_default_regex(ctx, smell_counts)
        return
    for clause in _catch_clauses(parsed):
        body = clause.child_by_field_name("body")
        bound = _bound_names(clause.child_by_field_name("parameter"))
        if body is not None and any(
            _default_fields(parsed, value) >= _CATCH_DEFAULT_FIELD_THRESHOLD
            and not _reports_failure(parsed, value, bound)
            for value in _returned_objects(body)
        ):
            _emit(
                smell_counts, "catch_return_default", ctx, *_node_line(parsed, clause)
            )


def _returned_objects(body):
    """The object literals a block returns, nested functions left out."""
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type == "return_statement":
            value = node.named_children[0] if node.named_children else None
            while (
                value is not None
                and value.type == "parenthesized_expression"
                and value.named_children
            ):
                value = value.named_children[0]
            if value is not None and value.type == "object":
                yield value
            continue
        stack.extend(
            child for child in node.named_children if child.type not in FUNCTIONS
        )


def _bound_names(parameter) -> frozenset[str]:
    """The names a catch clause binds: ``e`` or each name of ``{ message }``."""
    if parameter is None:
        return frozenset()
    if parameter.type == "identifier":
        return frozenset({parameter.text.decode("utf-8", "replace")})
    return frozenset(
        node.text.decode("utf-8", "replace")
        for node in descendants(
            parameter, ("identifier", "shorthand_property_identifier_pattern")
        )
    )


def _reports_failure(parsed: ParsedSource, obj, bound: frozenset[str]) -> bool:
    """Whether a returned object tells the caller it failed, rather than
    passing defaults off as a result: a field uses the caught error, or a
    failure discriminant sits beside a field with the reason."""
    if bound and any(
        parsed.text(node) in bound
        for node in descendants(obj, ("identifier", "shorthand_property_identifier"))
    ):
        return True
    discriminant = reason = False
    for member in obj.named_children:
        if member.type == "shorthand_property_identifier":
            reason = reason or _REASON_KEY.search(parsed.text(member)) is not None
            continue
        if member.type != "pair":
            continue
        key = member.child_by_field_name("key")
        value = member.child_by_field_name("value")
        if key is None or value is None:
            continue
        name = parsed.text(key).strip("'\"")
        text = parsed.text(value)
        if name in _SUCCESS_KEYS and text == "false":
            discriminant = True
        elif (
            name in _STATUS_KEYS
            and value.type == "string"
            and text[1:-1] in _FAILURE_STATUSES
        ):
            discriminant = True
        elif (
            _REASON_KEY.search(name)
            and text not in _DEFAULT_VALUES
            and value.type not in FUNCTIONS
        ):
            reason = True
    return discriminant and reason


def _default_fields(parsed: ParsedSource, obj) -> int:
    """Fields set to a no-op ``() => {}`` or to ``false``/``null``/``undefined``/``0``/``''``."""
    count = 0
    for node in descendants(obj, ("pair", "arrow_function")):
        if node.type == "arrow_function":
            params = node.child_by_field_name("parameters")
            body = node.child_by_field_name("body")
            if (
                params is not None
                and not params.named_children
                and body is not None
                and body.type == "statement_block"
                and not body.named_children
            ):
                count += 1
        else:
            value = node.child_by_field_name("value")
            if value is not None and parsed.text(value) in _DEFAULT_VALUES:
                count += 1
    return count


def _catch_return_default_regex(ctx, smell_counts: dict[str, list[dict]]) -> None:
    for match in _CATCH_RE.finditer(ctx.source.code):
        body = _extract_block_body(ctx.content, match.end() - 1, _MAX_CATCH_BODY)
        if body is None:
            continue

        return_obj = re.search(r"\breturn\s*\{", body)
        if not return_obj:
            continue

        obj_start = body.find("{", return_obj.start())
        obj_content = _extract_block_body(body, obj_start)
        if obj_content is None:
            continue

        noop_count = len(re.findall(r"\(\)\s*=>\s*\{\s*\}", obj_content))
        false_count = len(
            re.findall(r":\s*(?:false|null|undefined|0|''|\"\")\b", obj_content)
        )
        if noop_count + false_count < _CATCH_DEFAULT_FIELD_THRESHOLD:
            continue
        if _text_reports_failure(match.group(), obj_content):
            continue
        line_no, snippet = _content_line_info(ctx.content, match.start())
        _emit(smell_counts, "catch_return_default", ctx, line_no, snippet)


def _text_reports_failure(catch_head: str, obj_content: str) -> bool:
    """``_reports_failure`` on the text of the object; a key is not a use."""
    binding = _CATCH_BINDING_RE.match(catch_head)
    if binding is not None and re.search(
        rf"(?<![.\w$]){re.escape(binding.group(1))}\b(?!\s*:)", obj_content
    ):
        return True
    return bool(
        _TEXT_FAILURE_DISCRIMINANT.search(obj_content)
        and _TEXT_REASON_FIELD.search(obj_content)
    )


_EFFECT_CALLEES = frozenset({"useEffect", "React.useEffect"})
_EFFECT_START = re.compile(
    r"(?:React\.)?useEffect\s*\(\s*(?:\(\s*\)\s*=>|function\s*\(\s*\))\s*\{"
)
_DEAD_BODY = re.compile(r"\s*(?:return\s*;?\s*)?")


def _detect_dead_useeffects(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find useEffect calls whose callback body is empty, comment-only or a bare ``return;``.

    On the syntax tree when tree-sitter is available; otherwise a line regex
    that only sees calls starting a line.
    """
    if "useEffect" not in ctx.content:
        return
    parsed = parsed_file(ctx.filepath)
    found = _dead_effects_regex(ctx) if parsed is None else _dead_effects_tree(parsed)
    for row, line in found:
        _emit(smell_counts, "dead_useeffect", ctx, row + 1, line.strip()[:100])


def _dead_effects_tree(parsed: ParsedSource) -> list[tuple[int, str]]:
    """(0-based line, line text) of each dead effect."""
    found: dict[int, str] = {}
    for call in calls(parsed, _EFFECT_CALLEES):
        callback = function_info(parsed, call.arguments[0]) if call.arguments else None
        if (
            callback is None
            or callback.kind not in ("arrow", "expression")
            or callback.is_generator
            or callback.expression_body
            or callback.body is None
        ):
            continue
        body = statements(callback.body_node)
        if not body or (
            len(body) == 1
            and body[0].type == "return_statement"
            and not body[0].named_children
        ):
            found[call.line - 1] = parsed.line_text(call.node)
    return sorted(found.items())


def _dead_effects_regex(ctx) -> list[tuple[int, str]]:
    found = []
    for line_no, _match in ctx.source.line_matches(r"^\s*" + _EFFECT_START.pattern):
        line = ctx.lines[line_no]
        text = "\n".join(ctx.lines[line_no : line_no + 30])
        brace_pos = text.find("{", text.find("useEffect"))
        body = _extract_block_body(text, brace_pos)
        if body is not None and _DEAD_BODY.fullmatch(_strip_ts_comments(body)):
            found.append((line_no, line))
    return found


def _detect_swallowed_errors(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find catch blocks whose only content is console.error/warn/log."""
    parsed = _parsed(ctx)
    if parsed is None:
        _swallowed_errors_regex(ctx, smell_counts)
        return
    for clause in _catch_clauses(parsed):
        body = clause.child_by_field_name("body")
        found = statements(body) if body is not None else []
        if found and all(_is_console_log(parsed, statement) for statement in found):
            _emit(smell_counts, "swallowed_error", ctx, *_node_line(parsed, clause))


def _is_console_log(parsed: ParsedSource, statement) -> bool:
    if statement.type != "expression_statement" or not statement.named_children:
        return False
    call = statement.named_children[0]
    function = (
        call.child_by_field_name("function") if call.type == "call_expression" else None
    )
    return function is not None and parsed.text(function) in _CONSOLE_LOGGERS


def _swallowed_errors_regex(ctx, smell_counts: dict[str, list[dict]]) -> None:
    for match in _CATCH_RE.finditer(ctx.source.code):
        body = _extract_block_body(ctx.content, match.end() - 1, 500)
        if body is None:
            continue

        body_clean = _strip_ts_comments(body).strip()
        if not body_clean:
            continue

        statements = [
            stmt.strip().rstrip(";")
            for stmt in re.split(r"[;\n]", body_clean)
            if stmt.strip()
        ]
        if not statements:
            continue

        all_console = all(
            re.match(r"console\.(error|warn|log)\s*\(", stmt) for stmt in statements
        )
        if all_console:
            line_no, snippet = _content_line_info(ctx.content, match.start())
            _emit(smell_counts, "swallowed_error", ctx, line_no, snippet)


def _detect_switch_no_default(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Flag switch statements with at least two cases and no default case."""
    parsed = _parsed(ctx)
    if parsed is None:
        _switch_no_default_regex(ctx, smell_counts)
        return
    for switch in descendants(parsed.root, ("switch_statement",)):
        body = switch.child_by_field_name("body")
        if body is None:
            continue
        kinds = [child.type for child in body.named_children]
        if (
            kinds.count("switch_case") >= _SWITCH_CASE_MINIMUM
            and "switch_default" not in kinds
            and not _exhaustive_by_construction(parsed, switch, body)
        ):
            _emit(smell_counts, "switch_no_default", ctx, *_node_line(parsed, switch))


# A return type tsc can't hold a missing branch against: falling off the end is allowed.
_IMPLICIT_RETURN_TYPE_RE = re.compile(r"\b(?:void|undefined|any|unknown)\b")
_NEVER_CHECK_RE = re.compile(
    r"^(?:return\s+)?(?:assertNever|exhaustiveCheck)\s*\("
    r"|\bsatisfies\s+never\b"
    r"|^(?:const|let)\s+\w+\s*:\s*never\s*="
)


def _exhaustive_by_construction(parsed: ParsedSource, switch, body) -> bool:
    """Whether the compiler already proves ``switch`` handles every case.

    Either an exhaustiveness check (``assertNever(x)``, ``x satisfies never``)
    follows it, or it ends a function with a non-void return type and every
    case returns or throws, so a missing case is a tsc error.
    """
    block = switch.parent
    if block is None:
        return False
    siblings = statements(block)
    following = siblings[siblings.index(switch) + 1 :] if switch in siblings else []
    if following and _NEVER_CHECK_RE.search(parsed.text(following[0])):
        return True
    if following or block.type != "statement_block":
        return False
    function = block.parent
    if function is None or function.type not in FUNCTIONS:
        return False
    return_type = function.child_by_field_name("return_type")
    if return_type is None or _IMPLICIT_RETURN_TYPE_RE.search(parsed.text(return_type)):
        return False
    cases = [child for child in body.named_children if child.type == "switch_case"]
    # Empty cases fall through to the next; the last one can't.
    return (
        bool(cases)
        and _case_exits(cases[-1])
        and all(_case_exits(case) for case in cases if _case_body(case))
    )


def _case_body(case) -> list:
    return [s for s in statements(case) if s != case.child_by_field_name("value")]


def _case_exits(case) -> bool:
    body = _case_body(case)
    while body and body[-1].type == "statement_block":
        body = statements(body[-1])
    return bool(body) and body[-1].type in ("return_statement", "throw_statement")


def _switch_no_default_regex(ctx, smell_counts: dict[str, list[dict]]) -> None:
    switch_re = re.compile(r"\bswitch\s*\([^)]*\)\s*\{")
    for match in switch_re.finditer(ctx.source.code):
        body = _extract_block_body(
            ctx.source.code, match.end() - 1, _MAX_SWITCH_BODY_SCAN
        )
        if body is None:
            continue

        case_count = len(re.findall(r"\bcase\s+", body))
        if case_count < _SWITCH_CASE_MINIMUM:
            continue
        if re.search(r"\bdefault\s*:", body):
            continue

        line_no, snippet = _content_line_info(ctx.content, match.start())
        _emit(smell_counts, "switch_no_default", ctx, line_no, snippet)


_WINDOW_GLOBAL_RE = re.compile(
    r"""(?:"""
    r"""\(?\s*window\s+as\s+any\s*\)?\s*\.\s*(?:__\w+)"""
    r"""|window\s*\.\s*(?:__\w+)"""
    r"""|window\s*\[\s*['\"](?:__\w+)['\"]\s*\]"""
    r""")\s*=""",
)


def _detect_window_globals(ctx, smell_counts: dict[str, list[dict]]) -> None:
    """Find ``window.__*`` assignments used as global escape hatches."""
    for index, _match in ctx.source.line_matches(_WINDOW_GLOBAL_RE):
        _emit(
            smell_counts,
            "window_global",
            ctx,
            index + 1,
            ctx.lines[index].strip()[:100],
        )


__all__ = [
    "_detect_catch_return_default",
    "_detect_dead_useeffects",
    "_detect_swallowed_errors",
    "_detect_switch_no_default",
    "_detect_window_globals",
]
