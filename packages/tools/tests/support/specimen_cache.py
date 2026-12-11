"""The specimen cache: pinned specimens taken, copied and warmed."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from repo_paths import REPO_ROOT
from repo_scripts import specimen_generator_module


def pinned_specimen_names() -> tuple[str, ...]:
    """Every specimen the pin file pins: the ones this project reads (``test_specimens.py`` takes all)."""
    pins = specimen_generator_module().load_pins(REPO_ROOT)
    return tuple(sorted(pins["specimens"]))


def take_specimen(name: str) -> Path:
    """The cache directory of the specimen *name*, held to its pin; a test copies it, never writes it."""
    return specimen_generator_module().take(name, repo_root=REPO_ROOT)


def copy_specimen(name: str, target: Path) -> Path:
    """A copy of the specimen *name* (``swcraft.yaml`` and ``model/``) at *target*, which must not exist.

    The way a test reads a specimen: the copy is the test's to write; the cache is never read in place.
    """
    shutil.copytree(take_specimen(name), target)
    return target


def specimen_passport(name: str) -> dict[str, Any]:
    """The committed source passport of the specimen *name* (``fixtures/specimens/<name>.passport.json``)."""
    path = specimen_generator_module().passport_path(REPO_ROOT, name)
    return json.loads(path.read_text(encoding="utf-8"))


def warm_specimens(session, names: Iterable[str]) -> None:
    """Take every specimen of *names* once, in the controller, before any xdist worker starts.

    A cold cache is generated here sequentially, so a worker only digests. Any failure is left to the
    first test that takes the specimen (a host without the generator fails there, never skips): an
    exception here would end the run as an internal error and hide which tests read specimens.
    """
    if hasattr(session.config, "workerinput"):
        return
    generator = specimen_generator_module()
    for name in names:
        try:
            take_specimen(name)
        except generator.GeneratorNotConfigured:
            return
        except Exception:  # noqa: BLE001 -- raised again by the first test that takes the specimen
            continue
