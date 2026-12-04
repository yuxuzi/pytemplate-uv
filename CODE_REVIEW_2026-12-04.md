# pytemplate-uv 3.8.0 release review

Date: 2026-12-04

Sources: the Antigravity release review of `main` at 2637143 (all 3.8 additions), and an
independent review of the whole codebase on the same day. This file replaces
`CODE_REVIEW_2026-11-26.md`, the 3.7 review, whose one Medium finding is closed (below).

Status column: the fixes are on branch `feat/3.8-measure` (commits 33424b4, 36db846, 1daa1f4),
not yet merged.

## Scope

Code, security, contract, and release readiness of everything 3.8 adds: `search`, `pack check`,
`pack init`, `pack from-project`, `--outdated`, the three bundled skills, `api.py`, `main.py`,
PLAN.md, CHANGELOG.md, README.md, and the tests. The independent review also covered the CLI and
request path, profile and component loading, local and git packs, rendering and publication,
skill installation, and the bundled templates, with attention to filesystem boundaries,
untrusted packs, subprocesses, determinism, and the public API.

## Summary

3.8 is close to release. The safety model holds throughout: Copier runs with `unsafe=False`,
`from-project` and `pack init` never run code from their source and filter secrets, `skill
install` refuses symbolic links, and hub packs are fetched by pinned commit and digest. The
release review found one High bug (`from-project` on a one-word project), two Medium bugs in
`search`, and several Low items. All are fixed with tests. The independent review found nothing new.

## Findings

| # | Severity | Finding | Status |
| --- | --- | --- | --- |
| 1 | High | `from-project` breaks the package when project and package share a name | Fixed, tested |
| 2 | Medium | `search` lets a `PackError` escape the CLI handler | Fixed, tested |
| 3 | Medium | `search` crashes on a `checked_on` datetime | Fixed, tested |
| 4 | Low | `pack check --outdated` ignores dependency groups | Fixed, tested |
| 5 | Low | `pack check` may render or choose a planned component | Fixed, tested |
| 6 | Low | Typer group help text out of date | Fixed |
| 7 | Low | Multi-line `uv` commands in CI workflows are split | Fixed, tested |
| 8 | Low | More secret and credential file names | Fixed, tested |
| 9 | Low | `SourceInfo` and `ProfileSummary` not exported from `pytemplate.api` | Fixed |
| 10 | Low | `pytemplate-author` skill: uppercase example name, obsolete folder rule | Fixed |
| 11 | Medium (3.7) | Forced skill install could follow a symlink | Closed in 3.7.2 |
| 12 | Low (3.7) | Generated-project smoke tests are opt-in | Release gate, run below |

### 1. High: `from-project` breaks the package when project and package share a name

`pytemplate/from_project.py`, `_Names.variable()`. For a one-word project such as `widget`,
`project_name == package_name`, and every match became `{{ project_name }}`, including the
package folder and `from widget import VALUE`. Rendering as `my-widget` produced a
`my-widget/` folder and `from my-widget import VALUE`, a syntax error.

Fix: when the two names are the same word, context decides. Path segments, Python files,
matches after `from` or `import`, and matches followed by `.x` or `:x` (such as
`"widget.cli:main"`) become `{{ package_name }}`; prose and `name = "widget"` stay
`{{ project_name }}`. The replacement counts follow the same choice. Regression test: a `widget`
project rendered as `my-widget` gets `my_widget/`, `from my_widget import VALUE`,
`name = "my-widget"`, and `my-widget = "my_widget.cli:main"`.

### 2. Medium: `search` lets a `PackError` escape

`pytemplate/main.py`, the `search` command. `_read_url()` uses the git timeout, which raises
`PackError` for a bad `PYTEMPLATE_GIT_TIMEOUT`. The command caught only `SearchError`, so
`PYTEMPLATE_GIT_TIMEOUT=invalid pytemplate search --index https://… --json` crashed with a
traceback.

Fix: catch `RequestError`, as the `pack` commands do. Test: the CLI exits 1 with
`{"ok": false, …}` naming the variable.

### 3. Medium: `search` crashes on a `checked_on` datetime

`pytemplate/search.py`, `_date()`. `datetime` is a subclass of `date`, so an entry with
`checked_on = 2026-12-04T12:00:00Z` passed through, and `today - checked_on` raised `TypeError`.
A `checked_on` a day ahead of the local clock also gave a negative age.

Fix: a datetime counts as its day, and the age is at least 0. Test: a datetime one day ahead
gives that date and age 0.

### 4. Low: `--outdated` ignores dependency groups

`pytemplate/pack_check.py`, `_outdated_problems()`. Only `dependencies` were read, so a stale
floor in `dependency_groups` (such as `dev = ["pytest>=7"]`) went unreported. Fixed for
profiles and components. Test: a `dev` group floor a major version behind is reported.

### 5. Low: a planned component may be rendered or chosen

`pytemplate/pack_check.py`, `_variant()` and the variant list. A planned component could be
picked as the `requires_any` alternative, or rendered as an optional variant, and then fail with
`ComponentCompatibilityError`. Planned components are now skipped in both places. Tests: a planned
optional component is not rendered, and a component whose `requires_any` alternatives list a
planned one first renders with the other; both fail without the fix.

### 6. Low: help text

`skill` said "the AI agent skill for creating projects" and `pack` named only checking. Both
now name every skill and command.

### 7. Low: multi-line `uv` commands in CI workflows

