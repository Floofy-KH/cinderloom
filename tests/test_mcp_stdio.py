import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import TextContent

ROOT = Path(__file__).parents[1]


def test_stdio_mcp_reports_same_target_and_permission_as_cli():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "cinderloom",
            "mcp",
            "--project",
            str(ROOT / "fixtures" / "typescript-html-target"),
        ],
        env=env,
        cwd=ROOT,
    )

    async def exercise():
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert "doctor" in names
            assert "init_target" not in names
            result = await session.call_tool("project_info", {})
            assert not result.isError
            text_content = next(item for item in result.content if isinstance(item, TextContent))
            report = json.loads(text_content.text)
            assert report["target"] == str((ROOT / "fixtures" / "typescript-html-target").resolve())
            assert report["permission_mode"] == "read-only"

    asyncio.run(exercise())
