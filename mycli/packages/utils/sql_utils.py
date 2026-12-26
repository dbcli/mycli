from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
import re
import sys
from typing import Any, Generator, Literal

import sqlglot
from sqlglot.optimizer.scope import traverse_scope
import sqlglot.tokens
from sqlglot.tokens import TokenType
import sqlparse
from sqlparse.sql import Function, Identifier, IdentifierList, Token, TokenList
from sqlparse.tokens import DML, Assignment, Comment, Keyword, Name, Operator, Punctuation, Whitespace

from mycli.packages.utils.split_utils import split_statements
from mycli.packages.utils.sqlparse_utils import use_mysql_lexer_patterns

sqlparse.engine.grouping.MAX_GROUPING_DEPTH = None  # type: ignore[assignment]
sqlparse.engine.grouping.MAX_GROUPING_TOKENS = None  # type: ignore[assignment]
use_mysql_lexer_patterns()

cleanup_regex: dict[str, re.Pattern] = {
    # This matches only alphanumerics and underscores.
    "alphanum_underscore": re.compile(r"(?<!\w)(\w+)$"),
    # This matches everything except spaces, parens, colon, and comma
    "many_punctuations": re.compile(r"(?<![^():,\s])([^():,\s]+)$"),
    # This matches everything except spaces, parens, colon, comma, and period
    "most_punctuations": re.compile(r"(?<![^\.():,\s])([^\.():,\s]+)$"),
    # This matches everything except a space.
    "all_punctuations": re.compile(r"(?<!\S)(\S+)$"),
}


_JOIN_KEYWORDS: frozenset[str] = frozenset({
    'JOIN',
    'INNER JOIN',
    'LEFT JOIN',
    'LEFT OUTER JOIN',
    'RIGHT JOIN',
    'RIGHT OUTER JOIN',
    'FULL JOIN',
    'FULL OUTER JOIN',
    'CROSS JOIN',
    'STRAIGHT_JOIN',
    'NATURAL JOIN',
    'NATURAL INNER JOIN',
    'NATURAL LEFT JOIN',
    'NATURAL LEFT OUTER JOIN',
    'NATURAL RIGHT JOIN',
    'NATURAL RIGHT OUTER JOIN',
})

# These start the clauses of a query.
_CLAUSE_KEYWORDS: frozenset[str] = _JOIN_KEYWORDS | {
    'BY',
    'DISTINCT',
    'FROM',
    'GROUP BY',
    'HAVING',
    'INTO',
    'LIMIT',
    'ON',
    'ORDER BY',
    'SELECT',
    'SET',
    'UPDATE',
    'VALUES',
    'WHERE',
}

_SET_OPERATORS: frozenset[str] = frozenset({'UNION', 'UNION ALL', 'INTERSECT', 'EXCEPT'})


@dataclass
class _QueryLevel:
    """A level of parentheses, and the current query in it."""

    opening: int
    start: int
    end: int = sys.maxsize
    closing: int = sys.maxsize
    is_query: bool = False
    clause: str = ''


def last_word(
    text: str,
    include: Literal[
        'alphanum_underscore',
        'many_punctuations',
        'most_punctuations',
        'all_punctuations',
    ] = 'alphanum_underscore',
) -> str:
    r"""
    Find the last word in a sentence.

    >>> last_word('abc')
    'abc'
    >>> last_word(' abc')
    'abc'
    >>> last_word('')
    ''
    >>> last_word(' ')
    ''
    >>> last_word('abc ')
    ''
    >>> last_word('abc def')
    'def'
    >>> last_word('abc def ')
    ''
    >>> last_word('abc def;')
    ''
    >>> last_word('bac $def')
    'def'
    >>> last_word('bac $def', include='most_punctuations')
    '$def'
    >>> last_word('bac \def', include='most_punctuations')
    '\\\\def'
    >>> last_word('bac \def;', include='most_punctuations')
    '\\\\def;'
    >>> last_word('bac::def', include='most_punctuations')
    'def'
    """

    if not text:  # Empty string
        return ""

    if text[-1].isspace():
        return ""
    else:
        regex = cleanup_regex[include]
        matches = regex.search(text)
        if matches:
            return matches.group(0)
        else:
            return ""


# This code is borrowed from sqlparse example script.
# <url>
def is_subselect(parsed: TokenList) -> bool:
    if not parsed.is_group:
        return False
    for item in parsed.tokens:
        if item.ttype is DML and item.value.upper() in ("SELECT", "INSERT", "UPDATE", "CREATE", "DELETE"):
            return True
    return False


