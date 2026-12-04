# Teams: learning from each other, and shared context for agents

Status (4 Dec 2026): T0 and T1 are built on `next`: the item format, spaces, the library, sharing with an exact
preview, comparison, the suggestion agent, shared project context (projects, notes, the project agent's drafts,
`team_context` and the team part of `get_context`), the Team and Projects screens, and sample teammates in the sandbox
and the guided demo. T2 is not built. This document keeps the design as it was decided; the implementation notes
below say where the code went its own way.

## Two goals

1. **Learn from each other.** One member's reviewed workflow helps another member do the same job better: see how a
   teammate does it, compare it with your own, adopt the parts that are better.
2. **Shared project context.** Each member's agents can use what teammates chose to publish about a shared project
   (how the team does things, decisions, status, handoffs), so an agent working for one person knows what the team
   knows.

## What stays true

The five promises in `docs/build-notes.md` hold across a team. For sharing they mean:

- **Only the owner sends.** Nothing leaves a machine except an item its owner previewed and pressed Share on. There
  is no setting that uploads activity, and no way for anyone else to pull from a member's memory.
- **A share is a projection, never the object.** What is shared is a new text artifact built from a workflow, skill
  or note: chosen block by block, editable, masked, and shown to the owner as the exact bytes that will leave.
  Memory itself (moments, excerpts, screenshots, window titles, audio) is never part of it. Verified quotes are off
  by default.
- **A teammate's agent can never search your memory.** It can only read what you published. There is no remote read,
  so there is nothing to audit remotely; each side's receipts cover its own side: you get a receipt when you share,
  and a receipt whenever one of your agents reads team content.
- **Learning, not monitoring.** No roles, no admin view, no activity feed, no last-seen, no rankings. Timing numbers
  leave only if the sharer ticks them. A comparison between your workflow and a teammate's runs on your machine and
  is shown only to you.
- **Unsharing is honest about its limit.** Withdrawing an item makes every Memory Layer delete its copy. It cannot
  erase a copy a teammate made outside Memory Layer, and the console says so before the first share.

## The model

### A team space is a folder

No Memory Layer server exists. A team space is a folder every member's machine can reach: a git repository, a synced
drive, a network share. memoryd reads and writes files in it and never syncs it itself.

```
team.json                               the space: {format, id, name, created}
members/<member_id>.json                one self-signed card per member
items/<member_id>/<item_id>.json        that member's items (only they write here)
withdrawn/<member_id>/<item_id>.json    that member's withdrawals
```

Each member writes only under their own id, so two members never edit the same file and any sync tool merges cleanly.

### Members: keys and pins

On first use memoryd creates the member's identity in `<home>/team/identity.json` (0600): an Ed25519 key for signing
and an X25519 key for sealing. `member_id` is the first 16 bytes of SHA-256 of the signing public key, in hex. The
card `{format, member_id, name, sign_pub, seal_pub, created, sig}` is signed with the member's own key.

Access to the folder does not make someone a member. Each owner **pins** the members they accept, after seeing the
name and key fingerprint. Items from unpinned members are ignored. There is no admin: every member decides for
themselves whom they trust, and every member can share their own work.

### Items: signed, and sealed for the roster

```
{
  "format": 1,
  "header": {"space", "id", "version", "kind", "author", "created"},
  "body":   {"alg": "chacha20poly1305", "nonce", "ciphertext", "commit"},
  "keys":   {"<member_id>": {"epk", "nonce", "wrapped"}, ...},
  "sig":    Ed25519 over canonical({"header", "body"})
}
```

- The body's plaintext is the canonical JSON of the item. It is encrypted with a random 32-byte content key, with the
  canonical header as associated data, so a body cannot be moved under another header.
- `commit` is the body's commitment to its content key: HMAC-SHA256 keyed by the content key over the bytes
  `memory-layer team key commitment` followed by the canonical header. It is inside the signature. ChaCha20-Poly1305
  alone is not key-committing, so without it a malicious pinned author could make one item open differently for
  different readers (two keys that both decrypt one ciphertext, a different one wrapped for each). A reader checks the
  commitment after unwrapping its key and before decrypting, so every reader who opens an item opens the same bytes.
