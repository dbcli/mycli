# type: ignore

from types import SimpleNamespace

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
import pytest
import sqlparse
from sqlparse.sql import Identifier, IdentifierList, Token, TokenList
from sqlparse.tokens import DML, Keyword, Punctuation

from mycli.packages.completion.completion_engine import suggest_type
from mycli.packages.completion.sql_completer import SQLCompleter
from mycli.packages.special_commands import io_commands
from mycli.packages.special_commands.favorite_queries import FavoriteQueries
from mycli.packages.utils import sql_utils, sqlparse_utils
from mycli.packages.utils.sql_utils import (
    extract_columns_from_select,
    extract_from_part,
    extract_table_identifiers,
    extract_tables,
    extract_tables_at_position,
    extract_tables_from_complete_statements,
    find_prev_keyword,
    get_last_select,
    is_destructive,
    is_dropping_database,
    is_mutating,
    is_select,
    is_subselect,
    last_word,
    need_completion_refresh,
    need_completion_reset,
    normalize_use,
    queries_start_with,
    query_is_single_table_update,
    query_starts_with,
)


def test_extract_columns_from_select():
    columns = extract_columns_from_select('SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT FROM INFORMATION_SCHEMA.COLUMNS')
    assert columns == ['COLUMN_NAME', 'DATA_TYPE', 'IS_NULLABLE', 'COLUMN_DEFAULT']


def test_extract_columns_from_select_empty():
    columns = extract_columns_from_select('')
    assert columns == []


def test_extract_columns_from_select_update():
    columns = extract_columns_from_select('UPDATE table SET value = 1 WHERE id = 1')
    assert columns == []


def test_empty_string():
    tables = extract_tables('')
    assert tables == []


def test_simple_select_single_table():
    tables = extract_tables('select * from abc')
    assert tables == [(None, 'abc', None)]


def test_simple_select_single_table_schema_qualified():
    tables = extract_tables('select * from abc.def')
    assert tables == [('abc', 'def', None)]


def test_simple_select_multiple_tables():
    tables = extract_tables('select * from abc, def')
    assert sorted(tables) == [(None, 'abc', None), (None, 'def', None)]


def test_simple_select_multiple_tables_schema_qualified():
    tables = extract_tables('select * from abc.def, ghi.jkl')
    assert sorted(tables) == [('abc', 'def', None), ('ghi', 'jkl', None)]


def test_simple_select_with_cols_single_table():
    tables = extract_tables('select a,b from abc')
    assert tables == [(None, 'abc', None)]


def test_simple_select_with_cols_single_table_schema_qualified():
    tables = extract_tables('select a,b from abc.def')
    assert tables == [('abc', 'def', None)]


def test_simple_select_with_cols_multiple_tables():
    tables = extract_tables('select a,b from abc, def')
    assert sorted(tables) == [(None, 'abc', None), (None, 'def', None)]


def test_simple_select_with_cols_multiple_tables_with_schema():
    tables = extract_tables('select a,b from abc.def, def.ghi')
    assert sorted(tables) == [('abc', 'def', None), ('def', 'ghi', None)]


def test_select_with_hanging_comma_single_table():
    tables = extract_tables('select a, from abc')
    assert tables == [(None, 'abc', None)]


def test_select_with_hanging_comma_multiple_tables():
    tables = extract_tables('select a, from abc, def')
    assert sorted(tables) == [(None, 'abc', None), (None, 'def', None)]


def test_select_with_hanging_period_multiple_tables():
    tables = extract_tables('SELECT t1. FROM tabl1 t1, tabl2 t2')
    assert sorted(tables) == [(None, 'tabl1', 't1'), (None, 'tabl2', 't2')]


def test_simple_insert_single_table():
    tables = extract_tables('insert into abc (id, name) values (1, "def")')

    # sqlparse mistakenly assigns an alias to the table
    # assert tables == [(None, 'abc', None)]
    assert tables == [(None, 'abc', 'abc')]


def test_simple_insert_single_table_schema_qualified():
    tables = extract_tables('insert into abc.def (id, name) values (1, "def")')
    assert tables == [('abc', 'def', None)]


def test_simple_update_table():
    tables = extract_tables('update abc set id = 1')
    assert tables == [(None, 'abc', None)]


def test_simple_update_table_with_schema():
    tables = extract_tables('update abc.def set id = 1')
    assert tables == [('abc', 'def', None)]


def test_join_table():
    tables = extract_tables('SELECT * FROM abc a JOIN def d ON a.id = d.num')
    assert sorted(tables) == [(None, 'abc', 'a'), (None, 'def', 'd')]


def test_join_table_schema_qualified():
    tables = extract_tables('SELECT * FROM abc.def x JOIN ghi.jkl y ON x.id = y.num')
    assert tables == [('abc', 'def', 'x'), ('ghi', 'jkl', 'y')]


def test_join_as_table():
    tables = extract_tables('SELECT * FROM my_table AS m WHERE m.a > 5')
    assert tables == [(None, 'my_table', 'm')]


JOIN_VARIANTS: list[tuple[str, bool]] = [
    ('JOIN', True),
    ('LEFT JOIN', True),
    ('RIGHT JOIN', True),
    ('INNER JOIN', True),
    ('LEFT OUTER JOIN', True),
    ('RIGHT OUTER JOIN', True),
    ('CROSS JOIN', True),
    ('STRAIGHT_JOIN', True),
    ('NATURAL JOIN', False),
    ('NATURAL INNER JOIN', False),
    ('NATURAL LEFT JOIN', False),
    ('NATURAL RIGHT JOIN', False),
    ('NATURAL LEFT OUTER JOIN', False),
    ('NATURAL RIGHT OUTER JOIN', False),
    ('left\njoin', True),
    ('RIGHT\tOUTER JOIN', True),
    ('INNER   JOIN', True),
]


def _query_with_second_join(join: str, has_condition: bool, suffix: str) -> str:
    condition = ' ON b.id = c.id' if has_condition else ''
    return f'SELECT * FROM alpha a JOIN beta b ON a.id = b.id {join} gamma c{condition} WHERE {suffix}'


@pytest.mark.parametrize(('join', 'has_condition'), JOIN_VARIANTS)
def test_extract_tables_after_join_condition(join: str, has_condition: bool) -> None:
    query = _query_with_second_join(join, has_condition, 'c.gamma_key = 1')
    assert extract_tables(query) == [(None, 'alpha', 'a'), (None, 'beta', 'b'), (None, 'gamma', 'c')]


@pytest.mark.parametrize(('join', 'has_condition'), JOIN_VARIANTS)
def test_column_suggestions_after_join_condition(join: str, has_condition: bool) -> None:
    query = _query_with_second_join(join, has_condition, 'c.')
    columns = [suggestion for suggestion in suggest_type(query, query) if suggestion['type'] == 'column']
    assert columns == [{'type': 'column', 'tables': [(None, 'gamma', 'c')]}]


