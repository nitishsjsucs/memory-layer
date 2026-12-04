"""MCP servers built from the registry: memoryd's own (one per distinct tool list) and the stdio bridge's.

A registered tool becomes an MCP tool whose JSON schema comes from its declared arguments (keyword-only, so the schema
lists them in declaration order), whose description is the declared one, and whose annotations say whether it only
reads. Internal tools are kept out of other agents' lists: memoryd serves each caller the server built for the tools it
may call (`views`), so an outside agent never sees, and cannot call, a tool only Memory Layer's own agents use.
"""

from __future__ import annotations

import inspect
from typing import Awaitable, Callable

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations

from .. import __version__
from . import REGISTRY
from .registry import Tool

# forward(tool name, the arguments the MCP server validated, the request context or None) -> the answer
Forward = Callable[[str, dict, Context | None], Awaitable[dict]]


def annotations(tool: Tool) -> ToolAnnotations:
    return ToolAnnotations(readOnlyHint=tool.read_only, destructiveHint=False, openWorldHint=False)


def _function(tool: Tool, forward: Forward, with_context: bool):
    """An async function whose signature is the tool's declared arguments (plus the request context), for MCPServer."""
    params = [inspect.Parameter(a.name, inspect.Parameter.KEYWORD_ONLY, annotation=a.annotation(),
                                default=inspect.Parameter.empty if a.required else a.default) for a in tool.args]
    if with_context:
        params.append(inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context))

    async def fn(**kw):
        ctx = kw.pop("ctx", None)
        return await forward(tool.name, kw, ctx)

    fn.__name__ = fn.__qualname__ = tool.name  # names the schema's title, "<tool>Arguments"
    fn.__doc__ = tool.description
    fn.__signature__ = inspect.Signature(params, return_annotation=dict)
    fn.__annotations__ = {p.name: p.annotation for p in params} | {"return": dict}
    return fn


def build_server(tools: tuple[Tool, ...], forward: Forward, *, with_context: bool) -> MCPServer:
    """One MCP server listing exactly `tools`, with instructions that summarise exactly those tools."""
    mcp = MCPServer(name="memory-layer", version=__version__, instructions=REGISTRY.instructions(tools))
    for t in tools:
        mcp.add_tool(_function(t, forward, with_context), name=t.name, description=t.description, annotations=annotations(t))
    return mcp


def views() -> list[tuple[tuple[Tool, ...], frozenset[str]]]:
    """Each distinct tool list and the internal clients it is for; the first (no clients) is every other agent's."""
    out = []
    for names, clients in sorted(REGISTRY.views().items(), key=lambda kv: (bool(kv[1]), sorted(kv[1]))):
        out.append((tuple(t for t in REGISTRY if t.name in names), clients))
    return out