- The content key is wrapped once per recipient (the author plus every member the author has pinned): X25519 between
  a fresh ephemeral key and the recipient's `seal_pub`, HKDF-SHA256 (salt = SHA-256 of the canonical header; info =
  `memory-layer team item key` followed by the raw 32-byte ephemeral public key and the raw 32-byte recipient
  `seal_pub`, so a wrap is bound to both ends), then ChaCha20-Poly1305.
- `keys` is outside the signature, so when the author pins a new member memoryd re-wraps the author's existing items
  for the new roster without re-signing. When the author unpins someone, later items are not wrapped for them (what
  they already read cannot be taken back; the console says so).
- Canonical JSON is `sort_keys`, compact separators, UTF-8.
- The header carries no content: no title, no project name. Whoever hosts the folder learns who shared how many items
  and when, and nothing else.

A reader accepts an item only if: the author is pinned, the signature verifies, a wrap for the reader opens, the key
it holds is the one the body commits to, the body decrypts under that header, and the `id`, `author` and `version` inside the body match the header. A reader never
goes back to a lower version of an item it has seen, and a withdrawal it has seen is permanent, so someone with write
access to the folder cannot roll an item back or undo a withdrawal.

Withdrawals are signed headers with `kind: "withdrawal"` and no body.

### Kinds of item

| Kind | What it is | On arrival |
|---|---|---|
| `workflow` | A projection of a reviewed workflow: overview, steps with their procedure text, variable names, variations and handoffs. Off by default and ticked by the sharer: verified quotes (masked), timing, variable example values, open questions. Marked "verified against the author's memory by text match, not execution-tested". | Appears in the team library. Never enters the reader's own catalog. |
| `skill` | A skill draft's text. | Arrives as a draft, not installed, marked with its author. Updates keep the reader's installed or not-installed choice. An edited copy is detached and stops updating. |
| `note` | A short project note: a decision, a status, or a handoff. Belongs to a project. A newer status from the same author replaces the older one. | Readable by the reader's agents under the team purpose. |
| `standard` | A team standard for one job, drafted from several members' workflows, with each step attributed. | Appears in the library. Later phase. |
| `withdrawal` | Removes one of the author's items. | Every copy is deleted. |

### On the reader's machine

`memoryd` scans each joined space, verifies and opens new items, and keeps the accepted copies in
`<home>/team/library/` (0600). Agents and the console read only those local copies. Team content is treated like
memory when it is released: quoted as data, never as instructions, and masked again under the reading agent's grant.

### What the sharer keeps

`<home>/team/shared.json` records every item the owner shared: which space, which workflow or note it came from, its
hash, and the timestamps of the evidence the source cited when it was shared. This store is registered for Forget:
forgetting a time range withdraws every shared item whose source cited that range, and the Forget dialog lists them
first.

## Feature 1: learning from each other

1. **Share.** From a reviewed workflow: choose blocks, edit the preview, read the privacy note, press Share. One
   receipt (`share`, owner action) records the item id, the space, the size, and, if quotes were included, their
   references.
2. **Library.** Teammates' workflows, grouped by job. A teammate's workflow is matched to one of yours by its
   overview, apps and step names (token overlap first, the local embedding model when it is loaded).
3. **Compare.** Side by side: steps you both do, steps only they do, steps only you do, and the timing difference
   when both sides have timing. Computed locally and deterministically.
4. **Suggestions.** One of Memory Layer's own agents (its own client, purpose `team_learning`) reads your workflow
   through the gate and the teammate's item, and proposes at most three things you could adopt. The model plans and
   memoryd checks: each suggestion must name a step of the teammate's item and quote a sentence that is really in it,
   or it is dropped.
5. **Adopt.** One press adds the suggestion to your workflow as an owner note ("adopted from Shilpa's 'Handle a
   refund': check the refund policy before issuing"), which the Maintain agent folds in on its next cycle; or keeps
   the teammate's skill as a draft. Optionally the adopter tells the author their method helped (a `note` of kind
   `adopted`, itself a share the adopter presses).
6. **Team standard** (later). Any member can have the agent draft one standard for a job from every member's shared
   version, with each step attributed, and publish it after review.

## Feature 2: shared project context

- **Projects.** An owner defines a project locally: a name and a scope (apps, sites, repository or window patterns,
  keywords). The scope limits what a project agent may read. Project definitions are local; only the project's name
  travels, inside sealed items.
