"""`next` offers a fixer only for the findings that fixer handles.

Regression tests: fixers were registered per detector, so every smell was
"Auto-fixable" with `autofix dead-useeffect` and a "similar issues" count of
all open smells, and every unused finding was offered `autofix unused-imports`.
"""

from __future__ import annotations

import desloppify_ts.app.commands.next.render as render_mod
import desloppify_ts.app.commands.next.render_nudges as nudges_mod
from desloppify_ts.app.commands.next.output import serialize_item
from desloppify_ts.base.registry import DETECTORS
from desloppify_ts.engine._plan.auto_cluster import auto_cluster_issues
from desloppify_ts.engine._plan.schema import empty_plan
from desloppify_ts.engine._work_queue.ranking import build_issue_items
from desloppify_ts.languages.framework import default_lang, fixer_for_issue


def _finding(detector: str, file: str, name: str, summary: str, **detail) -> dict:
    return {
        "id": f"{detector}::{file}::{name}",
        "detector": detector,
        "file": file,
        "tier": 3,
        "confidence": "high",
        "summary": summary,
        "detail": detail,
        "status": "open",
        "lang": "typescript",
        "zone": "production",
    }


def _smell(file: str, smell_id: str, summary: str) -> dict:
    return _finding("smells", file, smell_id, summary, smell_id=smell_id, count=1)


def _unused(file: str, name: str, category: str) -> dict:
    return _finding(
        "unused", file, f"{name}:1", f"Unused {category}: {name}", category=category
    )


FINDINGS = [
    _smell("src/api/endpoints.ts", "hardcoded_url", "2x Hardcoded URL in source code"),
    _smell("src/api/billing.ts", "hardcoded_url", "1x Hardcoded URL in source code"),
    _smell("src/store/cart.ts", "empty_catch", "1x Empty catch block"),
    _smell("src/ui/Banner.tsx", "dead_useeffect", "1x useEffect with empty body"),
    _smell("src/ui/Drawer.tsx", "dead_useeffect", "1x useEffect with empty body"),
    _smell("src/ui/Tooltip.tsx", "dead_useeffect", "2x useEffect with empty body"),
    _smell("src/lib/retry.ts", "empty_if_chain", "1x Empty if/else chain"),
    _unused("src/lib/dates.ts", "parseISO", "imports"),
    _unused("src/lib/money.ts", "roundTo", "imports"),
    _unused("src/lib/money.ts", "scratch", "vars"),
    _unused("src/lib/slug.ts", "locale", "params"),
]


def _state() -> dict:
    issues = {finding["id"]: dict(finding) for finding in FINDINGS}
    return {"work_items": issues, "issues": issues}


def _items() -> dict[str, dict]:
    items = build_issue_items(
        _state(), scan_path=None, status_filter="open", scope=None, chronic=False
    )
    return {item["id"]: dict(item) for item in items}


def _next_output(item: dict, monkeypatch, capsys) -> str:
    monkeypatch.setattr(render_mod, "read_code_snippet", lambda *a, **k: None)
    monkeypatch.setattr(render_mod, "colorize", lambda text, _style: text)
    monkeypatch.setattr(nudges_mod, "colorize", lambda text, _style: text)
    render_mod.render_terminal_items(
        [item], {}, _state()["work_items"], group="item", explain=False
    )
    nudges_mod.render_single_item_resolution_hint([item])
    return capsys.readouterr().out


def test_hardcoded_url_smell_is_not_auto_fixable(monkeypatch, capsys) -> None:
    item = _items()["smells::src/api/endpoints.ts::hardcoded_url"]

    assert item["action_type"] == "manual_fix"
    assert item["primary_command"] == (
        'desloppify-ts plan resolve "smells::src/api/endpoints.ts::hardcoded_url"'
        ' --note "<what you did>" --confirm'
    )

    out = _next_output(item, monkeypatch, capsys)
    assert "2x Hardcoded URL in source code" in out
    assert "Auto-fixable" not in out
    assert "autofix" not in out
    assert "Fix with:" not in out
    assert "Resolve with:" in out
    assert (
        'desloppify-ts plan resolve "smells::src/api/endpoints.ts::hardcoded_url"'
        in out
    )
    assert "desloppify-ts plan skip --permanent" in out


