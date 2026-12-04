"""The owner's assistant: a chat panel in the console where the owner asks about their own memory and workflows.

- service.py  one turn is one run of the `assistant` routine (routines/builtin/assistant/); proposals; Forget
- page.py     the page the owner has open, built by memoryd from its identity: scoped, masked, by reference
- store.py    the conversations under <home>/assistant/ (a registered store)
- routes.py   the Control API under /v1/assistant (docs/control-api.md, "The owner's assistant")

Its one write, refine_workflow, is declared in memoryd/tools/assistant.py; the workflow changes only on Apply.
"""

from .service import Assistant, Refused

__all__ = ["Assistant", "Refused"]
