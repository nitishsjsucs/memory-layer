"""Automate my work: Memory Layer's automation finder proposes one automation from the owner's reviewed workflows, and
an automation the owner approves becomes a routine that reads memory and hands back one result.

- proposal.py  what a proposal says, and the checks memoryd makes before the owner ever sees one (the workflow is
               reviewed and qualifies, its steps exist, its tools only read, every field fits)
- service.py   proposals, approved automations (routine files under <home>/routines/<id>/), their grants, their
               results, and what Forget, a new exclusion and retention take from all of them
- routes.py    the Control API (/v1/automations, and the sandbox's /v1/demo/automations/…)
- replay.py    the sample finder run and test run the sandbox replays (written by hand), so the guided demo needs no model

The finder is a built-in routine (memoryd/routines/builtin/automate/routine.md) that submits through one internal tool
(memoryd/tools/automate.py). Nothing it proposes exists until the owner approves it in the console.
"""

from .proposal import ProposalError
from .service import AutomationService

__all__ = ["AutomationService", "ProposalError"]