def get_last_select(parsed: TokenList) -> TokenList:
    """
    Takes a parsed sql statement and returns the last select query where applicable.

    The intended use case is for when giving table suggestions based on columns, where
    we only want to look at the columns from the most recent select. This works for a single
    select query, or one or more sub queries (the useful part).

    The custom logic is necessary because the typical sqlparse logic for things like finding
    sub selects (i.e. is_subselect) only works on complete statements, such as:

    * select c1 from t1;

    However when suggesting tables based on columns, we only have partial select statements, i.e.:

    * select c1
    * select c1 from (select c2)

    So given the above, we must parse them ourselves as they are not viewed as complete statements.

    Returns a TokenList of the last select statement's tokens.
    """
    select_indexes: list[int] = []

    for token in parsed:
        if token.match(DML, "select"):  # match is case insensitive
            select_indexes.append(parsed.token_index(token))

    last_select = TokenList()

    if select_indexes:
        last_select = TokenList(parsed[select_indexes[-1] :])

    return last_select


def extract_from_part(parsed: TokenList, stop_at_punctuation: bool = True) -> Generator[Any, None, None]:
    tbl_prefix_seen = False
    for item in parsed.tokens:
        is_join = item.ttype is Keyword and ' '.join(item.value.upper().split()) in _JOIN_KEYWORDS
        if tbl_prefix_seen:
            if is_subselect(item):
                yield from extract_from_part(item, stop_at_punctuation)
            elif stop_at_punctuation and item.ttype is Punctuation:
                return None
            # Multiple JOINs in the same query won't work properly since
            # "ON" is a keyword and will trigger the next elif condition.
            # So instead of stooping the loop when finding an "ON" skip it
            # eg: 'SELECT * FROM abc JOIN def ON abc.id = def.abc_id JOIN ghi'
            elif item.ttype is Keyword and item.value.upper() == "ON":
                tbl_prefix_seen = False
                continue
            # An incomplete nested select won't be recognized correctly as a
            # sub-select. eg: 'SELECT * FROM (SELECT id FROM user'. This causes
            # the second FROM to trigger this elif condition resulting in a
            # StopIteration. So we need to ignore the keyword if the keyword
            # FROM.
            # Also 'SELECT * FROM abc JOIN def' will trigger this elif
            # condition. So we need to ignore the keyword JOIN and its variants
            # INNER JOIN, FULL OUTER JOIN, etc.
            # 'LOAD DATA INFILE "f" INTO TABLE abc' has two prefixes in a row.
            elif item.ttype is Keyword and item.value.upper() not in ("FROM", "TABLE") and not is_join:
                return None
            else:
                yield item
        elif is_join or (
            (item.ttype is Keyword or item.ttype is Keyword.DML) and item.value.upper() in ("COPY", "FROM", "INTO", "UPDATE", "TABLE")
        ):
            tbl_prefix_seen = True
        # 'SELECT a, FROM abc' will detect FROM as part of the column list.
        # So this check here is necessary.
        elif isinstance(item, IdentifierList):
            for identifier in item.get_identifiers():
                if identifier.ttype is Keyword and identifier.value.upper() == "FROM":
                    tbl_prefix_seen = True
                    break


def extract_table_identifiers(token_stream: Generator[Any, None, None]) -> Generator[tuple[str | None, str, str], None, None]:
    """yields tuples of (schema_name, table_name, table_alias)"""

    for item in token_stream:
        if isinstance(item, IdentifierList):
            for identifier in item.get_identifiers():
                # Sometimes Keywords (such as FROM ) are classified as
                # identifiers which don't have the get_real_name() method.
                try:
                    schema_name = identifier.get_parent_name()
                    real_name = identifier.get_real_name()
                except AttributeError:
                    continue
                if real_name:
                    yield (schema_name, real_name, identifier.get_alias())
        elif isinstance(item, Identifier):
            real_name = item.get_real_name()
            schema_name = item.get_parent_name()

            if real_name:
                yield (schema_name, real_name, item.get_alias())
            else:
                name = item.get_name()
                yield (None, name, item.get_alias() or name)
        elif isinstance(item, Function):
            yield (None, item.get_name(), item.get_name())


