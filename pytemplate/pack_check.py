"""Check a template pack and report every problem, not only the first.

``check_pack`` runs the refusals pytemplate applies when it opens a pack (manifest, profiles,
components, categories, keywords, Copier settings, symlinks, submodules), the lifecycle command
rules, the license and agent-ready warnings, and a render of each profile with its default answers
and of each optional component it accepts. Each rendered project is also scanned for AI-tool
configuration that runs commands or grants broad permissions (``pytemplate.agent_config``).
Rendering uses Copier with ``unsafe=False``, so no pack code runs while rendering. Only
``--lifecycle`` runs code: it executes each rendered profile's lifecycle commands through
``runner``, which the pack author opted into.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pytemplate.agent_config import scan_agent_config
from pytemplate.errors import PackError
from pytemplate.outdated import (
    lower_bound_major,
    newest_major,
    requirement_name,
)
from pytemplate.packs import (
    _PACK_KEYS,
    _UNSAFE_SETTINGS,
    PACK_FILE,
    _categories,
    _included_files,
    _keywords,
    _yaml_documents,
)
from pytemplate.profiles import (
    CONTRACT_VERSION,
    RESERVED_QUESTIONS,
    Component,
    ManifestError,
    Profile,
    _parse_component,
    _parse_profile,
    _question_specs,
    _read_manifest,
)
from pytemplate.rendering import ANSWERS_FILE, MANIFEST_FILE, RenderRequest, render

__all__ = [
    "PackProblem",
    "PackReport",
    "ProfileReport",
    "check_pack",
    "run_program",
]

Severity = Literal["error", "warning"]
LifecycleState = Literal["not-run", "passed", "failed"]
Runner = Callable[[list[str], Path, dict[str, str]], tuple[bool, str]]

LICENSE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")
CHECK_PROJECT = "pack-check"
LIFECYCLE_TIMEOUT_SECONDS = 600.0
# Programs a pack's lifecycle commands may start. `uv run` still runs the pack's own code, so
# lifecycle checks belong on an isolated machine with no credentials.
ALLOWED_PROGRAMS = frozenset({"uv"})
_DEPENDENCY_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
# Problem codes that do not stop rendering: the pack still renders without them.
_NON_BLOCKING_CODES = frozenset({"lifecycle-command", "license"})


@dataclass(frozen=True)
class PackProblem:
    """One refusal (``error``) or advisory (``warning``) about a pack.

    ``code`` names the kind of check, ``profile`` the profile concerned, and ``path`` the file
    (relative to the pack, or to the rendered project for forbidden text) concerned.
    """

    severity: Severity
    code: str
    message: str
    profile: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class ProfileReport:
    """A profile's facts, as its own ``profile.toml`` records them, and its check results."""

    id: str
    name: str
    description: str
    kind: str
    supported_python: tuple[str, ...]
    dependencies: tuple[str, ...]
    security_posture: str
    lifecycle: LifecycleState
    agent_ready: bool


@dataclass(frozen=True)
class PackReport:
    """The result of ``check_pack``. A pack passes with no errors; warnings do not fail it."""

    pack_id: str
    pack_version: str
    name: str
    description: str
    categories: tuple[str, ...]
    keywords: tuple[str, ...]
    profiles: tuple[ProfileReport, ...]
    problems: tuple[PackProblem, ...]

    @property
    def errors(self) -> tuple[PackProblem, ...]:
        """Return the problems that refuse the pack."""
        return tuple(problem for problem in self.problems if problem.severity == "error")

    @property
    def warnings(self) -> tuple[PackProblem, ...]:
        """Return the advisory problems."""
        return tuple(problem for problem in self.problems if problem.severity == "warning")

    @property
    def ok(self) -> bool:
        """Return whether the pack has no errors."""
        return not self.errors


def run_program(
    command: list[str], directory: Path, environment: dict[str, str]
) -> tuple[bool, str]:
    """Run one lifecycle command; return whether it succeeded and its combined output.

    This is the only place pytemplate starts a program for a pack's checks, and only with
    ``--lifecycle``.
    """
    try:
        completed = subprocess.run(
            command,
            cwd=directory,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=LIFECYCLE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    return completed.returncode == 0, completed.stdout


def _lifecycle_environment(home: Path) -> dict[str, str]:
    """Return an environment holding no credentials, with an empty home directory."""
    passed = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ}
    return {
        **passed,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "UV_CACHE_DIR": str(home / "uv"),
    }


