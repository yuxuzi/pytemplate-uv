"""Tests for `pytemplate pack init` and `pytemplate.pack_init`. All offline."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from cli_runner import make_runner
from conftest import write_pack

from pytemplate.errors import PackError, RequestError
from pytemplate.hub import HubPin
from pytemplate.main import app
from pytemplate.pack_check import check_pack
from pytemplate.pack_init import init_pack
from pytemplate.packs import pack_digest, read_pack_manifest
from pytemplate.profiles import bundled_catalog

runner = make_runner()

MIT_TEXT = "MIT License\n\nCopyright (c) 2026 Example Author\n"


def _license(root: Path) -> None:
    (root / "LICENSE").write_text(MIT_TEXT, encoding="utf-8")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize("source", [None, "bundled:python", "bundled:library", "bundled:fastapi"])
def test_each_source_passes_check_pack(tmp_path: Path, source: str | None) -> None:
    dest = tmp_path / "my-pack"

    init_pack(dest, source)

    report = check_pack(dest)
    assert report.ok, report.errors
    assert report.pack_id == "my-pack"
    assert report.pack_version == "0.1.0"


def test_every_bundled_profile_becomes_a_standalone_pack_that_passes(tmp_path: Path) -> None:
    for profile in bundled_catalog().profiles:
        dest = tmp_path / f"from-{profile.identifier}"

        init_pack(dest, f"bundled:{profile.identifier}")

        report = check_pack(dest)
        assert report.ok, (profile.identifier, report.errors)
        assert [item.id for item in report.profiles] == [profile.identifier]


def test_the_minimal_pack_warns_only_about_the_license(tmp_path: Path) -> None:
    dest = tmp_path / "starter-pack"

    report = init_pack(dest)
    checked = check_pack(dest)

    assert report.origin == "minimal pack"
    assert not (dest / "LICENSE").exists()  # D4: the author chooses the license
    assert checked.ok
    assert [problem.code for problem in checked.problems] == ["license"]


def test_the_minimal_pack_agent_guidance_lists_the_lifecycle_commands(tmp_path: Path) -> None:
    dest = tmp_path / "starter-pack"

    init_pack(dest)
    report = check_pack(dest)

    (profile,) = report.profiles
    assert profile.agent_ready is True
    assert profile.lifecycle == "not-run"


def test_a_bundled_copy_is_mit_licensed_and_says_where_it_came_from(tmp_path: Path) -> None:
    dest = tmp_path / "fund-api"

    report = init_pack(dest, "bundled:fastapi")

    assert report.origin == "bundled profile fastapi"
    assert (dest / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
    readme = (dest / "README.md").read_text(encoding="utf-8")
    assert "Adapted from pytemplate-uv" in readme
    assert "`fastapi`" in readme


def test_a_bundled_copy_keeps_only_its_components_and_narrows_them(tmp_path: Path) -> None:
    dest = tmp_path / "service"

    init_pack(dest, "bundled:library")

    shipped = sorted(path.stem for path in (dest / "components").glob("*.toml"))
    expected = sorted(bundled_catalog().profile("library").optional_components)
    assert shipped == expected
    for path in (dest / "components").glob("*.toml"):
        assert 'compatible_profiles = ["library"]' in path.read_text(encoding="utf-8")


def _local_pack(root: Path) -> Path:
    write_pack(root)
    _license(root)
    (root / "README.md").write_text("# Demo\n\nThe original pack.\n", encoding="utf-8")
    return root


def test_a_copy_of_a_local_pack_keeps_its_license_and_resets_its_identity(tmp_path: Path) -> None:
    source = _local_pack(tmp_path / "source")
    dest = tmp_path / "fork"

    report = init_pack(dest, str(source))

    manifest = read_pack_manifest(dest)
    assert (manifest.id, manifest.name, manifest.version) == ("fork", "fork", "0.1.0")
    assert manifest.description == "A pack used by the tests."
    assert (dest / "LICENSE").read_text(encoding="utf-8") == MIT_TEXT
    readme = (dest / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("# Demo")
    assert f"Adapted from {source.resolve()}." in readme
    assert "LICENSE" in report.files
    assert check_pack(dest).ok


def test_a_copy_from_a_git_repository_records_the_commit(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    source = _local_pack(tmp_path / "source")
    _git(source, "init", "-q")
    _git(source, "add", ".")
    _git(source, "commit", "-q", "-m", "pack")
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=source, check=True, capture_output=True, text=True
    ).stdout.strip()
    dest = tmp_path / "from-git"

    init_pack(dest, source.as_uri())

    readme = (dest / "README.md").read_text(encoding="utf-8")
    assert f"(commit {commit})." in readme
    assert (dest / "LICENSE").is_file()
    assert read_pack_manifest(dest).id == "from-git"


def test_a_non_empty_destination_is_refused_and_left_alone(tmp_path: Path) -> None:
    dest = tmp_path / "occupied"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine", encoding="utf-8")

    with pytest.raises(PackError, match="not empty"):
        init_pack(dest)

    assert sorted(path.name for path in dest.iterdir()) == ["keep.txt"]


def test_a_file_at_the_destination_is_refused(tmp_path: Path) -> None:
    dest = tmp_path / "a-file"
    dest.write_text("x", encoding="utf-8")

    with pytest.raises(PackError, match="not a folder"):
        init_pack(dest)


def test_an_empty_existing_folder_is_allowed(tmp_path: Path) -> None:
    dest = tmp_path / "empty-now"
    dest.mkdir()

    init_pack(dest)

    assert (dest / "pytemplate-pack.toml").is_file()


def test_a_folder_name_that_is_not_a_slug_is_refused(tmp_path: Path) -> None:
    with pytest.raises(PackError, match="cannot be a pack id"):
        init_pack(tmp_path / "My Pack")

    assert not (tmp_path / "My Pack").exists()


def test_an_unknown_source_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    dest = tmp_path / "never"

    with pytest.raises(PackError, match="not bundled:PROFILE"):
        init_pack(dest, "./no-such-pack")

    assert not dest.exists()


def test_an_unknown_bundled_profile_is_a_request_error(tmp_path: Path) -> None:
    with pytest.raises(RequestError, match="Unknown profile"):
        init_pack(tmp_path / "nope", "bundled:nonsense")


def test_a_source_that_runs_copier_code_is_refused_before_copying(tmp_path: Path) -> None:
    source = _local_pack(tmp_path / "source")
    copier = source / "copier.yml"
    copier.write_text('_tasks: ["echo hi"]\n' + copier.read_text(encoding="utf-8"))
    dest = tmp_path / "refused"

    with pytest.raises(PackError, match="_tasks"):
        init_pack(dest, str(source))

    assert not dest.exists()


def test_a_source_with_a_symbolic_link_is_refused(tmp_path: Path) -> None:
    source = _local_pack(tmp_path / "source")
    try:
        os.symlink(source / "questions.yml", source / "linked.yml")
    except OSError:
        pytest.skip("this platform cannot create symbolic links")
    dest = tmp_path / "refused"

    with pytest.raises(PackError, match="symlink"):
        init_pack(dest, str(source))

    assert not dest.exists()


def _listed_pack(tmp_path: Path) -> tuple[Path, HubPin]:
    """Return a source pack and the hub pins that describe it, with a digest that matches it."""
    source = _local_pack(tmp_path / "listed-source")
    pin = HubPin(
        pack="owner/pack",
        repository="https://github.com/owner/pack",
        tag="v1.0.0",
        commit="a" * 40,
        digest=pack_digest(source),
    )
    return source, pin


def test_a_hub_pack_is_fetched_by_its_pins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, pin = _listed_pack(tmp_path)
    fetched: list[tuple[str, str | None]] = []

    def fake_clone(location: str, ref: str | None, destination: Path) -> str:
        fetched.append((location, ref))
        shutil.copytree(source, destination)
        return pin.commit

    monkeypatch.setenv("PYTEMPLATE_NO_CACHE", "1")
    monkeypatch.setattr("pytemplate.pack_init.lookup_hub", lambda spec: pin)
    monkeypatch.setattr("pytemplate.packs._clone", fake_clone)
    dest = tmp_path / "from-hub"

    init_pack(dest, "owner/pack@v1.0.0")

    assert fetched == [("gh:owner/pack", "v1.0.0")]
    readme = (dest / "README.md").read_text(encoding="utf-8")
    assert f"Adapted from owner/pack v1.0.0 (commit {'a' * 40})." in readme
    assert (dest / "LICENSE").is_file()
    assert read_pack_manifest(dest).id == "from-hub"
    assert check_pack(dest).ok


def test_a_hub_pack_whose_files_changed_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, pin = _listed_pack(tmp_path)
    tampered = HubPin(
        pack=pin.pack,
        repository=pin.repository,
        tag=pin.tag,
        commit=pin.commit,
        digest="0" * 64,
    )

    def fake_clone(location: str, ref: str | None, destination: Path) -> str:
        shutil.copytree(source, destination)
        return pin.commit

    monkeypatch.setenv("PYTEMPLATE_NO_CACHE", "1")
    monkeypatch.setattr("pytemplate.pack_init.lookup_hub", lambda spec: tampered)
    monkeypatch.setattr("pytemplate.packs._clone", fake_clone)
    dest = tmp_path / "refused"

    with pytest.raises(PackError, match="digest"):
        init_pack(dest, "owner/pack@v1.0.0")

    assert not dest.exists()


def test_the_cli_writes_a_minimal_pack_and_reports_json(tmp_path: Path) -> None:
    dest = tmp_path / "cli-pack"

    result = runner.invoke(app, ["pack", "init", str(dest), "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["pack_id"] == "cli-pack"
    assert "pytemplate-pack.toml" in payload["files"]
    assert check_pack(dest).ok


def test_the_cli_prints_the_next_step_and_the_license_reminder(tmp_path: Path) -> None:
    dest = tmp_path / "cli-text"

    result = runner.invoke(app, ["pack", "init", str(dest)])

    assert result.exit_code == 0, result.output
    assert "No LICENSE was written" in result.output
    assert "pack check" in result.output


def test_the_cli_refuses_a_non_empty_folder_with_exit_one(tmp_path: Path) -> None:
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "file.txt").write_text("x", encoding="utf-8")

    result = runner.invoke(app, ["pack", "init", str(tmp_path / "busy")])
    as_json = runner.invoke(app, ["pack", "init", str(tmp_path / "busy"), "--json"])

    assert result.exit_code == 1
    assert "not empty" in result.output
    assert as_json.exit_code == 1
    assert json.loads(as_json.output)["error"]["type"] == "PackError"


def test_the_packaged_license_is_the_repository_license() -> None:
    import pytemplate

    repository = Path(__file__).resolve().parents[1] / "LICENSE"
    packaged = Path(pytemplate.__file__).resolve().parent / "LICENSE"

    assert packaged.read_bytes() == repository.read_bytes()