# extract_tables is inspired from examples in the sqlparse lib.
def extract_tables(sql: str) -> list[tuple[str | None, str, str]]:
    """Extract the table names from an SQL statement.

    Returns a list of (schema, table, alias) tuples

    """
    parsed = sqlparse.parse(sql)
    if not parsed:
        return []

    # INSERT statements must stop looking for tables at the sign of first
    # Punctuation. eg: INSERT INTO abc (col1, col2) VALUES (1, 2)
    # abc is the table name, but if we don't stop at the first lparen, then
    # we'll identify abc, col1 and col2 as table names.
    insert_stmt = parsed[0].token_first().value.lower() == "insert"
    stream = extract_from_part(parsed[0], stop_at_punctuation=insert_stmt)
    return list(extract_table_identifiers(stream))


def isolate_queries(sql: str, position: int) -> list[str]:
    """Return the query at a position, followed by the queries around it.

    Set operators such as UNION separate queries. The queries around a
    sub-select are returned without it, and only if it can use their tables,
    which is not the case in a FROM clause or a CTE.
    """
    levels = [_QueryLevel(0, 0, is_query=True)]
    levels_at_position: list[_QueryLevel] = []
    offset = 0
    for ttype, value in sqlparse.lexer.tokenize(sql):
        if offset >= position and not levels_at_position:
            levels_at_position = levels.copy()
        keyword = ' '.join(value.upper().split()) if ttype in Keyword else ''
        level = levels[-1]
        next_offset = offset + len(value)
        if value == '(':
            levels.append(_QueryLevel(next_offset, next_offset))
        elif value == ')' and len(levels) > 1:
            levels.pop()
            level.closing = offset
            level.end = min(level.end, offset)
        elif value == ';':
            if levels_at_position:
                sql = sql[:offset]
                break
            levels = [_QueryLevel(next_offset, next_offset, is_query=True)]
        elif keyword in _SET_OPERATORS:
            if levels_at_position:
                level.end = min(level.end, offset)
            else:
                level.start = next_offset
        elif keyword and not levels_at_position:
            if keyword in ('ORDER BY', 'UPDATE'):
                # After a UNION, these use the names of its first query.
                level.start = level.opening
            if keyword == 'SELECT':
                level.is_query = True
            if keyword in _CLAUSE_KEYWORDS or keyword in ('LATERAL', 'WITH'):
                level.clause = keyword
        offset = next_offset

    queries: list[str] = []
    inner: _QueryLevel | None = None
    for level in reversed(levels_at_position or levels):
        if inner and (level.clause in _JOIN_KEYWORDS or level.clause in ('FROM', 'WITH')):
            break
        if level.is_query:
            if inner:
                queries.append(sql[level.start : inner.opening] + sql[inner.closing : level.end])
            else:
                queries.append(sql[level.start : level.end])
            inner = level
    return queries


def extract_tables_at_position(sql: str, position: int) -> list[tuple[str | None, str, str]]:
    """Extract the tables that can be used at a position in an SQL statement.

    Returns a list of (schema, table, alias) tuples

    """
    tables = (table for query in isolate_queries(sql, position) for table in extract_tables(query))
    return list(dict.fromkeys(tables))


def extract_columns_from_select(sql: str) -> list[str]:
    """
    Extract the column names from a select SQL statement.

    Returns a list of columns.
    """
    parsed = sqlparse.parse(sql)
    if not parsed:
        return []

    statement = get_last_select(parsed[0])

    # if there is no select, skip checking for columns
    if not statement:
        return []

    columns = []

    # Loops through the tokens (pieces) of the SQL statement.
    # Once it finds the SELECT token (generally first), it
    # will then start looking for columns from that point on.
    # The get_real_name() function returns the real column name
    # even if an alias is used.
    found_select = False
    for token in statement.tokens:
        if token.ttype is DML and token.value.upper() == 'SELECT':
            found_select = True
        elif found_select:
            if isinstance(token, IdentifierList):
                # multiple columns
                for identifier in token.get_identifiers():
                    if isinstance(identifier, Identifier):
                        column = identifier.get_real_name()
                    elif isinstance(identifier, Token):
                        column = identifier.value
                    else:
                        continue
                    columns.append(column)
            elif isinstance(token, Identifier):
                # single column
                column = token.get_real_name()
                columns.append(column)
            elif token.ttype is Keyword:
                break

            if columns:
                break
    return columns


