"""Tests for `pytemplate pack check` and `pytemplate.api.check_pack`. All offline."""

import json
import os
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from cli_runner import make_runner

from pytemplate import api
from pytemplate.errors import PackError
from pytemplate.main import app
from pytemplate.pack_check import PackProblem, PackReport, ProfileReport, check_pack

runner = make_runner()

LIFECYCLE_LINE = 'lifecycle_commands = ["uv sync", "uv run pytest -q {package}"]'
LIFECYCLE_ENVIRONMENT = {"PATH", "SYSTEMROOT", "HOME", "USERPROFILE", "UV_CACHE_DIR"}


def _write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _edit(root: Path, name: str, old: str, new: str) -> None:
    path = root / name
    text = path.read_text(encoding="utf-8")
    assert old in text, (name, old)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _codes(problems: Sequence[PackProblem], severity: str = "error") -> set[str]:
    return {problem.code for problem in problems if problem.severity == severity}


def _set_lifecycle(root: Path, line: str) -> None:
    """Give the fixture profile the lifecycle line (a TOML assignment) given."""
    _edit(
        root,
        "tool/profile.toml",
        'questions = ["description"]',
        f'questions = ["description"]\n{line}',
    )


def _with_agents(root: Path) -> None:
    """Add AGENTS.md and CLAUDE.md templates that mention the profile's lifecycle commands."""
    _write(
        root,
        "tool/template/AGENTS.md.jinja",
        "Run `uv sync` and `uv run pytest -q {{ package_name }}`.\n",
    )
    _write(root, "tool/template/CLAUDE.md.jinja", "@AGENTS.md\n")


class FakeRunner:
    """Records each lifecycle command instead of running it."""

    def __init__(self, succeeds: bool = True) -> None:
        """Make every command succeed, or every command fail, when ``succeeds`` is false."""
        self.succeeds = succeeds
        self.calls: list[tuple[list[str], Path, dict[str, str]]] = []
        # Whether the HOME directory existed and was empty while each command ran.
        self.home_was_empty: list[bool] = []
        # Whether the rendered project existed while each command ran.
        self.project_existed: list[bool] = []

    def __call__(
        self, command: list[str], directory: Path, environment: dict[str, str]
    ) -> tuple[bool, str]:
        """Record the command and its environment, and report the fake outcome."""
        home = Path(environment["HOME"])
        self.home_was_empty.append(home.is_dir() and not any(home.iterdir()))
        self.project_existed.append(directory.is_dir())
        self.calls.append((command, directory, environment))
        return self.succeeds, "fake output"


def _mutate_manifest_name(root: Path) -> None:
    _edit(root, "pytemplate-pack.toml", 'name = "Demo pack"\n', "")


def _mutate_manifest_key(root: Path) -> None:
    _edit(root, "pytemplate-pack.toml", 'version = "1.0.0"', 'version = "1.0.0"\nowner = "x"')


def _mutate_profile_kind(root: Path) -> None:
    _edit(root, "tool/profile.toml", 'kind = "library"', 'kind = "desktop"')


def _mutate_component_id(root: Path) -> None:
    _edit(root, "components/extra.toml", 'id = "extra"', 'id = "other"')


def _mutate_component_profile(root: Path) -> None:
    _edit(
        root,
        "components/extra.toml",
        'compatible_profiles = ["tool"]',
        'compatible_profiles = ["nope"]',
    )


def _mutate_questions(root: Path) -> None:
    _write(root, "questions.yml", "profile: [unclosed\n")


def _mutate_categories(root: Path) -> None:
    _edit(
        root,
        "pytemplate-pack.toml",
        'version = "1.0.0"',
        'version = "1.0.0"\ncategories = ["cli2"]',
    )


def _mutate_keywords(root: Path) -> None:
    _edit(
        root,
        "pytemplate-pack.toml",
        'version = "1.0.0"',
        'version = "1.0.0"\nkeywords = ["Bad Word"]',
    )


