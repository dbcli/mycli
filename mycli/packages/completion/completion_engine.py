from dataclasses import dataclass
import functools
import re
import shlex
from typing import Any, Callable, Literal

import sqlparse
from sqlparse.sql import Comparison, Identifier, IdentifierList, Token, Where

from mycli.constants import MYSQL_ESCAPES
from mycli.packages.special_commands.dsn_aliases import DSN_SUBCOMMANDS
from mycli.packages.special_commands.favorite_queries import FAVORITE_SUBCOMMANDS
from mycli.packages.special_commands.main import COMMANDS as SPECIAL_COMMANDS
from mycli.packages.special_commands.main import parse_special_command
from mycli.packages.special_commands.source import SOURCE_BOOLEAN_OPTIONS, SOURCE_OPTIONS
from mycli.packages.utils.split_utils import iter_statements
from mycli.packages.utils.sql_utils import extract_tables_at_position, find_prev_keyword, last_word

sqlparse.engine.grouping.MAX_GROUPING_DEPTH = None  # type: ignore[assignment]
sqlparse.engine.grouping.MAX_GROUPING_TOKENS = None  # type: ignore[assignment]

_ENUM_VALUE_RE = re.compile(
    r"(?P<lhs>(?:`[^`]+`|(?<![\w$])[\w$]+)(?:\.(?:`[^`]+`|[\w$]+))?)\s*=\s*$",
    re.IGNORECASE,
)
_QUOTED_ENUM_TOKENS = re.compile(r"""--(?=\s|$)[^\n]*|\#[^\n]*|/\*[\s\S]*?(?:\*/|$)|`(?:``|[^`])*`|['"]""")
# The body of an executable comment such as /*!80000 ... */ is SQL, so it is not skipped.
_COMMENT_RE = re.compile(r'--(?=\s|$)[^\n]*|#[^\n]*|/\*(?!!)[\s\S]*?(?:\*/|$)')
_ON_DUPLICATE_KEY_UPDATE_RE = re.compile(r"\bon\s+duplicate\s+key\s+update\s*$", re.IGNORECASE)
_WINDOW_PARTITION_BY_RE = re.compile(r"\(\s*partition\s+by\s*$", re.IGNORECASE)
_ALTER_TABLE_COLUMN_RE = re.compile(
    r"^\s*alter\s+table\s.*\s(?:(?:drop|modify|change|alter|rename)\s+column(?:\s+if\s+exists)?|after)\s+$",
    re.IGNORECASE | re.DOTALL,
)
# COLUMN is optional after these, and other keywords such as INDEX can follow too.
_ALTER_TABLE_CLAUSE_RE = re.compile(r"^\s*alter\s+table\s.*\s(?:drop|modify|change|alter)\s+$", re.IGNORECASE | re.DOTALL)
# FROM is not the one of a SELECT here: a database or a user follows it.
_SHOW_FROM_DATABASE_RE = re.compile(
    r"^\s*show\s+(?:(?:extended|full|open)\s+)*(?:"
    r"(?:tables|table\s+status|triggers|events)"
    r"|(?:columns|fields|index|indexes|keys)\s+(?:from|in)\s+(?:`[^`]+`|[\w$]+)"
    r")\s+(?:from|in)\s+$",
    re.IGNORECASE,
)
_REVOKE_FROM_RE = re.compile(r"^\s*revoke\s.*\sfrom\s+$", re.IGNORECASE | re.DOTALL)
# SHOW also takes IN before a table, in place of FROM.
_SHOW_IN_TABLE_RE = re.compile(
    r"^\s*show\s+(?:(?:extended|full)\s+)*(?:columns|fields|index|indexes|keys)\s+in\s+$",
    re.IGNORECASE,
)
_IF_EXISTS_RE = re.compile(
    r"\b(database|schema|table|view|function|procedure|user)\s+if\s+(?:not\s+)?exists\s*$",
    re.IGNORECASE,
)

# missing because not binary
#   BETWEEN
#   CASE
# missing because parens are used
#   IN(), and others
# unary operands might need to have another set
#   not, !, ~
# arrow operators only take a literal on the right
#   and so might need different treatment
# := might also need a different context
# sqlparse would call these identifiers, so they are excluded
#   xor
# these are hitting the recursion guard, and so not completing after
# so we might as well leave them out:
#   is, 'is not', mod
# sqlparse might also parse "not null" together
# should also verify how sqlparse parses every space-containing case
BINARY_OPERANDS = {
    '&', '>', '>>', '>=', '<', '<>', '!=', '<<', '<=', '<=>', '%',
    '*', '+', '-', '->', '->>', '/', ':=', '=', '^', 'and', '&&', 'div',
    'like', 'not like', 'not regexp', 'or', '||', 'regexp', 'rlike',
    'sounds like', '|',
}  # fmt: skip

Suggestion = dict[str, Any]
Predicate = Callable[['SuggestContext'], bool]
Emitter = Callable[['SuggestContext'], list[Suggestion]]


@dataclass(frozen=True)
class SuggestContext:
    token: str | Token | None
    token_value: str | None
    text_before_cursor: str
    word_before_cursor: str | None
    full_text: str
    identifier: Identifier
    parsed_cb: Callable[[], sqlparse.sql.Statement]
    tokens_wo_space_cb: Callable[[], list[Token]]

    @functools.cached_property
    def quoted_enum_suggestions(self) -> list[Suggestion]:
        # Share the parse between the rule's predicate and emitter.
        return _emit_quoted_enum_value_or_nothing(self)


@dataclass(frozen=True)
class SuggestRule:
    name: str
    predicate: Predicate
    emit: Emitter


def _keyword_suggestions() -> list[Suggestion]:
    return [{'type': 'keyword'}]


def _special_suggestions() -> list[Suggestion]:
    return [{'type': 'special'}]


def _keyword_and_special_suggestions() -> list[Suggestion]:
    return [{'type': 'keyword'}, {'type': 'special'}]


@functools.lru_cache(maxsize=128)
def _parse_suggestion_statement(text_before_cursor: str) -> sqlparse.sql.Statement:
    try:
        return sqlparse.parse(text_before_cursor)[0]
    except (AttributeError, IndexError, ValueError, sqlparse.exceptions.SQLParseError):
        return sqlparse.sql.Statement()


@functools.lru_cache(maxsize=128)
def _tokens_wo_space(text_before_cursor: str) -> list[Token]:
    parsed = _parse_suggestion_statement(text_before_cursor)
    return [x for x in parsed.tokens if x.ttype != sqlparse.tokens.Token.Text.Whitespace]