def extract_tables_from_complete_statements(sql: str) -> list[tuple[str | None, str, str | None]]:
    """Extract the table names from a complete and valid series of SQL
    statements.

    Returns a list of (schema, table, alias) tuples

    """
    # sqlglot chokes entirely on things like "\T" that it doesn't know about,
    # but is much better at extracting table names from complete statements.
    # sqlparse can extract the series of statements, though it also doesn't
    # understand "\T".
    roughly_parsed = sqlparse.parse(sql)
    if not roughly_parsed:
        return []

    finely_parsed = []
    for rough_statement in roughly_parsed:
        try:
            finely_parsed.append(sqlglot.parse_one(str(rough_statement), read='mysql'))
        except sqlglot.errors.ParseError:
            pass

    tables = []
    for fine_statement in finely_parsed:
        cte_references: set[int] = set()
        for scope in traverse_scope(fine_statement):
            cte_names = {name.lower() for name in scope.cte_sources}
            cte_references.update(id(table) for table in scope.tables if not table.db and table.name.lower() in cte_names)
        for identifier in fine_statement.find_all(sqlglot.exp.Table):
            if id(identifier) in cte_references:
                continue
            tables.append((
                None if identifier.db == '' else identifier.db,
                identifier.name,
                None if identifier.alias == '' else identifier.alias,
            ))

    return tables


def _without_typed_word(tokens: list[Token]) -> list[Token]:
    """Remove a word at the very end, which is still being typed, and a NOT before it.

    sqlparse can call the word a keyword, although it is a name or the start of one.
    """
    is_typing = True
    for index, token in reversed(list(enumerate(tokens))):
        if token.is_whitespace or token.ttype in Comment:
            is_typing = False
        elif is_typing and (token.is_keyword or token.ttype in Name or token.value in ('.', '`')):
            continue
        elif token.value.upper() != 'NOT':
            return tokens[: index + 1]
    return []


def _ends_with_operator(tokens: list[Token]) -> bool:
    """Check if the last token is an operator or a comma."""
    if not tokens:
        return False
    token = tokens[-1]
    return token.ttype in Operator or token.ttype in Assignment or token.value == ',' or token.value.upper() in ('AND', 'OR', 'BETWEEN')


def _starts_clause(token: Token) -> bool:
    return token.value == '(' or ' '.join(token.value.upper().split()) in _CLAUSE_KEYWORDS


def _find_clause_keyword(tokens: list[Token]) -> Token | None:
    """Find the keyword that starts the clause of an operand at the end of a query.

    The operands before it are skipped. They can contain keywords too, since
    sqlparse also uses that type for AS, NULL and many column names such as
    "type". A closed parenthesis, such as a subquery, is skipped as a whole.
    """
    first = next((token for token in tokens if not (token.is_whitespace or token.ttype in Comment)), None)
    if first is None or first.value.upper() in ('GRANT', 'REVOKE'):
        return None
    if first.ttype is not DML and not any(token.normalized == 'SELECT' for token in tokens):
        return None

    tokens = _without_typed_word(tokens)
    if not (_ends_with_operator(tokens) or (tokens and _starts_clause(tokens[-1]))):
        return None

    depth = 0
    for index, token in reversed(list(enumerate(tokens))):
        if token.value == ')':
            depth += 1
        elif depth:
            if token.value == '(':
                depth -= 1
        elif token.value.upper() == 'VALUES' and _ends_with_operator(_without_typed_word(tokens[:index])):
            # The VALUES() function in ON DUPLICATE KEY UPDATE.
            continue
        elif _starts_clause(token):
            return token
    return None


def find_prev_keyword(sql: str) -> tuple[Token | None, str]:
    """Find the last sql keyword in an SQL statement

    Returns the value of the last keyword, and the text of the query with
    everything after the last keyword stripped
    """
    if not sql.strip():
        return None, ""

    parsed = sqlparse.parse(sql)[0]
    flattened = list(parsed.flatten())

    logical_operators = ("AND", "OR", "NOT", "BETWEEN")
    clause_keyword = _find_clause_keyword(flattened)

    for t in reversed(flattened) if clause_keyword is None else [clause_keyword]:
        # ASC and DESC only qualify the expression before them, so look past
        # them to the clause they belong to, such as ORDER BY.
        if t.ttype is Keyword.Order:
            continue
        if t.value == "(" or (t.is_keyword and (t.value.upper() not in logical_operators)):
            # Find the location of token t in the original parsed statement
            # We can't use parsed.token_index(t) because t may be a child token
            # inside a TokenList, in which case token_index thows an error
            # Minimal example:
            #   p = sqlparse.parse('select * from foo where bar')
            #   t = list(p.flatten())[-3]  # The "Where" token
            #   p.token_index(t)  # Throws ValueError: not in list
            idx = flattened.index(t)

            # Combine the string values of all tokens in the original list
            # up to and including the target keyword token t, to produce a
            # query string with everything after the keyword token removed
            text = "".join(tok.value for tok in flattened[: idx + 1])
            return t, text

    return None, ""


