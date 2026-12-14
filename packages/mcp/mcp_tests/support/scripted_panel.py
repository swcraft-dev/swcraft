"""The SWCraft panel, played by a thread: what answers a question under ``SWCRAFT_REVIEW=panel`` in a test."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import swcraft_mcp.server as server
from swcraft_mcp import panel_review
from swcraft_tools.swcraft_home import swcraft_home

#: The panel's answers beside `approve`/`reject`: a decision file that is not JSON,
#: and no answer at all (the client then closes its session, :class:`Panel`).
GARBAGE = "garbage"
SILENT = None

PanelAnswer = str | None


def write_answer(directory: Path, record: dict[str, Any], answer: str) -> None:
    """Answer *record* with *answer* by its decision record beside it, as the review tab does."""
    decision = directory / panel_review.decision_name(record["change_set_id"], record["question"])
    if answer == GARBAGE:
        decision.write_text("not a decision\n", encoding="utf-8", newline="\n")
        return
    panel_review.write_exclusively(
        decision,
        {
            "format": record["format"],
            "change_set_id": record["change_set_id"],
            "question": record["question"],
            "wait": record["wait"],
            "digest": panel_review.text_digest(record["text"]),
            "decision": answer,
        },
    )


class Panel:
    """The extension's review tab, scripted: one answer per pending record, in the order they appear.

    A thread polls `<SWCraft home>/reviews/` and answers each new pending record by
    its decision record; every record seen is kept in :attr:`records`. A record
    unscripted or :data:`SILENT` is left unanswered, and while :meth:`running` the
    server's session-closed probe answers from this panel, so a wait with no
    deadline ends in-process.

    A :data:`GARBAGE` answer is written again while its record is still pending and
    its decision is gone: ``panel_review._settle`` clears a garbage answer landing
    right after the link, and a panel answering once would leave the wait hanging.
    The re-write can leave one garbage file behind in the per-test home.
    """

    def __init__(self, *answers: PanelAnswer) -> None:
        self._answers = list(answers)
        self.records: list[dict[str, Any]] = []
        self._seen: set[str] = set()
        #: The pending records answered :data:`GARBAGE`, by path, re-answered while still pending.
        self._garbage: dict[Path, dict[str, Any]] = {}
        self._stop = threading.Event()
        self._closed = threading.Event()
        #: Set once an answer has been written in full (after :func:`write_answer` returns),
        #: never on the record being seen: the forced-interleaving regression waits on it.
        self.answered = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    @property
    def kinds(self) -> list[str]:
        return [record["question"] for record in self.records]

    def _run(self) -> None:
        directory = panel_review.reviews_dir()
        while not self._stop.is_set():
            for entry in sorted(directory.glob(f"*{panel_review.PENDING_SUFFIX}"), key=lambda path: path.as_posix()):
                if entry.name in self._seen:
                    continue
                try:
                    record = json.loads(entry.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                self._seen.add(entry.name)
                self.records.append(record)
                answer = self._answers.pop(0) if self._answers else SILENT
                if answer is SILENT:
                    self._closed.set()
                else:
                    write_answer(directory, record, answer)
                    self.answered.set()
                    if answer == GARBAGE:
                        self._garbage[entry] = record
            self._answer_the_cleared_garbage_again(directory)
            self._stop.wait(0.01)

    def _answer_the_cleared_garbage_again(self, directory: Path) -> None:
        for entry, record in self._garbage.items():
            decision = directory / panel_review.decision_name(record["change_set_id"], record["question"])
            if self._stop.is_set() or not entry.exists() or decision.exists():
                continue
            try:
                write_answer(directory, record, GARBAGE)
            except OSError:
                continue  # a Windows sharing violation while the server reads or removes; the next tick retries

    @contextmanager
    def running(self) -> Iterator[Panel]:
        probe = server._session_closed
        server._session_closed = lambda _ctx: self._closed.is_set
        self._thread.start()
        try:
            yield self
        finally:
            self._stop.set()
            self._thread.join(timeout=10)
            server._session_closed = probe


def reviews_path() -> Path:
    """`<SWCraft home>/reviews` as the server resolves it, without creating it."""
    return Path(swcraft_home(os.environ, os.name, Path.home())) / "reviews"


def pending_files() -> list[Path]:
    directory = reviews_path()
    return sorted(directory.glob("*.json"), key=lambda path: path.as_posix()) if directory.is_dir() else []


def install_the_extension(*questions: str) -> None:
    """Write `panel.json` as the extension does, naming *questions*, by default both plan questions."""
    document = {"format": panel_review.PANEL_FILE_FORMAT, "questions": list(questions or ("plan", "plan-stop"))}
    path = panel_review.reviews_dir() / panel_review.PANEL_FILE
    path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
