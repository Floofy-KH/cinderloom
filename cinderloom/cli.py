"""Command-line interface for offline project setup and inspection."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from .fake_provider import critique_image as fake_critique_image
from .fake_provider import generate_image as fake_generate_image
from .manifest import ManifestError
from .openrouter_adapter import (
    openrouter_critique_image,
    openrouter_generate_image,
    openrouter_verify_key,
)
from .project import (
    CONFIG_NAME,
    Project,
    ProjectError,
    load_project,
    model_for_step,
    validate_config_paths,
)
from .review_server import serve_reviews
from .state import (
    StateError,
    claim_task,
    connect_state,
    create_task,
    create_ui_review,
    declare_need,
    export_runs,
    generate_asset_pipeline,
    get_task,
    list_attempts,
    list_critiques,
    list_needs,
    list_recipes,
    list_tasks,
    list_ui_reviews,
    record_approval,
    record_ui_review_decision,
    release_task,
    revise_asset_pipeline,
    transition_task,
    update_ui_review,
    utc_now,
)


def _make_openrouter_generate_fn(model: str) -> object:
    def generate_fn(
        prompt: str, refs: dict[str, Any], output_path: Path | None = None
    ) -> dict[str, Any]:
        return openrouter_generate_image(prompt, refs, output_path, model=model)

    return generate_fn


def _make_openrouter_critique_fn(model: str) -> object:
    def critique_fn(image_path: str | Path, spec_items: list[dict[str, Any]]) -> dict[str, Any]:
        return openrouter_critique_image(image_path, spec_items, model=model)

    return critique_fn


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
MCP_GUIDE_TEMPLATE = """# Cinderloom: agent guide

This game project is configured for Cinderloom at:

`{target}`

Cinderloom is a local, offline-first coordination tool for this game project. It
tracks declared asset needs and development tasks; it does not edit game source,
scan code to discover missing assets, or replace your normal coding workflow.
The Cinderloom MCP server is scoped to one explicit target and permission mode
when it starts. Never assume the agent's working directory selects the target.

## When and how to use Cinderloom

- At the start of a session, before using Cinderloom, call `project_info` and
  confirm its target is `{target}`. Call `doctor` for offline configuration and
  path checks. If the target is wrong, stop and ask the user to correct the MCP
  connection; do not write to another project.
- When game work reveals a concrete missing asset, ask the user for or derive a
  stable asset ID, a concise spec hint, and source usage paths. In trusted mode,
  use `need_declare`; use `needs` to review the declared backlog. Do not claim
  Cinderloom discovered needs automatically.
- Use task tools for meaningful work items or milestones when they help
  coordination. Do not create a task for every small code edit or duplicate an
  existing tracker without a reason. Claim/release tasks as appropriate, move
  finished work to `needs_review`, and leave approval/rejection to the user.
- Keep design notes in the target's `memory/` files through normal file editing.
  Preserve existing content. MCP does not read these notes into generation
  context automatically.
- Explain which Cinderloom operation you are using and summarize its result.
  If a tool is unavailable, report that limitation rather than pretending it ran.

Do not use Cinderloom as a general file editor or assume its MCP server can run
checks, inspect source files, generate assets, critique images, or expose review
UIs. Keep ordinary game development in the normal agent workflow.

## Available MCP tools

In `read-only`, available tools are `project_info`, `doctor`, `tasks`, and
`needs`. In `trusted`, Cinderloom additionally exposes `init_target`,
`task_create`, `task_transition`, `task_claim`, `task_release`, `task_approve`,
`task_reject`, and `need_declare`. `actor` is an audit label, not authentication.
The target's `permission_mode` in `cinderloom.toml` controls the tool list and
must not be changed merely to make an unavailable operation appear.

Asset generation, recipe authoring, revision, critiques, review/gallery, and run
export are not currently exposed through MCP. Cinderloom's CLI generation uses
live provider calls that may incur charges; do not invoke it unless the user
explicitly requests generation and confirms an acceptable spend limit and model.
There is no enforced spend ceiling. Ordinary MCP `doctor` is offline.

## MCP connection setup

If Cinderloom tools are already available, verify them as described above. If
not, identify the agent harness and consult its current instructions for MCP
configuration, including supported config format and reload method. Prefer a
project/workspace-local config when supported, preserve existing settings, and
configure a stdio server for this explicit target:

```text
command: cinderloom
args: ["mcp", "--project", "{target}"]
```

If running from a source checkout managed with uv, use its absolute path:

```text
command: uv
args: ["run", "--project", "<cinderloom-checkout>", "cinderloom", "mcp",
       "--project", "{target}"]
```