EXECUTABLE_COMMENT_PATTERN = re.compile(r'/\*M?!(?:\d{5,6})?(.*)\*/', re.DOTALL | re.IGNORECASE)
PLAIN_WORD_PATTERN = re.compile(r'\w+(?=\s|\Z)')
QUOTED_TOKEN_TYPES = (TokenType.IDENTIFIER, TokenType.STRING)
# One assignment of an UPDATE, such as "t . a = 1".
ASSIGNMENT_PATTERN = re.compile(r'[^\s.=]\S* (?:\. \S+ ){0,2}:?= .*')
# Words which don't belong between SET and WHERE, unless something is wrong.
UNEXPECTED_IN_ASSIGNMENT = frozenset([
    'as',
    'begin',
    'by',
    'delete',
    'from',
    'into',
    'join',
    'limit',
    'order',
    'select',
    'set',
    'table',
    'update',
    'with',
])
# The statements that can follow a WITH clause.
MAIN_VERBS = frozenset(['select', 'insert', 'replace', 'update', 'delete', 'merge', 'upsert'])


def unwrap_executable_comments(sql: str) -> str:
    """Replace each /*! ... */ and /*M! ... */ comment with its body.

    The server runs the body of these comments, as in
    "/*!40000 DROP DATABASE IF EXISTS `db`*/", which is what mysqldump writes.
    Only real comment tokens are unwrapped, so string literals are left alone.
    """
    parts = []
    for ttype, value in sqlparse.lexer.tokenize(sql):
        match = EXECUTABLE_COMMENT_PATTERN.fullmatch(value) if ttype in Comment.Multiline else None
        parts.append(f' {match.group(1)} ' if match else value)
    return ''.join(parts)


def strip_comments(sql: str) -> str:
    """Strip SQL comments, but keep the text of executable comments."""
    return sqlparse.format(unwrap_executable_comments(sql), strip_comments=True)


def _split_at_delimiters(queries: str) -> list[str]:
    """Split at semicolons and at the current delimiter, and remove both from the ends.

    Text which is clearly a single query is not lexed.
    """
    # Imported here since special_commands imports this module.
    from mycli.packages.special_commands.io_commands import get_current_delimiter

    delimiter = get_current_delimiter()
    query = queries.strip().removesuffix(delimiter).removesuffix(';')
    if ';' not in query and delimiter not in query:
        return [query]
    # The server still runs each statement that ends in a semicolon when the
    # delimiter is another one.  Split the original text too, as the delimiter
    # can also occur by chance, such as "//" between two comments.
    split = [query.removesuffix(';') for query in split_statements(queries)]
    if delimiter != ';':
        by_delimiter = split_statements(queries.replace(delimiter, ';'), blocks=False)
        split += [query.removesuffix(';').replace(';', delimiter) for query in by_delimiter]
    return split


def _split_queries(text: str) -> list[str]:
    """Split the text into queries, with the queries of a favorite in place of the command which runs it."""
    # Imported here since special_commands imports this module.
    from mycli.packages.special_commands.io_commands import expand_favorite_run_command, is_favorite_save_command

    if is_favorite_save_command(text):
        return []  # The whole text is saved, and nothing runs.
    queries = []
    for query in _split_at_delimiters(text):
        favorite_query = expand_favorite_run_command(query)
        queries += [query] if favorite_query is None else _split_at_delimiters(favorite_query)
    return queries


def _first_word(query: str) -> str:
    """Return the first word of a query in lower case, without comments.

    Only the leading comments are lexed when a plain word follows them.
    """
    query = query.lower()
    position = 0
    for ttype, value in sqlparse.lexer.tokenize(query):
        # Optimizer hints have their own token types, and are kept by strip_comments().
        is_comment = ttype in (Comment.Single, Comment.Multiline) and not EXECUTABLE_COMMENT_PATTERN.fullmatch(value)
        if not is_comment and ttype not in Whitespace:
            break
        position += len(value)
    if match := PLAIN_WORD_PATTERN.match(query, position):
        return match.group()
    words = strip_comments(query).split()
    return words[0] if words else ''


