"""OverHaust installable package.

Console script: ``overhaust`` → :func:`overhaust.cli.main`.

Remaining checkout assumptions (later sprint items, not changed here):

- The default SQLite path is still ``<project_root>/data/overhaust_memory.db``.
  ``packages.shared.config.project_root()`` walks two directories above
  ``config.py``. In a checkout that is the repository root. After a wheel
  install it is ``site-packages``. Relocating the database is S1-2.
- ``overhaust connect`` still treats that same directory as the project root
  it writes host files into (Cursor rules, Continue/Cline project files) and
  records it as ``OVERHAUST_ROOT``. Installing those files into the user's
  project is S1-5.
- When the checkout layout is present (``integrations/templates``,
  ``scripts/integrations``), those files win. A wheel with no checkout falls
  back to the copies shipped under this package.
"""

__version__ = "0.1.0a1"
