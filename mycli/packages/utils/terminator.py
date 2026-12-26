"""The terminators which end a statement and choose how its results are displayed."""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot.tokens import TokenType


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


def _terminator_end(statement: str) -> int:
    """Return the position of a semicolon with only comments after it, or the end of the statement."""
    # Tokenizing a long statement is slow, so first check for a terminator and a semicolon.
    if any(f'{terminator.text};' in statement for terminator in TERMINATORS):
        try:
            tokens = sqlglot.tokenize(statement, read='mysql')
        except sqlglot.errors.TokenError:
            tokens = []
        # Comments are not tokens.
        if tokens and tokens[-1].token_type == TokenType.SEMICOLON:
            return tokens[-1].start
    return len(statement)


def split_terminator(statement: str, *, before_comment: bool = False) -> tuple[str, Terminator | None]:
    r"""Return the statement without the terminator at its end, and that terminator.

    With *before_comment*, a semicolon and a comment can follow the terminator, as in
    "select 1\G; -- one". They stay in the statement.
    """
    end = _terminator_end(statement) if before_comment else len(statement)
    terminator = find_terminator(statement[:end])
    if terminator is None:
        return statement, None
    return statement[:end].removesuffix(terminator.text).strip() + statement[end:], terminator
