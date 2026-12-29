"""The standalone architecture project: scaffold, seed, break and build."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml
from engine_model import (
    commit,
    commit_on_scaffold,
    complete_component,
    create,
    float32_types,
    project_for,
    requirement,
    root_member,
    sender_receiver,
)
from model_files import layer_directories, rewrite_element
from process_support import output_text, run_captured
from repo_paths import REPO_ROOT
from scratch_git import git as _git
from swcraft_tools import element_identity
from swcraft_tools.project import TRACE_PAGE_FILE
from toolchain_install import PROJECT_NAME, build_environment, require_moon


def declared_outputs(project: Path) -> dict[str, Path]:
    """The artifacts the project's **own manifest** declares, as absolute paths.

    Read from ``swcraft.yaml`` rather than hardcoded, so a disagreement between the build graph and the
    manifest stays visible. Every key names one file.
    """
    manifest = yaml.safe_load((project / "swcraft.yaml").read_text(encoding="utf-8"))
    outputs = manifest["outputs"]
    assert outputs, "the template's manifest declares no outputs"
    return {key: project / value for key, value in outputs.items()}


def built_outputs(project: Path) -> dict[str, Path]:
    """The manifest's artifacts and the trace page, whose name is fixed in ``dist_root``."""
    manifest = yaml.safe_load((project / "swcraft.yaml").read_text(encoding="utf-8"))
    return {**declared_outputs(project), "trace": project / manifest["dist_root"] / TRACE_PAGE_FILE}


def seed_valid_model(project: Path) -> None:
    """Write a minimal *valid* model: the scaffold, a data type, an interface, an SWC and a requirement.

    The SWC is the one member of the root composition.

    Committed as one change set through the editing engine, the write path the MCP server's
    ``change_set`` tool calls: the CLI has no model-authoring subcommands.
    """
    # Every declared layer, not only the ones authored here: a stale element in any
    # layer would be read by `check-model` and the engine alike.
    for directory in layer_directories():
        for stale in sorted((project / "model" / directory).rglob("*.yaml"), key=lambda path: path.as_posix()):
            stale.unlink()

    # `SpeedSensor` satisfies the requirement, keeping the model free of the
    # `trace.requirement-unallocated` warning.
    sensor = complete_component(
        {
            "name": "SpeedSensor",
            "group": "sensors",
            "type": "application",
            "ports": [{"name": "pSpeed", "direction": "provide", "interface": "ISpeed"}],
            "runnables": [],
            "satisfies": ["REQ-SPEED-001@1"],
        }
    )
    # The wipe removes the scaffolded hardware and root composition, which every model owes.
    commit_on_scaffold(
        project / "model",
        *float32_types(),
        sender_receiver("ISpeed", "speed", "float32"),
        create("swc", "SpeedSensor", sensor),
        root_member("SpeedSensor"),
        requirement(
            "REQ-SPEED-001",
            "Vehicle speed shall be measured",
            "The speed sensor provides the measured vehicle speed.",
        ),
    )


def break_model(project: Path) -> None:
    """Introduce two deliberate errors and one warning, each the only finding of its kind.

    **The asserted error** is a ``satisfies`` member of ``SpeedSensor`` naming a requirement no file
    declares (``trace.link-unknown-requirement``): every YAML file stays individually valid, so only
    the cross-layer ``check-model`` raises it. Spelled with a version, so no version warning joins it;
    written by hand because the engine refuses an undeclared requirement. Its sentence is ASCII.

    **The non-ASCII witness** is the identifier rule's error (``identifier.declared``) on an SWC named
    ``Bad-Swc``, written by hand because the engine refuses the name. Its sentence carries an em dash
    (``Rename 'Bad-Swc' — for example to 'Bad_Swc'``): the one check on Windows CI that a non-ASCII
    finding line survives moon's captured output; no warning sentence carries a non-ASCII character.
    The file declares its termination handling and its UUID, no memory and no composition placement, so it
    introduces that one finding only.

    **The warning** beside them is a requirement nothing satisfies
    (``trace.requirement-unallocated``) — it refuses nothing. It is committed through the engine
    before the two errors, which would make the engine refuse it.
    """
    model_root = project / "model"
    commit(
        project_for(model_root),
        requirement(
            "REQ-UNALLOCATED-001",
            "Nothing satisfies this requirement",
            "No element of the seeded model realizes it.",
        ),
    )
    bad = model_root / "swc" / "sensors" / "Bad-Swc.yaml"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text(
        "name: Bad-Swc\ntype: application\nhandle_termination_and_restart: no_support\n"
        f"uuid: {element_identity.mint_uuid()}\n",
        encoding="utf-8",
        newline="\n",
    )
    rewrite_element(
        model_root, "swc", "SpeedSensor", lambda sensor: sensor.setdefault("satisfies", []).append("REQ-GHOST-001@1")
    )


