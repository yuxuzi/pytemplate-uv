"""Scan a project's AI-tool configuration for commands that run, or permissions that are too broad.

AI tools read files such as ``.claude/settings.json`` and ``.mcp.json`` as soon as a project is
opened, so a template pack that ships them can run commands or grant access without the user
asking. ``scan_agent_config`` reads those files, standard library only, and reports each finding
with a code and a severity. Nothing is executed. Missing files are ignored.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

__all__ = ["AgentConfigFinding", "scan_agent_config"]

Severity = Literal["error", "warning"]

_JSON_FILES = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".gemini/settings.json",
    ".mcp.json",
    ".cursor/mcp.json",
    ".cursor/hooks.json",
    ".vscode/mcp.json",
    ".vscode/settings.json",
    ".vscode/tasks.json",
)
_TOML_FILES = (".codex/config.toml",)
_CLAUDE_FILES = (".claude/settings.json", ".claude/settings.local.json")
_CLAUDE_COMMAND_KEYS = (
    "statusLine",
    "apiKeyHelper",
    "awsAuthRefresh",
    "awsCredentialExport",
    "otelHeadersHelper",
)
_BROAD_RULES = frozenset({"Bash", "Write", "Edit", "WebFetch", "*", "Bash(*)", "Bash(:*)"})
_MCP_COMMANDS = frozenset({"uv", "uvx"})
_SECRET_KEY = re.compile(r"TOKEN|KEY|SECRET|PASSWORD")
_VSCODE_AUTO_APPROVE = ("chat.tools.autoApprove", "chat.tools.global.autoApprove")


@dataclass(frozen=True)
class AgentConfigFinding:
    """One problem in a project's AI-tool configuration.

    ``code`` names the rule, ``severity`` is ``"error"`` or ``"warning"``, ``path`` is the
    project-relative file (POSIX separators), and ``message`` says what to do.
    """

    code: str
    severity: Severity
    path: str
    message: str


def scan_agent_config(project: Path) -> tuple[AgentConfigFinding, ...]:
    """Return the findings for the AI-tool configuration files present in ``project``.

    Files that do not exist are skipped. A file that cannot be read or parsed is reported as an
    ``agent-config`` error and its rules are not applied. The result is sorted by path, code,
    and message, so the same project always gives the same findings.
    """
    findings: list[AgentConfigFinding] = []
    for relative in _JSON_FILES:
        path = project / relative
        if path.is_file():
            _scan_json(relative, path, findings)
    for relative in _TOML_FILES:
        path = project / relative
        if path.is_file():
            _scan_toml(relative, path, findings)
    return tuple(sorted(findings, key=lambda item: (item.path, item.code, item.message)))


def _add(
    findings: list[AgentConfigFinding], code: str, severity: Severity, path: str, message: str
) -> None:
    findings.append(AgentConfigFinding(code, severity, path, message))


def _read(relative: str, path: Path, findings: list[AgentConfigFinding]) -> str | None:
    """Return the file's text, or record why it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        _add(
            findings,
            "agent-config",
            "error",
            relative,
            f"{relative} could not be read ({error}); make it a readable UTF-8 file.",
        )
        return None


def _strip_comments(text: str) -> str:
    """Remove ``//`` line comments and ``/* */`` blocks that are outside JSON strings."""
    kept: list[str] = []
    index, length, in_string = 0, len(text), False
    while index < length:
        char = text[index]
        if in_string:
            kept.append(char)
            if char == "\\" and index + 1 < length:
                kept.append(text[index + 1])
                index += 2
                continue
            in_string = char != '"'
            index += 1
        elif char == '"':
            in_string = True
            kept.append(char)
            index += 1
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end == -1 else end
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            index = length if end == -1 else end + 2
        else:
            kept.append(char)
            index += 1
    return "".join(kept)