def _normalize_token_value(token: str | Token | None) -> str | None:
    if isinstance(token, str):
        return token.lower()
    if isinstance(token, Comparison):
        # If 'token' is a Comparison type such as
        # 'select * FROM abc a JOIN def d ON a.id = d.'. Then calling
        # token.value on the comparison type will only return the lhs of the
        # comparison. In this case a.id. So we need to do token.tokens to get
        # both sides of the comparison and pick the last token out of that
        # list.
        return token.tokens[-1].value.lower()
    if token is None:
        return None
    return token.value.lower()


def _build_suggest_context(
    token: str | Token | None,
    text_before_cursor: str,
    word_before_cursor: str | None,
    full_text: str,
    identifier: Identifier,
) -> SuggestContext:
    return SuggestContext(
        token=token,
        token_value=_normalize_token_value(token),
        text_before_cursor=text_before_cursor,
        word_before_cursor=word_before_cursor,
        full_text=full_text,
        identifier=identifier,
        parsed_cb=functools.partial(_parse_suggestion_statement, text_before_cursor),
        tokens_wo_space_cb=functools.partial(_tokens_wo_space, text_before_cursor),
    )


def _is_single_or_double_quoted(ctx: SuggestContext) -> bool:
    return is_inside_quotes(ctx.text_before_cursor, -1) in ['single', 'double']


def _parent_name(ctx: SuggestContext) -> str | list[Any]:
    return (ctx.identifier and ctx.identifier.get_parent_name()) or []


def _tables(ctx: SuggestContext) -> list[tuple[str | None, str, str]]:
    return extract_tables_at_position(ctx.full_text, len(ctx.text_before_cursor))


def _aliases(tables: list[tuple[str | None, str, str]]) -> list[str]:
    return [alias or table for (schema, table, alias) in tables]


def _emit_none_token(_ctx: SuggestContext) -> list[Suggestion]:
    return _keyword_suggestions()


def _emit_blank_token(ctx: SuggestContext) -> list[Suggestion]:
    if ctx.text_before_cursor.startswith('/'):
        return _special_suggestions()
    else:
        return _keyword_and_special_suggestions()


def _emit_star(_ctx: SuggestContext) -> list[Suggestion]:
    return _keyword_suggestions()


def _emit_lparen(ctx: SuggestContext) -> list[Suggestion]:
    if ctx.parsed_cb().tokens and isinstance(ctx.parsed_cb().tokens[-1], Where):
        # Four possibilities:
        #  1 - Parenthesized clause like "WHERE foo AND ("
        #        Suggest columns/functions
        #  2 - Function call like "WHERE foo("
        #        Suggest columns/functions
        #  3 - Subquery expression like "WHERE EXISTS ("
        #        Suggest keywords, in order to do a subquery
        #  4 - Subquery OR array comparison like "WHERE foo = ANY("
        #        Suggest columns/functions AND keywords. (If we wanted to be
        #        really fancy, we could suggest only array-typed columns)

        # override a few properties in the SuggestContext
        column_suggestions = _emit_select_like(
            SuggestContext(
                token='where',
                token_value='where',
                text_before_cursor=ctx.text_before_cursor,
                word_before_cursor=None,
                full_text=ctx.full_text,
                identifier=ctx.identifier,
                parsed_cb=ctx.parsed_cb,
                tokens_wo_space_cb=ctx.tokens_wo_space_cb,
            )
        )

        # Check for a subquery expression (cases 3 & 4)
        where = ctx.parsed_cb().tokens[-1]
        _idx, prev_tok = where.token_prev(len(where.tokens) - 1)
        if prev_tok is None:
            # The word being typed is "where" itself.
            return column_suggestions

        if isinstance(prev_tok, Comparison):
            # e.g. "SELECT foo FROM bar WHERE foo = ANY("
            prev_tok = prev_tok.tokens[-1]

        prev_tok = prev_tok.value.lower()
        if prev_tok == 'exists':
            return _keyword_suggestions()
        return column_suggestions

    # Get the token before the parens
    _idx, prev_tok = ctx.parsed_cb().token_prev(len(ctx.parsed_cb().tokens) - 1)
    if prev_tok and prev_tok.value and prev_tok.value.lower() == 'using':
        # tbl1 INNER JOIN tbl2 USING (col1, col2)
        # suggest columns that are present in more than one table
        return [{'type': 'column', 'tables': _tables(ctx), 'drop_unique': True}]
    if ctx.parsed_cb().tokens and ctx.parsed_cb().token_first() and ctx.parsed_cb().token_first().value.lower() == 'select':
        # If the lparen is preceeded by a space chances are we're about to
        # do a sub-select, unless a qualified name such as "(t." follows it.
        if last_word(ctx.text_before_cursor, 'all_punctuations').startswith('(') and not _parent_name(ctx):
            return _keyword_suggestions()
    elif ctx.parsed_cb().tokens and ctx.parsed_cb().token_first() and ctx.parsed_cb().token_first().value.lower() == 'show':
        return [{'type': 'show'}]

    # We're probably in a function argument list
    return _emit_column_for_tables(ctx)


def _emit_column_list(ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'column', 'tables': [_table_of_column_list(ctx)]}]


def _emit_procedure(_ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'procedure', 'schema': []}]


def _emit_character_set(_ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'character_set'}]


def _emit_column_for_tables(ctx: SuggestContext) -> list[Suggestion]:
    if _parent_name(ctx):
        # "ORDER BY t." needs the names that belong to t, as "SELECT t." does.
        return _emit_select_like(ctx)
    return [{'type': 'column', 'tables': _tables(ctx)}]


def _emit_nothing(_ctx: SuggestContext) -> list[Suggestion]:
    return []


def _emit_show(_ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'show'}]


def _emit_to(ctx: SuggestContext) -> list[Suggestion]:
    text = ctx.text_before_cursor
    if ctx.word_before_cursor:
        text = text[: -len(ctx.word_before_cursor)]
    words = text.lower().split()
    if words[0] == 'change':
        return [{'type': 'change'}]
    if words[0] == 'alter' and words[-2] == 'convert':
        # CONVERT TO CHARACTER SET
        return _keyword_suggestions()
    if (words[0] == 'rename' and words[1] != 'user') or (words[0] == 'alter' and words[-2] == 'rename' and 'table' in words):
        # Suggest the same names as after CREATE TABLE.
        return suggest_based_on_last_token('table', ctx.text_before_cursor, ctx.word_before_cursor, ctx.full_text, ctx.identifier)
    if words[0] == 'alter':
        # The new name of a column, an index or an event.
        return []
    return [{'type': 'user'}]


def _emit_user(_ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'user'}]


def _emit_collation(_ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'collation'}]


