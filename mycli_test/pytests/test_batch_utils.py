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


def test_statements_from_filehandle_handles_delimiter_blocks() -> None:
    statements = collect_statements('DELIMITER //\nCREATE PROCEDURE p1()\nBEGIN\n  SELECT 1;\nEND //\nDELIMITER ;\nCALL p1();\n')

    assert statements == [
        ('CREATE PROCEDURE p1()\nBEGIN\n  SELECT 1;\nEND', 0),
        ('CALL p1();', 1),
    ]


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


@pytest.mark.parametrize('command', ['DELIMITER //', 'use mysql'])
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
