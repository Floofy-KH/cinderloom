"""Small stdio MCP surface, filtered by target permission mode."""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from .cli import doctor_report, project_report
from .cli import init_target as initialize_target
from .manifest import ManifestError
from .project import Project, ProjectError, load_project
from .state import (
    StateError,
    claim_task,
    create_task,
    declare_need,
    get_task,
    list_needs,
    list_tasks,
    record_approval,
    release_task,
    transition_task,
)


def create_server(project: Project) -> FastMCP:
    server = FastMCP("cinderloom")
    writable = project.permission_mode == "trusted"

    @server.tool()
    def project_info() -> str:
        """Show the explicitly selected target and permission mode."""
        return json.dumps(project_report(project))

    @server.tool()
    def doctor() -> str:
        """Run offline checks for the selected target."""
        result, _ = doctor_report(project)
        return json.dumps(result)

    @server.tool()
    def tasks(task_id: str | None = None) -> str:
        """List tasks or inspect one task by ID."""
        return json.dumps(get_task(project, task_id) if task_id else list_tasks(project))

    @server.tool()
    def needs() -> str:
        """List declared asset needs for the selected target."""
        return json.dumps(list_needs(project))

    if writable:

        @server.tool()
        def init_target() -> str:
            """Initialize the already selected target without overwriting files."""
            created = initialize_target(project.root)
            initialized = load_project(project.root)
            return json.dumps({**project_report(initialized), "created": created})

        @server.tool()
        def task_create(title: str, description: str = "", actor: str = "mcp") -> str:
            """Create a pending task."""
            return _json_operation(lambda: create_task(project, title, description, actor))

        @server.tool()
        def task_transition(task_id: str, status: str, actor: str = "mcp") -> str:
            """Move a task through its explicit lifecycle."""
            return _json_operation(lambda: transition_task(project, task_id, status, actor))

        @server.tool()
        def task_claim(task_id: str, actor: str = "mcp") -> str:
            """Claim a task, rejecting a conflicting active claim."""
            return _json_operation(lambda: claim_task(project, task_id, actor))

        @server.tool()
        def task_release(task_id: str, actor: str = "mcp") -> str:
            """Release a task claim after work or failure."""
            return _json_operation(lambda: release_task(project, task_id, actor))

        @server.tool()
        def task_approve(task_id: str, actor: str = "mcp") -> str:
            """Record approval for a task in needs_review and mark it done."""
            return _json_operation(lambda: record_approval(project, task_id, "approved", actor))

        @server.tool()
        def task_reject(task_id: str, actor: str = "mcp") -> str:
            """Reject a task in needs_review and return it to in_progress."""
            return _json_operation(lambda: record_approval(project, task_id, "rejected", actor))

        @server.tool()
        def need_declare(
            asset_id: str,
            spec_hint: str = "",
            used_by: list[str] | None = None,
            actor: str = "mcp",
        ) -> str:
            """Declare an asset need; retries merge usage paths by stable asset ID."""
            return _json_operation(
                lambda: declare_need(project, asset_id, spec_hint, used_by, actor)
            )

    return server


def _json_operation(operation: object) -> str:
    try:
        if not callable(operation):
            raise TypeError("Invalid operation")
        return json.dumps(operation())
    except (ProjectError, StateError, ManifestError) as exc:
        return json.dumps({"error": str(exc)})


def serve(project: Project) -> None:
    create_server(project).run(transport="stdio")
