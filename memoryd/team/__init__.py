"""Team spaces: learning from each other and shared project context, without a server and without monitoring.

See docs/team.md for the design. `TeamService` (rt.team) is the entry point; the modules below it are:
  crypto      the signed, sealed item format (cryptography's primitives, arranged)
  identity    the member's keys and self-signed card
  space       the folder layout, and what a reader accepts from it
  library     the local copies agents and the console read
  projection  what a share contains: blocks, edits, masking, the exact preview
  compare     the local, deterministic step alignment of two workflow projections
"""

from .service import NOTICE, TeamError, TeamService

__all__ = ["NOTICE", "TeamError", "TeamService"]
