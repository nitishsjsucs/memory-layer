"""The README's lists that name code: they must match the code, so the README cannot drift from what agents see."""

from __future__ import annotations

import re
from pathlib import Path

from memoryd.tools import REGISTRY

README = Path(__file__).resolve().parents[1] / "README.md"


def _section(text: str, title: str) -> str:
    start = text.index(f"\n## {title}\n")
    end = text.find("\n## ", start + 1)
    return text[start:end if end != -1 else None]


def test_the_readme_lists_exactly_the_tools_an_outside_agent_can_call():
    section = _section(README.read_text(), "What agents can call")
    listed = re.findall(r"^- `([a-z_]+)\(", section, flags=re.M)
    outside = [t.name for t in REGISTRY.tools.values() if t.callers is None]
    assert len(listed) == len(set(listed)), "a tool is listed twice"
    assert sorted(listed) == sorted(outside), "README.md's tool list and memoryd/tools/ disagree"


def test_the_readme_names_every_internal_tool_with_its_routine():
    section = _section(README.read_text(), "Memory Layer's own agents")
    internal = [t.name for t in REGISTRY.tools.values() if t.callers is not None]
    missing = [n for n in internal if f"`{n}`" not in section]
    assert not missing, f"README.md does not say which routine uses {missing}"


def test_the_readme_lists_every_built_in_routine():
    builtin = Path(__file__).resolve().parents[1] / "memoryd" / "routines" / "builtin"
    section = _section(README.read_text(), "Memory Layer's own agents")
    ids = sorted(p.name for p in builtin.iterdir() if (p / "routine.md").exists())
    # the four workflow agents share one row: `workflow-discover`, `-deepen`, `-review`, `-maintain`
    named = [i for i in ids
             if f"`{i}`" in section or (i.startswith("workflow-") and f"`-{i.removeprefix('workflow-')}`" in section)]
    assert named == ids, f"README.md does not list {sorted(set(ids) - set(named))}"
