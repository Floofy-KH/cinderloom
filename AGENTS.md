# Agent instructions

## Scope and product intent

Cinderloom is a small, inspectable, offline-first Python tool for coordinating game code, design notes, UI, and assets across a separately located target repository. Keep changes focused and auditable; avoid speculative abstractions, frameworks, or features from future plan stages.

- Read [README.md](README.md) for setup and current usage, and [PLAN.md](PLAN.md) for product scope, decisions, and staged work. Treat the plan as guidance: don't start future stages or change substantive product decisions without discussing them with the user.
- Keep Cinderloom's implementation separate from game targets. Never assume the current working directory is a target; CLI/MCP operations must use an explicitly selected target. Don't modify a target's files or Git state unless the task explicitly authorizes it.
- Keep normal development and tests deterministic and offline. Don't make provider calls, incur model spend, or require credentials for offline features. Never expose secrets in output, logs, or tests.

## Implementation conventions

- Support Python 3.10+. Keep CLI and MCP as thin interfaces over shared project behavior; preserve permission-mode filtering and explicit target selection.
- `init` must remain non-destructive: preserve existing target files and don't silently edit the target's `.gitignore`.
- Keep target paths and permission modes explicit. Don't broaden permissions or perform Git actions on a target as a convenience.
- Fixture game checkpoints are owner-run; don't launch or depend on the game to verify implementation changes. Use its automated checks when relevant.
- Prefer focused tests for behavior changes. When implementation or tests change, run the full local suite from the repository root:

  ```sh
  uv sync --extra dev
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy
  uv run pyright
  uv run pytest
  ```

  If `fixtures/typescript-html-target/` changes, also run `npm ci && npm run typecheck` from that directory.

## Git and communication

- Do not commit, push, reset, or rewrite history unless the user explicitly asks. Preserve unrelated working-tree changes; never discard or overwrite user work.
- Ask before proceeding when product direction, target scope, permissions, or destructive effects are unclear. Report what changed, checks run, and any unresolved issues.