def _add(problems: list[PackProblem], problem: PackProblem) -> None:
    """Append a problem unless an identical one is already listed."""
    if problem not in problems:
        problems.append(problem)


def _error(
    problems: list[PackProblem],
    code: str,
    message: str,
    *,
    profile: str | None = None,
    path: str | None = None,
) -> None:
    _add(problems, PackProblem("error", code, message, profile, path))


def _warning(
    problems: list[PackProblem],
    code: str,
    message: str,
    *,
    profile: str | None = None,
    path: str | None = None,
) -> None:
    _add(problems, PackProblem("warning", code, message, profile, path))


def _manifest(root: Path, problems: list[PackProblem]) -> dict[str, Any]:
    """Check ``pytemplate-pack.toml`` and ``copier.yml``; return the manifest's data."""
    manifest_file = root / PACK_FILE
    if not manifest_file.is_file():
        _error(problems, "manifest", f"{PACK_FILE} is missing.", path=PACK_FILE)
        return {}
    try:
        data = tomllib.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        _error(problems, "manifest", f"{PACK_FILE} is not valid TOML: {error}", path=PACK_FILE)
        return {}
    unknown = sorted(set(data) - _PACK_KEYS)
    if unknown:
        _error(
            problems,
            "manifest",
            f"{PACK_FILE}: unknown key(s) {', '.join(unknown)}.",
            path=PACK_FILE,
        )
    if data.get("contract") != CONTRACT_VERSION:
        _error(
            problems,
            "manifest",
            f"{PACK_FILE}: 'contract' must be {CONTRACT_VERSION}, got {data.get('contract')!r}.",
            path=PACK_FILE,
        )
    for key in ("id", "name", "description", "version"):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            _error(
                problems,
                "manifest",
                f"{PACK_FILE}: key '{key}' must be a non-empty string.",
                path=PACK_FILE,
            )
    if not (root / "copier.yml").is_file():
        _error(problems, "manifest", "copier.yml is missing.", path="copier.yml")
    for code, read in (("categories", _categories), ("keywords", _keywords)):
        try:
            read(data)
        except PackError as error:
            _error(problems, code, str(error), path=PACK_FILE)
    return data


def _catalog(
    root: Path, problems: list[PackProblem]
) -> tuple[dict[str, dict[str, Any]], list[Profile], list[Component]]:
    """Parse every profile and component on its own, so one bad file does not hide the others."""
    questions: dict[str, dict[str, Any]] = {}
    questions_loaded = False
    try:
        questions = _question_specs(str(root), root / "questions.yml")
        questions_loaded = True
    except ManifestError as error:
        _error(problems, "questions", str(error), path="questions.yml")
    available = tuple(name for name in questions if name not in RESERVED_QUESTIONS)

    profiles: list[Profile] = []
    candidates = [
        entry
        for entry in sorted(root.iterdir())
        if entry.is_dir() and (entry / "profile.toml").is_file()
    ]
    if not candidates:
        _error(problems, "profile", "The pack has no profiles (no */profile.toml found).")
    # Without a readable questions.yml, a profile's questions cannot be checked; skip profiles.
    for entry in candidates if questions_loaded else []:
        label = f"{entry.name}/profile.toml"
        try:
            profile = _parse_profile(
                label, entry.name, _read_manifest(label, entry / "profile.toml"), available
            )
        except ManifestError as error:
            _error(problems, "profile", str(error), profile=entry.name, path=label)
            continue
        if any(known.identifier == profile.identifier for known in profiles):
            _error(
                problems,
                "profile",
                f"{label}: profile id '{profile.identifier}' is used by another profile.",
                profile=profile.identifier,
                path=label,
            )
            continue
        profiles.append(profile)

    components: list[Component] = []
    components_root = root / "components"
    entries = sorted(components_root.iterdir()) if components_root.is_dir() else []
    for entry in entries:
        if not entry.name.endswith(".toml") or not entry.is_file():
            continue
        label = f"components/{entry.name}"
        try:
            component = _parse_component(
                label, _read_manifest(label, entry), available if questions_loaded else None
            )
        except ManifestError as error:
            _error(problems, "component", str(error), path=label)
            continue
        if f"{component.identifier}.toml" != entry.name:
            _error(
                problems,
                "component",
                f"{label}: file name must match id '{component.identifier}'.",
                path=label,
            )
            continue
        components.append(component)
    return questions, profiles, components


