# PLAN.md — pytemplate-uv 3.9: agent safety and agent kits, adopted from ECC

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
| `python-reviewer` agent, `rules/python/*`, `rules/python/fastapi.md` | A reviewer subagent with uv commands and a review checklist | E3: the `agents` component |
| `verification-loop`, `tdd-workflow`, `security-review` skills | Three short skills tied to the project's lifecycle commands | E3 |
| Codex support through `.agents/skills` | The same skills under `.agents/skills` | E3 |
| `skill-stocktake` (a quality checklist for skills) and `search-first` | A checklist for a pack's agent files; "look for an existing pack first" | E4: the `pytemplate-author` and `pytemplate` skills |

## 2. The problem

| # | Finding | Evidence |
| --- | --- | --- |
| P1 | `pack check` refuses Copier settings that run code, but never looks at the AI-tool config a pack renders. A pack can ship `.claude/settings.json` with hooks, a `statusLine` command, or `Bash(*)` permissions, or a `.mcp.json` server started with `npx`. These run the moment the user opens the new project in an AI tool. That gets around "pytemplate never runs a pack's code". | `pack_check.py`: `_settings_problems` reads only Copier YAML |
| P2 | `create -h owner/pack@tag` shows nothing about a pack's agent config before writing it. | `rendering.py` |
| P3 | Generated projects tell agents which commands to run (AGENTS.md), but give them no reviewer, verification, or test-first workflow. | `templates/*/template/` |
| P4 | `pytemplate-author` does not tell an author what agent files a pack should, or must not, ship. | `skills/pytemplate-author/SKILL.md` |

## 3. Changes

### E1 Agent-config scan in `pack check` `[ ]`

A new module `pytemplate/agent_config.py`, standard library only: `json` and `tomllib`. It has
one public function:

`scan_agent_config(project: Path) -> tuple[AgentConfigFinding, ...]`

Each finding has `code`, `severity` (`error` or `warning`), `path`, and `message`. `pack check`
runs the scan on every rendered profile (next to `_agent_ready`), and records each finding as a
`PackProblem` with the profile id.

Files scanned, where present: `.claude/settings.json`, `.claude/settings.local.json`, `.mcp.json`,
`.cursor/mcp.json`, `.cursor/hooks.json`, `.vscode/mcp.json`, `.gemini/settings.json`, and
`.codex/config.toml`.

| Code | Severity | Finding |
| --- | --- | --- |
| `agent-config` | error | A scanned file is not valid JSON or TOML |
| `agent-hook` | error | Anything that runs a command when the AI tool runs: a `hooks` key (Claude, Gemini), `.cursor/hooks.json`, and in Claude settings `statusLine`, `apiKeyHelper`, `awsAuthRefresh`, `awsCredentialExport`, or `otelHeadersHelper`; in Codex config, `notify` |
| `agent-permission` | error | A broad allow rule in `permissions.allow`: a bare `Bash`, `Write`, `Edit`, `WebFetch`, or `*`, or `Bash(*)` and `Bash(:*)`. Also `permissions.defaultMode = "bypassPermissions"`, `enableAllProjectMcpServers = true`, Codex `sandbox_mode = "danger-full-access"`, and Codex `approval_policy = "never"` |
| `agent-mcp-command` | warning | An MCP server whose `command` is not `uv` or `uvx`, or a remote server (`url`) |
| `agent-mcp-secret` | warning | An MCP server `env` (Codex: `env`) with a non-empty literal value whose key contains `TOKEN`, `KEY`, `SECRET`, or `PASSWORD` |

Messages say what to do: for example, "remove the hook; let the project's AGENTS.md tell the
agent which command to run". `pack check --json` already lists problems, so the output format is
unchanged. The bundled templates must produce no findings for any component set (tested).

### E2 Show agent-config findings at `create` with a pack `[ ]`

When `render()` (used by `create` and `create-from-config`) renders a template that does not come
from the bundled catalog, it runs `scan_agent_config` on the staged project and returns the
findings on `RenderResult.agent_config`. The CLI prints each one as a warning on stderr, and
`--json` carries an `agent_config` list. It never blocks: the user chose the pack, and `pack
check` is the gate for the hub. `--dry-run` renders nothing, so it has nothing to scan. The
bundled catalog is skipped, since E1 tests it.

### E3 The `agents` component `[ ]`

An opt-in component (D2), `pytemplate/components/agents.toml`, compatible with `fastapi`,
`library`, and `python`. It renders, in each compatible profile tree:

