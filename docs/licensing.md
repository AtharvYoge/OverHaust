# Licensing

Your first project is free.

Additional projects need Pro ($5/month).

You will see an upgrade link inside Cursor / Claude Code / Codex.

The evaluation build stores workspace access and expiry locally in `~/.overhaust/entitlements.json`. It does not store card details. Signed payment verification and subscription activation are pending, so checkout links do not establish a paid entitlement in this build.

## What you will see

The first folder you use is recorded as the free project. Context, search, and traces work there as usual.

A second folder, or a second git remote, comes back with this message instead of search results or an index:

```text
OverHaust free plan covers 1 project. This is a new project.

Upgrade to Pro ($5/month):
https://overhaust.dev/checkout?project=PROJECT_ID
```

If that folder was already covered and Pro has run out, the message says the subscription has expired and still includes the same checkout link:

```text
Your OverHaust Pro subscription has expired.

Upgrade to Pro ($5/month):
https://overhaust.dev/checkout?project=PROJECT_ID
```

In Cursor that text is the `get_relevant_context` tool result. In Claude Code and Codex it is injected into the prompt. Nothing is opened for you.

## Development activation and expiry

`overhaust activate` writes an operator-supplied local expiry for development. The file is user-editable and unsigned. Commercial readiness requires a verified subscription activation mechanism and a defined offline verification and expiry policy. A malformed expiry is treated as inactive. Unreadable or malformed entitlement JSON falls back to empty local state, which is another limitation for commercial enforcement.

Use `overhaust status` for current workspace access and `overhaust projects` for recorded project states. The free workspace stays free regardless of Pro expiry. A workspace previously covered by Pro can be marked expired. A workspace that has never been covered is blocked.
