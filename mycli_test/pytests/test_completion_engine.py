# type: ignore

from types import SimpleNamespace

import pytest
import sqlparse
from sqlparse import tokens
from sqlparse.sql import Statement, Token

from mycli.packages import special_commands
from mycli.packages.completion import completion_engine
from mycli.packages.completion.completion_engine import (
    DSN_SUBCOMMANDS,
    FAVORITE_SUBCOMMANDS,
    _aliases,
    _build_suggest_context,
    _charset_suggestion,
    _emit_binary_or_comma,
    _emit_blank_token,
    _emit_character_set,
    _emit_collation,
    _emit_column_for_tables,
    _emit_database,
    _emit_lparen,
    _emit_none_token,
    _emit_nothing,
    _emit_on,
    _emit_procedure,
    _emit_quoted_enum_value_or_nothing,
    _emit_relation_like,
    _emit_relation_name,
    _emit_select_like,
    _emit_show,
    _emit_star,
    _emit_to,
    _emit_user,
    _emit_where_token,
    _enum_value_suggestion,
    _find_doubled_backticks,
    _is_single_or_double_quoted,
    _is_where_or_having,
    _keyword_and_special_suggestions,
    _keyword_suggestions,
    _normalize_token_value,
    _parent_name,
    _parse_suggestion_statement,
    _tables,
    _token_is_binary_or_comma,
    _token_is_blank,
    _token_is_lparen,
    _token_is_none,
    _token_is_relation_keyword,
    _token_value_is,
    _tokens_wo_space,
    _word_starts_with_digit_or_dot,
    _word_starts_with_quote,
    identifies,
    is_inside_quotes,
    suggest_based_on_last_token,
    suggest_special,
    suggest_type,
)

SOURCE_FILE_SUGGESTION = {'type': 'file_name', 'quote_spaces': True, 'source_filename': ''}


def sorted_dicts(dicts):
    """input is a list of dicts."""
    return sorted(tuple(x.items()) for x in dicts)


def flattened_tokens(text):
    return list(sqlparse.parse(text)[0].flatten())


def value_tokens(*values):
    return [SimpleNamespace(value=value) for value in values]


def empty_identifier():
    return SimpleNamespace(get_parent_name=lambda: None)


def last_non_whitespace_token(text):
    parsed = sqlparse.parse(text)[0]
    return parsed.token_prev(len(parsed.tokens) - 1)[1]


def test_select_suggests_cols_with_visible_table_scope():
    suggestions = suggest_type("SELECT  FROM tabl", "SELECT ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_select_suggests_cols_with_qualified_table_scope():
    suggestions = suggest_type("SELECT  FROM sch.tabl", "SELECT ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [("sch", "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM tabl WHERE ",
        "SELECT * FROM tabl WHERE (",
        "SELECT * FROM tabl WHERE bar OR ",
        "SELECT * FROM tabl WHERE foo = 1 AND ",
        "SELECT /* don't filter */ * FROM tabl WHERE foo = 1 AND ",
        "SELECT * FROM tabl WHERE (bar > 10 AND ",
        "SELECT * FROM tabl WHERE (bar AND (baz OR (qux AND (",
        "SELECT * FROM tabl WHERE 10 < ",
        "SELECT * FROM tabl WHERE foo BETWEEN ",
        "SELECT * FROM tabl WHERE foo BETWEEN foo AND ",
    ],
)
def test_where_suggests_columns_functions(expression):
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_where_after_table_name_ending_in_escaped_backtick():
    expression = "SELECT * FROM `a``` WHERE "
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["a``"]},
        {"type": "column", "tables": [(None, "a``", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_where_equals_suggests_enum_values_first():
    expression = "SELECT * FROM tabl WHERE foo = "
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "enum_value", "tables": [(None, "tabl", None)], "column": "foo", "parent": None},
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


@pytest.mark.parametrize('quote', ["'", '"'])
@pytest.mark.parametrize('clause', ['WHERE', 'HAVING'])
@pytest.mark.parametrize('separator', ['=', ' = '])
def test_quoted_enum_prefix_context(quote: str, clause: str, separator: str) -> None:
    expression = f'SELECT * FROM tabl t {clause} `t`.`foo`{separator}{quote}in_pro'
    assert suggest_type(expression, expression) == [
        {
            'type': 'enum_value',
            'tables': [(None, 'tabl', 't')],
            'column': '`foo`',
            'parent': '`t`',
            'value_prefix': 'in_pro',
            'quote': quote,
            'replacement_length': 7,
        }
    ]


@pytest.mark.parametrize(
    'expression',
    [
        "SELECT * FROM tabl WHERE foo > 'pen",
        "SELECT * FROM tabl WHERE foo = 'pending'",
        "SELECT * FROM tabl WHERE 'foo = pen",
        "SELECT * FROM tabl -- foo = 'pen",
        "SELECT * FROM tabl # foo = 'pen",
        "SELECT * FROM tabl /* foo = 'pen",
    ],
)
def test_quoted_enum_context_excludes_other_strings_and_comments(expression: str) -> None:
    assert not any(item['type'] == 'enum_value' for item in suggest_type(expression, expression))


@pytest.mark.parametrize(
    ('quote', 'prefix', 'decoded'),
    [
        ("'", "O''Br", "O'Br"),
        ('"', 'say ""he', 'say "he'),
        ("'", r"O\'Br", "O'Br"),
        ('"', r'say \"he', 'say "he'),
        ("'", r'a\\b', 'a\\b'),
        ("'", r'a\nb', 'a\nb'),
        ("'", r'a\tb', 'a\tb'),
        ("'", r'a\0b', 'a\0b'),
        ("'", r'a\qb', 'aqb'),
        ("'", 'unfinished\\', 'unfinished\\'),
    ],
)
def test_quoted_enum_prefix_decodes_sql_escapes(quote: str, prefix: str, decoded: str) -> None:
    expression = f'SELECT * FROM tabl WHERE foo = {quote}{prefix}'

    assert suggest_type(expression, expression) == [
        {
            'type': 'enum_value',
            'tables': [(None, 'tabl', None)],
            'column': 'foo',
            'parent': None,
            'value_prefix': decoded,
            'quote': quote,
            'replacement_length': len(prefix) + 1,
        }
    ]


@pytest.mark.parametrize('has_enum', [False, True])
def test_quoted_enum_emitter_selects_only_enum_suggestions(monkeypatch: pytest.MonkeyPatch, has_enum: bool) -> None:
    expression = "SELECT * FROM tabl WHERE foo = 'pen"
    context = _build_suggest_context(None, expression, "'pen", expression, empty_identifier())
    enum_suggestion = {'type': 'enum_value', 'tables': [(None, 'tabl', None)], 'column': 'foo', 'parent': None}
    suggestions = [{'type': 'keyword'}]
    if has_enum:
        suggestions.append(enum_suggestion)
    monkeypatch.setattr(completion_engine, 'suggest_type', lambda *_args: suggestions)

    result = _emit_quoted_enum_value_or_nothing(context)

    expected = [{**enum_suggestion, 'value_prefix': 'pen', 'quote': "'", 'replacement_length': 4}] if has_enum else []
    assert result == expected


def test_quoted_enum_emitter_returns_nothing_when_context_has_no_suggestions(monkeypatch: pytest.MonkeyPatch) -> None:
    expression = "SELECT * FROM tabl WHERE foo = 'pen"
    context = _build_suggest_context(None, expression, "'pen", expression, empty_identifier())
    monkeypatch.setattr(completion_engine, 'suggest_type', lambda *_args: [])

    assert _emit_quoted_enum_value_or_nothing(context) == []


def test_enum_value_suggestion_returns_none_without_equals_context():
    expression = 'SELECT * FROM tabl WHERE foo'
    suggestion = _enum_value_suggestion(expression, expression)
    assert suggestion is None


def test_enum_value_suggestion_returns_column_and_tables():
    expression = 'SELECT * FROM tabl WHERE foo = '
    suggestion = _enum_value_suggestion(expression, expression)
    assert suggestion == {
        'type': 'enum_value',
        'tables': [(None, 'tabl', None)],
        'column': 'foo',
        'parent': None,
    }


def test_enum_value_suggestion_handles_qualified_backticked_identifier():
    expression = 'SELECT * FROM sch.tabl WHERE `tabl`.`foo` = '
    suggestion = _enum_value_suggestion(expression, expression)
    assert suggestion == {
        'type': 'enum_value',
        'tables': [('sch', 'tabl', None)],
        'column': '`foo`',
        'parent': '`tabl`',
    }


def test_enum_value_suggestion_returns_none_inside_quotes():
    full_text = 'SELECT * FROM tabl WHERE "foo = '
    text_before_cursor = 'SELECT * FROM tabl WHERE "foo = '
    suggestion = _enum_value_suggestion(text_before_cursor, full_text)
    assert suggestion is None


@pytest.mark.parametrize(
    ('tokens', 'expected'),
    [
        (value_tokens('character', 'set'), [{'type': 'character_set'}]),
        (value_tokens('x', 'character', 'set', ' '), [{'type': 'character_set'}]),
        (value_tokens('collate'), [{'type': 'collation'}]),
        (value_tokens('select', 'foo'), None),
    ],
)
def test_charset_suggestion(tokens, expected):
    assert _charset_suggestion(tokens) == expected


def test_keyword_suggestions():
    assert _keyword_suggestions() == [{'type': 'keyword'}]


def test_keyword_and_special_suggestions():
    assert _keyword_and_special_suggestions() == [{'type': 'keyword'}, {'type': 'special'}]


def test_parse_suggestion_statement_returns_statement_and_nonspace_tokens():
    tokens_wo_space = _tokens_wo_space('select  1')
    assert [token.value for token in tokens_wo_space] == ['select', '1']


def test_parse_suggestion_statement_raises_type_error_for_invalid_input_type():
    with pytest.raises(TypeError):
        _parse_suggestion_statement(None)  # type: ignore[arg-type]


def test_normalize_token_value_handles_string():
    assert _normalize_token_value('SELECT') == 'select'


def test_normalize_token_value_handles_none():
    assert _normalize_token_value(None) is None


def test_normalize_token_value_handles_plain_token():
    token = SimpleNamespace(value='SHOW')
    assert _normalize_token_value(token) == 'show'


def test_normalize_token_value_handles_comparison_token():
    comparison = sqlparse.parse('a.id = d.')[0].tokens[0]
    assert _normalize_token_value(comparison) == 'd.'


def test_build_suggest_context_populates_fields():
    identifier = empty_identifier()
    context = _build_suggest_context(
        'SHOW',
        'show ',
        None,
        'show ',
        identifier,
    )

    assert context.token == 'SHOW'
    assert context.token_value == 'show'
    assert context.text_before_cursor == 'show '
    assert context.word_before_cursor is None
    assert context.full_text == 'show '
    assert context.identifier is identifier
    assert str(context.parsed_cb()) == 'show '
    assert [token.value for token in context.tokens_wo_space_cb()] == ['show']


def test_build_suggest_context_handles_none_token():
    context = _build_suggest_context(
        None,
        '',
        None,
        '',
        empty_identifier(),
    )

    assert context.token is None
    assert context.token_value is None
    assert str(context.parsed_cb()) == ''
    assert context.tokens_wo_space_cb() == []


@pytest.mark.parametrize(
    ('text_before_cursor', 'expected'),
    [
        ("select 'foo", True),
        ('select "foo', True),
        ('select `foo', False),
        ('select foo', False),
    ],
)
def test_is_single_or_double_quoted(text_before_cursor, expected):
    context = _build_suggest_context(
        None,
        text_before_cursor,
        None,
        text_before_cursor,
        empty_identifier(),
    )
    assert _is_single_or_double_quoted(context) is expected


def test_parent_name_returns_identifier_parent():
    identifier = SimpleNamespace(get_parent_name=lambda: 'sch')
    context = _build_suggest_context(None, '', None, '', identifier)
    assert _parent_name(context) == 'sch'


def test_parent_name_returns_empty_list_without_parent():
    context = _build_suggest_context(None, '', None, '', empty_identifier())
    assert _parent_name(context) == []


def test_tables_returns_extracted_tables_from_full_text():
    full_text = 'SELECT * FROM abc a, sch.def d'
    context = _build_suggest_context(None, '', None, full_text, empty_identifier())
    assert _tables(context) == [
        (None, 'abc', 'a'),
        ('sch', 'def', 'd'),
    ]


def test_aliases_prefers_alias_and_falls_back_to_table_name():
    tables = [
        (None, 'abc', 'a'),
        ('sch', 'def', ''),
    ]
    assert _aliases(tables) == ['a', 'def']


@pytest.mark.parametrize(
    ('word_before_cursor', 'expected'),
    [
        ('9foo', True),
        ('.foo', True),
        ('foo', False),
        (None, False),
    ],
)
def test_word_starts_with_digit_or_dot(word_before_cursor, expected):
    context = _build_suggest_context(
        None,
        '',
        word_before_cursor,
        '',
        empty_identifier(),
    )
    assert _word_starts_with_digit_or_dot(context) is expected


@pytest.mark.parametrize(
    ('word_before_cursor', 'expected'),
    [
        ("'foo", True),
        ('"foo', True),
        ('foo', False),
        (None, False),
    ],
)
def test_word_starts_with_quote(word_before_cursor, expected):
    context = _build_suggest_context(
        None,
        '',
        word_before_cursor,
        '',
        empty_identifier(),
    )
    assert _word_starts_with_quote(context) is expected


def test_token_is_none_true_for_none_token():
    context = _build_suggest_context(None, '', None, '', empty_identifier())
    assert _token_is_none(context) is True


def test_token_is_none_false_for_non_none_token():
    context = _build_suggest_context('select', '', None, '', empty_identifier())
    assert _token_is_none(context) is False


@pytest.mark.parametrize(
    ('token', 'expected'),
    [
        ('', True),
        ('select', False),
        (None, True),
    ],
)
def test_token_is_blank(token, expected):
    context = _build_suggest_context(token, '', None, '', empty_identifier())
    assert _token_is_blank(context) is expected


@pytest.mark.parametrize(
    ('token', 'values', 'expected'),
    [
        ('select', ('select', 'where'), True),
        ('show', ('select', 'where'), False),
        (None, ('select',), False),
    ],
)
def test_token_value_is(token, values, expected):
    context = _build_suggest_context(token, '', None, '', empty_identifier())
    assert _token_value_is(context, *values) is expected


@pytest.mark.parametrize(
    ('token', 'expected'),
    [
        ('(', True),
        ('any(', True),
        ('select', False),
        (None, False),
    ],
)
def test_token_is_lparen(token, expected):
    context = _build_suggest_context(token, '', None, '', empty_identifier())
    assert _token_is_lparen(context) is expected


@pytest.mark.parametrize(
    ('token', 'text_before_cursor', 'full_text', 'expected'),
    [
        (last_non_whitespace_token('SELECT * FROM foo JOIN '), 'SELECT * FROM foo JOIN ', 'SELECT * FROM foo JOIN ', True),
        ('from', 'from ', 'from ', True),
        ('truncate', 'truncate ', 'truncate ', True),
        ('like', 'like ', 'create table new like ', True),
        ('like', 'like ', 'select * from foo like ', False),
        ('select', 'select ', 'select ', False),
    ],
)
def test_token_is_relation_keyword(token, text_before_cursor, full_text, expected):
    context = _build_suggest_context(token, text_before_cursor, None, full_text, empty_identifier())
    assert _token_is_relation_keyword(context) is expected


@pytest.mark.parametrize(
    ('token', 'expected'),
    [
        (',', True),
        ('=', True),
        ('and', True),
        ('select', False),
        (None, False),
    ],
)
def test_token_is_binary_or_comma(token, expected):
    context = _build_suggest_context(token, '', None, '', empty_identifier())
    assert _token_is_binary_or_comma(context) is expected


def test_emit_none_token():
    context = _build_suggest_context(None, '', None, '', empty_identifier())
    assert _emit_none_token(context) == [{'type': 'keyword'}]


@pytest.mark.parametrize(
    ('text_before_cursor', 'expected'),
    [
        ('', [{'type': 'keyword'}, {'type': 'special'}]),
        ('/', [{'type': 'special'}]),
    ],
)
def test_emit_blank_token(text_before_cursor, expected):
    context = _build_suggest_context('', text_before_cursor, None, '', empty_identifier())
    assert _emit_blank_token(context) == expected


def test_emit_star():
    context = _build_suggest_context('*', '', None, '', empty_identifier())
    assert _emit_star(context) == [{'type': 'keyword'}]


def test_emit_lparen_exists_where():
    text = 'SELECT * FROM foo WHERE EXISTS ('
    context = _build_suggest_context('(', text, None, text, empty_identifier())
    assert _emit_lparen(context) == [{'type': 'keyword'}]


def test_emit_lparen_join_using():
    text = 'select * from abc inner join def using ('
    context = _build_suggest_context('(', text, None, text, empty_identifier())
    assert _emit_lparen(context) == [{'type': 'column', 'tables': [(None, 'abc', None), (None, 'def', None)], 'drop_unique': True}]


def test_emit_lparen_show():
    text = 'SHOW ('
    context = _build_suggest_context('(', text, None, text, empty_identifier())
    assert _emit_lparen(context) == [{'type': 'show'}]


def test_emit_lparen_function_argument_list():
    text = 'SELECT MAX('
    full_text = 'SELECT MAX( FROM tbl'
    context = _build_suggest_context('(', text, None, full_text, empty_identifier())
    assert _emit_lparen(context) == [{'type': 'column', 'tables': [(None, 'tbl', None)]}]


def test_emit_procedure():
    context = _build_suggest_context('call', '', None, '', empty_identifier())
    assert _emit_procedure(context) == [{'type': 'procedure', 'schema': []}]


def test_emit_character_set():
    context = _build_suggest_context('set', '', None, '', empty_identifier())
    assert _emit_character_set(context) == [{'type': 'character_set'}]


def test_emit_column_for_tables():
    full_text = 'SELECT * FROM abc a, sch.def d'
    context = _build_suggest_context('select', '', None, full_text, empty_identifier())
    assert _emit_column_for_tables(context) == [
        {
            'type': 'column',
            'tables': [
                (None, 'abc', 'a'),
                ('sch', 'def', 'd'),
            ],
        }
    ]


def test_emit_nothing():
    context = _build_suggest_context('as', '', None, '', empty_identifier())
    assert _emit_nothing(context) == []


def test_emit_show():
    context = _build_suggest_context('show', '', None, '', empty_identifier())
    assert _emit_show(context) == [{'type': 'show'}]


def test_emit_to_for_change_statement():
    text = 'change master to '
    context = _build_suggest_context('to', text, None, text, empty_identifier())
    assert _emit_to(context) == [{'type': 'change'}]


def test_emit_to_for_non_change_statement():
    text = 'grant all on db.* to '
    context = _build_suggest_context('to', text, None, text, empty_identifier())
    assert _emit_to(context) == [{'type': 'user'}]


@pytest.mark.parametrize(
    'text',
    [
        'rename table foo to ',
        'rename table foo to ba',
        'rename table foo to bar, ',
        'rename table foo to bar, user to ',
        'RENAME TABLE foo TO ',
        'rename tables foo to ',
        'alter table foo rename to ',
        'alter table foo rename to ba',
        'alter table foo add column a int, rename to ',
    ],
)
def test_rename_table_to_suggests_tables(text: str) -> None:
    assert suggest_type(text, text) == [{'type': 'schema'}, {'type': 'table', 'schema': []}]


@pytest.mark.parametrize('text', ['rename table foo to sch.', 'alter table foo rename to sch.ba'])
def test_rename_table_to_schema_suggests_tables_in_schema(text: str) -> None:
    assert suggest_type(text, text) == [{'type': 'table', 'schema': 'sch'}]


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('alter table foo rename column a to ', []),
        ('alter table foo rename index a to b', []),
        ('alter event foo rename to ', []),
        ('alter table foo convert to ', [{'type': 'keyword'}]),
        ('rename user foo to ', [{'type': 'user'}]),
        ('rename user foo to bar, ', [{'type': 'user'}]),
        ('grant foo to ', [{'type': 'user'}]),
        ('change replication source to ', [{'type': 'change'}]),
    ],
)
def test_to_without_table_name(text: str, expected: list[dict[str, str]]) -> None:
    assert suggest_type(text, text) == expected


