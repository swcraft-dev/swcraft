"""Readers of an argparse parser's surface."""

from __future__ import annotations

import argparse


def parser_option_strings(parser: argparse.ArgumentParser) -> frozenset[str]:
    """Every option string *parser* itself accepts, subcommands excluded.

    The whole surface of a parser with no subcommand, such as ``scripts/workstation/install.py``'s.
    """
    return frozenset(option for action in parser._actions for option in action.option_strings)


def parser_positional_dests(parser: argparse.ArgumentParser) -> list[str]:
    """*parser*'s positional arguments, in declaration order, by ``dest``.

    The other half of a command's surface beside :func:`parser_option_strings`.
    """
    return [action.dest for action in parser._actions if not action.option_strings]


def subcommand_parser(parser: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser:
    """*parser*'s sub-parser for the ``name`` subcommand.

    For a test that needs the sub-parser itself, e.g. its positionals, which
    :func:`parser_subcommand_options` does not carry.

    Raises:
        KeyError: naming the subcommand when the parser has no such subcommand.
    """
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            if name not in action.choices:
                raise KeyError(f"{name!r} is not a subcommand of this parser: {sorted(action.choices)}")
            return action.choices[name]
    raise KeyError("this parser declares no subcommands at all")


def parser_subcommand_options(parser: argparse.ArgumentParser) -> dict[str, frozenset[str]]:
    """Subcommand -> the option strings it accepts (top-level options included).

    The four parser helpers here are the one reach into argparse's private ``_actions`` API. Not
    reached: ``test_guide_reference_cli.py`` walks ``_actions`` itself on purpose, since an oracle
    calling the generator's own helper would agree with it by construction.
    """
    top = parser_option_strings(parser)
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return {
                name: frozenset(top | {option for sub_action in sub._actions for option in sub_action.option_strings})
                for name, sub in action.choices.items()
            }
    return {}
