"""Scanning a sub-project the root config excludes, from the root or from inside it."""

from __future__ import annotations

import json
from pathlib import Path

import desloppify_ts.cli as cli_mod
from desloppify_ts.base.discovery.file_paths import exclusion_covers_path

_MODULE = """\
export function {name}Total(items) {{
  let total = 0;
  for (const item of items) {{
    if (item.count > 0) {{
      total += item.count * 2;
    }} else {{
      total -= 1;
    }}
  }}
  return total;
}}

export function {name}Label(label) {{
  if (!label) {{
    return "none";
  }}
  return label.trim().toUpperCase();
}}
"""

_TEST = """\
import {{ test }} from "node:test";
import assert from "node:assert";
import {{ {name}Total }} from "../../services/widgets/{name}.mjs";
test("total", () => {{ assert.equal({name}Total([{{ count: 1 }}]), 2); }});
"""


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "package.json").write_text('{"name": "demo"}\n')
    service = repo / "services" / "widgets"
    (service / "vendor").mkdir(parents=True)
    (repo / "test" / "widgets").mkdir(parents=True)
    for name in ("alpha", "beta"):
        (service / f"{name}.mjs").write_text(_MODULE.format(name=name))
        (repo / "test" / "widgets" / f"{name}.test.mjs").write_text(
            _TEST.format(name=name)
        )
    (service / "vendor" / "bundled.mjs").write_text(_MODULE.format(name="gamma"))
    (repo / ".desloppify-ts").mkdir()
    (repo / ".desloppify-ts" / "config.json").write_text(
        json.dumps({"exclude": ["services", "services/widgets/vendor"]})
    )
    return repo


def _scan(monkeypatch, cwd: Path, *argv: str) -> int:
    monkeypatch.delenv("DESLOPPIFY_TS_ROOT", raising=False)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(
        "sys.argv", ["desloppify-ts", "scan", "--no-badge", "--skip-slow", *argv]
    )
    try:
        cli_mod.main()
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


def _open_issues(state_file: Path, detector: str) -> list[str]:
    state = json.loads(state_file.read_text())
    return [
        item["file"]
        for item in state["work_items"].values()
        if item["detector"] == detector and item["status"] == "open"
    ]


def _scanned_files(state_file: Path) -> int:
    state = json.loads(state_file.read_text())
    return state["codebase_metrics"]["typescript"]["total_files"]


def test_named_path_inside_an_excluded_dir_is_scanned(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    state_file = tmp_path / "elsewhere" / "state.json"

    code = _scan(
        monkeypatch, repo, "--path", "services/widgets", "--state", str(state_file)
    )

    assert code == 0
    err = capsys.readouterr().err
    assert "Not excluding services (from config)" in err
    assert "--path names services/widgets explicitly" in err
    # The exclude inside the scanned path still applies.
    assert _scanned_files(state_file) == 2
    assert _open_issues(state_file, "test_coverage") == []


def test_scan_from_inside_the_sub_folder_finds_the_repo_tests(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    service = repo / "services" / "widgets"
    state_file = service / ".desloppify-ts" / "state.json"

    code = _scan(monkeypatch, service, "--path", ".", "--state", str(state_file))

    assert code == 0
    untested = [
        f for f in _open_issues(state_file, "test_coverage") if "vendor" not in f
    ]
    assert untested == []


def _with_unimported_module(repo: Path) -> None:
    widgets = repo / "services" / "widgets"
    (widgets / "gamma.mjs").write_text(_MODULE.format(name="gamma"))
    # A sibling the config excludes, outside the scanned sub-folder.
    (repo / "services" / "gadgets").mkdir()
    (repo / "services" / "gadgets" / "delta.mjs").write_text(
        _MODULE.format(name="delta")
    )


def test_modules_imported_by_repo_tests_are_not_orphaned(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _with_unimported_module(repo)
    state_file = tmp_path / "elsewhere" / "state.json"

    code = _scan(
        monkeypatch, repo, "--path", "services/widgets", "--state", str(state_file)
    )

    assert code == 0
    assert _open_issues(state_file, "orphaned") == ["services/widgets/gamma.mjs"]


def test_scan_from_inside_the_sub_folder_scans_only_it(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _with_unimported_module(repo)
    service = repo / "services" / "widgets"
    state_file = tmp_path / "elsewhere" / "state.json"

    code = _scan(monkeypatch, service, "--path", ".", "--state", str(state_file))

    assert code == 0
    assert _scanned_files(state_file) == 3  # alpha, beta, gamma; not the tests
    assert _open_issues(state_file, "orphaned") == ["services/widgets/gamma.mjs"]
    state = json.loads(state_file.read_text())
    assert state["scan_path"] == "services/widgets"


def test_full_scan_counts_test_importers_too(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _with_unimported_module(repo)
    (repo / ".desloppify-ts" / "config.json").write_text("{}")
    state_file = tmp_path / "elsewhere" / "state.json"

    code = _scan(monkeypatch, repo, "--path", ".", "--state", str(state_file))

    assert code == 0
    orphaned = _open_issues(state_file, "orphaned")
    assert "services/widgets/gamma.mjs" in orphaned
    assert not [f for f in orphaned if f.endswith(("alpha.mjs", "beta.mjs"))]


def test_default_path_keeps_the_config_exclude(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "src" / "main.mjs").write_text(_MODULE.format(name="delta"))
    state_file = tmp_path / "elsewhere" / "state.json"

    code = _scan(monkeypatch, repo, "--path", ".", "--state", str(state_file))

    assert code == 0
    assert "Not excluding" not in capsys.readouterr().err
    assert _scanned_files(state_file) == 3  # src/main.mjs and the two tests


def test_exclusion_covers_path():
    assert exclusion_covers_path("services/widgets", "services")
    assert exclusion_covers_path("services/widgets", "services/**")
    assert exclusion_covers_path("services/widgets", "services/widgets")
    assert exclusion_covers_path("services/widgets", "services/widgets/**")
    assert exclusion_covers_path("./services/widgets", "services/*")
    assert not exclusion_covers_path("services/widgets", "services/widgets/vendor")
    assert not exclusion_covers_path("services/widgets", "*.test.mjs")
    assert not exclusion_covers_path("services/widgets", "other")
    assert not exclusion_covers_path(".", "services")
    assert not exclusion_covers_path("../elsewhere", "elsewhere")


def test_external_test_search_stops_at_the_git_root(tmp_path):
    from types import SimpleNamespace

    from desloppify_ts.languages._framework.base.shared_phases_helpers import (
        _find_external_test_files,
    )

    outer = tmp_path / "outer"
    repo = outer / "repo"
    service = repo / "services" / "widgets"
    service.mkdir(parents=True)
    (repo / ".git").mkdir()
    for base in (outer, repo, repo / "services"):
        (base / "test").mkdir()
        (base / "test" / "case.test.mjs").write_text("export {};\n")
    (repo / "test" / "node_modules").mkdir()
    (repo / "test" / "node_modules" / "dep.test.mjs").write_text("export {};\n")
    lang = SimpleNamespace(
        external_test_dirs=["test"],
        test_file_extensions=[".mjs"],
        extensions=[".mjs"],
    )

    found = _find_external_test_files(
        service, lang, get_project_root_fn=lambda: service
    )

    assert sorted(Path(f).relative_to(outer).as_posix() for f in found) == [
        "repo/services/test/case.test.mjs",
        "repo/test/case.test.mjs",
    ]
