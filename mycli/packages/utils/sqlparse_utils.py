from __future__ import annotations

from sqlparse import keywords
from sqlparse.lexer import Lexer

# MySQL reads "#" followed by anything as the start of a comment, and "#" is
# not part of a name or an operator. sqlparse only starts a "#" comment when
# the "#" is followed by a space, and lets a name or an operator run on into it.
MYSQL_LEXER_PATTERNS = {
    r'(--|# ).*?(\r\n|\r|\n|$)': r'(--|#).*?(\r\n|\r|\n|$)',
    r'\w[$#\w]*': r'\w[$\w]*',
    r'[+/@#%^&|^-]+': r'[+/@%^&|^-]+',
}


def use_mysql_hash_comments() -> None:
    """Make the shared sqlparse lexer read "#comment" as a comment, as MySQL does."""
    patterns = [(MYSQL_LEXER_PATTERNS.get(pattern, pattern), token_type) for pattern, token_type in keywords.SQL_REGEX]
    Lexer.get_default_instance().set_SQL_REGEX(patterns)