def moon_build(project: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """``moon run :build`` in *project* -- the whole local contract, in one call.

    The subprocess always gets :func:`build_environment`, so moon spawns the installed ``swcraft``; the
    installation's entry is added to a caller's *env*, not instead of it.
    """
    return run_captured([require_moon(), "run", ":build"], cwd=project, env=build_environment(project, env))


def scaffold(project: Path) -> None:
    """``swcraft init <dir> --integration moon`` from *this* checkout's CLI.

    The repo's interpreter, because the scaffolded project installs nothing and has no interpreter of
    its own; its build runs the workstation installation.
    """
    completed = run_captured(
        [
            sys.executable,
            "-m",
            "swcraft_tools.cli",
            "init",
            str(project),
            "--integration",
            "moon",
            "--name",
            PROJECT_NAME,
        ],
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, output_text(completed)


def make_git_repository(project: Path) -> None:
    """``git init`` + one commit -- a *precondition* of the cache cases, not a nicety.

    Moon derives its file hashes from the VCS: with no repository it never reports a task ``cached``
    (moon 2.3.5), so the case that catches a cached clean step would pass vacuously.
    """
    _git("init", cwd=project)
    _git("add", "-A", cwd=project)
    _git("commit", "-m", "scaffold the architecture project", cwd=project)


# ---------------------------------------------------------------------------
# Git scratch-repo helpers for load_snapshot's rev=<str> path.
# ---------------------------------------------------------------------------


def commit_link_out_of_the_tree(repo: Path, scratch: Path) -> None:
    """Commit a symbolic link at the top of *repo*'s tree, pointing at `../outside`.

    At the top, so an extraction into a temporary directory leaves it by one level; deeper in
    the tree the link would stay inside and be refused by nothing. Committed through the index,
    so no symlink is made on disk and this runs on Windows too. *scratch* is a directory outside
    the tree, for the blob's source file.
    """
    target = scratch / "link-target.txt"
    target.write_bytes(b"../outside")
    blob = _git("hash-object", "-w", str(target), cwd=repo).stdout.strip()
    _git("update-index", "--add", "--cacheinfo", f"120000,{blob},escape", cwd=repo)
    _git("commit", "-m", "a link out of the tree", cwd=repo)


def commit_into_a_damaged_repository(project: Path, git_directory: Path) -> str:
    """Commit *project* with *git_directory* beside it, empty the root tree's object, return its name.

    The git directory sits outside the project, so `rev-parse --show-toplevel` still succeeds and
    the refusal is `git archive`'s, naming the emptied object file.
    """
    _git("init", "--separate-git-dir", str(git_directory), cwd=project)
    _git("add", "-A", cwd=project)
    _git("commit", "-m", "initial commit", cwd=project)
    tree = _git("rev-parse", "HEAD^{tree}", cwd=project).stdout.strip()
    loose_object = git_directory / "objects" / tree[:2] / tree[2:]
    loose_object.chmod(0o644)
    loose_object.write_bytes(b"")
    return tree