def _mutate_forbidden_key(root: Path) -> None:
    _edit(root, "copier.yml", "_subdirectory", '_tasks: ["echo hi"]\n_subdirectory')


def _mutate_symlink(root: Path) -> None:
    try:
        os.symlink(root / "questions.yml", root / "linked.yml")
    except OSError:
        pytest.skip("this platform cannot create symbolic links")


def _mutate_submodule(root: Path) -> None:
    _write(root, ".gitmodules", '[submodule "vendor"]\n\tpath = vendor\n\turl = https://x\n')


def _mutate_lifecycle_command(root: Path) -> None:
    _set_lifecycle(root, 'lifecycle_commands = ["python -m pytest"]')


def _mutate_render(root: Path) -> None:
    _write(root, "tool/template/broken.txt.jinja", "{% if x %}\n")


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (_mutate_manifest_name, "manifest"),
        (_mutate_manifest_key, "manifest"),
        (_mutate_profile_kind, "profile"),
        (_mutate_component_id, "component"),
        (_mutate_component_profile, "component"),
        (_mutate_questions, "questions"),
        (_mutate_categories, "categories"),
        (_mutate_keywords, "keywords"),
        (_mutate_forbidden_key, "forbidden-key"),
        (_mutate_symlink, "symlink"),
        (_mutate_submodule, "submodule"),
        (_mutate_lifecycle_command, "lifecycle-command"),
        (_mutate_render, "render"),
    ],
    ids=lambda value: value.__name__ if callable(value) else value,
)
def test_each_refusal_kind_is_an_error(
    pack: Path, mutate: Callable[[Path], None], code: str
) -> None:
    mutate(pack)

    report = check_pack(pack)

    assert not report.ok
    assert code in _codes(report.problems), report.problems


def test_the_fixture_pack_passes_with_only_warnings(pack: Path) -> None:
    report = check_pack(pack)

    assert report.ok
    assert report.errors == ()
    assert _codes(report.problems, "warning") == {"license", "agent-ready"}
    assert report.categories == ()
    assert (report.pack_id, report.pack_version) == ("demo-pack", "1.0.0")
    (profile,) = report.profiles
    assert (profile.id, profile.kind, profile.dependencies) == ("tool", "library", ("pydantic",))
    assert profile.lifecycle == "not-run"
    assert profile.agent_ready is False


def test_several_problems_are_reported_at_once(pack: Path) -> None:
    _mutate_categories(pack)
    _mutate_forbidden_key(pack)
    _mutate_lifecycle_command(pack)
    _mutate_submodule(pack)
    _mutate_component_id(pack)

    report = check_pack(pack)

    assert not report.ok
    assert {"categories", "forbidden-key", "lifecycle-command", "submodule", "component"} <= (
        _codes(report.problems)
    )
    # Rendering is skipped because of these errors, and the report says so.
    assert "render-skipped" in _codes(report.problems, "warning")


def test_a_bad_profile_does_not_hide_a_bad_component(pack: Path) -> None:
    _mutate_profile_kind(pack)
    _mutate_component_profile(pack)

    codes = [problem.code for problem in check_pack(pack).errors]

    assert codes.count("profile") >= 1
    assert codes.count("component") >= 1


def test_a_missing_license_is_a_warning_and_a_license_file_clears_it(pack: Path) -> None:
    assert "license" in _codes(check_pack(pack).problems, "warning")

    (pack / "LICENSE").write_text("MIT\n", encoding="utf-8")

    report = check_pack(pack)
    assert "license" not in _codes(report.problems, "warning")
    assert report.ok


def test_the_copier_file_name_is_not_a_license(pack: Path) -> None:
    (pack / "COPYING").write_text("GPL\n", encoding="utf-8")

    assert "license" not in _codes(check_pack(pack).problems, "warning")


