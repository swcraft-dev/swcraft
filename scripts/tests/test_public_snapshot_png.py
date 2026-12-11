"""Tests for how ``scripts/public_snapshot.py`` reads a PNG file: the deny-list scan and the text-chunk kinds."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from repo_scripts import public_snapshot_module

_SNAPSHOT = public_snapshot_module()

_WORD = b"zorblax"


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _png(*chunks: bytes, idat: bytes = b"\x00\x00") -> bytes:
    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        _SNAPSHOT.PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + b"".join(chunks)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def _findings(tmp_path: Path, name: str, data: bytes) -> list[str]:
    root = tmp_path / "tree"
    target = root / name
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    deny = tmp_path / "deny.txt"
    deny.write_text("# synthetic\n" + _WORD.decode("ascii") + "\n", encoding="utf-8", newline="\n")
    return _SNAPSHOT.deny_list_findings(root, [name], _SNAPSHOT.read_deny_list(deny))


_CLEAN = "img/shot.png"


@pytest.mark.parametrize(
    "chunk",
    [
        pytest.param(_chunk(b"tEXt", b"Comment\0a " + _WORD + b" b"), id="tEXt"),
        pytest.param(_chunk(b"zTXt", b"Comment\0\0" + zlib.compress(b"a " + _WORD)), id="zTXt"),
        pytest.param(_chunk(b"iTXt", b"Comment\0\0\0en\0Note\0a " + _WORD), id="iTXt"),
        pytest.param(_chunk(b"iTXt", b"Comment\0\1\0en\0Note\0" + zlib.compress(b"a " + _WORD)), id="iTXt-compressed"),
    ],
)
def test_a_denied_word_in_a_text_chunk_is_a_finding(tmp_path: Path, chunk: bytes) -> None:
    findings = _findings(tmp_path, _CLEAN, _png(chunk))

    assert len(findings) == 1
    assert findings[0].startswith("img/shot.png:")
    assert findings[0].endswith(": matches deny-list line 2")


def test_a_denied_keyword_is_a_finding_on_the_keywords_line(tmp_path: Path) -> None:
    assert _findings(tmp_path, _CLEAN, _png(_chunk(b"tEXt", b"Title\0x"), _chunk(b"tEXt", _WORD + b"\0y"))) == [
        "img/shot.png:3: matches deny-list line 2"
    ]


def test_a_denied_word_inside_pixel_data_is_not_a_finding(tmp_path: Path) -> None:
    assert _findings(tmp_path, _CLEAN, _png(_chunk(b"tEXt", b"Title\0x"), idat=b" " + _WORD + b" ")) == []


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(_png(idat=b" " + _WORD + b" ")[:-6], id="truncated"),
        pytest.param(_png(idat=b" " + _WORD + b" ") + b"tail", id="bytes-after-IEND"),
        pytest.param(_png(idat=b" " + _WORD + b" ").replace(b"IHDR", b"IHDX"), id="crc-mismatch"),
        pytest.param(_png(_chunk(b"zTXt", b"Comment\0\0not zlib"), idat=b" " + _WORD + b" "), id="bad-zTXt"),
        pytest.param(_png(_chunk(b"iTXt", b"Comment\0\0\0en\0Note\0\xff"), idat=b" " + _WORD + b" "), id="bad-UTF-8"),
        pytest.param(b"\x89PNG\r\n\x00\x00 " + _WORD + b" ", id="bad-signature"),
    ],
)
def test_a_malformed_png_falls_back_to_the_byte_scan(tmp_path: Path, data: bytes) -> None:
    findings = _findings(tmp_path, _CLEAN, data)

    assert len(findings) == 1
    assert findings[0].endswith(": matches deny-list line 2")


def test_a_denied_word_in_a_png_path_name_is_still_a_finding(tmp_path: Path) -> None:
    findings = _findings(tmp_path, "img/" + _WORD.decode("ascii") + ".png", _png())

    assert len(findings) == 1
    assert findings[0].startswith("img/<sha256:")
    assert findings[0].endswith(": the path name matches deny-list line 2")


def test_scanned_text_reads_a_png_by_its_text_chunks() -> None:
    assert _SNAPSHOT.scanned_text(_png(_chunk(b"tEXt", b"Comment\0a " + _WORD), idat=b" x ")) == "Comment\na zorblax"


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(_png(idat=b" " + _WORD + b" ")[:-6], id="malformed-png"),
        pytest.param(b"GIF89a\0\0" + _WORD, id="another-binary"),
    ],
)
def test_scanned_text_skips_a_binary_file(data: bytes) -> None:
    assert _SNAPSHOT.scanned_text(data) is None


def test_scanned_text_reads_a_text_file_whole_with_an_undecodable_byte_replaced() -> None:
    assert _SNAPSHOT.scanned_text(b"a \xff b\n") == "a � b\n"


def test_png_text_chunk_kinds_names_each_text_chunk_in_file_order() -> None:
    data = _png(
        _chunk(b"iTXt", b"Comment\0\0\0en\0Note\0x"),
        _chunk(b"tEXt", b"Title\0x"),
        _chunk(b"zTXt", b"Comment\0\0not zlib"),
    )
    assert _SNAPSHOT.png_text_chunk_kinds(data) == ["iTXt", "tEXt", "zTXt"]


def test_png_text_chunk_kinds_is_empty_for_a_png_without_text_chunks() -> None:
    assert _SNAPSHOT.png_text_chunk_kinds(_png(_chunk(b"gAMA", b"\0\0\xb1\x8f"))) == []


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"GIF89a\0\0" + _WORD, id="another-binary"),
        pytest.param(b"tEXt in a text file\n", id="text"),
        pytest.param(_png(_chunk(b"tEXt", b"Title\0x"))[:-6], id="truncated-png"),
        pytest.param(_png(_chunk(b"tEXt", b"Title\0x")).replace(b"Title", b"Titlf"), id="crc-mismatch"),
        pytest.param(_png(_chunk(b"tEXt", b"Title\0x")) + b"tail", id="bytes-after-IEND"),
    ],
)
def test_png_text_chunk_kinds_is_empty_for_a_non_png_or_a_malformed_one(data: bytes) -> None:
    assert _SNAPSHOT.png_text_chunk_kinds(data) == []
