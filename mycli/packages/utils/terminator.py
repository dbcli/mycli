"""The terminators which end a statement and choose how its results are displayed."""

from __future__ import annotations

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


def find_terminator(statement: str) -> Terminator | None:
    """Return the terminator at the end of the statement."""
    return next((terminator for terminator in TERMINATORS if statement.endswith(terminator.text)), None)


def split_terminator(statement: str) -> tuple[str, Terminator | None]:
    """Return the statement without the terminator at its end, and that terminator."""
    terminator = find_terminator(statement)
    if terminator is None:
        return statement, None
    return statement.removesuffix(terminator.text).strip(), terminator
