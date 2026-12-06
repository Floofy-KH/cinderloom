# Set up Cinderloom for a game project

Use this guide when connecting a coding agent to Cinderloom for the first time. Point your agent to this file in the Cinderloom checkout, then give it the absolute path to the separate game project. Cinderloom's tools always operate on an explicitly selected target; the agent's working directory is not the target selector.

## What Cinderloom does

Cinderloom is a local, offline-first coordination tool for game development. Its current MCP server can report the selected project and run offline checks, list tasks and declared asset needs, and—in `trusted` mode—manage tasks and declare needs. It does not edit game source, scan code for missing assets, or currently expose asset generation, critique, review/gallery, or run export through MCP. Use the agent's normal project tools for code and notes.

## First-time setup

1. **Confirm the target.** Ask the user for the absolute path to the game project. It must be separate from the Cinderloom checkout. Do not select Cinderloom's own repository, guess a target from the working directory, or modify a different repository.
2. **Initialize without overwriting.** From the Cinderloom checkout, run:

   ```text
   cinderloom init --project <GAME_PROJECT_PATH>
   cinderloom doctor --project <GAME_PROJECT_PATH>
   ```

   If using the source checkout's uv environment:

   ```text
   uv run --project <CINDERLOOM_CHECKOUT_PATH> cinderloom init --project <GAME_PROJECT_PATH>
   uv run --project <CINDERLOOM_CHECKOUT_PATH> cinderloom doctor --project <GAME_PROJECT_PATH>
   ```

   `init` creates only missing files and preserves existing files, including project instructions. It does not edit `.gitignore`. Review the result and add `.cinderloom/` to the target's `.gitignore` yourself; do not change existing target files beyond the initialization the user requested.
3. **Check permission mode.** The new target config defaults to `permission_mode = "read-only"`. Keep it unless the user explicitly wants the agent to write Cinderloom task/need records. `trusted` enables those implemented writes; it is not needed for inspection. Never silently broaden permissions.
4. **Configure MCP using the current harness's documented format.** Preserve existing configuration, prefer project/workspace-local settings if supported, and add a stdio server for the explicit game target:

   ```text
   command: cinderloom
   args: ["mcp", "--project", "<GAME_PROJECT_PATH>"]
   ```

   For a source checkout, the equivalent is:

   ```text
   command: uv
   args: ["run", "--project", "<CINDERLOOM_CHECKOUT_PATH>", "cinderloom", "mcp",
          "--project", "<GAME_PROJECT_PATH>"]
   ```

   Follow the harness's current instructions for config location, environment, and how to reload/restart MCP. Do not claim success until the connection is active.
5. **Install the Cinderloom skill when supported.** Check the current harness's documentation for project-local agent-skill support. If available, install the skill in its documented project-local location using [`skills/cinderloom/SKILL.md`](skills/cinderloom/SKILL.md) as the source. Preserve existing skills and instructions; do not install it globally or invent a harness configuration format. If skills are not supported, use the fallback below.
6. **Add a lightweight discovery pointer.** In the game's existing agent-instructions file, add only a short note explaining that Cinderloom coordinates declared asset needs and meaningful development tasks, and that the agent should activate the installed Cinderloom skill when relevant. Point to the game's `CINDERLOOM.md` for project-specific usage details and limitations. Preserve existing instructions; do not paste the full skill or guide. If skill support is unavailable, point agents to `CINDERLOOM.md` when working on Cinderloom-related tasks instead. Ask the user before creating an agent-instructions file if there is no suitable existing file or the harness's convention is unclear. This is a separate, visible setup edit; `init` itself does not make it.
7. **Verify before using it.** Call `project_info` and `doctor`. Confirm the reported target is exactly the user's game path and the permission mode matches its `cinderloom.toml`. The target and mode are fixed when the server starts; restart/reload after changing either.
8. **Tell the user what is ready.** Report the target, permission mode, available MCP tools, whether the skill or fallback pointer was installed, and any remaining setup step. If the harness cannot reload the server, explain the blocker instead of claiming verification succeeded.

## How to use Cinderloom during development

- When a concrete asset need comes up, use `need_declare` in trusted mode with a stable asset ID, concise spec hint, and usage paths. Use `needs` to inspect the declared list. Cinderloom does not infer needs by scanning code.
- Use task tools for meaningful work items or milestones when they help coordination; avoid creating a task for every small code edit or duplicating another tracker without a reason. A completed task should be moved to `needs_review`; the user decides whether to approve or reject it.
- Use `tasks` to inspect task records. Keep design decisions in the target's `memory/` files using normal project editing and preserve existing content.
- Verify the selected target before the first Cinderloom operation in a session. If it is wrong, stop and have the user correct the MCP configuration; do not write to another target.
- Explain meaningful Cinderloom actions and report results. If a tool is unavailable, say so rather than simulating its effect.

## Current MCP tools and safety limits

In `read-only`, tools are `project_info`, `doctor`, `tasks`, and `needs`. In `trusted`, these additional tools are available: `init_target`, `task_create`, `task_transition`, `task_claim`, `task_release`, `task_approve`, `task_reject`, and `need_declare`. The `actor` value is an audit label, not authentication. The server's tool list is fixed at launch and filtered by permission mode.

Generation and critique use live provider calls via the CLI, may incur charges, and are not MCP tools. There is no enforced spend ceiling. Do not invoke live provider operations unless the user explicitly requests them and confirms the model and acceptable spend limit. Ordinary MCP `doctor` is offline; CLI `doctor --online` contacts OpenRouter to verify a configured key.