| Path | Content |
| --- | --- |
| `.claude/agents/python-reviewer.md` | A reviewer subagent (`tools: Read, Grep, Glob, Bash`). It reviews `git diff` with `uv run ruff check`, `uv run mypy`, and `uv run pytest`, then works through a checklist adapted from ECC's: security (SQL built from strings, `subprocess` with `shell=True`, path traversal, `eval`, `pickle`/`yaml.load`, secrets in code), error handling, type hints, and tests for the change. The `fastapi` tree adds the FastAPI items: thin routers, separate request and response schemas, no secrets in response models, dependency overrides cleared in tests. |
| `.claude/skills/verify/SKILL.md` | Run the profile's lifecycle commands in order, stop at the first failure, and report each command's real exit status. Never report a skipped check as passing. |
| `.claude/skills/tdd/SKILL.md` | Write the failing test first and show it failing; implement; show it passing; refactor; then `verify`. |
| `.claude/skills/security-review/SKILL.md` | A checklist for a diff: secrets and `.env`, input validation, injection, dependency additions (`uv add` only, bounds), and auth for the `fastapi` profile. |
| `.agents/skills/verify/SKILL.md`, `.agents/skills/tdd/SKILL.md`, `.agents/skills/security-review/SKILL.md` | The same three skills for Codex and other Agent Skills clients; byte-identical to the `.claude` copies (tested) |

Rules:
- No hooks and no `settings.json` (D3). The component must pass E1 with no findings.
- The skill and agent files are `.jinja` only where they name the package or the profile's
  commands. Lines stay within 100 characters for a 41-character project name.
- The lifecycle commands written in `verify` must equal the profile's `lifecycle_commands`
  (tested, like AGENTS.md today).
- `AGENTS.md.jinja` in each profile gains an "Agent kit" section when `agents` is chosen. It
  names the reviewer and the three skills.
- Add `agents` to the `components` choices in `questions.yml`. Give it a security note that the
  files are instructions only and run nothing.
- No profile version changes, because projects without the component are unchanged. The new
  component starts at `version = "1"`.

### E4 Skill updates `[ ]`

- `pytemplate-author`: a short "Agent files in a pack" section. Ship AGENTS.md and CLAUDE.md, and
  optionally skills and agents. Never ship hooks, command-running settings, or broad permissions,
  because `pack check` refuses them (E1). Start MCP servers with `uv run`. Then add a skill
  checklist adapted from `skill-stocktake`: one job per skill, a description that says when to
  use it, commands that exist in the project, and no secrets.
- `pytemplate`: after `create`, if the project has the `agents` component, tell the user about
  the `verify` skill. In the pack step, show any E2 warnings to the user before going on.
- Both copies (`pytemplate/skills/` and top-level `skills/`) stay identical (tested today).

### E5 Docs and release `[ ]`

- CHANGELOG "Unreleased": E1 to E4, crediting ECC's ideas (MIT) by name and link. Name ECC only
  in the CHANGELOG and this plan, never in templates (no consumer coupling).
- README: one line for the `agents` component, and one for the agent-config scan.
- pytemplate-hub pull request: the `learn/packs` page lists the agent-config rules, and the
  `learn/guide` page lists the `agents` component.
- Version 3.9.0, and the tag, only on the maintainer's word.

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
- The `agents` component: verify commands match `lifecycle_commands`; `.claude` and `.agents`
  copies are identical; line lengths.
- Smoke (`PYTEMPLATE_SMOKE=1`): the component sets gain `agents`, and the generated project's
  lifecycle stays green.

## 5. Decisions

| # | Decision |
| --- | --- |
| D1 | Adopt ideas, not code: ECC is not installed, vendored, or a dependency, and no ECC text is copied verbatim. The AgentShield npm package is not used; E1 is standard library only. |
| D2 | Agent files are an opt-in component (`agents`), not part of every profile (maintainer, 2026-12-21). |
| D3 | No hooks in generated projects (maintainer, 2026-12-21); a project runs nothing automatically. |
| D4 | Scan strictness: errors for hooks, command-running settings, and broad or bypassing permissions; warnings for non-uv MCP servers and literal secrets in `env` (maintainer, 2026-12-21). |
| D5 | Not adopted: ECC's installer, its memory and "instincts" learning, orchestrator and multi-agent commands, language rules other than Python, its 300+ skills, and its dashboard. Each is outside a deterministic Python project factory. |

## 6. Phases

One pull request each. Each phase is done by one `worker` agent in its own worktree, from a
brief that names the files.

| Phase | Scope | Depends on |
| --- | --- | --- |
| A | E1 and E2, with their tests | — |
| B | E3, with its tests | — (runs alongside A; whichever merges second runs the other's tests) |
| C | E4 | A |
| D | E5, the hub pull request, and 3.9.0 after the maintainer's word | A, B, C |