def _reference_problems(
    profiles: Sequence[Profile], components: Sequence[Component], problems: list[PackProblem]
) -> None:
    """Check that every reference between profiles and components names something that exists."""
    profile_ids = {profile.identifier for profile in profiles}
    component_ids = {component.identifier for component in components}
    for component in components:
        label = f"components/{component.identifier}.toml"
        for key, references, known in (
            ("compatible_profiles", component.compatible_profiles, profile_ids),
            ("requires", component.requires, component_ids),
            ("requires_any", component.requires_any, component_ids),
            ("conflicts", component.conflicts, component_ids),
        ):
            missing = sorted(set(references) - known)
            if missing:
                _error(
                    problems,
                    "component",
                    f"{label}: '{key}' names unknown {', '.join(missing)}.",
                    path=label,
                )
    _profile_reference_problems(profiles, components, problems)


def _profile_reference_problems(
    profiles: Sequence[Profile], components: Sequence[Component], problems: list[PackProblem]
) -> None:
    """Check each profile's component lists against the components themselves."""
    by_id = {component.identifier: component for component in components}
    for profile in profiles:
        label = f"{profile.template_directory}/profile.toml"
        for identifier in profile.components:
            listed = by_id.get(identifier)
            if listed is None:
                _error(
                    problems,
                    "profile",
                    f"{label}: unknown component '{identifier}'.",
                    profile=profile.identifier,
                    path=label,
                )
            elif profile.identifier not in listed.compatible_profiles:
                _error(
                    problems,
                    "profile",
                    f"{label}: component '{identifier}' does not list "
                    f"'{profile.identifier}' in compatible_profiles.",
                    profile=profile.identifier,
                    path=label,
                )
            elif identifier in profile.default_components and listed.status == "planned":
                _error(
                    problems,
                    "profile",
                    f"{label}: default component '{identifier}' is still planned.",
                    profile=profile.identifier,
                    path=label,
                )
        for legacy in sorted(set(profile.legacy_components) - set(profile.components)):
            _error(
                problems,
                "profile",
                f"{label}: legacy_components names '{legacy}', which is not a profile component.",
                profile=profile.identifier,
                path=label,
            )
        for component in components:
            if (
                profile.identifier in component.compatible_profiles
                and component.identifier not in profile.components
            ):
                _error(
                    problems,
                    "profile",
                    f"{label}: compatible component '{component.identifier}' must be listed in "
                    "default_components or optional_components.",
                    profile=profile.identifier,
                    path=label,
                )


def _component_choice_problem(
    questions: Mapping[str, Mapping[str, Any]],
    components: Sequence[Component],
    problems: list[PackProblem],
) -> None:
    """Check that the ``components`` question offers exactly the pack's components."""
    if not questions:
        return
    choices = questions.get("components", {}).get("choices")
    offered = sorted(str(item) for item in choices) if isinstance(choices, list) else []
    expected = sorted(component.identifier for component in components)
    if offered != expected:
        _error(
            problems,
            "questions",
            "questions.yml: the 'components' question must be a multiselect whose choices are "
            f"exactly the pack's components ({', '.join(expected) or 'none'}).",
            path="questions.yml",
        )


def _lifecycle_problems(
    profiles: Sequence[Profile], components: Sequence[Component], problems: list[PackProblem]
) -> None:
    """Refuse lifecycle commands that do not start with ``uv``, from profiles or components."""
    sources: list[tuple[str | None, str, tuple[str, ...]]] = [
        (
            profile.identifier,
            f"{profile.template_directory}/profile.toml",
            profile.lifecycle_commands,
        )
        for profile in profiles
    ]
    sources += [
        (None, f"components/{component.identifier}.toml", component.lifecycle_commands)
        for component in components
    ]
    for profile_id, label, commands in sources:
        for line in commands:
            try:
                tokens = shlex.split(line)
            except ValueError as error:
                _error(
                    problems,
                    "lifecycle-command",
                    f"{label}: lifecycle command {line!r} cannot be split: {error}",
                    profile=profile_id,
                    path=label,
                )
                continue
            if not tokens or tokens[0] not in ALLOWED_PROGRAMS:
                _error(
                    problems,
                    "lifecycle-command",
                    f"{label}: lifecycle command {line!r} must start with 'uv'.",
                    profile=profile_id,
                    path=label,
                )