def normalize_use(sql: str) -> str:
    """Rewrite a USE statement which the special command can't handle as it is.

    "/* c */ USE db", "USE\\ndb" and "USE db -- c" give "use db", for example.
    Other statements, and any with an executable comment, are returned unchanged.
    """
    # Without a comment, the special command also takes an unquoted name such as foo#bar.
    needs_rewrite = re.match(r'/\*|--|#|use(?:[^\S ]|`|.*?(?:/\*|[\s;`](?:--|#)))', sql, re.IGNORECASE | re.DOTALL)
    if not needs_rewrite or re.search(r'/\*M?!', sql):
        return sql
    tt = sqlglot.tokens.TokenType
    try:
        tokens = [token for token in sqlglot.tokenize(sql, read='mysql') if token.token_type != tt.SEMICOLON]
    except sqlglot.errors.TokenError:
        return sql
    # The server handles anything but a single name, and a name in ANSI quotes.
    if len(tokens) != 2 or tokens[0].token_type != tt.USE or tokens[1].token_type == tt.STRING:
        return sql
    return f'use {sql[tokens[1].start : tokens[1].end + 1]}'


def query_starts_with(query: str, prefixes: list[str]) -> bool:
    """Check if the query starts with any item from *prefixes*."""
    word = _first_word(query)
    return bool(word) and word in [prefix.lower() for prefix in prefixes]


def queries_start_with(queries: str, prefixes: list[str]) -> bool:
    """Check if any queries start with any item from *prefixes*."""
    for query in split_statements(queries):
        if query and query_starts_with(query, prefixes) is True:
            return True
    return False


# todo: handle "UPDATE LOW_PRIORITY" and "UPDATE IGNORE"
def query_is_single_table_update(query: str) -> bool:
    """Check if a query is a simple single-table UPDATE."""
    cleaned_query_for_parsing_only = sqlparse.format(query, strip_comments=True)
    cleaned_query_for_parsing_only = re.sub(r'\s+', ' ', cleaned_query_for_parsing_only).strip()
    if not cleaned_query_for_parsing_only:
        return False
    parsed = sqlparse.parse(cleaned_query_for_parsing_only)
    if not parsed:
        return False
    statement = parsed[0]
    try:
        retval = bool(
            statement[0].value.lower() == 'update'
            and statement[1].is_whitespace
            and ',' not in statement[2].value  # multiple tables
            and statement[3].is_whitespace
            and statement[4].value.lower() == 'set'
        )
    except IndexError:
        retval = False

    return retval


def _are_adjacent(token: sqlglot.tokens.Token, next_token: sqlglot.tokens.Token) -> bool:
    return token.end + 1 == next_token.start


def _update_has_where_clause(tokens: list[sqlglot.tokens.Token]) -> bool:
    """Check the tokens of an UPDATE after SET, without those in parentheses.

    Anything unusual before WHERE gives False.
    """
    words = ['`name`' if token.token_type in QUOTED_TOKEN_TYPES else token.text.lower() for token in tokens]
    if 'where' not in words:
        return False
    where_position = words.index('where')
    before = words[:where_position]
    if where_position + 1 == len(words) or words[where_position + 1] == '.':
        return False
    # sqlparse read "WHERE(" as a function, so this still gives a warning.
    if words[where_position + 1] == '(' and _are_adjacent(tokens[where_position], tokens[where_position + 1]):
        return False
    # A name or a value comes before WHERE, not a sign such as "@" or ".".
    if not before or not re.search(r'[\w`$)]$|^\d+\.$', before[-1]):
        return False
    if not UNEXPECTED_IN_ASSIGNMENT.isdisjoint(before) or before.count('case') != before.count('end'):
        return False
    assignments = ' '.join(before).split(' , ')
    return all(ASSIGNMENT_PATTERN.fullmatch(assignment) for assignment in assignments)


