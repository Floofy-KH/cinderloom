"""Small stdio MCP surface, filtered by target permission mode."""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from .cli import doctor_report, project_report
from .cli import init_target as initialize_target
from .project import Project, load_project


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

    if writable:

        @server.tool()
        def init_target() -> str:
            """Initialize the already selected target without overwriting files."""
            created = initialize_target(project.root)
            initialized = load_project(project.root)
            return json.dumps({**project_report(initialized), "created": created})

    return server


def serve(project: Project) -> None:
    create_server(project).run(transport="stdio")
