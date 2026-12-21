# pytemplate-uv

<p align="center">
  <img src="https://raw.githubusercontent.com/yuxuzi/pytemplate-uv/main/.github/assets/logo.svg" alt="pytemplate-uv logo" width="160">
</p>

<p align="center"><strong>Generate once. Own your code.</strong></p>

<p align="center">

[![PyPI](https://img.shields.io/pypi/v/pytemplate-uv)](https://pypi.org/project/pytemplate-uv/)
[![Python](https://img.shields.io/pypi/pyversions/pytemplate-uv)](https://pypi.org/project/pytemplate-uv/)
[![CI](https://github.com/yuxuzi/pytemplate-uv/actions/workflows/ci.yml/badge.svg)](https://github.com/yuxuzi/pytemplate-uv/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

</p>

pytemplate-uv is a deterministic application factory that generates **uv-native** Python
projects: choose a profile (a typed CLI package, a library, or a FastAPI service), add components
(database, authentication, background jobs), and get a project that passes linting, formatting,
type-checking, and tests from its first commit.

**Documentation: <https://yuxuzi.github.io/pytemplate-hub/learn/>.** The tutorial and every guide
live on the website; this README is a summary that links to them.

```bash
uvx pytemplate-uv@latest create my-tool -y
cd my-tool
uv run pytest
```

<p align="center">
  <img src="https://raw.githubusercontent.com/yuxuzi/pytemplate-uv/main/.github/assets/demo.gif" alt="Terminal recording: uvx pytemplate-uv@latest creates a FastAPI project with a database, then ruff, mypy, and pytest pass in the new project" width="860">
</p>

- **Deterministic:** identical requests produce byte-identical projects.
- **Checked:** every bundled component combination is generated and checked in CI.
- **uv-native:** generated projects need only `uv` and `uvx` (no pip, virtualenv activation, or make).
- **Type-safe:** strict mypy on generated code; requests are validated before anything is written.
- **Extensible:** template packs add your own profiles and components without forking.

## How it differs from cookiecutter and uv init

| | `uv init` | cookiecutter | pytemplate-uv |
| --- | --- | --- | --- |
| What you start with | A minimal `pyproject.toml` and a hello-world module | Whatever one template ships | A profile plus the components you pick, with tests, lint, type-checking, and CI |
| Combining features | Not applicable | One template per shape; options are `if` blocks inside it | Components declare `requires` and `conflicts`; the generator resolves them and merges dependencies |
| Checked before writing | Not applicable | Free-text answers are not validated; there is no dry run | `validate` and `plan` check the request and list the exact files, writing nothing |
| Code that runs at generation | None | Pre- and post-generation hooks run any Python | None: Copier tasks, migrations, and Jinja extensions are refused, so a pack cannot run code |
| Same request, same output | Depends on your Python and git configuration | Depends on the template and its hooks | Byte-identical; no clock, environment, or network in the template context |
| After generation | Nothing recorded | Answers kept in a replay file in your home directory | `.pytemplate.toml` records the request; `pytemplate status` lists what you changed since |
| Sharing templates | Not applicable | Any git repository | Template packs, checked by `pack check` and pinned by tag, commit, and digest on the hub |

Use `uv init` when you want an empty uv project and will add everything yourself. Use pytemplate-uv
when you want a project that already passes its checks, built from parts you can combine. If you
already have a cookiecutter template, the `pytemplate-author` skill converts it into a pack
([Make a pack with an agent](https://yuxuzi.github.io/pytemplate-hub/learn/agent/)).

## Documentation

| Page | What it covers |
| --- | --- |
| [Tutorial](https://yuxuzi.github.io/pytemplate-hub/learn/tutorial/) | Your first project, a pack from the hub, and a pack of your own, listed |
| [Using pytemplate-uv](https://yuxuzi.github.io/pytemplate-hub/learn/guide/) | Every command and option, request files, coding agents, and the Python API |
| [Template packs](https://yuxuzi.github.io/pytemplate-hub/learn/packs/) | Using a pack from the hub, writing one, and pinning it |
| [Publish a pack](https://yuxuzi.github.io/pytemplate-hub/publish/) | Listing your pack on the hub |
| [Compatibility and versioning](https://yuxuzi.github.io/pytemplate-hub/learn/compatibility/) | What each release keeps stable |
| [Changelog](CHANGELOG.md) | What changed in each release |

## Install

No installation is needed: `uvx pytemplate-uv@latest` runs the latest release. To install the
`pytemplate` command, run `uv tool install pytemplate-uv`. It requires Python 3.11 to 3.15, on
Linux, macOS, or Windows.

## What you get

- **Profiles:** `python` (a typed package with a Typer CLI), `library` (a typed package with no
  CLI), and `fastapi` (a layered REST API service).
- **Components:** `database`, `worker`, `auth-api-key`, `auth-oidc`, `container`, `devcontainer`,
  `release`, and `mcp`. The generator checks combinations and adds what each one requires.
- **For coding agents:** every project carries an `AGENTS.md` with review guidelines for its
  components, which Codex, Copilot, and Claude Code reviewers read, and `uvx pytemplate-uv@latest skill
  install` installs three skills for Claude Code and other agents: `pytemplate` creates a project
  with your confirmation, `pytemplate-find` finds a pack on the hub, and `pytemplate-author` makes a
  pack from a project, a template, or scratch
  ([Make a pack with an agent](https://yuxuzi.github.io/pytemplate-hub/learn/agent/)).

```bash
uvx pytemplate-uv@latest create my-api -p fastapi -c database -c auth-oidc -y
uvx pytemplate-uv@latest plan --name my-api -p fastapi -c database   # preview; writes nothing
```

[Using pytemplate-uv](https://yuxuzi.github.io/pytemplate-hub/learn/guide/) covers every profile,
component, command, and option.

## Find templates on the hub

[pytemplate-hub](https://yuxuzi.github.io/pytemplate-hub/) is the official index of template
packs. Name a listed pack with `-h` (`--hub`): pytemplate-uv reads the tag, commit, and digest the
hub checked, and refuses the pack if anything changed since.

```bash
uvx pytemplate-uv@latest search cli typer          # ranked matches from the hub
uvx pytemplate-uv@latest list-profiles -h yuxuzi/pytemplate-starters@v1.0.0
uvx pytemplate-uv@latest create my-app -h yuxuzi/pytemplate-starters@v1.0.0 -p cli -y
```

For CI and offline use, and for writing your own pack, see
[Template packs](https://yuxuzi.github.io/pytemplate-hub/learn/packs/). To check a pack before you
publish it, run `uvx pytemplate-uv@latest pack check ./my-pack`. It also refuses AI-tool settings that run
commands or grant broad permissions when the project is opened, such as hooks or `Bash(*)`.

## Show what you built

Generated a project with pytemplate-uv? I'd like to see it.

- **Share it** in [Discussions](https://github.com/yuxuzi/pytemplate-uv/discussions) — what you built, which profile/components or pack you used, and anything that surprised you. A link is welcome but not required; a sentence is enough.
- **Star the repo** if it saved you setup time — it's how other Python developers find it.
- **Tell me where it broke.** If a generated project failed a check, or a pack didn't do what its listing promised, open an issue with the exact command you ran. That is the most useful feedback there is.

Using it at work and can't share details? A star and one line about the shape of the project still helps.

## Learn it by building an app

The book *Python Beyond the Script* (second edition, by the author of pytemplate-uv) grows one
analytical script into a tested, configured, and deployable application, starting every stage from
a pytemplate-uv project. Its running example is a template pack you can generate in one command:
[python-beyond-the-script](https://github.com/yuxuzi/python-beyond-the-script). The book is
[on Amazon](https://www.amazon.com/dp/B0HVYJZWWT) in Kindle and paperback editions.

## Contribute

```bash
uv sync
uv run pytest                    # unit tests
PYTEMPLATE_SMOKE=1 uv run pytest # every component combination, generated and checked
uv run ruff check .
uv run mypy
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full guide, and [AGENTS.md](AGENTS.md) for coding
agents. A new kind of project usually belongs in your own template pack rather than in the bundled
catalog: [publish it on the hub](https://yuxuzi.github.io/pytemplate-hub/publish/). The website's
pages are edited in [pytemplate-hub](https://github.com/yuxuzi/pytemplate-hub).

## License

MIT. See [LICENSE](LICENSE).
