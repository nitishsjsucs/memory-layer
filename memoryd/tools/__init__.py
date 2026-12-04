"""Memory Layer's MCP tools: one registry, read by the MCP server, the stdio bridge, replay, the sandbox and the labels.

To add tools, write one module that declares them in a `TOOLS` tuple (see registry.py for the declaration and
memory.py for examples) and add its name below. Nothing else lists tools.
"""

from __future__ import annotations

from dataclasses import dataclass

from .registry import Registry, Tool

REGISTRY = Registry.collect(
    "memoryd.tools.context",
    "memoryd.tools.memory",
    "memoryd.tools.workflows",
    "memoryd.tools.access",
    "memoryd.tools.team_context",  # shared project context: team_context, and the team part of get_context (an agents' tool)
    "memoryd.tools.workspace",
    "memoryd.tools.skills",  # skill learning: the skill learner's skill_inventory and skill_save
    "memoryd.tools.automate",  # Automate my work: the automation finder's own tool
    "memoryd.tools.assistant",  # the owner's assistant: refine_workflow (memoryd/assistant/)
    "memoryd.tools.team_learning",  # team learning: the suggestion agent's two internal tools
    "memoryd.tools.team_digest",  # shared project context: the project agent's two internal tools
)


def _listed(client_id: str | None, only: frozenset[str] | None) -> tuple[Tool, ...]:
    tools = REGISTRY.visible_to(client_id)
    return tools if only is None else tuple(t for t in tools if t.name in only)


def listed_for(gate, token: str | None) -> tuple[Tool, ...]:
    """The tools the agent holding `token` sees on its MCP server (an unknown token sees the agents' list). A token
    minted for a tool list (a routine's run token) sees only those of its client's tools."""
    return _listed(*gate.clients.identify(token))


def dispatch(gate, token: str | None, name: str, args: dict | None, *, strict: bool = False, listed: bool = False) -> dict:
    """Run one registered tool for the agent holding `token`, through the gate's admission path.

    Raises KeyError for an unknown tool (`listed`: also for one the caller's MCP server does not list, as MCP does,
    after recording the attempt with `refuse_unlisted`; a token minted for a tool list is always held to that list,
    `listed` or not) and
    ValueError for arguments it does not accept (`strict`: validated exactly as the MCP server validates them). Every
    call leaves exactly one receipt; a tool that wrote none is a bug, and its answer is never returned.
    """
    from ..gate import Call

    tool = REGISTRY.tools.get(name)
    client_id, only = gate.clients.identify(token)
    held = listed or only is not None
    if tool is None or (held and tool not in _listed(client_id, only)):
        if held:
            refuse_unlisted(gate, token, name)
        raise KeyError(name)
    values = tool.parse(args, strict=strict)
    call = Call(gate, tool, token)
    if call.locked is not None:  # the policy file is invalid: no handler runs; refused through admission, one receipt
        purpose = values.get("purpose")
        call.admit(purpose if isinstance(purpose, str) else None)
        return call.refuse()
    out = tool.handler(call, **values)
    if call.record is None:
        call.fail("internal_error", f"{name} wrote no receipt")
        raise RuntimeError(f"tool {name} wrote no receipt; its answer was not released")
    return out


@dataclass(frozen=True)
class _Unlisted:
    name: str  # the receipt's `tool`: a registered tool's name, else "unknown" (an agent's string is never stored)


def refuse_unlisted(gate, token: str | None, name: str) -> dict:
    """A call naming a tool the caller's MCP server does not list (an internal tool, or none at all). Nothing runs and
    the agent gets MCP's unknown-tool error, but the attempt is on record: one receipt, decision deny, reason
    unknown_tool, so the owner sees that the agent tried."""
    from ..gate import Call

    return Call(gate, _Unlisted(name if name in REGISTRY.tools else "unknown"), token).receipt("deny", "unknown_tool")


def describe_call(name: str, args: dict | None) -> str:
    """The activity label for a call (it may quote a search query or a draft title; see scrub_label)."""
    return REGISTRY.label(name, args or {})


def scrub_label(label: str) -> str:
    """The content-free form of an activity label: what stays after Forget."""
    return REGISTRY.scrub(label)


__all__ = ["REGISTRY", "Tool", "dispatch", "listed_for", "refuse_unlisted", "describe_call", "scrub_label"]