@pytest.mark.parametrize(('join', 'has_condition'), JOIN_VARIANTS)
def test_column_completions_after_join_condition(join: str, has_condition: bool) -> None:
    query = _query_with_second_join(join, has_condition, 'c.')
    completer = SQLCompleter()
    completer.set_dbname('test_schema')
    completer.extend_schemata('test_schema')
    completer.extend_relations([('alpha',), ('beta',), ('gamma',)], kind='tables')
    completer.extend_columns([('alpha', 'alpha_key'), ('beta', 'beta_key'), ('gamma', 'gamma_key')], kind='tables')
    completions = completer.get_completions(Document(query), CompleteEvent(completion_requested=True))
    assert {completion.text for completion in completions} == {'*', 'gamma_key'}


@pytest.mark.parametrize(
    ('query', 'expected'),
    [
        (
            'SELECT * FROM alpha a JOIN beta b ON a.id = b.id ORDER BY a.id',
            [(None, 'alpha', 'a'), (None, 'beta', 'b')],
        ),
        ("SELECT 'LEFT JOIN gamma' FROM alpha a WHERE a.name = 'STRAIGHT_JOIN'", [(None, 'alpha', 'a')]),
        ('SELECT * FROM alpha a WHERE a.id IN (SELECT id FROM beta)', [(None, 'alpha', 'a')]),
        (
            'SELECT * FROM alpha a JOIN beta b ON a.id = b.id UNION SELECT * FROM gamma c',
            [(None, 'alpha', 'a'), (None, 'beta', 'b'), (None, 'gamma', 'c')],
        ),
    ],
)
def test_extract_tables_preserves_keyword_and_subquery_scope(query: str, expected: list[tuple[str | None, str, str | None]]) -> None:
    assert extract_tables(query) == expected


def test_extract_tables_load_data() -> None:
    assert extract_tables("LOAD DATA INFILE 'f' INTO TABLE test.alpha") == [('test', 'alpha', None)]


def test_extract_tables_from_complete_statements():
    tables = extract_tables_from_complete_statements('SELECT * FROM my_table AS m WHERE m.a > 5')
    assert tables == [(None, 'my_table', 'm')]


def test_extract_tables_from_complete_statements_cte():
    tables = extract_tables_from_complete_statements('WITH my_cte (id, num) AS ( SELECT id, COUNT(1) FROM my_table GROUP BY id ) SELECT *')
    assert tables == [(None, 'my_table', None)]


# this would confuse plain extract_tables() per #1122
def test_extract_tables_from_multiple_complete_statements():
    tables = extract_tables_from_complete_statements(r'/tableformat sql-insert; SELECT * FROM my_table AS m WHERE m.a > 5')
    assert tables == [(None, 'my_table', 'm')]


def test_query_starts_with():
    query = 'USE test;'
    assert query_starts_with(query, ('use',)) is True

    query = 'DROP DATABASE test;'
    assert query_starts_with(query, ('use',)) is False


def test_query_starts_with_comment():
    query = '# comment\nUSE test;'
    assert query_starts_with(query, ('use',)) is True


def test_query_starts_with_only_comments():
    query = '-- first\n\n-- second'
    assert query_starts_with(query, ('use',)) is False
    assert is_destructive(['drop'], query) is False


def test_queries_start_with():
    sql = '# comment\nshow databases;use foo;'
    assert queries_start_with(sql, ['show', 'select']) is True
    assert queries_start_with(sql, ['use', 'drop']) is True
    assert queries_start_with(sql, ['delete', 'update']) is False


@pytest.mark.parametrize(
    ('text', 'include', 'expected'),
    [
        ('abc', 'alphanum_underscore', 'abc'),
        (' abc', 'alphanum_underscore', 'abc'),
        ('', 'alphanum_underscore', ''),
        (' ', 'alphanum_underscore', ''),
        ('abc ', 'alphanum_underscore', ''),
        ('abc def', 'alphanum_underscore', 'def'),
        ('abc def ', 'alphanum_underscore', ''),
        ('abc def;', 'alphanum_underscore', ''),
        ('bac $def', 'alphanum_underscore', 'def'),
        ('bac $def', 'most_punctuations', '$def'),
        (r'bac \def', 'most_punctuations', r'\def'),
        (r'bac \def;', 'most_punctuations', r'\def;'),
        ('bac::def', 'most_punctuations', 'def'),
        ('abc:def', 'many_punctuations', 'def'),
        ('abc.def', 'all_punctuations', 'abc.def'),
    ],
)
def test_last_word(text, include, expected):
    assert last_word(text, include=include) == expected


@pytest.mark.parametrize(
    ('marked_sql', 'expected'),
    [
        # Each query of a UNION has its own tables.
        ('SELECT | FROM a UNION SELECT id FROM b', ['a']),
        ('SELECT id FROM a UNION SELECT | FROM b', ['b']),
        ('SELECT id FROM a UNION ALL SELECT id FROM b WHERE | UNION SELECT id FROM c', ['b']),
        ('SELECT id FROM a EXCEPT SELECT id FROM b WHERE |', ['b']),
        ('(SELECT id FROM a) UNION (SELECT | FROM b)', ['b']),
        ('INSERT INTO a SELECT id FROM b UNION SELECT | FROM c', ['c']),
        # These clauses belong to the whole UNION.
        ('SELECT id FROM a UNION SELECT id FROM b ORDER BY |', ['a']),
        ('INSERT INTO a SELECT 1 FROM b UNION SELECT 1 FROM c ON DUPLICATE KEY UPDATE |', ['a', 'b']),
        # A sub-select can use the tables of the queries around it.
        ('SELECT id FROM a WHERE id IN (SELECT | FROM b)', ['b', 'a']),
        ('SELECT id FROM a WHERE id IN (SELECT id FROM b WHERE id = (SELECT MAX(|) FROM c))', ['c', 'b', 'a']),
        ('SELECT id FROM a JOIN b ON b.id = (SELECT | FROM c)', ['c', 'a', 'b']),
        ('SELECT id FROM a, LATERAL (SELECT id FROM b WHERE |', ['b', 'a']),
        ('SELECT (SELECT COUNT(*) FROM b WHERE |) FROM a', ['b', 'a']),
        ('UPDATE a SET id = (SELECT id FROM b WHERE |', ['b', 'a']),
        # A derived table and a CTE can not.
        ('SELECT id FROM a JOIN (SELECT | FROM b) d ON d.id = a.id', ['b']),
        ('WITH c AS (SELECT | FROM b) SELECT id FROM a', ['b']),
        # The tables of a sub-select are not used outside of it.
        ('SELECT id FROM a WHERE id IN (SELECT id FROM b) AND |', ['a']),
        ('SELECT id FROM (SELECT id FROM b) d WHERE |', ['d']),
        # Other parentheses, and words that only look like the start of a query.
        ('SELECT id FROM a WHERE (id = 1 OR |) ORDER BY id', ['a']),
        ("SELECT 'UNION', `union` FROM a /* UNION SELECT */ WHERE |", ['a']),
        # Statements in a routine.
        ('CREATE PROCEDURE p() BEGIN SELECT id FROM a; SELECT | FROM b; SELECT id FROM c; END', ['b']),
    ],
)
def test_extract_tables_at_position(marked_sql: str, expected: list[str]) -> None:
    position = marked_sql.index('|')
    tables = extract_tables_at_position(marked_sql.replace('|', ''), position)
    assert [table for _schema, table, _alias in tables] == expected


