"""Tests for Copier-backed rendering, determinism, and generated agent guidance."""

import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

import pytemplate.rendering as rendering
from pytemplate.profiles import get_profile
from pytemplate.rendering import (
    DEFAULT_TEMPLATE_SOURCE,
    RenderError,
    RenderRequest,
    RequestError,
    generator_version,
    render,
)

PROFILES = ("python", "library", "fastapi")
SOURCE_ROOT = Path(__file__).parent.parent / "pytemplate"


def _render(
    profile: str, output_dir: Path, *, project_name: str = "market-data-api", **kwargs: object
) -> Path:
    result = render(
        RenderRequest(
            profile_id=profile,
            project_name=project_name,
            output_dir=output_dir,
            no_input=True,
            **kwargs,
        )
    )
    return result.project_path


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_generator_no_longer_imports_cookiecutter() -> None:
    for module in SOURCE_ROOT.glob("*.py"):
        assert "cookiecutter" not in module.read_text(encoding="utf-8"), module


@pytest.mark.parametrize("profile", PROFILES)
def test_rendering_is_deterministic(profile: str, tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    first = _render(profile, tmp_path / "a")
    second = _render(profile, tmp_path / "b")

    assert _tree(first) == _tree(second)


@pytest.mark.parametrize("profile", PROFILES)
def test_rendered_files_have_no_template_leftovers(profile: str, tmp_path: Path) -> None:
    project = _render(profile, tmp_path)
    tree = _tree(project)

    assert not [name for name in tree if name.endswith(".jinja") or "{{" in name]
    for name, content in tree.items():
        text = content.decode("utf-8")
        assert not re.search(r"(?<!\$)\{\{|\{%", text), name
    workflow = tree[".github/workflows/ci.yml"].decode("utf-8")
    assert "${{ matrix.os }}" in workflow
    assert "${{ matrix.python-version }}" in workflow


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_agent_guidance_is_profile_aware(profile: str, tmp_path: Path) -> None:
    project = _render(profile, tmp_path)
    guidance = (project / "AGENTS.md").read_text(encoding="utf-8")

    assert (project / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"

    assert "`market_data_api`" in guidance
    workflow = (project / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for command in get_profile(profile).lifecycle_commands:
        rendered = command.format(package="market_data_api")
        assert rendered in guidance
        assert rendered in workflow
    assert "SECRET_KEY" not in guidance
    assert "replace-this-before-production" not in guidance
    assert len(guidance.splitlines()) <= 80


# One distinctive bullet per component that adds review guidelines.
REVIEW_MARKERS = {
    "auth": "Every new route states its auth requirement",
    "cli": "Commands call `core` for their logic",
    "database": "A schema change comes with an Alembic migration",
    "mcp": "Tools stay read-only unless the caller is asked first",
    "worker": "Background jobs take ids or small arguments",
}
REVIEW_COMPONENTS = {
    "fastapi": ("auth", "database", "worker"),
    "python": ("cli", "mcp"),
    "library": ("mcp",),
}
REVIEW_CASES = [
    ("fastapi", (), frozenset()),
    (
        "fastapi",
        ("auth", "auth-api-key", "database", "worker"),
        frozenset(REVIEW_COMPONENTS["fastapi"]),
    ),
    ("fastapi", ("worker",), frozenset({"worker"})),
    ("python", (), frozenset({"cli"})),
    ("python", ("mcp",), frozenset({"cli", "mcp"})),
    ("library", (), frozenset()),
    ("library", ("mcp",), frozenset({"mcp"})),
]


def _review_section(guidance: str) -> list[str]:
    """Return the `## Review guidelines` section, heading included, as lines."""
    lines = guidance.splitlines()
    start = lines.index("## Review guidelines")
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    return lines[start:end]


@pytest.mark.parametrize(("profile", "components", "chosen"), REVIEW_CASES)
def test_review_guidelines_render_for_chosen_components_only(
    profile: str, components: tuple[str, ...], chosen: frozenset[str], tmp_path: Path
) -> None:
    project = _render(profile, tmp_path, components=components)
    guidance = (project / "AGENTS.md").read_text(encoding="utf-8")
    section = "\n".join(_review_section(guidance))

    assert guidance.count("\n## Review guidelines\n") == 1
    assert "Every behavior change has a test, including the failure path." in section
    for component in REVIEW_COMPONENTS[profile]:
        assert (REVIEW_MARKERS[component] in section) == (component in chosen), component


@pytest.mark.parametrize("profile", PROFILES)
def test_review_guidelines_fit_a_41_character_project_name(profile: str, tmp_path: Path) -> None:
    name = "market-data-analytics-service-prototype-x"
    assert len(name) == 41
    components = {
        "fastapi": ("auth", "auth-api-key", "database", "worker"),
        "python": ("mcp",),
        "library": ("mcp",),
    }[profile]
    project = _render(profile, tmp_path, project_name=name, components=components)
    section = _review_section((project / "AGENTS.md").read_text(encoding="utf-8"))

    assert len(section) <= 25
    assert [len(line) for line in section if len(line) > 100] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_gitignore_excludes_env_files(profile: str, tmp_path: Path) -> None:
    project = _render(profile, tmp_path)

    assert ".env" in (project / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_template_data_overrides_defaults(tmp_path: Path) -> None:
    project = _render("python", tmp_path, data={"description": "Factor research toolkit"})

    assert "Factor research toolkit" in (project / "README.md").read_text(encoding="utf-8")


def test_unknown_template_data_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="Unsupported template data"):
        _render("python", tmp_path, data={"unknown": "value"})


def test_invalid_package_name_is_reported(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="lowercase Python identifier"):
        _render("python", tmp_path, data={"package_name": "Not-Valid"})
    assert list(tmp_path.iterdir()) == []


def test_force_replaces_the_previous_project(tmp_path: Path) -> None:
    project = _render("python", tmp_path)
    (project / "stale.txt").write_text("old", encoding="utf-8")

    _render("python", tmp_path, overwrite=True)

    assert not (project / "stale.txt").exists()
    assert (project / "CLAUDE.md").is_file()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["market-data-api"]


def test_failed_render_leaves_no_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        destination = Path(args[1])
        destination.mkdir(parents=True)
        (destination / "partial.txt").write_text("partial", encoding="utf-8")
        raise OSError("disk full")

    monkeypatch.setattr(rendering, "run_copy", fail)

    with pytest.raises(RenderError, match="disk full"):
        _render("python", tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_projects_depend_only_on_uv(profile: str, tmp_path: Path) -> None:
    # A library has no container component; it is checked without one.
    components = () if profile == "library" else ("container",)
    project = _render(profile, tmp_path, components=components)
    tree = _tree(project)

    assert not [name for name in tree if Path(name).name == "Makefile"]
    if components:
        assert not re.search(r"\bmake\b", tree["Dockerfile"].decode("utf-8"))
    assert not re.search(r"\bpip install\b", tree["README.md"].decode("utf-8"))
    pyproject = tree["pyproject.toml"].decode("utf-8")
    assert "[dependency-groups]" in pyproject
    assert "[project.optional-dependencies]" not in pyproject


def test_mcp_component_registers_a_server_for_agents(tmp_path: Path) -> None:
    project = _render("python", tmp_path, components=("mcp",))
    pyproject = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    registration = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    guidance = (project / "AGENTS.md").read_text(encoding="utf-8")

    script = "market-data-api-mcp"
    assert pyproject["project"]["scripts"][script] == "market_data_api.mcp_server:main"
    assert registration == {
        "mcpServers": {"market-data-api": {"command": "uv", "args": ["run", script]}}
    }
    assert f"`uv run {script}`" in guidance
    assert "mcp_server.py" in (project / "README.md").read_text(encoding="utf-8")


def test_projects_without_the_mcp_component_do_not_mention_it(tmp_path: Path) -> None:
    project = _render("python", tmp_path)

    for name in ("pyproject.toml", "README.md", "AGENTS.md"):
        assert "mcp" not in (project / name).read_text(encoding="utf-8").lower(), name


def test_manifest_records_a_hash_for_every_rendered_file(tmp_path: Path) -> None:
    project = _render("python", tmp_path)
    manifest = tomllib.loads((project / ".pytemplate.toml").read_text(encoding="utf-8"))
    recorded = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    rendered = {
        name: hashlib.sha256(content).hexdigest()
        for name, content in _tree(project).items()
        if name != ".pytemplate.toml"
    }

    assert recorded == rendered


@pytest.mark.parametrize("name", ["class", "tests", "typer", "json", "data-"])
def test_unusable_project_names_are_rejected_before_rendering(name: str, tmp_path: Path) -> None:
    with pytest.raises(RenderError):
        render(RenderRequest(profile_id="python", project_name=name, output_dir=tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_package_name_override_is_validated(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="shadow"):
        _render("python", tmp_path, data={"package_name": "sqlmodel"})


@pytest.mark.parametrize(
    "data",
    [{"description": 'Say "hi"'}, {"license": "not a license!"}, {"python_version": "3.9"}],
)
def test_template_validators_reject_unsafe_answers(data: dict[str, str], tmp_path: Path) -> None:
    with pytest.raises(RequestError, match="Copier rejected the answers"):
        _render("python", tmp_path, data=data)
    assert list(tmp_path.iterdir()) == []


def test_template_paths_stay_short_enough_for_windows() -> None:
    """Keep template paths well under Windows' default 260-character limit.

    Templates are read from deep locations: site-packages, uv caches, Copier's temporary clones,
    and pytest's tmp_path.
    """
    root = SOURCE_ROOT / "templates"
    longest = max(
        (path.relative_to(root.parent.parent).as_posix() for path in root.rglob("*")),
        key=len,
    )

    assert len(longest) <= 110, longest


def test_template_file_names_have_no_component_conditions() -> None:
    """Component files are excluded through their manifest `paths`, not conditional names."""
    root = SOURCE_ROOT / "templates"

    assert not [path for path in root.rglob("*") if "{%" in path.name]


def test_only_directories_emptied_by_exclusions_are_removed(tmp_path: Path) -> None:
    for name in ("pkg/security", "migrations/versions", "user/empty", "pkg/kept"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "pkg" / "kept" / "module.py").write_text("", encoding="utf-8")

    rendering.remove_excluded_directories(
        tmp_path, ["pkg/security/api_key.py", "migrations/**", "pkg/kept/*.py"]
    )

    assert not (tmp_path / "pkg" / "security").exists()
    assert not (tmp_path / "migrations").exists()
    assert (tmp_path / "user" / "empty").is_dir()
    assert (tmp_path / "pkg" / "kept" / "module.py").is_file()


def test_answers_file_records_the_stable_template_source(tmp_path: Path) -> None:
    result = render(
        RenderRequest(profile_id="python", project_name="demo", output_dir=tmp_path, no_input=True)
    )

    answers = yaml.safe_load((result.project_path / ".copier-answers.yml").read_text("utf-8"))
    assert answers["_src_path"] == DEFAULT_TEMPLATE_SOURCE
    assert answers["_commit"] == f"v{generator_version()}"
    assert answers["profile"] == "python"


def test_no_template_file_is_ignored_by_git() -> None:
    """A git-ignored template file would never be committed, so releases would lack it."""
    files = [
        str(path.relative_to(SOURCE_ROOT.parent))
        for path in (SOURCE_ROOT / "templates").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    ]
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", *files],
        cwd=SOURCE_ROOT.parent,
        capture_output=True,
        text=True,
        check=False,
    )

    assert ignored.stdout == ""


def test_importing_the_cli_does_not_import_copier() -> None:
    """`--help` and the list commands must not pay for Copier's import."""
    import subprocess
    import sys

    code = "import pytemplate.main, sys; assert 'copier' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_dry_run_runs_the_answer_validators_and_writes_nothing(tmp_path: Path) -> None:
    request = RenderRequest(
        profile_id="python",
        project_name="demo",
        output_dir=tmp_path,
        no_input=True,
        dry_run=True,
        data={"description": 'Say "hi"'},
    )
    with pytest.raises(RequestError, match="Copier rejected the answers"):
        render(request)
    assert list(tmp_path.iterdir()) == []

    valid = RenderRequest(
        profile_id="python", project_name="demo", output_dir=tmp_path, no_input=True, dry_run=True
    )
    result = render(valid)
    assert result.dry_run and result.manifest_path is None
    assert list(tmp_path.iterdir()) == []


def test_package_exposes_the_generator_version() -> None:
    import pytemplate

    assert pytemplate.__version__ == generator_version()


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_workflows_are_pinned_and_kept_current(profile: str, tmp_path: Path) -> None:
    chosen = tuple(c for c in get_profile(profile).optional_components if c == "release")
    project = _render(profile, tmp_path, components=chosen)
    workflows = sorted((project / ".github" / "workflows").glob("*.yml"))
    assert workflows

    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        for line in text.splitlines():
            if "uses:" in line:
                assert re.search(r"uses: [\w./-]+@[0-9a-f]{40} # v\d", line), (workflow.name, line)
        assert text.count("persist-credentials: false") == text.count("actions/checkout@")

    dependabot = yaml.safe_load((project / ".github" / "dependabot.yml").read_text("utf-8"))
    updates = {entry["package-ecosystem"]: entry for entry in dependabot["updates"]}
    assert set(updates) == {"github-actions", "uv"}
    assert all(entry["cooldown"]["default-days"] >= 7 for entry in updates.values())