def _emit_select_like(ctx: SuggestContext) -> list[Suggestion]:
    parent = _parent_name(ctx)
    tables = _tables(ctx)
    if parent:
        tables = [t for t in tables if identifies(parent, *t)]
        return [
            {'type': 'column', 'tables': tables},
            {'type': 'table', 'schema': parent},
            {'type': 'view', 'schema': parent},
            {'type': 'function', 'schema': parent},
        ]
    if is_inside_quotes(ctx.text_before_cursor, -1) == 'backtick':
        # todo: this should be revised, since we complete too exuberantly within
        # backticks, including keywords
        aliases = _aliases(tables)
        return [
            {'type': 'column', 'tables': tables},
            {'type': 'function', 'schema': []},
            {'type': 'alias', 'aliases': aliases},
            {'type': 'keyword'},
        ]

    aliases = _aliases(tables)
    return [
        {'type': 'column', 'tables': tables},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': aliases},
    ]


def _emit_case(ctx: SuggestContext) -> list[Suggestion]:
    suggestions = _emit_select_like(ctx)
    if _parent_name(ctx):
        return suggestions
    # WHEN can follow CASE, and in a stored routine statements follow THEN and ELSE.
    return suggestions + _keyword_suggestions()


def _emit_relation_like(ctx: SuggestContext) -> list[Suggestion]:
    schema = _parent_name(ctx)
    is_join = bool(ctx.token_value and ctx.token_value.endswith('join') and isinstance(ctx.token, Token) and ctx.token.is_keyword)

    # Suggest tables from either the currently-selected schema or the
    # public schema if no schema has been specified
    table_suggestion: Suggestion = {'type': 'table', 'schema': schema}
    if is_join:
        table_suggestion['join'] = True
    suggest: list[Suggestion] = [table_suggestion]

    if not schema:
        # Suggest schemas
        suggest.append({'type': 'database'})

    # Only tables can be TRUNCATED or REFERENCED, otherwise suggest views
    if ctx.token_value not in ('truncate', 'references'):
        suggest.append({'type': 'view', 'schema': schema})

    return suggest


def _emit_relation_name(ctx: SuggestContext) -> list[Suggestion]:
    rel_type = ctx.token_value
    assert rel_type is not None
    schema = _parent_name(ctx)
    if schema:
        return [{'type': rel_type, 'schema': schema}]
    return [{'type': 'schema'}, {'type': rel_type, 'schema': []}]


def _emit_if_exists(ctx: SuggestContext) -> list[Suggestion]:
    # Suggest the same names as without IF EXISTS.
    return suggest_based_on_last_token(
        _if_exists_object_type(ctx),
        ctx.text_before_cursor,
        ctx.word_before_cursor,
        ctx.full_text,
        ctx.identifier,
    )


def _emit_alter_table_clause(ctx: SuggestContext) -> list[Suggestion]:
    return _emit_column_for_tables(ctx) + _keyword_suggestions()


def _emit_on(ctx: SuggestContext) -> list[Suggestion]:
    tables = _tables(ctx)  # [(schema, table, alias), ...]
    parent = _parent_name(ctx)
    if parent:
        # "ON parent.<suggestion>"
        # parent can be either a schema name or table alias
        # todo recognize and separate schema and table suggestions
        # todo remove function suggestions here
        tables = [t for t in tables if identifies(parent, *t)]
        return [
            {'type': 'column', 'tables': tables},
            {'type': 'table', 'schema': parent},
            {'type': 'view', 'schema': parent},
            {'type': 'function', 'schema': parent},
        ]

    # ON <suggestion>
    # Use table alias if there is one, otherwise the table name
    aliases = _aliases(tables)
    suggest: list[Suggestion] = [{'type': 'fk_join', 'tables': tables}, {'type': 'alias', 'aliases': aliases}]

    # The lists of 'aliases' could be empty if we're trying to complete
    # a GRANT query. eg: GRANT SELECT, INSERT ON <tab>
    # In that case we just suggest all schemata and all tables.
    if not aliases:
        suggest.append({'type': 'database'})
        suggest.append({'type': 'table', 'schema': parent})
    return suggest


def _emit_database(_ctx: SuggestContext) -> list[Suggestion]:
    return [{'type': 'database'}]


def _emit_where_token(ctx: SuggestContext) -> list[Suggestion]:
    assert isinstance(ctx.token, Where)
    # sqlparse groups all tokens from the where clause into a single token
    # list. This means that token.value may be something like
    # 'where foo > 5 and '. We need to look "inside" token.tokens to handle
    # suggestions in complicated where clauses correctly.
    #
    # This logic also needs to look even deeper in to the WHERE clause.
    # We recapitulate some transcoding suggestions here, but cannot
    # recapitulate the entire logic of this function.
    where_tokens = [x for x in ctx.token.tokens if x.ttype != sqlparse.tokens.Token.Text.Whitespace]
    if transcoding_suggestion := _charset_suggestion(where_tokens):
        return transcoding_suggestion

    original_text = ctx.text_before_cursor
    prev_keyword, rewound_text = find_prev_keyword(ctx.text_before_cursor)
    enum_suggestion = _enum_value_suggestion(original_text, ctx.full_text)
    fallback = suggest_based_on_last_token(prev_keyword, rewound_text, None, ctx.full_text, ctx.identifier)
    if enum_suggestion and _is_where_or_having(prev_keyword):
        return [enum_suggestion] + fallback
    return fallback


def _emit_binary_or_comma(ctx: SuggestContext) -> list[Suggestion]:
    original_text = ctx.text_before_cursor
    prev_keyword, rewound_text = find_prev_keyword(ctx.text_before_cursor)
    enum_suggestion = _enum_value_suggestion(original_text, ctx.full_text)

    # guard against non-progressing parser rewinds, which can otherwise
    # recurse forever on some operator shapes.
    if prev_keyword and rewound_text.rstrip() != original_text.rstrip():
        fallback = suggest_based_on_last_token(prev_keyword, rewound_text, None, ctx.full_text, ctx.identifier)
    else:
        # perhaps this fallback should include columns
        fallback = _keyword_suggestions()

    if enum_suggestion and _is_where_or_having(prev_keyword):
        return [enum_suggestion] + fallback
    return fallback


