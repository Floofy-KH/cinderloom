"""Command-line interface for offline project setup and inspection."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from .project import CONFIG_NAME, Project, ProjectError, load_project, validate_config_paths

MEMORY_FILES = {
    "README.md": (
        "# Game memory\n\nKeep concise, versioned notes that agents and humans should consult.\n"
    ),
    "concept.md": "# Game concept\n\nDescribe the game's premise, audience, and core loop.\n",
    "art-direction.md": (
        "# Art direction\n\nDescribe visual style, palette, perspective, and constraints.\n"
    ),
    "asset-ids.md": (
        "# Asset ID conventions\n\nUse stable, namespaced IDs such as `player.hero.idle`.\n"
    ),
}
CONFIG_TEMPLATE = """[project]
name = "{name}"
permission_mode = "read-only"
asset_reference_pattern = "[a-zA-Z0-9][a-zA-Z0-9._-]*"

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


def init_target(target: Path) -> list[str]:
    target.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {
        CONFIG_NAME: CONFIG_TEMPLATE.format(name=target.name),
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
        "--online",
        action="store_true",
        help="report credential presence; never contacts provider",
    )
    info_parser = subparsers.add_parser("project", help="show selected target and permission mode")
    info_parser.add_argument("--project", help="target game repository directory")
    mcp_parser = subparsers.add_parser("mcp", help="run the stdio MCP server")
    mcp_parser.add_argument("--project", help="target game repository directory")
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
    except ProjectError as exc:
        print(f"cinderloom: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
