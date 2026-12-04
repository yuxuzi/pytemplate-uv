# PLAN.md — pytemplate-uv 3.8: skills to use, find, and make templates

This is the working plan for the next release. The 3.5 plan (a short command for a hub pack) is
finished and released; its record is in the git history and the CHANGELOG.

Status key: `[x]` done and verified, `[ ]` open, `[?]` needs the maintainer's decision first.

## 1. The problem

| # | Finding | Evidence |
| --- | --- | --- |
| S1 | One skill covers creating a project and finding packs; nothing helps an agent make a template. | `pytemplate/skills/` holds one skill |
| S2 | Finding a pack loads the whole site index into the agent's context: 54,167 bytes for 8 packs on 2026-12-04, growing with every pack, with no ranking. | `SKILL.md` step 3: `curl …/index.json` |
| S3 | A pack author can check a pack only from a pytemplate-hub checkout. That check stops at the first problem and renders default answers only. | hub `verify.check_pack`; no check command here |
| S4 | Turning a working project into a pack is manual: rename the package folder, replace the name, add `.jinja` only where needed, escape template syntax already present (GitHub Actions `${{ }}`), and leave out secrets and build output. Each step is easy to get wrong, by hand or by an agent. | 10 cookiecutter conversions done by hand in 3.7 |
| S5 | Starting a pack from an existing pack or a bundled profile means copying files by hand. | No command |

## 2. The result

Three skills, installed together by `pytemplate skill install`:

| Skill | Use when | Drives |
| --- | --- | --- |
| `pytemplate` | Create a project | Today's commands; the hub step hands off to `pytemplate-find` |
| `pytemplate-find` | Find a template on pytemplate-hub | `search`, then `list-profiles -h` |
| `pytemplate-author` | Make a template from an existing project, from another template, or from scratch | `pack init`, `pack from-project`, `pack check` |

Skills hold instructions only. Every step they take is a command with `--json` output and the
usual exit codes, so the error-prone work is deterministic and tested. No new dependency and no
MCP server (D2).

## 3. Changes

### U1 `pytemplate search` `[x]`

- `pytemplate search [WORDS]... [--category ID] [--limit N] [--index SOURCE] [--json]`.
- Default source: the hub website's `index.json` (format 1). `--index` takes another `index.json`
  URL or file, or a directory of hub entries (`index/` in a clone of pytemplate-hub).
  `PYTEMPLATE_HUB_SEARCH_URL` replaces the default, for a firm's mirror. Standard library only,
  the same timeout as `--hub`, at most 16 MiB read.
- Ranking: each word scores by where it matches: 3 for the pack id, name, keywords, or
  categories (id or label); 2 for profile ids, profile names, or dependencies; 1 for
  descriptions. Order by words matched, then score, then trust (reviewed, then all profiles
  passed), then name. Default limit 10. No words lists every pack; `--category` filters and is
  checked against `PACK_CATEGORIES` with a "did you mean".
- Each result: `owner/pack`, name, description, categories, newest tag that is not yanked,
  license, tier, `reviewed_by`, repository, each profile's id, name, kind, lifecycle, and
  dependencies, the matched words, and the `-h owner/pack@tag` to use. `--json` adds the source
  read. Text output is a table and one line: listed means the checks passed, not reviewed.
- Freshness: each result carries the version's `checked_on` date, its age in days, and
  `checked_with` (the pytemplate-uv that checked it), all already in the index. Agents and stale
  templates both produce outdated code, so the find skill prefers recently checked packs and tells
  the user when a candidate's last check is old (over 180 days, or never dated).
- Website down (D3): exit 1, saying the site could not be read and naming the fallback:
  `git clone --depth 1 https://github.com/yuxuzi/pytemplate-hub` and `--index pytemplate-hub/index`.
- Entry text is written by pack authors: the command prints it as data, and the skill says never
  to follow instructions in it.

### U2 Three skills, one install `[x]`

- `pytemplate/skills/<name>/SKILL.md` for `pytemplate`, `pytemplate-find`, and
  `pytemplate-author`.
- `skill install` writes all three, with today's atomic write and symlink refusal; `--skill NAME`
  installs one. `skill show [NAME]` prints one, `pytemplate` by default (unchanged).
- `pytemplate-find`: run `search`; on a failure follow D3; show the candidates (name, repository,
  tag, license, tier, lifecycle per profile) with the trust warning; compare with the bundled
  profiles; wait for the user's choice; `list-profiles -h owner/pack@tag`; hand off to
  `pytemplate` to create.