def _emit_quoted_enum_value_or_nothing(ctx: SuggestContext) -> list[Suggestion]:
    # Skip comments and identifiers before looking for an unfinished string.
    offset = 0
    while match := _QUOTED_ENUM_TOKENS.search(ctx.text_before_cursor, offset):
        quote = match.group()
        offset = match.end()
        if quote not in ("'", '"'):
            continue
        start = match.start()
        value: list[str] = []
        closed = False
        while offset < len(ctx.text_before_cursor):
            char = ctx.text_before_cursor[offset]
            offset += 1
            if char == '\\' and offset < len(ctx.text_before_cursor):
                escaped = ctx.text_before_cursor[offset]
                value.append(MYSQL_ESCAPES.get(escaped, escaped))
                offset += 1
            elif char == quote:
                if ctx.text_before_cursor[offset : offset + 1] == quote:
                    value.append(quote)
                    offset += 1
                else:
                    closed = True
                    break
            else:
                value.append(char)
        if closed:
            continue
        prefix = ctx.text_before_cursor[:start]
        if not _enum_value_suggestion(prefix, ctx.full_text):
            return []
        # Reuse the normal clause and table resolution with the value removed.
        context_text = prefix + ' ' + ctx.full_text[start:]
        for suggestion in suggest_type(context_text, prefix + ' '):
            if suggestion['type'] == 'enum_value':
                return [
                    {
                        **suggestion,
                        'value_prefix': ''.join(value),
                        'quote': quote,
                        'replacement_length': len(ctx.text_before_cursor) - start,
                    }
                ]
        return []
    return []


def _word_starts_with_digit_or_dot(ctx: SuggestContext) -> bool:
    return bool(ctx.word_before_cursor and re.match(r'^[\d\.]', ctx.word_before_cursor[0]))


def _word_starts_with_quote(ctx: SuggestContext) -> bool:
    return bool(ctx.word_before_cursor and ctx.word_before_cursor[0] in ('"', "'"))


def _word_inside_single_or_double_quotes(ctx: SuggestContext) -> bool:
    return bool(ctx.word_before_cursor and _is_single_or_double_quoted(ctx))


def _word_could_be_enum_value(ctx: SuggestContext) -> bool:
    # After a space in a quoted value the last token can look like a keyword.
    # Let later rules handle false positives such as quotes in comments.
    return (
        '=' in ctx.text_before_cursor
        and (_word_starts_with_quote(ctx) or _is_single_or_double_quoted(ctx))
        and bool(ctx.quoted_enum_suggestions)
    )


def _token_is_none(ctx: SuggestContext) -> bool:
    return ctx.token is None


def _token_is_blank(ctx: SuggestContext) -> bool:
    return not ctx.token


def _token_value_is(ctx: SuggestContext, *values: str) -> bool:
    return bool(ctx.token_value and ctx.token_value in values)


def _token_is_lparen(ctx: SuggestContext) -> bool:
    return bool(ctx.token_value and ctx.token_value.endswith('('))


def _token_is_on_duplicate_key_update(ctx: SuggestContext) -> bool:
    if not _token_value_is(ctx, 'update'):
        return False
    text = ctx.text_before_cursor
    if ctx.word_before_cursor:
        text = text[: -len(ctx.word_before_cursor)]
    return bool(_ON_DUPLICATE_KEY_UPDATE_RE.search(text))


def _token_is_window_partition_by(ctx: SuggestContext) -> bool:
    if not _token_value_is(ctx, 'by'):
        return False
    text = ctx.text_before_cursor
    if ctx.word_before_cursor:
        text = text[: -len(ctx.word_before_cursor)]
    return bool(_WINDOW_PARTITION_BY_RE.search(text))


def _text_before_word(ctx: SuggestContext) -> str:
    if ctx.word_before_cursor:
        return ctx.text_before_cursor[: -len(ctx.word_before_cursor)]
    return ctx.text_before_cursor


def _text_matches(ctx: SuggestContext, regex: re.Pattern[str]) -> bool:
    return bool(regex.search(_text_before_word(ctx)))


def _if_exists_object_type(ctx: SuggestContext) -> str | None:
    if not (ctx.token_value and ctx.token_value.endswith('exists')):
        return None
    match = _IF_EXISTS_RE.search(_text_before_word(ctx))
    return match.group(1) if match else None


def _table_of_column_list(ctx: SuggestContext) -> tuple[str | None, str, None] | None:
    """Return the table in "REFERENCES t (" and "CREATE INDEX i ON t (" while that list is open."""
    if ctx.word_before_cursor is None:
        # The text is rewound to an earlier parenthesis, which can be closed already.
        return None
    tokens = [token for token in _parse_suggestion_statement(_text_before_word(ctx)).tokens if not token.is_whitespace]
    first_words = [token.normalized for token in tokens[:3]]
    # A word such as UNIQUE can precede INDEX. Other statements have the ON of a join.
    is_create_index = first_words[:1] == ['CREATE'] and 'INDEX' in first_words
    for keyword, table, lparen in zip(tokens, tokens[1:], tokens[2:], strict=False):
        # sqlparse groups the parentheses that are closed.
        if lparen.value != '(':
            continue
        if keyword.normalized == 'REFERENCES' or (keyword.normalized == 'ON' and is_create_index):
            if isinstance(table, Identifier):
                return (table.get_parent_name(), table.get_real_name(), None)
            return (None, table.value, None)
    return None


def _token_is_case(ctx: SuggestContext) -> bool:
    # sqlparse groups "a, CASE" into one token.
    token = list(ctx.token.flatten())[-1] if isinstance(ctx.token, IdentifierList) else ctx.token
    return _normalize_token_value(token) in ('case', 'when', 'then', 'else')


def _token_is_relation_keyword(ctx: SuggestContext) -> bool:
    return bool(
        (ctx.token_value and ctx.token_value.endswith('join') and isinstance(ctx.token, Token) and ctx.token.is_keyword)
        or (ctx.token_value in ('copy', 'from', 'update', 'into', 'describe', 'truncate', 'desc', 'explain'))
        or (ctx.token_value == 'like' and re.match(r'^\s*create\s+table\s', ctx.full_text, re.IGNORECASE))
        # REFERENCES is a privilege in GRANT and REVOKE.
        or (ctx.token_value == 'references' and ctx.parsed_cb().get_type() in ('ALTER', 'CREATE'))
    )


def _token_is_binary_or_comma(ctx: SuggestContext) -> bool:
    return bool(ctx.token_value and (ctx.token_value.endswith(',') or ctx.token_value in BINARY_OPERANDS))


