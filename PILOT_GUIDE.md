# Stage 5 pilot game: agent-first field guide

This guide is for the owner-run pilot described in [PLAN.md](PLAN.md). The game lives in a separate project outside the Cinderloom repository. The goal is to develop it with your coding agent and use Cinderloom through that agent's MCP connection where it helps, then report real workflow friction and product gaps. The pilot is not an implementation-agent task or an automated pass criterion.

Keep the game playable with placeholder art and ordinary development tools. Cinderloom should support development, not become a prerequisite for making progress.

## 1. Prepare the game project

### Required to begin

- **A separate project directory/repository.** Initialize Git there if appropriate. Keep it distinct from the Cinderloom checkout; never select the Cinderloom source tree as the game target.
- **A small, playable 2D game slice.** Choose a concept and engine. Start with a narrow playable loop and expand as you learn. The plan's candidate is a small TypeScript/HTML game, with roughly 15–20 assets eventually, but the pilot project is owner-chosen.
- **A way to run and test the game without Cinderloom.** Keep placeholder art so missing assets do not block gameplay.
- **Stable asset IDs for assets you want to track.** Keep IDs stable if files are renamed (for example, `player.courier.idle`, `enemy.drone.idle`, `environment.arena.floor`). Cinderloom tracks needs that are declared; it does not scan source code to find them.

### Useful, but can be added as you go

- A loader or convention mapping stable asset IDs to files through `assets/manifest.json`, with visible placeholders when files are absent. This makes missing-asset needs tangible, but is not required for Cinderloom task and need tracking.
- Short notes about the concept, core loop, visual direction, and ID conventions. Treat them as ordinary project files that you and your agent maintain, not as a polished game bible required up front.
- Sketches/mockups and screenshots if you want to evaluate visual review. Capture screenshots with your game or project tooling; Cinderloom does not capture them.

## 2. Bootstrap Cinderloom, then use it through MCP

The MCP server needs a selected target with a `cinderloom.toml`, so bootstrap the game once from the Cinderloom checkout. For agent-assisted onboarding, point the agent to [`SETUP.md`](SETUP.md) in the Cinderloom checkout and provide the absolute game-project path. That file gives first-time setup steps, current MCP guidance, and a small on-demand skill to keep routine game-development context lean. The bootstrap commands below use the CLI because the MCP connection does not exist yet:

```text
cinderloom init --project <GAME_PROJECT_PATH>
cinderloom doctor --project <GAME_PROJECT_PATH>
```

If the command is not installed, run it through the checkout environment:

```text
uv run --project <CINDERLOOM_CHECKOUT_PATH> cinderloom init --project <GAME_PROJECT_PATH>
```

`init` creates only missing files, including `cinderloom.toml`, `CINDERLOOM.md`, `assets/manifest.json`, and starter files under `memory/`; it preserves existing files and does not edit `.gitignore` or project instruction files. Review these files and add `.cinderloom/` to the **game project's** `.gitignore` yourself. Operational SQLite state lives under `<GAME_PROJECT_PATH>/.cinderloom/`.

The generated config defaults to `permission_mode = "read-only"`. This is a good starting point. To let the MCP agent declare needs and manage tasks, deliberately change the target's config to `permission_mode = "trusted"`, then restart/reload that MCP connection. `trusted` exposes only the implemented task and need writes; it does **not** expose asset generation or review through MCP. Do not change modes just to try to expose functionality that is not available.

Configure the agent's MCP client with the selected game target. The exact config file/format and reload procedure depend on the agent harness. The generated `<GAME_PROJECT_PATH>/CINDERLOOM.md` has setup guidance; ask your agent to identify its harness and follow that harness's MCP instructions, preserving existing settings. The stdio server command should be equivalent to:

```text
cinderloom mcp --project <GAME_PROJECT_PATH>
```

Or, from a source checkout:

```text
uv run --project <CINDERLOOM_CHECKOUT_PATH> cinderloom mcp --project <GAME_PROJECT_PATH>
```

After setup/reload, ask the agent to call `project_info` and `doctor` and confirm the reported target and permission mode. Target and mode are fixed when the server starts. The agent must not assume its working directory selects the right project.

No provider key is needed for setup, notes, task tracking, or need tracking. Live provider calls use `CINDERLOOM_OPENAI_KEY` and may incur charges, but generation is currently a CLI feature, not an MCP tool. There is no configured/enforced spend ceiling in the project config. Do not run live generation without separately deciding and enforcing an acceptable spend limit. The CLI's `doctor --online` contacts OpenRouter to verify the key; ordinary `doctor` and MCP `doctor` are offline.

## 3. Work with Cinderloom through your agent

Use ordinary conversation with your coding agent; it can call the connected MCP tools while doing game work. Point the agent to `SETUP.md` in the Cinderloom checkout during first-time setup; `CINDERLOOM.md` in the game target is generated project-specific guidance. MCP tool names below are capabilities to ask the agent to use, not shell commands for you to type. Your agent can still edit game source and memory files using its normal project access; Cinderloom MCP itself does not provide general file editing.

