"""What the workstation installer's test modules share: the loaded installer, the plans, the members, a journal."""

from __future__ import annotations

import dataclasses
import hashlib
import os
from pathlib import Path

import pytest
from repo_paths import REPO_ROOT
from repo_scripts import workstation_install_module

INSTALL = workstation_install_module()

SCRIPT_PATH = REPO_ROOT / "scripts" / "workstation" / "install.py"


#: A Windows archive, home and interpreter, spelled as Windows spells them.
WIN_ARCHIVE = r"C:\Downloads\swcraft-0.7.0-windows-x64"
WIN_HOME = r"C:\Users\dev\AppData\Local\SWCraft"
WIN_PYTHON = ("py", "-3.11")
WIN_CODE = r"C:\Program Files\Microsoft VS Code\bin\code.cmd"

#: The POSIX equivalents.
POSIX_ARCHIVE = "/home/dev/swcraft-0.7.0-linux-x64"
POSIX_HOME = "/home/dev/.swcraft"
POSIX_PYTHON = ("/usr/bin/python3.11",)
POSIX_CODE = "/usr/local/bin/code"

VERSION = "0.7.0"

#: The wrappers' own unnumbered line, as it reads once closed.
PREPARED = "preparing the installer ... done"
NOT_PREPARED = "preparing the installer ... failed"


def posix_home(path: Path) -> str:
    """*path* spelled so that a ``platform="posix"`` plan calls it absolute -- on this host.

    On Windows a ``tmp_path`` is ``C:\\Users\\...``, which :func:`install.home_is_absolute` refuses under POSIX
    rules. Dropping the drive satisfies both readers: ``/Users/...`` is absolute to :class:`PurePosixPath`, and
    Windows resolves a drive-less rooted path against the current drive. Skips when the temp directory is on another
    drive than the working directory's, where that spelling would name a different place.
    """
    if os.name != "nt":
        return str(path)
    if path.drive.upper() != Path.cwd().drive.upper():
        pytest.skip(
            f"{path} is on {path.drive} and the working directory on {Path.cwd().drive}: "
            "a drive-less spelling would not name it"
        )
    return "/" + path.as_posix().split(":/", 1)[1]


def windows_args(*extra: str):
    return INSTALL.parse_args(["--home", WIN_HOME, "--version", VERSION, *extra], archive_root=WIN_ARCHIVE)


def posix_args(*extra: str):
    return INSTALL.parse_args(["--home", POSIX_HOME, "--version", VERSION, *extra], archive_root=POSIX_ARCHIVE)


#: Answers to "the version directory holds an interpreter that starts", a fact `plan_install` takes rather than
#: reads. ``None`` is the function's own default: a directory name proves nothing.
NO_VENV = None


def windows_plan(*extra: str, env=None, installed=(), found_code=WIN_CODE, venv_usable=NO_VENV, members=()):
    return INSTALL.plan_install(
        windows_args(*extra),
        {"PATH": r"C:\Windows\system32"} if env is None else env,
        "nt",
        WIN_PYTHON,
        installed=installed,
        found_code=found_code,
        venv_usable=venv_usable,
        members=members,
    )


def posix_plan(*extra: str, env=None, installed=(), found_code=POSIX_CODE, venv_usable=NO_VENV, members=()):
    return INSTALL.plan_install(
        posix_args(*extra),
        {"PATH": "/usr/bin:/bin"} if env is None else env,
        "posix",
        POSIX_PYTHON,
        installed=installed,
        found_code=found_code,
        venv_usable=venv_usable,
        members=members,
    )


#: An archive's member list without ``runtime/`` and with it, once per Node.js spelling the three platforms publish.
MEMBERS_WITHOUT_RUNTIME = (
    "README.md",
    "install.py",
    "swcraft_install.cmd",
    "swcraft_install.sh",
    f"swcraft-vscode-{VERSION}.vsix",
    "wheels/PLATFORM.json",
    f"wheels/swcraft_agent-{VERSION}-py3-none-any.whl",
)
LINUX_MEMBERS = MEMBERS_WITHOUT_RUNTIME + ("runtime/RUNTIME.json", "runtime/node.tar.xz")


WINDOWS_MEMBERS = MEMBERS_WITHOUT_RUNTIME + ("runtime/RUNTIME.json", "runtime/node.zip")


#: The two companion extensions an archive carries under ``extensions/``, in the pack's order -- deliberately not
#: the order they are handed over in, which is sorted.
COMPANION_MEMBERS = (
    "extensions/redhat.vscode-yaml.vsix",
    "extensions/redhat.vscode-xml.vsix",
)
MEMBERS_WITH_COMPANIONS = MEMBERS_WITHOUT_RUNTIME + COMPANION_MEMBERS + ("THIRD-PARTY-NOTICES.md",)

#: The CPython payload, and a whole archive's member list -- all three payloads -- per platform.
PYTHON_MEMBER = "runtime/python.tar.gz"
FULL_LINUX_MEMBERS = LINUX_MEMBERS + (PYTHON_MEMBER,)
FULL_WINDOWS_MEMBERS = WINDOWS_MEMBERS + (PYTHON_MEMBER,)


