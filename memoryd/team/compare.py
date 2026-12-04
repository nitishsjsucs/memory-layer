"""Compare two workflow projections: which steps correspond, which exist on one side only, and the timing difference.

It runs on the reader's machine over projections only (never memory), and is deterministic: the same two projections
always give the same alignment. Steps are aligned in order (a step can only correspond to one step, and crossings are
not allowed), maximising the total similarity of the pairs, where a pair needs at least `threshold` similarity.
Similarity is token overlap (Dice) of the step name and of the whole step (name, description, procedure text);
pass `embed` (texts -> vectors, e.g. the local embedding model) to average it with cosine similarity.

The output is made for both readers: `rows` is the side-by-side table a console renders top to bottom, and every row
names step numbers (`n` in each projection) so an agent can cite "their step 3 has no counterpart in yours".
"""

from __future__ import annotations

import math
import re
from typing import Callable

STOPWORDS = frozenset("""a an and are as at be before by for from has have if in into is it its of on or that the then this
to was were when where which while with after all any each up out over your you their they them our we""".split())
THRESHOLD = 0.25
Embed = Callable[[list[str]], list[list[float]]]


def tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(w) < 2 or w in STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):  # refunds ~ refund
            w = w[:-1]
        out.add(w)
    return out


def dice(a: set[str], b: set[str]) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def step_text(s: dict) -> str:
    return " ".join([s.get("name") or "", s.get("description") or "", *(p.get("text") or "" for p in s.get("procedure") or [])])


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return max(0.0, sum(x * y for x, y in zip(a, b)) / (na * nb)) if na and nb else 0.0


def similarity_matrix(left: list[dict], right: list[dict], embed: Embed | None = None) -> list[list[float]]:
    ln, rn = [tokens(s.get("name") or "") for s in left], [tokens(s.get("name") or "") for s in right]
    la, ra = [tokens(step_text(s)) for s in left], [tokens(step_text(s)) for s in right]
    m = [[0.4 * dice(ln[i], rn[j]) + 0.6 * dice(la[i], ra[j]) for j in range(len(right))] for i in range(len(left))]
    if embed is not None and left and right:
        vecs = embed([step_text(s) for s in left] + [step_text(s) for s in right])
        lv, rv = vecs[:len(left)], vecs[len(left):]
        m = [[(m[i][j] + _cos(lv[i], rv[j])) / 2 for j in range(len(right))] for i in range(len(left))]
    return [[round(x, 4) for x in row] for row in m]  # rounded, so ties break the same way on every machine


def _minutes(t) -> float | None:
    v = (t or {}).get("average_minutes") if isinstance(t, dict) else None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _diff(a: float | None, b: float | None) -> dict | None:
    if a is None or b is None:
        return None
    return {"left_minutes": a, "right_minutes": b, "difference_minutes": round(b - a, 1)}


def align(left: dict, right: dict, *, embed: Embed | None = None, threshold: float = THRESHOLD,
          labels: tuple[str, str] = ("left", "right")) -> dict:
    """Align two workflow projections (`content["workflow"]` of a workflow item)."""
    ls, rs = list(left.get("steps") or []), list(right.get("steps") or [])
    sim = similarity_matrix(ls, rs, embed)
    n, m = len(ls), len(rs)
    # best[i][j]: the best total similarity aligning the first i left steps with the first j right steps
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            pair = best[i - 1][j - 1] + sim[i - 1][j - 1] if sim[i - 1][j - 1] >= threshold else -1.0
            best[i][j] = round(max(pair, best[i - 1][j], best[i][j - 1]), 4)
    rows: list[dict] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and sim[i - 1][j - 1] >= threshold and best[i][j] == round(best[i - 1][j - 1] + sim[i - 1][j - 1], 4):
            rows.append(("both", i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i > 0 and (j == 0 or best[i][j] == best[i - 1][j]):
            rows.append(("left_only", i - 1, None))
            i -= 1
        else:
            rows.append(("right_only", None, j - 1))
            j -= 1
    rows.reverse()

    def num(steps, k):
        return steps[k].get("n", k + 1)

    out_rows, both, left_only, right_only = [], [], [], []
    for status, a, b in rows:
        row = {"status": status, "left": num(ls, a) if a is not None else None, "right": num(rs, b) if b is not None else None,
               "left_name": ls[a].get("name") if a is not None else None, "right_name": rs[b].get("name") if b is not None else None}
        if status == "both":
            row["similarity"] = sim[a][b]
            t = _diff(_minutes(ls[a].get("timing")), _minutes(rs[b].get("timing")))
            if t:
                row["timing"] = t
            both.append({"left": row["left"], "right": row["right"], "similarity": sim[a][b]})
        elif status == "left_only":
            left_only.append(row["left"])
        else:
            right_only.append(row["right"])
        out_rows.append(row)
    timing = _diff(_minutes(left.get("timing")), _minutes(right.get("timing")))
    a_name, b_name = labels
    whose = lambda n: n if n.lower() in ("yours", "theirs") else f"{n}'s"  # "only in yours", "only in Nina Okafor's"
    parts = [f"{len(both)} step{'s' if len(both) != 1 else ''} in both", f"{len(left_only)} only in {whose(a_name)}",
             f"{len(right_only)} only in {whose(b_name)}"]
    if timing:
        d = timing["difference_minutes"]
        parts.append(f"{b_name} takes about {abs(d)} min {'more' if d > 0 else 'less'} per run" if d else "the same time per run")
    return {
        "method": "tokens+embedding" if embed is not None else "tokens", "threshold": threshold, "labels": {"left": a_name, "right": b_name},
        "left": {"title": left.get("title"), "steps": [{"n": num(ls, k), "name": s.get("name")} for k, s in enumerate(ls)],
                 "minutes": _minutes(left.get("timing"))},
        "right": {"title": right.get("title"), "steps": [{"n": num(rs, k), "name": s.get("name")} for k, s in enumerate(rs)],
                  "minutes": _minutes(right.get("timing"))},
        "rows": out_rows, "both": both, "left_only": left_only, "right_only": right_only, "timing": timing,
        "summary": "; ".join(parts) + ".",
    }


def overlap(a: dict, b: dict) -> float:
    """How alike two workflows are as jobs (overview, apps and step names): for matching a teammate's item to yours."""
    def bag(w):
        return tokens(" ".join([w.get("title") or "", w.get("description") or "", w.get("trigger") or "", w.get("outcome") or "",
                                *(w.get("apps") or []), *(s.get("name") or "" for s in w.get("steps") or [])]))
    return round(dice(bag(a), bag(b)), 4)
