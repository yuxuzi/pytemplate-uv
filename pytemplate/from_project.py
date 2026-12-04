"""Turn a git-tracked project into a one-profile template pack (``pack from-project``).

The project is read, never run: only ``git ls-files`` and ``git rev-parse`` are started, in the
project folder, with fsmonitor disabled. Each tracked file is copied when it is safe to publish,
with the project name and the package name replaced by Copier variables. A file is written with
``.jinja`` only when its text changed (or was already ``.jinja``), and any template syntax it
already had is escaped in ``{% raw %}`` blocks. The report says what was copied, left out, and
replaced, and warns about text that looks like a secret; it goes to stdout, never into the pack.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import tomllib
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from pytemplate.errors import PackError
from pytemplate.outdated import requirement_name
from pytemplate.pack_init import check_destination, pack_id_for, staged_pack
from pytemplate.packs import _run_git

__all__ = [
    "DEFAULT_LIFECYCLE",
    "CopiedFile",
    "FromProjectReport",
    "LeftOut",
    "SecretFinding",
    "SkippedCommand",
    "from_project",
    "report_lines",
]

DEFAULT_LIFECYCLE: tuple[str, ...] = ("uv sync", "uv run pytest")
# Copier writes the answers file only when the template provides it, as pytemplate requires.
ANSWERS_TEMPLATE = "{{ _copier_conf.answers_file }}.jinja"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PACKAGE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DELIMITERS = ("{{", "{%", "{#")
# A shared project and package name is the package after `from` or `import`, or before `.x`/`:x`.
_IMPORT_BEFORE = re.compile(r"\b(?:from|import)\s+$")
_MODULE_AFTER = re.compile(r"[.:][A-Za-z_]")
# Splits a file name around template delimiters, keeping them, so each can be escaped.
_DELIMITER_SPLIT = re.compile(r"(\{\{|\{%|\{#)")
_EXCLUDED_FOLDERS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        ".tox",
        ".nox",
        "htmlcov",
        "build",
        "dist",
        "node_modules",
    }
)
_COMPILED_SUFFIXES = (".pyc", ".pyo")
# Tools keep passwords and tokens in these files.
_CREDENTIAL_FILES = frozenset({".pypirc", ".netrc", ".npmrc"})
_KEY_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks")
# The default names ssh-keygen gives a private key; the matching `.pub` files are public.
_SSH_KEY_NAME = re.compile(r"^id_(rsa|dsa|ecdsa|ed25519)(_sk)?$")
_SERVICE_PACKAGES = frozenset({"fastapi", "flask", "django", "starlette", "litestar", "aiohttp"})
# Shell control words are part of a script, not commands, so they are not reported.
_SHELL_KEYWORDS = frozenset(
    {"if", "then", "else", "elif", "fi", "for", "while", "do", "done", "case", "esac"}
)
_SHELL_OPENERS = frozenset({"if", "for", "while", "until", "case"})
_SHELL_CLOSERS = frozenset({"fi", "done", "esac"})
_LIFECYCLE_WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
_MAKEFILES = frozenset({"Makefile", "makefile", "GNUmakefile"})
# uv subcommands that publish or change the installed uv: a pack check must never run them.
_NOT_CHECKS = frozenset({"publish", "self"})
_SHELL_OPERATORS = frozenset({"&&", "||", ";", "|", ">", ">>", "<", "&"})
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("GitHub token (ghp_, gho_, ghu_, ghs_, ghr_)", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("GitHub fine-grained token (github_pat_)", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("API key (sk-)", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("AWS access key ID (AKIA)", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token (xox-)", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
)


@dataclass(frozen=True)
class CopiedFile:
    """One file written into the pack, and what was done to it."""

    source: str
    target: str
    templated: bool
    replacements: int
    project_name_replacements: int
    package_name_replacements: int
    escaped: bool
    renamed: bool
    notebook_outputs_cleared: bool = False


@dataclass(frozen=True)
class LeftOut:
    """A tracked file that was not copied, and why."""

    source: str
    reason: str


@dataclass(frozen=True)
class SecretFinding:
    """Text that looks like a secret. Only its file, line, and kind are recorded, never the text."""

    source: str
    line: int
    kind: str


@dataclass(frozen=True)
class SkippedCommand:
    """A command found in the project's own checks that was not kept as a lifecycle command."""

    source: str
    command: str
    reason: str


