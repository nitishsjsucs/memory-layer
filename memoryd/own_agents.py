"""Memory Layer's own agents, told apart from the owner's outside agents by one rule.

memoryd registers its own agents (the routines in routines/builtin/, and each approved automation) as ordinary
clients, so every read they make passes the same gate, scope, masking and receipts as any agent's. They are reserved
ids: every client id that starts with one of PREFIXES. The console counts "your agents" without them, and an outside
agent can never be connected under a reserved id (it would take over the internal agent's token). A new internal agent
takes an id under one of these prefixes, or adds its own prefix here; nothing else needs to change.

Receipts of the owner's own actions (Forget, drafting a skill) carry the client id OWNER, which is not an agent either.
"""

from __future__ import annotations

# workflow_  the four workflow agents
# ml_        every other agent of Memory Layer's own: the owner's assistant, automation, skill learning, the team agents
PREFIXES: tuple[str, ...] = ("workflow_", "ml_")
OWNER = "owner"


def is_own(client_id: str | None) -> bool:
    """True for Memory Layer's own agents (reserved ids)."""
    return bool(client_id) and client_id.startswith(PREFIXES)


def is_reserved(client_id: str | None) -> bool:
    """Ids an outside agent may not be connected under: the internal agents' and the owner's."""
    return is_own(client_id) or client_id == OWNER


def kind(client_id: str | None) -> str:
    """`memory_layer` (an internal agent), `owner` (the owner's own action) or `agent` (an outside agent)."""
    if client_id == OWNER:
        return "owner"
    return "memory_layer" if is_own(client_id) else "agent"


def sql_kind(kind_: str, column: str = "client_id") -> tuple[str, list]:
    """A WHERE condition (and its parameters) selecting receipts of one kind by their client id column."""
    own = " OR ".join(f"substr({column}, 1, {len(p)}) = ?" for p in PREFIXES) or "0"
    if kind_ == "owner":
        return f"{column} = ?", [OWNER]
    if kind_ == "memory_layer":
        return f"({own})", list(PREFIXES)
    if kind_ == "agent":
        return f"({column} != ? AND NOT ({own}))", [OWNER, *PREFIXES]
    raise ValueError("who must be agent, memory_layer or owner")
