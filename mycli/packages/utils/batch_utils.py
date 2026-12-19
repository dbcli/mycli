import re
from typing import IO, Generator

import sqlglot
from sqlglot.tokens import TokenType
import sqlparse

from mycli.packages.utils.sqlparse_utils import use_mysql_hash_comments

use_mysql_hash_comments()

MAX_MULTILINE_BATCH_STATEMENT = 5000

DELIMITER_RE = re.compile(r'^\s*delimiter\s+(\S+)\s*$', re.IGNORECASE)
# Client commands the vendor client ends at the newline, without a delimiter
LINE_COMMAND_RE = re.compile(r'^\s*(/?use|/?source|[/\\]u|[/\\]\.)\s+\S', re.IGNORECASE)
EXECUTABLE_COMMENT_RE = re.compile(r'/\*M?!')


def _has_tokens(text: str) -> bool:
    try:
        return bool(sqlglot.tokenize(text, read='mysql'))
    except sqlglot.errors.TokenError:
        return True


def _is_statement(text: str) -> bool:
    # sqlglot reads an executable comment such as /*!50003 ... */ or
    # /*M!100616 ... */ as a plain comment, but the server runs it
    return _has_tokens(text) or EXECUTABLE_COMMENT_RE.search(text) is not None
  

def _ends_with_custom_delimiter(statement: str, delimiter: str) -> bool:
    if not statement.endswith(delimiter):
        return False
    # Probe the same position with a semicolon so the tokenizer needn't
    # recognize arbitrary delimiters. A comment can hide it after an earlier ';'.
    body = statement[: -len(delimiter)]
    try:
        tokens = sqlglot.tokenize(body + ';', read='mysql')
    except sqlglot.errors.TokenError:
        return False
    return bool(tokens) and tokens[-1].token_type == TokenType.SEMICOLON and tokens[-1].start == len(body)


def statements_from_filehandle(file_h: IO) -> Generator[tuple[str, int], None, None]:
    statements = ''
    line_counter = 0
    batch_counter = 0
    delimiter = ';'
    for batch_text in file_h:
        line_counter += 1
        if line_counter > MAX_MULTILINE_BATCH_STATEMENT:
            raise ValueError(f'Saw single input statement greater than {MAX_MULTILINE_BATCH_STATEMENT} lines; assuming a parsing error.')
        # DELIMITER is a client command, as in the mysql client: switch delimiters, don't send it
        delimiter_match = DELIMITER_RE.match(batch_text)
        if delimiter_match and not _has_tokens(statements):
            delimiter = delimiter_match.group(1)
            statements = ''
            line_counter = 0
            continue
        if LINE_COMMAND_RE.match(batch_text) and not _has_tokens(statements):
            command = batch_text.strip()
            terminated = command.endswith(delimiter)
            if not terminated or delimiter != ';':
                # A source filename can contain SQL comment markers such as '#'.
                if terminated:
                    command = command[: -len(delimiter)].rstrip()
                yield (command, batch_counter)
                batch_counter += 1
                statements = ''
                line_counter = 0
                continue
        statements += batch_text
        if delimiter != ';':
            statement = statements.rstrip()
            # A custom delimiter is only recognized at the end of a line, so
            # two statements on one line are sent together as one
            if _ends_with_custom_delimiter(statement, delimiter):
                yield (statement[: -len(delimiter)].strip(), batch_counter)
                batch_counter += 1
                statements = ''
                line_counter = 0
            continue
        try:
            tokens = sqlglot.tokenize(statements, read='mysql')
            if not tokens:
                continue
            if tokens[-1].token_type == TokenType.SEMICOLON:
                # The advantage of sqlparse for splitting is that it preserves the input.
                # https://github.com/tobymao/sqlglot/issues/2587#issuecomment-1823109501
                for statement in sqlparse.split(statements):
                    # A comment-only chunk, such as the "-- Dump completed on ..." line
                    # that ends a mysqldump file, is not a statement: the server would
                    # reject it as an empty query
                    if not _is_statement(statement):
                        continue
                    yield (statement, batch_counter)
                    batch_counter += 1
                statements = ''
                line_counter = 0
            elif len(tokens) > 1 and tokens[-2].text == '\\' and tokens[-1].text in ('G', 'g'):
                # \G and \g end a statement too, as in the vendor client
                yield (statements.strip(), batch_counter)
                batch_counter += 1
                statements = ''
                line_counter = 0
        except sqlglot.errors.TokenError:
            continue
    if statements:
        for statement in sqlparse.split(statements):
            if not _is_statement(statement):
                continue
            yield (statement, batch_counter)
            batch_counter += 1