def test_emit_user():
    context = _build_suggest_context('user', '', None, '', empty_identifier())
    assert _emit_user(context) == [{'type': 'user'}]


def test_emit_collation():
    context = _build_suggest_context('collate', '', None, '', empty_identifier())
    assert _emit_collation(context) == [{'type': 'collation'}]


@pytest.mark.xfail
def test_emit_select_like_with_parent_filters_tables():
    identifier = SimpleNamespace(get_parent_name=lambda: 't1')
    text = 'SELECT t1.'
    full_text = 'SELECT t1. FROM tabl1 t1, tabl2 t2'
    context = _build_suggest_context('select', text, None, full_text, identifier)
    assert sorted_dicts(_emit_select_like(context)) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'tabl1', 't1')]},
        # xfail because these are also currently returned
        # {'type': 'table', 'schema': 't1'},
        # {'type': 'view', 'schema': 't1'},
        # {'type': 'function', 'schema': 't1'},
    ])


def test_emit_select_like_inside_backticks_adds_keyword():
    text = 'SELECT `a'
    full_text = 'SELECT `a FROM tabl'
    context = _build_suggest_context('select', text, None, full_text, empty_identifier())
    assert sorted_dicts(_emit_select_like(context)) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'tabl', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'alias', 'aliases': ['tabl']},
        {'type': 'keyword'},
    ])


def test_emit_select_like_default():
    text = 'SELECT '
    full_text = 'SELECT  FROM tabl'
    context = _build_suggest_context('select', text, None, full_text, empty_identifier())
    assert sorted_dicts(_emit_select_like(context)) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'tabl', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': ['tabl']},
    ])


def test_emit_relation_like_with_schema_parent():
    identifier = SimpleNamespace(get_parent_name=lambda: 'sch')
    text = 'INSERT INTO sch.'
    context = _build_suggest_context('into', text, None, text, identifier)
    assert sorted_dicts(_emit_relation_like(context)) == sorted_dicts([
        {'type': 'table', 'schema': 'sch'},
        {'type': 'view', 'schema': 'sch'},
    ])


def test_emit_relation_like_join_adds_database_and_join_flag():
    text = 'SELECT * FROM foo JOIN '
    token = last_non_whitespace_token(text)
    context = _build_suggest_context(token, text, None, text, empty_identifier())
    assert sorted_dicts(_emit_relation_like(context)) == sorted_dicts([
        {'type': 'database'},
        {'type': 'table', 'schema': [], 'join': True},
        {'type': 'view', 'schema': []},
    ])


def test_emit_relation_like_truncate_omits_view():
    text = 'TRUNCATE '
    context = _build_suggest_context('truncate', text, None, text, empty_identifier())
    assert sorted_dicts(_emit_relation_like(context)) == sorted_dicts([
        {'type': 'database'},
        {'type': 'table', 'schema': []},
    ])


def test_emit_relation_name_with_schema_parent():
    identifier = SimpleNamespace(get_parent_name=lambda: 'sch')
    context = _build_suggest_context('table', '', None, '', identifier)
    assert _emit_relation_name(context) == [{'type': 'table', 'schema': 'sch'}]


def test_emit_relation_name_without_schema_parent():
    context = _build_suggest_context('view', '', None, '', empty_identifier())
    assert _emit_relation_name(context) == [{'type': 'schema'}, {'type': 'view', 'schema': []}]


@pytest.mark.xfail
def test_emit_on_with_parent_filters_tables():
    identifier = SimpleNamespace(get_parent_name=lambda: 'a')
    text = 'SELECT * FROM abc a JOIN def d ON a.'
    context = _build_suggest_context('on', text, None, text, identifier)
    assert sorted_dicts(_emit_on(context)) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'abc', 'a')]},
        # xfail because these currently also are returned
        # {'type': 'table', 'schema': 'a'},
        # {'type': 'view', 'schema': 'a'},
        # {'type': 'function', 'schema': 'a'},
    ])


def test_emit_on_without_parent_uses_fk_join_and_aliases():
    text = 'select a.x, b.y from abc a join bcd b on '
    context = _build_suggest_context('on', text, None, text, empty_identifier())
    assert _emit_on(context) == [
        {'type': 'fk_join', 'tables': [(None, 'abc', 'a'), (None, 'bcd', 'b')]},
        {'type': 'alias', 'aliases': ['a', 'b']},
    ]


