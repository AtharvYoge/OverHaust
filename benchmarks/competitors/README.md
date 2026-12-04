# Competitor comparison

This harness runs the frozen open-benchmark questions through other tools and saves their answers for later scoring. It does not score them yet.

The question list is `benchmarks/open/questions.json`. That file is frozen. Do not edit it for a competitor run. Gold stays in `benchmarks/open/gold.json`.

## Competitors

Start with these two. Add a row when another tool is ready.

| Name | How it is reached | Adapter |
| --- | --- | --- |
| supermemory.ai | Public HTTP `POST /ns/{namespace}/search` with `SUPERMEMORY_API_KEY` | `adapters/supermemory_adapter.py` |
| graphify | Local CLI `graphify query` (code-only extract, no API key) | `adapters/graphify_adapter.py` |
| _placeholder_ | Public or local interface only | `adapters/<name>_adapter.py` |
| _placeholder_ | Public or local interface only | `adapters/<name>_adapter.py` |

Each competitor is exercised only through its public or local interface. Do not copy private credentials into this directory, and do not call a private admin API.

## What a result must record

For every question, the raw JSON should include:

- the files returned, or the closest equivalent (symbols, nodes, or passages), in rank order
- any confidence or score the tool provided
- whether it abstained
- token or context size when the tool reports one

Missing values stay null. Do not invent a score or a token count.

## Running later

From the repository root, with the pinned repos already checked out under one directory and `SUPERMEMORY_API_KEY` set in the environment:

```bash
python benchmarks/competitors/run_template.py \
  --adapter supermemory \
  --questions benchmarks/open/questions.json \
  --repos-root /path/to/cloned/repos
```

A checkout is found as `<repos-root>/<owner>/<name>`, then `<repos-root>/<name>`. `--root shuding/nextra=/absolute/path/to/nextra` still overrides one repository. The script writes one JSON file per question under `benchmarks/competitors/results/<adapter>/`. It does not clone repositories, upload them, or contain an API key.

The same runner loads Graphify by name. Code-only query needs the `graphify` command and no key:

```bash
python benchmarks/competitors/run_template.py \
  --adapter graphify \
  --questions benchmarks/open/questions.json \
  --repos-root /path/to/cloned/repos
```

Those result files are local run output. They are not part of the frozen gold.
