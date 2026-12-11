"""Compose a GitHub Release page's body: a short install pointer, then the release note.

The release workflow's publish job runs it as::

    python3 scripts/release_body.py NOTE VERSION TAG REPO OUT

``NOTE`` is the release note's path in the tree, ``VERSION`` the release's version, ``TAG`` its
tag, ``REPO`` the ``owner/name`` of the GitHub repository and ``OUT`` the file the body is written
to. A body longer than a release page holds keeps the pointer and links the note instead.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: The most characters a GitHub Release page's body holds.
PAGE_LIMIT = 125_000
#: The workstation archives' platforms, in the order the pointer names them.
PLATFORMS = ("windows-x64", "macos-arm64", "linux-x64")
#: The guide page the pointer links, at the release's tag.
GUIDE_PAGE = "docs/guide/getting-started.md"


def archive_names(version: str) -> list[str]:
    """Return the workstation archives' file names of ``version``, one per platform."""
    return [f"swcraft-{version}-{platform}.zip" for platform in PLATFORMS]


def blob_url(repo: str, tag: str, path: str) -> str:
    """Return the GitHub page of the file ``path`` at ``tag`` in the repository ``repo``."""
    return f"https://github.com/{repo}/blob/{tag}/{path}"


def preamble(*, version: str, tag: str, repo: str) -> str:
    """Return the install pointer: which archive to download and where the steps are."""
    first, second, third = (f"`{name}`" for name in archive_names(version))
    guide = blob_url(repo, tag, GUIDE_PAGE)
    return (
        f"**Install:** download the archive for your platform below — {first},\n"
        f"{second} or {third} — and follow\n"
        f"[Getting started]({guide}). Each archive's\n"
        "`SHA256SUMS-<platform>` checks the download.\n"
        "\n"
        "---\n"
        "\n"
    )


def compose(note_text: str, *, version: str, tag: str, repo: str, note_path: str) -> str:
    """Return the Release body: the install pointer, then the note or, past the limit, its link.

    Args:
        note_text: The release note's text.
        version: The release's version, which names the archives.
        tag: The release's tag, at which the guide page and the note are linked.
        repo: The GitHub repository as ``owner/name``.
        note_path: The note's path in the tree, linked when the whole body is over ``PAGE_LIMIT``.
    """
    head = preamble(version=version, tag=tag, repo=repo)
    body = head + note_text
    if len(body) <= PAGE_LIMIT:
        return body
    return head + f"The release note is too long for this page: {blob_url(repo, tag, note_path)}\n"


def main(argv: list[str]) -> int:
    """Write the body for ``argv`` = ``NOTE VERSION TAG REPO OUT``; return the exit code."""
    if len(argv) != 5:
        print("usage: release_body.py NOTE VERSION TAG REPO OUT", file=sys.stderr)
        return 2
    note, version, tag, repo, out = argv
    try:
        text = Path(note).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        print(f"release_body.py: the release note {note} cannot be read ({error.__class__.__name__})", file=sys.stderr)
        return 1
    body = compose(text, version=version, tag=tag, repo=repo, note_path=note)
    # open(), not Path.write_text(newline=): the runner's python3 may predate Python 3.10.
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