def test_is_subselect_returns_false_for_non_group_token():
    token = sqlparse.parse('foo')[0].tokens[0]
    assert is_subselect(token) is False


def test_is_subselect_returns_false_for_group_without_dml():
    token = sqlparse.parse('(foo)')[0].tokens[0]
    assert is_subselect(token) is False


def test_is_subselect_returns_true_for_group_with_select():
    token = sqlparse.parse('(select 1)')[0].tokens[0]
    assert is_subselect(token) is True


def test_get_last_select_returns_empty_token_list_without_select():
    parsed = sqlparse.parse('update t set x = 1')[0]
    assert list(get_last_select(parsed).flatten()) == []


def test_get_last_select_returns_single_select_statement():
    parsed = sqlparse.parse('select c1')[0]
    tokens = get_last_select(parsed)
    assert ''.join(token.value for token in tokens.flatten()) == 'select c1'


def test_get_last_select_returns_single_select_statement_with_from():
    parsed = sqlparse.parse('select c1 from')[0]
    tokens = get_last_select(parsed)
    assert ''.join(token.value for token in tokens.flatten()) == 'select c1 from'


def test_get_last_select_returns_last_top_level_select():
    parsed = sqlparse.parse('select c1 union select c2')[0]
    tokens = get_last_select(parsed)
    assert ''.join(token.value for token in tokens.flatten()) == 'select c2'


def test_get_last_select_keeps_outer_select_for_nested_subselect():
    parsed = sqlparse.parse('select c1 from (select c2')[0]
    tokens = get_last_select(parsed)
    assert ''.join(token.value for token in tokens.flatten()) == 'select c2'


def token_values(tokens):
    return [token.value for token in tokens if not getattr(token, 'is_whitespace', False)]


# todo: coverage of stop_at_punctuation parameter
def test_extract_from_part_returns_identifier_after_from():
    parsed = sqlparse.parse('select * from abc')[0]
    tokens = extract_from_part(parsed)
    assert token_values(tokens) == ['abc']


def test_extract_from_part_returns_identifier_list():
    parsed = sqlparse.parse('select * from abc, def')[0]
    tokens = extract_from_part(parsed)
    assert token_values(tokens) == ['abc, def']


def test_extract_from_part_handles_multiple_joins_and_skips_on_clause():
    parsed = sqlparse.parse('select * from abc join def on abc.id = def.id join ghi')[0]
    tokens = extract_from_part(parsed)
    assert token_values(tokens) == ['abc', 'join', 'def', 'ghi']


def test_extract_from_part_recurses_into_subselect_and_stops_at_punctuation():
    parsed = sqlparse.parse('select * from (select * from inner_table), outer_table')[0]
    tokens = extract_from_part(parsed)
    assert token_values(tokens) == ['inner_table']


def test_extract_from_part_stops_at_punctuation_when_requested():
    parsed = TokenList([Token(Keyword, 'FROM'), Token(Punctuation, ','), Token(Keyword, 'SELECT')])
    tokens = extract_from_part(parsed, stop_at_punctuation=True)
    assert token_values(tokens) == []


def test_extract_table_identifiers_handles_identifier_list():
    parsed = sqlparse.parse('select * from abc a, def d')[0]
    token_stream = extract_from_part(parsed)
    assert list(extract_table_identifiers(token_stream)) == [
        (None, 'abc', 'a'),
        (None, 'def', 'd'),
    ]


def test_extract_table_identifiers_handles_schema_qualified_identifier():
    parsed = sqlparse.parse('select * from abc.def x')[0]
    token_stream = extract_from_part(parsed)
    assert list(extract_table_identifiers(token_stream)) == [('abc', 'def', 'x')]


def test_extract_table_identifiers_handles_function_tokens():
    parsed = sqlparse.parse('select * from my_func()')[0]
    token_stream = extract_from_part(parsed)
    assert list(extract_table_identifiers(token_stream)) == [(None, 'my_func', 'my_func')]


def test_extract_table_identifiers_skips_identifier_list_entries_without_identifier_methods():
    class BrokenIdentifierList(IdentifierList):
        def get_identifiers(self):
            return [object()]

    assert list(extract_table_identifiers(iter([BrokenIdentifierList([])]))) == []


def test_extract_table_identifiers_uses_name_when_identifier_has_no_real_name():
    class NamelessIdentifier(Identifier):
        def get_real_name(self):
            return None

        def get_parent_name(self):
            return None

        def get_name(self):
            return 'fallback_name'

        def get_alias(self):
            return None

    assert list(extract_table_identifiers(iter([NamelessIdentifier([])]))) == [
        (None, 'fallback_name', 'fallback_name'),
    ]


