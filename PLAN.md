# PLAN.md — pytemplate-uv 3.8.2: agent safety and review rules, adopted from ECC

This is the working plan for the next release. The 3.8 plan (skills to use, find, and make
templates) is finished and released; its record is in the git history and the CHANGELOG.

Status key: `[x]` done and verified, `[ ]` open, `[?]` needs the maintainer's decision first.

## 1. Where the ideas come from

[ECC](https://github.com/affaan-m/ecc) (MIT) is a large kit of agents, skills, rules, and hooks
for AI coding tools. ECC itself is not installed, vendored, or depended on (D1). We
reimplement in our own words the few ideas that fit a deterministic, uv-native project factory:

| ECC feature | What we take | Where it lands |
| --- | --- | --- |
| AgentShield (scans `.claude/`, MCP config, and hooks as an attack surface) | The rule list, reimplemented with the standard library | E1: `pack check` and E2: `create` with a pack |
| `python-reviewer` agent, `rules/python/*`, `rules/python/fastapi.md` | The review checklist only, as project rules that each tool's built-in reviewer reads | E3: review guidelines in AGENTS.md |

Research on 2026-12-21 (D6) found that Claude Code, Codex, Copilot, and Cursor each ship a
built-in reviewer, subagents, and skill support. So ECC's reviewer agent and its
`verification-loop`, `tdd-workflow`, and `security-review` skills are not adopted. What those
built-ins lack is a project's own rules. Pytemplate knows the profile and components, so it writes
those rules where the built-in reviewers already read them.

## 2. The problem

| # | Finding | Evidence |
| --- | --- | --- |
| P1 | `pack check` refuses Copier settings that run code, but never looks at the AI-tool config a pack renders. A pack can ship `.claude/settings.json` with hooks, a `statusLine` command, or `Bash(*)` permissions, or a `.mcp.json` server started with `npx`. These run the moment the user opens the new project in an AI tool. That gets around "pytemplate never runs a pack's code". | `pack_check.py`: `_settings_problems` reads only Copier YAML |
| P2 | `create -h owner/pack@tag` shows nothing about a pack's agent config before writing it. | `rendering.py` |
| P3 | Generated AGENTS.md says which commands to run, but gives the AI tools' built-in reviewers no project rules to review against. | `templates/*/template/AGENTS.md.jinja` |
| P4 | `pytemplate-author` does not tell an author what agent files a pack should, or must not, ship. | `skills/pytemplate-author/SKILL.md` |

## 3. Changes

### E1 Agent-config scan in `pack check` `[x]`

A new module `pytemplate/agent_config.py`, standard library only: `json` and `tomllib`. It has
one public function:

`scan_agent_config(project: Path) -> tuple[AgentConfigFinding, ...]`

Each finding has `code`, `severity` (`error` or `warning`), `path`, and `message`. `pack check`
runs the scan on every rendered profile (next to `_agent_ready`), and records each finding as a
`PackProblem` with the profile id.

Files scanned, where present: `.claude/settings.json`, `.claude/settings.local.json`, `.mcp.json`,
`.cursor/mcp.json`, `.cursor/hooks.json`, `.vscode/mcp.json`, `.vscode/settings.json`,
`.vscode/tasks.json`, `.gemini/settings.json`, and `.codex/config.toml`. VS Code files may hold
`//` and `/* */` comments and trailing commas; they are stripped before parsing, and a file that is
still invalid is an `agent-config` error.

| Code | Severity | Finding |
| --- | --- | --- |
| `agent-config` | error | A scanned file is not valid JSON or TOML |
| `agent-hook` | error | Anything that runs a command when the AI tool runs: a `hooks` key (Claude, Gemini), `.cursor/hooks.json`, and in Claude settings `statusLine`, `apiKeyHelper`, `awsAuthRefresh`, `awsCredentialExport`, or `otelHeadersHelper`; in Codex config, `notify`; in `.vscode/tasks.json`, a task whose `runOptions.runOn` is `folderOpen` |
| `agent-permission` | error | A broad allow rule in `permissions.allow`: a bare `Bash`, `Write`, `Edit`, `WebFetch`, or `*`, or `Bash(*)` and `Bash(:*)`. Also `permissions.defaultMode = "bypassPermissions"`, `enableAllProjectMcpServers = true`, Codex `sandbox_mode = "danger-full-access"`, Codex `approval_policy = "never"`, and in `.vscode/settings.json`, `chat.tools.autoApprove`, `chat.tools.global.autoApprove`, or a `chat.tools.*`/`chat.agent.*` key ending in `autoApprove` that is true or a non-empty object or list |
| `agent-mcp-command` | warning | An MCP server whose `command` is not `uv` or `uvx`, or a remote server (`url`) |
| `agent-mcp-secret` | warning | An MCP server `env` (Codex: `env`) with a non-empty literal value whose key contains `TOKEN`, `KEY`, `SECRET`, or `PASSWORD` |

Messages say what to do: for example, "remove the hook; let the project's AGENTS.md tell the
agent which command to run". `pack check --json` already lists problems, so the output format is
unchanged. The bundled templates must produce no findings for any component set (tested).

### E2 Show agent-config findings at `create` with a pack `[x]`

When `render()` (used by `create` and `create-from-config`) renders a template that does not come
from the bundled catalog, it runs `scan_agent_config` on the staged project and returns the
findings on `RenderResult.agent_config`. The CLI prints each one as a warning on stderr, and
`--json` carries an `agent_config` list. It never blocks: the user chose the pack, and `pack
check` is the gate for the hub. `--dry-run` renders nothing, so it has nothing to scan. The
bundled catalog is skipped, since E1 tests it.

### E3 Review guidelines in AGENTS.md `[x]`

Each profile's `AGENTS.md.jinja` gains a `## Review guidelines` section. It is the heading Codex
code review looks for. Copilot code review reads AGENTS.md, and Claude Code reads it through
CLAUDE.md. Every rule is concrete and checkable, and renders only when it applies:

| Applies to | Rules |
| --- | --- |
| Every profile | Logic stays in its core module, and entry points stay thin. Every behavior change has a test, including the failure path. No network or real credentials in tests. Dependencies change only through `uv add` with a lower bound; never edit `uv.lock` by hand. No secrets or `.env` contents in code, logs, or fixtures. Public functions are typed and documented; no `Any` where a type is known. Exceptions are specific, and none is swallowed silently. No SQL or shell command built from strings, no `eval`, `pickle`, or `yaml.load` on untrusted input, and paths from input are resolved and checked. |
| `mcp` component | Tools stay read-only unless the caller is asked first. Tool arguments come from a model, so they are validated. The server never prints to stdout. Every tool is tested through `call_tool`. |
| `cli` (or the `python` profile) | Commands call core functions; errors exit non-zero with a message on stderr. |
| `fastapi` profile | Routers stay thin. Request and response schemas are separate, and response models never carry passwords, tokens, or internal auth state. Sessions and auth come from dependencies. Tests clear `app.dependency_overrides`. |
| `database` component | A schema change comes with an Alembic migration that has been run in a test. |
| `auth*` components | Every new route states its auth requirement, and tests cover the refused case. |
| `worker` component | Jobs are idempotent and take ids, not large payloads. |

Rules:
- Only text in a file every project already has: no new files, no hooks, no new component.
- Before writing each rule, check that it matches what the profile and component templates
  actually do (names, modules, and test helpers). Drop any rule that is not true of the
  generated code.
- The section must stay short: about 25 lines for the largest component set. Lines stay within
  100 characters for a 41-character project name.
- The generated output of every profile changes, so bump each profile's `version`: `fastapi` and
  `python` to 6, and `library` to 2.
- Not done: `.cursor/BUGBOT.md` (Cursor's Bugbot does not read AGENTS.md, but Cursor's agent
  does), and `REVIEW.md` (Claude Code reads CLAUDE.md, which imports AGENTS.md). Add them only
  if a user asks.

### E4 Skill updates `[x]`

- `pytemplate-author`: a short "Agent files in a pack" section. Ship AGENTS.md (with review
  guidelines, like E3) and CLAUDE.md. Never ship hooks, command-running settings, folder-open
  tasks, or broad permissions, because `pack check` refuses them (E1). Start MCP servers with
  `uv run`.
- `pytemplate`: in the pack step, show any E2 warnings to the user before going on.
- Both copies (`pytemplate/skills/` and top-level `skills/`) stay identical (tested today).

### E5 Docs and release `[ ]`

- CHANGELOG "Unreleased": E1 to E4, crediting ECC's ideas (MIT) by name and link. Name ECC only
  in the CHANGELOG and this plan, never in templates (no consumer coupling).
- README: one line for the agent-config scan, and one for the review guidelines.
- pytemplate-hub pull request: the `learn/packs` page lists the agent-config rules, and the
  `learn/guide` page mentions the review guidelines.
- Version 3.8.2, and the tag, only on the maintainer's word. The maintainer chose a patch
  version to keep 3.9 for a larger release (2026-12-21).

## 4. Tests

- `tests/test_agent_config.py`: one fixture per rule, each finding and its severity, a clean
  project with no findings, invalid JSON and TOML, and missing files ignored.
- `tests/test_pack_check.py`: a fixture pack that renders `.claude/settings.json` with a hook
  fails with `agent-hook`; one with an `npx` MCP server passes with an `agent-mcp-command`
  warning.
- `tests/test_composition.py`, or a new test: every bundled component set renders with no
  agent-config findings.
- `tests/test_cli.py`: `create` from a fixture pack prints the warning and still writes the
  project; `--json` carries `agent_config`.
- Review guidelines: each component's rules appear exactly when it is chosen; the section has
  one `## Review guidelines` heading; line lengths hold.
- Smoke (`PYTEMPLATE_SMOKE=1`): unchanged, and still green.

## 5. Decisions

| # | Decision |
| --- | --- |
| D1 | Adopt ideas, not code: ECC is not installed, vendored, or a dependency, and no ECC text is copied verbatim. The AgentShield npm package is not used; E1 is standard library only. |
| D2 | Superseded by D6. Agent files were first planned as an opt-in `agents` component (maintainer, 2026-12-21). |
| D3 | No hooks in generated projects (maintainer, 2026-12-21); a project runs nothing automatically. |
| D4 | Scan strictness: errors for hooks, command-running settings, and broad or bypassing permissions; warnings for non-uv MCP servers and literal secrets in `env` (maintainer, 2026-12-21). |
| D5 | Not adopted: ECC's installer, its memory and "instincts" learning, orchestrator and multi-agent commands, language rules other than Python, its 300+ skills, and its dashboard. Each is outside a deterministic Python project factory. |
| D6 | Claude Code, Codex, Copilot, and Cursor each ship a built-in reviewer, subagents, and skill support. So generated projects get no reviewer subagent and no skills, only review guidelines in AGENTS.md, which those reviewers read (maintainer, 2026-12-21). |
| D7 | Adopt an ECC feature only when it adds significant value over what the AI tools already do by default (maintainer, 2026-12-21). Checked and dropped on that rule: reviewer and other subagents, workflow skills (verify, TDD, security review), hooks such as format-on-edit and dangerous-command guards (the tools' permission prompts cover them), memory and session handoffs, learned "instincts", and context-compaction helpers (the tools have memory and compaction). Kept: the agent-config scan (E1, E2), because no tool checks a template's config before the project is opened, and project review rules (E3), because only pytemplate knows the chosen components. |

## 6. Phases

One pull request each. Each phase is done by one `worker` agent in its own worktree, from a
brief that names the files.

| Phase | Scope | Depends on |
| --- | --- | --- |
| A | E1 and E2, with their tests | — |
| B | E3, with its tests | — (runs alongside A; whichever merges second runs the other's tests) |
| C | E4 | A |
| D | E5, the hub pull request, and 3.8.2 after the maintainer's word | A, B, C |
