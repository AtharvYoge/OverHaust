# Open OverHaust benchmark

This directory is the public open benchmark. Anyone can pin the same commits, write gold from the source, run retrieval later, and score the outputs with `score.py`.

Gold is frozen before any retrieval run. Indexing and retrieval do not belong in gold creation.

## Layout

- `repos.json` pins the eight public repositories.
- `gold_template.json` is the question schema.
- `README_GOLD.md` is the rule for writing gold.
- `score.py` scores a finished run. It reads local files only.
- `FREEZE_RECORD_TEMPLATE.md` is filled when gold is ready, before the first retrieval run.

Per-repository `questions.json` and `gold.json` files are added later, under this directory, after source inspection. They are not created by a search.

## How to add a repository

1. Pick a public project whose indexable tree is roughly 200 to 2,000 files.
2. Shallow-clone it and record the full commit SHA. Do not index it.
3. Count files with the indexer skip rules: the allowed text extensions, the skipped directories (`node_modules`, `.git`, `target`, `vendor`, `build`, `dist`, and the rest of that set), names that start with `.`, and files larger than 1 MB. Config names such as `Dockerfile` and `Makefile` count.
4. Append one object to `repos.json` with `name`, `url`, `pinned_commit`, `language`, `approximate_file_count`, and a one-sentence `why_chosen`.
5. Inspect that commit and write gold. Do not run OverHaust retrieval first.

`approximate_file_count` in the current file was counted that way from a depth-1 clone of each pinned commit.

## How to write gold

Follow `README_GOLD.md`. Use `gold_template.json` for every question. Read the pinned source and record paths, symbols, and line ranges from that commit.

Gold must be written by direct source inspection only. No OverHaust retrieval may be run before gold is frozen. Negative questions must have empty `primary_files` and `unavailable: true`.

When the questions are done, hash `questions.json`, `gold.json`, and `repos.json`, and fill `FREEZE_RECORD_TEMPLATE.md`. That record is the freeze. Retrieval starts after it.

## How to run the scorer

Place raw retrieval JSON in a results directory. Each record needs the question `id` and a `ranked_files` list in rank order. `paths` and `results` are also read. The competitor field `files` is not. Scoring those files needs a record in this schema, or a separate adapter that writes one. Include `intent` and `insufficient_evidence` when the run produced them. For the token-savings arm, also include `context_files`, `overhaust_tokens`, and `naive_tokens`.

```bash
python benchmarks/open/score.py --gold path/to/gold.json --results path/to/results
```

The scorer prints:

- Recall@1, Recall@3, and Recall@5. For each positive question these are the fraction of `primary_files` found in the top k paths. The reported value is the mean across positive questions.
- Hit@1 and Hit@3. A hit means at least one primary file appears in the top k. Hit@5 is included with them.
- MRR, the mean of `1 / rank` of the first primary file. A miss contributes 0.
- Correct abstention rate on questions with `unavailable: true`.
- False abstention rate on the other questions.
- Intent agreement across every gold question. A missing result does not agree.
- Gold-file coverage when any result has `context_files`. Coverage asks whether the first primary file is in that selected context.
- Token reduction only for positive questions whose first primary file is in `context_files`, and whose `naive_tokens` is greater than 0. The value is the mean of `(naive_tokens - overhaust_tokens) / naive_tokens`.

Path identity is `exact-v2`, and every report includes `match_method`. Normalization strips surrounding whitespace, turns backslashes into slashes, and removes leading `./` components. `.env` and `.github/workflows/test.yml` stay as written. `./src/app.py` matches `src/app.py`. `pkg/src/app.py`, `lib/app.py`, and `src/app.py.bak` do not match `src/app.py`. A path that is absolute or contains `..` matches nothing.

`suffix-v1` is the earlier directory-suffix rule after that same safe normalization, so `pkg/src/app.py` still matches `src/app.py`. It does not match `../src/app.py` or `/repo/src/app.py` to `src/app.py`. Pass `--match suffix-v1` for that method.

`suffix-v1-legacy` reproduces the previous `lstrip("./")` scorer. That version could treat `../src/app.py` as `src/app.py`. It exists so an old run can be reproduced and labeled. Do not use it for new scores, and do not compare reports that name different `match_method` values.

The script does not contact the network. It does not turn an absolute filesystem path into a repository path.

## Stage A preparation

`prepare.py` checks this frozen dataset and writes a run manifest. It does not index a repository, clone a missing checkout, or answer the questions.

```bash
python benchmarks/open/prepare.py --dry-run --output-dir /tmp/overhaust-open-out --db-dir /tmp/overhaust-open-dbs --repos-root /path/to/checkouts
python benchmarks/open/prepare.py --prepare --output-dir /tmp/overhaust-open-out --db-dir /tmp/overhaust-open-dbs --repos-root /path/to/checkouts
```

`--db-dir` must be a new directory. Output and database directories that overlap this repository, the frozen dataset, or `~/.overhaust` are rejected. A missing checkout is reported and is not cloned. A present checkout must be at the pinned commit, and its `origin` must match the `url` in `repos.json`. The manifest records `exact-v2`, embeddings off, the pinned commits, and one planned SQLite path per repository. Question results, when a later stage writes them, go in `results/` as `ranked_files` plus `context_files`. Gold text is not part of the retrieval query.

## Current repositories

| Name | Language | Files | Commit |
| --- | --- | ---: | --- |
| shuding/nextra | TypeScript (Next.js) | 434 | `d6e80e1dd627b781429a6ee989b15ebba688c8ea` |
| Textualize/textual | Python | 1318 | `5e5b7ef58b8c5572c13a3ff9027d756623661495` |
| pocketbase/pocketbase | Go | 733 | `7f2773ec234b62d0b80ca47c508397cb3d0da3ea` |
| clap-rs/clap | Rust | 429 | `ec93e71255c0b833a34f50662a3fdb22f53f6ded` |
| dropwizard/dropwizard | Java | 1155 | `7beac64d3b59abc5d0235452e44677499b5cdbb4` |
| App-vNext/Polly | C# | 874 | `3bac1c877ac5b94f0c09cbf4efe4c15fafce639d` |
| felangel/bloc | Dart | 947 | `b9be1e252ee24ffbe9f2fb629edc7624b2cfbf05` |
| jekyll/jekyll | Ruby | 449 | `97c3bdc822df9d5bea4c269b29a28de5a5e29d70` |
