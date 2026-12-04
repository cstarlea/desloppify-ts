"""Tests for the notice about (and removal of) upstream's `desloppify` skill."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

import desloppify_ts.app.commands.setup.cmd as setup_cmd_mod
import desloppify_ts.app.commands.update_skill.cmd as update_skill_cmd_mod
import desloppify_ts.app.upstream_skill as upstream_mod
from desloppify_ts.app.skill_docs import GLOBAL_TARGETS, SKILL_TARGETS
from desloppify_ts.cli import create_parser

UPSTREAM_FRONTMATTER = (
    "---\n"
    "name: desloppify\n"
    "description: >\n"
    "  Multi-language codebase health scanner.\n"
    "---\n"
)
UPSTREAM_BODY = (
    "<!-- desloppify-begin -->\n"
    "<!-- desloppify-skill-version: 7 -->\n"
    "\n"
    "# Desloppify\n"
    "Run `desloppify scan`.\n"
    "<!-- desloppify-end -->\n"
    "\n"
    "## Overlay\n"
    "<!-- desloppify-overlay: claude -->\n"
    "<!-- desloppify-end -->\n"
)
UPSTREAM_SKILL = UPSTREAM_FRONTMATTER + "\n" + UPSTREAM_BODY


@pytest.fixture
def dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    """A separate project root and home directory, both empty."""
    project = tmp_path / "project"
    home = tmp_path / "home"
    project.mkdir()
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(upstream_mod, "get_project_root", lambda: project)
    monkeypatch.setattr(update_skill_cmd_mod, "get_project_root", lambda: project)
    monkeypatch.setattr(upstream_mod, "colorize", lambda text, _style: text)
    return project, home


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode())
    return path


def _update_skill(interface: str | None = "claude", *, remove: bool = False) -> None:
    update_skill_cmd_mod.cmd_update_skill(
        argparse.Namespace(interface=interface, remove_upstream=remove)
    )


def test_parsers_accept_remove_upstream() -> None:
    parser = create_parser()
    assert parser.parse_args(["setup", "--remove-upstream"]).remove_upstream is True
    assert parser.parse_args(["setup"]).remove_upstream is False
    args = parser.parse_args(["update-skill", "claude", "--remove-upstream"])
    assert args.remove_upstream is True
    assert parser.parse_args(["update-skill"]).remove_upstream is False


def test_nothing_found_prints_nothing(dirs, capsys) -> None:
    upstream_mod.report_upstream_skill()
    assert capsys.readouterr().out == ""


def test_project_skill_file_is_reported_by_update_skill(dirs, capsys) -> None:
    project, _home = dirs
    old = _write(project / ".claude/skills/desloppify/SKILL.md", UPSTREAM_SKILL)

    _update_skill("claude")

    out = capsys.readouterr().out
    assert "Updated .claude/skills/desloppify-ts/SKILL.md" in out
    assert "upstream `desloppify` skill" in out
    assert str(old) in out
    assert f"delete the directory {old.parent}" in out
    assert "--remove-upstream" in out
    assert old.read_text(encoding="utf-8") == UPSTREAM_SKILL


def test_update_skill_reports_even_without_an_installed_skill(dirs, capsys) -> None:
    project, _home = dirs
    old = _write(project / ".cursor/rules/desloppify.md", UPSTREAM_SKILL)

    _update_skill(None)

    out = capsys.readouterr().out
    assert "No installed skill document found." in out
    assert str(old) in out
    assert "delete this file" in out


def test_home_and_project_skills_are_reported_by_setup(dirs, capsys) -> None:
    project, home = dirs
    in_home = _write(home / ".claude/skills/desloppify/SKILL.md", UPSTREAM_SKILL)
    in_project = _write(project / ".claude/skills/desloppify/SKILL.md", UPSTREAM_SKILL)

    setup_cmd_mod.cmd_setup(argparse.Namespace(interface=None))

    out = capsys.readouterr().out
    assert "Installed global skill files:" in out
    assert str(in_home) in out
    assert str(in_project) in out
    assert in_home.is_file()
    assert in_project.is_file()


def test_marked_section_in_shared_file_is_reported(dirs, capsys) -> None:
    project, home = dirs
    agents = _write(project / "AGENTS.md", "# Rules\n\nBe kind.\n\n" + UPSTREAM_SKILL)
    codex = _write(home / ".codex/AGENTS.md", UPSTREAM_SKILL)

    upstream_mod.report_upstream_skill()

    out = capsys.readouterr().out
    assert str(agents) in out
    assert str(codex) in out
    assert "<!-- desloppify-begin -->" in out
    assert "<!-- desloppify-end -->" in out


@pytest.mark.parametrize("rel", upstream_mod.PROJECT_SKILL_FILES)
def test_every_project_skill_location_is_found(dirs, rel: str) -> None:
    project, home = dirs
    path = _write(project / rel, UPSTREAM_SKILL)
    found = upstream_mod.find_upstream_leftovers(project, home)
    assert [leftover.path for leftover in found] == [path]


@pytest.mark.parametrize("rel", upstream_mod.HOME_SKILL_FILES)
def test_every_home_skill_location_is_found(dirs, rel: str) -> None:
    project, home = dirs
    path = _write(home / rel, UPSTREAM_SKILL)
    found = upstream_mod.find_upstream_leftovers(project, home)
    assert [leftover.path for leftover in found] == [path]


def test_project_in_home_directory_is_listed_once(dirs) -> None:
    _project, home = dirs
    _write(home / ".claude/skills/desloppify/SKILL.md", UPSTREAM_SKILL)
    assert len(upstream_mod.find_upstream_leftovers(home, home)) == 1


def test_fork_installs_are_never_flagged(dirs, capsys) -> None:
    project, home = dirs
    for tool_dir in {target[2] for target in GLOBAL_TARGETS.values()}:
        (home / tool_dir).mkdir(parents=True, exist_ok=True)
    _write(project / "AGENTS.md", "# Rules\n")
    _write(project / ".github/copilot-instructions.md", "# Copilot\n")

    setup_cmd_mod.cmd_setup(argparse.Namespace(interface=None))
    for interface in SKILL_TARGETS:
        _update_skill(interface)

    assert upstream_mod.find_upstream_leftovers(project, home) == []
    out = capsys.readouterr().out
    assert "upstream" not in out
    assert "<!-- desloppify-ts-begin -->" in (project / "AGENTS.md").read_text(
        encoding="utf-8"
    )


def test_fork_content_at_an_upstream_path_is_not_flagged(dirs) -> None:
    project, home = dirs
    fork_skill = update_skill_cmd_mod._read_bundled("SKILL.md")
    _write(project / ".claude/skills/desloppify/SKILL.md", fork_skill)
    _write(project / ".cursor/rules/desloppify.md", "# my own notes\n")
    assert upstream_mod.find_upstream_leftovers(project, home) == []


def test_remove_deletes_skill_dir_and_cuts_only_the_section(dirs, capsys) -> None:
    project, home = dirs
    skill = _write(project / ".claude/skills/desloppify/SKILL.md", UPSTREAM_SKILL)
    other_skill = _write(project / ".claude/skills/mine/SKILL.md", "mine\n")
    rule = _write(project / ".cursor/rules/desloppify.md", UPSTREAM_SKILL)
    before = "# Rules\r\n\r\nBe kind.\r\n\r\n"
    after = "\r\n## More\r\nStay.\r\n"
    section = UPSTREAM_SKILL.replace("\n", "\r\n")
    agents = _write(project / "AGENTS.md", before + section + after)
    only_section = _write(home / ".codex/AGENTS.md", UPSTREAM_SKILL)

    _update_skill("claude", remove=True)

    out = capsys.readouterr().out
    assert "Removing the upstream `desloppify` skill:" in out
    assert not skill.parent.exists()
    assert other_skill.is_file()
    assert not rule.exists()
    assert rule.parent.is_dir()
    assert agents.read_bytes() == (before + after).encode()
    assert not only_section.exists()
    assert (project / ".claude/skills/desloppify-ts/SKILL.md").is_file()
    assert upstream_mod.find_upstream_leftovers(project, home) == []


def test_remove_keeps_the_fork_section_and_repeated_frontmatter_goes(dirs) -> None:
    project, home = dirs
    agents = project / "AGENTS.md"
    # Upstream re-added its frontmatter on every update of a shared file.
    _write(agents, "# Rules\n\n" + UPSTREAM_FRONTMATTER + "\n" + UPSTREAM_SKILL)
    _update_skill("windsurf")
    # update-skill writes in text mode, so on Windows the file is CRLF by now.
    with_both = agents.read_bytes().replace(b"\r\n", b"\n")
    assert b"<!-- desloppify-ts-begin -->" in with_both

    upstream_mod.report_upstream_skill(remove=True)

    rest = agents.read_bytes().replace(b"\r\n", b"\n")
    assert b"desloppify-begin" not in rest
    assert b"name: desloppify\n" not in rest
    assert rest.startswith(b"# Rules\n\n")
    fork_section = with_both[with_both.index(b"---\nname: desloppify-ts") :]
    assert rest.endswith(fork_section)
    assert upstream_mod.find_upstream_leftovers(project, home) == []


def test_remove_keeps_other_files_in_the_skill_directory(dirs, capsys) -> None:
    project, _home = dirs
    skill = _write(project / ".claude/skills/desloppify/SKILL.md", UPSTREAM_SKILL)
    notes = _write(skill.parent / "notes.md", "keep me\n")

    upstream_mod.report_upstream_skill(remove=True)

    assert not skill.exists()
    assert notes.read_text(encoding="utf-8") == "keep me\n"
    assert "it has other files" in capsys.readouterr().out


def test_remove_refuses_a_section_without_an_end_marker(dirs, capsys) -> None:
    project, _home = dirs
    content = "# Rules\n\n<!-- desloppify-begin -->\nhalf\n"
    agents = _write(project / "AGENTS.md", content)

    upstream_mod.report_upstream_skill(remove=True)

    assert agents.read_text(encoding="utf-8") == content
    assert f"could not remove {agents}" in capsys.readouterr().out