def _settings_problems(root: Path, problems: list[PackProblem]) -> None:
    """Refuse Copier settings that run code or load data, in every configuration file."""
    pending = [*root.glob("*.yml"), *root.glob("*.yaml")]
    seen: set[Path] = set()
    while pending:
        config = pending.pop().resolve()
        if config in seen or not config.is_file():
            continue
        seen.add(config)
        relative = config.relative_to(root.resolve()).as_posix()
        try:
            documents, includes = _yaml_documents(config)
        except PackError as error:
            _error(problems, "copier-config", str(error), path=relative)
            continue
        for document in documents:
            if isinstance(document, dict):
                for setting in _UNSAFE_SETTINGS:
                    if setting in document:
                        _error(
                            problems,
                            "forbidden-key",
                            f"{relative} declares '{setting}', which pytemplate never runs; "
                            "remove it from the pack.",
                            path=relative,
                        )
        try:
            pending.extend(_included_files(root.resolve(), config, includes))
        except PackError as error:
            _error(problems, "copier-config", str(error), path=relative)


def _tree_problems(root: Path, problems: list[PackProblem]) -> None:
    """Refuse symlinks (Copier would copy their targets) and submodules or nested checkouts."""
    if (root / ".gitmodules").is_file():
        _error(
            problems,
            "submodule",
            "The pack declares git submodules (.gitmodules), which are not allowed; "
            "vendor their files instead.",
            path=".gitmodules",
        )
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            _error(
                problems,
                "symlink",
                f"The pack contains a symbolic link, which is not allowed: {relative}. "
                "Replace it with a copy of its target.",
                path=relative,
            )
        elif path.name == ".git" and path.is_file():
            _error(
                problems,
                "submodule",
                f"{relative} is a git checkout inside the pack (a submodule); it is not allowed.",
                path=relative,
            )


def _dependency_names(profile: Profile, problems: list[PackProblem]) -> tuple[str, ...]:
    """Return the project name of each of a profile's dependencies."""
    names: list[str] = []
    for requirement in profile.dependencies:
        match = _DEPENDENCY_NAME.match(requirement)
        if match is None:
            _error(
                problems,
                "profile",
                f"Profile '{profile.identifier}': the dependency {requirement!r} has no "
                "package name.",
                profile=profile.identifier,
            )
            continue
        names.append(match.group(1))
    return tuple(names)