SUGGEST_BASED_ON_LAST_TOKEN_RULES = [
    SuggestRule(
        'quoted_enum_value',
        _word_could_be_enum_value,
        lambda ctx: ctx.quoted_enum_suggestions,
    ),
    SuggestRule(
        'guard_number_or_dot',
        _word_starts_with_digit_or_dot,
        _emit_nothing,
    ),
    SuggestRule(
        'guard_quote_prefix',
        _word_starts_with_quote,
        _emit_nothing,
    ),
    SuggestRule(
        'guard_inside_single_or_double',
        _word_inside_single_or_double_quotes,
        _emit_nothing,
    ),
    SuggestRule(
        'where_token',
        lambda ctx: isinstance(ctx.token, Where),
        _emit_where_token,
    ),
    SuggestRule(
        'none_token',
        _token_is_none,
        _emit_none_token,
    ),
    SuggestRule(
        'blank_token',
        _token_is_blank,
        _emit_blank_token,
    ),
    SuggestRule(
        'star_token',
        lambda ctx: _token_value_is(ctx, '*'),
        _emit_star,
    ),
    SuggestRule(
        'column_list',
        lambda ctx: (_token_is_lparen(ctx) or _token_is_binary_or_comma(ctx)) and _table_of_column_list(ctx) is not None,
        _emit_column_list,
    ),
    SuggestRule(
        'lparen_token',
        _token_is_lparen,
        _emit_lparen,
    ),
    SuggestRule(
        'call_or_procedure',
        lambda ctx: _token_value_is(ctx, 'call', 'procedure'),
        _emit_procedure,
    ),
    SuggestRule(
        'character_set_after_character',
        lambda ctx: (
            _token_value_is(ctx, 'set') and len(ctx.tokens_wo_space_cb()) >= 3 and ctx.tokens_wo_space_cb()[-3].value.lower() == 'character'
        ),
        _emit_character_set,
    ),
    SuggestRule(
        'character_set_after_character_short',
        lambda ctx: (
            _token_value_is(ctx, 'set') and len(ctx.tokens_wo_space_cb()) >= 2 and ctx.tokens_wo_space_cb()[-2].value.lower() == 'character'
        ),
        _emit_character_set,
    ),
    SuggestRule(
        'set_order_by_distinct',
        lambda ctx: _token_value_is(ctx, 'set', 'order by', 'group by', 'distinct'),
        _emit_column_for_tables,
    ),
    SuggestRule(
        'window_partition_by',
        _token_is_window_partition_by,
        _emit_column_for_tables,
    ),
    SuggestRule(
        'as',
        lambda ctx: _token_value_is(ctx, 'as'),
        _emit_nothing,
    ),
    SuggestRule(
        'show',
        lambda ctx: _token_value_is(ctx, 'show'),
        _emit_show,
    ),
    SuggestRule(
        'to',
        lambda ctx: _token_value_is(ctx, 'to'),
        _emit_to,
    ),
    SuggestRule(
        'user_or_for',
        lambda ctx: _token_value_is(ctx, 'user', 'for'),
        _emit_user,
    ),
    SuggestRule(
        'collate',
        lambda ctx: _token_value_is(ctx, 'collate'),
        _emit_collation,
    ),
    SuggestRule(
        'using_after_convert_long',
        lambda ctx: (
            _token_value_is(ctx, 'using') and len(ctx.tokens_wo_space_cb()) >= 5 and ctx.tokens_wo_space_cb()[-5].value.lower() == 'convert'
        ),
        _emit_character_set,
    ),
    SuggestRule(
        'using_after_convert_short',
        lambda ctx: (
            _token_value_is(ctx, 'using') and len(ctx.tokens_wo_space_cb()) >= 4 and ctx.tokens_wo_space_cb()[-4].value.lower() == 'convert'
        ),
        _emit_character_set,
    ),
    SuggestRule(
        'select_where_having',
        lambda ctx: _token_value_is(ctx, 'select', 'where', 'having'),
        _emit_select_like,
    ),
    SuggestRule(
        'case',
        _token_is_case,
        _emit_case,
    ),
    SuggestRule(
        'on_duplicate_key_update',
        _token_is_on_duplicate_key_update,
        _emit_column_for_tables,
    ),
    SuggestRule(
        'show_from_database',
        lambda ctx: _text_matches(ctx, _SHOW_FROM_DATABASE_RE),
        _emit_database,
    ),
    SuggestRule(
        'revoke_from',
        lambda ctx: _text_matches(ctx, _REVOKE_FROM_RE),
        _emit_user,
    ),
    SuggestRule(
        'relation_keyword',
        lambda ctx: _token_is_relation_keyword(ctx) or _text_matches(ctx, _SHOW_IN_TABLE_RE),
        _emit_relation_like,
    ),
    SuggestRule(
        'relation_name',
        lambda ctx: _token_value_is(ctx, 'table', 'view', 'function'),
        _emit_relation_name,
    ),
    SuggestRule(
        'on',
        lambda ctx: _token_value_is(ctx, 'on'),
        _emit_on,
    ),
    SuggestRule(
        'database_schema_template',
        lambda ctx: _token_value_is(ctx, 'database', 'schema', 'template'),
        _emit_database,
    ),
    SuggestRule(
        'if_exists',
        lambda ctx: _if_exists_object_type(ctx) is not None,
        _emit_if_exists,
    ),
    SuggestRule(
        'inside_single_or_double',
        _is_single_or_double_quoted,
        _emit_nothing,
    ),
    SuggestRule(
        'alter_table_column',
        lambda ctx: _text_matches(ctx, _ALTER_TABLE_COLUMN_RE),
        _emit_column_for_tables,
    ),
    SuggestRule(
        'alter_table_clause',
        lambda ctx: _text_matches(ctx, _ALTER_TABLE_CLAUSE_RE),
        _emit_alter_table_clause,
    ),
    SuggestRule(
        'binary_or_comma',
        _token_is_binary_or_comma,
        _emit_binary_or_comma,
    ),
]


def _enum_value_suggestion(text_before_cursor: str, full_text: str) -> dict[str, Any] | None:
    match = _ENUM_VALUE_RE.search(text_before_cursor)
    if not match:
        return None
    if is_inside_quotes(text_before_cursor, match.start("lhs")):
        return None

    lhs = match.group("lhs")
    if "." in lhs:
        parent, column = lhs.split(".", 1)
    else:
        parent, column = None, lhs

    return {
        "type": "enum_value",
        "tables": extract_tables_at_position(full_text, len(text_before_cursor)),
        "column": column,
        "parent": parent,
    }


def _charset_suggestion(tokens: list[Token]) -> list[dict[str, str]] | None:
    token_values = [token.value.lower() for token in tokens if token.value]

    if len(token_values) >= 2 and token_values[-1] == 'set' and token_values[-2] == 'character':
        return [{'type': 'character_set'}]
    if len(token_values) >= 3 and token_values[-2] == 'set' and token_values[-3] == 'character':
        return [{'type': 'character_set'}]
    if len(token_values) >= 5 and token_values[-1] == 'using' and token_values[-4] == 'convert':
        return [{'type': 'character_set'}]
    if len(token_values) >= 6 and token_values[-2] == 'using' and token_values[-5] == 'convert':
        return [{'type': 'character_set'}]
    if len(token_values) >= 1 and token_values[-1] == 'collate':
        return [{'type': 'collation'}]

    return None