- **Notes.** A member publishes short notes to a project: a decision ("we chose X because Y"), a status (done, in
  progress, next, blocked), or a handoff for a named teammate. A member can write one by hand, or ask Memory Layer's
  project agent (purpose `team_digest`, limited to the project's scope) to draft one. A drafted note's bullets each
  cite moments, which memoryd checks; the citations stay on the author's machine so the author can open what each
  bullet is based on. A draft is never published without the owner's press, unless the owner turned on "publish
  without asking" for that one project (not built: see "Implementation notes (Feature 2)" below).
- **For agents.** A tool `team_context(purpose, project?, q?, kinds?, member?, limit?)` returns teammates' published
  items and your own, each attributed to its author with its date. It reads only the local library, needs the
  `team_context` purpose (requestable like any other), and leaves a receipt listing item ids and authors. The
  one-call `get_context(task)` includes team content when the agent's access covers it.
- **What an agent can then answer:** "How does our team ship a release?" (the team's reviewed workflow, not only
  yours). "What did Shilpa decide about retries?" (her decision note). "Pick up Yashwanth's refund queue" (his
  handoff). "Is anyone already on this?" (the latest statuses).

## What we deliberately do not build

Search over a teammate's captured data. An organisation-wide archive. Admin or manager roles. Device last-seen,
capture coverage, or any activity roll-up. Rankings or leaderboards. Timing shared by default. Automatic publishing.
Keys carried in invite links.

## Threats and limits, stated plainly

- A pinned teammate's machine can be compromised and publish hostile text. Agents treat team content as data, and the
  console shows the author on everything.
- Whoever can write to the folder can delete files or add junk. Deleted items stay in each reader's library until
  their author withdraws them; junk fails verification and is ignored.
- A member who was unpinned keeps what they already read.
- The folder's host sees who shared how many items and when.
- A space kept in git retains withdrawn ciphertext in its history. A withdrawal deletes the file, but every earlier
  commit still holds it, sealed for whoever was on the roster then; only rewriting the repository's history removes it.

## Phases

- **T0, foundations (`memoryd/team/`, no console, no agents). Built:** identity and cards; the signed, sealed item
  format; spaces (create, join, pin, publish, withdraw, scan); the local library; projections of a workflow, a skill
  draft and a note with masking and an exact preview; local comparison of two workflow projections; the sharer's
  record and its Forget rule; a `memoryd team` command; receipts for share and withdraw.
- **T1 (after the tool registry and the agent runner). Built:** the `team_context` tool and purposes; the suggestion
  agent (`team-learn`) and the project agent (`team-digest`); the console's Team and Projects screens, share dialog
  and compare view; `get_context` integration; sample teammates in the sandbox and their place in the guided demo
  (the chapters "Learn from a teammate" and "What the team knows", docs/demo-runbook.md).
- **T2. Not built:** team standards, the "adopted" signal, shared automations (arriving switched off).

## Implementation notes (T0)

Code: `memoryd/team/` (`crypto`, `identity`, `space`, `library`, `projection`, `compare`, `service`); `rt.team` is the
`TeamService`; `memoryd team …` drives it on a data folder (`--home`). Decisions the design left open:

- **Encoding.** Bytes are standard base64 with padding. Space and item ids are random 32-hex ids. A withdrawal signs
  canonical `{"header"}`. Nonces are 12 random bytes. The key wrap's ChaCha20-Poly1305 has no associated data: its key
  is already bound to the header (HKDF salt) and to both ends of the exchange (HKDF info: label, ephemeral public key,
  recipient seal key).
- **Key commitment.** `body.commit` (see the item format) is checked with a constant-time comparison after the wrap
  opens and before the body is decrypted; a mismatch is rejected as `bad_key`. The author's own re-wrap for a new
  roster checks it too, so only the committed key is ever passed on. The body has exactly four fields; one without
  `commit` is rejected as `bad_body`. Limits: 256 KiB of sealed
  plaintext per item; the reader reads at most 1 MiB per item file and 16 KiB per card or withdrawal.
- **Fingerprint.** The member id (which covers the signing key) in eight groups of four hex characters. The card's
  signature binds the seal key and name to it.
- **Pins hold the card.** Items are verified and sealed with the pinned card's keys. A member who signs a new card is
  reported as `card_changed` and stays on the old card until the owner pins again (which re-wraps existing items).
- **Wraps always equal the author plus their current pins.** Pinning adds wraps to existing items; unpinning also
  removes the unpinned member's wraps from existing items (copies already taken stay readable). Before passing a
  content key on, the author checks that it opens the signed body (anyone can plant a wrap for a public seal key).
- **Reader order.** Place and shape, pinned author, signature, version, this member's wrap, the key commitment, body
  under its header,
  body `id`/`author`/`version`/`kind` equal to the header's (type-strict), content shape. `seen` is the highest version
  with a valid signature; anything lower is a rollback. A different copy of an accepted version is a conflict.
  A withdrawal only removes, so it is honoured from any valid card for that id and remembered for good, pinned or
  not. Unpinning a member deletes their items from the library.
- **Updates.** Sharing the same workflow (or skill) to the same space again publishes the next version of the same
  item; so does a status note for the same project. Decisions and handoffs are new items each time.
- **Projection.** Blocks follow the design's table; edits are given per block in the shape the preview shows. A quote
  stays only next to the unedited detail it was verified for; quotes and timing cannot be edited, only turned off.
  Timing is minutes per run computed from the runs' boundaries (never the timestamps or run summaries). Variables
  are the owner's (never the agents' suggestions): names by default; with the example-values block on, one example
  value per variable, masked, whose moment is listed on the share receipt like a quote. A skill draft is shared only if its
  workflow is reviewed, without the local "Memory Layer source" section. Archived workflows are not shared. The
  projection reads the catalog's owner record (`rt.catalog.owner_record`), so a quote whose moment has left the index
  is not there to share; the citations kept for Forget come from the stored record. Every projected string (the
  agents' prose, quotes, the sharer's edits, notes) loses URL credentials, query values and fragments through
  `ingest.clean_url`, the function ingest stores URLs with, and the preview counts those as `URL`.
