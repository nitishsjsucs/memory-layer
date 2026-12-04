"""Memory Layer's MCP tools: one registry, read by the MCP server, the stdio bridge, replay, the sandbox and the labels.

To add tools, write one module that declares them in a `TOOLS` tuple (see registry.py for the declaration and
memory.py for examples) and add its name below. Nothing else lists tools.
"""

from __future__ import annotations

from .registry import Registry, Tool

REGISTRY = Registry.collect(
    "memoryd.tools.memory",
    "memoryd.tools.workflows",
    "memoryd.tools.access",
    "memoryd.tools.workspace",
)


def listed_for(gate, token: str | None) -> tuple[Tool, ...]:
    """The tools the agent holding `token` sees on its MCP server (an unknown token sees the agents' list)."""
    return REGISTRY.visible_to(gate.clients.authenticate(token))


def dispatch(gate, token: str | None, name: str, args: dict | None, *, strict: bool = False, listed: bool = False) -> dict:
    """Run one registered tool for the agent holding `token`, through the gate's admission path.

    Raises KeyError for an unknown tool (`listed`: also for one the caller's MCP server does not list, as MCP does) and
    ValueError for arguments it does not accept (`strict`: validated exactly as the MCP server validates them). Every
    call leaves exactly one receipt; a tool that wrote none is a bug, and its answer is never returned.
    """
    from ..gate import Call

    tool = REGISTRY.get(name)
    if listed and tool not in listed_for(gate, token):
        raise KeyError(name)
    values = tool.parse(args, strict=strict)
    call = Call(gate, tool, token)
    out = tool.handler(call, **values)
    if call.record is None:
        call.fail("internal_error", f"{name} wrote no receipt")
        raise RuntimeError(f"tool {name} wrote no receipt; its answer was not released")
    return out


def describe_call(name: str, args: dict | None) -> str:
    """The activity label for a call (it may quote a search query or a draft title; see scrub_label)."""
    return REGISTRY.label(name, args or {})


def scrub_label(label: str) -> str:
    """The content-free form of an activity label: what stays after Forget."""
    return REGISTRY.scrub(label)


__all__ = ["REGISTRY", "Tool", "dispatch", "listed_for", "describe_call", "scrub_label"]
