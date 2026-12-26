# LongMemEval S retrieval-only pilot, frozen before labels are scored

Use the S SHA-256 in README.md only. Pilot the eight positions from the predeclared index rule, then repeat all 500 with the same code. Preserve failures and abstention rows. No tuning, inference, model calls, test selection by outcomes, or significance claim. One document per chronological session including all user and assistant messages. Lowercase alphanumeric runs of length 2–64 UTF-8 bytes. No stopword list. Dense proxy is 1024 signed FNV-1a hash buckets, log tf times smoothed idf, unit L2. It is not a trained embedding. Equal vectors resolve by earlier session order. Index max 150000 combined document, vector and token entries per history. On any failure retain zero retrieval credit. Use four arms with identical session histories plus a seed-only ablation.

1. Latest five sessions by history order.
2. D2 Index BM25 k1=1.2 b=.75. Return matching hits only.
3. D2 Index Euclidean distance on the hashed TF-IDF vectors.
4. D2 restart mixture, equal BM25 and vector rank channels capped at ten each with offset one. No links.
5. Same mixture with a directed top-three positive vector dot-product neighborhood per session. Break ties by earlier ordinal. D2 PPR restart .15, empirical tolerance 1e-11, 200 steps, 25000 items and 5 million work units, no approximate fallback. Return at most five positive-mass sessions.

Ignore dates for scoring except for the given chronological session order. Date-aware methods are separate future research. Compute session Recall@5, all-support success, MRR@5 and binary nDCG@5. Exclude abstention rows from retrieval metrics only. Retain the eight pilot rows in the full denominator, distinguish both populations, and compare the replay. Use no model reader or abstention metric. Use closed stdin-only worker per history with OS denial test on the actual source and a second pass of the pilot after scrambling evidence labels. Never output content, source IDs, questions, answers, or per-session rankings.