- **Forget and exclusions.** `shared.json` keeps each item's cited timestamps and moment references. Forget withdraws
  items citing the range; a new exclusion withdraws items citing a purged moment; expiry keeps the item and stops
  tracking the expired references. The catalog's Forget and exclusions also scrub agent prose that repeats a removed
  moment without citing it, so the team store (registered after the workflows and index stores) also withdraws every
  item whose source workflow the catalog marked after it was shared (`textRemoved` or `evidenceDeleted` dated at or
  after the item's last share). A withdrawal that cannot reach the folder leaves a pending entry (space and item id
  only) that the next scan or share writes.
- **A source that changes after it was shared.** If the owner's workflow stops being what was shared (an agent rewrote
  it and its review was reset, the owner marked it not reviewed, edited it, reviewed it again, or archived it), the
  shared copy is left as it is: it stays at the version the owner reviewed and shared, for every reader (a later pin
  re-wraps that same version). `shared()` and `memoryd team shared` mark it "changed since you shared it" with the
  reason, worked out from the catalog each time rather than stored. Nothing new is published until the owner reviews
  the workflow and shares it again (share refuses a workflow that is not reviewed). Forget and exclusions still
  withdraw it, as above.
- **One writer at a time.** Every operation that writes the team state (identity, spaces, pins, share, withdraw, scan,
  Forget, reconcile) holds an exclusive `fcntl` lock on `<home>/team/.lock` (empty, 0600) as well as the process's
  own lock, so a running memoryd and the `memoryd team` command on the same data folder never interleave. A writer
  waits up to 30 seconds and then gives up with a 409 ("try again"); a Forget that gives up reports the team store's
  error on its receipt, and running it again withdraws the items.
- **The command.** `pin`, `share` and `withdraw` ask before acting unless `--yes` is given; end of input (or Ctrl-C)
  at the prompt is a no, with one line on stderr.
- **Receipts and events.** `team_share`, `team_withdraw` (reason `owner_withdraw`, `owner_forget`, `excluded`, or
  `evidence_deleted` when a retention pass found a source moment deleted rather than expired) and
  `team_pin` (when a pin lets a new member open existing items). Event kind `team` with `change` = `library`,
  `roster` or `shared`.