def _grouped(groups: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    """Return every requirement in a manifest's dependency groups, such as ``dev``."""
    return tuple(item for group in groups.values() for item in group)


def _outdated_problems(
    profiles: Sequence[Profile],
    components: Sequence[Component],
    latest_version: Callable[[str], str],
    problems: list[PackProblem],
) -> None:
    """Warn about each declared dependency whose lower bound is a major version behind PyPI.

    Each name is looked up once. A failed lookup is a warning for that name, so the check still
    passes when PyPI cannot be reached.
    """
    sources: list[tuple[str | None, str, tuple[str, ...]]] = [
        (
            profile.identifier,
            f"{profile.template_directory}/profile.toml",
            (*profile.dependencies, *_grouped(profile.dependency_groups)),
        )
        for profile in profiles
    ]
    sources += [
        (
            None,
            f"components/{component.identifier}.toml",
            (*component.dependencies, *_grouped(component.dependency_groups)),
        )
        for component in components
    ]
    lookups: dict[str, str | Exception] = {}
    for profile_id, label, requirements in sources:
        for requirement in requirements:
            name = requirement_name(requirement)
            floor = lower_bound_major(requirement)
            if name is None or floor is None:
                continue
            if name not in lookups:
                try:
                    lookups[name] = latest_version(name)
                except Exception as error:  # A failed lookup is a finding, not a crash.
                    lookups[name] = error
            found = lookups[name]
            if isinstance(found, Exception):
                _warning(
                    problems,
                    "outdated",
                    f"Could not read the newest release of {name} on PyPI ({found}); "
                    "it is not checked.",
                    profile=profile_id,
                    path=label,
                )
                continue
            newest = newest_major(found)
            if newest is not None and newest - floor >= 1:
                _warning(
                    problems,
                    "outdated",
                    f"'{requirement}' allows major version {floor}, but the newest {name} on PyPI "
                    f"is {found} (major {newest}). Check the floor for breaking changes.",
                    profile=profile_id,
                    path=label,
                )


def _agent_ready(
    project: Path,
    profile_id: str,
    commands: Sequence[str],
    package: str,
    problems: list[PackProblem],
) -> bool:
    """Warn about missing agent guidance in a rendered project; return whether there is none."""
    ready = True
    agents = project / "AGENTS.md"
    if not agents.is_file():
        ready = False
        _warning(
            problems,
            "agent-ready",
            "The rendered project has no AGENTS.md, so AI agents get no project guidance.",
            profile=profile_id,
            path="AGENTS.md",
        )
    claude = project / "CLAUDE.md"
    claude_text = claude.read_text(encoding="utf-8", errors="replace") if claude.is_file() else ""
    if "AGENTS.md" not in claude_text:
        ready = False
        _warning(
            problems,
            "agent-ready",
            "The rendered project has no CLAUDE.md that references AGENTS.md.",
            profile=profile_id,
            path="CLAUDE.md",
        )
    if agents.is_file():
        text = agents.read_text(encoding="utf-8", errors="replace")
        rendered = [line.replace("{package}", package) for line in commands]
        missing = [line for line in rendered if line not in text]
        if missing:
            ready = False
            _warning(
                problems,
                "agent-ready",
                "AGENTS.md does not list the lifecycle command(s): " + "; ".join(missing) + ".",
                profile=profile_id,
                path="AGENTS.md",
            )
    return ready


def _agent_config_problems(project: Path, profile_id: str, problems: list[PackProblem]) -> None:
    """Record each AI-tool configuration finding of a rendered project, with its profile."""
    for finding in scan_agent_config(project):
        add = _error if finding.severity == "error" else _warning
        add(
            problems,
            finding.code,
            finding.message,
            profile=profile_id,
            path=finding.path,
        )


def _render_hint(message: str) -> str:
    """Return what to do about a render failure the pack author can fix, or nothing."""
    if "is required" in message:
        return (
            " Give the question a default in questions.yml: the check renders with default "
            "answers only."
        )
    if "No filter named" in message or "no test named" in message.lower():
        return (
            " Copier extensions are refused, so use a built-in Jinja or Ansible filter (lower, "
            "replace, regex_replace), or a question with a default."
        )
    return ""


def _forbidden_text(
    project: Path, forbid: Sequence[str], profile_id: str, problems: list[PackProblem]
) -> None:
    """Refuse any rendered path or file content that contains one of the forbidden texts.

    The answers and manifest files pytemplate writes record the pack's own path, so they are
    skipped: a pack folder named after the original project is not a leak into the project.
    """
    for path in sorted(project.rglob("*")):
        relative = path.relative_to(project).as_posix()
        if relative in (ANSWERS_FILE, MANIFEST_FILE):
            continue
        for text in forbid:
            if text in relative:
                _error(
                    problems,
                    "forbidden-text",
                    f"'{text}' appears in the rendered path {relative}.",
                    profile=profile_id,
                    path=relative,
                )
        if path.is_file() and not path.is_symlink():
            content = path.read_bytes()
            for text in forbid:
                if text.encode("utf-8") in content:
                    _error(
                        problems,
                        "forbidden-text",
                        f"'{text}' appears in the content of {relative}. Replace it with a "
                        "question's variable, or drop this --forbid if the text should stay.",
                        profile=profile_id,
                        path=relative,
                    )


def _run_lifecycle(
    commands: Sequence[str],
    project: Path,
    package: str,
    profile_id: str,
    runner: Runner,
    home: Path,
    problems: list[PackProblem],
) -> bool:
    """Run one rendered project's lifecycle commands; return whether all of them passed."""
    home.mkdir(parents=True, exist_ok=True)
    environment = _lifecycle_environment(home)
    passed = True
    for line in commands:
        try:
            # Split first, then substitute, so a package name is always one argument.
            command = [token.replace("{package}", package) for token in shlex.split(line)]
        except ValueError:
            passed = False  # Already refused by the static lifecycle-command check.
            continue
        if not command or command[0] not in ALLOWED_PROGRAMS:
            passed = False  # Already refused by the static lifecycle-command check.
            continue
        succeeded, output = runner(command, project, environment)
        if not succeeded:
            passed = False
            _error(
                problems,
                "lifecycle",
                f"`{line}` failed:\n{output[-1500:]}",
                profile=profile_id,
            )
    return passed


def _variant(profile: Profile, by_id: Mapping[str, Component], identifier: str) -> tuple[str, ...]:
    """Return the optional components to render with ``identifier``: it and what it needs.

    A component that requires another is rendered with that component, and one that needs one of
    several is rendered with the first of them the profile accepts, so every optional component
    renders on its own terms. Components the profile includes by default need no entry.
    """
    chosen = [identifier]
    pending = [identifier]
    while pending:
        component = by_id.get(pending.pop())
        if component is None:
            continue
        needed = list(component.requires)
        if component.requires_any and not any(
            item in chosen or item in profile.default_components for item in component.requires_any
        ):
            alternatives = [
                item
                for item in sorted(component.requires_any)
                if item in by_id
                and by_id[item].status != "planned"
                and profile.identifier in by_id[item].compatible_profiles
            ]
            needed += alternatives[:1]
        for item in needed:
            if item not in chosen and item not in profile.default_components:
                chosen.append(item)
                pending.append(item)
    return tuple(chosen)


def _render_profile(
    root: Path,
    profile: Profile,
    dependencies: tuple[str, ...],
    known_components: Sequence[Component],
    *,
    lifecycle: bool,
    forbid: Sequence[str],
    runner: Runner,
    scratch: Path,
    problems: list[PackProblem],
) -> ProfileReport:
    """Render a profile with its defaults and with each optional component, and check each one.

    Each optional component renders with the components it needs (see ``_variant``). The
    lifecycle commands of every rendering run when ``lifecycle`` is set. The profile passes
    lifecycle only when every rendering rendered and every command succeeded.
    """
    package = CHECK_PROJECT.replace("-", "_")
    by_id = {component.identifier: component for component in known_components}
    variants: list[tuple[str, ...]] = [()]
    for item in profile.optional_components:
        # A planned component cannot be selected yet, so it has no render to check.
        if item in by_id and by_id[item].status == "planned":
            continue
        variant = _variant(profile, by_id, item)
        planned = [name for name in variant if name in by_id and by_id[name].status == "planned"]
        if planned:
            _warning(
                problems,
                "component",
                f"Component '{item}' requires '{planned[0]}', which is planned, so '{item}' cannot "
                "be selected yet; mark it planned too, or drop the requirement.",
                profile=profile.identifier,
            )
            continue
        variants.append(variant)
    outcomes: list[bool] = []
    agent_ready = False
    for index, components in enumerate(variants):
        output = scratch / f"{profile.identifier}-{index}"
        output.mkdir()
        label = " + ".join(components) if components else "defaults"
        try:
            result = render(
                RenderRequest(
                    profile_id=profile.identifier,
                    project_name=CHECK_PROJECT,
                    output_dir=output,
                    no_input=True,
                    template=str(root),
                    components=components,
                )
            )
        except Exception as error:  # Copier and Jinja raise many types; a broken pack is a finding.
            _error(
                problems,
                "render",
                f"Rendering {label} failed: {error}{_render_hint(str(error))}",
                profile=profile.identifier,
            )
            outcomes.append(False)
            continue
        project = result.project_path
        commands = result.resolution.lifecycle_commands
        _agent_config_problems(project, profile.identifier, problems)
        if not components:
            agent_ready = _agent_ready(project, profile.identifier, commands, package, problems)
        if forbid:
            _forbidden_text(project, forbid, profile.identifier, problems)
        if lifecycle:
            outcomes.append(
                _run_lifecycle(
                    commands,
                    project,
                    package,
                    profile.identifier,
                    runner,
                    output / "home",
                    problems,
                )
            )
    state: LifecycleState = "not-run"
    if lifecycle:
        state = "passed" if outcomes and all(outcomes) else "failed"
    return ProfileReport(
        id=profile.identifier,
        name=profile.name,
        description=profile.description,
        kind=profile.kind,
        supported_python=profile.supported_python,
        dependencies=dependencies,
        security_posture=profile.security_posture,
        lifecycle=state,
        agent_ready=agent_ready,
    )


def _unrendered_report(profile: Profile, dependencies: tuple[str, ...]) -> ProfileReport:
    """Return a profile's facts when it was not rendered: nothing ran, nothing was checked."""
    return ProfileReport(
        id=profile.identifier,
        name=profile.name,
        description=profile.description,
        kind=profile.kind,
        supported_python=profile.supported_python,
        dependencies=dependencies,
        security_posture=profile.security_posture,
        lifecycle="not-run",
        agent_ready=False,
    )


def check_pack(
    root: Path | str,
    *,
    lifecycle: bool = False,
    forbid: Sequence[str] = (),
    runner: Runner = run_program,
    latest_version: Callable[[str], str] | None = None,
) -> PackReport:
    """Check the template pack in ``root`` and report every problem it has.

    Problems are returned, not raised: a broken manifest, profile, or component is an error in
    the report, and the other checks still run. Rendering is skipped when the pack has an error
    that would stop Copier from rendering it, and the report says so.

    ``lifecycle`` renders each profile and runs its lifecycle commands through ``runner``, which
    runs the pack's code. ``forbid`` lists texts that must not appear in any rendered path or
    file. ``runner`` receives the command, the project directory, and the environment.

    ``latest_version`` maps a dependency name to its newest release, such as
    ``pytemplate.outdated.pypi_latest_version``. When given, each declared dependency whose lower
    bound is a major version or more behind that release gets a warning. Nothing is read unless
    it is given, so the default check stays offline; a failed read is a warning, not a refusal.

    Raises ``PackError`` only when ``root`` is not a directory or a ``forbid`` text is empty.
    """
    pack_root = Path(root).expanduser().resolve()
    if not pack_root.is_dir():
        raise PackError(f"Template pack directory does not exist: {pack_root}")
    if any(not text for text in forbid):
        raise PackError("A --forbid text must not be empty.")

    problems: list[PackProblem] = []
    data = _manifest(pack_root, problems)
    _tree_problems(pack_root, problems)
    _settings_problems(pack_root, problems)
    questions, profiles, components = _catalog(pack_root, problems)
    _reference_problems(profiles, components, problems)
    _component_choice_problem(questions, components, problems)
    _lifecycle_problems(profiles, components, problems)
    if latest_version is not None:
        _outdated_problems(profiles, components, latest_version, problems)
    if not any((pack_root / name).is_file() for name in LICENSE_FILES):
        _warning(
            problems,
            "license",
            "The pack has no license file (" + ", ".join(LICENSE_FILES) + "); "
            "the hub requires one for a listing.",
        )

    dependencies = {
        profile.identifier: _dependency_names(profile, problems) for profile in profiles
    }
    blocked = any(
        problem.severity == "error" and problem.code not in _NON_BLOCKING_CODES
        for problem in problems
    )
    profile_reports: list[ProfileReport] = []
    if blocked:
        if profiles:
            _warning(
                problems,
                "render-skipped",
                "Rendering was skipped because of the errors above, so the rendered checks "
                "(agent-ready, forbidden text, lifecycle) did not run. Fix them and check again.",
            )
        profile_reports = [
            _unrendered_report(profile, dependencies[profile.identifier]) for profile in profiles
        ]
    else:
        with tempfile.TemporaryDirectory(prefix="pytemplate-pack-check-") as scratch:
            for profile in profiles:
                profile_reports.append(
                    _render_profile(
                        pack_root,
                        profile,
                        dependencies[profile.identifier],
                        components,
                        lifecycle=lifecycle,
                        forbid=forbid,
                        runner=runner,
                        scratch=Path(scratch),
                        problems=problems,
                    )
                )
    try:
        categories = _categories(data)
        keywords = _keywords(data)
    except PackError:
        categories, keywords = (), ()  # Already reported by the manifest check.
    return PackReport(
        pack_id=_text(data, "id"),
        pack_version=_text(data, "version"),
        name=_text(data, "name"),
        description=_text(data, "description"),
        categories=categories,
        keywords=keywords,
        profiles=tuple(sorted(profile_reports, key=lambda item: item.id)),
        problems=tuple(problems),
    )


def _text(data: Mapping[str, Any], key: str) -> str:
    """Return a manifest string, or an empty string when the manifest does not hold one."""
    value = data.get(key)
    return value if isinstance(value, str) else ""
