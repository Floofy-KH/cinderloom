# Cinderloom

Offline-first tools for keeping a game's code, design notes, UI, and assets coherent across a separately located target repository. See [PLAN.md](PLAN.md) for product scope and stages.

## Setup

Requires Python 3.10+, uv, and Git. From this repository, run the lint, formatting, type, and test checks:

```sh
uv sync --extra dev
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pyright
uv run pytest
```

## Use

Select the target explicitly; Cinderloom never assumes the current directory is the game:

```sh
uv run cinderloom init --project /path/to/game
uv run cinderloom doctor --project /path/to/game
uv run cinderloom mcp --project /path/to/game
```

`init` creates missing config, memory, manifest, and `CINDERLOOM.md` agent guidance without overwriting existing files. For first-time agent onboarding, point the agent to [`SETUP.md`](SETUP.md) in this checkout; it explains how to initialize a separate target and configure and verify the MCP connection, and includes an on-demand Cinderloom agent skill. `init` does not edit existing project instruction files. The guide instructs an agent to identify its harness, configure this project's explicitly selected stdio MCP server in the appropriate config, and reload/verify the connection. Whether it can complete setup autonomously depends on that harness's capabilities and permissions. Configure `permission_mode` as `read-only` or `trusted` in `cinderloom.toml`; `doctor` reports the selected mode and warns if `.cinderloom/` is not ignored. `mcp` starts a stdio MCP server for the selected target; its available tools are filtered by that target's permission mode, which is fixed at launch. Offline commands need no provider key. `doctor --online` contacts OpenRouter to verify the configured key and reports the result without printing the key. The default `doctor` command stays offline.

## Tasks and asset needs

Operational state is stored at `<target>/.cinderloom/state.sqlite3`; it is created on the first write operation, not by `doctor` or read-only listing. The database tracks tasks, needs, claims, approvals, and JSONL-exportable audit events. Task transitions are explicit: `pending → in_progress → needs_review → done`, with `failed` and rework paths. Approval/rejection is available only for `needs_review` tasks; approval marks a task `done`, rejection returns it to `in_progress`. Only one task can be actively claimed per target at a time; claims are released automatically on transition to `failed`.

Examples (all use an explicit target):

```sh
uv run cinderloom task create --project /path/to/game --title "Build HUD"
uv run cinderloom tasks --project /path/to/game
uv run cinderloom task transition --project /path/to/game --id TASK_ID --status in_progress
uv run cinderloom task claim --project /path/to/game --id TASK_ID --actor agent-1
uv run cinderloom needs declare --project /path/to/game --id player.hero.idle --spec-hint "Courier idle pose" --used-by src/player.ts
uv run cinderloom runs --project /path/to/game
```

Task creation, transitions, claims, approvals, and need declaration require `permission_mode = "trusted"`. Read-only mode can inspect tasks and needs. Needs are a curated registry: declare each asset need through the CLI or MCP, and use `needs` to inspect that registry. Cinderloom does not infer asset IDs by scanning target source files.

The target manifest remains a separate JSON file at `assets/manifest.json` (version 1). The helper writes one asset record at a time with a lock, temporary file, atomic replacement, and bounded retries; manifest and SQLite changes are not a shared transaction.

For the separate TypeScript/HTML fixture, run `npm ci && npm run typecheck` in `fixtures/typescript-html-target/`.
