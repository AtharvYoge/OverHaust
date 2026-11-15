# Licensing

Your first project is free.

Additional projects need Pro ($5/month).

You will see an upgrade link inside Cursor / Claude Code / Codex.

Run `overhaust activate` after payment.

OverHaust keeps this decision on your machine. The entitlements file is `~/.overhaust/entitlements.json`. It stores the free project id, a Pro expiry, and the projects it has seen. It does not store a card number or a payment token. The only thing that leaves your machine is the checkout link you choose to open.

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

## After you pay

```bash
overhaust activate --until 2027-01-01T00:00:00Z
```

You can also run `overhaust activate` in a terminal and paste the expiry. Pro then covers every project until that time.

```bash
overhaust status
overhaust projects
```

`status` shows the free project, whether Pro is active, and whether the folder you are in is allowed. `projects` lists each known project as `free`, `pro`, `blocked`, or `expired`. The free project stays `free` while Pro is active. A project that was covered only by Pro becomes `expired` after that date. A project that was never covered is `blocked`.