def test_emit_on_without_visible_tables_adds_database_and_table():
    text = 'grant select on '
    context = _build_suggest_context('on', text, None, text, empty_identifier())
    assert _emit_on(context) == [
        {'type': 'fk_join', 'tables': []},
        {'type': 'alias', 'aliases': []},
        {'type': 'database'},
        {'type': 'table', 'schema': []},
    ]


def test_emit_database():
    context = _build_suggest_context('database', '', None, '', empty_identifier())
    assert _emit_database(context) == [{'type': 'database'}]


def test_emit_where_token_returns_charset_suggestion_when_available(monkeypatch):
    text = 'select * from tabl where foo = '
    where_token = next(token for token in sqlparse.parse(text)[0].tokens if isinstance(token, sqlparse.sql.Where))
    context = _build_suggest_context(where_token, text, None, text, empty_identifier())
    suggestion = [{'type': 'character_set'}]

    monkeypatch.setattr(completion_engine, '_charset_suggestion', lambda _tokens: suggestion)
    monkeypatch.setattr(
        completion_engine,
        'suggest_based_on_last_token',
        lambda *_args: pytest.fail('suggest_based_on_last_token should not be called'),
    )

    assert _emit_where_token(context) == suggestion


def test_emit_where_token_prepends_enum_value_for_where_fallback(monkeypatch):
    text = 'select * from tabl where foo = '
    where_token = next(token for token in sqlparse.parse(text)[0].tokens if isinstance(token, sqlparse.sql.Where))
    context = _build_suggest_context(where_token, text, None, text, empty_identifier())
    prev_keyword = SimpleNamespace(value='where')
    enum_suggestion = {'type': 'enum_value'}
    fallback = [{'type': 'keyword'}]

    monkeypatch.setattr(completion_engine, '_charset_suggestion', lambda _tokens: None)
    monkeypatch.setattr(completion_engine, 'find_prev_keyword', lambda _text: (prev_keyword, 'select * from tabl where '))
    monkeypatch.setattr(completion_engine, '_enum_value_suggestion', lambda _original, _full: enum_suggestion)
    monkeypatch.setattr(completion_engine, 'suggest_based_on_last_token', lambda *_args: fallback)

    assert _emit_where_token(context) == [enum_suggestion] + fallback


def test_emit_where_token_returns_fallback_for_non_where_keyword(monkeypatch):
    text = 'select * from tabl where foo = '
    where_token = next(token for token in sqlparse.parse(text)[0].tokens if isinstance(token, sqlparse.sql.Where))
    context = _build_suggest_context(where_token, text, None, text, empty_identifier())
    fallback = [{'type': 'keyword'}]

    monkeypatch.setattr(completion_engine, '_charset_suggestion', lambda _tokens: None)
    monkeypatch.setattr(
        completion_engine,
        'find_prev_keyword',
        lambda _text: (SimpleNamespace(value='from'), 'select * from tabl '),
    )
    monkeypatch.setattr(completion_engine, '_enum_value_suggestion', lambda _original, _full: {'type': 'enum_value'})
    monkeypatch.setattr(completion_engine, 'suggest_based_on_last_token', lambda *_args: fallback)

    assert _emit_where_token(context) == fallback


def test_emit_where_token_handles_convert_using_with_trailing_partial_name(monkeypatch):
    text = 'select * from tabl where convert(foo using utf'
    where_token = next(token for token in sqlparse.parse(text)[0].tokens if isinstance(token, sqlparse.sql.Where))
    context = _build_suggest_context(where_token, text, None, text, empty_identifier())

    monkeypatch.setattr(
        completion_engine,
        'suggest_based_on_last_token',
        lambda *_args: pytest.fail('suggest_based_on_last_token should not be called'),
    )

    assert _emit_where_token(context) == [{'type': 'character_set'}]


def test_emit_binary_or_comma_prepends_enum_value_for_where_fallback(monkeypatch):
    text = 'select * from tabl where foo = '
    context = _build_suggest_context('=', text, None, text, empty_identifier())
    prev_keyword = SimpleNamespace(value='where')
    enum_suggestion = {'type': 'enum_value'}
    fallback = [{'type': 'column', 'tables': [(None, 'tabl', None)]}]

    monkeypatch.setattr(completion_engine, 'find_prev_keyword', lambda _text: (prev_keyword, 'select * from tabl where '))
    monkeypatch.setattr(completion_engine, '_enum_value_suggestion', lambda _original, _full: enum_suggestion)
    monkeypatch.setattr(completion_engine, 'suggest_based_on_last_token', lambda *_args: fallback)

    assert _emit_binary_or_comma(context) == [enum_suggestion] + fallback


def test_emit_binary_or_comma_uses_keyword_fallback_for_nonprogressing_rewind(monkeypatch):
    text = 'select * from tabl where foo = '
    context = _build_suggest_context(',', text, None, text, empty_identifier())
    prev_keyword = SimpleNamespace(value='where')
    fallback = [{'type': 'keyword'}]

    monkeypatch.setattr(completion_engine, 'find_prev_keyword', lambda _text: (prev_keyword, text.rstrip()))
    monkeypatch.setattr(completion_engine, '_enum_value_suggestion', lambda _original, _full: None)
    monkeypatch.setattr(
        completion_engine,
        'suggest_based_on_last_token',
        lambda *_args: pytest.fail('suggest_based_on_last_token should not be called'),
    )
    monkeypatch.setattr(completion_engine, '_keyword_suggestions', lambda: fallback)

    assert _emit_binary_or_comma(context) == fallback


def test_emit_binary_or_comma_returns_rewound_fallback_without_where_enum(monkeypatch):
    text = 'select * from tabl and '
    context = _build_suggest_context('and', text, None, text, empty_identifier())
    fallback = [{'type': 'keyword'}]

    monkeypatch.setattr(
        completion_engine,
        'find_prev_keyword',
        lambda _text: (SimpleNamespace(value='from'), 'select * from '),
    )
    monkeypatch.setattr(completion_engine, '_enum_value_suggestion', lambda _original, _full: {'type': 'enum_value'})
    monkeypatch.setattr(completion_engine, 'suggest_based_on_last_token', lambda *_args: fallback)

    assert _emit_binary_or_comma(context) == fallback


@pytest.mark.parametrize(
    ('token', 'expected'),
    [
        (None, False),
        (SimpleNamespace(value='where'), True),
        (SimpleNamespace(value='HAVING'), True),
        (SimpleNamespace(value='from'), False),
        (SimpleNamespace(value=''), False),
    ],
)
def test_is_where_or_having(token, expected):
    assert _is_where_or_having(token) is expected


@pytest.mark.parametrize('exc_type', [TypeError, AttributeError])
def test_suggest_type_returns_keyword_suggestions_when_sqlparse_parse_errors(monkeypatch, exc_type):
    monkeypatch.setattr(completion_engine.sqlparse, 'parse', lambda _text: (_ for _ in ()).throw(exc_type()))

    assert suggest_type('select 1', 'select 1') == [{'type': 'keyword'}]


@pytest.mark.parametrize('exc_type', [TypeError, AttributeError])
def test_suggest_type_returns_keyword_suggestions_when_word_parse_errors(monkeypatch, exc_type):
    parse_inputs: list[str] = []
    original_parse = sqlparse.parse

    def fake_parse(text: str):
        parse_inputs.append(text)
        if len(parse_inputs) == 1:
            return [original_parse('select ')[0]]
        raise exc_type()

    monkeypatch.setattr(completion_engine.sqlparse, 'parse', fake_parse)

    assert suggest_type('select foo', 'select foo') == [{'type': 'keyword'}]
    assert parse_inputs == ['select ', 'foo']


def test_suggest_type_dispatches_backslash_commands_to_suggest_special(monkeypatch):
    parse_inputs: list[str] = []
    special_inputs: list[str] = []
    original_parse = sqlparse.parse

    def fake_parse(text: str):
        parse_inputs.append(text)
        return [original_parse('\\dt ')[0]]

    monkeypatch.setattr(completion_engine.sqlparse, 'parse', fake_parse)
    monkeypatch.setattr(
        completion_engine,
        'suggest_special',
        lambda text: special_inputs.append(text) or [{'type': 'special'}],
    )
    monkeypatch.setattr(
        completion_engine,
        'suggest_based_on_last_token',
        lambda *_args: [{'type': 'keyword'}],
    )

    suggestions = suggest_type('\\dt', '\\dt')

    assert parse_inputs == ['\\dt']
    assert special_inputs == ['\\dt']
    assert suggestions == [{'type': 'special'}]


def test_suggest_type_handles_whitespace_only_statement(monkeypatch):
    whitespace_statement = Statement([Token(tokens.Text.Whitespace, ' ')])
    monkeypatch.setattr(completion_engine.sqlparse, 'parse', lambda _text: [whitespace_statement])
    monkeypatch.setattr(completion_engine, 'suggest_based_on_last_token', lambda *_args: [{'type': 'fallback'}])

    assert suggest_type(' ', ' ') == [{'type': 'fallback'}]


