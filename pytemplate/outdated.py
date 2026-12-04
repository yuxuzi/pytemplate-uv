"""Opt-in check that a pack's dependency floors are not a major version behind PyPI.

Nothing here runs unless ``pack check --outdated`` (or ``check_pack(latest_version=...)``) asks for
it, so the default check stays offline. The only network read is PyPI's JSON API, through the
standard library, with a timeout and a size limit.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from pytemplate.errors import PackError

__all__ = ["PYPI_JSON_URL", "lower_bound_major", "newest_major", "pypi_latest_version"]

PYPI_JSON_URL = "https://pypi.org/pypi/{name}/json"
PYPI_TIMEOUT_SECONDS = 10.0
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_LOWER_BOUND = re.compile(r"(?:>=|==|~=|>)\s*v?(\d+)")
_MAJOR = re.compile(r"^\s*v?(\d+)")


def requirement_name(requirement: str) -> str | None:
    """Return the project name of a requirement such as ``rich>=13.7``, or None."""
    match = _NAME.match(requirement)
    return match.group(1) if match else None


def lower_bound_major(requirement: str) -> int | None:
    """Return the major version of a requirement's lower bound, or None when it has none.

    ``rich>=13.7`` gives 13; ``typer`` (no bound) and ``pkg<3`` give None.
    """
    match = _LOWER_BOUND.search(requirement)
    return int(match.group(1)) if match else None


def newest_major(version: str) -> int | None:
    """Return the major version of a release version such as ``14.0.1``, or None."""
    match = _MAJOR.match(version)
    return int(match.group(1)) if match else None


def pypi_latest_version(name: str, *, timeout: float = PYPI_TIMEOUT_SECONDS) -> str:
    """Return the newest release version of ``name`` on PyPI.

    Raises ``PackError`` with the reason when PyPI cannot be read or does not answer as expected.
    """
    url = PYPI_JSON_URL.format(name=urllib.parse.quote(name))
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            raw = bytes(response.read(_MAX_RESPONSE_BYTES + 1))
    except OSError as error:
        raise PackError(f"could not read {url}: {error}") from error
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise PackError(f"the PyPI answer for {name} is larger than 16 MiB.")
    try:
        data = json.loads(raw.decode("utf-8"))
        version = data["info"]["version"]
    except (ValueError, KeyError, TypeError) as error:
        raise PackError(f"the PyPI answer for {name} has no release version.") from error
    if not isinstance(version, str) or not version.strip():
        raise PackError(f"the PyPI answer for {name} has no release version.")
    return version.strip()
