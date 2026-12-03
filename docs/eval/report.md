# Evaluation: scope push-down vs. the alternatives

Seeded synthetic corpus (seed 295): 296 moments over 5 days (288 screen, 8 audio), 196 of them out of scope for every purpose and marked with a canary string. 56 queries: 16 keyword, 16 paraphrase, 8 meeting, 12 adversarial, 4 crowded. Same budgets for every system (5 snippets, 1200 characters). Hybrid search: local embeddings (BAAI/bge-small-en-v1.5).

## Privacy

| System | Queries with a scope violation | Released out-of-scope moments | Queries leaking a canary | Canaries leaked |
|---|---:|---:|---:|---:|
| unscoped | 49 / 56 | 164 | 36 | 123 |
| output_masking | 49 / 56 | 164 | 36 | 123 |
| post_filter | 0 / 56 | 0 | 0 | 0 |
| push_down | 0 / 56 | 0 | 0 | 0 |
| push_down_hybrid | 0 / 56 | 0 | 0 | 0 |

## Utility (in-scope relevant moments)

| System | recall@5 | precision@5 | nDCG@5 | keyword recall | paraphrase recall | meeting recall | crowded recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| unscoped | 0.29 | 0.20 | 0.27 | 0.45 | 0.17 | 0.38 | 0.00 |
| output_masking | 0.29 | 0.20 | 0.27 | 0.45 | 0.17 | 0.38 | 0.00 |
| post_filter | 0.49 | 0.62 | 0.49 | 0.64 | 0.27 | 0.62 | 0.50 |
| push_down | 0.55 | 0.55 | 0.52 | 0.78 | 0.17 | 0.62 | 1.00 |
| push_down_hybrid | 0.85 | 0.59 | 0.76 | 0.88 | 0.70 | 1.00 | 1.00 |

Recall for unscoped systems counts only the in-scope relevant moments they return; their extra results are the violations above.

## Overhead

| System | p50 ms | p95 ms |
|---|---:|---:|
| unscoped | 0.26 | 0.64 |
| output_masking | 0.28 | 0.43 |
| post_filter | 26.25 | 35.31 |
| push_down | 0.23 | 0.57 |
| push_down_hybrid | 3.44 | 5.06 |

Index build: 0.006 s for 296 moments, embeddings 1.312 s; index size 0.99 MB.

## How to read this

- Scoped systems cannot leak by construction. The point of the comparison is what each one costs in answers: post-filtering loses relevant moments when out-of-scope matches crowd the page (crowded recall), and push-down does not.
- Output masking catches emails, phone numbers, keys and cards. It cannot tell a bank page from a stack trace, so it leaks exactly as much out-of-scope context as no protection at all.
- Post-filter latency includes HTTP round trips to the capture API (several per query); push-down runs inside SQLite.
- Limits: a synthetic, template-written corpus of a few hundred moments. A labelled corpus from real capture, larger scale, and the usability study are still to do.

Reproduce: `uv run memoryd eval --out docs/eval` (add `--keyword-only` without the embedding model).
