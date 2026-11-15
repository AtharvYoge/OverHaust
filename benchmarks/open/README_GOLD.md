# Writing gold for the open benchmark

Gold must be written by direct source inspection only.

No OverHaust retrieval may be run before gold is frozen.

Negative questions must have empty `primary_files` and `unavailable: true`.

Copy `gold_template.json` once per repository into that repository's `gold.json`. Every question uses the same fields. `questions.json` should carry the same `id`, `repo`, and `question` values, and nothing that depends on a retrieval run.

## Allowed values

`intent` is one of:

- `application_entry`
- `entry_effect`
- `symbol_definition`
- `execution_flow`
- `data_schema`
- `architecture_overview`
- `general_retrieval`
- `negative_or_unrecognized`

`expected_confidence` is one of `high`, `medium`, `low`, `unavailable`.

A negative question uses `intent: negative_or_unrecognized`, `expected_confidence: unavailable`, `unavailable: true`, and `primary_files: []`. `supporting_files` and `relevant_symbols` are empty unless the source itself shows why the capability is absent. `expected_answer` states that absence.

## What each field means

- `id` is stable, unique, and shared with `questions.json`.
- `repo` is the `name` from `repos.json`, such as `jekyll/jekyll`.
- `question` is the exact text a later run will send. Write it before looking at retrieval output.
- `primary_files` are the files a correct answer must land on, relative to the repository root at the pinned commit.
- `supporting_files` are files that help explain the answer and are not required for a hit.
- `relevant_symbols` are the symbol names a correct answer should mention.
- `expected_answer` is the short answer a person can check against the source.
- `rationale` says why those files and symbols are sufficient.
- `evidence` quotes the lines that justify the answer. `lines` is `[start, end]`, inclusive, from the pinned file. `snippet` is a short excerpt copied from those lines.
- `multi_file_essential` is true only when the answer is wrong without more than one file.
- `unavailable` is true only for a negative question.

## Before freeze

Read the pinned commit. Record paths that exist at that commit. Do not add a file because a search result suggested it. After every question is filled, hash `questions.json`, `gold.json`, and `repos.json` and fill `FREEZE_RECORD_TEMPLATE.md`. Retrieval starts only after that record exists.
