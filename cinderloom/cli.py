"""Command-line interface for offline project setup and inspection."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from .manifest import ManifestError
from .project import CONFIG_NAME, Project, ProjectError, load_project, validate_config_paths
from .state import (
    StateError,
    claim_task,
    create_task,
    declare_need,
    export_runs,
    get_task,
    list_needs,
    list_tasks,
    record_approval,
    release_task,
    transition_task,
)

MEMORY_FILES = {
    "README.md": (
        "# Game memory\n\nKeep concise, versioned notes that agents and humans should consult.\n"
    ),
    "concept.md": "# Game concept\n\nDescribe the game's premise, audience, and core loop.\n",
    "art-direction.md": (
        "# Art direction\n\nDescribe visual style, palette, perspective, and constraints.\n"
    ),
    "asset-ids.md": (
        "# Asset ID conventions\n\nUse stable IDs and declare each asset need through Cinderloom.\n"
    ),
}
CONFIG_TEMPLATE = """[project]
name = "{name}"
permission_mode = "read-only"
[models]
default = "openrouter/unspecified"

[models.steps]
# generate = "provider/model-id"
# critique = "provider/model-id"

# Checks are trusted argv arrays. They are documented now and run in a later stage.
# [[checks]]
# name = "typecheck"
# argv = ["npm", "run", "typecheck"]
# cwd = "."
"""
MANIFEST_TEMPLATE = '{"version": 1, "assets": {}}\n'
MCP_GUIDE_TEMPLATE = """# Cinderloom MCP setup

This game project is configured for Cinderloom at:

`{target}`

Cinderloom provides a local MCP server over stdio. The target and permission mode
are fixed when the server starts; do not assume the agent's working directory
selects this project.

## If Cinderloom tools are already available

Call `project_info` or `doctor` and confirm the reported target is `{target}` and
the permission mode is the one configured in `cinderloom.toml`.

## If Cinderloom tools are not available

Set up this MCP server in the current agent harness rather than asking the user
to do the configuration manually:

1. Identify the harness and consult its current instructions for MCP server
   configuration, including the supported config format and location. Prefer a
   project/workspace-local config when supported; otherwise use the appropriate
   user-level config. Preserve existing entries and unrelated settings.
2. Ensure the `cinderloom` command is available to the harness. Configure a stdio
   server with this explicit target:

   ```text
   command: cinderloom
   args: ["mcp", "--project", "{target}"]
   ```

   If Cinderloom is run from a source checkout managed with uv, use the checkout's
   absolute path instead:

   ```text
   command: uv
   args: ["run", "--project", "<cinderloom-checkout>", "cinderloom", "mcp",
          "--project", "{target}"]
   ```

3. Use the harness's supported mechanism to reload or restart MCP connections,
   then verify the server with `project_info` or `doctor`. Confirm the reported
   target is `{target}` and its permission mode matches `cinderloom.toml`.

The user's instruction to initialize Cinderloom authorizes adding this server
entry. Do not change the project's permission mode or unrelated harness settings.
If the harness cannot reload the connection from the current session, or setup is
blocked (for example, Cinderloom is unavailable), explain the specific blocker
and the one remaining step rather than claiming setup succeeded.

## Permission mode

Check `permission_mode` in this project's `cinderloom.toml`. `read-only` exposes
inspection tools. `trusted` additionally exposes task and need write operations.
Do not change the mode to make a tool available.

