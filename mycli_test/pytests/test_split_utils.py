from pathlib import Path

import pytest

from mycli.packages.utils import split_utils
from mycli.packages.utils.split_utils import iter_statements, split_statements

# Statements separated by blank lines. Any two of them are split where they were joined.
STATEMENTS = (Path(__file__).parent / 'data' / 'statements.sql').read_text(encoding='utf-8').strip().split('\n\n')


@pytest.mark.parametrize('first', STATEMENTS)
def test_split_joined_statements(first: str) -> None:
    for second in STATEMENTS:
        assert split_statements(f'{first}\n{second}') == [first, second]


@pytest.mark.parametrize('size', [1, 7, 40, 300])
def test_iter_statements_in_chunks(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    monkeypatch.setattr(split_utils, 'CHUNK_SIZE', size)
    assert list(iter_statements('\n'.join(STATEMENTS))) == STATEMENTS


def test_iter_statements_reads_only_as_far_as_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    lengths: list[int] = []
    tokenize = split_utils.sqlglot.tokenize

    def recording_tokenize(sql: str, read: str) -> list:
        lengths.append(len(sql))
        return tokenize(sql, read=read)

    monkeypatch.setattr(split_utils.sqlglot, 'tokenize', recording_tokenize)
    assert next(iter_statements('select 1;\n' * 10_000)) == 'select 1;'
    assert lengths == [split_utils.CHUNK_SIZE]


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('', []),
        (' \n', []),
        (';', [';']),
        (';;', [';', ';']),
        ('\n select 1 ;\n', ['select 1 ;']),
        ('select 1; select 2', ['select 1;', 'select 2']),
        ('select 1; -- a\n-- b\nselect 2', ['select 1; -- a\n-- b', 'select 2']),
        ('select 1; # a; b\nselect 2', ['select 1; # a; b', 'select 2']),
        ('select 1;\n-- a', ['select 1;', '-- a']),
        # A quote or a comment that isn't closed doesn't hide what follows.
        ("select 'a; drop table t;", ["select 'a;", 'drop table t;']),
        ('select 1 /* a; drop table t;', ['select 1 /* a;', 'drop table t;']),
        ("select '`'; select `a; select 'b;';", ["select '`';", 'select `a;', "select 'b;';"]),
        ("select x'zz'; select b';'; select 3", ["select x'zz';", "select b';';", 'select 3']),
        ('select (1; drop table t;', ['select (1;', 'drop table t;']),
        # MySQL has no {# #} comments: # starts a comment, up to the end of the line.
        ('select {# a;\n1; select 2 #}', ['select {# a;\n1;', 'select 2 #}']),
        # A block without its END
        ('create procedure p() begin select 1; select 2;', ['create procedure p() begin select 1; select 2;']),
    ],
)
def test_split_statements(sql: str, expected: list[str]) -> None:
    assert split_statements(sql) == expected
    assert list(iter_statements(sql)) == expected


@pytest.mark.parametrize('variable', ['@end', '@case'])
def test_procedure_variable_is_not_a_block_keyword(variable: str) -> None:
    procedure = f'CREATE PROCEDURE p() BEGIN SET {variable} = 3; SELECT {variable}; END;'
    assert split_statements(f'{procedure} SELECT 1;') == [procedure, 'SELECT 1;']