def _is_destructive_with_or_update(keywords: list[str], query: str) -> bool:
    """Check one query that starts with a WITH clause or with UPDATE.

    An UPDATE of a single table with a WHERE clause is not destructive.
    A query that is not understood counts as destructive.
    """
    unwrapped = unwrap_executable_comments(query) if '/*' in query else query
    try:
        tokens = sqlglot.tokenize(unwrapped, read='mysql')
    except sqlglot.errors.TokenError:
        return True

    # Subqueries, column lists and function arguments don't matter here.
    depth = 0
    outer_tokens = []
    for token in tokens:
        if token.token_type is TokenType.R_PAREN:
            depth -= 1
        if depth < 0 or token.token_type is TokenType.SEMICOLON:
            return True
        if depth == 0:
            outer_tokens.append(token)
        if token.token_type is TokenType.L_PAREN:
            depth += 1
    if depth:
        return True

    words = ['' if token.token_type in QUOTED_TOKEN_TYPES else token.text.lower() for token in outer_tokens]
    if words and words[0] == 'with':
        verbs: list[int] = []
        for index, word in enumerate(words):
            if word not in MAIN_VERBS:
                continue
            is_call = words[index + 1 : index + 2] == ['(']
            # Skip "FOR UPDATE", "ON DUPLICATE KEY UPDATE" and functions such as REPLACE().
            if verbs and (is_call or words[index - 1] in ('for', 'key')):
                continue
            # sqlparse didn't read "SELECT(" as a verb, so "SELECT(1) ... FOR UPDATE" still gives a warning.
            if is_call and word not in keywords and _are_adjacent(outer_tokens[index], outer_tokens[index + 1]):
                continue
            verbs.append(index)
        if not verbs:
            return 'with' in keywords
        destructive = [index for index in verbs if words[index] in keywords]
        if not destructive:
            return False
        if destructive[0] != verbs[0]:
            return True
        outer_tokens = outer_tokens[verbs[0] :]
        words = words[verbs[0] :]

    if not words or words[0] not in keywords:
        return False
    # The server version decides if the text in an executable comment counts.
    if words[0] != 'update' or 'set' not in words or unwrapped != query:
        return True
    # MySQL reads "--x" as two signs, and other tools as a comment.
    if any(token.text == after.text == '-' and _are_adjacent(token, after) for token, after in pairwise(tokens)):
        return True
    set_position = words.index('set')
    up_to_set = query[outer_tokens[0].start : outer_tokens[set_position].end + 1]
    return not (query_is_single_table_update(up_to_set) and _update_has_where_clause(outer_tokens[set_position + 1 :]))


def is_destructive(keywords: list[str], queries: str) -> bool:
    """Returns True if any of the queries in *queries* is destructive."""
    keywords = [keyword.lower() for keyword in keywords]
    for query in _split_queries(queries):
        if not query:
            continue
        word = _first_word(query)
        if word.startswith('with') or (word == 'update' and word in keywords):
            if _is_destructive_with_or_update(keywords, query):
                return True
        elif word in keywords:
            return True

    return False


def _sql_words(sql: str) -> list[str]:
    """Return the text of each token, without whitespace and comments."""
    try:
        return [sql[token.start : token.end + 1] for token in sqlglot.tokenize(sql, read='mysql')]
    except sqlglot.errors.TokenError:
        # sqlparse can also read text with an unclosed quote or comment.
        return [value for ttype, value in sqlparse.lexer.tokenize(sql) if not (value.isspace() or ttype in Comment)]


def is_dropping_database(queries: str, dbname: str | None) -> bool:
    """Determine if the query is dropping a specific database."""
    result = False
    if dbname is None:
        return False

    # This runs before every query, so avoid reading a long one if possible.
    uppercase_queries = queries.upper()
    if 'DROP' not in uppercase_queries or not ('DATABASE' in uppercase_queries or 'SCHEMA' in uppercase_queries):
        return False

    # Imported here since special_commands imports this module.
    from mycli.packages.special_commands.io_commands import get_current_delimiter

    def normalize_db_name(db: str) -> str:
        return db.lower().strip('`"')

    dbname = normalize_db_name(dbname)

    if '/*' in queries:
        queries = unwrap_executable_comments(queries)
    statement: list[str] = []
    for word in [*_sql_words(queries.replace(get_current_delimiter(), ';')), ';']:
        if word != ';':
            if len(statement) < 3 and not {'IF', 'NOT', 'EXISTS'}.issuperset(word.upper().split()):
                statement.append(word)
            continue
        if len(statement) == 3:
            verb, target, name = statement
            if verb.upper() in ('DROP', 'CREATE') and target.upper() in ('DATABASE', 'SCHEMA') and normalize_db_name(name) == dbname:
                result = verb.upper() == 'DROP'
        statement = []
    return result


def need_completion_refresh(queries: str) -> bool:
    """Determines if the completion needs a refresh by checking if the sql
    statement is an alter, create, drop or change db."""
    for query in split_statements(queries):
        try:
            first_token = normalize_use(query).split()[0]
            if first_token.startswith(("/*", "--", "#")):
                # skip leading comments, such as "/* note */ create table ..."
                first_token = strip_comments(query).split()[0]
            if first_token.lower() in (
                "alter",
                "create",
                "use",
                "/use",
                "\\r",
                "\\u",
                "/r",
                "/u",
                "connect",
                "/connect",
                "drop",
                "rename",
            ):
                return True
        except Exception:
            continue
    return False


