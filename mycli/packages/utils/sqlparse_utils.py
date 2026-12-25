from __future__ import annotations

import re

import sqlglot
from sqlglot.tokens import Token
import sqlparse
from sqlparse import keywords
from sqlparse.lexer import Lexer

# MySQL reads "#" followed by anything as the start of a comment, and "#" is
# not part of a name or an operator. sqlparse only starts a "#" comment when
# the "#" is followed by a space, and lets a name or an operator run on into it.
#
# sqlparse also doesn't know "END REPEAT", and takes its END for the end of the
# enclosing BEGIN block, so it splits a stored routine after a REPEAT loop.
#
# A backslash escapes any character in a string, also another backslash.
# sqlparse only knows an escaped quote, so 'C:\\' ran on into the next string.
MYSQL_LEXER_PATTERNS = {
    r'(--|# ).*?(\r\n|\r|\n|$)': r'(--|#).*?(\r\n|\r|\n|$)',
    r'\w[$#\w]*': r'\w[$\w]*',
    r'[+/@#%^&|^-]+': r'[+/@%^&|^-]+',
    r'END(\s+IF|\s+LOOP|\s+WHILE|\s+FOR|\s+CASE)?\b': r'END(\s+IF|\s+LOOP|\s+WHILE|\s+FOR|\s+CASE|\s+REPEAT)?\b',
    r"'(''|\\'|[^'])*'": r"'(''|\\[\s\S]|[^'\\])*'",
    r'"(""|\\"|[^"])*"': r'"(""|\\[\s\S]|[^"\\])*"',
}

# sqlparse ends a statement at a semicolon, and at an upper-case GO. It also starts
# a comment at "--" without a space after it, which MySQL and sqlglot don't.
STATEMENT_SEPARATOR_RE = re.compile(r';|GO\b|--(?!\s)')


def use_mysql_lexer_patterns() -> None:
    """Make the shared sqlparse lexer read "#comment", END REPEAT and strings as MySQL does."""
    patterns = [(MYSQL_LEXER_PATTERNS.get(pattern, pattern), token_type) for pattern, token_type in keywords.SQL_REGEX]
    Lexer.get_default_instance().set_SQL_REGEX(patterns)


def is_single_statement(sql: str, tokens: list[Token] | None = None) -> bool:
    """Check if there is no separator before the end, except in strings and quoted names."""
    body = sql.strip().removesuffix(';')
    separators = len(STATEMENT_SEPARATOR_RE.findall(body))
    if not separators:
        return True
    if tokens is None:
        try:
            tokens = sqlglot.tokenize(sql, read='mysql')
        except sqlglot.errors.TokenError:
            return False
    quoted = (sql[token.start : token.end + 1] for token in tokens if sql[token.start] in '\'"`')
    return separators == sum(len(STATEMENT_SEPARATOR_RE.findall(text)) for text in quoted)


def split_statements(sql: str, tokens: list[Token] | None = None) -> list[str]:
    """Return what sqlparse.split() does, but don't lex a single statement with sqlparse.

    That is slow for a long statement, such as an INSERT with many rows.
    """
    if is_single_statement(sql, tokens):
        statement = sql.strip()
        return [statement] if statement else []
    return sqlparse.split(sql)
