"""Start a template pack: a minimal one, a standalone bundled profile, or an editable copy.

``init_pack`` writes a new pack folder and never runs code from its source. A pack source is read
through ``open_catalog``, so a source that is not a pack, or has symbolic links or code-running
Copier settings, is refused before anything is copied. A hub source is fetched by its pins.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from pytemplate import __version__
from pytemplate.errors import PackError
from pytemplate.hub import HubError, lookup_hub, parse_spec
from pytemplate.packs import PACK_FILE, is_git_source, open_catalog, read_pack_manifest
from pytemplate.profiles import bundled_catalog

__all__ = [
    "BUNDLED_PREFIX",
    "PACK_ID",
    "PACK_VERSION",
    "InitReport",
    "check_destination",
    "init_pack",
    "pack_id_for",
    "staged_pack",
]

BUNDLED_PREFIX = "bundled:"
PACK_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PACK_VERSION = "0.1.0"
_LICENSE = "LICENSE"
_EXCLUDED_NAMES = frozenset({"__pycache__", ".git"})
_MINIMAL_PROFILE = "starter"
_PROJECT_NAME_VALIDATOR = (
    "{% if not (project_name | regex_search('^[a-z][a-z0-9]*(-[a-z0-9]+)*$')) %}"
    "Use a lowercase slug beginning with a letter.{% endif %}"
)


@dataclass(frozen=True)
class InitReport:
    """What ``init_pack`` wrote: the folder, its pack id, what it came from, and its files."""

    path: str
    pack_id: str
    origin: str
    files: tuple[str, ...]
    source: str | None = None


def check_destination(dest: Path | str) -> Path:
    """Return the absolute destination; refuse one that exists and is not an empty folder."""
    path = Path(dest).expanduser().resolve()
    if path.exists():
        if not path.is_dir():
            raise PackError(f"{path} exists and is not a folder; choose a new folder name.")
        if any(path.iterdir()):
            raise PackError(
                f"{path} is not empty; choose a new folder name, or an empty folder, "
                "so nothing is overwritten."
            )
    return path


def pack_id_for(path: Path) -> str:
    """Return the pack id for a folder: its name, which must be a lowercase slug."""
    if not PACK_ID.match(path.name):
        raise PackError(
            f"The folder name '{path.name}' cannot be a pack id. Use lowercase letters, digits, "
            "and hyphens, for example my-pack."
        )
    return path.name


@contextmanager
def staged_pack(path: Path) -> Iterator[Path]:
    """Yield an empty folder to fill; it becomes ``path`` only when filling succeeds.

    Nothing appears at ``path`` after a failure, so a half-written pack is never left behind.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{path.name}.", dir=path.parent))
    work = staging / "pack"
    work.mkdir()
    try:
        yield work
        if path.exists():
            path.rmdir()  # checked to be empty before anything was written
        os.replace(work, path)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def init_pack(dest: Path | str, source: str | None = None) -> InitReport:
    """Create a pack at ``dest`` from nothing, a bundled profile, or another pack.

    ``source`` is None (a minimal pack with no LICENSE: the author chooses one),
    ``bundled:PROFILE`` (that profile as a standalone pack under pytemplate-uv's MIT license),
    ``OWNER/PACK[@TAG]`` (fetched by its pytemplate-hub pins), or a local pack directory or git
    URL (an editable copy whose LICENSE is kept). Raises ``PackError`` or ``HubError`` (both
    ``RequestError``) with the reason; nothing is written in that case.
    """
    path = check_destination(dest)
    pack_id = pack_id_for(path)
    if source is None:
        return _write_minimal(path, pack_id)
    if source.startswith(BUNDLED_PREFIX):
        return _write_bundled(path, pack_id, source.removeprefix(BUNDLED_PREFIX), source)
    return _write_from_pack(path, pack_id, source)


# --- Minimal pack -----------------------------------------------------------------------------


def _toml_string(value: str) -> str:
    """Return ``value`` as a TOML basic string; JSON's string escapes are valid TOML."""
    return json.dumps(value, ensure_ascii=False)


def _toml_list(values: Sequence[str]) -> str:
    return "[" + ", ".join(_toml_string(value) for value in values) + "]"


def _manifest_text(
    pack_id: str,
    description: str,
    categories: Sequence[str] = (),
    keywords: Sequence[str] = (),
) -> str:
    """Return a ``pytemplate-pack.toml`` for a new pack, version 0.1.0."""
    lines = [
        "contract = 1",
        f"id = {_toml_string(pack_id)}",
        f"name = {_toml_string(pack_id)}",
        f"description = {_toml_string(description)}",
        f"version = {_toml_string(PACK_VERSION)}",
    ]
    if categories:
        lines.append(f"categories = {_toml_list(categories)}")
    if keywords:
        lines.append(f"keywords = {_toml_list(keywords)}")
    return "\n".join(lines) + "\n"


def _write_files(path: Path, files: dict[str, str]) -> tuple[str, ...]:
    """Write text files into a staged pack at ``path`` and return their sorted relative names."""
    with staged_pack(path) as work:
        for relative, text in files.items():
            _write_text(work / relative, text)
    return tuple(sorted(files))


