"""memoryd's HTTP surface on 127.0.0.1: MCP for agents at /mcp, the Control API for the console at /v1/*.

Agents authenticate with their own bearer token (minted by `memoryd connect` or the console). The console
uses a per-start token written to ~/.memorylayer/run/console.token (mode 0600).

The MCP tools are declared once, in memoryd/tools/. /mcp serves each caller the tool list it may call: every agent
gets the agents' tools; Memory Layer's own workflow agents also get their workspace; a routine's run token, minted for
the routine's tools, gets only those. Which list a request gets is decided from its bearer token, and the gate still
checks every call (and writes its receipt) as before.
"""

from __future__ import annotations

import secrets
from contextlib import AsyncExitStack, asynccontextmanager

import anyio
from mcp.server.mcpserver import Context
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import __version__
from .control import bearer, register_control
from .tools import dispatch, refuse_unlisted
from .tools.mcp import build_server, views

CONSOLE_ORIGINS = r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|tauri://localhost|https?://tauri\.localhost)$"


class ByCaller:
    """The /mcp endpoint: hands each request to the MCP server built for its caller's tool list."""

    def __init__(self, clients, default, by_client: dict):
        self.clients, self.default, self.by_client = clients, default, by_client

    async def __call__(self, scope, receive, send):
        token = bearer(Headers(scope=scope))
        cid = await anyio.to_thread.run_sync(self.clients.authenticate, token) if token else None
        await self.by_client.get(cid, self.default)(scope, receive, send)


def build_app(rt, console_token: str, host: str = "127.0.0.1"):
    gate = rt.gate

    async def forward(name: str, args: dict, ctx: Context | None) -> dict:
        token = bearer(ctx.headers) if ctx is not None else None
        return await anyio.to_thread.run_sync(lambda: dispatch(gate, token, name, args))

    async def unlisted(name: str, ctx: Context | None) -> None:  # a deny receipt, reason unknown_tool
        token = bearer(ctx.headers) if ctx is not None else None
        await anyio.to_thread.run_sync(lambda: refuse_unlisted(gate, token, name))

    async def only(ctx: Context) -> frozenset[str] | None:  # a token minted for a tool list sees only those
        token = bearer(ctx.headers)
        return await anyio.to_thread.run_sync(rt.clients.tools_of, token) if token else None

    servers = [(build_server(tools, forward, with_context=True, on_unlisted=unlisted, only=only), clients)
               for tools, clients in views()]
    public = servers[0][0]  # every other agent's list; it also carries /health and the Control API

    @public.custom_route("/health", methods=["GET"])
    async def health(request: Request):
        return JSONResponse({"ok": True, "service": "memoryd", "version": __version__})

    register_control(public, rt, console_token)
    apps = [m.streamable_http_app(stateless_http=True, json_response=True, host=host) for m, _ in servers]
    endpoints = [StreamableHTTPASGIApp(m.session_manager) for m, _ in servers]
    by_client = {cid: ep for (_, clients), ep in zip(servers, endpoints) for cid in clients}

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as stack:
            for m, _ in servers:
                await stack.enter_async_context(m.session_manager.run())
            yield

    routes = [Route("/mcp", endpoint=ByCaller(rt.clients, endpoints[0], by_client))]
    routes += [r for r in apps[0].router.routes if getattr(r, "path", None) != "/mcp"]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origin_regex=CONSOLE_ORIGINS, allow_methods=["GET", "POST", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "Last-Event-ID"], max_age=600)
    return app


def new_console_token() -> str:
    return "mlc_" + secrets.token_urlsafe(24)