@pytest.mark.parametrize(
    ('sql', 'expected_keyword', 'expected_text'),
    [
        ('', None, ''),
        ('foo', None, ''),
        ('select * from foo where bar = 1', 'where', 'select * from foo where'),
        ('select * from foo where a = 1 and b = 2', 'where', 'select * from foo where'),
        ('select * from foo where a between 1 and 2', 'where', 'select * from foo where'),
        ('select count(', '(', 'select count('),
        ('select * from foo order by a desc, ', 'order by', 'select * from foo order by'),
        # Keywords in the operands before the cursor are skipped.
        ('select id as x, ', 'select', 'select'),
        ('select id as x, u.', 'select', 'select'),
        ('select id as x, `na', 'select', 'select'),
        ('select id as x /* comment, */ , ', 'select', 'select'),
        ('select null, type, user, ', 'select', 'select'),
        ('select cast(id as char), ', 'select', 'select'),
        ('select case when type = 1 then 2 end + ', 'select', 'select'),
        ('select distinct type, ', 'distinct', 'select distinct'),
        ('select @a := null, ', 'select', 'select'),
        ('select concat(type, ', '(', 'select concat('),
        ('select * from foo as f, ', 'from', 'select * from'),
        ('select * from foo where type = 1 and ', 'where', 'select * from foo where'),
        ('select * from foo where a is null or not ', 'where', 'select * from foo where'),
        ('select * from foo where a in (select b from bar) and ', 'where', 'select * from foo where'),
        ('select * from foo where a in (select null, ', 'select', 'select * from foo where a in (select'),
        ('select * from foo order  by type, ', 'order  by', 'select * from foo order  by'),
        ('update foo set a = null, ', 'set', 'update foo set'),
        ('insert into foo (type, ', '(', 'insert into foo ('),
        ('insert into foo values (null, 1), ', 'values', 'insert into foo values'),
        (
            'insert into foo values (1) on duplicate key update a = values(a), ',
            'update',
            'insert into foo values (1) on duplicate key update',
        ),
        # So is a keyword at the very end, which can be the start of a name.
        ('select id, type', 'select', 'select'),
        ('select id, update', 'select', 'select'),
        ('select * from foo where type', 'where', 'select * from foo where'),
        ('select * from foo where not foo.type', 'where', 'select * from foo where'),
        ('select * from foo where a = 1 and update', 'where', 'select * from foo where'),
        ('select * from foo where a in (type', '(', 'select * from foo where a in ('),
        ('select * from foo where a in (select type', 'select', 'select * from foo where a in (select'),
        ('select * from foo where a in (select b from user', 'from', 'select * from foo where a in (select b from'),
        # Keywords right before the cursor are not, and neither are those after an operand.
        ('select * from foo where a = 1 order', 'order', 'select * from foo where a = 1 order'),
        ('select * from foo where a is ', 'is', 'select * from foo where a is'),
        ('select * from foo where a is not ', 'is', 'select * from foo where a is'),
        ('select * from foo where type ', 'type', 'select * from foo where type'),
        # These lists don't contain operands.
        ('create table foo (a int not null, ', 'not null', 'create table foo (a int not null'),
        ('grant select, insert (a), ', '(', 'grant select, insert ('),
    ],
)
def test_find_prev_keyword(sql, expected_keyword, expected_text):
    token, text = find_prev_keyword(sql)
    assert (token.value if token else None) == expected_keyword
    assert text == expected_text


@pytest.mark.parametrize(
    ('sql', 'is_single_table'),
    [
        ('update test set x = 1', True),
        ('update test t set x = 1', True),
        ('update /* inline comment */ test set x = 1', True),
        ('/* leading comment */ update test set x = 1', True),
        ('select 1', False),
        ('', False),
        ('update', False),
        ('update test, foo set x = 1', False),
        ('update test join foo on test.id = foo.id set test.x = 1', False),
    ],
)
def test_query_is_single_table_update(sql, is_single_table):
    assert query_is_single_table_update(sql) is is_single_table


def test_extract_columns_from_select_handles_falsey_last_select(monkeypatch):
    monkeypatch.setattr(sql_utils, 'get_last_select', lambda _parsed: [])
    assert extract_columns_from_select('select 1') == []


def test_extract_columns_from_select_handles_single_identifier(monkeypatch):
    class SingleIdentifier(Identifier):
        def get_real_name(self):
            return 'column_name'

    monkeypatch.setattr(
        sql_utils,
        'get_last_select',
        lambda _parsed: TokenList([Token(DML, 'SELECT'), SingleIdentifier([])]),
    )

    assert extract_columns_from_select('select column_name') == ['column_name']


def test_extract_columns_from_select_ignores_unhandled_identifier_list_entries(monkeypatch):
    class WeirdIdentifierList(IdentifierList):
        def get_identifiers(self):
            return [object()]

    monkeypatch.setattr(
        sql_utils,
        'get_last_select',
        lambda _parsed: TokenList([Token(DML, 'SELECT'), WeirdIdentifierList([])]),
    )

    assert extract_columns_from_select('select 1') == []


def test_extract_columns_from_select_stops_at_keyword_before_collecting_columns(monkeypatch):
    monkeypatch.setattr(
        sql_utils,
        'get_last_select',
        lambda _parsed: TokenList([Token(DML, 'SELECT'), Token(Keyword, 'FROM')]),
    )

    assert extract_columns_from_select('select 1') == []


def test_extract_tables_from_complete_statements_returns_empty_for_falsey_rough_parse(monkeypatch):
    monkeypatch.setattr(sql_utils.sqlparse, 'parse', lambda _sql: [])

    assert extract_tables_from_complete_statements('select * from t') == []


def test_extract_tables_from_complete_statements_skips_cte_table_identifiers() -> None:
    assert extract_tables_from_complete_statements('with cte as (select 1) select * from cte') == []


def test_query_is_single_table_update_returns_false_when_parse_result_is_empty(monkeypatch):
    monkeypatch.setattr(sql_utils.sqlparse, 'parse', lambda _sql: [])

    assert query_is_single_table_update('update test set x = 1') is False


def test_is_destructive():
    sql = "use test;\nshow databases;\ndrop database foo;"
    assert is_destructive(["drop"], sql) is True


def test_is_destructive_update_with_where_clause():
    sql = "use test;\nshow databases;\nUPDATE test SET x = 1 WHERE id = 1;"
    assert is_destructive(["update"], sql) is False


def test_is_destructive_update_with_where_clause_and_comment():
    sql = "use test;\nshow databases;\nUPDATE /* inline comment */ test SET x = 1 WHERE id = 1;"
    assert is_destructive(["update"], sql) is False


def test_is_destructive_update_with_where_clause_and_leading_comment():
    sql = "/* leading comment */ UPDATE test SET x = 1 WHERE id = 1;"
    assert is_destructive(["update"], sql) is False


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('/*!40000 DROP DATABASE IF EXISTS `foo`*/;', True),
        ('/*!50000 TRUNCATE TABLE foo */;', True),
        ('/*M!100000 DELETE FROM foo */;', True),
        ('/*! drop table foo */;', True),
        ('/* note */ /*!40000 DROP TABLE foo*/;', True),
        ('/*!40101 SET NAMES utf8mb4 */;', False),
        ('/*!*/ select 1;', False),
        ('/* drop table foo */ select 1;', False),
        ('/*+ drop table foo */ select 1;', False),
        ("select '/*!drop table foo*/';", False),
        ('/*!40000 drop table foo', False),
    ],
)
def test_is_destructive_executable_comment(sql, expected):
    assert is_destructive(['drop', 'truncate', 'delete'], sql) is expected


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('#note\ndelete from foo;', True),
        ('#note\ndrop table foo;', True),
        ('# note\ndrop table foo;', True),
        ('select 1; #note; ok\ndrop table foo;', True),
        ('select 1;#note;\nselect 2;', False),
        ('#drop table foo; drop table bar\nselect 1;', False),
        ('select 1 #drop table foo;\n;', False),
        ("select '#note\ndrop table foo';", False),
    ],
)
def test_is_destructive_hash_comment(sql, expected):
    assert is_destructive(['drop', 'truncate', 'delete'], sql) is expected


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        (r"select 'C:\\'; drop table foo; select 'x';", True),
        (r'select "C:\\"; drop table foo; select "x";', True),
        (r"select 'it\'s; drop table foo;';", False),
        (r"select 'it\\\'s; drop table foo;';", False),
        ("select 'it''s; drop table foo;';", False),
        # a backslash right before a line break
        ("select 'a\\\n; drop table foo;';", False),
        ('select "a\\\n; drop table foo;";', False),
    ],
)
def test_is_destructive_after_string_with_backslash(sql, expected):
    assert is_destructive(['drop'], sql) is expected


