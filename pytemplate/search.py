"""Search the packs listed on pytemplate-hub: its website index, an index file, or a hub checkout.

The index is read with the standard library, under the timeout that ``--hub`` uses, and at most
16 MiB is read. Entry text is written by pack authors: it is returned as data for the caller to
show, never interpreted. Ranking is deterministic, so the same index and words give the same order.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pytemplate.errors import RequestError
from pytemplate.hub import HUB_SITE
from pytemplate.packs import PACK_CATEGORIES, _git_timeout
from pytemplate.suggestions import did_you_mean

SEARCH_URL_ENV = "PYTEMPLATE_HUB_SEARCH_URL"
DEFAULT_SEARCH_URL = f"{HUB_SITE}index.json"
DEFAULT_LIMIT = 10
INDEX_FORMAT = 1
MAX_READ_BYTES = 16 * 1024 * 1024
MAX_ENTRY_BYTES = 1024 * 1024
FALLBACK = (
    "To search the hub's entries without the website, run `git clone --depth 1 "
    "https://github.com/yuxuzi/pytemplate-hub`, then `pytemplate search --index "
    "pytemplate-hub/index`."
)
_URL_PREFIXES = ("http://", "https://", "file://")
_TOKEN = re.compile(r"[a-z0-9]+")


class SearchError(RequestError):
    """Raised when the index cannot be read or the search request is invalid (CLI exit code 1)."""


@dataclass(frozen=True)
class ProfileSummary:
    """One profile of a listed version, as the index records it."""

    id: str
    name: str | None
    kind: str | None
    lifecycle: str | None
    dependencies: tuple[str, ...]
    description: str | None

    def to_dict(self) -> dict[str, Any]:
        """Return the profile as JSON-ready data."""
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "lifecycle": self.lifecycle,
            "dependencies": list(self.dependencies),
        }


@dataclass(frozen=True)
class _Version:
    tag: str
    license: str | None
    tier: str
    reviewed_by: str | None
    checked_on: dt.date | None
    checked_with: str | None
    profiles: tuple[ProfileSummary, ...]
    yanked: bool


@dataclass(frozen=True)
class _Pack:
    owner: str
    pack: str
    name: str
    description: str
    repository: str
    categories: tuple[str, ...]
    category_labels: tuple[str, ...]
    keywords: tuple[str, ...]
    versions: tuple[_Version, ...]


@dataclass(frozen=True)
class SourceInfo:
    """Where the index was read from, and how many bytes were read."""

    kind: str
    location: str
    bytes_read: int

    def to_dict(self) -> dict[str, Any]:
        """Return the source as JSON-ready data."""
        return {"kind": self.kind, "location": self.location, "bytes_read": self.bytes_read}


@dataclass(frozen=True)
class SearchResult:
    """One listed pack, at its newest version that is not yanked."""

    owner: str
    pack: str
    name: str
    description: str
    categories: tuple[str, ...]
    tag: str
    license: str | None
    tier: str
    reviewed_by: str | None
    repository: str
    checked_on: dt.date | None
    age_days: int | None
    checked_with: str | None
    profiles: tuple[ProfileSummary, ...]
    matched: tuple[str, ...]
    score: int

    @property
    def id(self) -> str:
        """Return ``owner/pack``."""
        return f"{self.owner}/{self.pack}"

    @property
    def use(self) -> str:
        """Return the option that resolves this version: ``-h owner/pack@tag``."""
        return f"-h {self.id}@{self.tag}"

    def to_dict(self) -> dict[str, Any]:
        """Return the result as JSON-ready data."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "categories": list(self.categories),
            "tag": self.tag,
            "license": self.license,
            "tier": self.tier,
            "reviewed_by": self.reviewed_by,
            "repository": self.repository,
            "checked_on": self.checked_on.isoformat() if self.checked_on else None,
            "age_days": self.age_days,
            "checked_with": self.checked_with,
            "profiles": [profile.to_dict() for profile in self.profiles],
            "matched": list(self.matched),
            "score": self.score,
            "use": self.use,
        }