def test_suggest_type_handles_parser_results_shorter_than_cursor(monkeypatch):
    statements = [
        Statement([Token(tokens.Keyword, 'SELECT')]),
        Statement([Token(tokens.Keyword, 'SELECT')]),
    ]
    monkeypatch.setattr(completion_engine.sqlparse, 'parse', lambda _text: statements)
    monkeypatch.setattr(completion_engine, 'suggest_based_on_last_token', lambda *_args: [{'type': 'fallback'}])

    assert suggest_type('long cursor text', 'long cursor text') == [{'type': 'fallback'}]


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('/', [{'type': 'special'}]),
        ('use ', [{'type': 'database'}]),
        ('connect ', [{'type': 'database'}]),
        ('/use ', [{'type': 'database'}]),
        ('/connect ', [{'type': 'database'}]),
        ('tableformat ', [{'type': 'table_format'}]),
        ('redirectformat ', [{'type': 'table_format'}]),
        ('/tableformat ', [{'type': 'table_format'}]),
        ('/redirectformat ', [{'type': 'table_format'}]),
        ('/f ', [{'type': 'favoritequery'}]),
        ('/fs ', [{'type': 'favoritequery'}]),
        ('/fs rep', [{'type': 'favoritequery'}]),
        ('/fd ', [{'type': 'favoritequery'}]),
        ('/f report', [{'type': 'favoritequery'}]),
        ('/f report ', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/f report --u', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/f report -', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/f report --', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/f report -- ', []),
        ('/f report positional', []),
        ('/f report positional ', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/f report --user=', []),
        (
            '/f report --user=henry ',
            [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': {'user'}}],
        ),
        ('/f report --user ', []),
        ('/f report --user henry', []),
        (
            '/f report --user henry ',
            [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': {'user'}}],
        ),
        (
            '/f report --start-date 2026-08-01 ',
            [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': {'start-date'}}],
        ),
        ('/f report -- --user', []),
        ('/f report --user="henry', []),
        ('/dt ', [{'type': 'table', 'schema': []}, {'type': 'view', 'schema': []}, {'type': 'schema'}]),
        ('/dt+ ', [{'type': 'table', 'schema': []}, {'type': 'view', 'schema': []}, {'type': 'schema'}]),
        (
            '/. ',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--show', '--page', '--throttle', '--help'],
                },
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        (
            'source ',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--show', '--page', '--throttle', '--help'],
                },
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        (
            'source --s',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--show', '--page', '--throttle', '--help'],
                }
            ],
        ),
        ('source --special', []),
        (
            'source --special ',
            [
                {'type': 'special_subcommand', 'subcommands': ['--show', '--page', '--throttle', '--help']},
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        (
            'source --special --s',
            [{'type': 'special_subcommand', 'subcommands': ['--show', '--page', '--throttle', '--help']}],
        ),
        ('source --show', []),
        (
            'source --show ',
            [
                {'type': 'special_subcommand', 'subcommands': ['--special', '--page', '--throttle', '--help']},
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        (
            'source --show --special ',
            [
                {'type': 'special_subcommand', 'subcommands': ['--page', '--throttle', '--help']},
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        (
            'source --show --special --page ',
            [{'type': 'special_subcommand', 'subcommands': ['--throttle', '--help']}, SOURCE_FILE_SUGGESTION],
        ),
        (
            'source --h',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--show', '--page', '--throttle', '--help'],
                }
            ],
        ),
        ('source --help', []),
        ('source --help ', []),
        ('source --show --help ignored.sql', []),
        (
            'source --show "query',
            [{'type': 'file_name', 'quote_spaces': True, 'source_filename': '"query'}],
        ),
        (
            'source --throttle 0.25 "query',
            [{'type': 'file_name', 'quote_spaces': True, 'source_filename': '"query'}],
        ),
        (
            'source --throttle=0.25 "query',
            [{'type': 'file_name', 'quote_spaces': True, 'source_filename': '"query'}],
        ),
        ('source --throttle "', [{'type': 'file_name', 'quote_spaces': True, 'source_filename': ''}]),
        ('source --throttle', []),
        ('source --throttle ', []),
        ('source --throttle 0.25', []),
        (
            'source --throttle 0.25 ',
            [
                {'type': 'special_subcommand', 'subcommands': ['--special', '--show', '--page', '--help']},
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        ('source --throttle=0.25', []),
        (
            'source --throttle=0.25 ',
            [
                {'type': 'special_subcommand', 'subcommands': ['--special', '--show', '--page', '--help']},
                SOURCE_FILE_SUGGESTION,
            ],
        ),
        (
            'source --special query.sql',
            [{'type': 'file_name', 'quote_spaces': True, 'source_filename': 'query.sql'}],
        ),
        ('source query.sql', [{'type': 'file_name', 'quote_spaces': True, 'source_filename': 'query.sql'}]),
        (
            'source query.sql ',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--show', '--page', '--throttle', '--help'],
                }
            ],
        ),
        (
            'source query.sql --show ',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--page', '--throttle', '--help'],
                }
            ],
        ),
        ('source query.sql --throttle ', []),
        (
            'source query.sql --throttle 0.25 ',
            [
                {
                    'type': 'special_subcommand',
                    'subcommands': ['--special', '--show', '--page', '--help'],
                }
            ],
        ),
        ('source -- ', [SOURCE_FILE_SUGGESTION]),
        ('source -- query.sql', [{'type': 'file_name', 'quote_spaces': True, 'source_filename': 'query.sql'}]),
        ('source first.sql second.sql', []),
        ('\\o ', [{'type': 'file_name', 'all_files': True}]),
        ('/o ', [{'type': 'file_name', 'all_files': True}]),
        ('\\once ', [{'type': 'file_name', 'all_files': True}]),
        ('/once ', [{'type': 'file_name', 'all_files': True}]),
        ('tee ', [{'type': 'file_name', 'all_files': True}]),
        ('/tee ', [{'type': 'file_name', 'all_files': True}]),
        ('/e ', [{'type': 'file_name', 'quote_spaces': True, 'source_filename': ''}]),
        ('/edit ', [{'type': 'file_name', 'quote_spaces': True, 'source_filename': ''}]),
        ('\\e "my queries/r', [{'type': 'file_name', 'quote_spaces': True, 'source_filename': '"my queries/r'}]),
        ('/llm ', [{'type': 'llm'}]),
        ('/ai ', [{'type': 'llm'}]),
        ('/config ', [{'type': 'special_subcommand', 'subcommands': ['help', 'get', 'search', 'edit']}]),
        ('/config g', [{'type': 'special_subcommand', 'subcommands': ['help', 'get', 'search', 'edit']}]),
        ('/config s', [{'type': 'special_subcommand', 'subcommands': ['help', 'get', 'search', 'edit']}]),
        ('/config e', [{'type': 'special_subcommand', 'subcommands': ['help', 'get', 'search', 'edit']}]),
        ('\\config ', [{'type': 'special_subcommand', 'subcommands': ['help', 'get', 'search', 'edit']}]),
        ('/config help', []),
        ('/config edit', []),
        ('/config edit ', []),
        ('/config get', []),
        ('/config get ', [{'type': 'config_property', 'prefix': ''}]),
        ('/config get main.sh', [{'type': 'config_property', 'prefix': 'main.sh'}]),
        ('\\config get warnings', [{'type': 'config_property', 'prefix': 'warnings'}]),
        ('/config get main.show_warnings ', []),
        ('/config search', []),
        ('/config search ', []),
        ('/favorite ', [{'type': 'special_subcommand', 'subcommands': list(FAVORITE_SUBCOMMANDS)}]),
        ('/favorite h', [{'type': 'special_subcommand', 'subcommands': list(FAVORITE_SUBCOMMANDS)}]),
        ('\\favorite l', [{'type': 'special_subcommand', 'subcommands': list(FAVORITE_SUBCOMMANDS)}]),
        ('/favorite help', []),
        ('/favorite help ', []),
        ('/favorite list', []),
        ('/favorite list ', []),
        ('/favorite reload', []),
        ('/favorite reload ', []),
        ('/favorite run', []),
        ('/favorite run ', [{'type': 'favoritequery'}]),
        ('/favorite run rep', [{'type': 'favoritequery'}]),
        ('/favorite run report ', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('\\favorite RUN report --u', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/favorite run report --user=', []),
        (
            '/favorite run report --user=henry ',
            [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': {'user'}}],
        ),
        ('/favorite eval', []),
        ('/favorite eval ', [{'type': 'favoritequery'}]),
        ('/favorite eval rep', [{'type': 'favoritequery'}]),
        ('/favorite eval report ', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('\\favorite EVAL report --u', [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': set()}]),
        ('/favorite eval report --user=', []),
        (
            '/favorite eval report --user=henry ',
            [{'type': 'favoritequery_template_key', 'name': 'report', 'used_keys': {'user'}}],
        ),
        ('/favorite save', []),
        ('/favorite save ', [{'type': 'favoritequery'}]),
        ('/favorite save rep', [{'type': 'favoritequery'}]),
        ('\\favorite SAVE ', [{'type': 'favoritequery'}]),
        ('/favorite edit', []),
        ('/favorite edit ', [{'type': 'favoritequery'}]),
        ('/favorite edit rep', [{'type': 'favoritequery'}]),
        ('/favorite edit report ', []),
        ('/favorite edit report extra', []),
        ('\\favorite EDIT ', [{'type': 'favoritequery'}]),
        ('/favorite delete', []),
        ('/favorite delete ', [{'type': 'favoritequery'}]),
        ('/favorite delete rep', [{'type': 'favoritequery'}]),
        ('/favorite delete report ', []),
        ('/favorite delete report extra', []),
        ('\\favorite DELETE ', [{'type': 'favoritequery'}]),
        ('/dsn ', [{'type': 'special_subcommand', 'subcommands': list(DSN_SUBCOMMANDS)}]),
        ('/dsn delete ', [{'type': 'dsn_alias'}]),
        ('/dsn delete pro', [{'type': 'dsn_alias'}]),
        ('/dsn delete prod ', []),
        ('/dsn edit ', [{'type': 'dsn_alias'}]),
        ('/dsn edit pro', [{'type': 'dsn_alias'}]),
        ('/dsn edit prod ', []),
        ('/dsn show', []),
        ('/dsn show ', [{'type': 'special_subcommand', 'subcommands': ['--more']}]),
        ('/dsn show --m', [{'type': 'special_subcommand', 'subcommands': ['--more']}]),
        ('/dsn show --more', []),
        ('/dsn show --more ', []),
        ('/dsn list', []),
        ('/dsn list ', []),
        ('/dsn list --m', []),
        ('/dsn list --more', []),
        ('/dsn list --more ', []),
        ('/dsn save ', [{'type': 'special_subcommand', 'subcommands': ['--more']}]),
        ('/dsn save --m', [{'type': 'special_subcommand', 'subcommands': ['--more']}]),
        ('/dsn save --more', []),
        ('/dsn save --more ', []),
        ('/dsn save --more prod', []),
        ('/dsn save prod', []),
        ('/dsn save prod ', []),
        ('/dsn help ', []),
        ('/help ', [{'type': 'keyword'}, {'type': 'special'}]),
        ('/pager ', []),
    ],
)
def test_suggest_special(text, expected):
    assert suggest_special(text) == expected


@pytest.mark.parametrize('command', [r'\u', '/u', r'\r', '/r'])
@pytest.mark.parametrize('argument', ['', 'my'])
def test_short_connection_commands_suggest_databases(command: str, argument: str) -> None:
    text = f'{command} {argument}'

    assert suggest_type(text, text) == [{'type': 'database'}]


@pytest.mark.parametrize('command', [r'\T', '/T', r'\Tr', '/Tr'])
@pytest.mark.parametrize('argument', ['', 'cs'])
def test_short_format_commands_suggest_table_formats(command: str, argument: str) -> None:
    text = f'{command} {argument}'

    assert suggest_type(text, text) == [{'type': 'table_format'}]


@pytest.mark.parametrize(
    ('text', 'query'),
    [
        ('/favorite save report ', ''),
        ('/favorite save report SELECT * FROM ', 'SELECT * FROM '),
        (r'\favorite SAVE report SELECT col', 'SELECT col'),
        ('/fs report ', ''),
        ('/fs report SELECT * FROM ', 'SELECT * FROM '),
        (r'\fs report SELECT col', 'SELECT col'),
    ],
)
def test_suggest_special_routes_favorite_save_query_to_sql_completion(monkeypatch, text: str, query: str) -> None:
    suggestions = [{'type': 'sql-query'}]
    calls: list[tuple[str, str]] = []

    def suggest_sql(full_text: str, text_before_cursor: str) -> list[dict[str, str]]:
        calls.append((full_text, text_before_cursor))
        return suggestions

    monkeypatch.setattr(completion_engine, 'suggest_type', suggest_sql)

    assert suggest_special(text) == suggestions
    assert calls == [(query, query)]


@pytest.mark.parametrize(
    ('token', 'text_before_cursor', 'word_before_cursor', 'full_text', 'expected'),
    [
        (None, '', None, '', [{'type': 'keyword'}]),
        ('', '', None, '', [{'type': 'keyword'}, {'type': 'special'}]),
        ('*', 'select *', None, 'select *', [{'type': 'keyword'}]),
        ('as', 'select 1 as ', None, 'select 1 as ', []),
        ('show', 'show ', None, 'show ', [{'type': 'show'}]),
        ('to', 'grant all on db.* to ', None, 'grant all on db.* to ', [{'type': 'user'}]),
        ('to', 'change master to ', None, 'change master to ', [{'type': 'change'}]),
        ('where', 'select * from tabl where ', '9', 'select * from tabl where ', []),
        ('where', 'select * from tabl where "fo', '"fo', 'select * from tabl where "fo', []),
        ('where', "select * from tabl where 'fo", 'fo', "select * from tabl where 'fo", []),
    ],
)
def test_suggest_based_on_last_token(token, text_before_cursor, word_before_cursor, full_text, expected):
    suggestion = suggest_based_on_last_token(
        token,
        text_before_cursor,
        word_before_cursor,
        full_text,
        empty_identifier(),
    )
    assert suggestion == expected


def test_suggest_based_on_last_token_lparen_in_exists_where_suggests_keyword():
    text = 'SELECT * FROM foo WHERE EXISTS ('
    suggestion = suggest_based_on_last_token('(', text, None, text, empty_identifier())
    assert suggestion == [{'type': 'keyword'}]


def test_suggest_based_on_last_token_lparen_in_where_any_suggests_columns_functions():
    text = 'SELECT * FROM tabl WHERE foo = ANY('
    suggestion = suggest_based_on_last_token('(', text, None, text, empty_identifier())
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'alias', 'aliases': ['tabl']},
        {'type': 'column', 'tables': [(None, 'tabl', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
    ])


def test_suggest_based_on_last_token_lparen_after_join_using_suggests_common_columns():
    text = 'select * from abc inner join def using ('
    suggestion = suggest_based_on_last_token('(', text, None, text, empty_identifier())
    assert suggestion == [{'type': 'column', 'tables': [(None, 'abc', None), (None, 'def', None)], 'drop_unique': True}]


def test_suggest_based_on_last_token_lparen_after_select_subquery_suggests_keyword():
    text = 'SELECT * FROM ('
    suggestion = suggest_based_on_last_token('(', text, None, text, empty_identifier())
    assert suggestion == [{'type': 'keyword'}]


def test_suggest_based_on_last_token_lparen_after_show_suggests_show_items():
    text = 'SHOW ('
    suggestion = suggest_based_on_last_token('(', text, None, text, empty_identifier())
    assert suggestion == [{'type': 'show'}]


def test_suggest_based_on_last_token_lparen_in_function_call_suggests_columns():
    text = 'SELECT MAX('
    full_text = 'SELECT MAX( FROM tbl'
    suggestion = suggest_based_on_last_token('(', text, None, full_text, empty_identifier())
    assert suggestion == [{'type': 'column', 'tables': [(None, 'tbl', None)]}]


@pytest.mark.parametrize(
    ('token', 'text_before_cursor', 'full_text', 'expected'),
    [
        ('call', 'call ', 'call ', [{'type': 'procedure', 'schema': []}]),
        ('set', 'character set', 'character set', [{'type': 'character_set'}]),
        ('distinct', 'select distinct ', 'select distinct ', [{'type': 'column', 'tables': []}]),
        ('database', 'drop database ', 'drop database ', [{'type': 'database'}]),
        ('template', 'create database foo with template ', 'create database foo with template ', [{'type': 'database'}]),
        ('collate', 'collate ', 'collate ', [{'type': 'collation'}]),
        ('table', 'drop table ', 'drop table ', [{'type': 'schema'}, {'type': 'table', 'schema': []}]),
        ('view', 'drop view ', 'drop view ', [{'type': 'schema'}, {'type': 'view', 'schema': []}]),
        ('function', 'drop function ', 'drop function ', [{'type': 'schema'}, {'type': 'function', 'schema': []}]),
    ],
)
def test_suggest_based_on_last_token_direct_keyword_branches(token, text_before_cursor, full_text, expected):
    suggestion = suggest_based_on_last_token(token, text_before_cursor, None, full_text, empty_identifier())
    assert suggestion == expected


def test_suggest_based_on_last_token_relation_keyword_with_schema_parent():
    identifier = SimpleNamespace(get_parent_name=lambda: 'sch')
    text = 'INSERT INTO sch.'
    suggestion = suggest_based_on_last_token('into', text, None, text, identifier)
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'table', 'schema': 'sch'},
        {'type': 'view', 'schema': 'sch'},
    ])


def test_suggest_based_on_last_token_join_keyword_marks_join_suggestions():
    text = 'SELECT * FROM foo JOIN '
    suggestion = suggest_based_on_last_token(last_non_whitespace_token(text), text, None, text, empty_identifier())
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'database'},
        {'type': 'table', 'schema': [], 'join': True},
        {'type': 'view', 'schema': []},
    ])


def test_suggest_based_on_last_token_like_in_create_table_suggests_relations():
    text = 'CREATE TABLE new LIKE '
    suggestion = suggest_based_on_last_token('like', text, None, text, empty_identifier())
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'database'},
        {'type': 'table', 'schema': []},
        {'type': 'view', 'schema': []},
    ])