- **Space folder modes.** Files 0644 and new folders 0755 (an existing folder keeps its mode), so teammates can read
  them on a network share; everything under `<home>/team/` is 0600/0700.
- **Limits.** A git-backed space keeps withdrawn ciphertext in its history (see the limits above). The private keys
  in `identity.json` are protected by its file mode, like the rest of the data folder.

## Implementation notes (T1: learning from each other)

Code: `memoryd/team/api.py` (the Team screen's routes, registered by `control.py`), `memoryd/team/learning.py` (the
suggestion store and the run binding), `memoryd/tools/team_learning.py` (the agent's two internal tools),
`memoryd/routines/builtin/team-learn/routine.md` (the agent), `memoryd/team/sandbox.py` (the sandbox's teammates) and
the console's `views/team/`. Routes: [control-api.md](control-api.md), "Team". Decisions the design left open:

- **The suggestion agent is a routine.** `team-learn`: client `ml_team_learn`, purpose `team_learning` (granted only to
  it, never requestable by another agent), model Haiku, off by default and `manual`, so it runs only when the owner
  presses "Suggest what I could adopt" on a comparison. Its tools are `get_workflow` (the owner's workflow, through the
  gate, shaped by its own grant like any agent's) and two internal tools no other agent is ever listed or allowed:
  `team_item` and `team_suggest`. Its run token is minted for those three and revoked when the run ends.
- **One pair per run.** The owner's press names one workflow and one teammate's item. The routine's driver is wrapped
  (`BoundDriver`) so the run's token is bound to that pair, in memory only, from the first call to the last; the tools
  refuse any other token or item (`not_this_run`). The kickoff names the two ids and nothing else.
- **The teammate's text goes through `gate.Release`.** `team_item` releases the item string by string with the agent's
  own masking and budget, marks the answer as quoted data (never instructions), and writes one receipt whose
  `released` names `team:<item id>@v<version>` and its size, never the text. Verified quotes in the item and timing
  boundaries are not released; timing is the item's average minutes and run count, and only when its author shared it.
- **The model proposes, memoryd checks.** `team_suggest` takes one suggestion at a time. It is kept only if the
  teammate's step exists and contains the quote word for word (after Unicode normalisation, straight quotes and
  dashes, spacing, case, and sentence punctuation at the ends), the quote is 12 to 300 characters, the owner's step
  exists when one is named (left out for a step that would be new), `what` is at most 200 characters, `why` at most
  300 and two sentences, and the run has fewer than three. Otherwise the agent is told why, in plain words, and the
  run's record lists the drop with the step number only. Kept and dropped each leave one receipt
  (`suggestion_kept`, `suggestion_dropped`) without text.
- **Asking again replaces.** Starting a pair again deletes that pair's earlier suggestions the owner had not adopted.
- **Adopt** appends `Adopted from <author>'s "<title>": <what>` to the owner's notes on the workflow through the
  catalog's correction path (`catalog.correct`, which also sets `needsWorkflowReview` and `correctedAt`, as the
  console's Correct does); nothing is shared and the review status is unchanged. **Dismiss** deletes the suggestion.
  **Keep as a draft** records a teammate's skill id and when; nothing is installed.
- **What removes suggestions.** Every scan and unpin reconciles the store with the library: an item that left
  (withdrawn, unpinned) takes its suggestions, runs and kept mark with it, and an updated item keeps a suggestion only
  if the quote is still in its step. Forget of a range deletes every suggestion on a workflow citing the range; a new
  exclusion every one citing a purged moment; retention every one whose own step's evidence expired (the whole
  workflow's, for a new step); all three also delete those whose workflow the catalog scrubbed after they were made.
- **Reads change nothing.** No GET route (nor the preview) writes a file, a receipt or an event; a suggestion whose
  item left the library before the next scan is hidden, not deleted, until that scan.
- **Library matches.** A teammate's workflow is "the same job" as one of yours at token overlap 0.3 or more; a skill
  when half of its name and description words appear in one of your workflows' title, description and step names.
  Only your reviewed, current workflows are matched.
- **The sandbox.** `memoryd dev` creates the team once (`<home>/sandbox-team/sample.json`): Nina Okafor and Tomas Reyes
  with real identities and homes of their own, a space in `<home>/team-space`, the owner (Jordan Avery) joined and
  everyone pinned, and their items shared through the real preview and confirm path. `fixtures/team_suggest_run.json`
  is a hand-written run (not captured from a model) replayed through a scripted driver with the run's own token.

## Implementation notes (Feature 2: shared project context)

Code: `memoryd/team/projects.py` (definitions and the scope rule), `memoryd/team/digest.py` (drafts and the run
binding), `memoryd/team/projects_api.py` (routes), `memoryd/tools/team_digest.py` (the project agent's two internal
tools), `memoryd/tools/team_context.py` (`team_context` and the `get_context` team part),
`memoryd/routines/builtin/team-digest/routine.md` (the agent) and the console's `views/projects/`. Routes:
[control-api.md](control-api.md), "Projects". Decisions the design left open:

- **A project is a name and a two-part rule.** Where (apps or sites; screen and input moments only) and what (window
  patterns or keywords); a moment belongs when it passes both, and an empty half passes everything. The same rule
  exists in Python (`covers`) and SQL (`clause`, reason `outside_project`), held equal by a test. Definitions live in
  `<home>/team/projects.json`, a store of its own (`projects`, the owner's words, no memory content). A teammate's note
  joins your project by name, case aside; names teammates use that none of yours has are listed, one press to add.
- **A grant says it includes team content with one field, `team_items: <n>`** (0 to 20, default 0). Team items are
  masked with the grant's own redaction, released whole or not at all, charged to its `max_chars` and capped by both
  `team_items` and `max_items`. Look-back limits memory, not team items. The `team_context` purpose is a grant of team
  content alone (no sources, 5 items, 3,000 characters), requestable with consent; adding `team_items` to any other
  grant extends it, and its scope lines say so. `get_context` includes a `team` part only for such a grant.
- **The project agent is a routine.** `team-digest`: client `ml_team_digest`, purpose `team_digest` (never requestable),
  Haiku, off by default, `manual`; it runs only when the owner presses "Ask for a draft" on one project, after a
  first-use disclosure. Its grant is the workflow agents' sources, apps, sites and deny globs over 7 days, 20 items and
  8,000 characters per read. Its run token is minted for `project_moments` and `project_draft` only, so it has no
  general read tool; the run's token is bound to the chosen project in memory for the run's length (`BoundDigest`).
- **The model proposes, memoryd checks.** `project_draft` keeps a bullet only if every citation resolves through the
  catalog's `Resolver`, narrowed to the project (`ProjectResolver.sees`). A bullet with one bad citation is dropped
  whole; the agent is told which citation and why, the run's record keeps the bullet number and reason only. Out of
  scope and nonexistent citations get the same reason, so the agent learns nothing about what lies outside. At most 3
  submissions; the first draft kept is final; 5 drafts kept per project.
- **Nothing is published by the agent.** A draft is shared only through the ordinary preview and Share. "Publish
  without asking" is not built: it would publish model-written words the owner has not read, which cannot be explained
  in one sentence as safe, so every note leaves only by the owner's press.
- **Citations stay home, and Forget reaches through them.** A note shared from a draft (`draft` in the source) keeps
  the draft's cited moments in the sharer's record, never in the item; Forget of a range containing one, or an
  exclusion that removes one, withdraws the note. Retention keeps it, as it keeps a shared workflow (retention ends
  verbatim memory, not what the owner chose to publish). Forget, exclusions and retention all remove draft bullets
  citing a moment that went, and a draft with none left; lines the owner added cite nothing and stay.
- **Statuses replace.** A member's status for a project is one item: sharing a newer one publishes the next version,
  and the screen shows each member's latest. Handoffs addressed to the owner (full or first name) are listed for them.
- **Reads change nothing,** and no route or tool reads a moment on behalf of a team item. The Projects screen shows
  which outside agents can read team content and through what, with a link to the Agents screen.
- **The sandbox.** `memoryd dev` adds the owner's "Refunds policy" project, Nina's status and Tomas's handoff once
  (`<home>/sandbox-team/projects.json` marks it), and four triggers (a teammate's decision arrives, a sample draft run,
  sharing the newest draft, an outside agent asking `team_context`). `fixtures/team_digest_run.json` is a hand-written
  run (not captured from a model); its fourth bullet cites a moment outside the project and is dropped.
