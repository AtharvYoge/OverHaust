#!/usr/bin/env python3
"""
Install OverHaust agent hook integrations.

Prefer the console script:

  overhaust connect cursor
  overhaust connect codex
  overhaust init
  overhaust doctor
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packages.integrations.install import hook_script_path, install_agent  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Install OverHaust agent integrations")
    parser.add_argument(
        "--agent",
        required=True,
        choices=["codex", "claude", "cursor", "continue", "cline", "all"],
        help="Target agent integration",
    )
    parser.add_argument(
        "--python",
        default=None,
        help="Python executable written into host config (default: this interpreter)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print paths only, do not write")
    parser.add_argument(
        "--project",
        default=None,
        help=(
            "project root for Cursor rules and hooks "
            "(default: git root from the working directory, else the working directory)"
        ),
    )
    args = parser.parse_args()

    project = None
    if args.agent in {"cursor", "all"}:
        from overhaust.project_commands import ProjectCommandError, resolve_root

        try:
            project = resolve_root(args.project)
        except ProjectCommandError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return exc.exit_code

    script = hook_script_path(ROOT)
    if not script.exists():
        print(f"ERROR: hook script missing: {script}", file=sys.stderr)
        return 1

    try:
        paths = install_agent(
            args.agent,
            root=ROOT,
            python=args.python,
            dry_run=args.dry_run,
            project=project,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for path in paths:
        if args.dry_run:
            print(f"would write {path}")
        else:
            print(f"Wrote: {path}")

    print(f"\nHook script: {script}")
    if args.agent in ("codex", "all"):
        print("\nCodex: UserPromptSubmit hook requires hook-definition trust.")
        print("  CLI:     trust via `/hooks`")
        print("  Desktop: Settings → Hooks → Trust OverHaust UserPromptSubmit")
        print("Next steps:")
        print("  1. overhaust init")
        print("  2. Trust the hook for your runtime (CLI /hooks or Desktop Settings)")
        print("  3. overhaust doctor --host codex")
        print(
            "If OverHaust fails, the hook returns empty additionalContext "
            "and Codex continues normally."
        )
    if args.agent in ("claude", "all"):
        print(
            "\nClaude Code: UserPromptSubmit hook merges into ~/.claude/settings.json "
            "without overwriting unrelated hooks (e.g. PreToolUse)."
        )
        print("Next steps:")
        print("  1. overhaust init")
        print("  2. overhaust doctor --host claude")
        print("  3. Start Claude Code in the indexed repository")
        print(
            "If OverHaust fails, the hook returns empty additionalContext "
            "and Claude Code continues normally."
        )
    if args.agent in ("cursor", "all"):
        print(
            "\nCursor: uses alwaysApply rule + MCP get_relevant_context. "
            "beforeSubmitPrompt is not a model-injection path. "
            "See docs/MCP_AGENT_INTEGRATION.md."
        )
        print("Next steps:")
        print("  1. overhaust init")
        print("  2. Reload MCP servers in Cursor (or restart Cursor)")
        print("  3. overhaust doctor --host cursor")
        print(
            "If OverHaust MCP is unavailable, the alwaysApply rule tells the "
            "Agent to continue with normal repo tools."
        )
    if args.agent in ("continue", "all"):
        print(
            "\nContinue: project `.continue/mcpServers/overhaust.yaml` + "
            "`.continue/rules/overhaust-context.md` (alwaysApply). "
            "Uses the same MCP get_relevant_context seam as Cursor."
        )
        print("Next steps:")
        print("  1. overhaust init")
        print("  2. Reload Continue / reopen the workspace")
        print("  3. overhaust doctor --host continue")
        print(
            "If OverHaust MCP is unavailable, the alwaysApply rule tells "
            "Continue to keep using normal tools."
        )
    if args.agent in ("cline", "all"):
        print(
            "\nCline: `.clinerules/hooks/UserPromptSubmit` → "
            "contextModification (NOT Codex additionalContext)."
        )
        print("Next steps:")
        print("  1. overhaust init")
        print("  2. Enable Hooks in Cline Feature Settings")
        print("  3. overhaust doctor --host cline")
        print(
            "Delivery of contextModification to the model depends on Cline "
            "version (see Cline #13554). Doctor does not prove live consumption."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