@pytest.mark.xfail
def test_suggest_based_on_last_token_select_with_parent_identifier_filters_tables():
    identifier = SimpleNamespace(get_parent_name=lambda: 't1')
    text = 'SELECT t1.'
    full_text = 'SELECT t1. FROM tabl1 t1, tabl2 t2'
    suggestion = suggest_based_on_last_token('select', text, None, full_text, identifier)
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'tabl1', 't1')]},
        # xfail because these are currently also returned
        # {'type': 'table', 'schema': 't1'},
        # {'type': 'view', 'schema': 't1'},
        # {'type': 'function', 'schema': 't1'},
    ])


def test_suggest_based_on_last_token_select_inside_backticks_adds_keywords():
    text = 'SELECT `a'
    full_text = 'SELECT `a FROM tabl'
    suggestion = suggest_based_on_last_token('select', text, None, full_text, empty_identifier())
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'tabl', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'alias', 'aliases': ['tabl']},
        {'type': 'keyword'},
    ])


def test_suggest_based_on_last_token_on_without_parent_suggests_fk_join_and_aliases():
    text = 'select a.x, b.y from abc a join bcd b on '
    suggestion = suggest_based_on_last_token('on', text, None, text, empty_identifier())
    assert suggestion == [
        {'type': 'fk_join', 'tables': [(None, 'abc', 'a'), (None, 'bcd', 'b')]},
        {'type': 'alias', 'aliases': ['a', 'b']},
    ]


def test_suggest_based_on_last_token_on_without_tables_adds_database_and_table():
    text = 'grant select on '
    suggestion = suggest_based_on_last_token('on', text, None, text, empty_identifier())
    assert suggestion == [
        {'type': 'fk_join', 'tables': []},
        {'type': 'alias', 'aliases': []},
        {'type': 'database'},
        {'type': 'table', 'schema': []},
    ]


@pytest.mark.xfail
def test_suggest_based_on_last_token_on_with_parent_identifier_filters_tables():
    identifier = SimpleNamespace(get_parent_name=lambda: 'a')
    text = 'SELECT * FROM abc a JOIN def d ON a.'
    suggestion = suggest_based_on_last_token('on', text, None, text, identifier)
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'abc', 'a')]},
        # xfail because these are currently also returned
        # {'type': 'table', 'schema': 'a'},
        # {'type': 'view', 'schema': 'a'},
        # {'type': 'function', 'schema': 'a'},
    ])


def test_suggest_based_on_last_token_binary_operand_in_where_prepends_enum_value():
    text = 'SELECT * FROM tabl WHERE foo = '
    suggestion = suggest_based_on_last_token('=', text, None, text, empty_identifier())
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'enum_value', 'tables': [(None, 'tabl', None)], 'column': 'foo', 'parent': None},
        {'type': 'alias', 'aliases': ['tabl']},
        {'type': 'column', 'tables': [(None, 'tabl', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
    ])


def test_suggest_based_on_last_token_comma_recurses_to_select_suggestions():
    text = 'SELECT a, '
    full_text = 'SELECT a, FROM tabl'
    suggestion = suggest_based_on_last_token(',', text, None, full_text, empty_identifier())
    assert sorted_dicts(suggestion) == sorted_dicts([
        {'type': 'alias', 'aliases': ['tabl']},
        {'type': 'column', 'tables': [(None, 'tabl', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
    ])


def test_suggest_based_on_last_token_nonprogressing_comma_falls_back_to_keyword():
    text = ','
    suggestion = suggest_based_on_last_token(',', text, None, text, empty_identifier())
    assert suggestion == [{'type': 'keyword'}]


@pytest.mark.parametrize(
    ('identifier', 'schema', 'table', 'alias', 'expected'),
    [
        ('t', None, 'tbl', 't', True),
        ('tbl', None, 'tbl', 't', True),
        ('sch.tbl', 'sch', 'tbl', 't', True),
        ('other', 'sch', 'tbl', 't', False),
        ('sch.other', 'sch', 'tbl', 't', False),
        ('tbl', 'sch', 'other', 't', False),
    ],
)
def test_identifies(identifier, schema, table, alias, expected):
    assert identifies(identifier, schema, table, alias) is expected


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM tabl WHERE foo IN (",
        "SELECT * FROM tabl WHERE foo IN (bar, ",
    ],
)
def test_where_in_suggests_columns(expression):
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_where_equals_any_suggests_columns_or_keywords():
    text = "SELECT * FROM tabl WHERE foo = ANY("
    suggestions = suggest_type(text, text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_where_convert_using_suggests_character_set():
    text = 'SELECT * FROM tabl WHERE CONVERT(foo USING '
    suggestions = suggest_type(text, text)
    assert suggestions == [{"type": "character_set"}]


def test_where_cast_character_set_suggests_character_set():
    text = 'SELECT * FROM tabl WHERE CAST(foo AS CHAR CHARACTER SET '
    suggestions = suggest_type(text, text)
    assert suggestions == [{"type": "character_set"}]


def test_lparen_suggests_cols():
    suggestion = suggest_type("SELECT MAX( FROM tbl", "SELECT MAX(")
    assert suggestion == [{"type": "column", "tables": [(None, "tbl", None)]}]


def test_operand_inside_function_suggests_cols1():
    suggestion = suggest_type("SELECT MAX(col1 +  FROM tbl", "SELECT MAX(col1 + ")
    assert suggestion == [{"type": "column", "tables": [(None, "tbl", None)]}]


def test_operand_inside_function_suggests_cols2():
    suggestion = suggest_type("SELECT MAX(col1 + col2 +  FROM tbl", "SELECT MAX(col1 + col2 + ")
    assert suggestion == [{"type": "column", "tables": [(None, "tbl", None)]}]


def test_operand_inside_function_suggests_cols3():
    suggestion = suggest_type("SELECT MAX(col1 ||  FROM tbl", "SELECT MAX(col1 || ")
    assert suggestion == [{"type": "column", "tables": [(None, "tbl", None)]}]


def test_operand_inside_function_suggests_cols4():
    suggestion = suggest_type("SELECT MAX(col1 LIKE  FROM tbl", "SELECT MAX(col1 LIKE ")
    assert suggestion == [{"type": "column", "tables": [(None, "tbl", None)]}]


def test_operand_inside_function_suggests_cols5():
    suggestion = suggest_type("SELECT MAX(col1 DIV  FROM tbl", "SELECT MAX(col1 DIV ")
    assert suggestion == [{"type": "column", "tables": [(None, "tbl", None)]}]


@pytest.mark.xfail
def test_arrow_op_inside_function_suggests_nothing():
    suggestion = suggest_type("SELECT MAX(col1->  FROM tbl", "SELECT MAX(col1->")
    assert suggestion == []


def test_select_suggests_cols_and_funcs():
    suggestions = suggest_type("SELECT ", "SELECT ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": []},
        {"type": "column", "tables": []},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM ",
        "INSERT INTO ",
        "COPY ",
        "UPDATE ",
        "DESCRIBE ",
        "DESC ",
        "EXPLAIN ",
    ],
)
def test_expression_suggests_tables_views_and_schemas(expression):
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
        {"type": "database"},
    ])


def test_join_expression_suggests_tables_views_and_schemas():
    expression = "SELECT * FROM foo JOIN "
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": [], "join": True},
        {"type": "view", "schema": []},
        {"type": "database"},
    ])


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM sch.",
        "INSERT INTO sch.",
        "COPY sch.",
        "UPDATE sch.",
        "DESCRIBE sch.",
        "DESC sch.",
        "EXPLAIN sch.",
    ],
)
def test_expression_suggests_qualified_tables_views_and_schemas(expression):
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": "sch"},
        {"type": "view", "schema": "sch"},
    ])


def test_join_expression_suggests_qualified_tables_views_and_schemas():
    expression = "SELECT * FROM foo JOIN sch."
    suggestions = suggest_type(expression, expression)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": "sch", "join": True},
        {"type": "view", "schema": "sch"},
    ])


def test_truncate_suggests_tables_and_schemas():
    suggestions = suggest_type("TRUNCATE ", "TRUNCATE ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": []},
        {"type": "database"},
    ])


def test_truncate_suggests_qualified_tables():
    suggestions = suggest_type("TRUNCATE sch.", "TRUNCATE sch.")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": "sch"},
    ])


@pytest.mark.parametrize('preposition', ['FROM', 'IN'])
@pytest.mark.parametrize(
    'statement',
    [
        'SHOW TABLES',
        'SHOW FULL TABLES',
        'SHOW OPEN TABLES',
        'SHOW TABLE STATUS',
        'SHOW TRIGGERS',
        'SHOW EVENTS',
        'SHOW COLUMNS FROM users',
        'SHOW FULL FIELDS IN `my table`',
        'SHOW INDEX FROM users',
    ],
)
def test_show_from_suggests_databases(statement: str, preposition: str) -> None:
    text = f'{statement} {preposition} '
    assert suggest_type(text, text) == [{'type': 'database'}]
    text += 'my'
    assert suggest_type(text, text) == [{'type': 'database'}]


@pytest.mark.parametrize('preposition', ['FROM', 'IN'])
@pytest.mark.parametrize('statement', ['SHOW COLUMNS', 'SHOW FULL FIELDS', 'SHOW INDEX', 'SHOW KEYS'])
def test_show_columns_from_suggests_tables(statement: str, preposition: str) -> None:
    text = f'{statement} {preposition} '
    assert sorted_dicts(suggest_type(text, text)) == sorted_dicts([
        {'type': 'table', 'schema': []},
        {'type': 'view', 'schema': []},
        {'type': 'database'},
    ])


