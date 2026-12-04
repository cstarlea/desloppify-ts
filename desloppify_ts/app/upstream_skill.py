"""Find the skill that upstream `desloppify` installed, and remove it on request.

Upstream wrote a skill named ``desloppify`` into the same agent locations this
fork uses for ``desloppify-ts``. The tool ignores those files, but the agent
still loads them, so a project that moved over ends up with two skills that
answer the same requests.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from desloppify_ts.base.discovery.paths import get_project_root
from desloppify_ts.base.output.terminal import colorize

UPSTREAM_BEGIN = "<!-- desloppify-begin -->"
UPSTREAM_END = "<!-- desloppify-end -->"

_BEGIN = UPSTREAM_BEGIN.encode()
_END = UPSTREAM_END.encode()
_FORK_MARKER_RE = re.compile(rb"<!--\s*desloppify-ts-")
_VERSION_RE = re.compile(rb"<!--\s*desloppify-skill-version:\s*\d+\s*-->")
_NAME_RE = re.compile(rb"^name:[ \t]*desloppify[ \t]*\r?$", re.MULTILINE)
# The frontmatter block upstream put in front of its begin marker.
_FRONTMATTER_BEFORE_RE = re.compile(
    rb"(?:\A|(?<=\n))---[ \t]*\r?\n"
    rb"(?:(?!---)[^\n]*\n)*?"
    rb"name:[ \t]*desloppify[ \t]*\r?\n"
    rb"(?:(?!---)[^\n]*\n)*?"
    rb"---[ \t]*\r?\n\s*\Z"
)

# Files upstream owned entirely, relative to the project root.
PROJECT_SKILL_FILES = (
    ".claude/skills/desloppify/SKILL.md",
    ".agents/skills/desloppify/SKILL.md",
    ".opencode/skills/desloppify/SKILL.md",
    ".qwen/skills/desloppify/SKILL.md",
    ".factory/skills/desloppify/SKILL.md",
    ".rovodev/skills/desloppify/SKILL.md",
    ".cursor/rules/desloppify.md",
)
# Files upstream appended a marked section to, relative to the project root.
PROJECT_SHARED_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
)
# The same two groups, relative to the home directory.
HOME_SKILL_FILES = (
    ".claude/skills/desloppify/SKILL.md",
    ".gemini/skills/desloppify/SKILL.md",
    ".config/agents/skills/desloppify/SKILL.md",
    ".config/opencode/skills/desloppify/SKILL.md",
    ".qwen/skills/desloppify/SKILL.md",
    ".rovodev/skills/desloppify/SKILL.md",
)
HOME_SHARED_FILES = (".codex/AGENTS.md",)


@dataclass(frozen=True)
class UpstreamLeftover:
    """One place where upstream's skill is still installed."""

    path: Path
    kind: str  # "skill" (a SKILL.md in its own directory), "file" or "section"

    @property
    def how_to_remove(self) -> str:
        if self.kind == "skill":
            return f"delete the directory {self.path.parent}"
        if self.kind == "file":
            return "delete this file"
        return (
            f"delete the lines from {UPSTREAM_BEGIN} to the last {UPSTREAM_END}, "
            "and the `name: desloppify` block between `---` lines just above them"
        )


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


def _is_upstream_skill_file(data: bytes) -> bool:
    if _FORK_MARKER_RE.search(data):
        return False
    return bool(_BEGIN in data or _VERSION_RE.search(data) or _NAME_RE.search(data))


def find_upstream_leftovers(project_root: Path, home: Path) -> list[UpstreamLeftover]:
    """Check the fixed set of places upstream installed its skill."""
    candidates = [
        *((project_root / rel, True) for rel in PROJECT_SKILL_FILES),
        *((project_root / rel, False) for rel in PROJECT_SHARED_FILES),
        *((home / rel, True) for rel in HOME_SKILL_FILES),
        *((home / rel, False) for rel in HOME_SHARED_FILES),
    ]
    found: list[UpstreamLeftover] = []
    seen: set[str] = set()
    for path, dedicated in candidates:
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        data = _read(path)
        if data is None:
            continue
        if not dedicated:
            if _BEGIN in data:
                found.append(UpstreamLeftover(path, "section"))
        elif _is_upstream_skill_file(data):
            kind = "skill" if path.name == "SKILL.md" else "file"
            found.append(UpstreamLeftover(path, kind))
    return found


def _cut_section(data: bytes) -> bytes | None:
    """Return ``data`` without upstream's section, or None if it can't be cut safely."""
    start = data.find(_BEGIN)
    end = data.rfind(_END)
    if start == -1 or end < start:
        return None
    end += len(_END)
    while (match := _FRONTMATTER_BEFORE_RE.search(data[:start])) is not None:
        start = match.start()
    if _FORK_MARKER_RE.search(data[start:end]):
        return None
    if data[end : end + 2] == b"\r\n":
        end += 2
    elif data[end : end + 1] == b"\n":
        end += 1
    return data[:start] + data[end:]


def remove_upstream_leftover(leftover: UpstreamLeftover) -> str:
    """Remove one leftover. Returns what was done; raises OSError if it can't be."""
    path = leftover.path
    if leftover.kind != "section":
        path.unlink()
        if leftover.kind == "skill":
            try:
                path.parent.rmdir()
            except OSError:
                return f"deleted {path} (kept {path.parent}: it has other files)"
            return f"deleted {path.parent}"
        return f"deleted {path}"

    data = path.read_bytes()
    rest = _cut_section(data)
    if rest is None:
        raise OSError(
            f"the {UPSTREAM_BEGIN} / {UPSTREAM_END} markers are incomplete or "
            "wrap the desloppify-ts section; edit the file by hand"
        )
    if not rest.strip():
        path.unlink()
        return f"deleted {path} (it held nothing else)"
    path.write_bytes(rest)
    return f"cut the upstream section out of {path}"


def report_upstream_skill(*, remove: bool = False) -> None:
    """Print a notice about upstream skill leftovers, or remove them if asked.

    Prints nothing when there are none.
    """
    leftovers = find_upstream_leftovers(get_project_root(), Path.home())
    if not leftovers:
        return

    print()
    if remove:
        print(colorize("Removing the upstream `desloppify` skill:", "yellow"))
        for leftover in leftovers:
            try:
                print(f"  {remove_upstream_leftover(leftover)}")
            except OSError as exc:
                print(colorize(f"  could not remove {leftover.path}: {exc}", "red"))
        return

    print(
        colorize(
            "Found the upstream `desloppify` skill (not installed by desloppify-ts):",
            "yellow",
        )
    )
    for leftover in leftovers:
        print(f"  {leftover.path}")
        print(colorize(f"    to remove: {leftover.how_to_remove}", "dim"))
    print(
        "Your agent still loads it next to the desloppify-ts skill. Both answer the "
        "same requests,\nand the upstream one tells the agent to run `desloppify` "
        "and use `.desloppify/` state."
    )
    print(
        "Remove it by hand as shown above, or run this command again with "
        "--remove-upstream."
    )


__all__ = [
    "HOME_SHARED_FILES",
    "HOME_SKILL_FILES",
    "PROJECT_SHARED_FILES",
    "PROJECT_SKILL_FILES",
    "UPSTREAM_BEGIN",
    "UPSTREAM_END",
    "UpstreamLeftover",
    "find_upstream_leftovers",
    "remove_upstream_leftover",
    "report_upstream_skill",
]