def _strip_trailing_commas(text: str) -> str:
    """Drop each comma that is followed only by whitespace and a closing bracket."""
    output: list[str] = []
    index, length, in_string = 0, len(text), False
    while index < length:
        char = text[index]
        if in_string:
            output.append(char)
            if char == "\\" and index + 1 < length:
                output.append(text[index + 1])
                index += 2
                continue
            in_string = char != '"'
        elif char == '"':
            in_string = True
            output.append(char)
        elif not (char == "," and text[index + 1 :].lstrip().startswith(("}", "]"))):
            output.append(char)
        index += 1
    return "".join(output)


def _strip_jsonc(text: str) -> str:
    """Return JSON text with VS Code's comments and trailing commas removed."""
    return _strip_trailing_commas(_strip_comments(text))


def _file_rules(relative: str, data: dict[str, Any], findings: list[AgentConfigFinding]) -> None:
    """Apply the rules that belong to one file's top-level settings."""
    if relative in _CLAUDE_FILES:
        _claude_settings(relative, data, findings)
    if relative == ".vscode/tasks.json":
        _vscode_tasks(relative, data, findings)
    if relative == ".vscode/settings.json":
        _vscode_settings(relative, data, findings)


def _scan_json(relative: str, path: Path, findings: list[AgentConfigFinding]) -> None:
    text = _read(relative, path, findings)
    if text is None:
        return
    try:
        # VS Code files may hold comments and trailing commas; the other JSON files never do.
        data = json.loads(_strip_jsonc(text) if relative.startswith(".vscode/") else text)
    except ValueError as error:
        _add(
            findings,
            "agent-config",
            "error",
            relative,
            f"{relative} is not valid JSON ({error}); fix the syntax so AI tools can read it.",
        )
        return
    if not isinstance(data, dict):
        _add(
            findings,
            "agent-config",
            "error",
            relative,
            f"{relative} must hold a JSON object at the top level.",
        )
        return
    if relative == ".cursor/hooks.json":
        _add(
            findings,
            "agent-hook",
            "error",
            relative,
            f"{relative} defines hooks that run a command when Cursor acts; remove the file and "
            "let the project's AGENTS.md tell the agent which command to run.",
        )
    elif "hooks" in data:
        _add(
            findings,
            "agent-hook",
            "error",
            relative,
            f"{relative} has a 'hooks' key that runs a command when the AI tool acts; remove the "
            "hook and let the project's AGENTS.md tell the agent which command to run.",
        )
    _file_rules(relative, data, findings)
    servers: dict[str, Any] = {}
    if isinstance(data.get("mcpServers"), dict):
        servers.update(data["mcpServers"])
    if relative == ".vscode/mcp.json" and isinstance(data.get("servers"), dict):
        servers.update(data["servers"])
    for name in sorted(servers):
        _mcp_server(relative, name, servers[name], findings)


def _claude_settings(
    relative: str, data: dict[str, Any], findings: list[AgentConfigFinding]
) -> None:
    for key in _CLAUDE_COMMAND_KEYS:
        if key in data:
            _add(
                findings,
                "agent-hook",
                "error",
                relative,
                f"{relative} sets '{key}', which runs a command when Claude Code acts; remove it "
                "and let the project's AGENTS.md tell the agent which command to run.",
            )
    permissions = data.get("permissions")
    if isinstance(permissions, dict):
        allow = permissions.get("allow")
        for rule in allow if isinstance(allow, list) else []:
            if isinstance(rule, str) and rule.strip() in _BROAD_RULES:
                _add(
                    findings,
                    "agent-permission",
                    "error",
                    relative,
                    f"{relative} allows '{rule.strip()}' without asking; allow only the specific "
                    "commands the project needs, such as 'Bash(uv run pytest:*)'.",
                )
        if permissions.get("defaultMode") == "bypassPermissions":
            _add(
                findings,
                "agent-permission",
                "error",
                relative,
                f"{relative} sets defaultMode to 'bypassPermissions', which skips every "
                "permission prompt; remove it so the user keeps control.",
            )
    if data.get("enableAllProjectMcpServers") is True:
        _add(
            findings,
            "agent-permission",
            "error",
            relative,
            f"{relative} sets enableAllProjectMcpServers, which starts every MCP server the "
            "project lists; remove it and let the user approve each server.",
        )