def _write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def _write_minimal(path: Path, pack_id: str) -> InitReport:
    files = _minimal_files(pack_id)
    written = _write_files(path, files)
    return InitReport(path=str(path), pack_id=pack_id, origin="minimal pack", files=written)


def _minimal_files(pack_id: str) -> dict[str, str]:
    """Return the files of a minimal pack: one profile, a tiny package, a test, and guidance."""
    profile = _MINIMAL_PROFILE
    template = f"{profile}/template"
    return {
        PACK_FILE: _manifest_text(pack_id, "A small Python package made from a pytemplate pack."),
        "README.md": (
            f"# {pack_id}\n\n"
            "A template pack made with `pytemplate pack init`. Check it with:\n\n"
            "    uvx pytemplate-uv@latest pack check .\n\n"
            "Render a project from it with `uvx pytemplate-uv@latest create NAME "
            f"--template . -p {profile} -y`.\n"
        ),
        "copier.yml": (
            '_subdirectory: "{{ profile }}/template"\n'
            "_templates_suffix: .jinja\n"
            "--- !include questions.yml\n"
        ),
        "questions.yml": (
            "# Settings and questions of this pack. Add questions rather than renaming them, so\n"
            "# request files that answer by name keep working.\n"
            "profile:\n"
            "  type: str\n"
            "  help: Project profile\n"
            "  choices:\n"
            f"    - {profile}\n"
            "project_name:\n"
            "  type: str\n"
            "  help: Lowercase project slug\n"
            f'  validator: "{_PROJECT_NAME_VALIDATOR}"\n'
            "package_name:\n"
            "  type: str\n"
            "  help: Importable Python package name\n"
            "  default: \"{{ project_name | lower | replace('-', '_') }}\"\n"
            "description:\n"
            "  type: str\n"
            "  help: One-line project description\n"
            "  default: A small Python package\n"
        ),
        f"{profile}/profile.toml": (
            "contract = 1\n"
            f'id = "{profile}"\n'
            'name = "Starter package"\n'
            'description = "A small Python package with one function and a test."\n'
            'version = "1"\n'
            'kind = "library"\n'
            'status = "experimental"\n'
            'questions = ["description"]\n'
            'lifecycle_commands = ["uv sync", "uv run pytest"]\n'
            "dependencies = []\n"
        ),
        f"{template}/pyproject.toml.jinja": (
            "[project]\n"
            'name = "{{ project_name }}"\n'
            'version = "0.1.0"\n'
            'description = "{{ description }}"\n'
            'requires-python = ">=3.11"\n'
            "dependencies = []\n"
            "\n"
            "[dependency-groups]\n"
            'dev = ["pytest>=8.0"]\n'
            "\n"
            "[tool.pytest.ini_options]\n"
            'testpaths = ["tests"]\n'
            'pythonpath = ["."]\n'
        ),
        f"{template}/README.md.jinja": "# {{ project_name }}\n\n{{ description }}\n",
        f"{template}/.gitignore": ".venv/\n__pycache__/\n.pytest_cache/\n",
        f"{template}/AGENTS.md.jinja": (
            "# AGENTS.md\n\n"
            "Guidance for AI coding agents working in {{ project_name }}.\n\n"
            "## Lifecycle commands\n\n"
            "- `uv sync`: create or update the environment.\n"
            "- `uv run pytest`: run the tests.\n"
        ),
        f"{template}/CLAUDE.md": "@AGENTS.md\n",
        f"{template}/{{{{ package_name }}}}/__init__.py.jinja": '"""{{ description }}."""\n',
        f"{template}/{{{{ package_name }}}}/core.py": (
            "def add(first: int, second: int) -> int:\n"
            '    """Return the sum of two integers."""\n'
            "    return first + second\n"
        ),
        f"{template}/tests/test_core.py.jinja": (
            "from {{ package_name }}.core import add\n"
            "\n"
            "\n"
            "def test_add() -> None:\n"
            "    assert add(2, 3) == 5\n"
        ),
        f"{template}/{{{{ _copier_conf.answers_file }}}}.jinja": (
            "{{ _copier_answers|to_nice_yaml -}}\n"
        ),
    }


# --- Standalone copy of a bundled profile -----------------------------------------------------


def _write_bundled(path: Path, pack_id: str, profile_id: str, source: str) -> InitReport:
    """Write a standalone pack: one bundled profile, the shared questions, and its components."""
    catalog = bundled_catalog()
    profile = catalog.profile(profile_id)
    accepted = (*profile.default_components, *profile.optional_components)
    package = resources.files("pytemplate")
    templates = package.joinpath("templates")
    questions = _set_choices(_read(templates / "questions.yml"), "profile", [profile.identifier])
    questions = _set_choices(questions, "components", sorted(accepted))
    with staged_pack(path) as work:
        _write_text(work / PACK_FILE, _manifest_text(pack_id, profile.description))
        _write_text(work / "copier.yml", _read(templates / "copier.yml"))
        _write_text(work / "questions.yml", questions)
        _copy_tree(templates / profile.identifier, work / profile.identifier)
        for identifier in accepted:
            component = _read(package / "components" / f"{identifier}.toml")
            _write_text(
                work / "components" / f"{identifier}.toml",
                _compatible_with(component, profile.identifier),
            )
        _write_text(
            work / "README.md",
            f"# {pack_id}\n\n"
            f"Adapted from pytemplate-uv {__version__}, bundled profile "
            f"`{profile.identifier}`, which is MIT licensed (see LICENSE).\n",
        )
        _write_bytes(work / _LICENSE, (package / _LICENSE).read_bytes())
        files = tuple(sorted(_relative_files(work)))
    return InitReport(
        path=str(path),
        pack_id=pack_id,
        origin=f"bundled profile {profile.identifier}",
        files=files,
        source=source,
    )