def test_mysql_hash_comment_replacements_are_in_the_sqlparse_lexer():
    sqlparse_patterns = [pattern for pattern, _token_type in sqlparse.keywords.SQL_REGEX]

    assert all(pattern in sqlparse_patterns for pattern in sqlparse_utils.MYSQL_LEXER_PATTERNS)


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('WITH x AS (SELECT 1) DELETE FROM t;', True),
        ('with recursive x as (select 1), y as (select 2) delete t from t join x;', True),
        ('/* note */ WITH x AS (SELECT 1) DELETE FROM t;', True),
        ('WITH x AS (SELECT 1) UPDATE t SET a = 1;', True),
        ('WITH x AS (SELECT id FROM u WHERE id = 1) UPDATE t SET a = 1;', True),
        ('WITH x AS (SELECT 1) UPDATE t, x SET t.a = 1 WHERE t.id = 1;', True),
        ('WITH x AS (SELECT 1) UPDATE t SET a = 1 WHERE id = 1;', False),
        ('WITH x AS (SELECT 1) SELECT * FROM x;', False),
    ],
)
def test_is_destructive_with_clause(sql, expected):
    assert is_destructive(['delete', 'update'], sql) is expected


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        # updates of one table with a WHERE clause
        ("UPDATE db.t AS x SET x.a = 'where', b = now() WHERE id IN (SELECT id FROM u)", False),
        ('update t set a = case when b then 1 else 2 end where id = 1', False),
        ("update t set a = replace(b, 'x', 'y'), `where` = @x where id = 1 limit 1", False),
        ('update t set a = a - -1 -- note\n where id = 1', False),
        # no WHERE clause of the UPDATE itself
        ('update t set a = (select 1 from u where id = 1)', True),
        ("update t set a = 'where'", True),
        ('update t set a = `where`', True),
        ('update t set a = t.where', True),
        ('update t set a = t. where', True),
        ('update t set a = @where', True),
        ('update t set a = :where', True),
        ('update t set a = 1 -- where id = 1', True),
        ('update t set a = 1 # where id = 1', True),
        ('update t set a = 1 /* where id = 1 */', True),
        ('update t set a = 1 /*!99999 where id = 1 */', True),
        ('update t set a = 1 --where id = 1', True),
        # several tables
        ('update t join u on t.id = u.id set a = 1 where t.id = 1', True),
        ('update t straight_join u set a = 1 where t.id = 1', True),
        # malformed queries
        ('update t', True),
        ('update t set', True),
        ('update t set where id = 1', True),
        ('update t set a = 1 where', True),
        ('update t set a = 1) where id = 1', True),
        ('update t set a = (1 where id = 1', True),
        ("update t set a = '1 where id = 1", True),
        ('update t set a = 1 update u set a = 1 where id = 1', True),
    ],
)
def test_is_destructive_update(sql: str, expected: bool) -> None:
    assert is_destructive(['delete', 'update'], sql) is expected


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('WITH x AS (SELECT 1) SELECT * FROM t FOR UPDATE', False),
        ('WITH x AS (SELECT 1) SELECT x.`delete`, replace(a, 1, 2) FROM x', False),
        ("WITH x AS (SELECT 1) SELECT 'a' -- delete\n", False),
        ('WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x ON DUPLICATE KEY UPDATE a = 1', False),
        ('WITH x AS (SELECT 1)', False),
        ('WITH x(a) AS (SELECT 1), y AS (SELECT 2) /* note */ DELETE FROM t WHERE id = 1', True),
        ('WITH x AS (SELECT 1) /*!80000 DELETE FROM t */', True),
        ('WITH x AS (SELECT 1) for update', True),
        ('WITH x AS (SELECT 1) SELECT 1 DELETE FROM t', True),
        ('WITH x AS (SELECT 1 DELETE FROM t', True),
        ("WITH x AS (SELECT 'a) DELETE FROM t", True),
    ],
)
def test_is_destructive_with_clause_verbs(sql: str, expected: bool) -> None:
    assert is_destructive(['delete', 'update'], sql) is expected


@pytest.mark.parametrize('sql', ['UPDATE t SET a = 1 WHERE id IN ({})', 'WITH x AS (SELECT 1) SELECT * FROM x WHERE id IN ({})'])
def test_is_destructive_does_not_parse_all_with_sqlparse(monkeypatch, sql: str) -> None:
    lexed = []
    tokenize = sqlparse.lexer.tokenize

    def count_tokens(sql, encoding=None):
        for token in tokenize(sql, encoding):
            lexed.append(token)
            yield token

    monkeypatch.setattr(sqlparse.lexer, 'tokenize', count_tokens)

    assert is_destructive(['delete', 'update'], sql.format(', '.join(['1'] * 1000))) is False
    assert len(lexed) < 100


def test_is_destructive_checks_queries_after_safe_update():
    sql = "UPDATE test SET x = 1 WHERE id = 1;\ndrop database foo;"
    assert is_destructive(["update", "drop"], sql) is True


def test_is_destructive_checks_updates_after_safe_update():
    sql = "UPDATE test SET x = 1 WHERE id = 1;\nUPDATE test SET x = 2;"
    assert is_destructive(["update"], sql) is True


def test_is_destructive_update_multiple_tables_with_where_clause():
    sql = "use test;\nshow databases;\nUPDATE test, foo SET x = 1 WHERE id = 1;"
    assert is_destructive(["update"], sql) is True


def test_is_destructive_update_without_where_clause():
    sql = "use test;\nshow databases;\nUPDATE test SET x = 1;"
    assert is_destructive(["update"], sql) is True


def test_is_destructive_skips_empty_split_queries(monkeypatch):
    monkeypatch.setattr(sql_utils.sqlparse, 'split', lambda _queries: ['', ''])

    assert is_destructive(['drop'], 'ignored') is False


def test_is_destructive_returns_false_when_no_query_matches_keywords() -> None:
    assert is_destructive(['drop'], 'select 1; show databases;') is False


