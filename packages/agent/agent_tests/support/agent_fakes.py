"""Test doubles for the agent's LLM client and MCP connection."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable

from swcraft_agent.llm_client import LLMClient


class FakeLLMClient(LLMClient):
    """Deterministic test double for LLMClient.

    Driven by an explicit ordered *program*: a list of rounds, where each round is:
    - list[tuple[str, dict]]: tool calls to issue via tool_executor (in order),
      feeding results back before moving to the next round.
    - str: final plain-text response — ends this complete() call.

    A complete() call consumes rounds from the front of the program until it
    hits a str round (which it returns) or the program is exhausted (raises).
    Multiple complete() calls on the same FakeLLMClient consume successive rounds.

    ``complete_structured()`` consumes a separate program, ``structured``: per call, the payload dict to return or
    an ``Exception`` to raise. A missing round raises, so a test that forgot to queue a scope proposal fails
    instead of silently authorizing one.

    Attributes:
        calls: All (tool_name, tool_args) pairs executed so far.
        results: The string each of those calls returned, so a refused call is observable.
        structured_calls: All (messages, schema) pairs passed to ``complete_structured()``.
    """

    def __init__(self, program: list, structured: list | None = None) -> None:
        self._program: deque = deque(program)
        self._structured: deque = deque(structured or [])
        self.calls: list[tuple[str, dict]] = []
        self.results: list[str] = []
        self.structured_calls: list[tuple[list[dict], dict]] = []

    def complete(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_executor: Callable[[str, dict], str],
    ) -> str:
        while self._program:
            round_item = self._program.popleft()
            if isinstance(round_item, str):
                return round_item
            for tool_name, tool_args in round_item:
                self.calls.append((tool_name, tool_args))
                self.results.append(tool_executor(tool_name, tool_args))
        raise RuntimeError("FakeLLMClient program exhausted before returning text")

    def complete_structured(self, messages: list[dict], schema: dict) -> dict:
        self.structured_calls.append((list(messages), schema))
        if not self._structured:
            raise RuntimeError("FakeLLMClient structured program exhausted — no structured round is queued")
        item = self._structured.popleft()
        if isinstance(item, Exception):
            raise item
        return item


class FakeMcp:
    """Minimal MCP stand-in — avoids subprocess overhead in prompt-only tests."""

    def list_openai_tools(self):
        return []

    def call_tool(self, name, args):
        return ""

    def close(self):
        pass
