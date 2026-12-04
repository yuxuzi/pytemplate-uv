"""Tests for `pack check --outdated`: the dependency floor check against PyPI. All offline."""

import io
import json
from pathlib import Path
from typing import Any

import pytest
from cli_runner import make_runner

from pytemplate import outdated
from pytemplate.errors import PackError
from pytemplate.main import app
from pytemplate.pack_check import check_pack

runner = make_runner()


class FakeIndex:
    """Answers PyPI lookups from a table and records each name asked for."""

    def __init__(self, versions: dict[str, str]) -> None:
        """Answer with ``versions``; any other name fails like an unreachable index."""
        self.versions = versions
        self.asked: list[str] = []

    def __call__(self, name: str) -> str:
        """Return the release for ``name``, or raise ``PackError``."""
        self.asked.append(name)
        if name not in self.versions:
            raise PackError(f"no release of {name} in the fake index")
        return self.versions[name]


def _outdated_codes(problems: Any) -> list[str]:
    return [problem.message for problem in problems if problem.code == "outdated"]


@pytest.mark.parametrize(
    ("requirement", "expected"),
    [
        ("rich>=13.7", 13),
        ("pydantic>=2", 2),
        ("uvicorn[standard]>=0.32", 0),
        ("pkg==3.1", 3),
        ("pkg~=4.0", 4),
        ("pkg>=1,<3", 1),
        ("pkg<3", None),
        ("typer", None),
        ("pkg!=2", None),
    ],
)
def test_lower_bound_major_reads_the_floor(requirement: str, expected: int | None) -> None:
    assert outdated.lower_bound_major(requirement) == expected


def test_newest_major_and_requirement_name() -> None:
    assert outdated.newest_major("14.0.1") == 14
    assert outdated.newest_major("v2rc1") == 2
    assert outdated.newest_major("latest") is None
    assert outdated.requirement_name("uvicorn[standard] >= 0.32") == "uvicorn"
    assert outdated.requirement_name(">=1") is None


def test_a_dependency_a_major_version_behind_is_warned_about(pack: Path) -> None:
    index = FakeIndex({"pydantic": "3.0.0", "rich": "13.9.0"})

    report = check_pack(pack, latest_version=index)

    assert report.ok
    messages = _outdated_codes(report.problems)
    assert len(messages) == 1
    assert "pydantic>=2" in messages[0]
    assert "3.0.0" in messages[0]
    assert "rich" not in messages[0]


def test_a_floor_in_the_newest_major_is_not_warned_about(pack: Path) -> None:
    index = FakeIndex({"pydantic": "2.9.0", "rich": "13.9.0"})

    report = check_pack(pack, latest_version=index)

    assert _outdated_codes(report.problems) == []


def test_each_name_is_looked_up_once(pack: Path) -> None:
    index = FakeIndex({"pydantic": "3.0.0", "rich": "13.9.0"})

    check_pack(pack, latest_version=index)

    assert sorted(index.asked) == ["pydantic", "rich"]


def test_a_failed_lookup_is_a_warning_and_the_pack_still_passes(pack: Path) -> None:
    report = check_pack(pack, latest_version=FakeIndex({}))

    assert report.ok
    messages = _outdated_codes(report.problems)
    assert messages
    assert all("Could not read the newest release" in message for message in messages)


def test_without_the_hook_nothing_is_read(pack: Path) -> None:
    report = check_pack(pack)

    assert report.ok
    assert _outdated_codes(report.problems) == []


def test_the_cli_reads_pypi_only_with_the_flag(pack: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    index = FakeIndex({"pydantic": "3.0.0", "rich": "13.9.0"})
    monkeypatch.setattr("pytemplate.main.pypi_latest_version", index)

    plain = runner.invoke(app, ["pack", "check", str(pack)])
    checked = runner.invoke(app, ["pack", "check", str(pack), "--outdated"])

    assert plain.exit_code == 0, plain.output
    assert "outdated" not in plain.output
    assert checked.exit_code == 0, checked.output
    assert "[outdated]" in checked.output
    assert "pydantic>=2" in checked.output


def test_pypi_answer_is_read_through_urlopen(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    body = json.dumps({"info": {"version": "14.0.1"}}).encode()

    def fake_urlopen(url: str, timeout: float) -> io.BytesIO:
        seen.append(url)
        assert timeout > 0
        return io.BytesIO(body)

    monkeypatch.setattr(outdated.urllib.request, "urlopen", fake_urlopen)

    assert outdated.pypi_latest_version("rich") == "14.0.1"
    assert seen == ["https://pypi.org/pypi/rich/json"]


@pytest.mark.parametrize("body", [b"not json", b'{"info": {}}', b'{"info": {"version": ""}}'])
def test_a_bad_pypi_answer_is_refused(monkeypatch: pytest.MonkeyPatch, body: bytes) -> None:
    monkeypatch.setattr(outdated.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(body))

    with pytest.raises(PackError, match="release version|PyPI"):
        outdated.pypi_latest_version("rich")


def test_an_unreachable_pypi_is_refused_with_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(url: str, timeout: float) -> None:
        raise OSError("network is down")

    monkeypatch.setattr(outdated.urllib.request, "urlopen", down)

    with pytest.raises(PackError, match="network is down"):
        outdated.pypi_latest_version("rich")


def test_a_dependency_group_floor_is_checked_too(pack: Path) -> None:
    (profile,) = pack.glob("*/profile.toml")
    with profile.open("a", encoding="utf-8") as handle:
        handle.write('\n[dependency_groups]\ndev = ["pytest>=7"]\n')
    index = FakeIndex({"pydantic": "2.9.0", "rich": "13.9.0", "pytest": "9.0.0"})

    report = check_pack(pack, latest_version=index)

    messages = _outdated_codes(report.problems)
    assert len(messages) == 1 and "pytest>=7" in messages[0]
