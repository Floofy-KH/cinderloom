# Cinderloom — starting plan

## Goal and scope

Cinderloom is a small, inspectable, Python-based **standalone** tool that keeps a game repository *coherent across modalities*: code, design docs, art, UI and (later) audio. It is a coding agent's toolbox and a human's CLI/review surface, not a replacement for either. It manages separately located target game repositories. Targets may use any language or engine; the Python implementation does not constrain them.

Coding agents already read and write code, commit and use worktrees well. What nothing covers is **consistent AI asset generation and keeping assets, specs and code in agreement over time**. That is Cinderloom's job. This is a starting plan, not a frozen schema or plugin specification.

Initial scope: 2D game, text/code coordination plus image assets and UI. Audio is a later extension of the same model; 3D is out of scope for now.

## Core concepts

- **Game bible:** design docs, style guide and agent memory that live in the target repo (`memory/`, docs) and are read by every generation step.
- **Asset need:** a tracked statement that the game requires an asset (ID, spec hint, where it is used, status). Needs make "what art is still missing?" answerable.
- **Asset spec:** the *structured source of truth* for one asset: subject, required attributes, palette, perspective, size/format, named reference images with their role (identity, style, pose), and accumulated constraints. Prompts are always **rebuilt from the whole spec**; they are never patched conversationally. Feedback becomes a new spec line item, so earlier constraints cannot silently drop out.
- **Style anchor / reference set:** human-approved images per category (characters, environments, UI). The main consistency lever. Only a person approves a new anchor.
- **Recipe:** a versioned, project-overridable structured prompt template per asset type that combines spec, anchors and provider constraints.
- **Attempt:** one generation with its spec snapshot, attached refs, recipe version, resolved model, prompt hash, critique result and cost. Attempts are inspectable and a spec can be reverted to an earlier attempt's.
- **Checklist critique:** a vision model scores *each* spec item and each reference-adherence aspect separately ("palette ✓, perspective ✗, hat colour ✓") and flags regressions against the previous attempt. A bare "looks good" is not accepted output.
- **Manifest:** the target's JSON file recording reference/generated asset origin, lineage (parents, refs, recipe, spec), approval status, tags, usage and staleness.
- **Staleness:** changing an approved anchor or recipe flags dependent assets as potentially stale. Cinderloom never silently regenerates them.

## Who does what

- **The coding agent is the director.** It plans, edits code, runs git/worktrees and talks to the user. It calls Cinderloom over MCP (or the CLI) for checks, needs, asset generation, critique and change records.
- **Cinderloom runs no general agent loops and no role/handoff chains.** Its only model calls are narrow, bounded pipelines: **generate → critique → revise within a cap** for assets, and screenshot-vs-mockup critique for UI. Generic roles may be revisited only if a real need appears.
- **The human** approves anchors, assets, milestones and spend, mainly through auxiliary UIs where text fails (see below).
- Cinderloom works with no provider key for needs, manifest, checks, tasks, approvals and run logs. Only generation and critique need credentials.

## User workflows

1. **Onboard a repo.** `init` writes project config (checks, permission mode, models, limits) and `memory/` starter files and warns if the state directory is not gitignored. `doctor` verifies offline. The user adds the repo's MCP entry to their coding agent with the project and mode fixed at launch, which scopes the tool list.
2. **Need-driven assets.** While adding a feature the agent calls `need_declare(id, spec_hint, used_by)` for each asset it needs. The game's asset loader draws a labelled placeholder while the file is missing. The curated `needs` registry lists declared needs; Cinderloom does not infer them by scanning arbitrary source strings. The agent or user is then asked "may I generate these?" before any spend. Generation produces candidates, critique, then a review gallery. After approval the asset lands in the target, the manifest is updated and the placeholder is replaced.
3. **Style setup.** The user drops sketches and references into `assets/refs/` and writes rough art direction. Cinderloom generates anchor candidates; the user picks them. Recipes and style notes are written to the repo. Later changes flag dependents as stale.
4. **Refinement without loss.** The user asks for changes ("add a hat", "shift palette", "different pose"). Each becomes a spec item, the prompt is rebuilt from the full spec with explicit reference selection, and checklist critique reports regressions. Prefer provider edit/variation endpoints for small changes when they exist (verify in media research).
5. **UI loop.** From a sketch or description the agent builds a screen and supplies a screenshot from its own or project-specific tooling. Vision critique compares it with the mockup, and the agent iterates within a cap before stopping at a human checkpoint. UI art comes from the same anchors.
6. **Review.** `review` builds a local gallery (static HTML, plus a tiny local server that exists only while the review is open) showing candidates beside anchors, specs, critique and cost, with approve/reject written back to the manifest. It is not a daemon.
7. **Resume and audit.** `status` shows in-progress work, claims, stale assets and spend. Run records export to JSONL for comparing models and costs.