def test_dead_useeffect_smell_offers_its_fixer_and_counts_only_its_kind(
    monkeypatch, capsys
) -> None:
    item = _items()["smells::src/ui/Banner.tsx::dead_useeffect"]

    assert item["action_type"] == "auto_fix"
    assert item["primary_command"] == "desloppify-ts autofix dead-useeffect --dry-run"

    out = _next_output(item, monkeypatch, capsys)
    assert "Type: Auto-fixable" in out
    # Seven open smells, three of them dead_useeffect.
    assert (
        "Auto-fixable: 3 similar issues. "
        "Run `desloppify-ts autofix dead-useeffect --dry-run` to fix all at once."
    ) in out
    assert "Fix with:\n    desloppify-ts autofix dead-useeffect --dry-run" in out
    assert "Or resolve individually:" in out


def test_empty_if_chain_smell_offers_its_fixer(monkeypatch, capsys) -> None:
    item = _items()["smells::src/lib/retry.ts::empty_if_chain"]

    assert item["action_type"] == "auto_fix"
    assert item["primary_command"] == "desloppify-ts autofix empty-if-chain --dry-run"

    out = _next_output(item, monkeypatch, capsys)
    assert "Type: Auto-fixable" in out
    assert "Fix with:\n    desloppify-ts autofix empty-if-chain --dry-run" in out
    assert "dead-useeffect" not in out
    # The only finding of its kind: no "similar issues" line.
    assert "similar issues" not in out


def test_unused_findings_get_the_fixer_for_their_category(monkeypatch, capsys) -> None:
    items = _items()
    commands = {
        item["detail"]["category"]: item["primary_command"]
        for item in items.values()
        if item["detector"] == "unused"
    }
    assert commands == {
        "imports": "desloppify-ts autofix unused-imports --dry-run",
        "vars": "desloppify-ts autofix unused-vars --dry-run",
        "params": "desloppify-ts autofix unused-params --dry-run",
    }

    out = _next_output(
        items["unused::src/lib/dates.ts::parseISO:1"], monkeypatch, capsys
    )
    assert "Auto-fixable: 2 similar issues" in out
    out = _next_output(
        items["unused::src/lib/money.ts::scratch:1"], monkeypatch, capsys
    )
    assert "similar issues" not in out
    assert "Fix with:\n    desloppify-ts autofix unused-vars --dry-run" in out


def test_json_output_carries_the_per_finding_answer() -> None:
    items = _items()
    manual = serialize_item(items["smells::src/store/cart.ts::empty_catch"])
    fixable = serialize_item(items["smells::src/ui/Drawer.tsx::dead_useeffect"])

    assert "autofix" not in manual["primary_command"]
    assert (
        fixable["primary_command"] == "desloppify-ts autofix dead-useeffect --dry-run"
    )


def test_auto_clusters_hold_only_what_their_fixer_handles() -> None:
    state = _state()
    plan = empty_plan()
    auto_cluster_issues(plan, state)

    clusters = plan["clusters"]
    assert clusters["auto/unused-imports"]["action"] == (
        "desloppify-ts autofix unused-imports --dry-run"
    )
    assert sorted(clusters["auto/unused-imports"]["issue_ids"]) == [
        "unused::src/lib/dates.ts::parseISO:1",
        "unused::src/lib/money.ts::roundTo:1",
    ]
    # One var and one param: below the cluster size, and never lumped in.
    assert "auto/unused" not in clusters
    assert not any(
        "unused-vars" in name or "unused-params" in name for name in clusters
    )


def test_a_fixer_handles_what_it_selects() -> None:
    """Each fixer's selector comes from its registration, for a real detector."""
    fixers = default_lang().fixers
    assert {name: fixer.detail_match for name, fixer in fixers.items()} == {
        "unused-imports": {"category": "imports"},
        "unused-vars": {"category": "vars"},
        "unused-params": {"category": "params"},
        "debug-logs": {},
        "dead-useeffect": {"smell_id": "dead_useeffect"},
        "empty-if-chain": {"smell_id": "empty_if_chain"},
    }
    # "auto_fix" in the catalog means exactly: a fixer is registered for it.
    assert {fixer.detector for fixer in fixers.values()} == {
        name for name, meta in DETECTORS.items() if meta.action_type == "auto_fix"
    }

    logs = _finding("logs", "src/lib/trace.ts", "DEBUG", "2 tagged logs", count=2)
    assert fixer_for_issue(logs) == "debug-logs"
    assert fixer_for_issue(_unused("src/a.ts", "thing", "exports")) is None
    assert fixer_for_issue({"detector": "smells", "detail": "legacy text"}) is None
