"""Split SQL text into statements, using the sqlglot tokenizer."""

from __future__ import annotations

import re
from typing import Generator

import sqlglot
from sqlglot.tokens import Token, TokenType

# Whitespace and comments up to the end of the line belong to the statement before them.
TRAILING_COMMENTS_RE = re.compile(r'(?:[^\S\r\n]*(?:#|--(?=\s))[^\r\n]*(?:\r\n|\r|\n|$))+')
# Closed strings, quoted names and comments, or the start of one that isn't closed.
UNCLOSED_RE = re.compile(
    r"""'(?:''|\\.|[^'\\])*'|"(?:""|\\.|[^"\\])*"|`[^`]*`|/\*.*?\*/|(?:#|--(?=\s))[^\n]*|(?P<unclosed>['"`]|/\*)""",
    re.DOTALL,
)

# In a CREATE or ALTER statement, the first of these words tells what it creates.
# Only the stored programs can have a BEGIN block. Elsewhere, BEGIN can be a name.
STORED_PROGRAMS = {'PROCEDURE', 'FUNCTION', 'TRIGGER', 'EVENT', 'PACKAGE'}
OTHER_OBJECTS = {'TABLE', 'VIEW', 'INDEX', 'DATABASE', 'SCHEMA', 'USER', 'ROLE', 'SEQUENCE', 'SERVER', 'TABLESPACE'}

# These open a block that ends with END, if they are at the start of a statement in a block.
BLOCK_STATEMENTS = {'BEGIN', 'IF', 'LOOP', 'WHILE', 'REPEAT', 'FOR'}
# A statement in a block starts after one of these.
STATEMENT_PREFIXES = {';', ':', 'BEGIN', 'THEN', 'ELSE', 'DO', 'LOOP', 'REPEAT'}
QUOTED_TOKEN_TYPES = {TokenType.STRING, TokenType.NATIONAL_STRING}

# How much text iter_statements() reads at first
CHUNK_SIZE = 1024


def _tokenize(sql: str) -> list[Token]:
    """Tokenize any text. Read a quote or a comment that isn't closed as if its start wasn't there."""
    # sqlglot reads {# #} as a comment, but MySQL ends it at the end of the line.
    sql = sql.replace('{#', ' #')
    try:
        return sqlglot.tokenize(sql, read='mysql')
    except sqlglot.errors.TokenError:
        pass
    # sqlglot also raises an error for strings such as x'zz' and b'2'.
    sql = re.sub(r"\b[xXbB]'", " '", sql)
    while True:
        try:
            return sqlglot.tokenize(sql, read='mysql')
        except sqlglot.errors.TokenError:
            unclosed = next((match for match in UNCLOSED_RE.finditer(sql) if match['unclosed']), None)
            if unclosed is None:
                return []
            start, end = unclosed.span()
            sql = sql[:start] + ' ' * (end - start) + sql[end:]


def _can_have_block(words: list[str]) -> bool:
    """Check if BEGIN after *words* starts a block, instead of being a name."""
    if not words:
        return True
    if words[0] in ('CREATE', 'ALTER'):
        previous = ''
        for word in words:
            # The user in DEFINER=role@localhost is not the type of the object.
            if previous != '=' and word in STORED_PROGRAMS | OTHER_OBJECTS:
                return word in STORED_PROGRAMS
            previous = word
        return False
    # A label
    return len(words) == 2 and words[1] == ':'


def _statement_ends(tokens: list[Token], sql: str, blocks: bool) -> list[int]:
    """Return the positions of the semicolons that end a statement."""
    if not blocks or not any(token.token_type == TokenType.BEGIN for token in tokens):
        return [token.start for token in tokens if token.token_type == TokenType.SEMICOLON]

    ends = []
    words: list[str] = []
    # For each open block, whether it is a CASE expression instead of statements
    blocks_open: list[bool] = []
    handler = False
    for index, token in enumerate(tokens):
        if token.token_type == TokenType.SEMICOLON and not blocks_open:
            ends.append(token.start)
            words = []
            continue
        previous = words[-1] if words else ''
        if token.token_type in QUOTED_TOKEN_TYPES or sql[token.start] == '`' or previous in ('@', '@@'):
            word = ''
        else:
            word = token.text.upper()
        if not blocks_open:
            if word == 'BEGIN' and previous != '.' and _can_have_block(words):
                following = tokens[index + 1].text.upper() if index + 1 < len(tokens) else ';'
                # BEGIN; and BEGIN WORK; start a transaction, not a block.
                if words or following not in (';', 'WORK'):
                    blocks_open.append(False)
        elif word == 'END' and previous != '.':
            blocks_open.pop()
        else:
            # DECLARE ... HANDLER FOR ... BEGIN has the statement after a condition.
            starts_statement = not blocks_open[-1] and (previous in STATEMENT_PREFIXES or (handler and word != 'FOR'))
            if word == 'CASE' and previous not in ('END', '.'):
                blocks_open.append(not starts_statement)
            elif word in BLOCK_STATEMENTS and starts_statement:
                blocks_open.append(False)
                handler = False
            elif word in (';', 'HANDLER'):
                handler = word == 'HANDLER'
        words.append(word)
    return ends


def _is_single_statement(sql: str) -> bool:
    return ';' not in sql.rstrip().removesuffix(';')


def split_statements(sql: str, tokens: list[Token] | None = None, *, blocks: bool = True) -> list[str]:
    """Split *sql* at the semicolons, but not in strings, names, comments and BEGIN blocks.

    The statements keep their text, with the semicolon and any comment after it.
    *tokens* are the sqlglot tokens of *sql*, if the caller already has them.
    If *blocks* is false, split at the semicolons in BEGIN blocks too.
    """
    if _is_single_statement(sql):
        statement = sql.strip()
        return [statement] if statement else []
    if tokens is None or '{#' in sql:
        tokens = _tokenize(sql)
    statements = []
    start = 0
    for semicolon in _statement_ends(tokens, sql, blocks):
        end = semicolon + 1
        if comments := TRAILING_COMMENTS_RE.match(sql, end):
            end = comments.end()
        statements.append(sql[start:end].strip())
        start = end
    if rest := sql[start:].strip():
        statements.append(rest)
    return statements


def iter_statements(sql: str, *, blocks: bool = True) -> Generator[str, None, None]:
    """Yield what split_statements() returns, reading only as far as needed."""
    start = 0
    size = len(sql) if _is_single_statement(sql) or '{#' in sql else CHUNK_SIZE
    while start + size < len(sql):
        chunk = sql[start : start + size]
        try:
            tokens = sqlglot.tokenize(chunk, read='mysql')
        except sqlglot.errors.TokenError:
            # A string or a comment may end in the next chunk.
            tokens = []
        statements = split_statements(chunk, tokens, blocks=blocks) if tokens else []
        # A comment after a statement may be cut in its "--".
        if statements and statements[-1] in ('-', '--'):
            statements.pop()
        # The last statement, or a comment after it, may go on in the next chunk.
        statements = statements[:-1]
        for statement in statements:
            start = sql.index(statement, start) + len(statement)
            yield statement
        if not statements:
            size *= 2
    yield from split_statements(sql[start:], blocks=blocks)