@pytest.mark.parametrize('comment', ['', '/* note */ ', '-- note\n'])
def test_is_destructive_reads_only_the_start_of_a_long_query(monkeypatch, comment: str) -> None:
    lexed = []
    tokenize = sql_utils.sqlparse.lexer.tokenize

    def counting_tokenize(*args):
        for token in tokenize(*args):
            lexed.append(token)
            yield token

    monkeypatch.setattr(sql_utils.sqlparse.lexer, 'tokenize', counting_tokenize)
    sql = f'{comment}INSERT INTO t VALUES ' + ', '.join(f"({i}, 'name')" for i in range(500)) + ';'

    assert is_destructive(['drop', 'update'], sql) is False
    assert len(lexed) < 20


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('delete/**/from t', True),
        ('delete-- note\nfrom t', True),
        ('/* a */ -- b\n delete from t', True),
        ('/*! it\'s */ delete from t', False),
        ('/*+ hint */ delete from t', False),
        ('delete.t', False),
        ('deleted from t', False),
        ('select 1; delete from t', True),
        ('With x as (select 1) Delete from t', True),
        (' \n', False),
    ],
)
def test_is_destructive_finds_first_word(sql: str, expected: bool) -> None:
    assert is_destructive(['delete'], sql) is expected


@pytest.mark.parametrize(
    ('delimiter', 'sql', 'expected'),
    [
        ('$$', 'select 1$$ Delete from t$$', True),
        ('$$', 'select 1; delete from t$$', True),
        ('$$', 'select 1$$ select 2; delete from t', True),
        ('$$', 'select 1$$ with x as (select 1) delete from t$$', True),
        ('$$', 'update t set a = 1$$ update t set a = 1 where id = 1$$', True),
        ('$$', 'update t set a = 1 where id = 1$$', False),
        ('$$', "select '$$ delete from t'$$", False),
        ('$$', 'select 1$$ select 2$$', False),
        (';;', 'select 1;; delete from t;;', True),
        ('//', 'begin// delete from t//', True),
        ('//', '/* a *//*! delete from t */', True),
        ('//', 'select 1// /*! delete from t *//* a */', True),
        ('$$', 'delete$$', True),
        (';', 'delete;', True),
        (';', 'select 1$$ delete from t', False),
    ],
)
def test_is_destructive_splits_at_current_delimiter(monkeypatch, delimiter: str, sql: str, expected: bool) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', delimiter)

    assert is_destructive(['delete', 'update'], sql) is expected


@pytest.fixture
def favorite_queries(monkeypatch) -> None:
    queries = {
        'report': 'select 1',
        'cleanup': 'select 1; delete from t',
        'by_table': '$1 from t',
        'by_id': 'update t set a = 1{% if kv.id %} where id = {{ kv.id }}{% endif %}',
        'note': 'select 1 -- note',
        'column': 'select begin from t',
        'list': ['delete from t', 'select 1'],
        'outer': 'select 1; /f cleanup',
        'loop': '/f loop',
    }
    monkeypatch.setattr(FavoriteQueries, 'instance', FavoriteQueries({'favorite_queries': queries}), raising=False)


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        (r'\f cleanup', True),
        ('/favorite run cleanup;', True),
        ('select 1; /f cleanup', True),
        ('/f report; select 1', False),
        ('/f by_table delete', True),
        ('/f by_table "select 1"', False),
        ('/f by_table "select 1"; /f by_table delete', True),
        ('/f by_id', True),
        ('/f by_id --id=1', False),
        # One favorite doesn't hide the next one.
        ('/f note; /f cleanup', True),
        ('/f column; /f cleanup', True),
        # These give an error.
        ('/f outer', False),
        ('/f loop', False),
        ('/f missing', False),
        ('/f list', False),
        ('/f cleanup unexpected_argument', False),
        # These don't run the favorite.
        ('/f', False),
        ('/fd cleanup', False),
        ('/favorite eval cleanup', False),
        ('/fs new /f cleanup', False),
        ('/fs new select 1; /f cleanup', False),
        ('/fs new select 1; delete from t', False),
        ("select '; /f cleanup'", False),
    ],
)
def test_is_destructive_checks_favorite_queries(favorite_queries, sql: str, expected: bool) -> None:
    assert is_destructive(['delete', 'update'], sql) is expected


def test_is_destructive_splits_favorite_query_at_semicolon(favorite_queries, monkeypatch) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', '$$')

    assert is_destructive(['delete'], 'select 1$$ /f cleanup$$') is True


@pytest.mark.parametrize(
    ("sql", "dbname", "is_dropping"),
    [
        ("select bar from foo", "foo", False),
        ('drop database "foo";', "`foo`", True),
        ("drop schema foo", "foo", True),
        ("drop schema foo", "bar", False),
        ("drop database bar", "foo", False),
        ("drop database foo", None, False),
        ("drop database foo; create database foo", "foo", False),
        ("drop database foo; create database bar", "foo", True),
        ("select bar from foo; drop database bazz", "foo", False),
        ("select bar from foo; drop database bazz", "bazz", True),
        ("-- dropping database \n drop -- really dropping \n schema abc -- now it is dropped", "abc", True),
        ("/*!40000 DROP DATABASE IF EXISTS `foo`*/;", "foo", True),
        ("/*M!100000 DROP SCHEMA foo */;", "foo", True),
        ("/*!40000 DROP DATABASE IF EXISTS `foo`*/; CREATE DATABASE /*!32312 IF NOT EXISTS*/ `foo`;", "foo", False),
        ("/*!40000 DROP DATABASE IF EXISTS `bar`*/;", "foo", False),
        ("/*!40101 SET NAMES utf8mb4 */;", "foo", False),
        ("select '/*!drop database foo*/';", "foo", False),
        ("drop database admin", "admin", True),
        ("drop schema if exists user;", "user", True),
        ("drop database if /* note */ exists `data`;", "data", True),
        ("drop database admin", "user", False),
        ("drop database admin; create database admin character set utf8mb4", "admin", False),
    ],
)
def test_is_dropping_database(sql, dbname, is_dropping):
    assert is_dropping_database(sql, dbname) == is_dropping


def test_is_dropping_database_skips_statements_without_enough_keywords():
    assert is_dropping_database('drop foo', 'foo') is False


@pytest.mark.parametrize(
    ('delimiter', 'sql', 'is_dropping'),
    [
        (';', 'select 1; drop database foo; select 2', True),
        (';', 'select 1; /*!40000 Drop Database If Exists `foo`*/;', True),
        (';', 'drop database if exists "foo"; select \'unclosed', True),
        (';', "insert into t values ('; drop database foo')", False),
        (';', 'select 1 -- ; drop database foo', False),
        ('$$', 'drop database foo$$', True),
        ('$$', 'select 1$$ drop schema foo$$', True),
        ('$$', 'select 1; drop database foo$$', True),
        ('$$', 'drop database foo$$ create database foo$$', False),
        ('//', '/* a *//*! drop database foo */', True),
    ],
)
def test_is_dropping_database_splits_statements(monkeypatch, delimiter: str, sql: str, is_dropping: bool) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', delimiter)

    assert is_dropping_database(sql, 'foo') is is_dropping