def test_show_binlog_events_in_does_not_suggest_databases() -> None:
    text = 'SHOW BINLOG EVENTS IN '
    assert suggest_type(text, text) == [{'type': 'keyword'}]


@pytest.mark.parametrize(
    'text',
    [
        'REVOKE SELECT ON users FROM ',
        'REVOKE SELECT, INSERT\nON test.*\nFROM ',
        'REVOKE ALL PRIVILEGES, GRANT OPTION FROM ',
        "REVOKE 'reader' FROM ro",
    ],
)
def test_revoke_from_suggests_users(text: str) -> None:
    assert suggest_type(text, text) == [{'type': 'user'}]


@pytest.mark.parametrize(
    'text',
    [
        'ALTER TABLE a ADD FOREIGN KEY (b_id) REFERENCES ',
        'CREATE TABLE a (b_id INT REFERENCES ',
        'CREATE TABLE a (b_id INT, FOREIGN KEY (b_id)\nREFERENCES us',
    ],
)
def test_references_suggests_tables(text: str) -> None:
    assert suggest_type(text, text) == [{'type': 'table', 'schema': []}, {'type': 'database'}]


def test_references_suggests_tables_of_schema() -> None:
    text = 'CREATE TABLE a (b_id INT REFERENCES test.'
    assert suggest_type(text, text) == [{'type': 'table', 'schema': 'test'}]


def test_references_privilege_does_not_suggest_tables() -> None:
    text = 'GRANT SELECT, REFERENCES '
    assert suggest_type(text, text) == [{'type': 'keyword'}]


@pytest.mark.parametrize('columns', ['', 'i', 'id, ', 'id, na', 'id DESC, ', 'name(10), ', '(LOWER('])
@pytest.mark.parametrize(
    ('start', 'table'),
    [
        ('ALTER TABLE a ADD FOREIGN KEY (b_id) REFERENCES b (', (None, 'b', None)),
        ('ALTER TABLE a ADD FOREIGN KEY (b_id) REFERENCES test.b(', ('test', 'b', None)),
        ('CREATE TABLE a (b_id INT REFERENCES b (', (None, 'b', None)),
        ('CREATE TABLE a (c_id INT REFERENCES c (id), b_id INT REFERENCES b (', (None, 'b', None)),
        ('CREATE INDEX i ON b (', (None, 'b', None)),
        ('CREATE INDEX i ON `my b` (', (None, 'my b', None)),
        ('CREATE INDEX i ON user (', (None, 'user', None)),
        ('CREATE UNIQUE INDEX i USING BTREE\nON test.b\n(', ('test', 'b', None)),
    ],
)
def test_column_list_suggests_columns_of_its_table(start: str, columns: str, table: tuple[str | None, str, None]) -> None:
    text = start + columns
    for full_text in (text, text + ') COMMENT "c"'):
        assert suggest_type(full_text, text) == [{'type': 'column', 'tables': [table]}]


@pytest.mark.parametrize(
    ('text', 'tables'),
    [
        # The list of b is closed.
        ('ALTER TABLE a ADD FOREIGN KEY (b_id) REFERENCES b (id), ADD INDEX (', ['a']),
        # This ON belongs to a join, so LOWER is not a table.
        ('CREATE VIEW v AS SELECT * FROM a JOIN b ON LOWER (', ['a', 'b']),
        ('CREATE VIEW v AS SELECT * FROM a USE INDEX (i), b JOIN c ON LOWER (', ['a']),
    ],
)
def test_other_parentheses_suggest_columns_of_statement_tables(text: str, tables: list[str]) -> None:
    (suggestion,) = suggest_type(text, text)
    assert suggestion['type'] == 'column'
    assert [table for _schema, table, _alias in suggestion['tables']] == tables


@pytest.mark.parametrize('text', ['CREATE INDEX i ON b (id ', 'CREATE INDEX i ON b (id DE', 'CREATE INDEX i ON b (id) '])
def test_index_column_is_followed_by_keywords(text: str) -> None:
    assert suggest_type(text, text) == [{'type': 'keyword'}]


@pytest.mark.parametrize(
    'text',
    [
        "LOAD DATA INFILE 'f' INTO TABLE a (",
        "LOAD DATA INFILE 'f' INTO TABLE a FIELDS TERMINATED BY ',' (",
        "LOAD DATA LOCAL INFILE 'f' INTO TABLE a (id, @name) SET ",
    ],
)
def test_load_data_suggests_columns_of_its_table(text: str) -> None:
    (suggestion,) = suggest_type(text, text)
    assert suggestion['type'] == 'column'
    # sqlparse mistakenly takes the word after the table as its alias.
    assert suggestion['tables'][0][:2] == (None, 'a')


def test_distinct_suggests_cols():
    suggestions = suggest_type("SELECT DISTINCT ", "SELECT DISTINCT ")
    assert suggestions == [{"type": "column", "tables": []}]


def test_col_comma_suggests_cols():
    suggestions = suggest_type("SELECT a, b, FROM tbl", "SELECT a, b,")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tbl"]},
        {"type": "column", "tables": [(None, "tbl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_table_comma_suggests_tables_and_schemas():
    suggestions = suggest_type("SELECT a, b FROM tbl1, ", "SELECT a, b FROM tbl1, ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
    ])


def test_into_suggests_tables_and_schemas():
    suggestion = suggest_type("INSERT INTO ", "INSERT INTO ")
    assert sorted_dicts(suggestion) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
    ])


def test_insert_into_lparen_suggests_cols():
    suggestions = suggest_type("INSERT INTO abc (", "INSERT INTO abc (")
    assert suggestions == [{"type": "column", "tables": [(None, "abc", None)]}]


def test_insert_into_lparen_partial_text_suggests_cols():
    suggestions = suggest_type("INSERT INTO abc (i", "INSERT INTO abc (i")
    assert suggestions == [{"type": "column", "tables": [(None, "abc", None)]}]


def test_insert_into_lparen_comma_suggests_cols():
    suggestions = suggest_type("INSERT INTO abc (id,", "INSERT INTO abc (id,")
    assert suggestions == [{"type": "column", "tables": [(None, "abc", None)]}]


@pytest.mark.parametrize(
    "text",
    [
        "INSERT INTO abc VALUES (1) ON DUPLICATE KEY UPDATE ",
        "INSERT INTO abc VALUES (1) ON DUPLICATE KEY UPDATE id = 1, ",
        "INSERT INTO abc SET id = 1 ON DUPLICATE KEY UPDATE ",
    ],
)
def test_on_duplicate_key_update_suggests_cols(text):
    suggestions = suggest_type(text, text)
    assert suggestions == [{"type": "column", "tables": [(None, "abc", None)]}]


def test_partially_typed_col_name_suggests_col_names():
    suggestions = suggest_type("SELECT * FROM tabl WHERE col_n", "SELECT * FROM tabl WHERE col_n")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["tabl"]},
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_dot_suggests_cols_of_a_table_or_schema_qualified_table():
    suggestions = suggest_type("SELECT tabl. FROM tabl", "SELECT tabl.")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "tabl", None)]},
        {"type": "table", "schema": "tabl"},
        {"type": "view", "schema": "tabl"},
        {"type": "function", "schema": "tabl"},
    ])


def test_dot_suggests_cols_of_an_alias():
    suggestions = suggest_type("SELECT t1. FROM tabl1 t1, tabl2 t2", "SELECT t1.")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": "t1"},
        {"type": "view", "schema": "t1"},
        {"type": "column", "tables": [(None, "tabl1", "t1")]},
        {"type": "function", "schema": "t1"},
    ])


@pytest.mark.parametrize(
    'text',
    [
        'SELECT * FROM users u JOIN orders o ON u.id = o.id ORDER BY o.|',
        'SELECT * FROM users u JOIN orders o ON u.id = o.id GROUP BY u.id, o.|',
        'SELECT DISTINCT o.| FROM users u JOIN orders o',
        'SELECT COUNT(o.|) FROM users u JOIN orders o',
        'SELECT RANK() OVER (PARTITION BY o.|) FROM users u JOIN orders o',
        'UPDATE users u JOIN orders o ON u.id = o.id SET o.|',
        'UPDATE users u JOIN orders o ON u.id = o.id SET u.id = LOWER(o.|',
        # A name after " (" is not a sub-select.
        'SELECT (o.|) FROM users u JOIN orders o',
        'SELECT * FROM users u JOIN orders o ON (o.|',
        'SELECT * FROM users u JOIN orders o ON (u.id = o.|',
        'SELECT * FROM users u JOIN orders o GROUP BY 1 HAVING (o.|',
    ],
)
def test_dot_suggests_cols_of_its_table_in_every_clause(text: str) -> None:
    before_cursor, after_cursor = text.split('|')
    suggestions = suggest_type(before_cursor + after_cursor, before_cursor)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'orders', 'o')]},
        {'type': 'table', 'schema': 'o'},
        {'type': 'view', 'schema': 'o'},
        {'type': 'function', 'schema': 'o'},
    ])


def test_dot_col_comma_suggests_cols_or_schema_qualified_table():
    suggestions = suggest_type("SELECT t1.a, t2. FROM tabl1 t1, tabl2 t2", "SELECT t1.a, t2.")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "tabl2", "t2")]},
        {"type": "table", "schema": "t2"},
        {"type": "view", "schema": "t2"},
        {"type": "function", "schema": "t2"},
    ])


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM (",
        "SELECT * FROM foo WHERE EXISTS (",
        "SELECT * FROM foo WHERE bar AND NOT EXISTS (",
        "SELECT 1 AS",
    ],
)
def test_sub_select_suggests_keyword(expression):
    suggestion = suggest_type(expression, expression)
    assert suggestion == [{"type": "keyword"}]


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM (S",
        "SELECT * FROM foo WHERE EXISTS (S",
        "SELECT * FROM foo WHERE bar AND NOT EXISTS (S",
    ],
)
def test_sub_select_partial_text_suggests_keyword(expression):
    suggestion = suggest_type(expression, expression)
    assert suggestion == [{"type": "keyword"}]


def test_outer_table_reference_in_exists_subquery_suggests_columns():
    q = "SELECT * FROM foo f WHERE EXISTS (SELECT 1 FROM bar WHERE f."
    suggestions = suggest_type(q, q)
    assert suggestions == [
        {"type": "column", "tables": [(None, "foo", "f")]},
        {"type": "table", "schema": "f"},
        {"type": "view", "schema": "f"},
        {"type": "function", "schema": "f"},
    ]


@pytest.mark.parametrize(
    'text',
    [
        'SELECT id FROM foo UNION SELECT | FROM bar b',
        'SELECT id FROM foo UNION SELECT id FROM bar b WHERE |',
        'SELECT id FROM foo UNION SELECT id FROM bar b WHERE id = 1 AND |',
        'SELECT * FROM foo JOIN (SELECT | FROM bar b) d ON d.id = foo.id',
    ],
)
def test_suggests_cols_of_the_current_query(text: str) -> None:
    before_cursor, after_cursor = text.split('|')
    suggestions = suggest_type(before_cursor + after_cursor, before_cursor)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'bar', 'b')]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': ['b']},
    ])


def test_sub_select_suggests_cols_of_both_queries() -> None:
    before_cursor = 'SELECT * FROM foo f WHERE id IN (SELECT '
    suggestions = suggest_type(before_cursor + ' FROM bar b)', before_cursor)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'bar', 'b'), (None, 'foo', 'f')]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': ['b', 'f']},
    ])


def test_union_suggests_enum_values_of_its_query() -> None:
    text = "SELECT id FROM foo UNION SELECT id FROM bar WHERE status = '"
    (suggestion,) = suggest_type(text, text)
    assert suggestion['type'] == 'enum_value'
    assert suggestion['tables'] == [(None, 'bar', None)]


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT * FROM (SELECT * FROM ",
        "SELECT * FROM foo WHERE EXISTS (SELECT * FROM ",
        "SELECT * FROM foo WHERE bar AND NOT EXISTS (SELECT * FROM ",
    ],
)
def test_sub_select_table_name_completion(expression):
    suggestion = suggest_type(expression, expression)
    assert sorted_dicts(suggestion) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
    ])


