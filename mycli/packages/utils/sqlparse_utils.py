from __future__ import annotations

from typing import Any

from sqlparse import keywords
from sqlparse.engine import filter_stack
from sqlparse.engine.statement_splitter import StatementSplitter
from sqlparse.lexer import Lexer
from sqlparse.tokens import Comment, Keyword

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


# What the first of these words in a CREATE or ALTER statement names is what
# the statement creates.  Only the first five can have a BEGIN block.
STORED_PROGRAMS = {'PROCEDURE', 'FUNCTION', 'TRIGGER', 'EVENT', 'PACKAGE'}
OTHER_OBJECTS = {'TABLE', 'VIEW', 'INDEX', 'DATABASE', 'SCHEMA', 'USER', 'ROLE', 'SEQUENCE', 'SERVER', 'TABLESPACE'}
# MariaDB also runs these outside of a stored program.
COMPOUND_STATEMENTS = {'BEGIN', 'IF', 'CASE', 'LOOP', 'WHILE', 'REPEAT', 'FOR'}


class MySQLStatementSplitter(StatementSplitter):
    """Take BEGIN for the start of a block only where MySQL does.

    BEGIN is not a reserved word, so it can be the name of a column.  sqlparse
    doesn't end a statement at a semicolon after such a name.
    """

    def _change_splitlevel(self, ttype: Any, value: str) -> int:
        if ttype in Keyword and value.upper() == 'BEGIN' and not self._can_start_block():
            return 0
        return super()._change_splitlevel(ttype, value)

    def _can_start_block(self) -> bool:
        words = (token.value.upper() for token in self.tokens if not (token.is_whitespace or token.ttype in Comment))
        first_word = next(words, None)
        if first_word is None or first_word in COMPOUND_STATEMENTS:
            return True
        if first_word.startswith(('CREATE', 'ALTER')):
            for word in words:
                if word == '=':
                    # Skip the user in DEFINER=role@localhost.
                    next(words, None)
                elif word in STORED_PROGRAMS | OTHER_OBJECTS:
                    return word in STORED_PROGRAMS
            return True
        # A label, as in "label: BEGIN".
        return next(words, None) == ':'


def use_mysql_lexer_patterns() -> None:
    """Make the shared sqlparse lexer read "#comment", END REPEAT and strings as MySQL does.

    Also replace the statement splitter, to read BEGIN as MySQL does.
    """
    patterns = [(MYSQL_LEXER_PATTERNS.get(pattern, pattern), token_type) for pattern, token_type in keywords.SQL_REGEX]
    Lexer.get_default_instance().set_SQL_REGEX(patterns)
    filter_stack.StatementSplitter = MySQLStatementSplitter  # type: ignore[misc]