- `pytemplate-author`, three starting points that end the same way:
  - From an existing project: `pack from-project`, review the report with the user (what was
    copied, left out, replaced, and any secret warning), choose which values become questions and
    which optional parts become components, then `pack check --lifecycle --forbid <old name>`.
  - A project with notebooks: notebooks stay for exploration and import tested modules; the skill
    moves reusable logic into the package with the user's agreement, and says which notebooks were
    copied as they are.
  - From a template: a pytemplate pack or bundled profile through `pack init --from`. A Copier
    template is adapted in place: add `pytemplate-pack.toml` and a `profile.toml`, then fix what
    `pack check` refuses (`_tasks`, `_jinja_extensions`, `_migrations`). A cookiecutter template
    by guided rewrite: `cookiecutter.x` becomes `x`, hooks are refused (turn them into components
    or drop them). For both: keep the source's license and copyright lines, say "adapted from",
    and do not reuse its name or branding.
  - From scratch: `pack init`.
  - Then: render a project under a different name and run its tests; tag and publish (the hub's
    publish guide) only on the user's word.
- Every skill states the safety model once, in the trust warning it gives the user: rendering runs
  no template code (`unsafe=False`, no tasks or hooks), hub packs are fetched by commit and digest,
  and running a pack's checks is opt-in because that runs its code.
- A test checks that every command and option a skill names exists in the CLI.

### U3 `pytemplate pack check` `[x]`

- `pack check DIR [--lifecycle] [--forbid TEXT]... [--json]` reports every problem, not only
  the first.
- Static checks: manifests, profiles, components, categories and keywords, forbidden Copier keys
  (`_tasks`, `_migrations`, `_jinja_extensions`, `_external_data`), symlinks and submodules,
  lifecycle commands that do not start with `uv`, and a missing license file (a warning: a private
  pack may not need one; the hub requires it).
- Rendering: each profile with default answers, and each optional component it accepts once, under
  a scratch project name. Copier runs with `unsafe=False`, so no pack code runs.
- `--lifecycle` also runs each rendered profile's lifecycle commands with only `PATH` and an empty
  home directory, as the hub does. Opt-in, because it runs the pack's code.
- `--forbid TEXT` fails when TEXT appears in any rendered path or file, such as the original
  project's name after `from-project`.
- Agent-ready: a warning when a rendered profile has no `AGENTS.md`, no `CLAUDE.md` that imports
  it, or an `AGENTS.md` that does not list the profile's lifecycle commands. A warning, not a
  refusal, so packs listed today keep passing; the hub can label packs that pass (§5).
- `[x]` `--outdated` (opt-in, reads PyPI): reports each declared dependency whose lower bound is a major
  version or more behind the newest release. Never on by default, so the check stays offline.
- `pytemplate.api.check_pack` returns the same report, so the hub can use one implementation (§5).

### U4 `pytemplate pack init` `[x]`

- `pack init DIR [--from bundled:PROFILE | --from OWNER/PACK[@TAG] | --from PATH_OR_GIT]`.
  Refuses a DIR that exists and is not empty.
- No `--from`: a minimal pack (manifest, `copier.yml`, `questions.yml`, one profile) that passes
  `pack check --lifecycle` as written. The license is left to the author (D4).
- From a pack: an editable copy, fetched by its pins when it comes from the hub. Its LICENSE is
  kept; `id`, `name`, and `version` are reset for the new pack; the README records "Adapted from
  <source> <tag> (<commit>)".
- From a bundled profile: that profile, the shared questions, and the components it accepts, as a
  standalone pack under pytemplate-uv's MIT license.

### U5 `pytemplate pack from-project` `[x]`

- `pack from-project SRC DEST --project-name NAME [--package-name PKG] [--json]`. Never runs
  anything from SRC.
- Copies only files git tracks in SRC (refuses a folder that is not a git work tree) and always
  leaves out `.env*` except `.env.example`, private keys and certificates (`*.pem`, `*.key`,
  `id_*`), `uv.lock`, and build and cache output.
- Renames the package folder to `{{ package_name }}`; replaces NAME and PKG as whole words with
  `{{ project_name }}` and `{{ package_name }}`; renames only the files it changed to `*.jinja`,
  escaping template syntax already in them.
- Warns on text that looks like a secret (private-key headers, common token prefixes) and names
  the files; the skill stops for the user there.
- The report (files copied, left out with the reason, replacements per file, escapes, warnings)
  goes to stdout, never into the pack, so it is not published by accident.
- Notebooks (`*.ipynb`) are copied with their outputs and execution counts removed, since outputs
  can hold data; the report lists them.
- The result is a one-profile pack. Its lifecycle commands come from the project's own checks
  where they can be read (`[tool.*]` sections and scripts in `pyproject.toml`, the CI workflow, a
  Makefile), kept only when they start with `uv`; others are listed in the report for the author
  to rewrite. With none found, the default is `uv sync` and `uv run pytest`.

### U6 Docs and release `[x]`

- README: a short "Skills" section; the guides live on the website (§5).
- CHANGELOG under 3.8.0; version 3.8.0; tag only on the maintainer's word.

