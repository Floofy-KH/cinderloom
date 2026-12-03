# Stage 5 pilot game: preparation and field guide

This guide is for the owner-run pilot described in [PLAN.md](PLAN.md). The game is a separate project outside the Cinderloom repository. Develop the game yourself, using Cinderloom where it helps; the pilot is intended to reveal real workflow friction and product gaps, not to serve as an implementation-agent task or an automated pass criterion.

The pilot can start before every Cinderloom workflow is complete. Keep the game playable with placeholder art and ordinary development tools; Cinderloom should support the work rather than become a prerequisite for making progress.

## 1. Prepare the game project

### Required to begin

- **A separate project directory/repository.** Initialize Git there if appropriate. Keep it distinct from the Cinderloom checkout and do not point Cinderloom at its own source repository.
- **A small, playable 2D game slice.** Pick a concept and engine you want to evaluate. The plan's candidate is a small TypeScript/HTML game, but the pilot project is owner-chosen. Start with a narrow playable loop and expand as you learn; the suggested eventual scale is about 15–20 assets. Do not build the whole game just to satisfy Cinderloom.
- **A way to run and test the game without Cinderloom.** Keep a basic game loop and placeholder art so missing generated assets do not block gameplay or development.
- **Stable asset IDs where you want to track asset needs.** Choose IDs that code and notes can keep using even if files are renamed (for example, `player.courier.idle`, `enemy.drone.idle`, `environment.arena.floor`). Cinderloom records declared needs; it does not discover them by scanning source code.

### Useful, but can be added as you go

- A loader or small convention that maps stable asset IDs to files through `assets/manifest.json`, with visible placeholders when files are absent. This makes missing-asset needs concrete, but is not required to use Cinderloom's task and need tracking.
- A few honest notes about the concept, core loop, visual direction, and naming conventions. Keep them short and revise them during development; the pilot should test whether this memory structure is useful, not require a polished game bible up front.
- Sketches/mockups and screenshots if you want to evaluate visual review. Capture screenshots with your own game or project tooling; Cinderloom does not capture them.

### Initialize Cinderloom

Run commands from the Cinderloom checkout, selecting the game explicitly every time:

```text
cinderloom init --project <GAME_PROJECT_PATH>
cinderloom doctor --project <GAME_PROJECT_PATH>
cinderloom project --project <GAME_PROJECT_PATH>
```

If the `cinderloom` command is not installed, run it through the checkout's environment, for example:

```text
uv run --project <CINDERLOOM_CHECKOUT_PATH> cinderloom init --project <GAME_PROJECT_PATH>
```

`init` creates only missing files, including `cinderloom.toml`, `CINDERLOOM.md`, `assets/manifest.json`, and starter files under `memory/`. Review these in the game repository. It does not edit `.gitignore`; add `.cinderloom/` there yourself so local SQLite state and generated working files are not accidentally committed. Keep the game's source, design notes, and assets in the game repo; Cinderloom's operational database is under `<game>/.cinderloom/`.

The generated config defaults to `permission_mode = "read-only"`. Keep that mode while inspecting, or deliberately change it to `trusted` when you want the local CLI's write operations. Do not broaden permissions just to make an unavailable operation appear. The MCP server's tool list is fixed at launch and currently has a narrower set of operations than the CLI; see **Current limits to account for** below.

No provider key is needed for setup, notes, tasks, or need tracking. Live provider actions use `CINDERLOOM_OPENAI_KEY`; they may incur charges. Do not run a live generation as an exploratory test without separately deciding what spend is acceptable. There is not currently a configured/enforced spend ceiling in the project config. `doctor --online` contacts OpenRouter to verify the configured key, unlike the offline `doctor` command; use it only when you intend that network check.

## 2. Example actions during development

All commands below use the explicit game target. `--actor` is an audit label you choose (for example, `owner` or `agent-1`), not an authenticated identity.

### Check target selection and permissions

```text
cinderloom project --project <GAME_PROJECT_PATH>
cinderloom doctor --project <GAME_PROJECT_PATH>
```

Confirm the reported target is the game repo and the permission mode is what you intended. The offline doctor checks configuration and paths; it does not build or run the game.

### Maintain useful game notes

Edit `memory/concept.md`, `memory/art-direction.md`, and `memory/asset-ids.md` as ordinary project files. Record decisions that affect future work, such as camera angle, palette constraints, silhouette rules, or naming changes. The current asset-generation implementation does not yet automatically select and include these notes as bounded generation context, so use this exercise to judge what Cinderloom ought to read and record.

