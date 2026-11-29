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

`init` creates missing config, memory, and manifest files without overwriting existing files. Configure `permission_mode` as `read-only` or `trusted` in `cinderloom.toml`; `doctor` reports the selected mode and warns if `.cinderloom/` is not ignored. `mcp` starts a stdio MCP server for the selected target; its available tools are filtered by that target's permission mode, which is fixed at launch. Offline commands need no provider key. `doctor --online` only reports whether `OPENROUTER_API_KEY` is set; it does not contact the provider or print the key.

For the separate TypeScript/HTML fixture, run `npm ci && npm run typecheck` in `fixtures/typescript-html-target/`.
