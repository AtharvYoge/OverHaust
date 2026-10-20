"""Cursor host adapter — MCP + alwaysApply rule (not hook injection)."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from packages.integrations.host import (
    HostCapabilities,
    HostEnvironment,
    IntegrationResult,
    IntegrationStatus,
)
from packages.integrations.install import (
    assess_cursor_rule,
    command_is_executable,
    cursor_rule_path,
    ensure_cursor_mcp_editable,
    forget_cursor_project,
    install_cursor_hooks,
    install_cursor_mcp,
    install_cursor_rules,
    read_overhaust_mcp_entry,
    record_cursor_project,
    repo_root,
    resolve_cursor_project,
    uninstall_cursor,
)


class CursorAdapter:
    id = "cursor"
    product = "cursor"

    def detect(self) -> List[HostEnvironment]:
        home = Path.home()
        markers = [
            home / ".cursor" / "mcp.json",
            home / ".cursor" / "hooks.json",
            home / "Library" / "Application Support" / "Cursor",
            Path("/Applications/Cursor.app"),
        ]
        if not any(p.exists() for p in markers):
            return []
        return [
            HostEnvironment(
                product="cursor",
                runtime="desktop",
                version="",
                integration="mcp_always_apply_rule",
                details={"markers": [str(p) for p in markers if p.exists()]},
            )
        ]

    def capabilities(self, environment: Optional[HostEnvironment] = None) -> HostCapabilities:
        return HostCapabilities(
            prompt_hooks=False,
            context_injection=False,
            mcp=True,
            always_apply_rule=True,
            hook_trust_required=False,
        )

    def _project_dir(self, project: Optional[Path]) -> Path:
        """User project that owns Cursor rules and hooks.

        ``root`` passed to install is the package location (templates and
        PYTHONPATH). It is not where project files are written. Verify does
        not apply the home-directory guard; connect and disconnect do.
        """
        from overhaust.project_commands import resolve_root

        if project is not None and str(project).strip():
            return resolve_root(str(project))
        return resolve_root(None)

    def install(
        self,
        *,
        root=None,
        python: Optional[str] = None,
        dry_run: bool = False,
        project: Optional[Path] = None,
    ) -> List[str]:
        package = root or repo_root()
        destination = resolve_cursor_project(project)
        # Validate ~/.cursor/mcp.json before writing project files so a
        # malformed config is left byte-identical and nothing else is created.
        ensure_cursor_mcp_editable()
        written = [
            install_cursor_hooks(
                root=package, project=destination, python=python, dry_run=dry_run
            ),
            install_cursor_mcp(root=package, python=python, dry_run=dry_run),
            install_cursor_rules(root=package, project=destination, dry_run=dry_run),
        ]
        if not dry_run:
            record_cursor_project(destination)
        return written

    def uninstall(self, *, dry_run: bool = False, project: Optional[Path] = None) -> List[str]:
        """Remove the OverHaust MCP entry, project rule, and OverHaust hooks.

        With no project argument, the path recorded at connect time is used
        so disconnect works from another working directory. ``--project``
        overrides that record.
        """
        destination = resolve_cursor_project(project, use_recorded=True)
        removed = uninstall_cursor(project=destination, dry_run=dry_run)
        if not dry_run:
            forget_cursor_project(destination)
        return removed

    def verify(
        self,
        environment: Optional[HostEnvironment] = None,
        project: Optional[Path] = None,
    ) -> IntegrationStatus:
        home = Path.home()
        destination = self._project_dir(project)
        envs = self.detect()
        env = environment or (envs[0] if envs else HostEnvironment(
            product="cursor", runtime="desktop", integration="mcp_always_apply_rule",
        ))
        caps = self.capabilities(env)

        mcp_path = home / ".cursor" / "mcp.json"
        entry, mcp_error = read_overhaust_mcp_entry(mcp_path)
        command = entry.get("command") if isinstance(entry, dict) else ""
        command_ok = command_is_executable(command)
        mcp_ok = bool(entry) and command_ok and not mcp_error
        rule_path = cursor_rule_path(destination)
        rule_ok, rule_detail = assess_cursor_rule(destination)

        if not envs:
            result = IntegrationResult.NOT_DETECTED
            message = "Cursor host markers not found on this machine."
            actions = ["Install Cursor, then: overhaust connect cursor"]
        elif mcp_ok and rule_ok:
            result = IntegrationResult.READY
            message = "MCP command is executable and the project alwaysApply rule is installed."
            actions = []
        else:
            result = IntegrationResult.ACTION_REQUIRED
            missing = []
            if mcp_error:
                missing.append(mcp_error)
            elif not entry:
                missing.append("MCP overhaust server entry")
            elif not command_ok:
                shown = command if isinstance(command, str) and command else "(missing)"
                missing.append(f"MCP command is not an existing executable file: {shown}")
            if not rule_ok:
                missing.append(rule_detail)
            message = "Missing: " + "; ".join(missing)
            actions = ["overhaust connect cursor"]

        return IntegrationStatus(
            adapter_id=self.id,
            product="cursor",
            runtime=env.runtime,
            integration="mcp_always_apply_rule",
            result=result,
            configuration="FOUND" if (mcp_ok or rule_ok) else "MISSING",
            hook="N/A",
            trust="N/A",
            mcp="CONFIGURED" if mcp_ok else "MISSING",
            context_path="alwaysApply rule → MCP get_relevant_context(root_path) → invoke_context_request",
            message=message,
            actions=actions,
            environment=env,
            capabilities=caps,
            extras={
                "rule_present": rule_ok,
                "rule_path": str(rule_path),
                "mcp_path": str(mcp_path),
                "command": command if isinstance(command, str) else "",
                "command_executable": command_ok,
                "project": str(destination),
            },
        )
