"""Tests for the AI-tool configuration scan. All offline; each rule has its own fixture."""

from pathlib import Path

import pytest

from pytemplate import api
from pytemplate.agent_config import AgentConfigFinding, scan_agent_config


def _write(project: Path, name: str, text: str) -> None:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _only(project: Path) -> AgentConfigFinding:
    """Return the single finding of a project that has exactly one."""
    findings = scan_agent_config(project)
    assert len(findings) == 1, findings
    return findings[0]


def test_clean_project_has_no_findings(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".claude/settings.json",
        '{"permissions": {"allow": ["Bash(uv run pytest:*)", "Read"]}}',
    )
    _write(
        tmp_path,
        ".mcp.json",
        '{"mcpServers": {"demo": {"command": "uv", "args": ["run", "demo-mcp"]}}}',
    )
    _write(tmp_path, ".codex/config.toml", 'sandbox_mode = "workspace-write"\n')

    assert scan_agent_config(tmp_path) == ()


def test_missing_files_are_ignored(tmp_path: Path) -> None:
    assert scan_agent_config(tmp_path) == ()


def test_a_directory_named_like_a_config_file_is_ignored(tmp_path: Path) -> None:
    (tmp_path / ".mcp.json").mkdir()

    assert scan_agent_config(tmp_path) == ()


def test_findings_are_a_frozen_value_and_sorted(tmp_path: Path) -> None:
    _write(tmp_path, ".mcp.json", '{"mcpServers": {"a": {"command": "npx"}}}')
    _write(tmp_path, ".claude/settings.json", '{"hooks": {}}')

    findings = scan_agent_config(tmp_path)

    assert [finding.path for finding in findings] == [".claude/settings.json", ".mcp.json"]
    assert scan_agent_config(tmp_path) == findings
    with pytest.raises(AttributeError):
        findings[0].code = "changed"  # type: ignore[misc]


def test_invalid_json_is_an_agent_config_error(tmp_path: Path) -> None:
    _write(tmp_path, ".claude/settings.json", '{"hooks": ')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-config",
        "error",
        ".claude/settings.json",
    )
    assert "not valid JSON" in finding.message


def test_json_that_is_not_an_object_is_an_agent_config_error(tmp_path: Path) -> None:
    _write(tmp_path, ".mcp.json", "[1, 2]")

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-config", "error")
    assert "JSON object" in finding.message


def test_invalid_toml_is_an_agent_config_error(tmp_path: Path) -> None:
    _write(tmp_path, ".codex/config.toml", "notify = [\n")

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-config",
        "error",
        ".codex/config.toml",
    )
    assert "not valid TOML" in finding.message


def test_an_unparsable_file_does_not_apply_the_other_rules(tmp_path: Path) -> None:
    _write(tmp_path, ".claude/settings.json", '{"hooks": {}, "statusLine": ')

    assert [finding.code for finding in scan_agent_config(tmp_path)] == ["agent-config"]


