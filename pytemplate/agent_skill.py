"""The bundled agent skills that let Claude (or another AI tool) create and find projects safely."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from pytemplate.suggestions import did_you_mean

SKILL_NAME = "pytemplate"
# Every skill ``skill install`` writes, in order. Adding a skill means adding its name here and
# its directory under ``pytemplate/skills``.
SKILLS: tuple[str, ...] = (SKILL_NAME, "pytemplate-find", "pytemplate-author")


class SkillInstallError(RuntimeError):
    """Raised when the skill cannot be installed."""


def check_skill_name(name: str) -> str:
    """Return ``name`` if it is a bundled skill, or raise ``SkillInstallError`` with a hint."""
    if name not in SKILLS:
        raise SkillInstallError(
            f"Unknown skill '{name}'.{did_you_mean(name, SKILLS)} Skills: {', '.join(SKILLS)}."
        )
    return name


def skill_text(name: str = SKILL_NAME) -> str:
    """Return the bundled SKILL.md content of skill ``name``."""
    check_skill_name(name)
    resource = resources.files("pytemplate").joinpath("skills", name, "SKILL.md")
    return resource.read_text(encoding="utf-8")


# Where each kind of agent looks for skills, under the home or project directory.
AGENT_SKILL_DIRS = {
    "claude": Path(".claude") / "skills",
    "agents": Path(".agents") / "skills",
}


def default_skills_dir(*, project: bool, agent: str = "claude") -> Path:
    """Return the user-level or project-level skills directory that ``agent`` reads.

    ``claude`` is Claude Code's directory; ``agents`` is the shared ``.agents/skills``
    directory read by Codex and other Agent Skills clients.
    """
    try:
        relative = AGENT_SKILL_DIRS[agent]
    except KeyError:
        choices = ", ".join(sorted(AGENT_SKILL_DIRS))
        raise SkillInstallError(f"Unknown agent '{agent}'; choose one of: {choices}.") from None
    base = Path.cwd() if project else Path.home()
    return base / relative


@dataclass(frozen=True)
class _Planned:
    name: str
    skill_dir: Path
    target: Path


def install_skills(
    skills_dir: Path, *, names: Sequence[str] = SKILLS, force: bool = False
) -> list[Path]:
    """Write each skill's SKILL.md to ``skills_dir/NAME/SKILL.md`` and return the paths.

    Every target is checked before any file is written, so a refusal leaves no skill half
    installed. A skill's own directory and file must not be symbolic links, so ``--force`` never
    writes through a link to a file outside ``skills_dir``. Each file is replaced atomically.
    """
    planned: list[_Planned] = []
    for name in names:
        check_skill_name(name)
        skill_dir = skills_dir.expanduser() / name
        target = skill_dir / "SKILL.md"
        for path in (skill_dir, target):
            if path.is_symlink():
                raise SkillInstallError(
                    f"{path} is a symbolic link; remove it and install the skill again."
                )
        if target.exists() and not force:
            raise SkillInstallError(f"{target} already exists; pass --force to replace it.")
        planned.append(_Planned(name, skill_dir, target))
    written: list[Path] = []
    for item in planned:
        try:
            item.skill_dir.mkdir(parents=True, exist_ok=True)
            _replace_file(item.target, skill_text(item.name))
        except OSError as error:
            raise SkillInstallError(f"Could not write {item.target}: {error}") from error
        written.append(item.target)
    return written


def _replace_file(target: Path, text: str) -> None:
    """Write ``text`` to a temporary file beside ``target`` and move it into place."""
    descriptor, staged = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        # mkstemp creates the file readable only by its owner; a skill file is not private.
        os.chmod(staged, 0o644)
        os.replace(staged, target)
    except BaseException:
        Path(staged).unlink(missing_ok=True)
        raise
