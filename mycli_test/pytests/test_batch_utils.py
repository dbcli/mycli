# type: ignore

from io import StringIO

import pytest

from mycli.packages.utils import batch_utils
from mycli.packages.utils.batch_utils import statements_from_filehandle


def collect_statements(sql: str) -> list[tuple[str, int]]:
    return list(statements_from_filehandle(StringIO(sql)))


def test_statements_from_filehandle_splits_on_statements() -> None:
    statements = collect_statements('select 1;\nselect\n 2;\nselect 3; select 4;\n')

    assert statements == [
        ('select 1;', 0),
        ('select\n 2;', 1),
        ('select 3;', 2),
        ('select 4;', 3),
    ]


def test_statements_from_filehandle_yields_trailing_statement_without_newline_01() -> None:
    statements = collect_statements('select 1;\nselect 2;')

    assert statements == [
        ('select 1;', 0),
        ('select 2;', 1),
    ]


def test_statements_from_filehandle_yields_trailing_statement_without_newline_02() -> None:
    statements = collect_statements('select 1;\nselect 2')

    assert statements == [
        ('select 1;', 0),
        ('select 2', 1),
    ]


def test_statements_from_filehandle_yields_trailing_statement_without_newline_03() -> None:
    statements = collect_statements('select 1\nwhere 1 == 1;')

    assert statements == [('select 1\nwhere 1 == 1;', 0)]


def test_statements_from_filehandle_rejects_overlong_statement(monkeypatch) -> None:
    monkeypatch.setattr(batch_utils, 'MAX_MULTILINE_BATCH_STATEMENT', 2)

    with pytest.raises(ValueError, match='Saw single input statement greater than 2 lines'):
        list(statements_from_filehandle(StringIO('select 1,\n2\nwhere 1 = 1;')))


