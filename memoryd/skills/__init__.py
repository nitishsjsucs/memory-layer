"""Skill learning: a routine watches how the owner works and, when it sees the same method on two separate days,
drafts one small reusable skill for the owner's agents. The owner decides whether to install it.

- rules.py    what memoryd requires of a proposed skill (form, sizes, nothing private or occasion-specific)
- store.py    learned drafts and dismissed names under <home>/skills/ (a registered store), and the learner's state
- service.py  the learner's inventory and save checks, the owner's Skills screen, Forget
- replay.py   a scripted learner run (the sandbox's sample run, written by hand, and tests): no model
- routes.py   the Control API routes of the Skills screen

The learner itself is declared in memoryd/routines/builtin/skill-learner/routine.md; its two tools are in
memoryd/tools/skills.py.
"""

from .service import CLIENT, PURPOSE, ROUTINE, SkillLearning

__all__ = ["SkillLearning", "CLIENT", "PURPOSE", "ROUTINE"]
