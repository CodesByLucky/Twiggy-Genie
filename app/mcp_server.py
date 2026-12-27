import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import HTTPException
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app import db
from app.accounts import User, authenticate_token, bearer
from app.tools import TOOL_SPECS, ToolError, call_tool

logger = logging.getLogger(__name__)
guest_server = Server("Twiggy group menu")
GUEST_TOOLS = frozenset({"search_dishes", "view_cart", "add_to_cart"})
server = Server(
    "Twiggy Genie",
    instructions=(
        "Use search to find dishes eligible for the current profile. "
        "Show the exact preview and wait for the user's explicit yes before calling place_order. "
        "If the preview requires reconfirmation, ask again before setting reconfirmed to true."
    ),
)


def _authenticated_user_id(token: str) -> str:
    with Session(db.engine) as session:
        return authenticate_token(session, token).user_id


def _call_authenticated_tool(user_id: str, name: str, arguments: dict) -> dict:
    with Session(db.engine, expire_on_commit=False) as session:
        user = session.get(User, user_id)
        if user is None:
            raise ToolError("unauthorized", "A valid Twiggy user session is required", 401)
        return call_tool(session, user, name, arguments)


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return _schemas(TOOL_SPECS)


@guest_server.list_tools()
async def guest_tools() -> list[types.Tool]:
    from app.group_cart import GuestToolAddition

    tools = _schemas(GUEST_TOOLS)
    for tool in tools:
        if tool.name == "add_to_cart":
            tool.description = "Add servings of a dish to the shared cart. Quantity is additional servings, never a replacement total."
            tool.inputSchema = GuestToolAddition.model_json_schema()
    return tools


def _schemas(allowed):
    return [
        types.Tool(
            name=name,
            description=spec.description,
            inputSchema=spec.arguments.model_json_schema(),
            outputSchema=spec.result.model_json_schema(),
            annotations=types.ToolAnnotations(
                readOnlyHint=spec.read_only,
                destructiveHint=name in {"add_to_cart", "place_order", "cancel_order"},
                openWorldHint=False,
            ),
        )
        for name, spec in TOOL_SPECS.items()
        if name in allowed
    ]


def _tool_error(error: ToolError) -> types.CallToolResult:
    details = {"code": error.code, "message": error.message, "status": error.status_code}
    # The published output schema describes a successful result. Keep errors in content.
    return types.CallToolResult(
        isError=True,
        content=[types.TextContent(type="text", text=json.dumps(details, ensure_ascii=False))],
    )


def _guest_call(key, name, arguments, addition=None):
    from app.group_cart import GuestToolAddition, _grant, add_guest_servings

    if name not in GUEST_TOOLS:
        raise ToolError("forbidden", "This tool is unavailable to guests.", 403)
    with Session(db.engine) as session:
        if name == "add_to_cart":
            if addition is None:
                raise ToolError("permission_required", "Ask the guest before adding dishes.", 403)
            from pydantic import ValidationError

            try:
                values = GuestToolAddition.model_validate(arguments)
            except ValidationError:
                raise ToolError(
                    "invalid_arguments", "Provide a dish and positive quantity.", 422
                ) from None
            if addition["used"]:
                raise ToolError("already_added", "This chat request already added its dish.", 409)
            try:
                result = add_guest_servings(
                    session,
                    key,
                    values.dish_id,
                    values.quantity,
                    addition["receipt"],
                    values.constraints,
                )
            except HTTPException as exc:
                detail = exc.detail
                raise ToolError(
                    detail.get("code", "invalid_request")
                    if isinstance(detail, dict)
                    else "invalid_request",
                    detail.get("message", str(detail)) if isinstance(detail, dict) else str(detail),
                    exc.status_code,
                ) from None
            addition["used"] = True
            return result.model_dump(mode="json")
        grant = _grant(session, key)
        owner = session.get(User, grant.user_id)
        if owner is None or not owner.city:
            raise HTTPException(404, "This group cart is unavailable.")
        return call_tool(session, owner, name, arguments)


@guest_server.call_tool(validate_input=False)
async def run_guest_tool(name: str, arguments: dict):
    key = guest_server.request_context.request.state.group_key
    try:
        return await run_in_threadpool(
            _guest_call,
            key,
            name,
            arguments,
            guest_server.request_context.request.state.group_addition,
        )
    except HTTPException as exc:
        return _tool_error(ToolError("group_closed", str(exc.detail), exc.status_code))
    except ToolError as exc:
        return _tool_error(exc)
    except SQLAlchemyError:
        return _tool_error(ToolError("storage_unavailable", "Menu unavailable", 503))


@server.call_tool(validate_input=False)
async def run_tool(name: str, arguments: dict) -> dict | types.CallToolResult:
    request = server.request_context.request
    try:
        return await run_in_threadpool(
            _call_authenticated_tool, request.state.twiggy_user_id, name, arguments
        )
    except ToolError as exc:
        return _tool_error(exc)
    except SQLAlchemyError:
        return _tool_error(
            ToolError("storage_unavailable", "The commerce service is unavailable", 503)
        )
    except Exception:
        logger.exception("Twiggy MCP tool dispatch failed")
        return _tool_error(ToolError("internal_error", "The tool could not finish", 500))


class MCPTransport:
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        credentials = await bearer(request)
        try:
            if credentials is None:
                raise HTTPException(status_code=401)
            request.state.twiggy_user_id = await run_in_threadpool(
                _authenticated_user_id, credentials.credentials
            )
        except HTTPException:
            response = JSONResponse(
                {"error": "A valid Twiggy bearer token is required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        except SQLAlchemyError:
            response = JSONResponse(
                {"error": "The commerce service is unavailable"}, status_code=503
            )
            await response(scope, receive, send)
            return

        async def private_response(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await request.app.state.mcp_sessions.handle_request(scope, receive, private_response)


mcp_route = Route("/mcp", MCPTransport())


def _configured_values(name: str) -> list[str]:
    return [value.strip() for value in os.environ.get(name, "").split(",") if value.strip()]


@asynccontextmanager
async def mcp_lifespan(app):
    local_names = ("localhost", "127.0.0.1", "[::1]")
    vercel_domains = []
    if os.environ.get("VERCEL") == "1":
        vercel_domains = [
            domain
            for variable in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL")
            if (domain := os.environ.get(variable))
        ]
    security = TransportSecuritySettings(
        allowed_hosts=[
            *local_names,
            *(f"{name}:*" for name in local_names),
            *vercel_domains,
            *_configured_values("MCP_ALLOWED_HOSTS"),
        ],
        allowed_origins=[
            *(f"http://{name}" for name in local_names),
            *(f"http://{name}:*" for name in local_names),
            *(f"https://{domain}" for domain in vercel_domains),
            *_configured_values("MCP_ALLOWED_ORIGINS"),
        ],
    )
    manager = StreamableHTTPSessionManager(
        app=server,
        stateless=True,
        json_response=True,
        security_settings=security,
    )
    # Internal ASGI transport only. No public route accepts a group as a bearer.
    guests = StreamableHTTPSessionManager(
        app=guest_server,
        stateless=True,
        json_response=True,
        security_settings=security,
    )
    app.state.mcp_sessions = manager
    app.state.guest_sessions = guests
    async with manager.run(), guests.run():
        yield
