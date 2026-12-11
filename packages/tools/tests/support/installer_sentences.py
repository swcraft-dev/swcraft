"""The workstation installer's transcript sentences, as the vector the extension's classifier is tested on.

``vscode_extension/src/toolchainInstall.ts`` reads the installer's transcript for two things: whether SWCraft's
own extension went in, and whether the ``export PATH=…`` line was printed. This module runs ``install.py``'s own
functions and renders what they print or refuse with as ``vscode_extension/src/fixtures/installer/sentences.json``,
in three groups: the sentences that say SWCraft's extension was not installed, the ``PATH`` line, and the
sentences that must read as neither. The Python suite holds the committed file to the derivation byte for byte,
and the extension's suite runs its classifier over each group. For these sentences, neither language reads the
other's source.

Run ``.venv/bin/python packages/tools/tests/support/installer_sentences.py`` to rewrite the fixture; never
hand-edit it.

What it does not reach: a sentence the installer prints that is not derived here (the step labels, the progress
lines, ``main``'s closing lines and the other refusals are held by the extension's own transcript tests), the
Windows ``PATH`` step, which prints nothing, and the inputs other than the ones named below.
"""

from __future__ import annotations

import functools
import json
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from repo_paths import REPO_ROOT
from workstation_install_support import INSTALL, LINUX_MEMBERS, WINDOWS_MEMBERS, posix_plan, windows_plan

FIXTURE = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "installer" / "sentences.json"

#: The ``.vsix`` every derived ``code`` step names.
VSIX = "/a/swcraft-vscode.vsix"

#: ``install.py``'s ``Step``: the installer is loaded by path at run time, so its class has no static name here.
Step = Any


def _no_code_step(kind: str) -> Step:
    return INSTALL.Step(kind, path=VSIX, target="example.ext")


def _code_step(kind: str, probe: tuple[str, ...] = ()) -> Step:
    return INSTALL.Step(kind, argv=("code", VSIX), path=VSIX, target="example.ext", probe=probe)


def _not_started(argv: object) -> NoReturn:
    raise INSTALL.InstallError("gone")


def _said(step_function: Callable[..., None], step: Step, run: Callable[..., int], *rest: object) -> str:
    """Return what one step printed, or the refusal it raised."""
    echoed: list[str] = []
    try:
        step_function(step, run, echoed.append, *rest)
    except INSTALL.InstallError as error:
        echoed.append(str(error))
    return "\n".join(echoed)


def _outcomes(name: str, step_function: Callable[..., None], kind: str) -> dict[str, str]:
    """Return one step's three ``code`` outcomes: none found, not started, a non-zero exit."""
    return {
        f"{name}-code-not-found": _said(step_function, _no_code_step(kind), lambda argv: 0),
        f"{name}-code-not-started": _said(step_function, _code_step(kind), _not_started),
        f"{name}-code-failed": _said(step_function, _code_step(kind), lambda argv: 1),
    }


def _below_floor() -> str:
    """Return the ``vsix`` step's refusal for a host below the pack's floor."""
    with tempfile.TemporaryDirectory() as scratch:
        package = Path(scratch) / "swcraft-vscode.vsix"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(INSTALL.VSIX_MANIFEST_MEMBER, json.dumps({"engines": {"vscode": "^1.110.0"}}))
        step = INSTALL.Step("vsix", argv=("code", str(package)), path=str(package), probe=("code", "--version"))
        floor = functools.partial(INSTALL.engine_floor_refusal, ask=lambda argv: "1.108.0\n")
        return _said(INSTALL._install_extension, step, lambda argv: 0, floor).replace(str(package), VSIX)


def derive() -> dict[str, dict[str, str]]:
    """Return each group's sentences by a stable name, from the installer's own functions."""
    neither: dict[str, str] = {}
    for platform, plan in (
        ("posix", posix_plan(members=LINUX_MEMBERS)),
        ("nt", windows_plan(members=WINDOWS_MEMBERS)),
    ):
        node = next(step for step in plan if step.kind == "node")
        neither[f"node-placed-{platform}"] = INSTALL.node_placed_sentence(node, platform)
    neither["bootstrap-left"] = INSTALL.bootstrap_left_sentence(
        "/tmp/swcraft/.bootstrap", PermissionError(13, "in use")
    )
    neither.update(_outcomes("companion", INSTALL._install_companion, "vsix-companion"))
    neither.update(_outcomes("uninstall", INSTALL._uninstall_extension, "vsix-remove"))
    not_installed = _outcomes("vsix", INSTALL._install_extension, "vsix")
    not_installed["vsix-below-floor"] = _below_floor()
    path_line: list[str] = []
    INSTALL._add_path_entry("/home/dev/.swcraft/current/bin", "posix", None, path_line.append)
    return {
        "extension-not-installed": not_installed,
        "neither": neither,
        "path-line": {"path-posix": "\n".join(path_line)},
    }


def render(sentences: dict[str, dict[str, str]]) -> str:
    """Return the fixture's text: the groups as sorted, indented JSON with a final newline."""
    return json.dumps(sentences, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    """Rewrite the fixture from the derivation; return the exit status."""
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(render(derive()), encoding="utf-8", newline="\n")
    print(f"wrote {FIXTURE.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