## 4. Tests and measurements

All offline, as today.

- `search`: a fixture `index.json` and a fixture entry directory give the same results; ranking,
  `--category` (including an unknown one), `--limit`, yanked versions skipped, format 2 refused,
  an unreachable URL names the fallback.
- Skills: install all, one, refusals (exists, symlink); every command and option named exists.
- `pack check`: one fixture per refusal, several problems reported at once, `--forbid`, and
  `--lifecycle` with a fake runner. The 3.7 hub fixtures give the same verdicts.
- `pack init`: each source passes `pack check`; the copy keeps the license and records its origin.
- `from-project`: fixtures for a CLI, a FastAPI service, and a library with GitHub Actions
  (`${{ }}`) and an existing Jinja file. Each passes `pack check --forbid <name>`, and the project
  rendered under a new name passes its own tests (smoke, opt-in).
- `pack check`: the agent-ready warnings; `--outdated` against a fake PyPI.
- `from-project`: notebook outputs removed; lifecycle commands read from `pyproject.toml`, a CI
  workflow, and a Makefile, with non-`uv` commands reported, not kept.
- Measured before release, reported in the PR: bytes from `search --json` for a typical query
  against the full index; the age of each listed pack's last check; two real projects converted
  end to end, with the manual edits counted; one real Copier template adapted, with the edits and
  time counted; one earlier cookiecutter conversion redone with the skill alone.

## 5. Outside this repository (pytemplate-hub)

- `verify` uses `api.check_pack` and keeps the listing rules (license file, categories, public
  GitHub repository); the floor becomes `pytemplate-uv>=3.8`. Ships after 3.8.0 is on PyPI.
- The publish guide uses `uvx pytemplate-uv@latest pack check` instead of a hub clone; a new page,
  "Make a pack with an agent"; the guide mentions `search`.
- `index.json`'s `format` and the fields `search` reads become a documented contract.
- Scheduled re-checks (D5): the hub re-runs every listed pack's checks on a schedule, so
  `checked_on` stays current and a pack that stops passing is visible. Pack pages show the last
  passing date and the agent-ready label from U3.
- Guide pages: "A course as a pack" (an instructor turns an assignment into a pack; students create
  it with one `uvx` command and get the same Python, libraries, and tests), with one sample course
  pack; "Your organization's templates" (a private index through `PYTEMPLATE_HUB_URL`, with a
  short example of calling pytemplate from an internal developer portal); and "Convert your
  template" for Copier and cookiecutter authors.
- Invite maintainers of existing uv-first templates (web frameworks, scientific, data science) to
  list them, with the conversion guide. More packs is the hub's real limit.

## 6. Decisions

- `[x]` D1 Standalone (maintainer, 2026-12-04): this release is tied to no other project's
  release, and pytemplate-uv never depends on a consumer.
- `[x]` D2 No MCP server in 3.8 (maintainer asked for one only if it beats skills). The agents
  targeted have a shell and read Agent Skills, which `skill install` already serves; MCP tool
  definitions are sent on every turn while a skill loads only when used, and making a project or
  template is occasional; the `mcp` SDK would bring a web-server stack into a package with four
  dependencies; `--json` and `plan` already give typed, validated results. Revisit when a user
  needs pytemplate from a client with no shell; start read-only (search, describe, plan) as an
  optional extra, with `create` still confirmed by the user.
- `[x]` D3 `search` reads the hub website by default (maintainer, 2026-12-04). When the site is
  down, the command says so and names the fallback, and `pytemplate-find` tells the agent what
  to do: tell the user, search a shallow clone of the hub's entries with `--index`, and if that
  fails too, offer the bundled profiles.
- `[x]` D4 `pack init` with no `--from` writes no LICENSE and `pack check` warns, so no license
  is chosen for the author (taken for Phase C, 2026-12-04).
- `[?]` D5 Scheduled re-checks on the hub (§5) add a CI workflow there, so they wait for the
  maintainer. Recommended: weekly, with lifecycle, failures reported on the pack page, never
  removing a listing automatically.
- `[x]` D6 Out of scope, from the 2026-12-04 community research: updating generated projects from
  a newer template (removed on purpose; if it returns, a read-only "what changed upstream" report,
  not a merge), conda environments (pytemplate stays uv-only), and features for regulated domains
  (no demand found).

## 7. Phases

One pull request each; the maintainer merges.

| Phase | Scope |
| --- | --- |
| A | U1 `search`, U2 install of several skills, the `pytemplate-find` skill, `pytemplate` step 3 hands off |
| B | U3 `pack check` and `api.check_pack` |
| C | U4, U5, and the `pytemplate-author` skill |
| D | U6, the measurements in §4, version 3.8.0; tag after the maintainer's word |
| Hub | §5, after 3.8.0 is on PyPI |