@dataclass(frozen=True)
class FromProjectReport:
    """What ``from_project`` did: the pack it wrote, its files, replacements, and warnings."""

    source: str
    path: str
    pack_id: str
    project_name: str
    package_name: str
    kind: str
    project_name_replacements: int
    package_name_replacements: int
    copied: tuple[CopiedFile, ...]
    left_out: tuple[LeftOut, ...]
    secrets: tuple[SecretFinding, ...]
    lifecycle_commands: tuple[str, ...]
    skipped_commands: tuple[SkippedCommand, ...]
    warnings: tuple[str, ...] = field(default=())

    def to_dict(self) -> dict[str, Any]:
        """Return the report as plain data, for ``--json``."""
        return asdict(self)


class _LeftOutError(Exception):
    """Raised inside one file's copy to leave the file out, with the reason."""


class _Names:
    """The project name and package name, and how to replace them as whole words."""

    def __init__(self, project_name: str, package_name: str) -> None:
        self.project_name = project_name
        self.package_name = package_name
        words = sorted({project_name, package_name}, key=len, reverse=True)
        alternatives = "|".join(re.escape(word) for word in words)
        self.pattern = re.compile(rf"(?<![A-Za-z0-9_-])(?:{alternatives})(?![A-Za-z0-9_-])")
        self.name_pattern = re.compile(
            rf"(?<![A-Za-z0-9_-]){re.escape(project_name)}(?![A-Za-z0-9_-])"
        )

    def variable(self, word: str, text: str = "", start: int = 0, *, python: bool = False) -> str:
        """Return the Copier expression for a name matched at ``text[start:]``.

        When the project and package share one name (a project called ``widget`` with the package
        ``widget``), the context decides: Python files, imports, and dotted or ``module:attr``
        references are the package; anything else, such as prose or ``name =``, is the project.
        """
        if word != self.project_name:
            return "{{ package_name }}"
        if self.project_name != self.package_name:
            return "{{ project_name }}"
        end = start + len(word)
        if python or _IMPORT_BEFORE.search(text[:start]) or _MODULE_AFTER.match(text, end):
            return "{{ package_name }}"
        return "{{ project_name }}"

    def path(self, relative: str) -> str:
        """Return a tracked path with its names replaced and any template syntax escaped."""
        parts = []
        for segment in relative.split("/"):
            pieces = _DELIMITER_SPLIT.split(segment)
            parts.append(
                "".join(
                    f"{{{{ '{piece}' }}}}"
                    if piece in _DELIMITERS
                    else self.pattern.sub(
                        lambda match: self.variable(match.group(0), python=True), piece
                    )
                    for piece in pieces
                )
            )
        return "/".join(parts)


def _git(source: Path, args: Iterable[str]) -> str:
    """Run one read-only git command in ``source``, with fsmonitor disabled."""
    git = shutil.which("git")
    if git is None:
        raise PackError("git is required for pack from-project; install git.")
    completed = _run_git(
        git,
        ["-c", "core.fsmonitor=false", *args],
        location=str(source),
        cwd=source,
    )
    if completed.returncode != 0:
        raise PackError(
            f"Could not read the git repository at {source}: {completed.stderr.strip()}"
        )
    return completed.stdout


def _tracked_files(source: Path) -> list[str]:
    """Return the files git tracks under ``source``, or refuse a folder that is not a work tree."""
    if not source.is_dir():
        raise PackError(f"Project folder does not exist: {source}")
    if shutil.which("git") is None:
        raise PackError("git is required for pack from-project; install git.")
    try:
        inside = _git(source, ["rev-parse", "--is-inside-work-tree"]).strip()
    except PackError as error:
        raise PackError(
            f"{source} is not a git repository. Run git init and commit the files to copy, "
            "so only tracked files are copied."
        ) from error
    if inside != "true":
        raise PackError(f"{source} is not a git work tree; only tracked files can be copied.")
    listing = _git(source, ["ls-files", "-z"])
    return sorted(item for item in listing.split("\0") if item)


