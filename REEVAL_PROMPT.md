You are re-running the large-repo independent evaluation of OverHaust after the defect fixes.

Use the same protocol as Run 2:
- Isolated database only (new path, e.g. /home/box/overhaust-eval-20261114-reeval/eval.db)
- Same six large public repos and pinned commits as Run 2
- Same gold answers (do not modify gold)
- Same nine questions per repo
- OVERHAUST_EMBEDDINGS=0
- Record indexing, search, trace-code-flow, and get-context outputs
- Run the token-savings arm with gold_files supplied so gold coverage is reported

Source: use the newly pushed commit that contains the five fixes. Confirm the SHA before indexing.

Required output:
- New PDF brief (OverHaust_Evaluation_Brief_Reeval_YYYYMMDD.pdf)
- Side-by-side comparison vs Run 2 numbers (Recall@k, Hit@k, MRR, abstention rate, trace completion, confidence spread, gold-file coverage in token arm)
- Confirmation of isolation
- Raw data and metrics.json paths

Do not modify OverHaust source. Do not touch any previous evaluation databases.