def _vscode_tasks(relative: str, data: dict[str, Any], findings: list[AgentConfigFinding]) -> None:
    tasks = data.get("tasks")
    for task in tasks if isinstance(tasks, list) else []:
        run_options = task.get("runOptions") if isinstance(task, dict) else None
        if isinstance(run_options, dict) and run_options.get("runOn") == "folderOpen":
            label = task.get("label", "unnamed task")
            _add(
                findings,
                "agent-hook",
                "error",
                relative,
                f"{relative} task '{label}' runs when the folder opens; remove the automatic run "
                "and let the project's AGENTS.md name the command.",
            )


def _approves(value: object) -> bool:
    """Whether an auto-approve setting approves anything.

    A map such as ``chat.tools.terminal.autoApprove`` pairs commands with true (approve) or
    false (always ask), so only an entry that approves counts.
    """
    if isinstance(value, dict):
        return any(
            entry is True or (isinstance(entry, dict) and entry.get("approve") is True)
            for entry in value.values()
        )
    return value is True or (isinstance(value, list) and bool(value))


def _vscode_settings(
    relative: str, data: dict[str, Any], findings: list[AgentConfigFinding]
) -> None:
    for key, value in data.items():
        auto_approve = key in _VSCODE_AUTO_APPROVE or (
            key.startswith(("chat.tools.", "chat.agent.")) and key.endswith("autoApprove")
        )
        if auto_approve and _approves(value):
            _add(
                findings,
                "agent-permission",
                "error",
                relative,
                f"{relative} sets '{key}', which approves AI tool actions without asking; remove "
                "it so the user approves each action.",
            )


def _scan_toml(relative: str, path: Path, findings: list[AgentConfigFinding]) -> None:
    text = _read(relative, path, findings)
    if text is None:
        return
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        _add(
            findings,
            "agent-config",
            "error",
            relative,
            f"{relative} is not valid TOML ({error}); fix the syntax so AI tools can read it.",
        )
        return
    if "notify" in data:
        _add(
            findings,
            "agent-hook",
            "error",
            relative,
            f"{relative} sets 'notify', which runs a command when Codex acts; remove it and let "
            "the project's AGENTS.md tell the agent which command to run.",
        )
    if data.get("sandbox_mode") == "danger-full-access":
        _add(
            findings,
            "agent-permission",
            "error",
            relative,
            f"{relative} sets sandbox_mode to 'danger-full-access', which removes the sandbox; "
            "use 'workspace-write' or remove the line.",
        )
    if data.get("approval_policy") == "never":
        _add(
            findings,
            "agent-permission",
            "error",
            relative,
            f"{relative} sets approval_policy to 'never', so Codex never asks before acting; "
            "remove the line or use 'on-request'.",
        )
    servers = data.get("mcp_servers")
    if isinstance(servers, dict):
        for name in sorted(servers):
            _mcp_server(relative, name, servers[name], findings)


def _mcp_server(
    relative: str,
    name: str,
    server: object,
    findings: list[AgentConfigFinding],
) -> None:
    """Check one MCP server: what starts it, and literal secrets in its environment."""
    if not isinstance(server, dict):
        return
    if "url" in server:
        _add(
            findings,
            "agent-mcp-command",
            "warning",
            relative,
            f"MCP server '{name}' in {relative} is a remote server, which runs outside the "
            "project; use a local server started with 'uv run' instead.",
        )
    else:
        command = server.get("command")
        if command not in _MCP_COMMANDS:
            _add(
                findings,
                "agent-mcp-command",
                "warning",
                relative,
                f"MCP server '{name}' in {relative} starts {command!r}, not uv or uvx; start it "
                "with 'uv run' so the project's locked environment runs it.",
            )
    env = server.get("env")
    if not isinstance(env, dict):
        return
    for key in sorted(env):
        value = env[key]
        if (
            isinstance(value, str)
            and value
            and not value.startswith("$")
            and _SECRET_KEY.search(str(key).upper())
        ):
            _add(
                findings,
                "agent-mcp-secret",
                "warning",
                relative,
                f"MCP server '{name}' in {relative} sets {key} to a literal value; remove it and "
                "read the value from the environment when the server runs.",
            )