def need_completion_reset(queries: str) -> bool:
    """Determines if the statement is a database switch such as 'use' or '\\u'.
    When a database is changed the existing completions must be reset before we
    start the completion refresh for the new database.
    """
    for query in split_statements(queries):
        try:
            tokens = normalize_use(query).split()
            if tokens[0].startswith(("/*", "--", "#")):
                # skip leading comments, such as "/* note */ use db"
                tokens = strip_comments(query).split()
            first_token = tokens[0]
            if first_token.lower() in ("use", "/use", "\\u", "/u"):
                return True
            if first_token.lower() in ("\\r", "/r", "connect", "/connect") and len(tokens) > 1:
                return True
        except Exception:
            continue
    return False


def is_mutating(status_plain: str | None) -> bool:
    """Determines if the statement is mutating based on the status."""
    if not status_plain:
        return False

    mutating = {"insert", "update", "delete", "alter", "create", "drop", "replace", "truncate", "load", "rename"}
    return status_plain.split(None, 1)[0].lower() in mutating


def is_select(status_plain: str | None) -> bool:
    """Returns true if the first word in status is 'select'."""
    if not status_plain:
        return False
    return status_plain.split(None, 1)[0].lower() == "select"


def classify_sandbox_statement(text: str) -> tuple[str | None, str | None]:
    """Classify a SQL statement for sandbox mode and extract the new password.

    Returns (statement_type, new_password) where statement_type is one of:
    - 'alter_user'    — ALTER USER ... IDENTIFIED BY ...
    - 'set_password'  — SET PASSWORD [FOR ...] = ...
    - 'quit'          — quit, exit, \\q
    - None            — not allowed in sandbox mode
    """
    stripped = text.strip()
    if not stripped:
        return ('quit', None)

    try:
        tokens = list(sqlglot.tokenize(stripped, dialect='mysql'))
    except sqlglot.errors.TokenError:
        tokens = []

    if not tokens:
        return ('quit', None)

    tt = sqlglot.tokens.TokenType
    # Ignore a trailing semicolon, as in "quit;".
    while len(tokens) > 1 and tokens[-1].token_type == tt.SEMICOLON:
        tokens.pop()

    types = [t.token_type for t in tokens]
    texts = [t.text.upper() for t in tokens]

    # quit, exit
    if len(tokens) == 1 and types[0] == tt.VAR and texts[0] in ('QUIT', 'EXIT'):
        return ('quit', None)

    # \q
    if len(tokens) == 2 and types[0] in (tt.BACKSLASH, tt.SLASH) and texts[1] in ('Q', 'QUIT', 'EXIT'):
        return ('quit', None)

    # ALTER USER ...
    if len(tokens) >= 2 and types[0] == tt.ALTER and texts[1] == 'USER':
        pw = _find_password_after_by(tokens)
        return ('alter_user', pw)

    # SET PASSWORD ...
    if len(tokens) >= 2 and types[0] == tt.SET and texts[1] == 'PASSWORD':
        pw = _find_password_after_eq(tokens)
        return ('set_password', pw)

    return (None, None)


def _find_password_after_by(tokens: list[sqlglot.tokens.Token]) -> str | None:
    """Find a password literal following a BY token (for ALTER USER ... IDENTIFIED BY 'pw')."""
    tt = sqlglot.tokens.TokenType
    for i, tok in enumerate(tokens):
        if tok.token_type == tt.VAR and tok.text.upper() == 'BY' and i + 1 < len(tokens):
            next_tok = tokens[i + 1]
            if next_tok.token_type == tt.STRING:
                return next_tok.text
    return None


def _find_password_after_eq(tokens: list[sqlglot.tokens.Token]) -> str | None:
    """Find a password literal following an = token (for SET PASSWORD = 'pw')."""
    tt = sqlglot.tokens.TokenType
    for i, tok in enumerate(tokens):
        if tok.token_type == tt.EQ and i + 1 < len(tokens):
            next_tok = tokens[i + 1]
            if next_tok.token_type == tt.STRING:
                return next_tok.text
    return None


def is_sandbox_allowed(text: str) -> bool:
    """Return True if the command is allowed in expired-password sandbox mode."""
    stmt_type, _ = classify_sandbox_statement(text)
    return stmt_type is not None


def is_password_change(text: str) -> bool:
    """Return True if the command is a password change statement."""
    stmt_type, _ = classify_sandbox_statement(text)
    return stmt_type in ('alter_user', 'set_password')


def extract_new_password(text: str) -> str | None:
    """Extract the new password from an ALTER USER or SET PASSWORD statement."""
    _, password = classify_sandbox_statement(text)
    return password
