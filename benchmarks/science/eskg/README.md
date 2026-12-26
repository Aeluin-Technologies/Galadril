# ESKG retrieval evidence

**The tested walk lost recall on LongMemEval S.** Across 470 answerable histories it recovered 61.09% of relevant sessions in the first five on average. BM25 recovered 91.32%. Even without graph propagation, the mixed seeds trailed BM25. Keep the lexical arm as a control. These probes cannot establish that trained semantic seeds, different graph construction or other workloads would behave the same way.

## What ran

The [frozen protocol](frozen.md) covers an eight-history pilot and the complete cleaned [LongMemEval S](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f) release. The pilot takes the eight lowest SHA-256 digests of the UTF-8 string `pilot-v1/` followed by the zero-based decimal array position. No tuning followed the pilot. The [pilot](pilot.txt) and [full run](full.txt) share the same commitment to the pilot inputs and outputs. All 500 histories ran, including 30 abstention cases excluded from retrieval scores. The four metrics use the mean per answerable question. Reciprocal rank is zero for no relevant hit by five. nDCG uses binary gain and log₂(rank+1) discount. One document represents a session occurrence.

| Released order | Recall@5 | All supports@5 | MRR@5 | nDCG@5 |
| --- | ---: | ---: | ---: | ---: |
| Last five sessions | .137376 | .057447 | .104184 | .092913 |
| Native BM25 | .913191 | .829787 | .906418 | .881074 |
| Hashed TF-IDF | .748688 | .648936 | .742589 | .698490 |
| Mixed seeds | .868262 | .787234 | .868652 | .831094 |
| Mixed seeds and directed walk | .610851 | .514894 | .487411 | .494345 |

The walk improved recall over BM25 on 41 questions, tied on 232 and lost on 197. Against the same seeds without propagation it improved 59, tied 227 and lost 184. The graph links sessions using positive dot product in a signed lexical feature space. Hash collisions and topical hubs are possible explanations to investigate. This experiment does not identify a cause.

This local regression shares one in-memory index between read-only arms in each worker. The vector arm is a lexical proxy. The [registered evaluation](../../ESKG.md) requires trained embeddings, isolated method stores, the full comparison protocol and additional acceptance measures. No reader, generated answer, citation, abstention performance, M split, V2, latency qualification or superiority claim is included. Times combine process startup, indexing and all arms. The 47.262 ms median in the first run varied on replay.

### Time sensitivity

The [grader audit](audit.txt) found 38–62 sessions per history. Calendar days never decrease. Within-day times are nonmonotone in 211 histories and later than the question in 76. In 44 histories at least one annotated support is later than the question. Thirteen histories repeat a non-evidence session identifier with identical content. The frozen run retains these occurrences and follows supplied order. It cannot certify strict historical retrieval.

The [exploratory comparison](sensitivity.txt) sorts by local timestamp with stable input-order ties. A second arm also removes sessions strictly later than the question. Both preserve the original support denominator. The first attempt stopped on a history with zero eligible sessions. The completed run returns five empty lists in that case. No cut was chosen for better scores.

Sorted Recall@5 remained .913191 for BM25 and .610851 for the walk. With the strict timestamp cutoff these fell to .852624 and .566170 respectively. This tests a different information set and retains credit lost to unavailable supports.

### Source and process isolation

The coordinator checks the exact digest before decoding. It sends a session count, whitespace-normalized contents in order, and question text. Dates affect the exploratory ordering only. Neither roles, original identifiers, annotation flags, answers nor categories are sent. The native process builds the index before reading the query line. Each launch uses a fresh macOS sandbox profile denying reads of the grader directory, writes, network operations and child creation. Each worker must observe a permission error opening the real dataset before reading stdin. The grader repeats the eight pilot queries with labels scrambled and compares both payload and returned bytes. An unavailable sandbox stops the run. This tests the local boundary for an audited worker. It is not a general confinement proof for hostile code.

### Independent fixture checks

The [HotpotQA results](hotpot.txt) use the existing [40-question distractor fixture](../../../tests/e2e/fixtures/HOTPOTQA.md), derived from HotpotQA by Yang et al., CC BY-SA 4.0. Sort ten paragraphs by title, seed from cached cosine order and add one symmetric unit link per ordered pair where a full case-folded title occurs with word boundaries in another paragraph including its title. Reciprocal mentions give parallel links. The 189 pairs leave four graphs empty. Use inverse rank with offset one and all candidates, restart .15. All 400 native scores matched the [independent HippoRAG kernel](../../../third_party/hipporag/PROVENANCE.json) with identical ordering and maximum absolute difference 4.12e-13. This checks PRPACK with identical seeds and links. It does not evaluate upstream extraction.

Native and dense Recall@5 both reached .8875 with .775 joint support recovery. The walk gained .125 recall on 20 bridge questions and lost .125 on 20 comparisons. The existing reranked hybrid reached .9875 recall. The [retail comparison](retail.txt) uses 32 questions over 24 passages from the [existing fixture](../../../tests/e2e/fixtures/RETRIEVAL.md). The native arm connects all same-customer passage pairs using source metadata, with the same rank-based reset over all passages. Recall@5 was .593750 against .317708 dense, .822917 official and .843750 official with ESKG links. The hosted adapter consumes cached features including recognized facts absent from this native projection. Aggregate results do not distinguish individual dense fallbacks.

Both fixture coordinators have access to grading data. Numeric probe requests contain only ranks and edge indices. Neither fixture uses the private LongMemEval worker boundary. These are exploratory known regressions with no blind-test, full-corpus or service qualification claim.

## Replay

Run from this directory on macOS with rustc 1.99.0, uv, the existing Scribe Python environment including Pydantic v2, igraph 0.11.8 and NumPy 2.5.4. Set PYTHON to that environment's interpreter if outside the repository virtualenv. Use a fresh private directory outside the checkout. The download is the only network step. The runner uses offline dependencies. Keep the data private, without hard links, and avoid simultaneous builds and measurements in one directory.

```sh
umask 077
export ESKG_EVAL_DIR="$(mktemp -d)"
mkdir "$ESKG_EVAL_DIR/grader"
shasum -a 256 -c replay.sha256
./replay.sh build
./replay.sh hotpot
./replay.sh retail
curl -fsSL --max-filesize 277383467 https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_s_cleaned.json -o "$ESKG_EVAL_DIR/grader/longmemeval_s_cleaned.json"
./replay.sh audit
./replay.sh pilot
./replay.sh full
./replay.sh sensitivity
```

The S checksum is `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`. The [registered protocol](../../ESKG.md) pins the three fixture digests. HotpotQA logs the original revision and tree IDs. The packaged scripts replayed on Galadril `07cf63b9954ffda0461a4d8c08800c0dff68c9c1` with the same associative and core trees. The public, data-free synthetic checks are available at `//benchmarks/science/eskg:test_measure`. Private corpus runs are separate from CI.
