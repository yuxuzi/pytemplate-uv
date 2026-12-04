"""Tests for `pytemplate search`: ranking, sources, and refusals, offline over fixtures."""

from __future__ import annotations

import datetime as dt
import json
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from cli_runner import make_runner

from pytemplate import api, search
from pytemplate.main import app
from pytemplate.search import SearchError

TODAY = dt.date(2026, 12, 4)

# One hub entry per pack, as pytemplate-hub writes them under index/OWNER/PACK.toml.
ENTRIES: dict[str, str] = {
    "yuxuzi/background-worker": """
format = 1
repository = "https://github.com/yuxuzi/background-worker"
name = "Background workers"
description = "Typed job workers with retries and backoff; tests need no broker."
categories = ["worker"]
keywords = ["worker", "jobs", "queue", "retry"]

[[versions]]
tag = "v1.0.0"
commit = "13c7c022638b96363fce505a23b94adc201b9082"
digest = "8077f8d6abebbfb3f1e407423214ba2b4059f284b7d5647734420954931a90da"
pack_version = "1.0.0"
license = "MIT"
checked_with = "pytemplate-uv==3.2.0"
[[versions.profiles]]
id = "worker"
lifecycle = "passed"

[[versions]]
tag = "v1.1.0"
commit = "13e01d66dda6f9c53030430c37d93e5b4ba868f3"
digest = "fdc55d62db9100042b9aa50ec7ea53b67484815bd1867da3d438060c6b2b9dcc"
pack_version = "1.1.0"
license = "MIT"
checked_with = "pytemplate-uv==3.6.0"
checked_on = 2026-11-25
[[versions.profiles]]
id = "worker"
lifecycle = "passed"
name = "Background worker"
kind = "service"
dependencies = []
description = "An asyncio job worker with an in-memory queue and graceful shutdown."

[[versions]]
tag = "v1.2.0"
commit = "2222222222222222222222222222222222222222"
digest = "3333333333333333333333333333333333333333333333333333333333333333"
pack_version = "1.2.0"
license = "MIT"
checked_with = "pytemplate-uv==3.7.0"
checked_on = 2026-12-01
yanked = "retry bug, use v1.1.0"
[[versions.profiles]]
id = "worker"
lifecycle = "passed"
name = "Background worker"
kind = "service"
dependencies = []
description = "A yanked version."
""",
    "yuxuzi/data-pipeline": """
format = 1
repository = "https://github.com/yuxuzi/data-pipeline"
name = "Data pipelines"
description = "Typed extract-transform-load pipelines with tested steps."
categories = ["data"]
keywords = ["etl", "pipeline", "duckdb", "polars"]

[[versions]]
tag = "v1.1.0"
commit = "4444444444444444444444444444444444444444"
digest = "5555555555555555555555555555555555555555555555555555555555555555"
pack_version = "1.1.0"
license = "Apache-2.0"
checked_with = "pytemplate-uv==3.6.0"
checked_on = 2026-11-25
reviewed_by = "Ada Lovelace"
tier = "reviewed"
[[versions.profiles]]
id = "etl"
lifecycle = "passed"
name = "ETL pipeline"
kind = "batch"
dependencies = ["duckdb"]
description = "Extract, transform, and load with DuckDB."
""",
    "yuxuzi/quant-baseline": """
format = 1
repository = "https://github.com/yuxuzi/quant-baseline"
name = "Quant baseline"
description = "A backtest project with factor signals and reproducible reports."
categories = ["quant"]
keywords = ["backtest", "factors", "signals"]

[[versions]]
tag = "v1.0.0"
commit = "6666666666666666666666666666666666666666"
digest = "7777777777777777777777777777777777777777777777777777777777777777"
pack_version = "1.0.0"
license = "MIT"
checked_with = "pytemplate-uv==3.5.0"
checked_on = 2026-06-01
[[versions.profiles]]
id = "research"
lifecycle = "passed"
name = "Research"
kind = "library"
dependencies = ["pandas"]
description = "Research code without notebooks."
""",
    "acme/cli-tool": """
format = 1
repository = "https://github.com/acme/cli-tool"
name = "Command-line tool"
description = "A typer command with a test suite and a release workflow."
categories = ["cli"]
keywords = ["cli", "typer"]

[[versions]]
tag = "v0.2.0"
commit = "8888888888888888888888888888888888888888"
digest = "9999999999999999999999999999999999999999999999999999999999999999"
pack_version = "0.2.0"
license = "MIT"
checked_with = "pytemplate-uv==3.6.0"
[[versions.profiles]]
id = "cli"
lifecycle = "not-run"
name = "CLI"
""",
    "yuxuzi/old-template": """
format = 1
repository = "https://github.com/yuxuzi/old-template"
name = "Old template"
description = "A retired starter."
categories = ["cli"]
keywords = ["starter"]

[[versions]]
tag = "v0.1.0"
commit = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
digest = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
pack_version = "0.1.0"
license = "MIT"
checked_with = "pytemplate-uv==3.0.0"
yanked = "retired"
[[versions.profiles]]
id = "python"
lifecycle = "passed"
""",
}