@pytest.mark.parametrize('limit', [0, 3])
def test_statements_from_filehandle_accepts_statement_within_limit(monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    monkeypatch.setattr(batch_utils, 'MAX_MULTILINE_BATCH_STATEMENT', limit)

    assert collect_statements('select 1,\n2\nwhere 1 = 1;\nselect 2;') == [('select 1,\n2\nwhere 1 = 1;', 0), ('select 2;', 1)]


def test_statements_from_filehandle_yields_incorrect_sql() -> None:
    statements = collect_statements('select;\nselect 2')

    assert statements == [
        ('select;', 0),
        ('select 2', 1),
    ]


def test_statements_from_filehandle_yields_invalid_sql_01() -> None:
    statements = collect_statements('sellect;\nsellect 2')

    assert statements == [
        ('sellect;', 0),
        ('sellect 2', 1),
    ]


def test_statements_from_filehandle_yields_invalid_sql_02() -> None:
    statements = collect_statements('select `column;')

    assert statements == [
        ('select `column;', 0),
    ]


def test_statements_from_filehandle_continues_when_tokenizer_returns_no_tokens(monkeypatch) -> None:
    tokenize_calls: list[str] = []
    original_tokenize = batch_utils.sqlglot.tokenize

    def fake_tokenize(sql: str, read: str):
        tokenize_calls.append(sql)
        if len(tokenize_calls) == 1:
            return []
        return original_tokenize(sql, read=read)

    monkeypatch.setattr(batch_utils.sqlglot, 'tokenize', fake_tokenize)

    statements = list(statements_from_filehandle(StringIO('select 1;\nselect 2;')))

    assert tokenize_calls[0] == 'select 1;\n'
    assert statements == [
        ('select 1;', 0),
        ('select 2;', 1),
    ]


def test_custom_delimiter_checks_only_candidate_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    checked = []
    original = batch_utils._ends_with_custom_delimiter

    def check(statement: str, delimiter: str) -> bool:
        checked.append(statement)
        return original(statement, delimiter)

    monkeypatch.setattr(batch_utils, '_ends_with_custom_delimiter', check)
    routine = 'CREATE PROCEDURE p()\nBEGIN\n' + '  SELECT 1;\n' * 100 + 'END'
    assert collect_statements(f'DELIMITER //\n{routine}//  \r\n') == [(routine, 0)]
    assert checked == [routine + '//']


def test_statements_from_filehandle_handles_delimiter_blocks() -> None:
    statements = collect_statements('DELIMITER //\nCREATE PROCEDURE p1()\nBEGIN\n  SELECT 1;\nEND //\nDELIMITER ;\nCALL p1();\n')

    assert statements == [
        ('CREATE PROCEDURE p1()\nBEGIN\n  SELECT 1;\nEND', 0),
        ('CALL p1();', 1),
    ]


@pytest.mark.parametrize(
    ('argument', 'delimiter'),
    [
        ("'//'", '//'),
        ('";;"', ';;'),
        ('"; ;"', '; ;'),
        ('`//`', '`//`'),
    ],
)
def test_custom_delimiter_argument_in_batch_input(argument: str, delimiter: str) -> None:
    routine = f'CREATE PROCEDURE p()\nBEGIN\n  SELECT 1; -- {delimiter}\nEND'
    sql = f'DELIMITER {argument}\n{routine}{delimiter}\nDELIMITER ;\nCALL p();\n'

    assert collect_statements(sql) == [(routine, 0), ('CALL p();', 1)]


@pytest.mark.parametrize(
    ('delimiter', 'query'),
    [
        ('//', "SELECT 'https://\nexample.test'"),
        (';;', 'SELECT "ab;;\ncd"'),
        ('$$', 'SELECT 1 AS `a$$\nb`'),
        ('//', 'SELECT 1 /* //\n*/ + 2'),
        ('//', 'SELECT 1 -- //\n+ 2'),
        ('//', 'SELECT 1 # //\n+ 2'),
        ('//', 'CREATE PROCEDURE p()\nBEGIN\nSELECT 1; -- //\nEND'),
    ],
)
def test_custom_delimiter_inside_quotes_or_comments(delimiter: str, query: str) -> None:
    sql = f'DELIMITER {delimiter}\n{query}{delimiter}\nDELIMITER ;\nSELECT 2;\n'
    assert collect_statements(sql) == [(query, 0), ('SELECT 2;', 1)]


def test_statements_from_filehandle_keeps_hash_comment_without_a_space_whole() -> None:
    statements = collect_statements('select 1;\n#DROP TABLE t; DROP TABLE u;\nselect 2;\n')

    assert statements == [
        ('select 1;', 0),
        ('#DROP TABLE t; DROP TABLE u;\nselect 2;', 1),
    ]


@pytest.mark.parametrize('quote', ["'", '"'])
def test_statements_from_filehandle_ends_string_after_escaped_backslash(quote: str) -> None:
    first = rf'insert into t values ({quote}C:\\{quote});'
    second = f'insert into t values ({quote}D:{quote});'

    assert collect_statements(f'{first} {second}\n') == [(first, 0), (second, 1)]


def test_statements_from_filehandle_ends_statement_at_backslash_g() -> None:
    statements = collect_statements('select 1\\G\nselect 2;\n')

    assert statements == [
        ('select 1\\G', 0),
        ('select 2;', 1),
    ]


def test_custom_delimiter_after_source_filename() -> None:
    sql = 'DELIMITER //\n/source dump#1.sql//\nSELECT 2//\n'
    assert collect_statements(sql) == [('/source dump#1.sql', 0), ('SELECT 2', 1)]


def test_statements_from_filehandle_ends_use_at_newline() -> None:
    statements = collect_statements('select 1;\nuse mysql\nselect database();\n')

    assert statements == [
        ('select 1;', 0),
        ('use mysql', 1),
        ('select database();', 2),
    ]


def test_statements_from_filehandle_ends_slash_use_at_newline() -> None:
    statements = collect_statements('select 1;\n/use mysql\nselect database();\n')

    assert statements == [
        ('select 1;', 0),
        ('/use mysql', 1),
        ('select database();', 2),
    ]


@pytest.mark.parametrize('command', ['use shop;', '/use shop;', r'\u shop;', '/source setup.sql;'])
@pytest.mark.parametrize(
    'query',
    [
        'delete from orders\nwhere id = 5;',
        "update orders set note = 'a\nb'\nwhere id = 5;",
    ],
)
def test_statements_from_filehandle_keeps_statement_that_starts_on_command_line(command: str, query: str) -> None:
    assert collect_statements(f'{command} {query}\nselect 2;\n') == [
        (command, 0),
        (query, 1),
        ('select 2;', 2),
    ]


@pytest.mark.parametrize('command', ['source setup.sql', '/source setup.sql', r'\. setup.sql', 'use other'])
def test_statements_from_filehandle_ends_second_command_on_line_at_newline(command: str) -> None:
    assert collect_statements(f'use shop; {command}\nselect 2;\n') == [
        (f'use shop; {command}', 0),
        ('select 2;', 1),
    ]


def test_statements_from_filehandle_ends_source_filename_with_comment_marker_at_semicolon() -> None:
    assert collect_statements('/source dump#1.sql;\nselect 2;\n') == [
        ('/source dump#1.sql', 0),
        ('select 2;', 1),
    ]


@pytest.mark.parametrize('command', ['use `a;b`', 'use shop -- first; second', "/source it's.sql"])
def test_statements_from_filehandle_ends_command_with_hidden_semicolon_at_newline(command: str) -> None:
    assert collect_statements(f'{command}\nselect 2;\n') == [
        (command, 0),
        ('select 2;', 1),
    ]


@pytest.mark.parametrize('command', ['DELIMITER //', 'DELIMITER "; ;"', 'use mysql'])
def test_statements_from_filehandle_preserves_commands_inside_multiline_string(command: str) -> None:
    query = f"select 'first\n{command}\nlast';"

    assert collect_statements(query + '\nselect 2;\n') == [
        (query, 0),
        ('select 2;', 1),
    ]


@pytest.mark.parametrize('expression', ["';'", '";"', '`;`'])
def test_statements_from_filehandle_preserves_quoted_semicolon_at_line_end(expression: str) -> None:
    query = f'select {expression}\nas semicolon_value;'

    assert collect_statements(query + '\nselect 2;\n') == [
        (query, 0),
        ('select 2;', 1),
    ]


def test_statements_from_filehandle_preserves_semicolon_in_multiline_function_argument() -> None:
    query = "select concat(';'\n, 'suffix') as joined;"

    assert collect_statements(query + '\nselect 2;\n') == [
        (query, 0),
        ('select 2;', 1),
    ]


def test_statements_from_filehandle_preserves_semicolon_literal_before_another_predicate() -> None:
    query = "select value from records\nwhere value = ';'\nand active = 1;"

    assert collect_statements(query + '\nselect 2;\n') == [
        (query, 0),
        ('select 2;', 1),
    ]


@pytest.mark.parametrize('comment', ['-- wait', '#wait', '/* wait */'])
def test_statements_from_filehandle_preserves_semicolon_literal_before_comment(comment: str) -> None:
    query = f"select ';' {comment}\nas semicolon_value;"

    assert collect_statements(query + '\nselect 2;\n') == [
        (query, 0),
        ('select 2;', 1),
    ]


@pytest.mark.parametrize('comment', ['-- Dump completed on 2026-01-01 00:00:00', '# done', '/* done */'])
def test_statements_from_filehandle_skips_trailing_comment(comment: str) -> None:
    assert collect_statements(f'select 1;\n\n{comment}\n') == [('select 1;', 0)]
    assert collect_statements(f'select 1;\n{comment}') == [('select 1;', 0)]


def test_statements_from_filehandle_skips_trailing_comment_after_custom_delimiter() -> None:
    assert collect_statements('delimiter $$\nselect 1$$\n-- done\n') == [('select 1', 0)]


def test_statements_from_filehandle_keeps_comment_before_statement_and_unterminated_statement() -> None:
    assert collect_statements('-- note\nselect 1\n') == [('-- note\nselect 1', 0)]
    assert collect_statements('select 1;\nselect 2 -- end\n') == [('select 1;', 0), ('select 2 -- end', 1)]


@pytest.mark.parametrize('comment', ['/*!50003 select 2 */', '/*M!100616 select 2 */'])
def test_statements_from_filehandle_keeps_unterminated_executable_comment(comment: str) -> None:
    assert collect_statements(f'select 1;\n{comment}\n') == [('select 1;', 0), (comment, 1)]
    assert collect_statements(f'{comment}\n') == [(comment, 0)]


@pytest.mark.parametrize('value', ['plain', 'semi;colon', 'ends with;', r'back\\slash', r'it\'s', 'a -- b', 'a # b'])
def test_statements_from_filehandle_does_not_tokenize_again_for_every_row(monkeypatch, value: str) -> None:
    tokenize_calls: list[str] = []
    original_tokenize = batch_utils.sqlglot.tokenize

    def counting_tokenize(sql: str, read: str) -> list:
        tokenize_calls.append(sql)
        return original_tokenize(sql, read=read)

    monkeypatch.setattr(batch_utils.sqlglot, 'tokenize', counting_tokenize)
    rows = ',\n'.join(f"({i},'{value}')" for i in range(200))
    query = f'INSERT INTO `t` VALUES\n{rows};'

    assert collect_statements(f'{query}\nselect 2;\n') == [(query, 0), ('select 2;', 1)]
    assert len(tokenize_calls) == 2


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('select 1; /* a\nb */\nselect 2;\n', ['select 1;', 'select 2;']),
        ('select 1; /* a;\nb\n*/ select 2\n, 3;\n', ['select 1;', '/* a;\nb\n*/ select 2\n, 3;']),
        ('select 1 /* a;\nb; */\n+ 1;\nselect 2;\n', ['select 1 /* a;\nb; */\n+ 1;', 'select 2;']),
        ('select 1; -- a; b\nselect 2;\n', ['select 1; -- a; b', 'select 2;']),
        ('select 1; # a\nselect 2;\n', ['select 1; # a', 'select 2;']),
        ('select 1;# a\nselect 2;\n', ['select 1;# a', 'select 2;']),
        ('select 1; \t\nselect 2;\n', ['select 1;', 'select 2;']),
        ('select 1\n;\nselect 2;\n', ['select 1\n;', 'select 2;']),
        ('select 1; {# a #}\nselect 2;\n', ['select 1;', '{# a #}', 'select 2;']),
        ('select 1; {# a\nb #}\nselect 2;\n', ['select 1;', '{# a\nb #}', 'select 2;']),
        ('select 1 -- a;\n+ 1;\nselect 2;\n', ['select 1 -- a;\n+ 1;', 'select 2;']),
        ("select 'a;\nb;\n';\nselect 2;\n", ["select 'a;\nb;\n';", 'select 2;']),
        ('select `a;\nb`;\nselect 2;\n', ['select `a;\nb`;', 'select 2;']),
        ('select 1\n\n+ 1;\n\nselect 2;\n', ['select 1\n\n+ 1;', 'select 2;']),
    ],
)
def test_statements_from_filehandle_finds_semicolon_across_lines(sql: str, expected: list[str]) -> None:
    assert collect_statements(sql) == [(statement, counter) for counter, statement in enumerate(expected)]


