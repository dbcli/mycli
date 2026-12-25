import io

import pytest
import sqlparse

from mycli.packages.special_commands.delimiter_command import DelimiterCommand
from mycli.packages.utils import sqlparse_utils
from mycli.packages.utils.batch_utils import statements_from_filehandle
from mycli.packages.utils.sql_utils import is_destructive, need_completion_refresh, need_completion_reset
from mycli.packages.utils.sqlparse_utils import split_statements


@pytest.mark.parametrize(
    'sql',
    [
        '',
        ' \n',
        ';',
        ';;',
        'select 1',
        '\n select 1 ;\n',
        'select 1; select 2',
        'select 1;\n-- done;',
        '-- a;b\nselect 1;',
        '/* a;b */ select 1;',
        "insert into t values (1, 'a;b'), (2, 'it''s;'), (3, '\\';');",
        "insert into t values ('a;b'); select 'c;d';",
        'select "a;b", `c;d` from t;',
        "select 'a;b",
        'select 1 GO select 2',
        "select 'GO', `GO` from CARGO;",
        "select 0x1GO select ';'",
        "select 1--'\n;'",
        "select '--x;';",
        'create procedure p() begin select 1; select 2; end; select 3;',
    ],
)
def test_split_statements_matches_sqlparse(sql: str) -> None:
    assert split_statements(sql) == sqlparse.split(sql)


@pytest.mark.parametrize('value', ['plain', 'a;b', 'LET IT GO', '--x'])
def test_single_statement_is_not_split_by_sqlparse(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    def fail(sql: str) -> list[str]:
        raise AssertionError(f'sqlparse was used to split {sql!r}')

    monkeypatch.setattr(sqlparse_utils.sqlparse, 'split', fail)
    query = f"INSERT INTO `t` VALUES (1, '{value}'), (2, '{value}')"

    assert list(DelimiterCommand().queries_iter(f'{query};')) == [query]
    assert list(statements_from_filehandle(io.StringIO(f'{query};\n'))) == [(f'{query};', 0)]
    assert need_completion_refresh(f'{query};') is False
    assert need_completion_reset(f'{query};') is False
    assert is_destructive(['drop'], f'{query};') is False
