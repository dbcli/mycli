import re
from typing import IO, Generator

import sqlglot
from sqlglot.tokens import TokenType

from mycli.packages.utils.split_utils import split_statements
from mycli.packages.utils.terminator import EXPANDED, HORIZONTAL

# Changed by max_statement_lines under [batch] in ~/.myclirc.
MAX_MULTILINE_BATCH_STATEMENT = 100_000

# As at the prompt, only single and double quotes can enclose a delimiter with spaces.
DELIMITER_RE = re.compile(r"""^\s*delimiter\s+(?:'([^']+)'|"([^"]+)"|(\S+))\s*$""", re.IGNORECASE)
# Client commands the vendor client ends at the newline, without a delimiter
LINE_COMMAND_RE = re.compile(r'^\s*(/?use|/?source|[/\\]u|[/\\]\.)\s+\S', re.IGNORECASE)
# A line can only end a statement if it has a ';' or G with nothing but whitespace or
# a comment after it, or if it closes a block comment, which can follow an earlier ';'.
# sqlglot also reads {# #} as a comment, and a quoted G after a backslash as \G.
STATEMENT_END_RE = re.compile(r'''(;|g['"`]?)\s*(--|#|$)|\*/|#\}''', re.IGNORECASE)
# Find an unclosed quote or block comment using the same rules as sqlglot's MySQL tokenizer.
OPEN_DELIMITER_RE = re.compile(
    r"""'(?:''|\\.|[^'\\]++)*+'|"(?:""|\\.|[^"\\]++)*+"|`(?:``|[^`]++)*+`|/\*(?:[^*]|\*(?!/))*+\*/|\{\#(?:[^#]|#(?!\}))*+\#\}|(?:\#|--)[^\r\n]*+|(?P<open>['"`]|/\*|\{\#)""",
    re.DOTALL,
)
CLOSING_DELIMITERS = {
    '/*': '*/',
    '{#': '#}',
}
EXECUTABLE_COMMENT_RE = re.compile(r'/\*M?!')


def set_max_statement_lines(lines: int) -> None:
    global MAX_MULTILINE_BATCH_STATEMENT
    MAX_MULTILINE_BATCH_STATEMENT = lines


def _has_tokens(text: str) -> bool:
    try:
        return bool(sqlglot.tokenize(text, read='mysql'))
    except sqlglot.errors.TokenError:
        return True


def _has_semicolon(text: str) -> bool:
    try:
        return any(token.token_type == TokenType.SEMICOLON for token in sqlglot.tokenize(text, read='mysql'))
    except sqlglot.errors.TokenError:
        return ';' in text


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


def _is_statement(text: str) -> bool:
    # sqlglot reads an executable comment such as /*!50003 ... */ or
    # /*M!100616 ... */ as a plain comment, but the server runs it
    if not text.lstrip().startswith(('--', '#', '/*')):
        # don't tokenize a long statement again
        return True
    return _has_tokens(text) or EXECUTABLE_COMMENT_RE.search(text) is not None


def statements_from_filehandle(file_h: IO) -> Generator[tuple[str, int], None, None]:
    statements = ''
    line_counter = 0
    batch_counter = 0
    delimiter = ';'
    scanned = 0
    closer = ''
    has_tokens = False
    for batch_text in file_h:
        line_counter += 1
        if MAX_MULTILINE_BATCH_STATEMENT and line_counter > MAX_MULTILINE_BATCH_STATEMENT:
            raise ValueError(
                f'Saw single input statement greater than {MAX_MULTILINE_BATCH_STATEMENT} lines; assuming a parsing error. '
                'See max_statement_lines under [batch] in ~/.myclirc.'
            )
        # DELIMITER is a client command, as in the mysql client: switch delimiters, don't send it
        delimiter_match = DELIMITER_RE.match(batch_text)
        if delimiter_match and not has_tokens and not closer and not _has_tokens(statements[scanned:]):
            delimiter = delimiter_match[1] or delimiter_match[2] or delimiter_match[3]
            statements = ''
            line_counter = 0
            scanned = 0
            closer = ''
            has_tokens = False
            continue
        if LINE_COMMAND_RE.match(batch_text) and not has_tokens and not closer and not _has_tokens(statements[scanned:]):
            command = batch_text.strip()
            terminated = command.endswith(delimiter)
            # `use` and `source` need no semicolon: they end where their line ends.
            # If the line does have a semicolon, the SQL after that semicolon may
            # continue on the next line, so don't end the statement here. The
            # exception is a line whose last command is another `use` or `source`.
            if delimiter != ';' or not _has_semicolon(command) or (not terminated and LINE_COMMAND_RE.match(split_statements(command)[-1])):
                # A source filename can contain SQL comment markers such as '#'.
                if terminated:
                    command = command[: -len(delimiter)].rstrip()
                yield (command, batch_counter)
                batch_counter += 1
                statements = ''
                line_counter = 0
                scanned = 0
                closer = ''
                has_tokens = False
                continue
        statements += batch_text
        if delimiter != ';':
            # Check the current line before copying the whole statement.
            if not batch_text.rstrip().endswith(delimiter):
                continue
            statement = statements.rstrip()
            # A custom delimiter is only recognized at the end of a line, so
            # two statements on one line are sent together as one
            if _ends_with_custom_delimiter(statement, delimiter):
                yield (statement[: -len(delimiter)].strip(), batch_counter)
                batch_counter += 1
                statements = ''
                line_counter = 0
                scanned = 0
                closer = ''
                has_tokens = False
            continue
        # Wait for the matching quote or comment closer before re-tokenizing.
        if closer:
            if closer not in batch_text:
                continue
            closer = ''
        # Tokenizing everything again for every line is slow for long statements.
        if not STATEMENT_END_RE.search(batch_text):
            continue
        try:
            tokens = sqlglot.tokenize(statements[scanned:], read='mysql')
            if not tokens:
                scanned = len(statements)
                continue
            if tokens[-1].token_type == TokenType.SEMICOLON:
                for statement in split_statements(statements, tokens if scanned == 0 else None):
                    if not _is_statement(statement):
                        continue
                    yield (statement, batch_counter)
                    batch_counter += 1
                statements = ''
                line_counter = 0
                scanned = 0
                closer = ''
                has_tokens = False
            elif len(tokens) > 1 and tokens[-2].text == '\\' and f'\\{tokens[-1].text}' in (EXPANDED.text, HORIZONTAL.text):
                # \G and \g end a statement too, as in the vendor client
                yield (statements.strip(), batch_counter)
                batch_counter += 1
                statements = ''
                line_counter = 0
                scanned = 0
                closer = ''
                has_tokens = False
            elif tokens[-1].token_type == TokenType.COMMA:
                # A trailing comma keeps the next line inside the current statement.
                scanned += tokens[-1].start
                has_tokens = True
        except sqlglot.errors.TokenError:
            opened = next((match['open'] for match in OPEN_DELIMITER_RE.finditer(statements, scanned) if match['open']), '')
            closer = CLOSING_DELIMITERS.get(opened, opened)
            continue
    if statements:
        for statement in split_statements(statements):
            if not _is_statement(statement):
                continue
            yield (statement, batch_counter)
            batch_counter += 1