def _is_where_or_having(token: Token | None) -> bool:
    return bool(token and token.value and token.value.lower() in ("where", "having"))


def _find_doubled_backticks(text: str) -> list[int]:
    length = len(text)
    doubled_backtick_positions: list[int] = []
    backtick = '`'
    two_backticks = backtick + backtick

    if two_backticks not in text:
        return doubled_backtick_positions

    index = 0
    while index < length:
        ch = text[index]
        if ch != backtick:
            index += 1
            continue
        if index + 1 < length and text[index + 1] == backtick:
            doubled_backtick_positions.append(index)
            doubled_backtick_positions.append(index + 1)
            index += 2
            continue
        index += 1

    return doubled_backtick_positions


@functools.lru_cache(maxsize=128)
def is_inside_quotes(text: str, pos: int) -> Literal[False, 'single', 'double', 'backtick']:
    in_single = False
    in_double = False
    in_backticks = False
    escaped = False
    doubled_backtick_positions = []
    single_quote = "'"
    double_quote = '"'
    backtick = '`'
    backslash = '\\'

    # scanning the string twice seems to be needed to handle doubled backticks
    doubled_backtick_positions = _find_doubled_backticks(text)

    length = len(text)
    if pos < 0:
        pos = length + pos
        pos = max(pos, 0)
    pos = min(length, pos)

    # optimization
    up_to_pos = text[:pos]
    if backtick not in up_to_pos and single_quote not in up_to_pos and double_quote not in up_to_pos:
        return False

    comment_end = 0
    for index in range(0, pos):
        if index < comment_end:
            continue
        ch = text[index]
        if ch in '-#/' and not (in_single or in_double or in_backticks):
            # A quote character in a comment does not open a string.
            if comment := _COMMENT_RE.match(text, index, pos):
                comment_end = comment.end()
                continue
        if index in doubled_backtick_positions:
            index += 1
            continue
        if escaped and (in_double or in_single):
            escaped = False
            index += 1
            continue
        if ch == backslash and (in_double or in_single):
            escaped = True
            index += 1
            continue
        if ch == backtick and not in_double and not in_single:
            in_backticks = not in_backticks
        elif ch == single_quote and not in_double and not in_backticks:
            in_single = not in_single
        elif ch == double_quote and not in_single and not in_backticks:
            in_double = not in_double
        index += 1

    if in_single:
        return 'single'
    elif in_double:
        return 'double'
    elif in_backticks:
        return 'backtick'
    else:
        return False


@functools.lru_cache(maxsize=128)
def unfinished_backticked_name(text: str) -> str:
    """Return the backticked name left open at the end of the text, with its opening backtick."""
    if '`' not in text or is_inside_quotes(text, len(text)) != 'backtick':
        return ''
    # Backticks inside the name are doubled. Don't reach back into a comment on an earlier line.
    match = re.search(r'(?<!`)`(?:``|[^`\n])*\Z', text)
    return match.group() if match else ''


def _has_closing_backtick(suffix: str) -> bool:
    """Check whether the name at the cursor already has a closing backtick."""
    if suffix.startswith('`'):
        return True
    if '`' not in suffix:
        return False
    # Skip doubled backticks. A backtick after whitespace usually opens the next name.
    match = re.match(r'(?:``|[^`])*(?<!\s)`(?!`)', suffix)
    if not match:
        return False
    # A comment can contain a stray backtick. A name like `unit #1` can contain a comment marker too.
    if _COMMENT_RE.search(match[0]) and extract_tables_at_position(match[0], 0):
        return False
    # A backtick in a string or at the start of a table name would leave an unmatched quote.
    rest = next(iter_statements(suffix[match.end() :]), '')
    return not is_inside_quotes(rest, len(rest))


def _qualified_name_start(text: str, name: str) -> int:
    """Return where the backticked name at the end of the text starts, with its qualifiers."""
    start = len(text) - len(name)
    # Spaces can surround the dots. Don't skip newlines, since a comment can end with a dot.
    while (before := text[:start].rstrip(' \t')).endswith('.'):
        before = before[:-1].rstrip(' \t')
        if before.endswith('`'):
            # Closed qualifiers can contain spaces too.
            before = before[:-1]
            qualifier = unfinished_backticked_name(before)
        else:
            qualifier = last_word(before, include='many_punctuations')
        start = len(before) - len(qualifier)
    return start - len(last_word(text[:start], include='many_punctuations'))


