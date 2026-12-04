"""Scan-scoped tree-sitter parse tree cache."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING

from desloppify_ts.base.discovery.sfc import code_bytes
from desloppify_ts.base.runtime_state import resolve_runtime_context

if TYPE_CHECKING:
    from desloppify_ts.base.runtime_state import RuntimeContext


_CACHE_CREATION_LOCK = threading.Lock()


class ParseTreeCache:
    """Cache parsed tree-sitter trees during a scan.

    Key: (filepath, grammar_name) -> thread -> (source_bytes, parsed_tree)
    Stores source_bytes so callers can use them without re-reading.

    The cache is shared by the threads of a scan. A tree-sitter tree must not
    be used on two threads at once, so a thread asking for a file that another
    thread parsed gets its own copy of that tree. A copy is cheap: it shares
    the parsed nodes and nothing is parsed again.
    """

    def __init__(self) -> None:
        self._enabled: bool = False
        self._trees: dict[tuple[str, str], dict[int, tuple[bytes, object]]] = {}
        self._lock = threading.Lock()

    def enable(self) -> None:
        with self._lock:
            self._enabled = True
            self._trees = {}

    def disable(self) -> None:
        with self._lock:
            self._enabled = False
            self._trees = {}

    def _cached(self, key: tuple[str, str]) -> tuple[bytes, object] | None:
        thread = threading.get_ident()
        with self._lock:
            by_thread = self._trees.get(key) if self._enabled else None
            if not by_thread:
                return None
            entry = by_thread.get(thread)
            if entry is None:
                source, tree = next(iter(by_thread.values()))
                entry = by_thread[thread] = (source, tree.copy())
            return entry

    def get_or_parse(
        self, filepath: str, parser, grammar: str, *, store: bool = True
    ) -> tuple[bytes, object] | None:
        """Read file and parse, returning (source_bytes, tree). Uses cache if
        enabled; ``store=False`` reuses a cached tree but doesn't keep a new one.

        ``parser`` must be the calling thread's own. The lock is not held
        while parsing, so two threads can parse at once.
        """
        key = (filepath, grammar)
        cached = self._cached(key)
        if cached is not None:
            return cached

        try:
            # A component (.vue/.svelte/.astro) parses as its script code.
            source = code_bytes(Path(filepath).read_bytes(), filepath)
        except (OSError, UnicodeDecodeError):
            return None

        tree = parser.parse(source)
        if store:
            with self._lock:
                if self._enabled:
                    by_thread = self._trees.setdefault(key, {})
                    by_thread[threading.get_ident()] = (source, tree)
        return source, tree


def current_parse_tree_cache(
    *, runtime: RuntimeContext | None = None
) -> ParseTreeCache:
    """Return the parse cache owned by the active runtime context."""
    resolved_runtime = resolve_runtime_context(runtime)
    cache = resolved_runtime.treesitter_parse_cache
    if isinstance(cache, ParseTreeCache):
        return cache
    with _CACHE_CREATION_LOCK:
        cache = resolved_runtime.treesitter_parse_cache
        if not isinstance(cache, ParseTreeCache):
            cache = resolved_runtime.treesitter_parse_cache = ParseTreeCache()
        return cache


def get_or_parse_tree(
    filepath: str,
    parser,
    grammar: str,
    *,
    store: bool = True,
    runtime: RuntimeContext | None = None,
) -> tuple[bytes, object] | None:
    """Parse a file using the runtime-owned tree cache."""
    return current_parse_tree_cache(runtime=runtime).get_or_parse(
        filepath, parser, grammar, store=store
    )


def enable_parse_cache(*, runtime: RuntimeContext | None = None) -> None:
    """Enable scan-scoped parse tree cache."""
    current_parse_tree_cache(runtime=runtime).enable()


def disable_parse_cache(*, runtime: RuntimeContext | None = None) -> None:
    """Disable parse tree cache and free memory."""
    current_parse_tree_cache(runtime=runtime).disable()


def is_parse_cache_enabled(*, runtime: RuntimeContext | None = None) -> bool:
    """Check if parse cache is currently enabled."""
    return current_parse_tree_cache(runtime=runtime)._enabled


__all__ = [
    "ParseTreeCache",
    "current_parse_tree_cache",
    "disable_parse_cache",
    "enable_parse_cache",
    "get_or_parse_tree",
    "is_parse_cache_enabled",
]