LABELS = [
    {"id": "cli", "label": "Command-line apps"},
    {"id": "data", "label": "Data pipelines"},
    {"id": "quant", "label": "Quant research"},
    {"id": "worker", "label": "Background workers"},
]


def _write_entries(root: Path, entries: dict[str, str] = ENTRIES) -> Path:
    """Write the hub entries under ``root/index`` and return that directory."""
    index = root / "index"
    for key, text in entries.items():
        owner, pack = key.split("/")
        (index / owner).mkdir(parents=True, exist_ok=True)
        (index / owner / f"{pack}.toml").write_text(text, encoding="utf-8")
    return index


def _index_document(format_: int = 1) -> dict[str, Any]:
    """Build the index.json for the same entries, so both sources hold the same packs."""
    packs = []
    for key, text in ENTRIES.items():
        owner, pack = key.split("/")
        packs.append({"id": pack, "owner": owner, **tomllib.loads(text)})
    return {"format": format_, "built_on": "2026-12-04", "categories": LABELS, "packs": packs}


def _write_index(path: Path, format_: int = 1) -> Path:
    """Write the fixture index.json; TOML dates become ISO strings, as the website writes them."""
    path.write_text(json.dumps(_index_document(format_), default=str), encoding="utf-8")
    return path


@pytest.fixture
def sources(tmp_path: Path) -> tuple[Path, Path]:
    """Return the fixture index file and the fixture entry directory with the same packs."""
    return _write_index(tmp_path / "index.json"), _write_entries(tmp_path / "clone")


def _ids(report: search.SearchReport) -> list[str]:
    return [result.id for result in report.results]


def _without_source(report: search.SearchReport) -> dict[str, Any]:
    data = report.to_dict()
    data.pop("source")
    return data


def test_default_source_is_the_hub_website_index() -> None:
    assert search.DEFAULT_SEARCH_URL == "https://yuxuzi.github.io/pytemplate-hub/index.json"


def test_file_and_directory_sources_give_the_same_results(sources: tuple[Path, Path]) -> None:
    index_file, entries = sources
    for words in ((), ("pipeline",), ("worker", "jobs"), ("typed",), ("quant", "data")):
        from_file = search.search(words, index=str(index_file), today=TODAY)
        from_dir = search.search(words, index=str(entries), today=TODAY)
        assert _without_source(from_file) == _without_source(from_dir), words
        assert from_file.source.kind == "file"
        assert from_dir.source.kind == "directory"


def test_empty_query_orders_by_trust_then_name(sources: tuple[Path, Path]) -> None:
    report = search.search(index=str(sources[0]), today=TODAY)

    # reviewed first, then all profiles passed (by name), then the rest
    assert _ids(report) == [
        "yuxuzi/data-pipeline",
        "yuxuzi/background-worker",
        "yuxuzi/quant-baseline",
        "acme/cli-tool",
    ]
    assert report.total == 4


def test_words_match_more_words_first(sources: tuple[Path, Path]) -> None:
    report = search.search(("pipeline", "typed"), index=str(sources[0]), today=TODAY)

    assert _ids(report) == ["yuxuzi/data-pipeline", "yuxuzi/background-worker"]
    assert report.results[0].matched == ("pipeline", "typed")
    assert report.results[0].score == 4  # 3 for the keyword and name, 1 for the description
    assert report.results[1].matched == ("typed",)


def test_trust_breaks_a_tie_on_words_and_score(sources: tuple[Path, Path]) -> None:
    # Both packs match one word on the pack id or category at weight 3; data-pipeline is reviewed.
    report = search.search(("quant", "data"), index=str(sources[0]), today=TODAY)

    assert _ids(report) == ["yuxuzi/data-pipeline", "yuxuzi/quant-baseline"]
    assert [result.score for result in report.results] == [3, 3]


def test_name_breaks_a_tie_after_trust(sources: tuple[Path, Path]) -> None:
    report = search.search(("worker", "factors"), index=str(sources[0]), today=TODAY)

    assert _ids(report) == ["yuxuzi/background-worker", "yuxuzi/quant-baseline"]


def test_description_only_matches_score_one(sources: tuple[Path, Path]) -> None:
    report = search.search(("typed",), index=str(sources[0]), today=TODAY)

    assert [result.score for result in report.results] == [1, 1]
    assert _ids(report) == ["yuxuzi/data-pipeline", "yuxuzi/background-worker"]