`pytemplate/from_project.py`, `_workflow_commands()`. A `run:` block was split line by line,
so a command continued with `\` failed to parse and its other lines were reported as skipped.
Converting pytemplate-hub found the same problem, and more: commands were read from scheduled
and deploy workflows too. Fixed: continued lines are joined, shell control words (`if`, `fi`,
and so on) are not reported, only workflows that run on `push` or `pull_request` are read, and a
command that reaches outside the project (`../`) is not kept. Tests cover each.

### 8. Low: more secret and credential files

`from-project` left out `.env*` but not `prod.env`, `.pypirc`, `.netrc`, or `.npmrc`. It now
leaves out every `*.env` except `.env.example`, and those three credential files. Test
extended.

### 9. Low: `pytemplate.api` exports

`api.search()` returns `SearchReport.source` (`SourceInfo`) and `SearchResult.profiles`
(`ProfileSummary`), which were not exported. Both are now in `pytemplate.api.__all__`.

### 10. Low: `pytemplate-author` skill

The example project name `NEW-NAME` was uppercase, which `create` refuses; it is now
`new-name`. The rule "never name the pack folder after the old project's name" was obsolete,
since `--forbid` skips `.copier-answers.yml` and `.pytemplate.toml`; it is removed. A separate
trial (below) led to a larger rewrite of the skill's template section.

### 11. Closed in 3.7.2: forced skill install could follow a symlink

Original 3.7 review: `install_skill(..., force=True)` wrote through an existing `SKILL.md`
symlink. In 3.8, `install_skills()` checks each skill directory and target for symlinks before
writing anything, writes to a staged file in the same directory, and publishes with
`os.replace()`. `tests/test_skill.py` covers the refusal.

### 12. Release gate: generated-project smoke tests are opt-in

`tests/test_generated_projects.py` needs network, so a default run does not prove every
profile and component set installs and passes its lifecycle. Run it before tagging (results
below).

## Measurements (PLAN.md §4)

| Measurement | Result |
| --- | --- |
| `search --json` size | 0.3–5.8 KB for typical queries (`fastapi postgres` 1,332 B; `cli typer` 5,783 B); all 8 packs 9,457 B. The old skill read the whole 54,167 B index. |
| Age of each listed pack's last check | 0–9 days: 5 packs checked 2026-11-25 with 3.6.0, 3 packs 2026-12-04 with 3.7.1 |
| Hub verdicts | All 8 listed packs and the hub's sample pack pass `pack check` with no errors (3 quant packs: agent-ready warnings only) |
| Real project 1: quant-toolbox (102 files) | `--lifecycle` passes; 493 tests pass renamed. 2 hand edits left (a link and an identifier, both flagged in the report). Found: undeclared pytest, a package name inside a longer word, `--forbid` matching the pack's path. All fixed. |
| Real project 2: pytemplate-hub | `--lifecycle` passes in 35 s (605 s before the fix); its 288 tests pass renamed. 2 hand edits left (flagged). Found: file names with template syntax dropped, so 38 tests failed; commands read from scheduled and deploy workflows. Both fixed. |
| Copier template: pawamoy/copier-uv | Adapted with the skill alone in about 2 min of agent time, about 24 hand-edited files, 8 check runs; 0 errors; rendered project 8 passed, 2 skipped |
| Cookiecutter redo: cookiecutter-pytest-plugin | About 2 min, about 25 hand-edited files, 3 check runs; `--lifecycle` passes; rendered project 3 passed. The 3.7 hand-made pack is richer (ruff, mypy, AGENTS.md, CHANGELOG); the skill now asks for these. |

The two trials found 11 gaps in the `pytemplate-author` skill and 5 unhelpful messages. The skill
now covers what every pack needs: `.jinja`-only rendering, the profile question,
`_subdirectory`, the answers file, a default for every question, filters lost with
`_jinja_extensions`, include paths, symlinks, repo-only files, hook-driven choices, `{% now %}`,
and AGENTS.md. `pack check` now says what to do for a symlink, forbidden text, a required
question with no default, and an unknown filter.

## Verification

Run on `feat/3.8-measure` (1daa1f4), 2026-12-04:

- `uv run pytest -q`: 903 passed, 30 skipped (the opt-in smoke tests), on ef7c971.
- `uv run ruff check .`: all checks passed.
- `uv run ruff format --check pytemplate tests`: 50 files already formatted.
- `uv run mypy`: no issues in 23 source files.
- `uv build` and `uvx twine check --strict`: wheel and sdist pass (still 3.7.2); the wheel holds
  all three skills.
- `PYTEMPLATE_SMOKE=1 uv run pytest tests/test_generated_projects.py`: 30 passed in 198 s, on ef7c971.

The independent review could not run uv in its own environment, so it claimed no results. The
runs above are fresh.

## Before tagging v3.8.0

- [x] Fix the High and Medium findings, with regression tests.
- [x] PLAN.md §4 measurements.
- [x] Generated-project smoke tests pass.
- [ ] Version 3.7.2 → 3.8.0; CHANGELOG "Unreleased" → `## [3.8.0] — date`; U6 marked done
  (on the maintainer's word).
- [ ] `uv build && uvx twine check --strict dist/*` on the release commit, then tag.
- [ ] After PyPI: merge pytemplate-hub #42; switch hub `verify` to `api.check_pack` and set the
  floor `pytemplate-uv>=3.8`.
