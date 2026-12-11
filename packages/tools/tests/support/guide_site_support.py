"""The installed guide's locator, neutralised for a test."""

from __future__ import annotations

from pathlib import Path

from swcraft_tools import guide_site

# ---------------------------------------------------------------------------
# The installed guide's locator, shared by test_guide_site.py and test_cli.py:
# one copy of the three-step neutralisation, so a change to the search order
# reaches both suites.
# ---------------------------------------------------------------------------


def make_guide_site(directory: Path) -> Path:
    """A directory that counts as a site: it exists and it holds an ``index.html``."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / guide_site.SITE_INDEX_NAME).write_text(
        "<html><body>guide</body></html>", encoding="utf-8", newline="\n"
    )
    return directory


def neutralise_guide_site_search(monkeypatch, tmp_path: Path) -> Path:
    """Point all three of :func:`~swcraft_tools.guide_site.site_root`'s steps at empty places.

    The search reads real process state -- an environment variable, the installed
    package, ``sys.executable`` -- so without this a suite answers differently on a
    machine where the guide happens to be rendered into the checkout. Returns
    *tmp_path*, so a caller can then furnish exactly the one step it is about.

    The two-step ``delenv`` is load-bearing: ``delenv(..., raising=False)`` on an absent key records no
    undo entry, so a test that then writes the key (``load_env_file()`` writes ``os.environ``) would
    leave it set for the session. ``setenv`` first always records one, so teardown restores the key.

    What this does not reach: it neutralises this one variable. Nothing here
    stops a test from setting some *other* variable the locator does not read,
    and no assertion in this file notices if one does.
    """
    monkeypatch.setenv(guide_site.GUIDE_SITE_ENV, "")
    monkeypatch.delenv(guide_site.GUIDE_SITE_ENV)

    package_root = tmp_path / "site-packages" / "swcraft_tools"
    package_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(guide_site, "resource_files", lambda package: package_root)

    interpreter = tmp_path / "venv" / "bin" / "python"
    interpreter.parent.mkdir(parents=True, exist_ok=True)
    interpreter.write_text("", encoding="utf-8", newline="\n")
    monkeypatch.setattr("sys.executable", str(interpreter))

    return tmp_path
