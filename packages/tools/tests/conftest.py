"""The packages/tools/ test suite's conftest: its fixtures and hooks are the ``tools_plugin`` module's.

They live in a plugin module rather than here because other test roots (``scripts/tests`` among them) load the
same fixtures and hooks, and a uniquely named module is loaded by name where a second ``conftest.py`` could not be.
"""

pytest_plugins = ["tools_plugin"]