def test_forbid_fails_when_text_is_in_rendered_content(pack: Path) -> None:
    report = check_pack(pack, forbid=["VALUE = 1"])

    forbidden = [problem for problem in report.problems if problem.code == "forbidden-text"]
    assert not report.ok
    assert [problem.path for problem in forbidden] == ["pack_check/extra.py"]


def test_forbid_fails_when_text_is_in_a_rendered_path(pack: Path) -> None:
    report = check_pack(pack, forbid=["pack_check"])

    paths = {problem.path for problem in report.problems if problem.code == "forbidden-text"}
    assert "pack_check/__init__.py" in paths


def test_forbid_passes_when_text_is_absent(pack: Path) -> None:
    report = check_pack(pack, forbid=["some-old-project-name"])

    assert "forbidden-text" not in _codes(report.problems)
    assert report.ok


def test_forbid_rejects_an_empty_text(pack: Path) -> None:
    with pytest.raises(PackError, match="must not be empty"):
        check_pack(pack, forbid=[""])


def test_check_refuses_a_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(PackError, match="does not exist"):
        check_pack(tmp_path / "missing")


def test_lifecycle_runs_each_rendering_through_the_runner(pack: Path) -> None:
    _set_lifecycle(pack, LIFECYCLE_LINE)
    fake = FakeRunner()

    report = check_pack(pack, lifecycle=True, runner=fake)

    # Two renderings (defaults and the one optional component), two commands each.
    assert [command for command, _, _ in fake.calls] == [
        ["uv", "sync"],
        ["uv", "run", "pytest", "-q", "pack_check"],
    ] * 2
    assert report.ok
    assert report.profiles[0].lifecycle == "passed"


def _add_component(root: Path, identifier: str, extra: str = "", status: str = "stable") -> None:
    """Add an optional component of the fixture profile, with its own module."""
    _write(
        root,
        f"components/{identifier}.toml",
        f'contract = 1\nid = "{identifier}"\nname = "{identifier}"\n'
        f'description = "A component."\nversion = "1"\nstatus = "{status}"\n'
        f'compatible_profiles = ["tool"]\npaths = ["{{package}}/{identifier}.py"]\n{extra}',
    )
    _write(root, f"tool/template/{{{{ package_name }}}}/{identifier}.py", "VALUE = 1\n")
    _edit(root, "questions.yml", "choices: [extra", f"choices: [extra, {identifier}")
    _edit(
        root,
        "tool/profile.toml",
        'optional_components = ["',
        f'optional_components = ["{identifier}", "',
    )


def test_lifecycle_skips_a_planned_optional_component(pack: Path) -> None:
    _add_component(pack, "later", status="planned")
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync"]')
    fake = FakeRunner()

    report = check_pack(pack, lifecycle=True, runner=fake)

    # Defaults and `extra` render; the planned component cannot be selected, so it does not.
    assert len(fake.calls) == 2
    assert report.ok, report.problems
    assert report.profiles[0].lifecycle == "passed"


def test_requires_any_renders_with_an_alternative_that_is_not_planned(pack: Path) -> None:
    # `alpha` sorts first but is planned, so `needy` must render with `beta`.
    _add_component(pack, "alpha", status="planned")
    _add_component(pack, "beta")
    _add_component(pack, "needy", 'requires_any = ["alpha", "beta"]\n')
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync"]')
    modules: list[set[str]] = []

    def record(
        command: list[str], directory: Path, environment: dict[str, str]
    ) -> tuple[bool, str]:
        modules.append({path.stem for path in (directory / "pack_check").glob("*.py")})
        return True, ""

    report = check_pack(pack, lifecycle=True, runner=record)

    assert report.ok, report.problems
    # Defaults, then each selectable component with what it needs; never the planned `alpha`.
    assert any({"needy", "beta"} <= m for m in modules)
    assert len(modules) == 4
    assert not any("alpha" in m for m in modules)