def suggest_type(full_text: str, text_before_cursor: str) -> list[dict[str, Any]]:
    """Takes the full_text that is typed so far and also the text before the
    cursor to suggest completion type and scope.

    Returns a tuple with a type of entity ('table', 'column' etc) and a scope.
    A scope for a column category will be a list of tables.
    """

    stripped_text = text_before_cursor.lstrip()
    if re.match(r'^(?:source|/source|\\\.|/\.)\s', stripped_text, re.IGNORECASE):
        return suggest_special(text_before_cursor)

    backticked_name = unfinished_backticked_name(text_before_cursor)
    if backticked_name:
        word_start = _qualified_name_start(text_before_cursor, backticked_name)
        # Hide spaces and SQL keywords within the name without changing cursor offsets.
        placeholder = '`' + 'x' * (len(backticked_name) - 1)
        word_before_cursor = text_before_cursor[word_start : -len(backticked_name)] + placeholder
    else:
        word_before_cursor = last_word(text_before_cursor, include="many_punctuations")

    identifier: Identifier | None = None

    # here should be removed once sqlparse has been fixed
    try:
        # If we've partially typed a word then word_before_cursor won't be an empty
        # string. In that case we want to remove the partially typed string before
        # sending it to the sqlparser. Otherwise the last token will always be the
        # partially typed string which renders the smart completion useless because
        # it will always return the list of keywords as completion.
        if word_before_cursor:
            if word_before_cursor.endswith("(") or word_before_cursor.startswith("\\"):
                parsed = sqlparse.parse(text_before_cursor)
            else:
                parsed = sqlparse.parse(text_before_cursor[: -len(word_before_cursor)])

                # word_before_cursor may include a schema qualification, like
                # "schema_name.partial_name" or "schema_name.", so parse it
                # separately
                p = sqlparse.parse(word_before_cursor)[0]

                if p.tokens and isinstance(p.tokens[0], Identifier):
                    identifier = p.tokens[0]
        else:
            parsed = sqlparse.parse(text_before_cursor)
    except (TypeError, AttributeError):
        return [{"type": "keyword"}]

    if len(parsed) > 1:
        # Multiple statements being edited -- isolate the current one by
        # cumulatively summing statement lengths to find the one that bounds the
        # current position
        current_pos = len(text_before_cursor)
        # A partially typed word is not parsed, so the statements can end before the cursor.
        parsed_end = sum(len(str(statement)) for statement in parsed)
        stmt_start, stmt_end = 0, 0

        for statement in parsed:
            stmt_len = len(str(statement))
            stmt_start, stmt_end = stmt_end, stmt_end + stmt_len

            if stmt_end >= parsed_end:
                text_before_cursor = full_text[stmt_start:current_pos]
                full_text = full_text[stmt_start:]
                break

    elif parsed:
        # A single statement
        statement = parsed[0]
    else:
        # The empty string
        statement = None

    # Check for special commands and handle those separately
    if statement:
        # Be careful here because trivial whitespace is parsed as a statement,
        # but the statement won't have a first token
        tok1 = statement.token_first()
        # lenient because \. will parse as two tokens
        if tok1 and tok1.value.startswith(('\\', '/')) and not tok1.value.startswith('/*'):
            return suggest_special(text_before_cursor)
        elif tok1:
            if tok1.value.lower() in SPECIAL_COMMANDS:
                return suggest_special(text_before_cursor)

    if backticked_name:
        # Close the name for table lookup. A backtick in the FROM clause might otherwise close it.
        suffix = full_text[len(text_before_cursor) :]
        text_before_cursor = text_before_cursor[: -len(backticked_name)] + placeholder
        full_text = text_before_cursor + ('' if _has_closing_backtick(suffix) else '`') + suffix

    last_token = statement and statement.token_prev(len(statement.tokens))[1] or ""

    # todo: unsure about empty string as identifier
    return suggest_based_on_last_token(last_token, text_before_cursor, word_before_cursor, full_text, identifier or Identifier(''))


def suggest_favorite_save(text: str, save_arg: str) -> list[dict[str, Any]]:
    """Suggest a favorite name, then completions for the query to save."""
    save_arguments = save_arg.split(maxsplit=1)
    if not save_arguments or (len(save_arguments) == 1 and not text[-1].isspace()):
        return [{'type': 'favoritequery'}]
    query = save_arguments[1] if len(save_arguments) == 2 else ''
    if query and text[-1].isspace():
        query += ' '
    return suggest_type(query, query)