@pytest.mark.parametrize(
    'sql',
    [
        "insert into t values (1, 'a'), (2, 'database')",
        'select * from information_schema.tables',
        'drop table foo',
    ],
)
def test_is_dropping_database_does_not_tokenize_other_queries(monkeypatch, sql: str) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        pytest.fail('tokenizing is slow for long queries')

    monkeypatch.setattr(sql_utils.sqlparse.lexer, 'tokenize', fail)
    monkeypatch.setattr(sql_utils.sqlglot, 'tokenize', fail)

    assert is_dropping_database(sql, 'foo') is False


@pytest.mark.parametrize(
    ('queries', 'expected'),
    [
        ('select 1;', False),
        ('alter table foo add column bar int;', True),
        ('create table foo (id int);', True),
        ('use foo;', True),
        ('/connect foo localhost root', True),
        ('/use foo', True),
        ('use`foo`;', True),
        ('connect foo localhost root', True),
        ('drop table foo;', True),
        ('rename table foo to bar;', True),
        ('/* note */ create table foo (id int);', True),
        ('-- note\nalter table foo add column bar int;', True),
        ('# note\ndrop table foo;', True),
        ('select 1; /* note */ rename table foo to bar;', True),
        ('/* note */ select 1;', False),
        ('-- create table foo (id int)', False),
        ('/*!40000 DROP TABLE foo*/;', True),
        ('/*!40101 SET NAMES utf8mb4 */;', False),
    ],
)
def test_need_completion_refresh(queries, expected):
    assert need_completion_refresh(queries) is expected


def test_need_completion_refresh_skips_formatting_after_leading_comments(monkeypatch):
    def unexpected_format(query):
        pytest.fail('A leading comment and a plain keyword need no full SQL formatting')

    monkeypatch.setattr(sql_utils, 'strip_comments', unexpected_format)
    assert need_completion_refresh('/* note */ -- more\nCREATE TABLE foo (id int);')


def test_need_completion_refresh_ignores_queries_that_fail_to_split(monkeypatch):
    class BrokenQuery:
        def split(self):
            raise RuntimeError('broken')

    monkeypatch.setattr(sql_utils.sqlparse, 'split', lambda _queries: [BrokenQuery(), 'select 1;'])

    assert need_completion_refresh('ignored') is False


@pytest.mark.parametrize(
    ('queries', 'expected'),
    [
        ('select 1;', False),
        ('use foo;', True),
        ('/use foo', True),
        ('/connect', False),
        ('/connect foo localhost root', True),
        ('connect', False),
        ('connect foo localhost root', True),
        ('use`foo`;', True),
        ('/* note */ use foo;', True),
        ('-- note\nuse foo;', True),
        ('# note\n\\u foo;', True),
        ('/* note */ \\r foo', True),
        ('/* note */ connect', False),
        ('/*!50000 USE foo */;', True),
        ('/* note */ select 1;', False),
    ],
)
def test_need_completion_reset(queries, expected):
    assert need_completion_reset(queries) is expected


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('/* c */ USE foo', 'use foo'),
        ('-- c\nUSE foo', 'use foo'),
        ('#c\nuse foo', 'use foo'),
        ('/* a */ -- b\nUSE /* c */ foo /* d */', 'use foo'),
        ('/* c */ USE\nfoo', 'use foo'),
        ('/* c */ USE foo; -- d', 'use foo'),
        ('/* c */ USE foo /* d */;', 'use foo'),
        ('/* c */ USE `a``b -- c`', 'use `a``b -- c`'),
        ('USE\tfoo', 'use foo'),
        ('use\nfoo', 'use foo'),
        ('USE`foo`', 'use `foo`'),
        ('USE/**/foo', 'use foo'),
        ('USE foo -- c', 'use foo'),
        ('USE foo --', 'use foo'),
        ('USE foo # c', 'use foo'),
        ('USE foo /* c */', 'use foo'),
        ('USE foo/* c */', 'use foo'),
        ('USE /* c */ foo', 'use foo'),
        ('USE -- c\nfoo', 'use foo'),
        ("USE foo -- it's; c", 'use foo'),
        ('USE foo; -- c', 'use foo'),
        ('USE foo;-- c', 'use foo'),
        ('USE `a -- b` -- c', 'use `a -- b`'),
        ('USE `foo`# c', 'use `foo`'),
    ],
)
def test_normalize_use(sql: str, expected: str) -> None:
    assert normalize_use(sql) == expected


@pytest.mark.parametrize(
    'sql',
    [
        'USE foo',
        'USE foo#bar',
        'USE foo--bar',
        'USE foo --bar',
        'USE foo-bar',
        'USE foo-bar -- c',
        'USE foo bar -- c',
        'USE "foo" -- c',
        'USE -- c',
        'USE foo /*!40101 bar */',
        'USE foo /* c',
        'use',
        'use+ foo',
        'user foo',
        '/* c */ USE',
        '/* c */ USE "foo"',
        '/* c */ USE foo bar',
        '/* c */',
        '--c\nUSE foo',
        "/* c */ SELECT 'USE foo'",
        '/* c */ INSERT INTO t VALUES (1) -- d',
        "/* c */ USE 'foo",
        '/*!40101 USE foo */',
        '/*M!100000 SET @a = 1 */ USE foo',
        '/*!40101 SET @a = 1 */ USE foo',
        '/* c */ USE foo /*!40101 bar */',
    ],
)
def test_normalize_use_keeps_other_statements(sql: str) -> None:
    assert normalize_use(sql) == sql


def test_need_completion_reset_ignores_queries_that_fail_to_split(monkeypatch):
    class BrokenQuery:
        def split(self):
            raise RuntimeError('broken')

    monkeypatch.setattr(sql_utils.sqlparse, 'split', lambda _queries: [BrokenQuery(), 'select 1;'])

    assert need_completion_reset('ignored') is False


def test_classify_sandbox_statement_treats_token_error_as_quit(monkeypatch):
    def raise_token_error(*_args, **_kwargs):
        raise sql_utils.sqlglot.errors.TokenError('bad token')

    monkeypatch.setattr(sql_utils.sqlglot, 'tokenize', raise_token_error)

    assert sql_utils.classify_sandbox_statement('`') == ('quit', None)


def test_classify_sandbox_statement_treats_empty_tokens_as_quit(monkeypatch):
    monkeypatch.setattr(sql_utils.sqlglot, 'tokenize', lambda *_args, **_kwargs: [])

    assert sql_utils.classify_sandbox_statement('ignored') == ('quit', None)