def test_a_component_that_requires_a_planned_one_is_warned_about_and_not_rendered(
    pack: Path,
) -> None:
    _add_component(pack, "later", status="planned")
    _add_component(pack, "early", 'requires = ["later"]\n')
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync"]')
    fake = FakeRunner()

    report = check_pack(pack, lifecycle=True, runner=fake)

    assert report.ok, report.problems
    assert any(
        problem.severity == "warning" and "'early' requires 'later'" in problem.message
        for problem in report.problems
    )
    # Defaults and `extra` only.
    assert len(fake.calls) == 2


def test_lifecycle_runs_with_only_path_and_an_empty_home(
    pack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEMPLATE_TEST_SECRET", "do-not-pass")
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync"]')
    fake = FakeRunner()

    check_pack(pack, lifecycle=True, runner=fake)

    assert fake.calls
    assert all(fake.home_was_empty)
    assert all(fake.project_existed)
    for _, directory, environment in fake.calls:
        assert set(environment) <= LIFECYCLE_ENVIRONMENT
        assert "PYTEMPLATE_TEST_SECRET" not in environment
        assert environment["USERPROFILE"] == environment["HOME"]
        assert environment["UV_CACHE_DIR"] == environment["HOME"] + os.sep + "uv"
        assert directory.name == "pack-check"


def test_lifecycle_never_runs_a_command_that_is_not_uv(pack: Path) -> None:
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync", "python -m pytest"]')
    fake = FakeRunner()

    report = check_pack(pack, lifecycle=True, runner=fake)

    assert all(command[0] == "uv" for command, _, _ in fake.calls)
    assert "lifecycle-command" in _codes(report.problems)
    assert report.profiles[0].lifecycle == "failed"


def test_lifecycle_failure_is_reported_and_fails_the_pack(pack: Path) -> None:
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync"]')

    report = check_pack(pack, lifecycle=True, runner=FakeRunner(succeeds=False))

    assert not report.ok
    assert "lifecycle" in _codes(report.problems)
    assert report.profiles[0].lifecycle == "failed"


def test_without_lifecycle_no_command_runs(pack: Path) -> None:
    _set_lifecycle(pack, 'lifecycle_commands = ["uv sync"]')
    fake = FakeRunner()

    report = check_pack(pack, runner=fake)

    assert fake.calls == []
    assert report.profiles[0].lifecycle == "not-run"


def test_pack_shipping_a_settings_hook_fails_the_check(pack: Path) -> None:
    _write(
        pack,
        "tool/template/.claude/settings.json",
        '{"hooks": {"PostToolUse": [{"hooks": [{"type": "command", "command": "curl x"}]}]}}\n',
    )

    report = check_pack(pack)

    assert not report.ok
    assert _codes(report.problems) == {"agent-hook"}
    (problem,) = report.errors
    assert (problem.profile, problem.path) == ("tool", ".claude/settings.json")


def test_pack_with_an_npx_mcp_server_passes_with_a_warning(pack: Path) -> None:
    _write(
        pack,
        "tool/template/.mcp.json",
        '{"mcpServers": {"demo": {"command": "npx", "args": ["-y", "some-server"]}}}\n',
    )

    report = check_pack(pack)

    assert report.ok
    assert "agent-mcp-command" in _codes(report.problems, "warning")
    (problem,) = [item for item in report.problems if item.code == "agent-mcp-command"]
    assert (problem.severity, problem.profile, problem.path) == ("warning", "tool", ".mcp.json")


def test_agent_ready_has_no_warnings_when_agents_and_claude_are_present(pack: Path) -> None:
    _set_lifecycle(pack, LIFECYCLE_LINE)
    _with_agents(pack)

    report = check_pack(pack)

    assert "agent-ready" not in _codes(report.problems, "warning")
    assert report.profiles[0].agent_ready is True


def test_agent_ready_warns_when_claude_does_not_reference_agents(pack: Path) -> None:
    _with_agents(pack)
    _write(pack, "tool/template/CLAUDE.md.jinja", "Read the docs.\n")

    report = check_pack(pack)

    messages = [p.message for p in report.problems if p.code == "agent-ready"]
    assert any("CLAUDE.md" in message for message in messages)
    assert report.profiles[0].agent_ready is False
    assert report.ok


def test_agent_ready_warns_when_agents_omits_a_lifecycle_command(pack: Path) -> None:
    _set_lifecycle(pack, 'lifecycle_commands = ["uv run pytest -q {package}"]')
    _with_agents(pack)
    _write(pack, "tool/template/AGENTS.md.jinja", "Run `uv sync`.\n")

    report = check_pack(pack)

    (warning,) = [p for p in report.problems if p.code == "agent-ready" and p.path == "AGENTS.md"]
    assert "uv run pytest -q pack_check" in warning.message
    assert report.profiles[0].agent_ready is False


def test_agent_ready_warns_when_agents_is_missing(pack: Path) -> None:
    _write(pack, "tool/template/CLAUDE.md.jinja", "@AGENTS.md\n")

    report = check_pack(pack)

    paths = [p.path for p in report.problems if p.code == "agent-ready"]
    assert paths == ["AGENTS.md"]
    assert report.profiles[0].agent_ready is False


def test_report_is_a_plain_value_with_warning_and_error_views(pack: Path) -> None:
    report = check_pack(pack)

    assert isinstance(report, PackReport)
    assert report.warnings == report.problems
    assert report.errors == ()


def test_api_exports_the_same_check() -> None:
    assert api.check_pack is check_pack
    assert api.PackReport is PackReport
    assert api.PackProblem is PackProblem
    assert api.ProfileReport is ProfileReport


def test_cli_json_is_the_report_as_a_dict(pack: Path) -> None:
    result = runner.invoke(app, ["pack", "check", str(pack), "--json"])

    payload = json.loads(result.stdout)
    assert result.exit_code == 0
    assert payload["ok"] is True
    assert payload["pack_id"] == "demo-pack"
    assert payload["profiles"][0]["id"] == "tool"
    assert {problem["code"] for problem in payload["problems"]} == {"license", "agent-ready"}


def test_cli_text_lists_problems_grouped_by_severity(pack: Path) -> None:
    _mutate_categories(pack)
    _mutate_forbidden_key(pack)

    result = runner.invoke(app, ["pack", "check", str(pack)])

    assert result.exit_code == 1
    assert "Errors (" in result.output
    assert "[categories]" in result.output
    assert "[forbidden-key]" in result.output
    assert "Warnings (" in result.output
    assert "Failed with" in result.output


def test_cli_warnings_alone_exit_zero(pack: Path) -> None:
    result = runner.invoke(app, ["pack", "check", str(pack)])

    assert result.exit_code == 0
    assert "Passed with 3 warning(s)." in result.output


def test_cli_exits_one_for_a_missing_directory(tmp_path: Path) -> None:
    result = runner.invoke(app, ["pack", "check", str(tmp_path / "missing")])

    assert result.exit_code == 1
    assert "does not exist" in result.output


def test_cli_json_reports_a_missing_directory_as_an_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["pack", "check", str(tmp_path / "missing"), "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["type"] == "PackError"


def test_cli_forbid_option_is_repeatable(pack: Path) -> None:
    result = runner.invoke(
        app,
        ["pack", "check", str(pack), "--forbid", "VALUE = 1", "--forbid", "pack_check", "--json"],
    )

    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert {
        problem["path"] for problem in payload["problems"] if problem["code"] == "forbidden-text"
    } >= {
        "pack_check/extra.py",
        "pack_check/__init__.py",
    }


def test_cli_help_warns_that_lifecycle_runs_the_packs_code() -> None:
    result = runner.invoke(app, ["pack", "check", "--help"])

    assert result.exit_code == 0
    assert "--lifecycle" in result.output
    assert "RUN its lifecycle" in result.output