def test_sub_select_col_name_completion():
    suggestions = suggest_type("SELECT * FROM (SELECT  FROM abc", "SELECT * FROM (SELECT ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["abc"]},
        {"type": "column", "tables": [(None, "abc", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


@pytest.mark.xfail
def test_sub_select_multiple_col_name_completion():
    suggestions = suggest_type("SELECT * FROM (SELECT a, FROM abc", "SELECT * FROM (SELECT a, ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "abc", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_sub_select_dot_col_name_completion():
    suggestions = suggest_type("SELECT * FROM (SELECT t. FROM tabl t", "SELECT * FROM (SELECT t.")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "tabl", "t")]},
        {"type": "table", "schema": "t"},
        {"type": "view", "schema": "t"},
        {"type": "function", "schema": "t"},
    ])


@pytest.mark.parametrize("join_type", ["", "INNER", "LEFT", "RIGHT OUTER"])
@pytest.mark.parametrize("tbl_alias", ["", "foo"])
def test_join_suggests_tables_and_schemas(tbl_alias, join_type):
    text = f"SELECT * FROM abc {tbl_alias} {join_type} JOIN "
    suggestion = suggest_type(text, text)
    assert sorted_dicts(suggestion) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": [], "join": True},
        {"type": "view", "schema": []},
    ])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM abc a JOIN def d ON a.",
        "SELECT * FROM abc a JOIN def d ON a.id = d.id AND a.",
    ],
)
def test_join_alias_dot_suggests_cols1(sql):
    suggestions = suggest_type(sql, sql)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "abc", "a")]},
        {"type": "table", "schema": "a"},
        {"type": "view", "schema": "a"},
        {"type": "function", "schema": "a"},
    ])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM abc a JOIN def d ON a.id = d.",
        "SELECT * FROM abc a JOIN def d ON a.id = d.id AND a.id2 = d.",
    ],
)
def test_join_alias_dot_suggests_cols2(sql):
    suggestions = suggest_type(sql, sql)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "def", "d")]},
        {"type": "table", "schema": "d"},
        {"type": "view", "schema": "d"},
        {"type": "function", "schema": "d"},
    ])


@pytest.mark.parametrize(
    "sql",
    [
        "select a.x, b.y from abc a join bcd b on ",
        "select a.x, b.y from abc a join bcd b on a.id = b.id OR ",
        "select a.x, b.y from abc a join bcd b on a.id = b.id + ",
        "select a.x, b.y from abc a join bcd b on a.id = b.id < ",
    ],
)
def test_on_suggests_aliases(sql):
    suggestions = suggest_type(sql, sql)
    assert suggestions == [
        {"type": "fk_join", "tables": [(None, "abc", "a"), (None, "bcd", "b")]},
        {"type": "alias", "aliases": ["a", "b"]},
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "select abc.x, bcd.y from abc join bcd on ",
        "select abc.x, bcd.y from abc join bcd on abc.id = bcd.id AND ",
    ],
)
def test_on_suggests_tables(sql):
    suggestions = suggest_type(sql, sql)
    assert suggestions == [
        {"type": "fk_join", "tables": [(None, "abc", None), (None, "bcd", None)]},
        {"type": "alias", "aliases": ["abc", "bcd"]},
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "select a.x, b.y from abc a join bcd b on a.id = ",
        "select a.x, b.y from abc a join bcd b on a.id = b.id AND a.id2 = ",
    ],
)
def test_on_suggests_aliases_right_side(sql):
    suggestions = suggest_type(sql, sql)
    assert suggestions == [
        {"type": "fk_join", "tables": [(None, "abc", "a"), (None, "bcd", "b")]},
        {"type": "alias", "aliases": ["a", "b"]},
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "select abc.x, bcd.y from abc join bcd on ",
        "select abc.x, bcd.y from abc join bcd on abc.id = bcd.id and ",
    ],
)
def test_on_suggests_tables_right_side(sql):
    suggestions = suggest_type(sql, sql)
    assert suggestions == [
        {"type": "fk_join", "tables": [(None, "abc", None), (None, "bcd", None)]},
        {"type": "alias", "aliases": ["abc", "bcd"]},
    ]


@pytest.mark.parametrize("col_list", ["", "col1, "])
def test_join_using_suggests_common_columns(col_list):
    text = "select * from abc inner join def using (" + col_list
    assert suggest_type(text, text) == [{"type": "column", "tables": [(None, "abc", None), (None, "def", None)], "drop_unique": True}]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM abc a JOIN def d ON a.id = d.id JOIN ghi g ON g.",
        "SELECT * FROM abc a JOIN def d ON a.id = d.id AND a.id2 = d.id2 JOIN ghi g ON d.id = g.id AND g.",
    ],
)
def test_two_join_alias_dot_suggests_cols1(sql):
    suggestions = suggest_type(sql, sql)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "ghi", "g")]},
        {"type": "table", "schema": "g"},
        {"type": "view", "schema": "g"},
        {"type": "function", "schema": "g"},
    ])


def test_2_statements_2nd_current():
    suggestions = suggest_type("select * from a; select * from ", "select * from a; select * from ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
        {"type": "database"},
    ])

    suggestions = suggest_type("select * from a; select  from b", "select * from a; select ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["b"]},
        {"type": "column", "tables": [(None, "b", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])

    # Should work even if first statement is invalid
    suggestions = suggest_type("select * from; select * from ", "select * from; select * from ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
        {"type": "database"},
    ])


def test_2_statements_2nd_current_with_partial_word():
    suggestions = suggest_type("select * from a; select * from b where x", "select * from a; select * from b where x")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["b"]},
        {"type": "column", "tables": [(None, "b", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])

    suggestions = suggest_type("select * from a; select * from b y where y.x", "select * from a; select * from b y where y.x")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "column", "tables": [(None, "b", "y")]},
        {"type": "table", "schema": "y"},
        {"type": "view", "schema": "y"},
        {"type": "function", "schema": "y"},
    ])


def test_2_statements_1st_current():
    suggestions = suggest_type("select * from ; select * from b", "select * from ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
    ])

    suggestions = suggest_type("select  from a; select * from b", "select ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["a"]},
        {"type": "column", "tables": [(None, "a", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_3_statements_2nd_current():
    suggestions = suggest_type("select * from a; select * from ; select * from c", "select * from a; select * from ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": []},
        {"type": "view", "schema": []},
    ])

    suggestions = suggest_type("select * from a; select  from b; select * from c", "select * from a; select ")
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "alias", "aliases": ["b"]},
        {"type": "column", "tables": [(None, "b", None)]},
        {"type": "function", "schema": []},
        {"type": "introducer"},
    ])


def test_create_db_with_template():
    suggestions = suggest_type("create database foo with template ", "create database foo with template ")

    assert sorted_dicts(suggestions) == sorted_dicts([{"type": "database"}])


@pytest.mark.parametrize("initial_text", ["", "    ", "\t \t"])
def test_specials_included_for_initial_completion(initial_text):
    suggestions = suggest_type(initial_text, initial_text)

    assert sorted_dicts(suggestions) == sorted_dicts([{"type": "keyword"}, {"type": "special"}])


@pytest.mark.parametrize('initial_text', ['REDIRECT'])
def test_specials_included_with_caps(initial_text):
    suggestions = suggest_type(initial_text, initial_text)

    assert sorted_dicts(suggestions) == sorted_dicts([{'type': 'keyword'}, {'type': 'special'}])


def test_specials_not_included_after_initial_token():
    suggestions = suggest_type("create table foo (dt d", "create table foo (dt d")

    assert sorted_dicts(suggestions) == sorted_dicts([{"type": "keyword"}])


def test_drop_schema_qualified_table_suggests_only_tables():
    text = "DROP TABLE schema_name.table_name"
    suggestions = suggest_type(text, text)
    assert suggestions == [{"type": "table", "schema": "schema_name"}]


@pytest.mark.parametrize('names', ['', 'fo', 'foo, '])
@pytest.mark.parametrize('object_type', ['table', 'view', 'function', 'procedure', 'database', 'schema', 'user'])
def test_if_exists_suggests_same_names(object_type: str, names: str) -> None:
    text = f'drop {object_type} if exists {names}'
    text_without_condition = f'drop {object_type} {names}'
    suggestions = suggest_type(text, text)
    assert suggestions == suggest_type(text_without_condition, text_without_condition)
    assert {'type': 'keyword'} not in suggestions


def test_if_exists_with_schema_suggests_tables_in_schema() -> None:
    text = 'DROP TABLE IF EXISTS sch.'
    assert suggest_type(text, text) == [{'type': 'table', 'schema': 'sch'}]


def test_create_table_if_not_exists_suggests_tables() -> None:
    text = 'create table if not exists '
    assert suggest_type(text, text) == [{'type': 'schema'}, {'type': 'table', 'schema': []}]


@pytest.mark.parametrize('text', ['drop trigger if exists ', 'select * from foo where exists '])
def test_exists_without_names_to_suggest(text: str) -> None:
    assert suggest_type(text, text) == [{'type': 'keyword'}]


@pytest.mark.parametrize('statement', ['drop', 'create', 'alter', 'show create'])
def test_schema_suggests_databases(statement: str) -> None:
    text = f'{statement} schema '
    assert suggest_type(text, text) == [{'type': 'database'}]


@pytest.mark.parametrize('statement', ['drop', 'create', 'alter', 'show create'])
def test_procedure_suggests_procedures(statement: str) -> None:
    text = f'{statement} procedure '
    assert suggest_type(text, text) == [{'type': 'procedure', 'schema': []}]


@pytest.mark.parametrize("text", [",", "  ,", "sel ,"])
def test_handle_pre_completion_comma_gracefully(text):
    suggestions = suggest_type(text, text)

    assert iter(suggestions)


def test_cross_join():
    text = "select * from v1 cross join v2 JOIN v1.id, "
    suggestions = suggest_type(text, text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {"type": "database"},
        {"type": "table", "schema": [], "join": True},
        {"type": "view", "schema": []},
    ])


@pytest.mark.parametrize(
    "expression",
    [
        "SELECT 1 AS ",
        "SELECT 1 FROM tabl AS ",
    ],
)
def test_after_as(expression):
    suggestions = suggest_type(expression, expression)
    assert set(suggestions) == set()


@pytest.mark.parametrize(
    "expression",
    [
        "/. ",
        "select 1; /. ",
        "select 1;/. ",
        "select 1 ; /. ",
        "source ",
        "truncate table test; source ",
        "truncate table test ; source ",
        "truncate table test;source ",
    ],
)
def test_source_is_file(expression):
    # "source" has to be registered by hand because that usually happens inside MyCLI in mycli/main.py
    special_commands.register_special_command(
        ...,
        'source',
        '/. <file>',
        'Execute commands from file.',
        aliases=[special_commands.SpecialCommandAlias('/.', case_sensitive=False)],
    )
    suggestions = suggest_type(expression, expression)
    assert suggestions == [
        {'type': 'special_subcommand', 'subcommands': ['--special', '--show', '--page', '--throttle', '--help']},
        SOURCE_FILE_SUGGESTION,
    ]


@pytest.mark.parametrize(
    "expression",
    [
        "/f ",
    ],
)
def test_favorite_name_suggestion(expression):
    suggestions = suggest_type(expression, expression)
    assert suggestions == [{"type": "favoritequery"}]


def test_order_by():
    text = "select * from foo order by "
    suggestions = suggest_type(text, text)
    assert suggestions == [{"tables": [(None, "foo", None)], "type": "column"}]


def test_group_by():
    text = "select * from foo group by "
    suggestions = suggest_type(text, text)
    assert suggestions == [{"tables": [(None, "foo", None)], "type": "column"}]


@pytest.mark.parametrize(
    ("full_text", "text_before_cursor"),
    [
        ("select row_number() over (partition by ) from foo", "select row_number() over (partition by "),
        ("select row_number() over (partition by a, ) from foo", "select row_number() over (partition by a, "),
        ("select a from foo window w as (partition by ", "select a from foo window w as (partition by "),
    ],
)
def test_window_partition_by(full_text, text_before_cursor):
    suggestions = suggest_type(full_text, text_before_cursor)
    assert suggestions == [{"tables": [(None, "foo", None)], "type": "column"}]