def test_find_password_after_eq_returns_none_for_non_string_token() -> None:
    token_type = sql_utils.sqlglot.tokens.TokenType
    tokens = [
        SimpleNamespace(token_type=token_type.EQ, text='='),
        SimpleNamespace(token_type=token_type.VAR, text='CURRENT_USER'),
    ]

    assert sql_utils._find_password_after_eq(tokens) is None


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('', ('quit', None)),
        ('  ', ('quit', None)),
        ('quit', ('quit', None)),
        ('exit', ('quit', None)),
        ('/quit', ('quit', None)),
        ('quit;', ('quit', None)),
        ('EXIT ;', ('quit', None)),
        ('\\q;', ('quit', None)),
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'new'", ('alter_user', 'new')),
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'new';", ('alter_user', 'new')),
        ('ALTER USER root IDENTIFIED WITH mysql_native_password', ('alter_user', None)),
        ("SET PASSWORD = 'newpass'", ('set_password', 'newpass')),
        ('SELECT 1', (None, None)),
    ],
)
def test_classify_sandbox_statement(text: str, expected: tuple[str | None, str | None]) -> None:
    assert sql_utils.classify_sandbox_statement(text) == expected


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('', True),
        ('  ', True),
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'new'", True),
        ('alter user root identified by "pw"', True),
        ("SET PASSWORD = 'newpass'", True),
        ("set password = 'newpass'", True),
        ('quit', True),
        ('exit', True),
        ('/quit', True),
        ('quit;', True),
        ('exit;', True),
        ('SELECT 1', False),
        ('SELECT 1;', False),
        ('DROP TABLE t', False),
        ('USE mydb', False),
        ('SHOW DATABASES', False),
    ],
)
def test_is_sandbox_allowed(text: str, expected: bool) -> None:
    assert sql_utils.is_sandbox_allowed(text) is expected


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'new'", True),
        ("SET PASSWORD = 'newpass'", True),
        ('SELECT 1', False),
        ('quit', False),
    ],
)
def test_is_password_change(text: str, expected: bool) -> None:
    assert sql_utils.is_password_change(text) is expected


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'newpass'", 'newpass'),
        ("SET PASSWORD = 'secret123'", 'secret123'),
        ("ALTER USER root IDENTIFIED BY 'p@ss w0rd!'", 'p@ss w0rd!'),
        ('ALTER USER root IDENTIFIED WITH mysql_native_password', None),
        ('SELECT 1', None),
    ],
)
def test_extract_new_password(text: str, expected: str | None) -> None:
    assert sql_utils.extract_new_password(text) == expected


@pytest.mark.parametrize(
    ('status_plain', 'expected'),
    [
        (None, False),
        ('', False),
        ('SELECT 1', False),
        ('INSERT 1', True),
        ('update 3', True),
        ('rename table', True),
    ],
)
def test_is_mutating(status_plain, expected):
    assert is_mutating(status_plain) is expected


@pytest.mark.parametrize(
    ('status_plain', 'expected'),
    [
        (None, False),
        ('', False),
        ('SELECT 1', True),
        ('select rows', True),
        ('UPDATE 1', False),
    ],
)
def test_is_select(status_plain, expected):
    assert is_select(status_plain) is expected


@pytest.mark.parametrize(
    ('query', 'expected'),
    [
        (
            'WITH limits AS (SELECT 1 AS minimum) SELECT * FROM records',
            [(None, 'records', None)],
        ),
        (
            'WITH records AS (SELECT 1 AS id) SELECT * FROM app.records',
            [('app', 'records', None)],
        ),
        (
            'WITH limits AS (SELECT 1 AS minimum) SELECT * FROM records r JOIN limits l ON r.id >= l.minimum',
            [(None, 'records', 'r')],
        ),
        (
            'WITH filtered AS (SELECT id FROM app.items) SELECT * FROM app.records JOIN filtered ON records.id = filtered.id',
            [('app', 'records', None), ('app', 'items', None)],
        ),
        (
            'WITH limits AS (SELECT 1 AS id) SELECT * FROM records WHERE id IN (SELECT id FROM limits)',
            [(None, 'records', None)],
        ),
        (
            'WITH RECURSIVE seq AS (SELECT 1 AS id UNION ALL SELECT id + 1 FROM seq WHERE id < 3) '
            'SELECT * FROM records JOIN seq ON records.id = seq.id',
            [(None, 'records', None)],
        ),
        (
            'WITH limits AS (SELECT 1 AS id) SELECT * FROM records WHERE id IN '
            '(WITH limits AS (SELECT id FROM app.allowed) SELECT id FROM limits)',
            [(None, 'records', None), ('app', 'allowed', None)],
        ),
        (
            'WITH limits AS (SELECT 1 AS id) SELECT * FROM records AS limits',
            [(None, 'records', 'limits')],
        ),
        (
            'WITH Limits AS (SELECT 1 AS id) SELECT * FROM records WHERE id IN (SELECT id FROM limits)',
            [(None, 'records', None)],
        ),
    ],
)
def test_extract_physical_tables_with_ctes(query: str, expected: list[tuple[str | None, str, str | None]]) -> None:
    assert extract_tables_from_complete_statements(query) == expected


def test_extract_physical_tables_preserves_non_cte_statement_order() -> None:
    query = 'SELECT * FROM first_table f; INSERT INTO app.second_table (id) VALUES (1); UPDATE third_table SET id = 2'

    assert extract_tables_from_complete_statements(query) == [
        (None, 'first_table', 'f'),
        ('app', 'second_table', None),
        (None, 'third_table', None),
    ]


def test_destructive_statement_after_a_name_begin() -> None:
    assert is_destructive(['drop'], 'select begin from t; drop table t;') is True
    assert is_destructive(['drop'], 'create procedure p() begin select 1; drop table t; end;') is False


@pytest.mark.parametrize(
    ('include', 'text', 'expected'),
    [
        ('alphanum_underscore', '0x' + 'ab' * 4000 + ' AND col_1', 'col_1'),
        ('alphanum_underscore', '0x' + 'ab' * 4000 + ' AND ', ''),
        ('alphanum_underscore', '0x' + 'ab' * 4000 + ';', ''),
        ('many_punctuations', '0x' + 'ab' * 4000 + ' AND t.col', 't.col'),
        ('many_punctuations', '0x' + 'ab' * 4000 + '(', ''),
        ('most_punctuations', '0x' + 'ab' * 4000 + ' AND t.col', 'col'),
        ('most_punctuations', '0x' + 'ab' * 4000 + '.', ''),
        ('all_punctuations', '0x' + 'ab' * 4000 + ' AND $foo', '$foo'),
    ],
)
def test_last_word_handles_long_unbroken_tokens(include: str, text: str, expected: str) -> None:
    assert last_word(text, include=include) == expected
