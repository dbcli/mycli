"""The terminators which end a statement and choose how its results are displayed."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Terminator:
    text: str
    description: str
    expanded: bool = False
    # Stay horizontal when auto vertical output is enabled.
    forced_horizontal: bool = False
    explorer: bool = False


EXPANDED = Terminator(r'\G', 'Display results vertically.', expanded=True)
HORIZONTAL = Terminator(r'\g', 'Display results (mnemonic: go).', forced_horizontal=True)
EXPLORER = Terminator(r'\x', 'Display results in an interactive explorer.', explorer=True)

TERMINATORS = (EXPANDED, HORIZONTAL, EXPLORER)


def find_terminator(statement: str, terminators: Iterable[Terminator] = TERMINATORS) -> Terminator | None:
    """Return the terminator at the end of the statement."""
    return next((terminator for terminator in terminators if statement.endswith(terminator.text)), None)


def split_terminator(statement: str, terminators: Iterable[Terminator] = TERMINATORS) -> tuple[str, Terminator | None]:
    """Return the statement without the terminator at its end, and that terminator."""
    terminator = find_terminator(statement, terminators)
    if terminator is None:
        return statement, None
    return statement.removesuffix(terminator.text).strip(), terminator


def split_all_terminators(statement: str) -> tuple[str, list[Terminator]]:
    r"""Like split_terminator(), but \x can follow another terminator, as in "select 1\G\x"."""
    found = []
    for explorer in (True, False):
        statement, terminator = split_terminator(statement, [item for item in TERMINATORS if item.explorer == explorer])
        if terminator is not None:
            found.append(terminator)
    return statement, found
