"""Tests for `pytemplate pack from-project` and `pytemplate.from_project`. All offline.

Each fixture is a real git repository built in ``tmp_path``. Only tracked files count, so the
fixtures commit what they mean to copy and leave the rest untracked.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from cli_runner import make_runner

from pytemplate.errors import PackError
from pytemplate.from_project import FromProjectReport, from_project, report_lines
from pytemplate.main import app
from pytemplate.pack_check import check_pack
from pytemplate.packs import read_pack_manifest
from pytemplate.rendering import RenderRequest, render

runner = make_runner()

CLI_PYPROJECT = """[project]
name = "tool-cli"
version = "0.2.0"
description = "A command-line tool for tool-cli reports."
requires-python = ">=3.11"
dependencies = ["typer>=0.12"]

[project.scripts]
tool-cli = "tool_cli.cli:main"

[dependency-groups]
dev = ["pytest>=8.0"]

[tool.pytest.ini_options]
testpaths = ["tests"]

[tool.poe.tasks]
check = "uv run pytest"
lint = "ruff check ."
"""

CI_WORKFLOW = """name: mathkit-lib CI
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python: ["3.11", "3.12"]
    steps:
      - uses: actions/checkout@v4
      - run: uv python install ${{ matrix.python }}
      - run: uv sync --locked
      - run: uv run pytest
      - run: uvx mypy mathkit