Reload/restart the connection using the harness-supported mechanism, then verify
with `project_info` and `doctor`. The user's instruction to initialize Cinderloom
authorizes adding the server entry, but not changing permission mode or unrelated
harness settings. If setup/reload is blocked, explain the specific blocker and
remaining step rather than claiming it succeeded.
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
    online_report: dict[str, object] | None = None
    if online:
        key_configured = bool(os.environ.get("CINDERLOOM_OPENAI_KEY"))
        online_report = {
            "requested": True,
            "key_configured": key_configured,
        }
        if key_configured:
            try:
                verification = openrouter_verify_key()
                online_report["verified"] = True
                online_report["model_count"] = len(verification.get("models", []))
            except StateError as exc:
                online_report["verified"] = False
                online_report["error"] = str(exc)
        else:
            online_report["verified"] = None

    result = {
        **project_report(project),
        "offline": {
            "ok": not errors,
            "checks": ["config", "target", "configured paths"],
        },
        "online": online_report,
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
    generate = subparsers.add_parser("generate", help="generate an asset candidate")
    generate.add_argument("--project")
    generate.add_argument("--asset-id", required=True, help="Asset ID to generate")
    generate.add_argument("--recipe-id", required=True, help="Recipe ID to use")
    generate.add_argument("--actor", default="local")
    generate.add_argument(
        "--provider",
        choices=["fake", "openrouter"],
        default="fake",
        help="Provider to use for generation and critique",
    )
    generate.add_argument(
        "--model", help="Model override for the provider (defaults to project step assignment)"
    )
    recipes = subparsers.add_parser("recipes", help="list or manage recipes")
    recipes.add_argument("--project")
    recipes.add_argument("action", choices=["list", "insert"], default="list")
    recipes.add_argument("--recipe-id", help="Recipe ID to insert (required for insert action)")
    attempts = subparsers.add_parser("attempts", help="list attempts or revise one")
    attempts.add_argument("--project")
    attempts.add_argument("action", choices=["list", "revise"], default="list")
    attempts.add_argument("--previous-attempt-id", help="Attempt ID to revise (for revise action)")
    attempts.add_argument(
        "--provider",
        choices=["fake", "openrouter"],
        default="fake",
        help="Provider to use for generation and critique",
    )
    attempts.add_argument("--model", help="Model override for the provider")
    critiques = subparsers.add_parser("critiques", help="list critiques")
    critiques.add_argument("--project")
    critiques.add_argument("action", choices=["list"], default="list")
    review = subparsers.add_parser("review", help="UI review sessions and approvals")
    review.add_argument("--project")
    review.add_argument("action", choices=["create", "update", "decide", "list"], default="list")
    review.add_argument("--id", dest="id")
    review.add_argument("--asset-id")
    review.add_argument("--attempt-id")
    review.add_argument("--mockup-path", default="")
    review.add_argument("--screenshot-path", default="")
    review.add_argument("--status", choices=["pending", "needs_review", "approved", "rejected"])
    review.add_argument("--iteration", type=int, default=0)
    review.add_argument("--notes", default="")
    review.add_argument("--decision", choices=["approved", "rejected"])
    review.add_argument("--actor", default="local")
    review.add_argument("--open-browser", action="store_true", default=False)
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
        if args.command == "generate":
            _require_trusted(project)
            if not args.recipe_id:
                raise StateError("--recipe-id is required to generate.")
            if not args.asset_id:
                raise StateError("--asset-id is required to generate.")

            provider_name = args.provider or "fake"
            model = args.model or model_for_step(project, "generate")
            if provider_name == "openrouter":
                generate_fn = _make_openrouter_generate_fn(model)
                critique_fn = _make_openrouter_critique_fn(model)
            else:
                generate_fn = fake_generate_image
                critique_fn = fake_critique_image

            # Build spec from existing need or minimal default
            needs_result = list_needs(project)
            matching_needs = [n for n in needs_result if n.get("asset_id") == args.asset_id]

            spec: dict[str, Any]
            if matching_needs:
                spec_hint = matching_needs[0].get("spec_hint", "")
                spec = {
                    "asset_id": args.asset_id,
                    "subject": spec_hint or args.asset_id,
                    "attributes": {},
                    "palette": "",
                    "style_anchor_id": "",
                    "recipe_id": args.recipe_id,
                }
            else:
                spec = {
                    "asset_id": args.asset_id,
                    "subject": args.asset_id,
                    "attributes": {},
                    "palette": "",
                    "style_anchor_id": "",
                    "recipe_id": args.recipe_id,
                }

            output_path = project.root / ".cinderloom" / "outputs" / f"{args.asset_id}.png"

            result = generate_asset_pipeline(
                project,
                asset_id=args.asset_id,
                recipe_id=args.recipe_id,
                generate_fn=generate_fn,
                critique_fn=critique_fn,
                spec=spec,
                output_path=output_path,
                actor=args.actor,
            )

            print(json.dumps(result, indent=2))
            return 0
        if args.command == "recipes":
            if args.action == "list":
                recipes_result = list_recipes(project)
                print(json.dumps(recipes_result, indent=2))
            elif args.action == "insert":
                _require_trusted(project)
                if not args.recipe_id:
                    raise StateError("--recipe-id is required to insert.")
                if not args.project:
                    raise StateError("--project is required.")
                conn = connect_state(project, create=True)
                if conn is None:
                    raise StateError("Could not open project state.")
                # Check if recipe already exists
                existing = conn.execute(
                    "SELECT recipe_id FROM recipes WHERE recipe_id = ?",
                    (args.recipe_id,),
                ).fetchone()
                if existing:
                    print(
                        f"Recipe {args.recipe_id} already exists. "
                        "Use a different recipe_id or overwrite manually."
                    )
                    conn.close()
                    return 0
                # Insert minimal recipe; prompt_template etc. come later.
                conn.execute(
                    "INSERT INTO recipes "
                    "(recipe_id, asset_type, prompt_template, required_refs, model_hint, "
                    "created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        args.recipe_id,
                        "unknown",
                        "{}",
                        "[]",
                        "",
                        utc_now(),
                        utc_now(),
                    ),
                )
                conn.commit()
                conn.close()
                print(f"Recipe {args.recipe_id} inserted successfully.")
            return 0
        if args.command == "attempts":
            if args.action == "list":
                attempts_result = list_attempts(project)
                print(json.dumps(attempts_result, indent=2))
            elif args.action == "revise":
                _require_trusted(project)
                if not args.previous_attempt_id:
                    raise StateError("--previous-attempt-id is required to revise.")
                provider_name = args.provider or "fake"
                model = args.model or model_for_step(project, "generate")
                if provider_name == "openrouter":
                    generate_fn = _make_openrouter_generate_fn(model)
                    critique_fn = _make_openrouter_critique_fn(model)
                else:
                    generate_fn = fake_generate_image
                    critique_fn = fake_critique_image

                revised_name = f"revised-{args.previous_attempt_id[:8]}.png"
                output_path = project.root / ".cinderloom" / "outputs" / revised_name
                result = revise_asset_pipeline(
                    project,
                    previous_attempt_id=args.previous_attempt_id,
                    generate_fn=generate_fn,
                    critique_fn=critique_fn,
                    output_path=output_path,
                    actor=args.actor,
                )
                print(json.dumps(result, indent=2))
            return 0
        if args.command == "critiques":
            if args.action == "list":
                critiques_result = list_critiques(project)
                print(json.dumps(critiques_result, indent=2))
            return 0
        if args.command == "review":
            review_result: object
            if args.action == "create":
                _require_trusted(project)
                if not args.asset_id or not args.attempt_id:
                    raise StateError("--asset-id and --attempt-id are required.")
                review_result = create_ui_review(
                    project,
                    args.asset_id,
                    args.attempt_id,
                    mockup_path=args.mockup_path or "",
                    screenshot_path=args.screenshot_path or "",
                    actor=args.actor,
                )
            elif args.action == "update":
                _require_trusted(project)
                if not args.id:
                    raise StateError("--id is required to update a review.")
                review_result = update_ui_review(
                    project,
                    args.id,
                    status=args.status,
                    iteration=args.iteration,
                    notes=args.notes,
                    actor=args.actor,
                )
            elif args.action == "decide":
                _require_trusted(project)
                if not args.id:
                    raise StateError("--id is required to decide a review.")
                if args.decision not in {"approved", "rejected"}:
                    raise StateError("--decision must be 'approved' or 'rejected'.")
                review_result = record_ui_review_decision(
                    project, args.id, args.decision, actor=args.actor
                )
            elif args.action == "list":
                review_result = list_ui_reviews(project)
            elif args.action == "serve":
                url = serve_reviews(project, open_browser=args.open_browser)
                print(json.dumps({"server_url": url}, indent=2))
                try:
                    while True:
                        import time

                        time.sleep(3600)
                except KeyboardInterrupt:
                    print("Server stopped.")
                return 0
            else:
                review_result = {"error": f"unknown review action: {args.action}"}
            print(json.dumps(review_result, indent=2))
            return 0
    except (ProjectError, StateError, ManifestError) as exc:
        print(f"cinderloom: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