def test_table_partition_by_suggests_keywords():
    text = "create table foo (a int) partition by "
    suggestions = suggest_type(text, text)
    assert suggestions == [{"type": "keyword"}]


@pytest.mark.parametrize('direction', ['asc', 'desc'])
def test_order_by_after_sort_direction(direction):
    text = f"select * from foo order by a {direction}, "
    suggestions = suggest_type(text, text)
    assert suggestions == [{"tables": [(None, "foo", None)], "type": "column"}]


@pytest.mark.parametrize(
    'operand',
    [
        'id as x',
        'null',
        'type',
        'user',
        'start',
        'cast(id as char)',
        'case when id = 1 then null end',
        'extract(year from id)',
    ],
)
def test_select_comma_after_keyword_in_operand(operand: str) -> None:
    text = f'select {operand}, '
    suggestions = suggest_type(f'{text} from foo', text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'foo', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': ['foo']},
    ])


@pytest.mark.parametrize('condition', ['type = 1', 'a is null', 'a is not null', 'a = cast(b as char)', 'a in (select 1)'])
def test_where_after_keyword_in_operand(condition: str) -> None:
    text = f'select * from foo where {condition} and b = '
    suggestions = suggest_type(text, text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'enum_value', 'tables': [(None, 'foo', None)], 'column': 'b', 'parent': None},
        {'type': 'column', 'tables': [(None, 'foo', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': ['foo']},
    ])


@pytest.mark.parametrize('clause', ['order by type', 'group by type', 'group by a with rollup'])
def test_list_comma_after_keyword_in_operand(clause: str) -> None:
    text = f'select * from foo {clause}, '
    suggestions = suggest_type(text, text)
    assert suggestions == [{'type': 'column', 'tables': [(None, 'foo', None)]}]


@pytest.mark.parametrize(
    'text',
    [
        'select case ',
        'select id, case ',
        'select case when ',
        'select case type when ',
        'select case when id = 1 then ',
        'select case when id = 1 then 2 else ',
        'select id from foo where case when ',
        'select id from foo order by case when id = 1 then ',
        'update foo set id = case ',
    ],
)
def test_case_suggests_columns_and_keywords(text: str) -> None:
    suggestions = suggest_type(f'{text} from foo' if 'foo' not in text else text, text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'foo', None)]},
        {'type': 'function', 'schema': []},
        {'type': 'introducer'},
        {'type': 'alias', 'aliases': ['foo']},
        {'type': 'keyword'},
    ])


def test_case_with_table_alias() -> None:
    text = 'select case when f.'
    suggestions = suggest_type(f'{text} from foo as f', text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'column', 'tables': [(None, 'foo', 'f')]},
        {'type': 'table', 'schema': 'f'},
        {'type': 'view', 'schema': 'f'},
        {'type': 'function', 'schema': 'f'},
    ])


@pytest.mark.parametrize('word', ['type', 'user', 'as', 'update', 'foo.type'])
@pytest.mark.parametrize(
    'text',
    [
        'select a, ',
        'select * from foo where ',
        'select * from foo where not ',
        'select * from foo where (',
        'select * from foo where a = 1 and ',
        'select * from foo where exists (select 1 from ',
        'delete from foo where ',
    ],
)
def test_typed_word_that_is_a_keyword(text: str, word: str) -> None:
    other_word = word.replace(word.split('.')[-1], 'other')
    assert suggest_type(text + word, text + word) == suggest_type(text + other_word, text + other_word)


@pytest.mark.parametrize('text', ['select max(', 'select * from foo join bar using (', 'insert into foo ('])
def test_typed_where_after_lparen(text: str) -> None:
    suggestions = suggest_type(f'{text}where', f'{text}where')
    assert 'column' in [suggestion['type'] for suggestion in suggestions]


@pytest.mark.parametrize('word', ['', 'na'])
@pytest.mark.parametrize(
    'clause',
    [
        'drop column',
        'drop column if exists',
        'modify column',
        'change column',
        'alter column',
        'rename column',
        'add bar int after',
        'add bar int, drop column',
    ],
)
def test_alter_table_suggests_columns(clause: str, word: str) -> None:
    text = f'alter table foo {clause} {word}'
    suggestions = suggest_type(text, text)
    assert suggestions == [{'type': 'column', 'tables': [(None, 'foo', None)]}]


@pytest.mark.parametrize('clause', ['drop', 'modify', 'change', 'alter', 'drop index bar, drop'])
def test_alter_table_suggests_columns_and_keywords(clause: str) -> None:
    text = f'alter table foo {clause} '
    suggestions = suggest_type(text, text)
    assert suggestions == [{'type': 'column', 'tables': [(None, 'foo', None)]}, {'type': 'keyword'}]


@pytest.mark.parametrize(
    'clause', ['', 'add column ', 'rename ', 'drop index ', 'modify name ', 'drop column name, ', 'add bar int after name, ']
)
def test_alter_table_suggests_keywords(clause: str) -> None:
    text = f'alter table foo {clause}'
    suggestions = suggest_type(text, text)
    assert suggestions == [{'type': 'keyword'}]


def test_table_comma_after_alias_with_as() -> None:
    text = 'select * from foo as f, '
    suggestions = suggest_type(text, text)
    assert sorted_dicts(suggestions) == sorted_dicts([
        {'type': 'database'},
        {'type': 'table', 'schema': []},
        {'type': 'view', 'schema': []},
    ])


def test_quoted_where():
    text = "'where i=';"
    suggestions = suggest_type(text, text)
    assert suggestions == [{"type": "keyword"}]


def test_find_doubled_backticks_none():
    text = 'select `ab`'
    assert _find_doubled_backticks(text) == []


def test_find_doubled_backticks_some():
    text = 'select `a``b`'
    assert _find_doubled_backticks(text) == [9, 10]


def test_inside_quotes_01():
    text = "select '"
    assert is_inside_quotes(text, len(text)) == 'single'


def test_inside_quotes_02():
    text = "select '\\'"
    assert is_inside_quotes(text, len(text)) == 'single'


def test_inside_quotes_03():
    text = "select '`"
    assert is_inside_quotes(text, len(text)) == 'single'


def test_inside_quotes_04():
    text = 'select "'
    assert is_inside_quotes(text, len(text)) == 'double'


def test_inside_quotes_05():
    text = 'select "\\"\''
    assert is_inside_quotes(text, len(text)) == 'double'


def test_inside_quotes_06():
    text = 'select ""'
    assert is_inside_quotes(text, len(text)) is False


@pytest.mark.parametrize(
    ['text', 'expected'],
    [
        ("-- don't\nselect ",          False),
        ("# don't\nselect ",           False),
        ("/* don't */ select ",        False),
        ("select 1 -- don't",          False),
        ("select 1 /* don't",          False),
        ('-- the `id\nselect ',        False),
        ("-- don't\nselect '",         'single'),
        ("/* don't */ select `",       'backtick'),
        ("select '-- ",                'single'),
        ("select '# ",                 'single'),
        ('select "/* ',                'double'),
        ('select `# ',                 'backtick'),
        ("select '-- a' '",            'single'),
        ("select 5--'",                'single'),
        ("/*!80000 select '",          'single'),
    ]
)  # fmt: skip
def test_inside_quotes_skips_comments(text: str, expected: str | bool) -> None:
    assert is_inside_quotes(text, len(text)) == expected


@pytest.mark.parametrize('comment', ["-- don't\n", "# don't\n", "/* don't */ ", '-- 5" wide\n'])
def test_suggestions_after_comment_with_quote(comment: str) -> None:
    text = comment + 'select * from us'
    assert suggest_type(text, text) == suggest_type('select * from us', 'select * from us')

    text = 'select * from users where ' + comment + 'na'
    assert suggest_type(text, text) == suggest_type('select * from users where na', 'select * from users where na')


@pytest.mark.parametrize(
    ["text", "position", "expected"],
    [
        ("select `'",      len("select `'"),  'backtick'),
        ("select `' ",     len("select `' "), 'backtick'),
        ("select `'",      -1,  'backtick'),
        ("select `'",      -2,  False),
        ('select `ab` ',   -1,  False),
        ('select `ab` ',   -2,  'backtick'),
        ('select `a``b` ', -1,  False),
        ('select `a``b` ', -2,  'backtick'),
        ('select `a``b` ', -3,  'backtick'),
        ('select `a``b` ', -4,  'backtick'),
        ('select `a``b` ', -5,  'backtick'),
        ('select `a``b` ', -6,  'backtick'),
        ('select `a``b` ', -7,  False),
        ('select `a``` ',  -1,  False),
        ('select `a``` ',  -2,  'backtick'),
        ('select `a``` ',  -3,  'backtick'),
        ('select `a``` ',  -4,  'backtick'),
        ('select ```b` ',  -1,  False),
        ('select ```b` ',  -2,  'backtick'),
    ]
)  # fmt: skip
def test_inside_quotes_backtick_01(text, position, expected):
    assert is_inside_quotes(text, position) == expected


def test_inside_quotes_backtick_02():
    """Empty backtick pairs are treated as a doubled (escaped) backtick.
    This is okay because it is invalid SQL, and we don't have to complete on it.
    """
    text = 'select ``'
    assert is_inside_quotes(text, -1) is False


def test_inside_quotes_backtick_03():
    """Empty backtick pairs are treated as a doubled (escaped) backtick.
    This is okay because it is invalid SQL, and we don't have to complete on it.
    """
    text = 'select ``'
    assert is_inside_quotes(text, -2) is False


def test_suggest_type_after_long_unbroken_token() -> None:
    blob = '0x' + 'ab' * 4000
    text = f'SELECT * FROM orders WHERE hash = {blob} AND status = '
    suggestions = suggest_type(text, text)
    assert {'type': 'enum_value', 'tables': [(None, 'orders', None)], 'column': 'status', 'parent': None} in suggestions

    qualified = f'SELECT * FROM orders o WHERE hash = {blob} AND o.status = '
    qualified_suggestions = suggest_type(qualified, qualified)
    assert {'type': 'enum_value', 'tables': [(None, 'orders', 'o')], 'column': 'status', 'parent': 'o'} in qualified_suggestions

    no_equals = f'SELECT * FROM orders WHERE hash = {blob} AND '
    no_equals_suggestions = suggest_type(no_equals, no_equals)
    assert all(item['type'] != 'enum_value' for item in no_equals_suggestions)


@pytest.mark.parametrize('name', ['`order d', '`from ', '`a (', '`a.b, c'])
@pytest.mark.parametrize('text', ['select * from `my db`.', 'select * from foo f where f.', 'insert into foo ('])
def test_backticked_name_with_spaces_keeps_context(text: str, name: str) -> None:
    assert suggest_type(text + name, text + name) == suggest_type(text + '`other', text + '`other')


@pytest.mark.parametrize(
    'line',
    [
        # The name is closed after the cursor.
        'SELECT o.`uni|t price` FROM `orders` o',
        'SELECT o.`uni|t`` price` FROM `orders` o',
        "SELECT o.`uni|t's price` FROM `orders` o",
        'SELECT o.`uni|t price` FROM `orders` o -- `',
        'SELECT o.`uni|t #1` FROM `orders` o',
        'SELECT o.`uni|t price` FROM `orders` o; SELECT `open',
        # The name is not closed.
        'SELECT o.`uni| FROM `orders` o',
        'SELECT o.`uni| FROM`orders` o',
        'SELECT o.`uni| FROM `orders` o -- `',
        'SELECT o.`uni| FROM orders o -- don`t',
        "SELECT o.`uni| FROM orders o WHERE x = '`'",
    ],
)
def test_backticked_column_keeps_table_scope(line: str) -> None:
    before, after = line.split('|')
    assert {'type': 'column', 'tables': [(None, 'orders', 'o')]} in suggest_type(before + after, before)


@pytest.mark.parametrize('after', ['t price` FROM `orders` o', ' FROM `orders` o'])
def test_unqualified_backticked_column_keeps_tables_and_aliases(after: str) -> None:
    before = 'SELECT `uni'
    suggestions = suggest_type(before + after, before)
    assert {'type': 'column', 'tables': [(None, 'orders', 'o')]} in suggestions
    assert {'type': 'alias', 'aliases': ['o']} in suggestions
