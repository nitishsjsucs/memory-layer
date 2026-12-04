"""The sandbox's sample assistant turn (memoryd dev only): the guided demo shows one answer without a model.

`ask_sample` starts one turn of the owner's assistant exactly as the panel's Ask does (service.py `ask`): the page
context is built and masked, the turn and its receipt are written before the run, and the `assistant` routine runs
through the routines board's `execute` with a token minted for its tools alone and revoked after. Two things differ,
and each is said where the owner sees it:
  - the driver is a script (`ScriptedDriver`, the one the team sample run uses), not Claude Code: it makes the reads
    listed in `fixtures/assistant_sample.json` through the gate with the run's own token (real decisions, real scope,
    one receipt each), then returns that fixture's answer, written by hand;
  - nothing is sent to a model, so the turn's first receipt says `sent_to_model: false` with reason `sample_turn`.
Everything else is as for a question asked in the panel: the assistant must be switched on (in its panel, after its
disclosure; the guided demo does that first, as the owner's press), and pause, the policy grant and the one routines
slot apply.
The turn is marked `sample` with the fixture's `made` (memoryd/samples.py), so the panel labels it a sample answer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..config import REPO_ROOT
from ..samples import sample as made_of

FIXTURE = REPO_ROOT / "fixtures" / "assistant_sample.json"
NOTE = "A sample turn: the answer was written by hand for the sandbox and nothing was sent to a model."


@dataclass
class Sample:
    """What makes a turn a sample: the scripted driver and how its fixture was made."""

    driver: object
    made: dict


def load(path: Path = FIXTURE) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("question"), str) or not isinstance(data.get("answer"), str):
        raise ValueError(f"{path.name} needs a question and an answer")
    return data


def ask_sample(rt, page: dict | None = None) -> dict:
    """Start the sample turn in a new conversation. Returns its ids, as Ask does; the answer arrives through events."""
    from ..team.sandbox import ScriptedDriver

    data = load()
    made = made_of(FIXTURE) or {"made": "by_hand", "model": None}
    driver = ScriptedDriver(rt.gate, data.get("calls") or [], data["answer"], {})
    out = rt.assistant.ask(data["question"], page, sample=Sample(driver, made))
    return {**out, "sample": made}