def test_a_pack_matching_no_word_is_left_out(sources: tuple[Path, Path]) -> None:
    report = search.search(("nomatchatall",), index=str(sources[0]), today=TODAY)

    assert report.results == ()
    assert report.total == 0


def test_limit_caps_results_and_total_counts_all(sources: tuple[Path, Path]) -> None:
    report = search.search(index=str(sources[0]), limit=2, today=TODAY)

    assert len(report.results) == 2
    assert report.total == 4
    assert report.limit == 2


def test_limit_below_one_is_refused(sources: tuple[Path, Path]) -> None:
    with pytest.raises(SearchError, match="at least 1"):
        search.search(index=str(sources[0]), limit=0, today=TODAY)


def test_category_filters_and_unknown_one_gets_a_suggestion(sources: tuple[Path, Path]) -> None:
    index_file = str(sources[0])

    quant = search.search(category="quant", index=index_file, today=TODAY)
    assert _ids(quant) == ["yuxuzi/quant-baseline"]
    assert quant.category == "quant"
    with pytest.raises(SearchError, match="Did you mean 'quant'"):
        search.search(category="quantum", index=index_file, today=TODAY)


def test_category_is_checked_before_the_index_is_read(tmp_path: Path) -> None:
    with pytest.raises(SearchError, match="Unknown category 'frontend'") as caught:
        search.search(category="frontend", index=str(tmp_path / "missing.json"))

    assert "No index" not in str(caught.value)


def test_yanked_versions_are_skipped(sources: tuple[Path, Path]) -> None:
    report = search.search(index=str(sources[0]), today=TODAY)

    background = next(result for result in report.results if result.pack == "background-worker")
    assert background.tag == "v1.1.0"
    assert background.use == "-h yuxuzi/background-worker@v1.1.0"
    assert "old-template" not in [result.pack for result in report.results]


def test_result_carries_freshness_and_profiles(sources: tuple[Path, Path]) -> None:
    report = search.search(("pipeline",), index=str(sources[0]), today=TODAY)

    (result,) = report.results
    assert result.checked_on == dt.date(2026, 11, 25)
    assert result.age_days == 9
    assert result.checked_with == "pytemplate-uv==3.6.0"
    assert result.tier == "reviewed"
    assert result.reviewed_by == "Ada Lovelace"
    assert result.license == "Apache-2.0"
    assert result.repository == "https://github.com/yuxuzi/data-pipeline"
    assert result.to_dict()["profiles"] == [
        {
            "id": "etl",
            "name": "ETL pipeline",
            "kind": "batch",
            "lifecycle": "passed",
            "dependencies": ["duckdb"],
        }
    ]
    assert result.to_dict()["use"] == "-h yuxuzi/data-pipeline@v1.1.0"


def test_undated_version_has_no_age(sources: tuple[Path, Path]) -> None:
    report = search.search(("cli",), index=str(sources[0]), today=TODAY)

    (result,) = report.results
    assert result.checked_on is None
    assert result.age_days is None


def test_category_labels_match_in_the_index_only(sources: tuple[Path, Path]) -> None:
    index_file, entries = sources

    assert _ids(search.search(("apps",), index=str(index_file), today=TODAY)) == ["acme/cli-tool"]
    assert search.search(("apps",), index=str(entries), today=TODAY).results == ()


def test_format_two_is_refused_for_an_index_file(tmp_path: Path) -> None:
    index_file = _write_index(tmp_path / "index.json", format_=2)

    with pytest.raises(SearchError, match="format 2"):
        search.search(index=str(index_file))


def test_format_two_is_refused_for_an_entry(tmp_path: Path) -> None:
    entries = _write_entries(
        tmp_path, {"yuxuzi/background-worker": ENTRIES["yuxuzi/background-worker"]}
    )
    path = entries / "yuxuzi" / "background-worker.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("format = 1", "format = 2"))

    with pytest.raises(SearchError, match="format 2"):
        search.search(index=str(entries))


def test_entry_outside_an_owner_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "loose.toml").write_text(ENTRIES["acme/cli-tool"], encoding="utf-8")

    with pytest.raises(SearchError, match="OWNER/PACK.toml"):
        search.search(index=str(tmp_path / "index"))


def test_index_larger_than_16_mib_is_not_read(tmp_path: Path) -> None:
    big = tmp_path / "index.json"
    with big.open("wb") as handle:
        handle.truncate(16 * 1024 * 1024 + 1)

    with pytest.raises(SearchError, match="larger than 16 MiB"):
        search.search(index=str(big))


def test_missing_source_says_what_to_pass(tmp_path: Path) -> None:
    with pytest.raises(SearchError, match="No index at"):
        search.search(index=str(tmp_path / "nowhere"))


