import asyncio
import os
import sys

from mcp.server.stdio import stdio_server
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import SessionLocal
from app.models.identity import User, UserRole
from app.modules.mcp_server.server import build_mcp_server


async def _run_stdio() -> None:
    actor_email = os.environ.get("ROLEBRIDGE_MCP_ACTOR_EMAIL", "").strip()
    if not actor_email:
        print(
            "ROLEBRIDGE_MCP_ACTOR_EMAIL must be set to an active RoleBridge user.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    with SessionLocal() as db:
        user = db.scalar(
            select(User)
            .where(User.email == actor_email, User.is_active.is_(True))
            .options(selectinload(User.user_roles).selectinload(UserRole.role))
        )
        if user is None:
            print(f"Active RoleBridge user not found: {actor_email}", file=sys.stderr)
            raise SystemExit(2)
        roles = {ur.role.name.value for ur in user.user_roles}
        primary_role = next(iter(sorted(roles)), "CANDIDATE")
        actor_id = user.id

    server = build_mcp_server(actor_id=actor_id, actor_role=primary_role, roles=roles)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(_run_stdio())