def small_archive(root: Path, names) -> Path:
    """An unpacked archive at *root* whose ``SHA256SUMS`` lists *names*, each a small real file."""
    lines = []
    for name in names:
        payload = f"the member {name}\n".encode()
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(payload)
        lines.append(f"{hashlib.sha256(payload).hexdigest()}  {name}\n")
    (root / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")
    return root


# ---------------------------------------------------------------------------
# The seams, and the order in which they are called
# ---------------------------------------------------------------------------


#: The keywords of :class:`install.Host`, which :meth:`Journal.main` sorts out of its other keywords.
HOST_FIELDS = tuple(field.name for field in dataclasses.fields(INSTALL.Host))


class Journal:
    """Every seam call in one ordered list, and the registry object as well.

    One recorder rather than five spies: "each step kind maps to exactly one call" is a statement about a sequence,
    which separate call lists cannot express without inventing an ordering. The registry seam is this same object, so
    its read, write and broadcast land in the same list as the runs and the link.
    """

    #: ``winreg.REG_EXPAND_SZ``, named here because ``winreg`` does not import on this platform.
    REG_EXPAND_SZ = 2
    REG_SZ = 1

    def __init__(
        self, *, codes=None, value=None, stamp=None, current=None, locked=None, unpack_fails=None, place_fails=False
    ):
        self._unpack_fails = unpack_fails
        self._place_fails = place_fails
        self.calls: list[tuple] = []
        self._codes = codes if codes is not None else (lambda argv: 0)
        self._value = value if value is not None else (r"%SystemRoot%\system32;C:\tools", self.REG_EXPAND_SZ)
        self._stamp = stamp if stamp is not None else {"python_version": "3.11", "platform_tag": "win-amd64"}
        self._current = current if current is not None else {"python_version": "3.11", "platform_tag": "win-amd64"}
        self._locked = locked
        #: The argv of every interpreter `check-platform` asked, in order.
        self.asked_interpreters: list[tuple] = []

    # -- the four the plan names -------------------------------------------
    def run(self, argv):
        self.calls.append(("run",) + tuple(argv))
        return self._codes(tuple(argv))

    def link(self, path, target):
        self.calls.append(("link", path, target))

    def echo(self, line):
        self.calls.append(("echo", line))

    def read(self):
        self.calls.append(("registry-read",))
        return self._value

    def write(self, value, value_type):
        self.calls.append(("registry-write", value, value_type))

    def broadcast(self):
        self.calls.append(("registry-broadcast",))

    # -- removal and the platform stamp ------------------------------------
    def remove(self, path):
        self.calls.append(("remove", path))
        if self._locked is not None and self._locked in str(path):
            raise PermissionError(13, "the process cannot access the file", str(path))

    def stamp(self, path):
        self.calls.append(("stamp", path))
        return dict(self._stamp)

    def current(self, argv=()):
        self.asked_interpreters.append(tuple(argv))
        return dict(self._current)

    # -- the runtime payloads ----------------------------------------------
    def unpack(self, archive, destination):
        self.calls.append(("unpack", archive, destination))
        if self._unpack_fails is not None and self._unpack_fails in str(archive):
            raise INSTALL.InstallError(f"{archive} could not be unpacked into {destination}")

    def place(self, path, target):
        self.calls.append(("place", path, target))
        if self._place_fails:
            raise INSTALL.InstallError(f"node could not be placed at {path}")

    def floor(self, step):
        """The engine-floor seam, answered with "carry on" and recorded nowhere.

        At its default it would read the step's ``.vsix`` on this host and could start ``code --version``.
        :class:`test_workstation_install_execution.TestTheVsixStepAsksTheFloorFirst` replaces it per journal.
        """
        return None

    @property
    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]

    @property
    def echoed(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "echo"]

    def seams(self, **rest):
        """An :class:`install.Seams` with all ten execution seams wired into this journal, *rest* over them.

        A seam *rest* names replaces the journal's; one *rest* sets to ``None`` is left at its real default.
        """
        wired = {
            "run": self.run,
            "link": self.link,
            "remove": self.remove,
            "registry": self,
            "echo": self.echo,
            "stamp": self.stamp,
            "current": self.current,
            "unpack": self.unpack,
            "place": self.place,
            "floor": self.floor,
        }
        return INSTALL.Seams(**{**wired, **rest})

    def execute(self, steps, platform, progress=None):
        return INSTALL.execute_plan(steps, platform, seams=self.seams(), progress=progress)

    def main(self, argv, **rest):
        """:func:`install.main` with all ten seams wired into this journal.

        *rest* is sorted by keyword: the :class:`install.Host` fields, ``archive_root``, and the other seams.
        A case that deliberately leaves a seam at its default calls ``INSTALL.main`` directly: the interpreter-floor
        and usage-error cases wire ``run`` alone (or nothing) so that ``stamp`` and ``current`` read the real host.
        """
        host = INSTALL.Host(**{field: rest.pop(field) for field in HOST_FIELDS if field in rest})
        archive_root = rest.pop("archive_root", None)
        return INSTALL.main(argv, archive_root=archive_root, host=host, seams=self.seams(**rest))


def which_of(mapping):
    return lambda name: mapping.get(name)