### Verify the connection

Ask your agent: “Check the Cinderloom connection for this game. Confirm the selected target and permission mode before making changes.”

The agent should use:

- `project_info` — report the explicitly selected target and permission mode.
- `doctor` — run offline checks for the selected target.

If the target is wrong, stop and fix the MCP launch configuration rather than continuing against another project.

### Keep game notes with the code

Ask your agent to update `memory/concept.md`, `memory/art-direction.md`, or `memory/asset-ids.md` when a useful design decision emerges. For example: “Record the top-down camera, limited dusk palette, and silhouette constraints in the art-direction note, preserving anything already there.”

These notes are ordinary files, not MCP tools. The current asset-generation implementation does not automatically select these notes as bounded prompt context, so use the pilot to judge what Cinderloom should read and record.

### Declare missing assets as features arise

When work reveals a needed asset, ask the agent to declare it with a stable ID, a concise spec hint, and where it is used. For example: “Declare `player.courier.idle`: courier idle pose, readable at small size, used by `src/player.ts`.”

The trusted-mode MCP tool is `need_declare`, with fields `asset_id`, `spec_hint`, `used_by` (a list of paths), and optional `actor`. For example, the call's data would be:

```json
{"asset_id":"player.courier.idle","spec_hint":"Courier idle pose, readable at small size","used_by":["src/player.ts"],"actor":"agent-1"}
```

Ask the agent to use `needs` to review the declared backlog. Repeated declarations for an ID merge usage paths and preserve the first non-empty spec hint. Cinderloom does not infer needs from the game source. Notice whether declaring needs fits naturally into feature work and whether the list is a useful backlog.

### Track a real development task

If task tracking seems useful, ask your agent: “Track ‘Build the first playable arena’ as a Cinderloom task, claim it while you work, and ask me to review it when the game change is ready.”

Trusted-mode task tools are `task_create`, `task_transition`, `task_claim`, `task_release`, `task_approve`, and `task_reject`; `tasks` lists or inspects tasks in either mode. A typical lifecycle is `pending` → `in_progress` → `needs_review` → `done`. Approval requires `needs_review`; rejection returns the task to `in_progress`. Only one task may be claimed per target at a time. `actor` values are audit labels, not authenticated identities.

Use these tools only if their lifecycle helps more than your existing issue tracker or checklist. Note any duplicated bookkeeping or confusing hand-offs.

### Review what Cinderloom has recorded

Ask the agent to call `tasks` or `needs` to inspect current records. Record any information you wish were easier to find. The current MCP server does **not** provide run export/history, attempts, critiques, recipes, asset generation, review sessions, gallery approval, or screenshot-vs-mockup critique. Those capabilities should not be assumed available via the agent connection.

## 4. Current limits to keep in mind

MCP tool availability is intentionally permission-filtered and fixed at server launch:

- In `read-only`, available tools are `project_info`, `doctor`, `tasks`, and `needs`.
- In `trusted`, those plus `init_target`, task create/transition/claim/release/approve/reject, and `need_declare` are available.
- `init_target` initializes the already-selected target; initial bootstrap still requires CLI `init` because MCP startup needs the target config first.
- Asset generation, recipe authoring, revision, critiques, review/gallery, and run export are **not currently exposed through MCP**. The CLI also has gaps: recipe insertion only creates a placeholder, generation does not automatically run revisions, and memory notes are not automatically included in prompts. Do not treat this as a ready end-to-end agent-driven asset pipeline.
- A review-record approval can write manifest metadata, but the gallery and screenshot-vs-mockup loop are not currently exposed as runnable CLI commands. SQLite and manifest updates are not one transaction.
- There is no configured/enforced spend ceiling or approval gate before live provider calls.

Use these limits as pilot observations and potential product requirements, not as prerequisites for the playable game. Keep live provider work off until setup, exact model, and a separate spend limit are clear.

## 5. What to evaluate and report

Try Cinderloom through the agent alongside real game development, not as a separate synthetic workflow. Capture a short note as you go:

- Which agent requests triggered useful MCP actions? Which actions felt like bookkeeping?
- Did the agent select the correct target and explain its permission mode before writes?
- Were asset IDs and spec hints expressive enough? Did need declaration fit naturally into feature work?
- Did task claims, review states, and task approvals help coordination, or duplicate other tools?
- What agent↔human hand-offs would be needed for asset generation, visual critique, approval, and stale propagation?
- What context should Cinderloom provide to the agent, and what project notes should generation consume?
- What surprised you, what was missing, and what is the smallest product change that would make the next attempt more useful?
- At the checkpoint, give a go/no-go recommendation for the next stage and update relevant decisions/open questions in `PLAN.md`.

The game checkpoint is owner-run. Implementation agents may read your findings and update the plan when asked, but must not run or depend on the game as an automated test.
