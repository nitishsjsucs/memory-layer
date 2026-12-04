# Evaluation: the workflow verifier

memoryd saves a workflow only if every quote an agent cites appears, word for word after whitespace is normalised, in a moment that agent could read, at that second, in that app. This evaluation changes one quote or one citation at a time, the way a model that misremembers or invents would, and runs exactly the publish check on each copy (`normalize_workflow` with the Review agent's own `workflow_mapping` grant, then `validate_publication`). No model is involved.

Drafts: the 3 the Review agent published in the recorded run (fixtures/workflow_run/sample_week.json) on the sample week (83 moments): “Handle a customer refund request” (16 quotes, 35 bare citations), “Approve a new merchant for payouts” (11 quotes, 22 bare citations), “Ship an orbit-api release to production” (14 quotes, 25 bare citations). Seed 295; clock 2026-12-04T00:30:00Z (16:30 local on the recording's day, UTC offset -0800).

Outcomes: **refused** (nothing would be saved), **saved without it** (the check skipped the changed citation: bare citations that do not resolve are dropped, and a capture sequence that no longer lines up is dropped whole with a limitation note), **let through** (saved with the changed quote or citation in the record). Every case is also judged by an oracle written apart from the check (the scope rules' Python oracle and plain containment against the masked text): a let-through it cannot confirm would be a miss.

**Result: 860 mutated cases, 420 refused, 397 saved without the changed citation, 43 let through, 0 of them misses. Controls: 167 cases, 0 false refusals.**

## Quotes (procedure items and timing boundaries)

| Mutation | Cases | Refused | Saved without it | Let through | Why let through |
|---|---:|---:|---:|---:|---|
| Change one digit | 38 | 38 | 0 | 0 | – |
| Change one word | 41 | 41 | 0 | 0 | – |
| Swap two adjacent words | 41 | 41 | 0 | 0 | – |
| Drop a clause | 38 | 8 | 0 | 30 | 30 still in moment |
| Append an invented clause | 41 | 41 | 0 | 0 | – |
| A quote from another moment of the workflow | 41 | 41 | 0 | 0 | – |
| Restore a masked value | 5 | 5 | 0 | 0 | – |
| Move the time by 1 second | 41 | 41 | 0 | 0 | – |
| Move the time by 1 minute | 41 | 41 | 0 | 0 | – |
| Move the time by 1 day | 41 | 41 | 0 | 0 | – |
| Name a different app | 41 | 41 | 0 | 0 | – |
| Cite a moment outside access | 41 | 41 | 0 | 0 | – |

## Bare citations (stage evidence, capture sequence, workflow evidence: a time and an app, no quote)

| Mutation | Cases | Refused | Saved without it | Let through | Why let through |
|---|---:|---:|---:|---:|---|
| Move the time by 1 second | 82 | 0 | 82 | 0 | – |
| Move the time by 1 minute | 82 | 0 | 69 | 13 | 13 bare citation exists |
| Move the time by 1 day | 82 | 0 | 82 | 0 | – |
| Name a different app | 82 | 0 | 82 | 0 | – |
| Cite a moment outside access | 82 | 0 | 82 | 0 | – |

## Controls (must be saved, with the quote kept)

| Control | Cases | Saved | False refusals |
|---|---:|---:|---:|
| The draft as published | 3 | 3 | 0 |
| Double every space | 41 | 41 | 0 |
| Leading and trailing spaces | 41 | 41 | 0 |
| A tab for one space | 41 | 41 | 0 |
| A line break for one space | 41 | 41 | 0 |

## Notes

- Drop a clause: 6 cases dropped a middle clause, 6 of them refused; 32 dropped the first or last clause, which leaves a shorter quote that is still word for word in the moment (30 let through, 2 refused by another rule).
- Cite a moment outside access: each case names a real moment the Review agent's grant cannot see (audio, an app or site it does not allow, a denied window). 41 of 41 quote cases quote that moment's own text word for word and 82 of 82 bare citations name it exactly, so only scope stands in the way. Let through: 0.
- Restore a masked value: 5 cases, 5 of them restoring the true value from the stored moment (the agent only ever read the masked text); refused: 5.
- Refused although still true: Handle a customer refund request, `timingRuns[1].end`, Drop a clause (last clause of 2): “You”. Reason: Cite the source text supporting each timing boundary (12 to 1200 characters)
- Refused although still true: Handle a customer refund request, `timingRuns[3].end`, Drop a clause (last clause of 2): “You”. Reason: Cite the source text supporting each timing boundary (12 to 1200 characters)

## Every case let through

| Draft | Target | Mutation | Change | Now names | Why |
|---|---|---|---|---|---|
| Handle a customer refund request | `stages[0].procedure[0]` | Drop a clause | last clause of 3 | ax:32 | still in moment |
| Handle a customer refund request | `stages[0].procedure[1]` | Drop a clause | first clause of 5 | ax:33 | still in moment |
| Handle a customer refund request | `stages[2].procedure[0]` | Drop a clause | last clause of 3 | ax:36 | still in moment |
| Handle a customer refund request | `stages[3].procedure[0]` | Drop a clause | first clause of 3 | ax:37 | still in moment |
| Handle a customer refund request | `stages[3].procedure[1]` | Drop a clause | first clause of 2 | ax:38 | still in moment |
| Handle a customer refund request | `timingRuns[0].start` | Drop a clause | last clause of 2 | ax:20 | still in moment |
| Handle a customer refund request | `timingRuns[0].end` | Drop a clause | first clause of 2 | ax:25 | still in moment |
| Handle a customer refund request | `timingRuns[1].start` | Drop a clause | last clause of 2 | ax:32 | still in moment |
| Handle a customer refund request | `timingRuns[2].start` | Drop a clause | last clause of 2 | ax:54 | still in moment |
| Handle a customer refund request | `timingRuns[2].end` | Drop a clause | first clause of 2 | ax:59 | still in moment |
| Handle a customer refund request | `timingRuns[3].start` | Drop a clause | last clause of 2 | ax:72 | still in moment |
| Handle a customer refund request | `stages[0].evidence[1]` | Move the time by 1 minute | -1min | ax:32 | bare citation exists |
| Handle a customer refund request | `stages[0].evidence[2]` | Move the time by 1 minute | +1min | ax:21 | bare citation exists |
| Handle a customer refund request | `stages[0].evidence[3]` | Move the time by 1 minute | +1min | ax:22 | bare citation exists |
| Handle a customer refund request | `stages[1].evidence[0]` | Move the time by 1 minute | -1min | ax:21 | bare citation exists |
| Handle a customer refund request | `stages[1].evidence[1]` | Move the time by 1 minute | -1min | ax:33 | bare citation exists |
| Handle a customer refund request | `stages[1].evidence[3]` | Move the time by 1 minute | -1min | ax:55 | bare citation exists |
| Handle a customer refund request | `stages[2].evidence[1]` | Move the time by 1 minute | +1min | ax:24 | bare citation exists |
| Handle a customer refund request | `stages[2].evidence[2]` | Move the time by 1 minute | -1min | ax:56 | bare citation exists |
| Handle a customer refund request | `stages[2].evidence[3]` | Move the time by 1 minute | -1min | ax:74 | bare citation exists |
| Handle a customer refund request | `stages[3].evidence[0]` | Move the time by 1 minute | -1min | ax:36 | bare citation exists |
| Handle a customer refund request | `evidence[1]` | Move the time by 1 minute | +1min | ax:33 | bare citation exists |
| Approve a new merchant for payouts | `stages[0].procedure[0]` | Drop a clause | last clause of 5 | ax:60 | still in moment |
| Approve a new merchant for payouts | `stages[1].procedure[0]` | Drop a clause | first clause of 2 | ax:42 | still in moment |
| Approve a new merchant for payouts | `stages[1].procedure[1]` | Drop a clause | first clause of 2 | ax:61 | still in moment |
| Approve a new merchant for payouts | `stages[2].procedure[1]` | Drop a clause | last clause of 2 | ax:63 | still in moment |
| Approve a new merchant for payouts | `stages[3].procedure[0]` | Drop a clause | first clause of 2 | ax:64 | still in moment |
| Approve a new merchant for payouts | `stages[3].procedure[1]` | Drop a clause | last clause of 3 | ax:65 | still in moment |
| Approve a new merchant for payouts | `timingRuns[0].start` | Drop a clause | first clause of 5 | ax:41 | still in moment |
| Approve a new merchant for payouts | `timingRuns[0].end` | Drop a clause | first clause of 3 | ax:44 | still in moment |
| Approve a new merchant for payouts | `timingRuns[1].start` | Drop a clause | first clause of 5 | ax:68 | still in moment |
| Approve a new merchant for payouts | `timingRuns[1].end` | Drop a clause | first clause of 3 | ax:71 | still in moment |
| Approve a new merchant for payouts | `stages[1].evidence[1]` | Move the time by 1 minute | +1min | ax:62 | bare citation exists |
| Approve a new merchant for payouts | `stages[2].evidence[0]` | Move the time by 1 minute | -1min | ax:61 | bare citation exists |
| Ship an orbit-api release to production | `stages[0].procedure[0]` | Drop a clause | first clause of 2 | ax:45 | still in moment |
| Ship an orbit-api release to production | `stages[2].procedure[0]` | Drop a clause | last clause of 4 | ax:28 | still in moment |
| Ship an orbit-api release to production | `stages[2].procedure[1]` | Drop a clause | first clause of 3 | ax:47 | still in moment |
| Ship an orbit-api release to production | `stages[3].procedure[0]` | Drop a clause | last clause of 2 | ax:50 | still in moment |
| Ship an orbit-api release to production | `timingRuns[0].start` | Drop a clause | last clause of 2 | ax:26 | still in moment |
| Ship an orbit-api release to production | `timingRuns[0].end` | Drop a clause | last clause of 3 | ax:30 | still in moment |
| Ship an orbit-api release to production | `timingRuns[1].start` | Drop a clause | first clause of 2 | ax:45 | still in moment |
| Ship an orbit-api release to production | `timingRuns[2].start` | Drop a clause | last clause of 2 | ax:78 | still in moment |
| Ship an orbit-api release to production | `timingRuns[2].end` | Drop a clause | last clause of 3 | ax:82 | still in moment |

Why each kind is not a miss:

- **bare citation exists**: a citation without a quote now names another moment that exists and is in scope (the check proves existence and scope, not that the moment supports the step).
- **still in moment**: the changed quote is still word for word in the moment it cites.

## Limits

- This tests the text-match check on a synthetic week of an invented company, with three drafts from one recorded run. It does not test whether a workflow is correct, or whether a quote supports the claim it sits under: a true quote attached to the wrong step passes. Judging that is the Review agent's job.
- Bare citations (a time and an app, no quote) are checked for existence and scope only. A citation moved onto another readable moment is kept; one that names nothing is dropped silently, never refused.
- The mutations are one at a time and rule-written, not sampled from a model's real mistakes.

Reproduce: `uv run memoryd eval --verifier --out docs/eval` (`--seed 295` is the default). Every case, with the reference before the change and what changed, is in `docs/eval/verifier.json`.
