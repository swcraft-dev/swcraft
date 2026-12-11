"""``scripts/release_body.py``: the install pointer, its link, the note after it, the length rule."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from repo_paths import REPO_ROOT
from repo_scripts import load_repo_script

_BODY = load_repo_script("release_body", "scripts/release_body.py")
_VERSION = "9.8.7"
_TAG = "v9.8.7"
_REPO = "owner/name"
_NOTE_PATH = "docs/release-notes/9.8.7.md"
_NOTE = "# 9.8.7\n\nWhat changed.\n"
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _compose(note: str = _NOTE) -> str:
    return _BODY.compose(note, version=_VERSION, tag=_TAG, repo=_REPO, note_path=_NOTE_PATH)


def _preamble() -> str:
    return _BODY.preamble(version=_VERSION, tag=_TAG, repo=_REPO)


def test_the_pointer_names_the_three_archives_of_the_version() -> None:
    expected = {f"swcraft-{_VERSION}-{platform}.zip" for platform in _BODY.PLATFORMS}
    named = set(re.findall(r"swcraft-[^\s`]+\.zip", _preamble()))
    assert named == expected


def test_the_pointer_links_one_guide_page_at_the_tag_and_it_exists() -> None:
    (link,) = _LINK.findall(_preamble())
    prefix = f"https://github.com/{_REPO}/blob/{_TAG}/"
    assert link.startswith(prefix)
    path = link.removeprefix(prefix)
    assert path.startswith("docs/guide/") and "#" not in path
    assert (REPO_ROOT / path).is_file(), f"the pointer links {path}, which the repository does not hold"


def test_the_note_follows_the_pointer_unchanged() -> None:
    body = _compose()
    assert body == _preamble() + _NOTE
    assert _NOTE not in _preamble()


def test_a_body_at_the_limit_keeps_the_note() -> None:
    note = "x" * (_BODY.PAGE_LIMIT - len(_preamble()))
    assert _compose(note) == _preamble() + note


def test_a_body_over_the_limit_keeps_the_pointer_and_links_the_note() -> None:
    note = "x" * (_BODY.PAGE_LIMIT - len(_preamble()) + 1)
    body = _compose(note)
    assert body.startswith(_preamble())
    assert len(body) <= _BODY.PAGE_LIMIT
    assert "x" * 100 not in body
    assert f"https://github.com/{_REPO}/blob/{_TAG}/{_NOTE_PATH}" in body.removeprefix(_preamble())


def test_main_writes_the_body_with_unix_newlines(tmp_path: Path) -> None:
    note = tmp_path / "note.md"
    note.write_text(_NOTE, encoding="utf-8", newline="\n")
    out = tmp_path / "body.md"
    assert _BODY.main([str(note), _VERSION, _TAG, _REPO, str(out)]) == 0
    written = out.read_bytes()
    assert b"\r\n" not in written
    assert written.decode("utf-8").startswith(_preamble()) and written.decode("utf-8").endswith(_NOTE)


def test_main_refuses_a_wrong_argument_count(capsys: pytest.CaptureFixture[str]) -> None:
    assert _BODY.main([_VERSION, _TAG]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_refuses_a_missing_note_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "body.md"
    assert _BODY.main([str(tmp_path / "absent.md"), _VERSION, _TAG, _REPO, str(out)]) == 1
    assert "cannot be read" in capsys.readouterr().err
    assert not out.exists()
