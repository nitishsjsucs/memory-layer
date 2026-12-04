"""MCP servers built from the registry: memoryd's own (one per distinct tool list) and the stdio bridge's.

A registered tool becomes an MCP tool whose JSON schema comes from its declared arguments (keyword-only, so the schema
lists them in declaration order), whose description is the declared one, and whose annotations say whether it only
reads. Internal tools are kept out of other agents' lists: memoryd serves each caller the server built for the tools it
may call (`views`), so an outside agent never sees, and cannot call, a tool only Memory Layer's own agents use. A token
minted for a tool list (a routine's run token) narrows that further: its caller is listed, and may call, only those,
and the instructions its `initialize` answer carries summarise only those (rewritten by a server middleware, the MCP
library's hook for wrapping `initialize`).
"""

from __future__ import annotations

import inspect
from typing import Awaitable, Callable

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .. import __version__
from . import REGISTRY
from .registry import Tool

# forward(tool name, the arguments the MCP server validated, the request context or None) -> the answer
Forward = Callable[[str, dict, Context | None], Awaitable[dict]]
# only(the request context) -> the tool names the caller's token was minted for, or None for an unscoped token
Only = Callable[[Context], Awaitable["frozenset[str] | None"]]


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


class ToolServer(MCPServer):
    """An MCP server that also reports a call to a tool it does not list (answering "Unknown tool", as MCP does), and
    that lists and runs fewer tools for a caller whose token was minted for fewer (`only`)."""

    def __init__(self, *a, tools: tuple[Tool, ...], on_unlisted=None, only: Only | None = None, **kw):
        super().__init__(*a, instructions=REGISTRY.instructions(tools), **kw)
        self.tools, self.listed, self.on_unlisted, self.only = tools, frozenset(t.name for t in tools), on_unlisted, only
        if only is not None:
            self.middleware.append(self._narrow_instructions)

    async def _scope(self, context: Context | None) -> frozenset[str] | None:
        return await self.only(context) if self.only is not None and context is not None else None

    async def _narrow_instructions(self, ctx, call_next):
        """The `initialize` answer for a token minted for fewer tools: instructions that summarise only those."""
        result = await call_next(ctx)
        if ctx.method != "initialize" or not isinstance(result, dict) or "instructions" not in result:
            return result
        only = await self._scope(Context(request_context=ctx, mcp_server=self))
        if only is None:
            return result
        return {**result, "instructions": REGISTRY.instructions(tuple(t for t in self.tools if t.name in only))}

    async def _handle_list_tools(self, ctx, params):
        result = await super()._handle_list_tools(ctx, params)
        only = await self._scope(Context(request_context=ctx, mcp_server=self))
        return result if only is None else result.model_copy(update={"tools": [t for t in result.tools if t.name in only]})

    async def call_tool(self, name, arguments, context=None):
        only = await self._scope(context)
        if name not in self.listed or (only is not None and name not in only):
            if self.on_unlisted is not None:
                try:
                    await self.on_unlisted(name, context)
                except Exception:  # recording the attempt never changes the answer
                    pass
            raise ToolError(f"Unknown tool: {name}")
        return await super().call_tool(name, arguments, context)


def build_server(tools: tuple[Tool, ...], forward: Forward, *, with_context: bool,
                 on_unlisted: Callable[[str, Context | None], Awaitable[None]] | None = None,
                 only: Only | None = None) -> MCPServer:
    """One MCP server listing exactly `tools`, with instructions that summarise exactly those tools. `on_unlisted` is
    told of a call naming any other tool; `only` narrows the list, what may be called and the instructions for a
    scoped token."""
    mcp = ToolServer(name="memory-layer", version=__version__, tools=tools, on_unlisted=on_unlisted, only=only)
    for t in tools:
        mcp.add_tool(_function(t, forward, with_context), name=t.name, description=t.description, annotations=annotations(t))
    return mcp


def views() -> list[tuple[tuple[Tool, ...], frozenset[str]]]:
    """Each distinct tool list and the internal clients it is for; the first (no clients) is every other agent's."""
    out = []
    for names, clients in sorted(REGISTRY.views().items(), key=lambda kv: (bool(kv[1]), sorted(kv[1]))):
        out.append((tuple(t for t in REGISTRY if t.name in names), clients))
    return out
