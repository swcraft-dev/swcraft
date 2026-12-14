"""The person at the SWCraft review tab, played by a thread: answers one change review of a running agent.

A server under ``SWCRAFT_REVIEW=panel`` writes its question into ``<SWCraft home>/reviews`` and waits for the
decision file with no deadline, so the thread also bounds the run: one that has not ended in time is interrupted,
as Ctrl-C would, closes its client and server on the way out, and is reported as a failure.
"""

from __future__ import annotations

import _thread
import json
import signal
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from swcraft_mcp import panel_review
from swcraft_tools.swcraft_home import reviews_location

APPROVE = "approve"
REJECT = "reject"

#: How long one run may take, its question included. Such a run takes about 3 s on a developer's machine; the
#: bound leaves room for a loaded CI host, whose server start alone may take the client's ceiling of 30 s.
RUN_BOUND_SECONDS = 120.0

_POLL_SECONDS = 0.02


class ReviewerAtTheTab:
    """One answer to the first review question that appears; a second question stays unanswered.

    Attributes:
        question: the pending record that was answered, or ``None`` while none was.
        seen: what *look* returned while that question waited, before the answer was written.
    """

    def __init__(self, answer: str, look: Callable[[], Any] | None, bound_seconds: float) -> None:
        self.question: dict[str, Any] | None = None
        self.seen: Any = None
        self._answer = answer
        self._look = look
        self._bound_seconds = bound_seconds
        self._run_ended = threading.Event()
        #: Held over "has the run ended?" and the interrupt, so a run that ended is never interrupted.
        self._ending = threading.Lock()
        self._interrupted = False
        self._last_error: Exception | None = None
        self._thread = threading.Thread(target=self._watch, daemon=True, name="reviewer-at-the-tab")

    def _watch(self) -> None:
        deadline = time.monotonic() + self._bound_seconds
        while time.monotonic() < deadline:
            if self._run_ended.wait(_POLL_SECONDS):
                return
            if self.question is None:
                try:
                    self._answer_a_question()
                except Exception as error:  # noqa: BLE001 -- thread: kept for the report; the thread must live to its bound
                    # Most likely a Windows sharing violation: the next tick retries.
                    self._last_error = error
        with self._ending:
            if not self._run_ended.is_set():
                self._interrupted = True
                _thread.interrupt_main()

    def _answer_a_question(self) -> None:
        directory = reviews_location()
        for path in sorted(directory.glob(f"*{panel_review.PENDING_SUFFIX}"), key=lambda found: found.as_posix()):
            record = json.loads(path.read_text(encoding="utf-8"))
            if self._look is not None and self.seen is None:
                self.seen = self._look()
            decision = {
                "format": record["format"],
                "change_set_id": record["change_set_id"],
                "question": record["question"],
                "wait": record["wait"],
                "digest": panel_review.text_digest(record["text"]),
                "decision": self._answer,
            }
            name = panel_review.decision_name(record["change_set_id"], record["question"])
            panel_review.write_exclusively(directory / name, decision)
            self.question = record
            return

    @contextmanager
    def _at_the_tab(self) -> Iterator[ReviewerAtTheTab]:
        # A process started in the background of a shell may ignore SIGINT, and then no interrupt would arrive.
        handler = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            try:
                self._thread.start()
                yield self
            finally:
                with self._ending:
                    self._run_ended.set()
                self._thread.join()
        except KeyboardInterrupt:
            if not self._interrupted:
                raise
        finally:
            signal.signal(signal.SIGINT, handler)
        # Asked of the bound, not of the interrupt: the run may have swallowed that one.
        if self._interrupted:
            asked = "its first question was answered" if self.question else "no review question was answered"
            raise AssertionError(f"the run did not end within {self._bound_seconds} s; {asked}") from self._last_error


def reviewing(
    answer: str, *, look: Callable[[], Any] | None = None, bound_seconds: float = RUN_BOUND_SECONDS
) -> AbstractContextManager[ReviewerAtTheTab]:
    """Answer the first review question asked inside the ``with`` block with *answer*, and bound the block.

    Args:
        answer: :data:`APPROVE` or :data:`REJECT`.
        look: called once while the question waits, before the answer; its result is ``seen``.
        bound_seconds: when the block has not ended by then, the main thread is interrupted.

    Returns:
        A context manager giving the :class:`ReviewerAtTheTab`.

    Raises:
        AssertionError: on leaving a block that had to be interrupted.
    """
    return ReviewerAtTheTab(answer, look, bound_seconds)._at_the_tab()