"""

NOTEBOOK = json.dumps(
    {
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": ["# mathkit-lib exploration"],
            },
            {
                "cell_type": "code",
                "execution_count": 7,
                "metadata": {},
                "outputs": [
                    {
                        "data": {"text/plain": "SECRET-RESULT-42"},
                        "execution_count": 7,
                        "output_type": "execute_result",
                    }
                ],
                "source": ["from mathkit.core import add\n", "add(1, 2)"],
            },
        ],
        "metadata": {"kernelspec": {"name": "python3"}, "widgets": {"state": {}}},
        "nbformat": 4,
        "nbformat_minor": 5,
    },
    indent=1,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _repo(root: Path, files: dict[str, str | bytes]) -> Path:
    """Create ``root`` as a git repository whose commit tracks exactly ``files``."""
    root.mkdir(parents=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-f", "--", *files)
    _git(root, "commit", "-q", "-m", "project")
    return root


def _cli_project(root: Path) -> Path:
    return _repo(
        root,
        {
            "pyproject.toml": CLI_PYPROJECT,
            "tool_cli/__init__.py": '"""tool-cli package."""\n',
            "tool_cli/cli.py": (
                'import typer\n\napp = typer.Typer(help="tool-cli command line.")\n\n\n'
                "def main() -> None:\n    app()\n"
            ),
            "tests/test_cli.py": (
                "from tool_cli.cli import app\n\n\ndef test_app_exists() -> None:\n"
                "    assert app is not None\n"
            ),
            "README.md": "# tool-cli\n\nRun `uv run tool-cli --help` for help.\n",
            "Makefile": "all:\n\tuv run pytest\n\tuv run mypy tool_cli\n\tmake clean\n",
            ".env": "TOKEN=not-real\n",
            ".env.example": "TOKEN=\n",
            "uv.lock": "version = 1\n",
            ".gitignore": ".venv/\n",
        },
    )


def _service_project(root: Path) -> Path:
    return _repo(
        root,
        {
            "pyproject.toml": (
                '[project]\nname = "fund-api"\nversion = "1.0.0"\n'
                'description = "The fund-api service."\n'
                'dependencies = ["fastapi>=0.115", "uvicorn>=0.32"]\n\n'
                '[tool.taskipy.tasks]\ntest = "pytest"\n'
            ),
            "fund_api/__init__.py": "",
            "fund_api/main.py": (
                'from fastapi import FastAPI\n\napp = FastAPI(title="fund-api")\n'
            ),
            "tests/test_main.py": (
                "from fund_api.main import app\n\n\ndef test_app() -> None:\n"
                '    assert app.title == "fund-api"\n'
            ),
        },
    )


def _library_project(root: Path) -> Path:
    return _repo(
        root,
        {
            "pyproject.toml": (
                '[project]\nname = "mathkit-lib"\nversion = "0.3.0"\n'
                'description = "Small helpers."\ndependencies = []\n'
            ),
            "mathkit/__init__.py": '"""mathkit-lib: small helpers."""\n',
            "mathkit/core.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
            "tests/test_core.py": (
                "from mathkit.core import add\n\n\ndef test_add() -> None:\n"
                "    assert add(1, 2) == 3\n"
            ),
            "docs/page.html.jinja": "<h1>{{ title }}</h1>\n<p>mathkit-lib</p>\n",
            "notebooks/explore.ipynb": NOTEBOOK,
            ".github/workflows/ci.yml": CI_WORKFLOW,
        },
    )


def _errors(report: FromProjectReport) -> list[str]:
    """Return the problems a pack check of the written pack would refuse, as text."""
    checked = check_pack(report.path, forbid=(report.project_name,))
    return [problem.message for problem in checked.errors]


def _render(pack: Path, profile: str, name: str, tmp: Path) -> Path:
    """Render the pack under a new name and return the project folder."""
    output = tmp / f"rendered-{name}"
    output.mkdir()
    result = render(
        RenderRequest(
            profile_id=profile,
            project_name=name,
            output_dir=output,
            no_input=True,
            template=str(pack),
            components=(),
        )
    )
    return result.project_path


def _left_out(report: FromProjectReport) -> dict[str, str]:
    return {item.source: item.reason for item in report.left_out}


def test_a_cli_project_becomes_a_pack_that_passes_with_the_old_name_forbidden(
    tmp_path: Path,
) -> None:
    project = _cli_project(tmp_path / "tool-cli")
    dest = tmp_path / "cli-starter"

    report = from_project(project, dest, "tool-cli")

    assert report.kind == "cli"
    assert report.package_name == "tool_cli"
    assert _errors(report) == []
    assert (dest / "cli-starter" / "template" / "{{ package_name }}" / "cli.py.jinja").is_file()
    assert not any("tool_cli" in path.as_posix() for path in dest.rglob("*"))
    assert read_pack_manifest(dest).version == "0.1.0"


def test_a_pack_folder_named_after_the_old_project_passes_the_forbidden_text_check(
    tmp_path: Path,
) -> None:
    # The answers and manifest files record the pack's path; they are not the project's text.
    project = _cli_project(tmp_path / "src" / "tool-cli")
    dest = tmp_path / "tool-cli"

    report = from_project(project, dest, "tool-cli")

    assert _errors(report) == []
    assert check_pack(dest, forbid=["tool-cli", "tool_cli"]).ok


def test_a_fastapi_service_becomes_a_pack_that_passes(tmp_path: Path) -> None:
    project = _service_project(tmp_path / "fund-api")
    dest = tmp_path / "service-pack"

    report = from_project(project, dest, "fund-api")

    assert report.kind == "service"
    assert _errors(report) == []
    assert check_pack(dest, forbid=("fund-api",)).ok


def test_a_library_with_github_actions_and_a_jinja_file_passes_and_renders(
    tmp_path: Path,
) -> None:
    project = _library_project(tmp_path / "mathkit-lib")
    dest = tmp_path / "library-pack"

    report = from_project(project, dest, "mathkit-lib", package_name="mathkit")

    assert _errors(report) == []
    template = dest / "library-pack" / "template"
    workflow = (template / ".github" / "workflows" / "ci.yml.jinja").read_text(encoding="utf-8")
    assert workflow.startswith("name: {{ project_name }}{% raw %} CI")
    assert "{% raw %}" in workflow and "${{ matrix.python }}" in workflow
    # the existing .jinja file is escaped and keeps its suffix
    page = (template / "docs" / "page.html.jinja.jinja").read_text(encoding="utf-8")
    assert "{% raw %}<h1>{{ title }}</h1>" in page
    assert "{{ project_name }}" in page

    rendered = _render(dest, "library-pack", "new-lib", tmp_path)
    assert (
        (rendered / ".github" / "workflows" / "ci.yml")
        .read_text(encoding="utf-8")
        .startswith("name: new-lib CI")
    )
    assert "${{ matrix.python }}" in (rendered / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert (rendered / "docs" / "page.html.jinja").read_text(encoding="utf-8") == (
        "<h1>{{ title }}</h1>\n<p>new-lib</p>\n"
    )
    assert (rendered / "new_lib" / "core.py").is_file()


def test_a_rendered_project_keeps_the_text_the_pack_escaped(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "tricky",
        {
            "pyproject.toml": '[project]\nname = "tricky-app"\nversion = "1"\n',
            "NOTES.md": (
                "tricky-app notes: {% if x %} {# comment #} {{ value }} "
                "{% endraw %} and {% raw %}\n"
            ),
        },
    )
    dest = tmp_path / "tricky-pack"

    report = from_project(project, dest, "tricky-app")
    rendered = _render(dest, "tricky-pack", "other-app", tmp_path)

    assert _errors(report) == []
    assert (rendered / "NOTES.md").read_text(encoding="utf-8") == (
        "other-app notes: {% if x %} {# comment #} {{ value }} {% endraw %} and {% raw %}\n"
    )


def test_untracked_secrets_build_output_and_locks_are_left_out(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "leaky",
        {
            "pyproject.toml": '[project]\nname = "leaky-app"\nversion = "1"\n',
            "leaky_app/__init__.py": "",
            ".env": "TOKEN=abc\n",
            ".env.example": "TOKEN=\n",
            ".env.production": "TOKEN=abc\n",
            "deploy/prod.env": "TOKEN=abc\n",
            ".pypirc": "[pypi]\npassword = x\n",
            "keys/id_rsa": "not a real key\n",
            "keys/id_rsa.pub": "a public key\n",
            "leaky_app/id_generator.py": "",
            "certs/server.pem": "not a real cert\n",
            "certs/server.key": "not a real key\n",
            "uv.lock": "version = 1\n",
            "leaky_app/module.pyc": b"\x00\x01",
            "build/out.txt": "built\n",
        },
    )
    (project / "scratch.txt").write_text("never added\n", encoding="utf-8")
    dest = tmp_path / "leaky-pack"

    report = from_project(project, dest, "leaky-app")

    left_out = _left_out(report)
    assert "environment file" in left_out[".env"]
    assert "environment file" in left_out[".env.production"]
    assert "environment file" in left_out["deploy/prod.env"]
    assert "credentials file" in left_out[".pypirc"]
    assert "private SSH key" in left_out["keys/id_rsa"]
    assert "private key or certificate" in left_out["certs/server.pem"]
    assert "private key or certificate" in left_out["certs/server.key"]
    assert "lock file" in left_out["uv.lock"]
    assert "build or cache output" in left_out["leaky_app/module.pyc"]
    assert "build or cache output" in left_out["build/out.txt"]
    copied = {item.source for item in report.copied}
    assert ".env.example" in copied
    assert {"keys/id_rsa.pub", "leaky_app/id_generator.py"} <= copied
    assert "scratch.txt" not in copied and "scratch.txt" not in left_out
    assert not any(path.name in {".env", "id_rsa", "uv.lock"} for path in dest.rglob("*"))


def test_a_folder_that_is_not_a_git_work_tree_is_refused(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    dest = tmp_path / "never"

    with pytest.raises(PackError, match="not a git repository"):
        from_project(plain, dest, "x")

    assert not dest.exists()


def test_a_non_empty_destination_is_refused(tmp_path: Path) -> None:
    project = _cli_project(tmp_path / "tool-cli")
    dest = tmp_path / "busy"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine", encoding="utf-8")

    with pytest.raises(PackError, match="not empty"):
        from_project(project, dest, "tool-cli")

    assert [path.name for path in dest.iterdir()] == ["keep.txt"]


@pytest.mark.parametrize(
    ("name", "package"),
    [("Bad Name", None), ("", None), ("tool-cli", "not-a-package")],
)
def test_bad_names_are_refused_before_anything_is_written(
    tmp_path: Path, name: str, package: str | None
) -> None:
    project = _cli_project(tmp_path / "tool-cli")
    dest = tmp_path / "never"

    with pytest.raises(PackError):
        from_project(project, dest, name, package_name=package)

    assert not dest.exists()


def test_a_secret_looking_text_is_reported_by_file_and_kind_not_by_value(tmp_path: Path) -> None:
    token = "ghp_" + "a" * 36
    project = _repo(
        tmp_path / "secrets",
        {
            "pyproject.toml": '[project]\nname = "sec-app"\nversion = "1"\n',
            "config/keys.txt": (
                "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n"
                f'token = "{token}"\n'
                'other = "AKIAABCDEFGHIJKLMNOP"\n'
            ),
        },
    )
    dest = tmp_path / "secret-pack"

    report = from_project(project, dest, "sec-app")
    lines = report_lines(report)

    kinds = {item.kind for item in report.secrets if item.source == "config/keys.txt"}
    assert any(kind.startswith("private key") for kind in kinds)
    assert any(kind.startswith("GitHub token") for kind in kinds)
    assert any(kind.startswith("AWS access key") for kind in kinds)
    assert any(line.startswith("  config/keys.txt:") for line in lines)
    assert "Stop and ask the user" in "\n".join(lines)
    assert token not in "\n".join(lines)
    assert token not in json.dumps(report.to_dict())
    assert report.copied  # the warning does not stop the copy


def test_notebook_outputs_are_removed_and_the_report_says_so(tmp_path: Path) -> None:
    project = _library_project(tmp_path / "mathkit-lib")
    dest = tmp_path / "nb-pack"

    report = from_project(project, dest, "mathkit-lib", package_name="mathkit")

    (copied,) = [item for item in report.copied if item.source == "notebooks/explore.ipynb"]
    assert copied.notebook_outputs_cleared is True
    stored = (dest / "nb-pack" / "template" / "notebooks" / "explore.ipynb.jinja").read_text(
        encoding="utf-8"
    )
    assert "SECRET-RESULT-42" not in stored
    assert '"execution_count": null' in stored
    assert '"widgets"' not in stored
    assert "{{ project_name }} exploration" in stored


def test_an_invalid_notebook_is_left_out_rather_than_copied(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "broken-nb",
        {
            "pyproject.toml": '[project]\nname = "nb-app"\nversion = "1"\n',
            "notebooks/bad.ipynb": "{not json, outputs 99",
        },
    )

    report = from_project(project, tmp_path / "nb-broken", "nb-app")

    assert "not valid notebook JSON" in _left_out(report)["notebooks/bad.ipynb"]
    assert all(item.source != "notebooks/bad.ipynb" for item in report.copied)


def test_lifecycle_commands_come_from_pyproject_workflow_and_makefile(tmp_path: Path) -> None:
    cli = from_project(_cli_project(tmp_path / "tool-cli"), tmp_path / "cli-pack", "tool-cli")
    library = from_project(
        _library_project(tmp_path / "mathkit-lib"),
        tmp_path / "lib-pack",
        "mathkit-lib",
        package_name="mathkit",
    )

    assert cli.lifecycle_commands == ("uv run pytest", "uv run mypy {package}")
    skipped = {(item.source, item.command): item.reason for item in cli.skipped_commands}
    assert skipped[("pyproject.toml", "ruff check .")].startswith("it does not start with uv")
    assert skipped[("Makefile", "make clean")].startswith("it does not start with uv")
    # The library declares no pytest, so its tests run with `--with pytest`.
    assert library.lifecycle_commands == ("uv sync", "uv run --with pytest pytest")
    library_skipped = {item.command: item.reason for item in library.skipped_commands}
    assert library_skipped["uvx mypy mathkit"].startswith("it does not start with uv")
    assert library_skipped["uv python install ${{ matrix.python }}"].startswith(
        "it uses a CI expression"
    )
    assert any("--locked" in item for item in library.warnings)


def test_the_profile_lists_the_commands_that_pack_check_runs(tmp_path: Path) -> None:
    dest = tmp_path / "cli-profile"
    from_project(_cli_project(tmp_path / "tool-cli"), dest, "tool-cli")

    profile = (dest / "cli-profile" / "profile.toml").read_text(encoding="utf-8")

    assert 'lifecycle_commands = ["uv run pytest", "uv run mypy {package}"]' in profile
    assert 'kind = "cli"' in profile
    assert check_pack(dest, lifecycle=False).ok


def test_a_project_with_no_uv_command_gets_the_default_and_a_warning(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "plain-app",
        {"pyproject.toml": '[project]\nname = "plain-app"\nversion = "1"\n'},
    )

    report = from_project(project, tmp_path / "plain-pack", "plain-app")

    assert report.lifecycle_commands == ("uv sync", "uv run --with pytest pytest")
    assert any("default lifecycle" in item for item in report.warnings)
    assert any("does not declare pytest" in item for item in report.warnings)


def test_a_name_inside_a_longer_word_is_left_and_warned_about(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "clinic",
        {
            "pyproject.toml": '[project]\nname = "tool-cli"\nversion = "1"\n',
            "README.md": "tool-cli and tool-cli-extra are different.\n",
        },
    )
    dest = tmp_path / "clinic-pack"

    report = from_project(project, dest, "tool-cli")

    assert any("inside a longer word" in item for item in report.warnings)
    assert any("tool-cli" in error for error in _errors(report))


def test_a_package_name_inside_a_longer_identifier_is_warned_about(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "ctx",
        {
            "pyproject.toml": '[project]\nname = "tool-cli"\nversion = "1"\n',
            "tool_cli/__init__.py": 'KEY = "tool_cli_calendar"\n',
        },
    )

    report = from_project(project, tmp_path / "ctx-pack", "tool-cli")

    assert any(
        "'tool_cli' appears inside a longer word" in item and "__init__.py" in item
        for item in report.warnings
    )


def test_the_package_folder_and_its_imports_are_renamed(tmp_path: Path) -> None:
    project = _cli_project(tmp_path / "tool-cli")
    dest = tmp_path / "rename"

    report = from_project(project, dest, "tool-cli")

    package_file = next(item for item in report.copied if item.source == "tool_cli/cli.py")
    assert package_file.target == "{{ package_name }}/cli.py.jinja"
    assert package_file.renamed is True
    test_file = next(item for item in report.copied if item.source == "tests/test_cli.py")
    assert test_file.templated is True
    assert test_file.renamed is False
    assert test_file.package_name_replacements == 1
    assert test_file.project_name_replacements == 0
    rendered_test = (dest / "rename" / "template" / "tests" / "test_cli.py.jinja").read_text(
        encoding="utf-8"
    )
    assert rendered_test.startswith("from {{ package_name }}.cli import app")


def test_the_cli_writes_the_pack_and_prints_the_report(tmp_path: Path) -> None:
    project = _cli_project(tmp_path / "tool-cli")
    dest = tmp_path / "cli-command"

    result = runner.invoke(
        app,
        ["pack", "from-project", str(project), str(dest), "--project-name", "tool-cli"],
    )

    assert result.exit_code == 0, result.output
    assert "Copied" in result.output
    assert "Left out" in result.output
    assert "Lifecycle commands: uv run pytest; uv run mypy {package}" in result.output
    assert check_pack(dest, forbid=("tool-cli",)).ok


def test_the_cli_json_is_machine_readable(tmp_path: Path) -> None:
    project = _cli_project(tmp_path / "tool-cli")

    result = runner.invoke(
        app,
        [
            "pack",
            "from-project",
            str(project),
            str(tmp_path / "json-pack"),
            "--project-name",
            "tool-cli",
            "--package-name",
            "tool_cli",
            "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["project_name"] == "tool-cli"
    assert payload["package_name"] == "tool_cli"
    assert payload["kind"] == "cli"
    assert payload["lifecycle_commands"] == ["uv run pytest", "uv run mypy {package}"]


def test_the_cli_refuses_a_folder_that_is_not_a_repository(tmp_path: Path) -> None:
    plain = tmp_path / "plain-cli"
    plain.mkdir()

    result = runner.invoke(
        app,
        ["pack", "from-project", str(plain), str(tmp_path / "x"), "--project-name", "plain-cli"],
    )

    assert result.exit_code == 1
    assert "not a git repository" in result.output


def test_an_absent_git_program_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _cli_project(tmp_path / "tool-cli")
    monkeypatch.setattr(shutil, "which", lambda name: None)

    with pytest.raises(PackError, match="git is required"):
        from_project(project, tmp_path / "nogit", "tool-cli")


def test_a_release_command_in_a_workflow_is_never_kept(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "release-app",
        {
            "pyproject.toml": '[project]\nname = "release-app"\nversion = "1"\n',
            ".github/workflows/release.yml": (
                "name: release\non: [push]\njobs:\n  publish:\n    steps:\n"
                "      - run: uv build\n      - run: uv publish\n      - run: uv self update\n"
                "      - run: uv run pytest\n"
            ),
        },
    )

    report = from_project(project, tmp_path / "release-pack", "release-app")

    assert report.lifecycle_commands == ("uv build", "uv run --with pytest pytest")
    skipped = {item.command: item.reason for item in report.skipped_commands}
    assert "publish" in skipped["uv publish"]
    assert "self" in skipped["uv self update"]


def test_only_ci_workflows_are_read_and_outside_paths_are_skipped(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "wf-app",
        {
            "pyproject.toml": '[project]\nname = "wf-app"\nversion = "1"\n',
            ".github/workflows/ci.yml": (
                "on:\n  pull_request:\njobs:\n  test:\n    steps:\n"
                "      - run: |\n"
                "          uv run ruff check \\\n"
                "            src\n"
                '          if [ -n "$X" ]; then\n'
                "            echo yes\n"
                "          fi\n"
                "          uv run tool --index ../head/index\n"
            ),
            ".github/workflows/nightly.yml": (
                "on:\n  schedule:\n    - cron: '0 0 * * *'\njobs:\n  slow:\n    steps:\n"
                "      - run: uv run slow-check --network\n"
            ),
        },
    )

    report = from_project(project, tmp_path / "wf-pack", "wf-app")

    assert report.lifecycle_commands == ("uv run ruff check src",)
    skipped = {item.command: item.reason for item in report.skipped_commands}
    assert "outside the project" in skipped["uv run tool --index ../head/index"]
    assert not any(command.startswith(("if ", "fi")) for command in skipped)
    assert "uv run slow-check --network" not in skipped
    assert any("nightly.yml" in item and "not a CI workflow" in item for item in report.warnings)


def test_conditional_deploy_and_tag_commands_in_ci_workflows_are_not_kept(
    tmp_path: Path,
) -> None:
    project = _repo(
        tmp_path / "cond-app",
        {
            "pyproject.toml": '[project]\nname = "cond-app"\nversion = "1"\n',
            ".github/workflows/ci.yml": (
                "on:\n  push:\n  schedule:\n    - cron: '0 0 * * *'\njobs:\n"
                "  test:\n    steps:\n"
                "      - run: |\n"
                "          uv run ruff check .\n"
                '          if [ -n "$FULL" ]; then\n'
                "            uv run full-check\n"
                "          fi\n"
                "          uv run tool --index=../head/index\n"
                "      - if: github.event_name == 'schedule'\n"
                "        run: uv run slow-check --network\n"
                "  nightly:\n    if: github.event_name == 'schedule'\n    steps:\n"
                "      - run: uv run nightly-check\n"
                "  deploy:\n    environment: production\n    steps:\n"
                "      - run: uv run python scripts/deploy.py\n"
            ),
            ".github/workflows/release.yml": (
                "on:\n  push:\n    tags: ['v*']\njobs:\n  release:\n    steps:\n"
                "      - run: uv run python scripts/release.py\n"
            ),
        },
    )

    report = from_project(project, tmp_path / "cond-pack", "cond-app")

    assert report.lifecycle_commands == ("uv run ruff check .",)
    skipped = {item.command: item.reason for item in report.skipped_commands}
    assert "shell condition" in skipped["uv run full-check"]
    assert "outside the project" in skipped["uv run tool --index=../head/index"]
    assert "step runs only when" in skipped["uv run slow-check --network"]
    assert "job runs only when" in skipped["uv run nightly-check"]
    assert "environment" in skipped["uv run python scripts/deploy.py"]
    assert "uv run python scripts/release.py" not in skipped
    assert any("release.yml" in item and "not a CI workflow" in item for item in report.warnings)


def test_a_file_name_with_template_syntax_is_escaped_and_renders_unchanged(
    tmp_path: Path,
) -> None:
    project = _repo(
        tmp_path / "fixture-app",
        {
            "pyproject.toml": '[project]\nname = "fixture-app"\nversion = "1"\n',
            "fixture_app/__init__.py": "",
            "tests/pack/{{ _copier_conf.answers_file }}.jinja": "{{ _copier_answers }}\n",
        },
    )
    dest = tmp_path / "fixture-pack"

    report = from_project(project, dest, "fixture-app")

    assert "tests/pack/{{ _copier_conf.answers_file }}.jinja" not in _left_out(report)
    project_path = _render(dest, report.pack_id, "other-app", tmp_path)
    rendered = project_path / "tests" / "pack" / "{{ _copier_conf.answers_file }}.jinja"
    assert rendered.read_text(encoding="utf-8") == "{{ _copier_answers }}\n"


def test_a_one_word_project_keeps_its_package_and_imports_as_the_package(tmp_path: Path) -> None:
    project = _repo(
        tmp_path / "widget",
        {
            "pyproject.toml": (
                '[project]\nname = "widget"\nversion = "1"\n'
                '[project.scripts]\nwidget = "widget.cli:main"\n'
            ),
            "widget/__init__.py": "VALUE = 1\n",
            "widget/cli.py": "from widget import VALUE\nimport widget\n\n\ndef main() -> int:\n"
            "    return VALUE + widget.VALUE\n",
            "README.md": "# widget\n\nRun `widget`, or `import widget` in Python.\n",
        },
    )
    dest = tmp_path / "widget-pack"

    report = from_project(project, dest, "widget")
    rendered = _render(dest, report.pack_id, "my-widget", tmp_path)

    cli = (rendered / "my_widget" / "cli.py").read_text(encoding="utf-8")
    assert cli.startswith("from my_widget import VALUE\nimport my_widget\n")
    assert "my_widget.VALUE" in cli
    pyproject = (rendered / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "my-widget"' in pyproject
    assert 'my-widget = "my_widget.cli:main"' in pyproject
    readme = (rendered / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("# my-widget\n") and "`import my_widget`" in readme
    assert report.package_name_replacements and report.project_name_replacements