@dataclass(frozen=True)
class SearchReport:
    """The ranked results of one search, with the source that was read."""

    source: SourceInfo
    words: tuple[str, ...]
    category: str | None
    limit: int
    total: int
    results: tuple[SearchResult, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return the report as JSON-ready data."""
        return {
            "source": self.source.to_dict(),
            "query": {"words": list(self.words), "category": self.category, "limit": self.limit},
            "total": self.total,
            "results": [result.to_dict() for result in self.results],
        }


def search(
    words: Sequence[str] = (),
    *,
    index: str | None = None,
    category: str | None = None,
    limit: int = DEFAULT_LIMIT,
    today: dt.date | None = None,
) -> SearchReport:
    """Rank the listed packs against ``words``, the way ``pytemplate search`` does.

    ``index`` is an ``index.json`` URL or file, or a directory of hub entries; it defaults to
    ``PYTEMPLATE_HUB_SEARCH_URL`` and then to the hub website. Each word matches a field when it
    starts a word in that field: 3 for the pack id, name, keywords, or categories (id or label),
    2 for profile ids, names, or dependencies, and 1 for descriptions. Results with more words
    matched come first, then higher scores, then reviewed packs, then packs whose profiles all
    passed, then by name. Yanked versions are skipped.

    Raises ``SearchError`` for an unknown category, a limit below 1, an index that cannot be read,
    or an index whose format is not 1.
    """
    if limit < 1:
        raise SearchError(f"--limit must be at least 1, got {limit}.")
    if category is not None and category not in PACK_CATEGORIES:
        raise SearchError(
            f"Unknown category '{category}'.{did_you_mean(category, PACK_CATEGORIES)} "
            f"Categories: {', '.join(PACK_CATEGORIES)}."
        )
    source = index or os.environ.get(SEARCH_URL_ENV) or DEFAULT_SEARCH_URL
    packs, info = _load(source)
    today = today or dt.date.today()
    query = _words(words)
    ranked: list[tuple[tuple[int, int, int, str, str, str], SearchResult]] = []
    for pack in packs:
        found = _rank(pack, query, category, today)
        if found is not None:
            ranked.append(found)
    ranked.sort(key=lambda item: item[0])
    results = tuple(result for _, result in ranked[:limit])
    return SearchReport(
        source=info,
        words=query,
        category=category,
        limit=limit,
        total=len(ranked),
        results=results,
    )


def _words(raw: Iterable[str]) -> tuple[str, ...]:
    """Split the query into lowercase words, dropping repeats and keeping the first order."""
    words: list[str] = []
    for item in raw:
        for token in _TOKEN.findall(item.lower()):
            if token not in words:
                words.append(token)
    return tuple(words)


def _tokens(texts: Iterable[str | None]) -> list[str]:
    """Return the lowercase words of each text."""
    return [token for text in texts if text for token in _TOKEN.findall(text.lower())]


def _rank(
    pack: _Pack, words: tuple[str, ...], category: str | None, today: dt.date
) -> tuple[tuple[int, int, int, str, str, str], SearchResult] | None:
    if category is not None and category not in pack.categories:
        return None
    version = _newest(pack.versions)
    if version is None:
        return None
    matched, score = _score(pack, version, words)
    if words and not matched:
        return None
    trust = _trust(version)
    result = SearchResult(
        owner=pack.owner,
        pack=pack.pack,
        name=pack.name,
        description=pack.description,
        categories=pack.categories,
        tag=version.tag,
        license=version.license,
        tier=version.tier,
        reviewed_by=version.reviewed_by,
        repository=pack.repository,
        checked_on=version.checked_on,
        age_days=max(0, (today - version.checked_on).days) if version.checked_on else None,
        checked_with=version.checked_with,
        profiles=version.profiles,
        matched=matched,
        score=score,
    )
    key = (-len(matched), -score, trust, pack.name.casefold(), pack.owner, pack.pack)
    return key, result


def _newest(versions: Sequence[_Version]) -> _Version | None:
    """Return the most recently listed version that is not yanked, as hub.py does."""
    active = [version for version in versions if not version.yanked]
    return active[-1] if active else None


def _score(pack: _Pack, version: _Version, words: tuple[str, ...]) -> tuple[tuple[str, ...], int]:
    """Return the words that match and the total score for one pack version."""
    profiles = version.profiles
    strong = _tokens(
        [pack.pack, pack.name, *pack.keywords, *pack.categories, *pack.category_labels]
    )
    middle = _tokens(
        [text for profile in profiles for text in (profile.id, profile.name, *profile.dependencies)]
    )
    weak = _tokens([pack.description, *(profile.description for profile in profiles)])
    matched: list[str] = []
    score = 0
    for word in words:
        weight = 0
        for candidate, tokens in ((3, strong), (2, middle), (1, weak)):
            if any(token.startswith(word) for token in tokens):
                weight = candidate
                break
        if weight:
            matched.append(word)
            score += weight
    return tuple(matched), score


def _trust(version: _Version) -> int:
    """Rank trust: 0 for a reviewed pack, 1 when every profile passed, else 2."""
    if version.reviewed_by or version.tier == "reviewed":
        return 0
    if version.profiles and all(profile.lifecycle == "passed" for profile in version.profiles):
        return 1
    return 2


def _load(source: str) -> tuple[list[_Pack], SourceInfo]:
    """Read the packs from a URL, an index file, or a directory of hub entries."""
    if source.startswith(_URL_PREFIXES):
        raw = _read_url(source)
        return list(_index_packs(raw, source)), SourceInfo("url", source, len(raw))
    path = Path(source).expanduser()
    if path.is_dir():
        packs, total = _entry_packs(path)
        return list(packs), SourceInfo("directory", str(path), total)
    if path.is_file():
        raw = _read_file(path)
        return list(_index_packs(raw, str(path))), SourceInfo("file", str(path), len(raw))
    raise SearchError(
        f"No index at '{source}'. Give an index.json file, a directory of hub entries (index/ in "
        "a clone of pytemplate-hub), or a URL."
    )


def _read_url(url: str) -> bytes:
    """Fetch the index, at most 16 MiB, or raise a ``SearchError`` that names the fallback."""
    try:
        with urllib.request.urlopen(url, timeout=_git_timeout()) as response:
            data = bytes(response.read(MAX_READ_BYTES + 1))
    except (OSError, ValueError) as error:
        reason = error.reason if isinstance(error, urllib.error.URLError) else error
        raise SearchError(
            f"Could not read the pytemplate-hub index at {url}: {reason}. The site may be down, "
            f"or the URL may be wrong. {FALLBACK}"
        ) from error
    if len(data) > MAX_READ_BYTES:
        raise SearchError(f"The index at {url} is larger than 16 MiB; it was not read.")
    return data


def _read_file(path: Path) -> bytes:
    """Read a local index file of at most 16 MiB."""
    try:
        if path.stat().st_size > MAX_READ_BYTES:
            raise SearchError(f"The index {path} is larger than 16 MiB; it was not read.")
        return path.read_bytes()
    except OSError as error:
        raise SearchError(f"Could not read the index {path}: {error}") from error


def _entry_packs(root: Path) -> tuple[tuple[_Pack, ...], int]:
    """Read ``index/OWNER/PACK.toml`` entries under ``root``; return them and the bytes read."""
    packs: list[_Pack] = []
    total = 0
    for path in sorted(root.rglob("*.toml")):
        parts = path.relative_to(root).parts
        if len(parts) != 2:
            raise SearchError(
                f"{path} is not at OWNER/PACK.toml under {root}; a hub index has one directory "
                "per owner."
            )
        try:
            size = path.stat().st_size
            if size > MAX_ENTRY_BYTES:
                raise SearchError(f"The hub entry {path} is larger than 1 MiB; it was not read.")
            total += size
            if total > MAX_READ_BYTES:
                raise SearchError(f"The hub entries under {root} are larger than 16 MiB in total.")
            raw = path.read_bytes()
        except OSError as error:
            raise SearchError(f"Could not read the hub entry {path}: {error}") from error
        data = _toml(raw, str(path))
        _check_format(data.get("format"), str(path))
        packs.append(_pack(data, parts[0], path.stem, {}, str(path)))
    return tuple(packs), total


def _index_packs(raw: bytes, where: str) -> tuple[_Pack, ...]:
    """Parse a format 1 ``index.json``."""
    data = _json(raw, where)
    _check_format(data.get("format"), where)
    labels: dict[str, str] = {}
    for item in _items(data, "categories", where):
        labels[_required_text(item, "id", where)] = _text(item, "label", where) or ""
    packs: list[_Pack] = []
    for item in _items(data, "packs", where):
        owner = _required_text(item, "owner", where)
        pack_id = _required_text(item, "id", where)
        packs.append(_pack(item, owner, pack_id, labels, f"{where}, pack {owner}/{pack_id}"))
    return tuple(packs)


def _check_format(value: object, where: str) -> None:
    """Refuse any index whose format is not 1, since this reads only format 1."""
    if isinstance(value, bool) or value != INDEX_FORMAT:
        raise SearchError(
            f"{where} has format {value!r}, which this pytemplate-uv does not read (it reads "
            f"format {INDEX_FORMAT}). Upgrade pytemplate-uv, or search an index with format "
            f"{INDEX_FORMAT}."
        )


def _json(raw: bytes, where: str) -> Mapping[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SearchError(f"{where} is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise SearchError(f"{where} must be a JSON object.")
    return data


def _toml(raw: bytes, where: str) -> Mapping[str, Any]:
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SearchError(f"{where} is not valid TOML: {error}") from error


def _pack(
    data: Mapping[str, Any], owner: str, pack_id: str, labels: Mapping[str, str], where: str
) -> _Pack:
    """Build one pack from its index or entry table, checking the fields the search reads."""
    categories = _texts(data, "categories", where)
    return _Pack(
        owner=owner,
        pack=pack_id,
        name=_required_text(data, "name", where),
        description=_text(data, "description", where) or "",
        repository=_required_text(data, "repository", where),
        categories=categories,
        category_labels=tuple(labels[item] for item in categories if labels.get(item)),
        keywords=_texts(data, "keywords", where),
        versions=tuple(_version(item, where) for item in _items(data, "versions", where)),
    )


def _version(item: Mapping[str, Any], where: str) -> _Version:
    tag = _required_text(item, "tag", where)
    where = f"{where}, version {tag}"
    return _Version(
        tag=tag,
        license=_text(item, "license", where),
        tier=_text(item, "tier", where) or "listed",
        reviewed_by=_text(item, "reviewed_by", where),
        checked_on=_date(item.get("checked_on"), where),
        checked_with=_text(item, "checked_with", where),
        profiles=tuple(_profile(profile, where) for profile in _items(item, "profiles", where)),
        yanked=item.get("yanked") is not None,
    )


def _profile(item: Mapping[str, Any], where: str) -> ProfileSummary:
    return ProfileSummary(
        id=_required_text(item, "id", where),
        name=_text(item, "name", where),
        kind=_text(item, "kind", where),
        lifecycle=_text(item, "lifecycle", where),
        dependencies=_texts(item, "dependencies", where),
        description=_text(item, "description", where),
    )


def _text(data: Mapping[str, Any], key: str, where: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SearchError(f"{where}: '{key}' must be text.")
    return value


def _required_text(data: Mapping[str, Any], key: str, where: str) -> str:
    value = _text(data, key, where)
    if value is None:
        raise SearchError(f"{where}: '{key}' is missing.")
    return value


def _texts(data: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = data.get(key)
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SearchError(f"{where}: '{key}' must be a list of text.")
    return tuple(value)


def _items(data: Mapping[str, Any], key: str, where: str) -> list[Mapping[str, Any]]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise SearchError(f"{where}: '{key}' must be a list of tables.")
    return value


def _date(value: object, where: str) -> dt.date | None:
    """Return a ``checked_on`` date; the index may hold a TOML date or an ISO string."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):  # a subclass of date: keep the day only
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            pass
    raise SearchError(f"{where}: 'checked_on' must be a YYYY-MM-DD date.")
