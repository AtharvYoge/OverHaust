"""OverHaust installable package.

Console script: ``overhaust`` → :func:`overhaust.cli.main`.

The default SQLite database is resolved by
``packages.shared.config.get_db_path``: ``OVERHAUST_DB_PATH`` if set,
otherwise an existing ``<checkout>/data/overhaust_memory.db`` used in place
(not copied), otherwise a user data directory
(``$XDG_DATA_HOME/overhaust/overhaust_memory.db`` or
``~/.local/share/overhaust/overhaust_memory.db`` on Linux,
``~/.overhaust/overhaust_memory.db`` on macOS).

``overhaust connect cursor`` writes Cursor rules and project hooks into the
user's project (``--project``, or the git root from the working directory)
and records that path under ``~/.overhaust``. The home directory and paths
inside ``~/.cursor`` are refused. ``PYTHONPATH`` and ``OVERHAUST_ROOT`` in
``~/.cursor/mcp.json`` stay on the package directory so the server can import
after a wheel install. Cursor ignores ``cwd`` in that file; the project rule
tells the agent to pass ``root_path``.

When the checkout layout is present (``integrations/templates``,
``scripts/integrations``), those files win. A wheel with no checkout falls
back to the copies shipped under this package. Continue and Cline project
files still follow the directory above this package.
"""

__version__ = "0.1.0a1"