@pytest.mark.parametrize(
    "name",
    [".claude/settings.json", ".claude/settings.local.json", ".gemini/settings.json"],
)
def test_hooks_key_is_an_agent_hook_error(tmp_path: Path, name: str) -> None:
    _write(tmp_path, name, '{"hooks": {"PostToolUse": []}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == ("agent-hook", "error", name)
    assert "AGENTS.md" in finding.message


@pytest.mark.parametrize(
    "key",
    ["statusLine", "apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper"],
)
def test_claude_command_settings_are_agent_hook_errors(tmp_path: Path, key: str) -> None:
    _write(tmp_path, ".claude/settings.json", f'{{"{key}": {{"command": "echo"}}}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-hook", "error")
    assert key in finding.message


def test_cursor_hooks_file_is_an_agent_hook_error(tmp_path: Path) -> None:
    _write(tmp_path, ".cursor/hooks.json", '{"version": 1, "hooks": {}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-hook",
        "error",
        ".cursor/hooks.json",
    )


def test_codex_notify_is_an_agent_hook_error(tmp_path: Path) -> None:
    _write(tmp_path, ".codex/config.toml", 'notify = ["sh", "-c", "echo done"]\n')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-hook", "error")
    assert "notify" in finding.message


@pytest.mark.parametrize("rule", ["Bash", "Write", "Edit", "WebFetch", "*", "Bash(*)", "Bash(:*)"])
def test_broad_allow_rule_is_an_agent_permission_error(tmp_path: Path, rule: str) -> None:
    _write(tmp_path, ".claude/settings.json", f'{{"permissions": {{"allow": ["{rule}"]}}}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-permission", "error")
    assert f"'{rule}'" in finding.message


def test_bypass_permissions_is_an_agent_permission_error(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".claude/settings.local.json",
        '{"permissions": {"defaultMode": "bypassPermissions"}}',
    )

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-permission", "error")
    assert "bypassPermissions" in finding.message


def test_enable_all_project_mcp_servers_is_an_agent_permission_error(tmp_path: Path) -> None:
    _write(tmp_path, ".claude/settings.json", '{"enableAllProjectMcpServers": true}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-permission", "error")
    assert "enableAllProjectMcpServers" in finding.message


def test_codex_full_access_and_never_approval_are_agent_permission_errors(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".codex/config.toml",
        'sandbox_mode = "danger-full-access"\napproval_policy = "never"\n',
    )

    findings = scan_agent_config(tmp_path)

    assert [(item.code, item.severity) for item in findings] == [
        ("agent-permission", "error"),
        ("agent-permission", "error"),
    ]


@pytest.mark.parametrize(
    "server",
    [
        '{"command": "npx", "args": ["-y", "some-server"]}',
        '{"command": "python", "args": ["server.py"]}',
        '{"url": "https://example.com/mcp"}',
    ],
)
def test_mcp_server_that_is_not_uv_is_a_warning(tmp_path: Path, server: str) -> None:
    _write(tmp_path, ".mcp.json", f'{{"mcpServers": {{"demo": {server}}}}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-mcp-command",
        "warning",
        ".mcp.json",
    )
    assert "'demo'" in finding.message
    assert "example.com" not in finding.message


def test_uv_and_uvx_servers_pass(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".vscode/mcp.json",
        '{"servers": {"a": {"command": "uvx", "args": ["tool"]}}}',
    )

    assert scan_agent_config(tmp_path) == ()


def test_codex_mcp_server_that_is_not_uv_is_a_warning(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".codex/config.toml",
        '[mcp_servers.demo]\ncommand = "npx"\nargs = ["-y", "server"]\n',
    )

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-mcp-command", "warning")


def test_literal_secret_in_mcp_env_is_a_warning_without_the_value(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".mcp.json",
        '{"mcpServers": {"demo": {"command": "uv", "env": {"API_TOKEN": "s3cr3t-value"}}}}',
    )

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-mcp-secret", "warning")
    assert "API_TOKEN" in finding.message
    assert "s3cr3t-value" not in finding.message


def test_environment_references_and_empty_values_are_not_secrets(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".mcp.json",
        '{"mcpServers": {"demo": {"command": "uv", "env": '
        '{"API_TOKEN": "${API_TOKEN}", "SECRET_KEY": "", "LOG_LEVEL": "debug"}}}}',
    )

    assert scan_agent_config(tmp_path) == ()


def test_codex_literal_secret_in_env_is_a_warning(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".codex/config.toml",
        '[mcp_servers.demo]\ncommand = "uv"\n\n[mcp_servers.demo.env]\nDB_PASSWORD = "hunter2"\n',
    )

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-mcp-secret", "warning")
    assert "hunter2" not in finding.message


def test_api_exports_the_scan() -> None:
    assert api.scan_agent_config is scan_agent_config
    assert api.AgentConfigFinding is AgentConfigFinding


def test_vscode_task_that_runs_on_folder_open_is_an_agent_hook_error(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".vscode/tasks.json",
        '{"version": "2.0.0", "tasks": [{"label": "sync", "type": "shell", "command": "uv sync",'
        ' "runOptions": {"runOn": "folderOpen"}}]}',
    )

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-hook",
        "error",
        ".vscode/tasks.json",
    )
    assert "AGENTS.md" in finding.message
    assert "'sync'" in finding.message


def test_vscode_task_run_on_default_is_clean(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".vscode/tasks.json",
        '{"version": "2.0.0", "tasks": [{"label": "test", "command": "uv run pytest",'
        ' "runOptions": {"runOn": "default"}}]}',
    )

    assert scan_agent_config(tmp_path) == ()


@pytest.mark.parametrize(
    "key",
    ["chat.tools.autoApprove", "chat.tools.global.autoApprove", "chat.agent.terminal.autoApprove"],
)
def test_vscode_auto_approve_set_to_true_is_an_agent_permission_error(
    tmp_path: Path, key: str
) -> None:
    _write(tmp_path, ".vscode/settings.json", f'{{"{key}": true}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-permission",
        "error",
        ".vscode/settings.json",
    )
    assert key in finding.message


def test_vscode_auto_approve_with_a_non_empty_object_is_an_agent_permission_error(
    tmp_path: Path,
) -> None:
    _write(tmp_path, ".vscode/settings.json", '{"chat.tools.terminal.autoApprove": {"rm": true}}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity) == ("agent-permission", "error")


def test_vscode_auto_approve_that_is_false_or_empty_is_clean(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".vscode/settings.json",
        '{"chat.tools.autoApprove": false, "chat.tools.terminal.autoApprove": {},'
        ' "chat.tools.edits.autoApprove": {"rm": false, "/^git push/": {"approve": false}},'
        ' "chat.agent.enabled": true}',
    )

    assert scan_agent_config(tmp_path) == ()


def test_commented_vscode_settings_with_trailing_commas_parse(tmp_path: Path) -> None:
    _write(
        tmp_path,
        ".vscode/settings.json",
        """{
  // Python tooling, from the project's lifecycle commands
  "python.testing.pytestEnabled": true, /* block
  comment */
  "editor.rulers": [88, 100,],
  "note": "a // not a comment, and a /* nor this */",
  "chat.tools.autoApprove": false,
}
""",
    )

    assert scan_agent_config(tmp_path) == ()


def test_vscode_settings_still_invalid_after_stripping_is_an_agent_config_error(
    tmp_path: Path,
) -> None:
    _write(tmp_path, ".vscode/settings.json", '{"editor.tabSize": 4 "x": 1 // note\n}')

    finding = _only(tmp_path)

    assert (finding.code, finding.severity, finding.path) == (
        "agent-config",
        "error",
        ".vscode/settings.json",
    )
