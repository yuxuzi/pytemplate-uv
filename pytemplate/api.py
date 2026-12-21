"""The supported Python interface of pytemplate-uv.

Import from here rather than from internal modules, whose names may change between minor
releases::

    from pytemplate import api

    request = api.RenderRequest(profile_id="fastapi", project_name="svc", output_dir=Path("."))
    planned = api.plan(request)     # resolution and file list; writes nothing
    result = api.render(request)    # renders and publishes the project

``PACK_CATEGORIES`` is the fixed list a pack's ``categories`` may use. ``pack_digest(root)``
returns a pack's digest, the value ``--template-digest`` pins. Tools that record categories or
digests, such as pytemplate-hub, should use these rather than keep their own copies.

``check_pack(root, lifecycle=..., forbid=..., runner=...)`` returns a ``PackReport`` that lists
every problem of a pack (``report.problems``, each a ``PackProblem`` with a ``severity`` of
``"error"`` or ``"warning"``) and each profile's ``ProfileReport``. ``report.ok`` is false when
there is any error. It is the same check as ``pytemplate pack check``; ``lifecycle=True`` runs the
pack's code.

``init_pack(dest, source=None)`` starts a pack and returns an ``InitReport``: a minimal one, a
standalone ``bundled:PROFILE``, or an editable copy of another pack. ``from_project(src, dest,
project_name, package_name=None)`` turns a git project into a one-profile pack and returns a
``FromProjectReport``; ``report_lines`` formats that report. Neither runs code from its source.

``check_pack(..., latest_version=pypi_latest_version)`` adds the opt-in dependency-floor warnings,
which read PyPI; without it nothing is read.

``scan_agent_config(project)`` returns the ``AgentConfigFinding`` items of a rendered project's
AI-tool configuration (commands that run, broad permissions, MCP servers). ``render`` reports the
same findings for a template pack on ``RenderResult.agent_config``. Nothing is executed.

Errors: catch `RequestError` for an invalid request (nothing was written); it covers
`ConfigurationError`, `ManifestError`, `PackError`, and the profile and component errors, which are
also `ValueError` for compatibility. Any other `RenderError` means rendering or writing failed.
"""

from __future__ import annotations

from pytemplate.agent_config import AgentConfigFinding, scan_agent_config
from pytemplate.configuration import ConfigurationError
from pytemplate.configuration import load_render_request as load_request
from pytemplate.errors import PackError, RenderError, RequestError
from pytemplate.from_project import (
    CopiedFile,
    FromProjectReport,
    LeftOut,
    SecretFinding,
    SkippedCommand,
    from_project,
    report_lines,
)
from pytemplate.outdated import pypi_latest_version
from pytemplate.pack_check import PackProblem, PackReport, ProfileReport, check_pack
from pytemplate.pack_init import InitReport, init_pack
from pytemplate.packs import (
    PACK_CATEGORIES,
    PackManifest,
    TemplateSource,
    open_catalog,
    pack_digest,
    read_pack_manifest,
)
from pytemplate.profiles import (
    Catalog,
    Component,
    ComponentCompatibilityError,
    ComponentNotFoundError,
    ManifestError,
    Profile,
    ProfileNotFoundError,
    Setting,
    bundled_catalog,
)
from pytemplate.rendering import RenderPlan, RenderRequest, RenderResult, plan, render
from pytemplate.rendering import validate_request as validate
from pytemplate.resolution import Resolution, resolve
from pytemplate.schema import SCHEMAS
from pytemplate.search import (
    ProfileSummary,
    SearchError,
    SearchReport,
    SearchResult,
    SourceInfo,
    search,
)

__all__ = [
    "PACK_CATEGORIES",
    "SCHEMAS",
    "Catalog",
    "Component",
    "ComponentCompatibilityError",
    "ComponentNotFoundError",
    "ConfigurationError",
    "AgentConfigFinding",
    "CopiedFile",
    "FromProjectReport",
    "InitReport",
    "LeftOut",
    "ManifestError",
    "PackError",
    "PackManifest",
    "PackProblem",
    "PackReport",
    "Profile",
    "ProfileSummary",
    "ProfileReport",
    "ProfileNotFoundError",
    "RenderError",
    "RenderPlan",
    "RenderRequest",
    "RenderResult",
    "RequestError",
    "Resolution",
    "SearchError",
    "SearchReport",
    "SourceInfo",
    "SearchResult",
    "SecretFinding",
    "Setting",
    "SkippedCommand",
    "TemplateSource",
    "bundled_catalog",
    "check_pack",
    "from_project",
    "init_pack",
    "load_request",
    "open_catalog",
    "pack_digest",
    "pypi_latest_version",
    "read_pack_manifest",
    "report_lines",
    "scan_agent_config",
    "plan",
    "render",
    "resolve",
    "search",
    "validate",
]
