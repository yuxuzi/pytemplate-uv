# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## Unreleased

## [3.8.2] — 2026-12-21

Released as a patch by the maintainer's choice, to keep 3.9 for a larger release. It adds
compatible features (a JSON field and two `pytemplate.api` names), and `pack check` is stricter: a
pack that ships hooks or broad AI-tool permissions now fails it.

### Added

- `pytemplate pack check` scans each rendered project's AI-tool configuration (`.claude/`,
  `.mcp.json`, `.cursor/`, `.vscode/`, `.gemini/settings.json`, `.codex/config.toml`) and
  reports hooks and command-running settings (including VS Code tasks that run on folder open),
  broad or bypassing permissions (including VS Code auto-approval), MCP servers that do
  not start with `uv` or `uvx`, and literal secrets in MCP environments. Hooks and permissions
  are errors; the rest are warnings. The same scan is available as `pytemplate.api.scan_agent_config`.
  The idea comes from ECC's AgentShield (https://github.com/affaan-m/ecc, MIT); the rules are
  reimplemented with the standard library.
- `create` and `create-from-config` with a template pack print each agent-config finding as a
  warning on stderr, and `--json` output carries an `agent_config` list. The project is still
  written: the warnings inform, and `pack check` is the gate.

### Changed

- The `pytemplate` agent skill runs `uvx pytemplate-uv@latest`, like the other skills and the
  README, so an agent never uses an older version that `uvx` has cached.