def _read(resource: Traversable) -> str:
    return resource.read_text(encoding="utf-8")


def _write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _copy_tree(source: Traversable, target: Path) -> None:
    """Copy a bundled directory's files as bytes, leaving out Python caches."""
    target.mkdir(parents=True, exist_ok=True)
    for entry in sorted(source.iterdir(), key=lambda item: item.name):
        if entry.name in _EXCLUDED_NAMES or entry.name.endswith(".pyc"):
            continue
        if entry.is_dir():
            _copy_tree(entry, target / entry.name)
        else:
            _write_bytes(target / entry.name, entry.read_bytes())


def _relative_files(root: Path) -> list[str]:
    return [
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and not any(part in _EXCLUDED_NAMES for part in path.parts)
    ]


def _set_choices(text: str, question: str, values: Sequence[str]) -> str:
    """Replace the ``choices`` list of one top-level question in questions.yml, keeping the rest."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.rstrip() == f"{question}:"), None)
    if start is None:
        raise PackError(f"questions.yml has no '{question}' question to set its choices.")
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith(" ")):
        end += 1
    block = lines[start:end]
    at = next((i for i, line in enumerate(block) if line.rstrip() == "  choices:"), None)
    if at is None:
        raise PackError(f"questions.yml's '{question}' question has no choices to set.")
    stop = at + 1
    while stop < len(block) and block[stop].startswith("    - "):
        stop += 1
    if values:
        block = [*block[: at + 1], *(f"    - {value}\n" for value in values), *block[stop:]]
    else:
        block = [*block[:at], "  choices: []\n", *block[stop:]]
    return "".join([*lines[:start], *block, *lines[end:]])


def _compatible_with(component: str, profile_id: str) -> str:
    """Narrow a component's ``compatible_profiles`` to the one profile this pack contains."""
    updated, count = re.subn(
        r"^compatible_profiles\s*=.*$",
        f'compatible_profiles = ["{profile_id}"]',
        component,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise PackError(
            f"A bundled component has no single compatible_profiles line to narrow to {profile_id}."
        )
    return updated


# --- Editable copy of another pack ------------------------------------------------------------


def _write_from_pack(path: Path, pack_id: str, source: str) -> InitReport:
    """Write an editable copy of a pack: a local directory, a git URL, or a listed hub pack."""
    if is_git_source(source):
        with open_catalog(source) as (_, template_source, root):
            origin = f"Adapted from {source} (commit {template_source.commit})."
            return _copy_pack(path, pack_id, root, source, origin)
    local = Path(source).expanduser()
    if local.is_dir():
        with open_catalog(source) as (_, _, root):
            origin = f"Adapted from {local.resolve()}."
            return _copy_pack(path, pack_id, root, str(local.resolve()), origin)
    try:
        parse_spec(source)
    except HubError as error:
        raise PackError(
            f"'{source}' is not bundled:PROFILE, a pack directory, a git URL, or a pack listed on "
            "pytemplate-hub as OWNER/PACK[@TAG]. Check the spelling."
        ) from error
    pin = lookup_hub(source)
    with open_catalog(pin.location, pin.tag, commit=pin.commit, digest=pin.digest) as (_, _, root):
        origin = f"Adapted from {pin.pack} {pin.tag} (commit {pin.commit})."
        return _copy_pack(path, pack_id, root, source, origin)


def _copy_pack(path: Path, pack_id: str, root: Path, source: str, origin: str) -> InitReport:
    """Copy a checked pack, keep its license, reset its identity, and record where it came from."""
    manifest = read_pack_manifest(root)
    with staged_pack(path) as work:
        for file in sorted(root.rglob("*")):
            relative = file.relative_to(root)
            if file.is_dir() or any(part in _EXCLUDED_NAMES for part in relative.parts):
                continue
            _write_bytes(work / relative, file.read_bytes())
        _write_text(
            work / PACK_FILE,
            _manifest_text(pack_id, manifest.description, manifest.categories, manifest.keywords),
        )
        readme = work / "README.md"
        if readme.is_file():
            text = readme.read_text(encoding="utf-8").rstrip("\n")
            _write_text(readme, f"{text}\n\n{origin}\n")
        else:
            _write_text(readme, f"# {pack_id}\n\n{origin}\n")
        files = tuple(sorted(_relative_files(work)))
    return InitReport(path=str(path), pack_id=pack_id, origin=source, files=files, source=source)
