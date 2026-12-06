"""agentic_app_bootstrap — bootstrap CLI for scaffolding mini-apps.

The ``agentic-app-bootstrap`` console script (declared in ``pyproject.toml``) wires up to
:mod:`agentic_app_bootstrap.cli`. Sub-modules under ``agentic_app_bootstrap.bootstrap`` land in
later tasks; this scaffold ships the Typer entry point, the Rich/JSON output
shim, and the v1 ``agent-context`` envelope stub so downstream tasks
have a stable surface to extend.
"""

__version__ = "0.1.0"