Cinderloom currently provides project/doctor checks, task and need listing, and
(in trusted mode) task operations, need declaration, and target initialization.
Asset generation and review tools are not implemented yet.
"""


def init_target(target: Path) -> list[str]:
    target = target.expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {
        CONFIG_NAME: CONFIG_TEMPLATE.format(name=target.name),
        "CINDERLOOM.md": MCP_GUIDE_TEMPLATE.format(target=target),
        "assets/manifest.json": MANIFEST_TEMPLATE,
        **{f"memory/{name}": text for name, text in MEMORY_FILES.items()},
    }
    created: list[str] = []
    for relative, content in files.items():
        path = target / relative
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        created.append(relative)
    return created


def project_report(project: Project) -> dict[str, object]:
    return {
        "target": str(project.root),
        "permission_mode": project.permission_mode,
        "default_model": project.default_model,
    }


def doctor_report(project: Project, online: bool = False) -> tuple[dict[str, object], int]:
    warnings: list[str] = []
    errors = validate_config_paths(project)
    state = project.root / ".cinderloom"
    if not state.exists():
        warnings.append("Local state directory .cinderloom/ has not been created yet.")
    gitignore = project.root / ".gitignore"
    ignored = False
    if gitignore.is_file():
        with contextlib.suppress(OSError):
            ignored = ".cinderloom" in gitignore.read_text(encoding="utf-8")
    if not ignored:
        warnings.append(
            ".cinderloom/ is not known to be gitignored; add it yourself "
            "(Cinderloom will not edit .gitignore)."
        )
    result = {
        **project_report(project),
        "offline": {
            "ok": not errors,
            "checks": ["config", "target", "configured paths"],
        },
        "online": {
            "requested": online,
            "key_configured": bool(os.environ.get("OPENROUTER_API_KEY")),
        }
        if online
        else None,
        "warnings": warnings,
        "errors": errors,
    }
    return result, 1 if errors else 0


def _require_trusted(project: Project) -> None:
    if project.permission_mode != "trusted":
        raise ProjectError("This operation requires permission_mode = 'trusted'.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cinderloom", description="Offline-first game project coordination"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser(
        "init", help="initialize a target without overwriting existing files"
    )
    init_parser.add_argument("--project", required=True, help="target game repository directory")
    doctor_parser = subparsers.add_parser("doctor", help="validate target configuration offline")
    doctor_parser.add_argument("--project", help="target game repository directory")
    doctor_parser.add_argument(
        "--online", action="store_true", help="report credential presence; never contacts provider"
    )
    info_parser = subparsers.add_parser("project", help="show selected target and permission mode")
    info_parser.add_argument("--project", help="target game repository directory")
    mcp_parser = subparsers.add_parser("mcp", help="run the stdio MCP server")
    mcp_parser.add_argument("--project", help="target game repository directory")

    tasks = subparsers.add_parser("tasks", help="list tasks or inspect one task")
    tasks.add_argument("--project")
    tasks.add_argument("--id")
    task = subparsers.add_parser("task", help="create or transition a task")
    task.add_argument("--project")
    task.add_argument(
        "action", choices=["create", "transition", "claim", "release", "approve", "reject"]
    )
    task.add_argument("--id")
    task.add_argument("--title")
    task.add_argument("--description", default="")
    task.add_argument("--status")
    task.add_argument("--actor", default="local")

    needs = subparsers.add_parser("needs", help="list or declare asset needs")
    needs.add_argument("--project")
    needs.add_argument("action", choices=["list", "declare"], nargs="?", default="list")
    needs.add_argument("--id", dest="asset_id")
    needs.add_argument("--spec-hint", default="")
    needs.add_argument("--used-by", action="append", default=[])
    needs.add_argument("--actor", default="local")
    export = subparsers.add_parser("runs", help="export operational events as JSONL")
    export.add_argument("--project")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            target = Path(args.project).expanduser().resolve()
            created = init_target(target)
            project = load_project(target)
            result, code = doctor_report(project)
            result["created"] = created
            print(json.dumps(result, indent=2))
            return code
        project = load_project(args.project)
        if args.command == "project":
            print(json.dumps(project_report(project), indent=2))
            return 0
        if args.command == "doctor":
            result, code = doctor_report(project, args.online)
            print(json.dumps(result, indent=2))
            return code
        if args.command == "mcp":
            from .mcp_server import serve

            serve(project)
            return 0
        if args.command == "tasks":
            task_result = get_task(project, args.id) if args.id else list_tasks(project)
            print(json.dumps(task_result, indent=2))
            return 0 if task_result is not None else 1
        if args.command == "task":
            _require_trusted(project)
            if args.action == "create":
                if not args.title:
                    raise StateError("--title is required to create a task.")
                result = create_task(project, args.title, args.description, args.actor)
            elif args.action == "transition":
                if not args.id or not args.status:
                    raise StateError("--id and --status are required to transition a task.")
                result = transition_task(project, args.id, args.status, args.actor)
            elif args.action == "claim":
                if not args.id:
                    raise StateError("--id is required to claim a task.")
                result = claim_task(project, args.id, args.actor)
            elif args.action == "release":
                if not args.id:
                    raise StateError("--id is required to release a task.")
                result = release_task(project, args.id, args.actor)
            else:
                if not args.id:
                    raise StateError("--id is required for task approval.")
                result = record_approval(
                    project,
                    args.id,
                    "approved" if args.action == "approve" else "rejected",
                    args.actor,
                )
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "needs":
            if args.action == "list":
                needs_result: object = list_needs(project)
            else:
                _require_trusted(project)
                if not args.asset_id:
                    raise StateError("--id is required to declare an asset need.")
                needs_result = declare_need(
                    project, args.asset_id, args.spec_hint, args.used_by, args.actor
                )
            print(json.dumps(needs_result, indent=2))
            return 0
        if args.command == "runs":
            print("\n".join(export_runs(project)))
            return 0
    except (ProjectError, StateError, ManifestError) as exc:
        print(f"cinderloom: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