def _excluded(relative: str) -> str | None:
    """Return why a tracked path is never copied, or None when it may be."""
    parts = relative.split("/")
    name = parts[-1]
    if (name.startswith(".env") or name.endswith(".env")) and name != ".env.example":
        return "an environment file, which may hold secrets (only .env.example is copied)"
    if name in _CREDENTIAL_FILES:
        return "a credentials file for a package index or host, which is never copied"
    if _SSH_KEY_NAME.match(name):
        return "a possible private SSH key, which is never copied"
    if name.endswith(_KEY_SUFFIXES):
        return "private key or certificate"
    if name.endswith(_COMPILED_SUFFIXES):
        return "build or cache output"
    if name == "uv.lock":
        return "the lock file; the pack resolves dependencies when a project is created"
    if name == ".DS_Store":
        return "operating-system metadata"
    if any(part in _EXCLUDED_FOLDERS or part.endswith(".egg-info") for part in parts[:-1]):
        return "build or cache output"
    return None


def _clean_notebook(raw: bytes) -> bytes:
    """Return a notebook with every output, execution count, and widget state removed."""
    try:
        notebook = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise _LeftOutError(
            f"not valid notebook JSON, so its outputs cannot be cleared ({error})"
        ) from error
    cells = notebook.get("cells") if isinstance(notebook, dict) else None
    if not isinstance(cells, list):
        raise _LeftOutError("not a notebook (it has no cells), so it is left out")
    for cell in cells:
        if isinstance(cell, dict) and cell.get("cell_type") == "code":
            cell["outputs"] = []
            cell["execution_count"] = None
    metadata = notebook.get("metadata")
    if isinstance(metadata, dict):
        metadata.pop("widgets", None)
    return (json.dumps(notebook, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def _scan_secrets(relative: str, text: str, findings: list[SecretFinding]) -> None:
    """Record each line of ``text`` that looks like a secret; the text itself is not kept."""
    for kind, pattern in _SECRET_PATTERNS:
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            finding = SecretFinding(source=relative, line=line, kind=kind)
            if finding not in findings:
                findings.append(finding)


def _escape(piece: str) -> str:
    """Return literal text that Copier will output unchanged, even when it holds template syntax."""
    if not any(delimiter in piece for delimiter in _DELIMITERS):
        return piece
    if "endraw" in piece:  # a raw block would end early, so escape each delimiter as a string
        return re.sub(r"\{\{|\{%|\{#", lambda match: "{{ '" + match.group(0) + "' }}", piece)
    return "{% raw %}" + piece + "{% endraw %}"


def _render_body(
    text: str, names: _Names, matches: list[re.Match[str]], *, python: bool = False
) -> str:
    """Return a file's text with each name replaced by its variable and the rest escaped."""
    pieces: list[str] = []
    cursor = 0
    for match in matches:
        pieces.append(_escape(text[cursor : match.start()]))
        pieces.append(names.variable(match.group(0), text, match.start(), python=python))
        cursor = match.end()
    pieces.append(_escape(text[cursor:]))
    return "".join(pieces)


def _copy_one(
    relative: str,
    source: Path,
    names: _Names,
    template: Path,
    secrets: list[SecretFinding],
    warnings: list[str],
    targets: set[str],
) -> CopiedFile:
    """Copy one tracked file into the template, or raise ``_LeftOutError`` with the reason."""
    data = source.read_bytes()
    cleared = False
    if relative.endswith(".ipynb"):
        data = _clean_notebook(data)
        cleared = True
    target = names.path(relative)
    try:
        text = data.decode("utf-8") if b"\0" not in data else None
    except UnicodeDecodeError:
        text = None
    if text is None:
        if names.pattern.search(data.decode("latin-1")):
            raise _LeftOutError("a binary file that contains the project name, so it is left out")
        placed = _place(template, target, data, targets, relative, renamed=target != relative)
        return CopiedFile(
            source=placed.source,
            target=placed.target,
            templated=False,
            replacements=0,
            project_name_replacements=0,
            package_name_replacements=0,
            escaped=False,
            renamed=placed.renamed,
        )

    _scan_secrets(relative, text, secrets)
    matches = list(names.pattern.finditer(text))
    templated = bool(matches) or relative.endswith(".jinja")
    python = relative.endswith((".py", ".pyi"))
    body = _render_body(text, names, matches, python=python) if templated else text
    chosen = [names.variable(m.group(0), text, m.start(), python=python) for m in matches]
    escaped = templated and any(delimiter in text for delimiter in _DELIMITERS)
    path_matches = list(names.pattern.finditer(relative))
    for name in dict.fromkeys((names.project_name, names.package_name)):
        if _leftover(text, name, matches):
            warnings.append(
                f"{relative}: '{name}' appears inside a longer word, so it is not "
                "replaced. Edit it, or pack check --forbid will refuse the pack."
            )
        if _leftover(relative, name, path_matches):
            warnings.append(f"{relative}: '{name}' is in the file name, inside a word.")
    final = target + ".jinja" if templated else target
    copied = _place(
        template,
        final,
        body.encode("utf-8"),
        targets,
        relative,
        renamed=target != relative,
    )
    return CopiedFile(
        source=copied.source,
        target=copied.target,
        templated=templated,
        replacements=len(matches),
        project_name_replacements=chosen.count("{{ project_name }}"),
        package_name_replacements=chosen.count("{{ package_name }}"),
        escaped=escaped,
        renamed=copied.renamed,
        notebook_outputs_cleared=cleared,
    )


def _place(
    template: Path,
    target: str,
    data: bytes,
    targets: set[str],
    relative: str,
    *,
    renamed: bool,
) -> CopiedFile:
    if target in targets:
        raise _LeftOutError(f"it would overwrite {target}, which another file produces")
    targets.add(target)
    destination = template / target
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return CopiedFile(
        source=relative,
        target=target,
        templated=False,
        replacements=0,
        project_name_replacements=0,
        package_name_replacements=0,
        escaped=False,
        renamed=renamed,
    )


def _leftover(text: str, name: str, matches: list[re.Match[str]]) -> bool:
    """Return whether ``name`` occurs in ``text`` somewhere the whole-word rule did not replace."""
    covered = [(match.start(), match.end()) for match in matches]
    for found in re.finditer(re.escape(name), text):
        if not any(start <= found.start() < end for start, end in covered):
            return True
    return False


def _toml_string(value: str) -> str:
    """Return ``value`` as a TOML basic string; JSON's string escapes are valid TOML."""
    return json.dumps(value, ensure_ascii=False)


def _read_toml(source: Path) -> dict[str, Any] | None:
    path = source / "pyproject.toml"
    if not path.is_file():
        return None
    try:
        data: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    return data


def _command_texts(value: object) -> list[str]:
    """Return the command strings of one ``scripts`` or ``tasks`` entry (string, list, or table)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    if isinstance(value, dict):
        for key in ("cmd", "shell"):
            if isinstance(value.get(key), str):
                return [str(value[key])]
    return []


def _pyproject_commands(data: dict[str, Any] | None) -> list[str]:
    """Return every command under a ``scripts`` or ``tasks`` table in ``[tool.*]``."""
    found: list[str] = []

    def walk(node: object) -> None:
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key in ("scripts", "tasks") and isinstance(value, dict):
                for command in value.values():
                    found.extend(_command_texts(command))
            else:
                walk(value)

    if data is not None:
        walk(data.get("tool", {}))
    return found


def _workflow_commands(text: str) -> tuple[list[str], list[tuple[str, str]]] | None:
    """Return a CI workflow's ``run:`` commands and the ones left out with reasons, or None.

    A CI workflow runs on ``push`` (other than a push of tags only) or ``pull_request``; a
    scheduled, manual, or release workflow deploys or publishes rather than checks, and gives None.
    Within a CI workflow, a job with an ``environment`` deploys, and a job or step with an ``if``
    runs only sometimes, so their commands are left out, as are commands inside a shell ``if`` or
    loop. Lines continued with a backslash are joined.
    """
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        return [], []
    # YAML 1.1 reads the bare key `on` as the boolean True.
    triggers = data.get("on", data.get(True))
    names = [triggers] if isinstance(triggers, str) else list(triggers or [])
    push = triggers.get("push") if isinstance(triggers, dict) else None
    if isinstance(push, dict) and "tags" in push and "branches" not in push:
        names.remove("push")
    if not {"push", "pull_request"} & set(names):
        return None
    found: list[str] = []
    left_out: list[tuple[str, str]] = []
    jobs = data.get("jobs")
    for job in jobs.values() if isinstance(jobs, dict) else []:
        if not isinstance(job, dict):
            continue
        job_reason = (
            "its CI job deploys to an environment"
            if "environment" in job
            else "its CI job runs only when a condition holds"
            if "if" in job
            else None
        )
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else []:
            if not (isinstance(step, dict) and isinstance(step.get("run"), str)):
                continue
            reason = job_reason or (
                "its CI step runs only when a condition holds" if "if" in step else None
            )
            for line, conditional in _script_commands(str(step["run"])):
                if reason or conditional:
                    left_out.append(
                        (line, reason or "it runs only under a shell condition or loop")
                    )
                else:
                    found.append(line)
    return found, left_out


def _script_commands(script: str) -> list[tuple[str, bool]]:
    """Return a shell script's commands, each with whether it is inside an ``if``, loop, or case.

    Blank lines, comments, and the shell's own control words are left out.
    """
    commands: list[tuple[str, bool]] = []
    depth = 0
    for line in _joined_lines(script):
        words = line.replace(";", " ; ").split()
        if not words or words[0].startswith("#"):
            continue
        inside = depth > 0
        depth = max(
            0,
            depth
            + sum(word in _SHELL_OPENERS for word in words)
            - sum(word in _SHELL_CLOSERS for word in words),
        )
        if words[0] not in _SHELL_KEYWORDS:
            commands.append((line, inside))
    return commands


def _joined_lines(script: str) -> list[str]:
    """Return a shell script's lines, joining those continued with a trailing backslash."""
    lines: list[str] = []
    pending = ""
    for line in script.splitlines():
        if line.rstrip().endswith("\\"):
            pending += line.rstrip()[:-1].strip() + " "
            continue
        lines.append(pending + line.strip())
        pending = ""
    if pending:
        lines.append(pending.strip())
    return lines


def _makefile_commands(text: str) -> list[str]:
    """Return the recipe lines of a Makefile (lines that start with a tab)."""
    return [line[1:].lstrip("@-+ ") for line in text.splitlines() if line.startswith("\t")]


def _with_pytest(
    commands: list[str], pyproject: dict[str, Any] | None, warnings: list[str]
) -> list[str]:
    """Add ``--with pytest`` to ``uv run pytest`` when the project does not declare pytest.

    Otherwise a rendered project's tests would run only where some other pytest is on ``PATH``,
    and never in the hub's environment, which passes only ``PATH`` and an empty home.
    """
    if _declares(pyproject, "pytest"):
        return commands
    changed = [
        "uv run --with pytest pytest" + command[len("uv run pytest") :]
        if command == "uv run pytest" or command.startswith("uv run pytest ")
        else command
        for command in commands
    ]
    if changed != commands:
        warnings.append(
            "The project does not declare pytest, so its test command runs as "
            "`uv run --with pytest pytest`. Add pytest to a dependency group to drop `--with`."
        )
    return changed


def _declares(pyproject: dict[str, Any] | None, package: str) -> bool:
    """Return whether ``package`` is in the project's dependencies, extras, or groups."""
    if pyproject is None:
        return False
    project = pyproject.get("project", {})
    lists: list[Any] = [project.get("dependencies", [])]
    lists += list(project.get("optional-dependencies", {}).values())
    lists += list(pyproject.get("dependency-groups", {}).values())
    return any(
        isinstance(item, str) and (requirement_name(item) or "").lower() == package
        for values in lists
        if isinstance(values, list)
        for item in values
    )


def _lifecycle(
    source: Path,
    tracked: list[str],
    names: _Names,
    warnings: list[str],
) -> tuple[list[str], list[SkippedCommand]]:
    """Return the project's own ``uv`` checks, and the commands that were not kept, with reasons."""
    candidates: list[tuple[str, str]] = []
    conditional: list[SkippedCommand] = []
    pyproject_data = _read_toml(source) if "pyproject.toml" in tracked else None
    if "pyproject.toml" in tracked and pyproject_data is None:
        warnings.append("pyproject.toml could not be read for lifecycle commands.")
    candidates += [("pyproject.toml", text) for text in _pyproject_commands(pyproject_data)]
    for relative in tracked:
        name = relative.rsplit("/", 1)[-1]
        if not (_LIFECYCLE_WORKFLOW.match(relative) or name in _MAKEFILES):
            continue
        try:
            text = (source / relative).read_text(encoding="utf-8")
            workflow = (
                _workflow_commands(text)
                if relative.endswith((".yml", ".yaml"))
                else (_makefile_commands(text), [])
            )
        except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as error:
            warnings.append(f"{relative} could not be read for lifecycle commands ({error}).")
            continue
        if workflow is None:
            warnings.append(
                f"{relative} does not run on push or pull_request, so it is not a CI workflow and "
                "its commands are not read."
            )
            continue
        lines, left_out = workflow
        candidates += [(relative, line) for line in lines]
        conditional += [
            SkippedCommand(source=relative, command=line, reason=reason)
            for line, reason in left_out
            if line.split()[0] == "uv"
        ]

    kept: list[str] = []
    skipped = conditional
    for origin, raw in candidates:
        command = raw.strip()
        if not command or command.startswith("#") or command.split()[0] in _SHELL_KEYWORDS:
            continue
        skipped_reason = _skip_reason(command, names)
        if skipped_reason is None:
            cleaned = _clean_command(command, names, origin, warnings)
            if cleaned not in kept:
                kept.append(cleaned)
        else:
            skipped.append(SkippedCommand(source=origin, command=command, reason=skipped_reason))
    return kept, skipped


def _skip_reason(command: str, names: _Names) -> str | None:
    if "${{" in command:
        return "it uses a CI expression, so it cannot run outside CI"
    try:
        tokens = shlex.split(command)
    except ValueError:
        return "it cannot be split into arguments"
    if not tokens or tokens[0] != "uv":
        return "it does not start with uv, so pytemplate does not keep it"
    if len(tokens) > 1 and tokens[1] in _NOT_CHECKS:
        return f"uv {tokens[1]} changes something outside the project, so it is not kept"
    if any(token in _SHELL_OPERATORS for token in tokens) or any(
        marker in command for marker in ("$(", "`")
    ):
        return "it needs a shell, which the checks do not start"
    # A path can also be an option's value, as in `--index=../head`.
    if any(
        part == ".." or part.startswith("../") or "/../" in part
        for token in tokens
        for part in token.split("=")
    ):
        return "it reaches outside the project, which a generated project does not have"
    if names.name_pattern.search(command):
        return "it mentions the old project name; rewrite it for the new name"
    return None


def _clean_command(command: str, names: _Names, origin: str, warnings: list[str]) -> str:
    """Return a kept command with the package name as ``{package}`` and CI-only flags removed."""
    removed = re.findall(r"(?<!\S)--(?:locked|frozen)(?!\S)", command)
    if removed:
        warnings.append(
            f"{origin}: dropped {', '.join(sorted(set(removed)))} from `{command}`, because the "
            "lock file is not copied."
        )
    without_flags = re.sub(r"(?<!\S)--(?:locked|frozen)(?!\S)", "", command)
    collapsed = " ".join(without_flags.split())
    return re.sub(
        rf"(?<![A-Za-z0-9_-]){re.escape(names.package_name)}(?![A-Za-z0-9_-])",
        "{package}",
        collapsed,
    )


def _project_kind(data: dict[str, Any] | None) -> str:
    """Return the profile kind: ``service`` for a web framework, ``cli`` for scripts, or library."""
    if data is None:
        return "library"
    project = data.get("project")
    if not isinstance(project, dict):
        return "library"
    dependencies = project.get("dependencies")
    names = [
        requirement_name(item)
        for item in (dependencies if isinstance(dependencies, list) else [])
        if isinstance(item, str)
    ]
    if any(name is not None and name.lower() in _SERVICE_PACKAGES for name in names):
        return "service"
    scripts = project.get("scripts")
    if isinstance(scripts, dict) and scripts:
        return "cli"
    return "library"


def _copier_text() -> str:
    return (
        '_subdirectory: "{{ profile }}/template"\n'
        "_templates_suffix: .jinja\n"
        "--- !include questions.yml\n"
    )


def _questions_text(pack_id: str) -> str:
    return (
        "# Settings and questions of this pack. Add questions rather than renaming them, so\n"
        "# request files that answer by name keep working.\n"
        "profile:\n"
        "  type: str\n"
        "  help: Project profile\n"
        "  choices:\n"
        f"    - {pack_id}\n"
        "project_name:\n"
        "  type: str\n"
        "  help: Lowercase project slug\n"
        "  validator: \"{% if not (project_name | regex_search('^[a-z][a-z0-9]*(-[a-z0-9]+)*$')) %}"
        'Use a lowercase slug beginning with a letter.{% endif %}"\n'
        "package_name:\n"
        "  type: str\n"
        "  help: Importable Python package name\n"
        "  default: \"{{ project_name | lower | replace('-', '_') }}\"\n"
    )


def _profile_text(pack_id: str, kind: str, commands: Iterable[str]) -> str:
    listed = ", ".join(_toml_string(command) for command in commands)
    return (
        "contract = 1\n"
        f"id = {_toml_string(pack_id)}\n"
        f"name = {_toml_string('Project template')}\n"
        'description = "A project copied from an existing repository with pack from-project."\n'
        'version = "1"\n'
        f"kind = {_toml_string(kind)}\n"
        'status = "experimental"\n'
        "questions = []\n"
        f"lifecycle_commands = [{listed}]\n"
        "dependencies = []\n"
    )


def _manifest_text(pack_id: str) -> str:
    return (
        "contract = 1\n"
        f"id = {_toml_string(pack_id)}\n"
        f"name = {_toml_string(pack_id)}\n"
        'description = "A project template made from an existing project."\n'
        'version = "0.1.0"\n'
    )


def from_project(
    src: Path | str,
    dest: Path | str,
    project_name: str,
    package_name: str | None = None,
) -> FromProjectReport:
    """Write a one-profile template pack at ``dest`` from the git-tracked files of ``src``.

    ``project_name`` is the project's current name; it is replaced by ``{{ project_name }}``
    wherever it appears as a whole word. ``package_name`` (default: the name with hyphens as
    underscores) is the package folder and its imports; it becomes ``{{ package_name }}``.
    Raises ``PackError`` for a folder that is not a git work tree, a bad name, or a destination
    that is not empty; nothing is written then.
    """
    if not _NAME.match(project_name):
        raise PackError(
            f"--project-name '{project_name}' must start with a letter or digit and use only "
            "letters, digits, dots, hyphens, and underscores."
        )
    package = package_name if package_name is not None else project_name.replace("-", "_")
    if not _PACKAGE.match(package):
        raise PackError(
            f"--package-name '{package}' must be a Python identifier, such as my_package."
        )
    source = Path(src).expanduser().resolve()
    tracked = _tracked_files(source)
    target = check_destination(dest)
    pack_id = pack_id_for(target)
    names = _Names(project_name, package)
    warnings: list[str] = []
    left_out: list[LeftOut] = []
    copied: list[CopiedFile] = []
    secrets: list[SecretFinding] = []
    targets: set[str] = set()
    with staged_pack(target) as work:
        template = work / pack_id / "template"
        template.mkdir(parents=True)
        for relative in tracked:
            reason = _excluded(relative)
            if reason is not None:
                left_out.append(LeftOut(relative, reason))
                continue
            path = source / relative
            if path.is_symlink():
                left_out.append(LeftOut(relative, "a symbolic link, which is not copied"))
                continue
            if not path.is_file():
                left_out.append(LeftOut(relative, "not a file in the working tree (a submodule?)"))
                continue
            try:
                copied.append(
                    _copy_one(relative, path, names, template, secrets, warnings, targets)
                )
            except _LeftOutError as skip:
                left_out.append(LeftOut(relative, str(skip)))
        kept, skipped = _lifecycle(source, tracked, names, warnings)
        if not kept:
            kept = list(DEFAULT_LIFECYCLE)
            warnings.append(
                "No uv command was found in the project's checks, so the default lifecycle "
                "commands were used: " + "; ".join(DEFAULT_LIFECYCLE) + "."
            )
        kept = _with_pytest(kept, _read_toml(source), warnings)
        kind = _project_kind(_read_toml(source))
        _write(work / "pytemplate-pack.toml", _manifest_text(pack_id))
        _write(work / "copier.yml", _copier_text())
        _write(work / "questions.yml", _questions_text(pack_id))
        _write(work / pack_id / "profile.toml", _profile_text(pack_id, kind, kept))
        _write(template / ANSWERS_TEMPLATE, "{{ _copier_answers|to_nice_yaml -}}\n")
    return FromProjectReport(
        source=str(source),
        path=str(target),
        pack_id=pack_id,
        project_name=project_name,
        package_name=package,
        kind=kind,
        project_name_replacements=sum(item.project_name_replacements for item in copied),
        package_name_replacements=sum(item.package_name_replacements for item in copied),
        copied=tuple(copied),
        left_out=tuple(left_out),
        secrets=tuple(secrets),
        lifecycle_commands=tuple(kept),
        skipped_commands=tuple(skipped),
        warnings=tuple(warnings),
    )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def report_lines(report: FromProjectReport) -> list[str]:
    """Return the text report: what was copied, left out, replaced, found, and kept."""
    lines = [
        f"Pack {report.pack_id} written to {report.path} (profile {report.pack_id}, "
        f"kind {report.kind}).",
        f"Copied {len(report.copied)} file(s):",
    ]
    for item in report.copied:
        notes = []
        if item.templated:
            notes.append(f"template, {item.replacements} replacement(s)")
        if item.escaped:
            notes.append("template syntax escaped")
        if item.renamed:
            notes.append("renamed")
        if item.notebook_outputs_cleared:
            notes.append("notebook outputs cleared")
        suffix = f" [{'; '.join(notes)}]" if notes else ""
        lines.append(f"  {item.source} -> {item.target}{suffix}")
    lines.append(f"Left out {len(report.left_out)} file(s):")
    lines += [f"  {item.source}: {item.reason}" for item in report.left_out]
    lines.append(
        f"Replaced {report.project_name} with {{{{ project_name }}}} and "
        f"{report.package_name} with {{{{ package_name }}}}."
    )
    if report.secrets:
        lines.append(
            f"Secret-looking text in {len(report.secrets)} place(s). Stop and ask the user "
            "before anything is published:"
        )
        lines += [f"  {item.source}:{item.line}: {item.kind}" for item in report.secrets]
    lines.append("Lifecycle commands: " + "; ".join(report.lifecycle_commands))
    if report.skipped_commands:
        lines.append(f"Not kept as lifecycle commands ({len(report.skipped_commands)}):")
        lines += [
            f"  {item.source}: `{item.command}`: {item.reason}" for item in report.skipped_commands
        ]
    if report.warnings:
        lines.append("Warnings:")
        lines += [f"  {item}" for item in report.warnings]
    return lines
