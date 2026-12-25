from __future__ import annotations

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


def use_mysql_lexer_patterns() -> None:
    """Make the shared sqlparse lexer read "#comment", END REPEAT and strings as MySQL does."""
    patterns = [(MYSQL_LEXER_PATTERNS.get(pattern, pattern), token_type) for pattern, token_type in keywords.SQL_REGEX]
    Lexer.get_default_instance().set_SQL_REGEX(patterns)