## Working shape

- **Standalone package:** `cinderloom/` contains CLI, MCP server, project config, state, service layer, pipeline runner, provider adapter and tools. Git-initialize this repository in stage 1; `PLAN.md` is the implementation guide. No initial commit is required.
- **Target project:** A target repo contains its own config, `memory/`, `assets/refs/`, `assets/generated/`, `assets/manifest.json`, plus whatever code, docs and sketches it likes. Cinderloom stores local operational state outside the installable package (e.g. `.cinderloom/` per target); define an explicit location if a target is read-only. Warn if the state directory is not ignored; never silently change a target's `.gitignore`.
- **Project config:** Names target roots, trusted check commands, routing of models, permissions and limits. Recipes and critique templates are project-overridable. Keep build checks data-driven; do not hardcode `pytest`, `tsc` or an engine. No speculative engine plugin framework.
- **Model selection:** OpenRouter model IDs are config values, never hardcoded recommendations. Resolve explicit run override → project assignment per pipeline step (generate, critique) → project default. Validate known capability requirements (image output, vision input, reference count); fail clearly when support is unknown. Fallback only on eligible transport/provider failure with explicit opt-in and the same budget; record every attempt. Set hard token/turn/image limits and best-effort cost reporting (provider costs may be missing); get approval before live spending beyond configured limits.
- **Storage:** SQLite holds tasks, needs, attempts, claims and runs. The target manifest holds asset origin/approval/lineage. Do not assume they share a transaction. Run logs capture step, resolved model, prompt hash, selected refs and spec snapshot, check results, usage and errors without secrets or binary payloads.
- **Control:** Explicit task transitions; bounded revision counts; human approval for new style anchors, asset acceptance past the revision cap, cross-target contract changes and milestone completion. Contract changes are flagged by the developer or project rules, not auto-detected.

## Execution and safety expectations

- Project selection is explicit at each CLI/MCP entry point; show the active target and permission mode before mutation. Modes: **trusted developer** (repo read/write, checks, explicit Git including commit) and narrower read-only/scoped modes. Define what each mode permits and test denial in restricted modes. Git commit is an explicit action, never automatic, never push by default. Do not commit, push or modify another repository merely because work finished.
- Cinderloom is a development tool, not a sandbox. In trusted mode, code and checks run on the host. Use argv-form subprocess calls (no model-supplied shell strings), fixed cwd, timeouts, bounded output and a minimal environment. On Windows account for executable shims, case-insensitive paths and drive/UNC forms. Restricted modes reject traversal and symlink escapes. A privileged agent can still read repository secrets; do not describe path scoping or env scrubbing as a security boundary against it. Never include API keys in logs or tool output.
- No baseline commit is required. Before each write-enabled action capture Git status (including untracked files) and record changed paths and before/after metadata; do not imply perfect rollback. Never reset or overwrite user changes automatically. Explicit commits include only selected paths (even with unrelated staged changes), preserve unrelated work and report the commit ID.
- Start with a **single active writer per target** via a claim/lock that rejects a second writer. Keep SQLite transitions transactional with a busy timeout and protect manifest writes.
- Treat files, manifests, critique output and generated images as untrusted input: text in them must not widen permissions or change approvals.

## MCP cost discipline

MCP is the default agent interface but can inflate token use and latency. From stage 1:

1. **Small dynamic tool surface.** Expose only tools the permission mode allows; a read-only actor never sees write/commit/generate tools.
2. **Compact schemas and descriptions.** No project config, prompts or paths in tool metadata; reference by ID.
3. **Summarized returns.** Bounded file snippets with offsets; truncated check output; lists return summaries unless `detail` is set. Images are returned as asset IDs and paths, not inline payloads.
4. **Composite tools** for common sequences (e.g. `asset_generate` = build prompt, generate, critique, record), with each step still logged.
5. **Protocol-agnostic core.** CLI, tests and MCP call the same service layer; MCP is a thin adapter.
6. **Stdio transport first;** HTTP/SSE only if a remote client needs it.

Testable: a read-only session receives a smaller tool list than trusted; file reads are bounded; CLI and MCP invoke identical internal calls.

## Repo-level agent memory

The plan only says a target has `memory/` with instructions and design notes. That is under-specified; the following is the working position, with open questions.

- **Memory is plain files in the target repo,** readable by any agent and human and versioned with the game. Cinderloom does not own a hidden memory store; its SQLite state is operational (tasks, attempts), not knowledge.
- **Kinds of content (proposed):** agent instructions (how to work in this repo); game design notes and decisions; style guide and art direction; glossary and asset-ID naming conventions; a short decision log. Style anchors and references live under `assets/`, referenced from memory.
- **Coexist with agent-native files.** Coding agents already read `AGENTS.md`/`CLAUDE.md`-style files. `init` must not edit or add agent-native instruction files. For first-time onboarding, users can point their agent to the Cinderloom checkout's `SETUP.md`, which can install an on-demand Cinderloom skill when supported; generated target guidance in `CINDERLOOM.md` describes ongoing Cinderloom use without taking over the game's own instructions.
- **How Cinderloom uses it:** recipes and critique read the style guide and relevant design notes, selected by ID or tag and bounded in size, rather than loading everything. Which memory files fed an attempt is recorded in its attempt record (by path and content hash), so a later change to the style guide can mark dependent assets stale.
- **Who writes it:** the agent and human, by ordinary file edits. Cinderloom may offer helpers (e.g. append a decision-log entry, record an approved anchor's rationale) but treats memory as untrusted input: text in it cannot widen permissions or alter approvals.
- **Selection, not semantic retrieval:** required context (style guide, relevant anchors) is always included explicitly and never chosen by similarity. Other notes are selected deterministically by tag/applicability front matter, with the selection recorded per attempt. Optional aids: a generated `memory/INDEX.md` (titles and one-line summaries) and SQLite FTS5 keyword search. **A vector database is deferred.** If memory later outgrows this, add embeddings as a rebuildable cache, never a source of truth. Image-similarity search (e.g. CLIP-style embeddings to find assets that look like a candidate, for drift or duplicate detection) is a candidate for later consistency work and is a separate feature from memory search.
- **Open questions:** directory layout and file naming; front matter for tags/applicability; size/token budget per generation step; whether to distinguish human-authored from agent-authored notes; how to handle conflicting or outdated notes; whether Cinderloom should lint memory (broken references, stale anchors); and whether any structured memory (e.g. an index) is worth the added complexity over plain files.

## Technology choices

Status of what the plan relies on. Not everything needs to be decided now; open items are listed so they are decided deliberately, not by accident.

### Decided

| Area | Choice |
|---|---|
| Implementation language | Python 3.10+ |
| Agent interface | MCP over stdio first; HTTP/SSE only if a remote client needs it |
| Human interface | CLI plus a local review gallery (static HTML and a short-lived local server) |
| Model gateway | OpenRouter; model IDs are config values |
| State store | SQLite with versioned schema |
| Asset records | JSON manifest in the target repo |
| Local state | `.cinderloom/` per target (gitignored); config file format not chosen |
| Version control | Git; explicit path-scoped commits; status captured before/after |
| Subprocesses | argv-form with timeouts and bounded output |
| Platform | Windows must work |
| Fixture targets | TypeScript/HTML first; Python/pygame second; Godot later |
| Asset detection | Curated `need_declare` registry |
| Memory | Plain files in the target repo (see above) |

### Open: Python tooling

CLI framework (argparse, Typer, Click); MCP implementation (official `mcp` SDK/FastMCP vs hand-rolled, which affects per-mode dynamic tool lists); data validation (pydantic, dataclasses, attrs); config format (TOML is the natural default); HTTP client (httpx, requests, OpenAI-compatible SDK); SQLite access and migrations (raw `sqlite3` vs SQLAlchemy; hand-written versioned scripts vs Alembic); testing (pytest assumed; recorded-fixture approach). Linting and formatting use Ruff; strict type checking uses mypy, with Pyright added to catch warnings aligned with Pylance.

### Open: asset and image pipeline

Image library (Pillow) for size/format/alpha/palette validation; whether deterministic image checks run alongside vision critique (cheaper and more reliable for exact palette, dimensions, transparency); which OpenRouter models support image generation, reference images and edit endpoints (stage 3c research; may change the refinement design); vision critique model; structured output method (JSON schema vs tool calling) and its reliability; binary storage in Git vs LFS and repo growth; content-hash scheme and lineage ID format.

### Open: review UI

Gallery implementation (hand-written HTML/JS, Jinja2, or a framework); local server (`http.server`, Starlette, FastAPI, Flask), bound to localhost and short-lived.

### Open: target-side tooling

TS fixture stack (plain canvas vs Phaser; Vite or similar; test runner); the game-side asset loader and placeholder convention; the pygame headless harness and how to reach specific screens.

### Open: operations and security

Secrets handling (`.env`, environment variables, OS keyring); manifest file-locking mechanism (OS lock library vs atomic rename); logging and redaction approach; cost accounting source (local price table vs provider-reported usage); CI setup.

### Deferred by design

Audio providers and formats; 3D; Godot import handling; remote MCP transport; richer diff/snapshot support beyond Git status and path lists.

### Decisions likely to matter most

1. MCP SDK vs hand-rolled, for dynamic per-mode tool lists.
2. Pydantic (or equivalent) for the spec and critique schemas, since the structured spec is the core of the product.
3. Deterministic image checks alongside vision critique.
4. Which OpenRouter models support reference-image generation; only research or a live key can answer this.

## Prototype game (manual checkpoints)

The project owner develops a small 2D game **by hand, alongside Cinderloom**, to verify that the workflows we are building actually work. This is not an automated or implementation-agent task: the plan's stages must not build or depend on the game. Each stage ends with a **manual checkpoint** where the owner tries the new capability on the prototype and reports back.

- **Separate from the fixture:** the fixture stays tiny, deterministic and committed for automated tests. The prototype lives in its own repo and changes shape freely.
- **Candidate:** a small TypeScript/HTML 2D game (e.g. top-down arena or card/turn-based), roughly 15–20 assets: a player with 3 states, 2 enemies, a tileset or backdrop, a title screen, a HUD and a few icons. Concept is the owner's choice. No audio at first.
- **Checkpoint outcome:** a short written note (friction, missing features, surprises, go/no-go for the next stage). True product decisions it reveals update this plan before the next stage starts. Implementation agents may read the notes but do not run the checkpoints.
- **Checkpoints are not pass criteria:** automated stage tests stay on fixtures and fake providers, and the offline-first and safety rules are unchanged. A stage is built to pass its tests; the checkpoint judges whether it is useful.
- **Pilot preparation and field guide:** see [PILOT_GUIDE.md](PILOT_GUIDE.md) for upfront requirements, target initialization, agent/MCP setup, example Cinderloom actions, current implementation limitations, and suggested evaluation questions. For first-time agent onboarding, see [SETUP.md](SETUP.md). These guides are practical companions to this plan, not new pass criteria.

## Testable stages

### 1. Repo, install, offline config and fixture target

*Manual checkpoint:* create the prototype repo, run `init` and `doctor` against it, add the MCP entry to the coding agent, and write the first `memory/` notes (concept, art direction, asset-ID naming). Establishes the conventions the later stages assume, with no generation yet.

- `git init` this repo if absent; `.gitignore` for `.env`, `.cinderloom/`, `*.sqlite*`, virtualenvs, caches, outputs. Do not create an initial commit without a request.
- Installable package, CLI and minimal stdio MCP server. Add a **TypeScript/HTML fixture target** (separate from this source tree) with starter `memory/`, config, empty manifest and a tiny asset loader that draws placeholders. `init` and `doctor` work offline; `doctor --online` is optional and never prints the key. Missing credentials never block offline work.
- **Pass:** clean install; offline CLI and MCP smoke tests identify the same target and permissions; config tests cover model precedence, invalid paths and missing keys. Document adding another language/engine target and running tests on Windows. The repository uses `uv` with a committed lockfile; `uv sync --extra dev` and `uv run` manage the environment without manual activation. Windows is supported without requiring PowerShell-specific setup.

**Stage 1 implementation decisions:** Python 3.10+ with setuptools packaging and a `pyproject.toml`; argparse CLI; official MCP Python SDK/FastMCP over stdio; TOML project config; `tomli` for TOML compatibility on Python 3.10; target-relative config and a fixed launch-time target for MCP; initial permission names `read-only` and `trusted`. The TS fixture is a small browser canvas with stable IDs and labeled placeholders. The initial manifest shape is `{\"version\": 1, \"assets\": {}}`; this is a starter convention, not yet a versioned schema contract. `doctor --online` is deliberately credential-presence-only and makes no provider request. No provider keys are needed for stage 1. Development uses `uv` with a committed lockfile, Ruff, strict mypy and Pyright checks.

**Stage 1 status:** Implementation is complete. The package provides the CLI (`init`, `doctor`, `project`, `mcp`), explicit target selection, initial permission-mode-filtered stdio MCP tools, and the TypeScript/HTML fixture with labeled placeholders. `init` preserves existing files; offline checks require no credentials. The README documents setup and target usage, and the repository has concise implementation-agent guidance in `AGENTS.md`. Stage 1 validation passed Ruff lint/format, mypy, Pyright, pytest, and fixture typechecking. The prototype-game manual checkpoint remains owner-run and pending; implementation agents must not run it. Stage 1 completion does not imply that future-stage workflows (needs, generation, review) are implemented.

### 2. State, needs, tasks and approvals

*Manual checkpoint:* build the game skeleton with placeholder art using your coding agent, declaring needs as you go (player, enemies, tileset, title screen, HUD icons). Judge whether need declaration feels natural and whether the curated needs list is a usable backlog. Use tasks and approvals for real milestones.

- SQLite (schema versioned, with upgrade path) for tasks, needs, runs, claims and approvals with actor/timestamp. Explicit task transitions (`pending`, `in_progress`, `needs_review`, `done`, `failed`).
- Needs: `need_declare` maintains the curated registry; `needs` lists declared entries. Manifest helper with locked writes and idempotent retries.
- Expose create/inspect/approve/reject, needs and run export through CLI and matching MCP operations.
- **Pass (offline):** restart persistence, invalid transitions, conflicting claim, release after failure, explicit approval, JSONL export, need declaration/deduplication against the fixture, manifest write recovery.

**Stage 2 implementation decisions:** Operational state is stored in `<target>/.cinderloom/state.sqlite3`; the version-1 schema stores tasks, needs, runs/audit events, claims, and task-scoped approvals. Approval applies only to a task in `needs_review`; approval moves it to `done`, rejection returns it to `in_progress`. Failed transitions release claims. Needs are curated through declaration and deduplicate by stable asset ID, retain the first non-empty spec hint, and merge usage paths. Manifest writes are separated from SQLite and use a lock plus atomic replacement and retries.

**Stage 2 status:** Implementation and offline tests are complete. CLI and permission-filtered MCP support task/need inspection, task creation/transitions/claim/release/approval, need declaration and listing, plus JSONL audit export. The manifest helper is covered for idempotence and retry after a replacement failure. Validation passed Ruff lint/format, mypy, Pyright, pytest (13 tests), and TypeScript fixture typechecking. The prototype-game manual checkpoint remains owner-run and pending; implementation agents must not run it.

### 3a. Asset pipeline with fake provider

*Manual checkpoint:* write the real specs and recipes for its character, enemy and tileset assets and run them against the fake provider, so the spec format is shaped by real assets before money is spent. Use its own sketches and references as fixtures-in-spirit. The spec and checklist design is revised here if it proves awkward.

- Spec model, recipe builder (rebuild prompt from full spec), reference selection with limit warnings, attempt records, checklist critique schema with regression detection, bounded revision loop (initial cap 2), staleness flagging. All against a fake image/vision provider and fixture images.
- **Pass (offline):** needs → generate → critique → approve/reject; three successive refinement requests where final output must still satisfy every earlier spec item (fake critique detects a deliberately dropped item); reference-limit warning; revision-cap handoff to human; anchor change marks dependents stale; unknown provider capability fails clearly.

### 3b. Live provider adapter

*Manual checkpoint:* the first real generation spend: the style-anchor candidates and the player character, with the stated spend ceiling. This is also where the capability research is checked against the prototype's actual needs (reference images, poses, transparency, sprite size). Record which models and recipes worked.

- OpenRouter text/structured/image/vision support with recorded-fixture parsing tests and model/usage/error logging; retries and fallbacks per policy, every attempt logged. Short capability table of candidate endpoints/models (image generation incl. reference/edit support, vision critique), costs and limitations. Audio marked deferred unless viable.
- **Pass:** parsing/error/retry tests offline. One explicitly requested live test reproducible with an explicit spend ceiling; no silently paid fallback. Lack of a key yields documented offline results, not a blocked build, and not a claimed live capability.

### 4. Review UI and UI-vs-mockup loop

*Manual checkpoint:* approve its real anchors and assets through the gallery and build the title screen and HUD from sketches via the UI loop, with the coding agent supplying a screenshot of the game. Judge whether the review flow is fast enough for ~20 assets.

- Static gallery plus short-lived local approval server; compare view (candidate vs anchors/spec/critique, mockup vs screenshot). UI loop: accept a screenshot supplied by the coding agent → critique against mockup → bounded iteration → human checkpoint. Screenshot capture remains project/agent tooling, not a Cinderloom feature.
- **Pass:** offline tests cover gallery generation, approval write-back to manifest, rejected-asset flow, screenshot input to the UI loop and iteration cap. Optional live pilot of the title-screen scenario.

### 5. Pilot game and second target

- Owner-led, manual: bring the prototype game (see above) to a playable state with all its assets as an end-to-end exercise of need-driven flow, refinement without loss, cross-asset consistency, UI loop and stale propagation. Write up findings and revise this plan. Nothing here is automated or built by implementation agents.
- Add a Python/pygame fixture to prove language-agnosticism. Godot and audio follow as separate later efforts.

## Dependencies, parallelism and risks

- Stage 1 fixes target/config conventions. Stage 2 storage and the manifest helper can proceed in parallel once IDs and path semantics are agreed; 3b needs the manifest, needs and the provider seam but not a live key; 3c can be developed beside 3b; stage 4 follows 3b. Capability research can run any time; media wiring waits for evidence.
- One writer per module/worktree for implementation; one active writer per target at runtime. Do not build everything before the first end-to-end test.
- Risks: model IDs, prices and modalities change; reference-image support and edit endpoints vary by provider; vision critique may be unreliable at fine detail (hence checklist format and human approval); initial OpenRouter key returned `401 User not found`; executing generated code on the host is a risk not mitigated by command allowlists; prompt injection through repo or image content; SQLite/manifest divergence needs recoverable errors; local gitignored state is not a durable backup.

## First handoff

Implement stage 1 against a separate TypeScript/HTML fixture target (not this package's source tree). Show target selection and permission story in CLI and MCP, run offline tests, and report true product decisions (e.g. needs data model, manifest schema shape, review UI approach) before stage 2. Command names, schema fields and library choices remain implementation decisions.