- Generated `AGENTS.md` has a `## Review guidelines` section with project rules for AI code
  reviewers: Codex, Copilot, and Claude Code read it. Rules are added per profile and component,
  and only for components a project chose. The review checklist ideas come from
  [ECC](https://github.com/affaan-m/ecc) (MIT). The profile versions are now `fastapi` 6,
  `python` 6, and `library` 2.
- The `pytemplate-author` skill says which AI-tool files a pack must not ship, and the
  `pytemplate` skill shows `create`'s agent-config warnings to the user before going on.

## [3.8.1] — 2026-12-04

### Added

- The `pytemplate`, `pytemplate-find`, and `pytemplate-author` agent skills are published in a
  top-level `skills/` directory, so skill registries (skills.sh, `gh skill`) that read a release
  tag find them. No code change.

## [3.8.0] — 2026-12-04

### Added

- `pytemplate pack check DIR [--lifecycle] [--forbid TEXT]... [--json]` checks a template pack and
  reports every problem, not only the first: manifests, profiles, components, categories and
  keywords, Copier settings that run code, symbolic links and submodules, lifecycle commands that
  do not start with `uv`, and a missing license file (a warning). It renders each profile with its
  default answers and each optional component once, with Copier's unsafe mode off. Exit 0 when
  there are no errors (warnings are allowed), 1 otherwise.
- `--lifecycle` also renders each profile and runs its lifecycle commands with only `PATH` and an
  empty home directory. It runs the pack's code, so it is opt-in.
- `--forbid TEXT` fails when the text appears in any rendered path or file, such as an old project
  name after a conversion.
- Agent-ready warnings for a rendered profile with no `AGENTS.md`, no `CLAUDE.md` that references
  `AGENTS.md`, or an `AGENTS.md` that does not list the profile's lifecycle commands. They warn and
  do not fail a pack.
- `pytemplate.api.check_pack` returns the same `PackReport`, with `PackProblem` and
  `ProfileReport`, so pytemplate-hub can use one implementation.
- `pytemplate search [WORDS]` finds packs listed on pytemplate-hub. It ranks by where each word
  matches, takes `--category` (checked against the categories), `--limit`, `--index` (an
  `index.json` URL or file, or a hub checkout's `index/` directory), and `--json`. The default
  source is the hub website, or `PYTEMPLATE_HUB_SEARCH_URL`. Yanked versions are skipped, and each
  result carries its check date, age, and `-h owner/pack@tag`. An index with format other than 1 is
  refused, and an unreachable website names the `git clone` fallback. `pytemplate.api.search`
  returns a `SearchReport`; `pytemplate.api` also exports its `SearchResult`, `SourceInfo`, and
  `ProfileSummary`.
- The `pytemplate-find` skill searches the hub, shows the candidates with their trust and check
  dates, and hands off to the `pytemplate` skill.
- `pytemplate pack init DIR [--from SOURCE] [--json]` starts a template pack. Without `--from` it
  writes a minimal pack (one profile, a small package, a test, and agent guidance) with no LICENSE,
  since the author chooses one. `--from bundled:PROFILE` writes that profile, its shared questions,
  and its components as a standalone pack under pytemplate-uv's MIT license. `--from OWNER/PACK@TAG`
  fetches a pack listed on pytemplate-hub by its pins; a local folder or a git URL makes an editable
  copy. A copy keeps its LICENSE, resets `id`, `name`, and `version` (0.1.0), and its README says
  "Adapted from" the source. A folder that exists and is not empty is refused.
- `pytemplate pack from-project SRC DEST --project-name NAME [--package-name PKG] [--json]` turns a
  git project into a one-profile pack. It copies only tracked files, never runs anything from the
  project, and leaves out `.env*` and `*.env` (except `.env.example`), `.pypirc`, `.netrc`, `.npmrc`,
  `*.pem`, `*.key`, SSH private keys (`id_rsa`, `id_ed25519`, ...), `uv.lock`, and build or cache
  output. It renames the package folder, replaces the project name and package name
  as whole words, makes a file `.jinja` only when its text changed, and escapes template syntax
  the project already had. Notebook outputs are cleared. Text that looks like a secret is reported by
  file and kind, and the skill stops for the user. The report goes to stdout, never into the pack.
  Its lifecycle commands come from `pyproject.toml`, the CI workflows, and the Makefile, and only
  commands that start with `uv` are kept. A CI workflow is one that runs on `push` (not of tags
  only) or `pull_request`; its deploy jobs (with an `environment`), jobs and steps with an `if`,
  commands inside a shell `if` or loop, and commands that reach outside the project are reported
  and not kept. A project that does not declare pytest gets
  `uv run --with pytest pytest`, so its tests run in the hub's clean environment. A name left inside
  a longer word (`quant-toolbox-plan`, `pkg_name_cache`) is warned about.
- `pack check --forbid` skips `.copier-answers.yml` and `.pytemplate.toml`, which record the pack's
  own path, so a pack folder may carry the original project's name.
- `pytemplate pack check DIR --outdated` also reads PyPI and warns when a declared dependency's lower
  bound is a major version or more behind the newest release. It is off by default, so the check stays
  offline; a failed lookup is a warning. `pytemplate.api.check_pack` takes the same option as
  `latest_version`.
- The `pytemplate-author` skill makes a pack from an existing project (with `pack from-project`),
  from another template (`pack init --from`, or a Copier or cookiecutter template adapted by hand),
  or from scratch (`pack init`). It checks the pack with the old name forbidden, renders it under a
  new name, and publishes only on the user's word. Its safety model is stated once, and it stops for
  the user at any secret warning.
- `pytemplate.api` exports `init_pack`, `InitReport`, `from_project`, `FromProjectReport`,
  `CopiedFile`, `LeftOut`, `SecretFinding`, `SkippedCommand`, `report_lines`, and
  `pypi_latest_version`.

### Changed

- `pytemplate skill install` writes all three skills (`pytemplate`, `pytemplate-find`, and
  `pytemplate-author`); `--skill NAME` installs one. Every target is checked before anything is
  written.
- `pack check` renders each optional component together with the components it requires (and the
  first compatible alternative of a `requires_any`). A profile whose component needs one of several
  components, such as the bundled FastAPI profile's `auth`, therefore passes the check; before, the
  component alone was refused.
- `pytemplate skill show [NAME]` prints a skill; the default is `pytemplate`.
- The `pytemplate` skill's step 3 hands off to `pytemplate-find` and no longer fetches `index.json`.

## [3.7.2] — 2026-11-29

3.7.2 fixes a security issue in `skill install --force`.

### Fixed

- `pytemplate skill install --force` refuses a `SKILL.md`, or a skill directory, that is a
  symbolic link instead of writing through it to a file outside the skills directory, and
  replaces the file atomically.

## [3.7.1] — 2026-11-25

3.7.1 makes a pack's digest the same on every operating system and refuses submodules.

### Fixed

- A git template pack is checked out with LF line endings on every machine, even when its
  `.gitattributes` sets `text=auto` and the machine's git config asks for CRLF (as on Windows). Its
  digest is therefore the same everywhere, and a pinned create is no longer refused on Windows.
- A git template pack that contains a submodule is refused with a `PackError`. A submodule is not
  fetched, so the digest would have left it out without a word.
- A pytemplate-hub entry is read up to 1 MiB; a larger one is refused with a message that suggests
  the full `--template` pins.

## [3.7.0] — 2026-11-25

3.7.0 fixes the list of categories a pack may declare.

### Changed

- A pack's `categories` must come from a fixed list: `cli`, `library`, `web`, `worker`, `data`, `ai`,
  and `quant`, the categories pytemplate-hub files packs under. An unknown or repeated category is
  refused with the list and a "did you mean" hint, so an author learns it while writing the pack,
  not when listing it. The `pack` JSON Schema gives the list as an enum. New categories arrive in
  later releases. `categories` stays optional; `keywords` stay free search words.

### Added

- `pytemplate.api.PACK_CATEGORIES`, the fixed list, so tools such as pytemplate-hub use the same one.

## [3.6.0] — 2026-11-25

3.6.0 moves the documentation to the pytemplate website and exports the pack digest.

### Added

- `pytemplate.api.pack_digest(root)` returns a pack's digest, the value `--template-digest` pins,
  so tools that record digests (such as pytemplate-hub) can use this package's function instead of
  their own copy. A test case shared with pytemplate-hub keeps the two in step.

### Changed

- The documentation moved to the website, <https://yuxuzi.github.io/pytemplate-hub/learn/>: the
  guide, template packs, the compatibility policy, and the tutorial. The README is now a summary
  that links to each page, and the old documentation site at <https://yuxuzi.github.io/pytemplate-uv/>
  redirects to the new pages. The package's Homepage and Documentation links point to the website.

## [3.5.0] — 2026-11-25

3.5.0 shortens the command for a pack on pytemplate-hub to `create <name> -h owner/pack`, and asks
for the profile when `-p` is missing.

### Added

- `-h, --hub OWNER/PACK[@TAG]` on `create`, `validate`, `plan`, and the `list-*` and `describe-*`
  commands (and `hub = "owner/pack@tag"` in a request file): the pack's repository, tag, commit,
  and digest are read from its pytemplate-hub entry, then checked exactly as the pinned
  `--template` form is. Without `@TAG`, the newest version that is not yanked is used. The
  resolved pins are announced on stderr, and `.pytemplate.toml` and `--json` record `hub`.
- A bare `-h` (with no value) shows the command's help; `--help` is unchanged.

### Changed

- Without `-p`, `create` in a terminal (no `-y`) asks which profile to create, with `python`
  first, instead of choosing `python` silently. A catalog with one profile uses it without asking;
  `-y` and `--json` keep the previous choice (`python`, or the error that lists the profiles).
  `validate` and `plan` never ask.
- The skill searches the hub's published `index.json` instead of cloning the hub, and resolves the
  chosen pack with `-h owner/pack@tag`. Reinstall it with `pytemplate skill install --force`.

## [3.4.0] — 2026-11-25

### Added

- `pytemplate-pack.toml` accepts two optional keys: `categories`, a list of lowercase slugs, and
  `keywords`, at most 12 lowercase strings of up to 30 characters. Only their shape is checked; the
  template hub owns the vocabulary. A wrong shape is refused with an error naming the key.
- `pytemplate.api` exports `PackManifest` and `read_pack_manifest()`, which read a pack's manifest
  including the two keys. The published `pack` JSON Schema lists them.

## [3.3.0] — 2026-11-24

3.3.0 connects pytemplate-uv to pytemplate-hub, the index of template packs: the skill can find a
pack there, and the README shows where to find and share packs.

### Added

- The `pytemplate` skill can look for a template pack on
  [pytemplate-hub](https://github.com/yuxuzi/pytemplate-hub) when the user asks for one or no
  bundled profile fits. It shows the candidates and whether each is listed or reviewed, waits for
  the user's choice, and pins the request to the listed commit and digest. Reinstall the skill with
  `pytemplate skill install --force`.
- `list-profiles`, `describe-profile`, `list-components`, and `describe-component` accept
  `--template-commit`, `--template-digest`, and `--no-cache`, so you can inspect exactly the
  pack revision you will render.

### Fixed

- The docs no longer claim that a cached pinned pack is refused when its tag moves. A cache hit is
  checked against the digest but not fetched again, so it renders the pinned files and notices a
  moved tag only on the next fetch (`--no-cache`).

### Documentation

- The README names [pytemplate-hub](https://github.com/yuxuzi/pytemplate-hub) as the place to
  find and share template packs, shows a pinned command from a listing, and links the hub's
  tutorial.

## [3.2.0] — 2026-11-17

3.2.0 makes the CLI friendlier and faster, adds a `library` profile with `release` and
`devcontainer` components, and hardens the CI of both this project and the projects it
generates. `--no-input` is deprecated in favour of `-y`.

### Added

- `-y`/`--yes` on `create` accepts the template defaults without prompting.
- A `library` profile: a typed package with tests and tooling, without a CLI. It offers `mcp`,
  `release`, and `devcontainer`.
- A `release` component for `python` and `library`: a PyPI trusted-publishing workflow on `v*`
  tags that checks the tag against the project version and publishes with attestations.
- A `devcontainer` component for every profile.
- Every generated project has a `.github/dependabot.yml` for Actions and uv with a 7-day cooldown.
- `pytemplate status [PATH]` lists the files changed, deleted, or added since generation, using
  `.pytemplate.toml`. It never writes.
- `create --git` makes a repository and a first commit, and `create --lock` runs `uv lock`. Both are
  opt-in and never run on `--dry-run`.
- In a terminal, `create` with no `-c` offers the profile's optional components to pick from.
- Errors suggest the closest profile, component, schema, or `--data` key.
- After `create`, the CLI prints the next steps: `cd`, then the profile's lifecycle commands.
- Shell completion of profile and component identifiers.
- `--template-ref` accepts a full commit hash.
- A git pack pinned to both a commit and a digest is cached and re-verified on every use.
  `--no-cache` or `PYTEMPLATE_NO_CACHE=1` turns this off; `PYTEMPLATE_CACHE_DIR` moves the cache.
- `pytemplate.__version__`.
- A documentation site, `SECURITY.md`, and issue forms.

### Changed

- Without `-y`, `create` refuses to start when stdin is not a terminal (exit 1), instead of failing
  in Copier after rendering began. `--json` implies `-y`.
- Errors and warnings go to stderr, unwrapped; JSON stays on stdout.
- `create --dry-run` runs the template's answer validators, as `validate` does.
- `validate` opens a template pack once instead of twice.
- `pytemplate --help`, `--version`, and the list, describe, and schema commands no longer import
  Copier; importing the CLI takes about a quarter of the time it did.
- Git runs without credential prompts and with a 120-second timeout (`PYTEMPLATE_GIT_TIMEOUT`).
- Pack safety checks parse YAML, including `!include`d files and flow style, and also refuse
  `_external_data`.
- Profile, component, manifest, and configuration errors are also `RequestError`s, so API callers
  can catch one type. They are still `ValueError`s.
- Generated workflows pin every Action to a commit SHA and check out without persisted
  credentials. The `python` and `fastapi` profiles are now version 5.
- Minimum versions: `copier>=9.5` and `typer>=0.15.4`, the oldest that pass the tests. `questionary`
  is now a direct dependency.
- The package is classified `Production/Stable`.

### Deprecated

- `--no-input`: use `-y`. It still works, hidden from `--help`, and prints a warning. It will be
  removed in 4.0.

## [3.1.0] — 2026-11-11

3.1.0 makes generated projects ready for AI coding agents. It also removes `pytemplate update`
without the deprecation period that [docs/compatibility.md](docs/compatibility.md) asks for;
that page records the exception.

### Removed

- **Breaking:** `pytemplate update`, the `update` API, `--template-source`, and the request-file
  key `template_source` are gone, along with the repository-root `copier.yml` that `update`
  fetched by tag. A generated project belongs to its owner from the first commit; to see what a
  newer release changed, generate a fresh project with the same answers and compare. Generated
  projects still record `.copier-answers.yml` and `.pytemplate.toml`.

### Added

- An `mcp` component for the `python` profile: a Model Context Protocol server over stdio on the
  official `mcp` SDK (2.x), with one read-only tool, a `<project_name>-mcp` command, a test that
  calls the tool through the server, and a `.mcp.json` that registers it for agents working in
  the project.
- Generated projects carry an `AGENTS.md`, the file most coding agents read. It holds what
  `CLAUDE.md` held.
- `skill install --agent agents` installs the skill into `.agents/skills`, which Codex and other
  Agent Skills clients read. `claude` remains the default.
- `--template-commit` and `--template-digest` (`template_commit` and `template_digest` in request
  files) refuse a git template pack whose tag moved or whose files changed, before any of it is
  read.
- Projects from a git pack record the commit and digest they were rendered from in
  `.pytemplate.toml`, and `plan --json` reports them.

### Changed

- Generated `CLAUDE.md` is now one line that imports `AGENTS.md`. The `python` and `fastapi`
  profiles are version 4.
- `mcp` is a reserved package name, like the other generated dependencies.
- Git template packs are cloned without line-ending conversion, so a pack has the same bytes on
  every machine.

## [3.0.0] — 2026-10-29

3.0.0 is the first release since 2.0.0. It includes the unreleased 2.1 work, listed after the
3.0 additions below. See [docs/compatibility.md](docs/compatibility.md) for the versioning and
deprecation rules that now apply.

### Breaking

- Components are real. Profile defaults are always included, requested components are added,
  and their requirements come in automatically. A selection used to have to equal the defaults
  exactly.
- The FastAPI profile (version 3) is a layered service, and its default needs no database.
  - Add `--component database` for persistence; it uses SQLAlchemy 2.x with Alembic migrations,
    and SQLModel is gone.
  - `/health` became `/health/live` and `/health/ready`.
  - Errors use the envelope `{"error": {"code", "message", "details", "request_id"}}`.
- The Dockerfile moved into the optional `container` component (both profiles).
- `.pytemplate.toml` is generation manifest schema 2:
  - template source and ref;
  - why each component is present;
  - the answers;
  - an owner for every file.
- Invalid requests exit with code 1 and render failures with code 2. Rejected template answers
  are reported as invalid requests.

### Added

- **Factory contract 1:**
  - strict, versioned `profile.toml` and `components/<id>.toml` manifests, with `kind`, `status`,
    `requires`, `requires_any`, `conflicts`, dependencies and groups, owned `paths`,
    environment `settings`, lifecycle commands, and security notes;
  - unknown keys and wrong types fail with the file name.
- `pytemplate plan`: the resolved components, dependencies, settings, and the exact file list,
  without writing anything.
- `--json` on every command except `update` and `skill`.
- `validate` and `plan` accept command-line options as well as a request file, and `validate` now
  runs the template's answer checks.
- `pytemplate schema {profile,component,pack,request,manifest}`: JSON Schemas for other tools.
- **Template packs:** `--template DIR|gh:org/repo` with `--template-ref TAG`, and `template` /
  `template_ref` in request files.
  - Packs render your own profiles under the same safety rules.
  - `_tasks`, `_migrations`, `_jinja_extensions`, and symlinks are rejected.
- `pytemplate.api`, the supported Python interface.
- **FastAPI foundation:**
  - api, application, domain, infrastructure, and bootstrap layers;
  - a service container wired through dependencies;
  - JSON logs with request IDs and secret redaction;
  - health and readiness endpoints;
  - production settings that refuse wildcard or localhost hosts and CORS, and `DEBUG`;
  - `serve` and `info` commands;
  - unit tests per layer, and integration tests through the real request path.
- **FastAPI components:**
  - `database`: SQLAlchemy 2.x async, Alembic, a repository and unit of work, SQLite locally, and
    a `postgres` dependency group, with per-test migrated databases;
  - `worker`: a task-queue port, an in-process adapter, and job endpoints;
  - `auth`, with exactly one of `auth-api-key` (hashed keys, constant-time comparison, a
    `hash-api-key` command) or `auth-oidc` (JWKS, issuer, audience, expiry, and asymmetric
    algorithms only), plus a principal and scopes, an audit sink, a rate-limit seam, and a
    generated `SECURITY.md`;
  - `container`.
- `docs/compatibility.md`.
- The smoke tests run every distinct component combination through its own lifecycle commands.

### Changed

- Generated `CLAUDE.md` is now one line that imports `AGENTS.md`. The `python` and `fastapi`
  profiles are version 4.
- `mcp` is a reserved package name, like the other generated dependencies.
- The bundled skill discovers components and previews requests with `plan --json`.
- CPython 3.15 is supported for the generator and for generated projects:
  - `python_version` accepts `3.15`;
  - classifiers and the generated CI matrices include it;
  - this repository's CI tests 3.11–3.15;
  - smoke tests generate projects whose minimum matches the job's interpreter, so ruff's and
    mypy's rules for the newest target are checked.
- Generated FastAPI code returns `Self` instead of quoted class names, which ruff rejects
  (UP037) for `python_version` 3.14 and later.

### Fixed

- Template paths fit within Windows' 260-character limit. Component files no longer use
  conditional names; `create` and `update` exclude the manifest `paths` of unselected components
  instead. Template paths are now at most 96 characters.
- `pytemplate update`:
  - resolves components against the release being updated to, not the installed one;
  - never adds a component that the target release made a default;
  - removes only the directories its exclusions emptied, leaving other empty directories in
    place;
  - reports pack and catalog problems as update errors before changing anything.
- Test output no longer depends on terminal width.

### From the unreleased 2.1 work

#### Changed

- Generated `CLAUDE.md` is now one line that imports `AGENTS.md`. The `python` and `fastapi`
  profiles are version 4.
- `mcp` is a reserved package name, like the other generated dependencies.
- Rendering uses Copier instead of Cookiecutter. Templates live in
  `pytemplate/templates/<profile>/` with a `copier.yml`; only `*.jinja` files are rendered.
- Generated projects depend only on `uv` and `uvx`: `uv_build` backend, PEP 735
  `[dependency-groups]`, `uv run` commands everywhere, pre-commit through `uvx`, and Dockerfiles
  that copy `uv` from its official image. Makefiles are gone.
- Generated projects pass their own `ruff check`, `ruff format --check`, strict `mypy`, and
  `pytest`; CI enforces this for every profile.
- The FastAPI profile was rebuilt:
  - an application factory and a `/health` endpoint;
  - typed settings with deny-by-default `ALLOWED_HOSTS` and CORS, and wildcards rejected in
    production;
  - structured `AppError` responses;
  - full CRUD including `PATCH`;
  - a `serve` CLI command;
  - an isolated in-memory test database.
- The package builds with `uv_build`; development tools moved to a `dev` dependency group.
- GitHub Actions (this repo and generated projects) use `actions/checkout@v7`,
  `astral-sh/setup-uv@v10.3.2`, `actions/upload-artifact@v7`, and `actions/download-artifact@v8`,
  which run on Node.js 24 instead of the deprecated Node.js 20.

#### Added

- `pytemplate update [DIR] [--to vX.Y.Z] [--apply]` upgrades generated projects with
  `copier update`:
  - a three-way merge that keeps user edits;
  - a dry run by default;
  - requires a clean git tree.
- Generated projects include `.copier-answers.yml` pointing at `gh:yuxuzi/pytemplate-uv` and the
  release tag. `--template-source` and the TOML key `template_source` support forks.
- A repo-root `copier.yml` git entry point, with questions shared through
  `pytemplate/templates/questions.yml`.
- A bundled agent skill for creating projects with Claude: `pytemplate skill install
  [--project|--dest DIR]` installs it and `pytemplate skill show` prints it. `--json` was added to
  the `list-*` and `describe-*` commands.
- `AGENTS.md` with instructions for AI coding agents working on this repository; `CLAUDE.md`
  imports it.
- Every generated project includes a profile-specific `CLAUDE.md`.
- `--data KEY=VALUE` on `create`, and a `[data]` table in TOML render requests.
- `describe-profile` lists template inputs.
- `pytemplate --version`.
- A `create-project NAME [OPTIONS]` executable that runs `create` directly. `pytemplate
  create-project` is now a visible, fully equivalent alias; previously it was hidden and lacked
  `--component`, `--data`, and `--template-source`.
- `.pytemplate.toml` records a SHA-256 inventory of rendered files.
- Validators for `package_name`, `license` (SPDX), and single-line text answers.
- A release workflow that publishes to PyPI through Trusted Publishing.

#### Fixed

- Template `.gitignore` files are now `.gitignore.jinja`. Their `.env.*` rule had silently kept
  the FastAPI `.env.example` template out of git.
- Output no longer depends on `$USER` or other environment variables.
- `--force` replaces the project instead of merging into it, and failed renders leave no partial
  output.
- Template dotfiles (`.gitignore`, CI workflow, pre-commit config) are included in the wheel.
- Generated `.gitignore` excludes `.env`. FastAPI now ships `.env.example` instead of a tracked
  `.env` with placeholder secrets.
- FastAPI:
  - the Content-Security-Policy no longer blocks `/docs`;
  - CORS no longer combines `*` with credentials;
  - the Docker healthcheck targets an existing endpoint without needing `curl`;
  - the container can write its SQLite database.
- The `license` and `python_version` answers now affect generated metadata, classifiers, and the CI
  matrix.

#### Removed

- Cookiecutter dependency, `cookiecutter.json` files, and the unused template toggles.
- black (ruff formats the code).

## [2.0.0]

- Previous release.
