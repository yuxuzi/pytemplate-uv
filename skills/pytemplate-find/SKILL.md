---
name: pytemplate-find
description: Search pytemplate-hub for a template pack to scaffold a project from. Use when the user asks for a template pack or registry, or when no bundled pytemplate-uv profile fits the project they want. Search the hub at https://yuxuzi.github.io/pytemplate-hub/, show candidate packs, wait for the user to choose one, then hand its identifier back to the pytemplate skill.
---

# Find a template pack on pytemplate-hub

Use this skill when the user asks for a template or pack, or when no bundled profile fits. Do not run this skill when the user asks for one of the bundled `python`, `library`, or `fastapi` profiles — the `pytemplate` skill handles those directly.

pytemplate-hub (https://yuxuzi.github.io/pytemplate-hub/) lists template packs with their trust and review status, so do not assume a pack is suitable just because it is listed. Run `search` only from the hub: it searches the hub's index of template packs. Never search by asking the user to browse the web, and never install or render a pack from a URL the user did not choose.

## Searching the registry

Run one of these to query the hub index:

```bash
uvx pytemplate-uv@latest search fastapi auth --limit 20
uvx pytemplate-uv@latest search --category cli --limit 20
uvx pytemplate-uv@latest search --template-pack <owner>/<name> --limit 20
```

Use `--limit 20` unless the user asks for more. Run `search` with the `--json` flag to get the full response:

```bash
uvx pytemplate-uv@latest search fastapi auth --limit 20 --json
```

For each pack in the result:

- `name` — `<owner>/<name>`; `latest_version` — its latest version tag, e.g. `1.2.0`.
- `profiles` — the profiles the pack provides, e.g. `python`, `fastapi`.
- `trust` — how much the hub trusts it: `official`, `verified`, `community`, `experimental`.
- `repository` — the pack's own repository.
- `last_verified` — the ISO date the pack was last verified.
- `check` — the result of the pack's latest trust check, if any.
- `description` — the pack's description, with its keywords.

To see every pack in the registry, run the search without a query or a filter:

```bash
uvx pytemplate-uv@latest search --limit 20
```

Filter by trust level with `--trust-level` (default: `any`):

```bash
uvx pytemplate-uv@latest search --trust-level verified
```

If you need to narrow results further, use `--keyword`, or a combination of the flags above. `--name` accepts a full `<owner>/<name>` or a partial name.

| Trust | Description |
|-------|-------------|
| official | Maintained by the pytemplate team |
| verified | Reviewed by the pytemplate team |
| community | Submitted by the community |
| experimental | Use at your own risk |

## Choosing a pack

After the search, show the user a table with the top candidates (name, latest version, profiles, trust level, last verified, description) and wait for them to choose one. If the user asks for a specific pack name, it must appear in the search results before you proceed.

If the pack's trust check is missing or stale, or if `check` is not `passed` (for example `failed` or `missing`), explain that to the user before you proceed, and let them choose a different pack. If the user insists on proceeding, record that choice and its reason, then continue with the next steps.

## Using the chosen pack

Do not hand off the chosen pack to `pytemplate` as a plain URL or path. Instead, pass its identifier `-h <owner>/<name>@<tag>`:

```bash
uvx pytemplate-uv@latest search -h <owner>/<name>@<tag>
```

The `pytemplate` skill uses that identifier with `-h` and creates the project from it, so you can hand it off without creating the project yourself.

For fully pinned CI and offline machines, `pytemplate` uses the fully pinned form instead:

```bash
uvx pytemplate-uv@latest create <project_name> --template <owner>/<name> --template-ref <tag> --template-commit <commit> --template-digest <digest> -p <profile> -y
```

## Handing off to the pytemplate skill

When the user has chosen a pack, hand the following to the `pytemplate` skill:

- The pack's full identifier: `-h <owner>/<name>@<tag>`.
- The profile the user wants (if known).
- The pack's trust level and `last_verified` date.
- A note if the user accepted a pack whose trust check is missing, stale, or not `passed`.

Then invoke the `pytemplate` skill to create the project, using the `-h` identifier. Do not run `create` yourself.