### Track a real development task

With trusted mode selected:

```text
cinderloom task create --project <GAME_PROJECT_PATH> --title "Build the first playable arena" --actor owner
cinderloom tasks --project <GAME_PROJECT_PATH>
```

After creation, use the returned task ID to move it through the explicit lifecycle and optionally claim it:

```text
cinderloom task transition --project <GAME_PROJECT_PATH> --id <TASK_ID> --status in_progress --actor agent-1
cinderloom task claim --project <GAME_PROJECT_PATH> --id <TASK_ID> --actor agent-1
# Do the game work in your normal development tools.
cinderloom task transition --project <GAME_PROJECT_PATH> --id <TASK_ID> --status needs_review --actor agent-1
cinderloom task approve --project <GAME_PROJECT_PATH> --id <TASK_ID> --actor owner
```

A task must be in `needs_review` before approval; approval marks it done. Only one task can be claimed per target at a time. Rejection returns a reviewed task to `in_progress`:

```text
cinderloom task reject --project <GAME_PROJECT_PATH> --id <TASK_ID> --actor owner
```

Use tasks only if their lifecycle adds value over the issue tracker or checklist you already use; note duplication and friction.

### Record and revisit missing assets

Declare needs as features reveal them, with stable IDs and useful usage locations:

```text
cinderloom needs declare --project <GAME_PROJECT_PATH> --id player.courier.idle --spec-hint "Courier idle pose, readable at small size" --used-by src/player.ts --actor agent-1
cinderloom needs declare --project <GAME_PROJECT_PATH> --id environment.arena.floor --spec-hint "Top-down arena floor tile" --used-by src/arena.ts --actor agent-1
cinderloom needs --project <GAME_PROJECT_PATH>
```

Repeated declarations for an ID merge usage paths and keep the first non-empty spec hint. Compare the list with what the game actually needs; Cinderloom does not scan code or infer missing IDs. Record whether declaring needs during ordinary feature work feels natural and whether the resulting list is a useful backlog.

### Inspect history

```text
cinderloom tasks --project <GAME_PROJECT_PATH>
cinderloom attempts list --project <GAME_PROJECT_PATH>
cinderloom critiques list --project <GAME_PROJECT_PATH>
cinderloom review list --project <GAME_PROJECT_PATH>
cinderloom runs --project <GAME_PROJECT_PATH>
```

`runs` emits JSONL audit events. Use these to see whether recorded history answers practical questions such as what changed, who acted, and what needs attention.

### Explore generation and review only after checking the limits

The CLI has `generate`, `attempts revise`, and review-record commands. However, a useful recipe cannot currently be authored through the public CLI: `recipes insert` creates only a minimal placeholder record. Generation also does not automatically run a multi-revision loop; it reports whether revision is possible, and a revision is a separate command. The current CLI path uses one selected model for both generation and critique, and the generated guide notes are not automatically incorporated into the prompt. Do not treat these as a ready-to-use end-to-end asset-generation workflow; they are concrete gaps to record during the pilot or resolve before relying on generation.

For any live OpenRouter generation, first establish a separate spend limit with the provider/account owner and confirm the exact command and model. Cinderloom currently has no enforced project spend ceiling or approval gate before a live call. Prefer offline workflow testing until generation setup and spend controls are clear.

A review record can be created or decided through the CLI, and approval writes the attempt's result path and approval metadata to `assets/manifest.json`. But the current CLI does not expose the short-lived gallery or screenshot-vs-mockup loop as a runnable command, and the MCP server does not expose generation/review operations. The manifest write is not a single transaction with SQLite. Treat these as implementation gaps, not as pilot setup requirements.

## 3. What to evaluate and report

Try Cinderloom alongside real game work, not in a separate synthetic workflow. Capture a short note as you go:

- Which actions fit naturally into coding-agent work, and which felt like bookkeeping?
- Were asset IDs and need hints expressive enough? What changed when requirements evolved?
- Did task claims, review states, and audit events help you coordinate or duplicate existing tools?
- For visual work, what references, mockups, screenshots, and approvals would you actually need? Where did the current generation/review gaps interrupt the flow?
- Did target selection, permission mode, MCP setup, and file placement remain clear and safe?
- What surprised you, what was missing, and what is the smallest product change that would make the next attempt useful?
- At the checkpoint, give a go/no-go recommendation for the next stage and update the relevant decisions/open questions in `PLAN.md`.

The game checkpoint is owner-run. Implementation agents may read your findings and update the plan when asked, but must not run or depend on the game as an automated test.