def test_unreachable_website_names_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*args: object, **kwargs: object) -> None:
        raise urllib.error.URLError(OSError("no route to host"))

    monkeypatch.setattr(urllib.request, "urlopen", unreachable)

    with pytest.raises(SearchError) as caught:
        search.search(["pipeline"], today=TODAY)

    message = str(caught.value)
    assert "Could not read the pytemplate-hub index" in message
    assert "no route to host" in message
    assert "git clone --depth 1 https://github.com/yuxuzi/pytemplate-hub" in message
    assert "--index pytemplate-hub/index" in message


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        return self._body if size < 0 else self._body[:size]


def test_environment_variable_replaces_the_default_url(
    sources: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    requested: list[str] = []
    body = sources[0].read_bytes()

    def fake_urlopen(url: str, timeout: float) -> _Response:
        requested.append(url)
        assert timeout == 120.0
        return _Response(body)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv(search.SEARCH_URL_ENV, "https://mirror.example.com/hub/index.json")

    report = search.search(["pipeline"], today=TODAY)

    assert requested == ["https://mirror.example.com/hub/index.json"]
    assert report.source.kind == "url"
    assert report.source.bytes_read == len(body)
    assert _ids(report) == ["yuxuzi/data-pipeline"]


def test_explicit_index_overrides_the_environment(
    sources: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(search.SEARCH_URL_ENV, "https://mirror.example.com/index.json")

    report = search.search(index=str(sources[0]), today=TODAY)

    assert report.source.kind == "file"


runner = make_runner()


def test_api_exports_the_same_search() -> None:
    assert api.search is search.search
    assert api.SearchError is SearchError
    assert "search" in api.__all__


def test_cli_json_prints_the_results_and_the_source(sources: tuple[Path, Path]) -> None:
    result = runner.invoke(app, ["search", "pipeline", "--index", str(sources[0]), "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["source"]["kind"] == "file"
    assert payload["total"] == 1
    (listed,) = payload["results"]
    assert listed["id"] == "yuxuzi/data-pipeline"
    assert listed["use"] == "-h yuxuzi/data-pipeline@v1.1.0"
    assert listed["matched"] == ["pipeline"]


def test_cli_text_is_a_table_and_the_listed_line(sources: tuple[Path, Path]) -> None:
    result = runner.invoke(app, ["search", "--index", str(sources[1]), "--limit", "2"])

    assert result.exit_code == 0, result.output
    assert "Pack" in result.output
    assert "Listed means the automated checks passed, not that the pack was reviewed" in (
        result.output
    )
    assert "Showing 2 of 4." in result.output


def test_cli_no_match_exits_zero(sources: tuple[Path, Path]) -> None:
    result = runner.invoke(app, ["search", "zzzz", "--index", str(sources[0])])

    assert result.exit_code == 0
    assert "No listed pack matches" in result.output


def test_cli_unknown_category_exits_one_with_a_suggestion(sources: tuple[Path, Path]) -> None:
    result = runner.invoke(app, ["search", "--category", "quantum", "--index", str(sources[0])])

    assert result.exit_code == 1
    assert "Did you mean 'quant'?" in result.output


def test_cli_json_error_has_the_error_shape(sources: tuple[Path, Path]) -> None:
    result = runner.invoke(app, ["search", "--limit", "0", "--index", str(sources[0]), "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["error"]["type"] == "SearchError"
    assert "at least 1" in payload["error"]["message"]


def test_cli_unreachable_website_exits_one_and_names_the_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreachable(*args: object, **kwargs: object) -> None:
        raise urllib.error.URLError(OSError("timed out"))

    monkeypatch.setattr(urllib.request, "urlopen", unreachable)

    result = runner.invoke(app, ["search", "pipeline"])

    assert result.exit_code == 1
    assert "git clone --depth 1 https://github.com/yuxuzi/pytemplate-hub" in result.output
    assert "--index pytemplate-hub/index" in result.output


def test_a_checked_on_datetime_counts_as_its_day_and_age_is_never_negative(
    tmp_path: Path,
) -> None:
    key = "yuxuzi/background-worker"
    entry = ENTRIES[key].replace("checked_on = 2026-11-25", "checked_on = 2026-12-05T01:00:00Z")
    index = _write_entries(tmp_path, {key: entry})

    (result,) = search.search(index=str(index), today=TODAY).results

    assert result.checked_on == dt.date(2026, 12, 5)
    assert result.age_days == 0


def test_cli_a_bad_git_timeout_is_a_refusal_not_a_crash(
    sources: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEMPLATE_GIT_TIMEOUT", "invalid")

    result = runner.invoke(
        app, ["search", "--index", "https://mirror.example.com/index.json", "--json"]
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert "PYTEMPLATE_GIT_TIMEOUT" in payload["error"]["message"]
