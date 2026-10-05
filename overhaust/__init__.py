"""OverHaust installable package.

Console script: ``overhaust`` → :func:`overhaust.cli.main`.

The default SQLite database is resolved by
``packages.shared.config.get_db_path``: ``OVERHAUST_DB_PATH`` if set,
otherwise an existing ``<checkout>/data/overhaust_memory.db`` used in place
(not copied), otherwise a user data directory
(``$XDG_DATA_HOME/overhaust/overhaust_memory.db`` or
``~/.local/share/overhaust/overhaust_memory.db`` on Linux,
``~/.overhaust/overhaust_memory.db`` on macOS).

Remaining checkout assumptions (later sprint items, not changed here):

- ``overhaust connect`` still treats the directory above this package as the
  project root it writes host files into (Cursor rules, Continue/Cline
  project files) and records it as ``OVERHAUST_ROOT``. In a checkout that is
  the repository root. After a wheel install it is ``site-packages``.
  Installing those files into the user's project is S1-5.
- When the checkout layout is present (``integrations/templates``,
  ``scripts/integrations``), those files win. A wheel with no checkout falls
  back to the copies shipped under this package.
"""

__version__ = "0.1.0a1"
