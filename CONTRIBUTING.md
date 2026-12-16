# Contributing

Thanks for helping improve pytemplate-uv. Please be respectful and constructive in issues and
reviews.

## Setup

[uv](https://docs.astral.sh/uv/) is the only prerequisite.

```bash
git clone https://github.com/yuxuzi/pytemplate-uv
cd pytemplate-uv
uv sync
```

## Checks

Run these before opening a pull request. CI runs the same commands.

```bash
uv run ruff check .
uv run ruff format --check pytemplate tests
uv run mypy
uv run pytest
uv build && uvx twine check --strict dist/*
```

After any template or component change, also run the generated-project smoke tests. They need
network access and take several minutes; `PYTEMPLATE_SMOKE_PROFILE` limits them to one profile
(`python`, `library`, or `fastapi`):

```bash
PYTEMPLATE_SMOKE=1 uv run pytest tests/test_generated_projects.py
PYTEMPLATE_SMOKE=1 PYTEMPLATE_SMOKE_PROFILE=fastapi uv run pytest tests/test_generated_projects.py
```

## Changing the command line

- `pytemplate/main.py` is presentation only; put logic in a module that does not import Typer
  (see `status.py` and `post_create.py`).
- Tests call `create` with `-y` (the old `--no-input` is a deprecated, hidden alias). Errors and
  warnings are on stderr, so assert on `result.stderr`; `--json` output is on `result.stdout`.
- Tests never need a real terminal or network: patch `pytemplate.main._stdin_is_tty`,
  `questionary.checkbox`, and `pytemplate.post_create.subprocess.run`.

## Changing templates

- Each profile has a manifest, `pytemplate/templates/<profile>/profile.toml`, and a Copier template
  tree, `pytemplate/templates/<profile>/template/`. Only files ending in `.jinja` are rendered; keep GitHub Actions `${{ }}` expressions in non-`.jinja` files, or wrap
  them in `{% raw %}` blocks.
- Generated projects must pass every resolved `lifecycle_commands` entry. The smoke test renders
  every distinct component set of every profile with a long project name and runs them all.
- Keep the profile's `AGENTS.md.jinja`, `README.md.jinja`, CI workflow, and `lifecycle_commands`
  consistent; tests check that the commands match.
- Never add Copier `_tasks` or `_migrations`, network access at render time, or real secrets.
- Questions live in `pytemplate/templates/questions.yml` and are shared by all profiles. Add new
  questions instead of renaming or removing existing ones, because request files pass answers by
  name.
- Name ignore files inside templates `.gitignore.jinja`; nothing under `pytemplate/templates/`
  may be git-ignored.
- Bump the profile `version` in `profile.toml` when generated output changes.

## Adding a component

1. Write `pytemplate/components/<id>.toml` (`pytemplate schema component`). Declare its
   `requires`, `conflicts`, dependencies, owned `paths`, `settings`, and `security_notes`.
2. Add its files, with plain names, to each compatible profile's `template/` tree, and list them in the
   manifest's `paths`. Files of unselected components are excluded automatically. Use
   `{% if '<id>' in components %}` blocks only inside files the profile or another component
   owns.
3. Add its dependencies to the profile's `template/pyproject.toml.jinja` and its settings to
   `template/.env.example.jinja`, inside `{% if '<id>' in components %}` blocks.
4. Add `<id>` to the `components` choices in `questions.yml` and to `optional_components` in each
   compatible `profile.toml`.
5. Run `uv run pytest tests/test_composition.py`, then the smoke tests. Composition fails if
   owned paths, dependencies, or settings drift from the manifest.

No change to `main.py`, `rendering.py`, or unrelated profiles is needed. Bump the component's
`version` when its generated output changes.

## Agent skills

The bundled skills are `pytemplate/skills/<name>/SKILL.md`. The top-level `skills/` directory is a
copy for skill registries that read a release tag; keep it identical
(`diff -r pytemplate/skills skills`).

## Documentation

User documentation lives on the [pytemplate website](https://yuxuzi.github.io/pytemplate-hub/learn/),
whose pages are Markdown in pytemplate-hub's `pytemplate_hub/site/learn/`. This repository keeps
only the README. When a change is user-visible, update the matching page in a pytemplate-hub pull
request.

## AI coding agents

[AGENTS.md](AGENTS.md) holds the instructions and invariants for AI coding agents; `CLAUDE.md`
imports it. Keep it current when commands, layout, or rules change.

## Pull requests

- Keep changes focused, add tests for behavior changes, and update `CHANGELOG.md` under
  "Unreleased".
- Describe what changed and how you verified it.

## Releases

Maintainers bump `version` in `pyproject.toml`, move the changelog entries under the new version,
and push a tag `vX.Y.Z`. The release workflow refuses a tag that differs from the project version,
then tests, builds, and publishes to PyPI through Trusted Publishing.