@pytest.mark.parametrize(
    'query',
    [
        'select 1\n+ 1\\G',
        'select 1\n+ 1\\g',
        'select 1\\G -- a',
        'select 1\\G# a',
        'select 1\\G /* a\nb */',
        'select 1 \\\nG',
        'select 1 \\\n-- a\ng',
        "select '\\\\'\n'G'",
    ],
)
def test_statements_from_filehandle_finds_backslash_g_across_lines(query: str) -> None:
    assert collect_statements(f'{query}\nselect 2;\n') == [(query, 0), ('select 2;', 1)]


def test_statements_from_filehandle_keeps_backslash_g_inside_string() -> None:
    query = "select 'a\\G\nb\\g'\n, 2;"

    assert collect_statements(f'{query}\nselect 2;\n') == [(query, 0), ('select 2;', 1)]


@pytest.mark.parametrize(
    'query',
    [
        ''.join(f'-- INSERT INTO t VALUES ({i});\n' for i in range(100)) + 'SELECT 1;',
        '/*\n' + ''.join(f'INSERT INTO t VALUES ({i});\n' for i in range(100)) + '*/\nSELECT 1;',
        "SELECT '\n" + ''.join(f'color: #{i:06x};\n' for i in range(100)) + "';",
        'INSERT INTO t VALUES\n' + '\n'.join(f"({i}, 'v') /* row {i} */," for i in range(100)) + "\n(100, 'v');",
    ],
)
def test_statements_from_filehandle_avoids_quadratic_retokenizing(monkeypatch, query: str) -> None:
    total_chars = 0
    original_tokenize = batch_utils.sqlglot.tokenize

    def counting_tokenize(sql: str, read: str) -> list:
        nonlocal total_chars
        total_chars += len(sql)
        return original_tokenize(sql, read=read)

    monkeypatch.setattr(batch_utils.sqlglot, 'tokenize', counting_tokenize)

    assert collect_statements(f'{query}\nSELECT 2;\n') == [(query, 0), ('SELECT 2;', 1)]
    assert total_chars < len(query) * 5


def test_statements_from_filehandle_clears_closer_when_quote_closes_without_semicolon() -> None:
    query = "SELECT 'first;\nsecond'\n;"
    assert collect_statements(f'{query}\nSELECT 2;\n') == [(query, 0), ('SELECT 2;', 1)]
