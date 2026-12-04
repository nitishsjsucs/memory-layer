"""The owner's choice of which frames illustrate a workflow's steps, and in what order: identities only, never pixels.

A step's frames are the frames of its verified evidence (memoryd picks them; no agent ever sees a frame, see
memoryd/frames.py). The owner may reorder and hide them. That choice is stored on the workflow record as

    "frameLayout": {"order": ["ax:12", "frame:40", ...], "hidden": ["ax:31", ...]}

keyed by moment reference rather than by step, so it survives the agents renaming, reordering or rewriting steps: a
frame keeps its place and its hidden flag wherever it is cited. A step shows its frames sorted by their position in
`order` (frames not in it follow, in evidence order), minus `hidden`.

It is the owner's, like userEdits: an agent's republish carries it over unchanged (catalog.reconcile). It is
presentation, not content: it changes no review status, and it is never part of what an agent, a model or a team
share reads (agent_view, release.py, drafting.source_map and team/projection.py list their fields explicitly).
When moments leave memory (Forget, a new exclusion, retention) every reference that no longer resolves is dropped from
it, in the record, its saved versions and the backup (catalog._remove).
"""

from __future__ import annotations

from typing import Callable

from ..capture import frame_id_of

KEY = "frameLayout"
MAX_REFS = 500


class LayoutError(ValueError):
    pass


def frame_refs(w: dict) -> set[str]:
    """The references a workflow's steps can show a frame for: screen moments among each step's live evidence."""
    return {e["ref"] for s in w.get("stages") or [] for e in s.get("evidence") or []
            if not e.get("expired") and frame_id_of(e.get("ref")) is not None}


def layout_refs(w: dict) -> set[str]:
    layout = w.get(KEY) or {}
    return {r for k in ("order", "hidden") for r in layout.get(k) or [] if isinstance(r, str)}


def clean(value, allowed: set[str]) -> dict | None:
    """The layout as the owner sent it, kept only for frames this workflow's steps cite now (a reference that went
    meanwhile is dropped, not refused). None, or an empty layout, clears it."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"order", "hidden"}:
        raise LayoutError("frame_layout must be {\"order\": [references], \"hidden\": [references]}")
    out: dict[str, list[str]] = {}
    for k in ("order", "hidden"):
        refs = value.get(k) or []
        if not isinstance(refs, list) or len(refs) > MAX_REFS or not all(isinstance(r, str) for r in refs):
            raise LayoutError(f"frame_layout.{k} must be a list of at most {MAX_REFS} references")
        out[k] = list(dict.fromkeys(r for r in refs if r in allowed))
    return out if out["order"] or out["hidden"] else None


def prune(w: dict, keep: Callable[[str], bool]) -> bool:
    """Drop the references `keep` rejects (they no longer resolve). Returns whether the layout changed."""
    layout = w.get(KEY)
    if not layout:
        return False
    nxt = {k: [r for r in layout.get(k) or [] if keep(r)] for k in ("order", "hidden")}
    if nxt == {k: list(layout.get(k) or []) for k in ("order", "hidden")}:
        return False
    if nxt["order"] or nxt["hidden"]:
        w[KEY] = nxt
    else:
        w.pop(KEY, None)
    return True
