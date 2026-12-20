from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthContext, get_current_auth
from app.core.errors import AppError
from app.modules.mcp_server.tools import execute_mcp_tool, list_tool_descriptors

router = APIRouter(prefix="/mcp", tags=["mcp"])


class JsonRpcRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] | None = None


@router.post("")
def mcp_jsonrpc_endpoint(
    payload: JsonRpcRequest,
    request: Request,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Authenticated JSON-RPC 2.0 MCP transport supporting initialize, tools/list, tools/call."""
    corr_id = getattr(request.state, "request_id", None)

    if payload.method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": payload.id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "rolebridge-mcp", "version": "1.0.0"},
            },
        }

    if payload.method == "notifications/initialized":
        return {"jsonrpc": "2.0", "id": payload.id, "result": {}}

    if payload.method == "tools/list":
        tools = [
            {
                "name": t["name"],
                "description": t["description"],
                "inputSchema": t["input_schema"],
            }
            for t in list_tool_descriptors()
        ]
        return {"jsonrpc": "2.0", "id": payload.id, "result": {"tools": tools}}

    if payload.method == "tools/call":
        params = payload.params or {}
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": payload.id,
                "error": {"code": -32602, "message": "Tool arguments must be an object."},
            }
        try:
            res = execute_mcp_tool(
                db,
                tool_name=tool_name,
                arguments=arguments,
                actor_id=auth.user.id,
                actor_role=auth.primary_role,
                roles=auth.roles,
                correlation_id=corr_id,
            )
            import json

            return {
                "jsonrpc": "2.0",
                "id": payload.id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, default=str)}],
                    "isError": False,
                },
            }
        except AppError as exc:
            return {
                "jsonrpc": "2.0",
                "id": payload.id,
                "error": {
                    "code": -32000 - exc.status_code,
                    "message": exc.message,
                    "data": {"error_code": exc.code, "http_status": exc.status_code},
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": payload.id,
        "error": {"code": -32601, "message": f"Method not found: {payload.method}"},
    }