def suggest_special(text: str) -> list[dict[str, Any]]:
    text = text.lstrip()
    cmd, _separator, _arg = parse_special_command(text)

    if cmd == text:
        # Trying to complete the special command itself
        return [{"type": "special"}]

    if cmd in ("\\u", "/u", "\\r", "/r"):
        return [{"type": "database"}]

    if cmd.lower() in ('use', '/use', 'connect', '/connect'):
        return [{'type': 'database'}]

    if cmd in (r'\T', '/T', r'\Tr', '/Tr'):
        return [{"type": "table_format"}]

    if cmd.lower() in ('tableformat', '/tableformat', 'redirectformat', '/redirectformat'):
        return [{"type": "table_format"}]

    if cmd in ["\\f", "/f"]:
        return suggest_favorite_query_with_template(text, _arg)

    if cmd in ["\\fs", "/fs"]:
        return suggest_favorite_save(text, _arg)

    if cmd in ["\\fd", "/fd"]:
        return [{"type": "favoritequery"}]

    if cmd in ["\\dt", "/dt", "\\dt+", "/dt+"]:
        return [
            {"type": "table", "schema": []},
            {"type": "view", "schema": []},
            {"type": "schema"},
        ]

    if cmd.lower() in [
        r'\.',
        r'/.',
        'source',
        '/source',
    ]:
        source_options = list(SOURCE_OPTIONS)
        try:
            source_arguments = shlex.split(_arg, posix=False)
        except ValueError:
            source_filename = _arg
            while leading_arguments := source_filename.split(maxsplit=1):
                if leading_arguments[0] in SOURCE_BOOLEAN_OPTIONS:
                    source_filename = leading_arguments[1] if len(leading_arguments) == 2 else ''
                    continue
                if leading_arguments[0] == '--throttle' and len(leading_arguments) == 2:
                    throttle_arguments = leading_arguments[1].split(maxsplit=1)
                    source_filename = throttle_arguments[1] if len(throttle_arguments) == 2 else ''
                    continue
                if leading_arguments[0].startswith('--throttle='):
                    source_filename = leading_arguments[1] if len(leading_arguments) == 2 else ''
                    continue
                break
            return [{'type': 'file_name', 'quote_spaces': True, 'source_filename': source_filename}]
        if not source_arguments:
            return [
                {'type': 'special_subcommand', 'subcommands': source_options},
                {'type': 'file_name', 'quote_spaces': True, 'source_filename': ''},
            ]

        used_options: set[str] = set()
        argument_index = 0
        filename_index: int | None = None
        options_ended = False
        while argument_index < len(source_arguments):
            argument = source_arguments[argument_index]
            if not options_ended and argument == '--':
                options_ended = True
                used_options.update(source_options)
                argument_index += 1
                continue
            if not options_ended and argument in SOURCE_BOOLEAN_OPTIONS:
                used_options.add(argument)
                argument_index += 1
                continue
            if not options_ended and argument == '--help':
                return []
            if not options_ended and argument == '--throttle':
                used_options.add(argument)
                argument_index += 1
                if argument_index >= len(source_arguments):
                    return []
                if argument_index == len(source_arguments) - 1 and not text[-1].isspace():
                    return []
                argument_index += 1
                continue
            if not options_ended and argument.startswith('--throttle='):
                used_options.add('--throttle')
                if argument == '--throttle=' or not text[-1].isspace():
                    return []
                argument_index += 1
                continue
            if not options_ended and argument.startswith('-'):
                break
            if filename_index is not None:
                return []
            filename_index = argument_index
            argument_index += 1
        remaining_options = [option for option in source_options if option not in used_options]
        source_filename = source_arguments[filename_index] if filename_index is not None else ''
        file_suggestion = {'type': 'file_name', 'quote_spaces': True, 'source_filename': source_filename}

        if argument_index < len(source_arguments):
            return [{'type': 'special_subcommand', 'subcommands': remaining_options}]
        if not text[-1].isspace():
            return [file_suggestion] if filename_index == len(source_arguments) - 1 else []
        suggestions: list[dict[str, Any]] = []
        if remaining_options:
            suggestions.append({'type': 'special_subcommand', 'subcommands': remaining_options})
        if filename_index is None:
            suggestions.append(file_suggestion)
        return suggestions

    if cmd.lower() in [
        r'\o',
        '/o',
        r'\once',
        '/once',
        'tee',
        '/tee',
    ]:
        return [{'type': 'file_name', 'all_files': True}]

    # todo: why is \edit case-sensitive?
    if cmd in [
        r'\e',
        '/e',
        r'\edit',
        '/edit',
    ]:
        return [{'type': 'file_name', 'quote_spaces': True, 'source_filename': _arg}]

    if cmd in ["\\llm", "/llm", "\\ai", "/ai"]:
        return [{"type": "llm"}]

    if cmd.lower() in (r'\favorite', '/favorite'):
        favorite_arguments = _arg.split(maxsplit=1)
        if favorite_arguments and favorite_arguments[0].lower() in ('run', 'eval'):
            if len(favorite_arguments) == 1 and not text[-1].isspace():
                return []
            expansion_arg = favorite_arguments[1] if len(favorite_arguments) == 2 else ''
            return suggest_favorite_query_with_template(text, expansion_arg)
        if favorite_arguments and favorite_arguments[0].lower() == 'save':
            if len(favorite_arguments) == 1 and not text[-1].isspace():
                return []
            return suggest_favorite_save(text, favorite_arguments[1] if len(favorite_arguments) == 2 else '')
        if favorite_arguments and favorite_arguments[0].lower() in ('edit', 'delete'):
            if len(favorite_arguments) == 1:
                return [] if not text[-1].isspace() else [{'type': 'favoritequery'}]
            target_arguments = favorite_arguments[1].split()
            if len(target_arguments) == 1 and not text[-1].isspace():
                return [{'type': 'favoritequery'}]
            return []
        if favorite_arguments and favorite_arguments[0].lower() in FAVORITE_SUBCOMMANDS:
            return []
        return [{'type': 'special_subcommand', 'subcommands': list(FAVORITE_SUBCOMMANDS)}]

    if cmd.lower() in (r'\config', '/config'):
        config_arguments = _arg.split(maxsplit=1)
        config_subcommands = ['help', 'get', 'search', 'edit']
        if config_arguments and config_arguments[0].lower() == 'get':
            completing_property = (len(config_arguments) == 1 and text[-1].isspace()) or (
                len(config_arguments) == 2 and not text[-1].isspace()
            )
            if completing_property:
                prefix = config_arguments[1] if len(config_arguments) == 2 else ''
                return [{'type': 'config_property', 'prefix': prefix}]
            return []
        if config_arguments and config_arguments[0].lower() in config_subcommands:
            return []
        return [{'type': 'special_subcommand', 'subcommands': config_subcommands}]

    if cmd.lower() in (r'\dsn', '/dsn'):
        dsn_arguments = _arg.split(maxsplit=1)
        completing_alias_target = (len(dsn_arguments) == 1 and text[-1].isspace()) or (len(dsn_arguments) == 2 and not text[-1].isspace())
        if dsn_arguments and dsn_arguments[0].lower() in ('edit', 'delete') and completing_alias_target:
            return [{'type': 'dsn_alias'}]
        if dsn_arguments and dsn_arguments[0].lower() in ('edit', 'delete') and len(dsn_arguments) == 2:
            return []
        if dsn_arguments and dsn_arguments[0].lower() == 'save':
            completing_option = (len(dsn_arguments) == 1 and text[-1].isspace()) or (
                len(dsn_arguments) == 2
                and dsn_arguments[1].startswith('-')
                and dsn_arguments[1] != '--more'
                and ' ' not in dsn_arguments[1]
                and not text[-1].isspace()
            )
            if completing_option:
                return [{'type': 'special_subcommand', 'subcommands': ['--more']}]
            return []
        if dsn_arguments and dsn_arguments[0].lower() == 'show':
            option = '--more'
            completing_option = (len(dsn_arguments) == 1 and text[-1].isspace()) or (
                len(dsn_arguments) == 2 and dsn_arguments[1] != option and not text[-1].isspace()
            )
            if completing_option:
                return [{'type': 'special_subcommand', 'subcommands': [option]}]
            return []
        if dsn_arguments and dsn_arguments[0].lower() in DSN_SUBCOMMANDS - {'edit', 'delete'}:
            return []
        return [{'type': 'special_subcommand', 'subcommands': list(DSN_SUBCOMMANDS)}]

    if cmd.lower() in [
        'help',
        '/help',
        r'\help',
        '?',
        '/?',
        r'\?',
    ]:
        return [{"type": "keyword"}, {"type": "special"}]

    return []


def suggest_favorite_query_with_template(text: str, arg: str) -> list[dict[str, Any]]:
    favorite_arguments = arg.split(maxsplit=1)
    if not favorite_arguments or (len(favorite_arguments) == 1 and not text[-1].isspace()):
        return [{'type': 'favoritequery'}]

    name = favorite_arguments[0]
    argument_text = favorite_arguments[1] if len(favorite_arguments) == 2 else ''
    try:
        arguments = shlex.split(argument_text)
    except ValueError:
        return []

    used_keys: set[str] = set()
    trailing_space = text[-1].isspace()
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        is_current = index == len(arguments) - 1 and not trailing_space

        if argument == '--':
            if is_current:
                break
            return []
        if argument.startswith('--'):
            option = argument[2:]
            if '=' in option:
                key, _value = option.split('=', 1)
                used_keys.add(key)
                if is_current:
                    return []
            elif is_current:
                break
            elif index + 1 >= len(arguments) or arguments[index + 1].startswith('--'):
                return []
            else:
                used_keys.add(option)
                index += 1
                if index == len(arguments) - 1 and not trailing_space:
                    return []
        elif is_current:
            if argument.startswith('-'):
                break
            return []
        index += 1

    return [{'type': 'favoritequery_template_key', 'name': name, 'used_keys': used_keys}]


def suggest_based_on_last_token(
    token: str | Token | None,
    text_before_cursor: str,
    word_before_cursor: str | None,
    full_text: str,
    identifier: Identifier,
) -> list[dict[str, Any]]:
    ctx = _build_suggest_context(token, text_before_cursor, word_before_cursor, full_text, identifier)
    for rule in SUGGEST_BASED_ON_LAST_TOKEN_RULES:
        if rule.predicate(ctx):
            return rule.emit(ctx)

    return _keyword_suggestions()


def identifies(
    identifier: Any,
    schema: str | None,
    table: str,
    alias: str,
) -> bool:
    if identifier == alias:
        return True
    if identifier == table:
        return True
    if schema and identifier == (schema + "." + table):
        return True
    return False
