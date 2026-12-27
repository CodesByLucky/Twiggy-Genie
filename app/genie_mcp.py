"""Authenticated MCP protocol client over the application's ASGI transport.

Using loopback ASGI avoids public self-HTTP requests in serverless deployments;
initialization, discovery, validation, authentication and tools/call still use MCP.
"""

import json
from contextlib import asynccontextmanager

import httpx
from anyio import from_thread
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.tools import ToolError


class MCPBridge:
    def __init__(self, session, tools):
        self.session = session
        self.declarations = [
            {
                "name": tool.name,
                "description": tool.description,
                "parametersJsonSchema": tool.inputSchema,
            }
            for tool in tools
        ]

    async def _call(self, name, arguments):
        result = await self.session.call_tool(name, arguments)
        if result.isError:
            details = json.loads(result.content[0].text)
            raise ToolError(details["code"], details["message"], details["status"])
        return result.structuredContent

    def call(self, name, arguments):
        return from_thread.run(self._call, name, arguments)


@asynccontextmanager
async def connect(app, authorization):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        headers={"Authorization": authorization} if authorization else {},
        timeout=20,
    ) as client:
        async with streamable_http_client("http://localhost/mcp", http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                tools = await session.list_tools()
                yield MCPBridge(session, tools.tools)


def connect_guest(app, key, addition=None):
    async def transport(scope, receive, send):
        scope["state"] = {"group_key": key, "group_addition": addition}
        await app.state.guest_sessions.handle_request(scope, receive, send)

    return connect(transport, None)
