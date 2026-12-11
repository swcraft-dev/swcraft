"""The conftest of the tests under ``scripts/tests/``: the ``tools`` suite's fixtures, hooks and options.

These tests use the ``tools`` suite's fixtures and options, so its plugin module is loaded by name; this file is
the root's initial conftest, which is what lets the plugin register options.
"""

pytest_plugins = ["tools_plugin"]
