import json
import uuid
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.server import ServerRequestContext

from app.core.database import SessionLocal
from app.modules.mcp_server.tools import execute_mcp_tool, list_tool_descriptors


def build_mcp_server(
    *,
    actor_id: uuid.UUID,
    actor_role: str,
    roles: set[str],
) -> Server:
    """Create a configured official MCP SDK Server bound to an authenticated RoleBridge actor."""

    async def handle_list_tools(
        _ctx: ServerRequestContext, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        tool_objs = [
            types.Tool(
                name=t["name"],
                description=t["description"],
                inputSchema=t["input_schema"],
            )
            for t in list_tool_descriptors()
        ]
        return types.ListToolsResult(tools=tool_objs)

    async def handle_call_tool(
        _ctx: ServerRequestContext, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        with SessionLocal() as db:
            out = execute_mcp_tool(
                db,
                tool_name=params.name,
                arguments=dict(params.arguments or {}),
                actor_id=actor_id,
                actor_role=actor_role,
                roles=roles,
            )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(out, default=str))],
            isError=False,
        )

    return Server(
        name="rolebridge-mcp",
        version="1.0.0",
        instructions=(
            "RoleBridge evidence-based recruitment MCP server. All tools enforce RBAC, "
            "prompt-injection sanitization, and human approval gates for consequential actions."
        ),
        on_list_tools=handle_list_tools,
        on_call_tool=handle_call_tool,
    )


def describe_server_capabilities() -> dict[str, Any]:
    return {
        "name": "rolebridge-mcp",
        "version": "1.0.0",
        "protocol_version": "2025-03-26",
        "tools": list_tool_descriptors(),
    }
