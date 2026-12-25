from __future__ import annotations

from typing import Any

import pytest

from mycli.packages.special_commands.delimiter_command import DelimiterCommand
from mycli.packages.utils import split_utils


def test_delimiter_command_defaults_to_semicolon() -> None:
    command = DelimiterCommand()

    assert command.current == ';'


def test_set_uses_first_argument_token_and_updates_current_delimiter() -> None:
    command = DelimiterCommand()

    result = command.set('$$ select 1 $$')

    assert result[0].status == 'Changed delimiter to $$'
    assert command.current == '$$'


def test_set_rejects_missing_argument() -> None:
    command = DelimiterCommand()

    result = command.set('')

    assert result[0].status == 'Missing required argument, delimiter'
    assert command.current == ';'


def test_set_rejects_delimiter_keyword_case_insensitively() -> None:
    command = DelimiterCommand()

    result = command.set('Delimiter')

    assert result[0].status == 'Invalid delimiter "delimiter"'
    assert command.current == ';'


def test_queries_iter_preserves_statement_text_for_multi_character_delimiter() -> None:
    command = DelimiterCommand()
    command.set('end')

    assert list(command.queries_iter('delete 1end')) == ['delete 1']


def test_queries_iter_with_custom_delimiter_preserves_semicolons_inside_statement() -> None:
    command = DelimiterCommand()
    command.set('$$')

    assert list(command.queries_iter('select 1; select 2$$ select 3$$')) == [
        'select 1; select 2',
        'select 3',
    ]


def test_split_handles_placeholder_collision_in_original_sql() -> None:
    command = DelimiterCommand()
    command.set('$$')

    assert list(command._split('select \ufffc1; select 2$$ select 3$$')) == [
        'select \ufffc1; select 2$$',
        'select 3$$',
    ]


@pytest.mark.parametrize(
    'literal',
    [
        '\ufffb',
        '\ufffb\ufffb',
        '\ufffb\ufffb\ufffb',
        '\ufffb\ufffb\ufffc\ufffc text',
        pytest.param(
            '\ufffb\ufffb\ufffc\ufffc',
            marks=pytest.mark.xfail(strict=True, reason='Adjacent original and generated placeholders are restored at the wrong offset.'),
        ),
    ],
)
def test_split_preserves_colliding_delimiter_placeholders(literal: str) -> None:
    command = DelimiterCommand()
    command.set('$$')
    sql = f"select '{literal};'$$ select 2$$"

    assert list(command._split(sql)) == [f"select '{literal};'$$", 'select 2$$']


def test_queries_iter_resplits_remaining_input_after_delimiter_change() -> None:
    command = DelimiterCommand()
    queries = command.queries_iter('select 1; delimiter $$ select 2$$ select 3$$')

    assert next(queries) == 'select 1'
    assert next(queries) == 'delimiter $$'

    command.set('$$')

    assert list(queries) == ['select 2', 'select 3']


def test_queries_iter_drops_old_delimiter_that_ends_the_delimiter_command() -> None:
    command = DelimiterCommand()
    command.set(';;')
    queries = command.queries_iter('delimiter $$;; select 2$$')

    assert next(queries) == 'delimiter $$'

    command.set('$$')

    assert list(queries) == ['select 2']


def test_queries_iter_with_delimiter_containing_semicolon_splits_on_it() -> None:
    command = DelimiterCommand()
    command.set(';;')

    assert list(command.queries_iter('select 1;; select 2;;')) == ['select 1', 'select 2']
    assert list(command.queries_iter('begin set @a = 1; end;;\nselect 2;;')) == [
        'begin set @a = 1; end',
        'select 2',
    ]


def test_queries_iter_yields_leading_delimiter_command_containing_current_delimiter_whole() -> None:
    command = DelimiterCommand()
    queries = command.queries_iter('delimiter ;;\nselect 1; select 2;;\nselect 3;;')

    assert next(queries) == 'delimiter ;;'

    command.set(';;')

    assert list(queries) == ['select 1; select 2', 'select 3']


def test_queries_iter_yields_lone_delimiter_command_containing_current_delimiter() -> None:
    command = DelimiterCommand()

    assert list(command.queries_iter('/DELIMITER ;;')) == ['/DELIMITER ;;']


def test_set_strips_quotes_from_delimiter() -> None:
    command = DelimiterCommand()

    for quoted in ('";;"', "';;'", '"; ;" select 1'):
        result = command.set(quoted)
        assert result[0].status == f'Changed delimiter to {quoted.split(quoted[0])[1]}'
        assert command.current == quoted.split(quoted[0])[1]

    assert command.set('""')[0].status == 'Missing required argument, delimiter'


def test_set_keeps_backticks_in_delimiter() -> None:
    command = DelimiterCommand()

    assert command.set('`;;`')[0].status == 'Changed delimiter to `;;`'
    assert command.current == '`;;`'


def test_queries_iter_with_quoted_delimiter_containing_semicolon() -> None:
    command = DelimiterCommand()
    queries = command.queries_iter('delimiter "; ;"\nselect 1; select 2; ;\nselect 3; ;')

    assert next(queries) == 'delimiter "; ;"'

    command.set('"; ;"')

    assert list(queries) == ['select 1; select 2', 'select 3']


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('#DROP TABLE t;\nCREATE TABLE t (id int);', ['#DROP TABLE t;\nCREATE TABLE t (id int)']),
        ('select 1; #a;b\nselect 2', ['select 1; #a;b', 'select 2']),
        ('select 1;\n#drop table t; drop table u\nselect 2;', ['select 1', '#drop table t; drop table u\nselect 2']),
        ('select a#b;c\n, d;', ['select a#b;c\n, d']),
        ('select 1/#b;c\n2;', ['select 1/#b;c\n2']),
        ("select '#a;b'; select 2", ["select '#a;b'", 'select 2']),
        ('select `#a;b`; select 2', ['select `#a;b`', 'select 2']),
    ],
)
def test_queries_iter_reads_hash_comment_without_a_space(sql: str, expected: list[str]) -> None:
    assert list(DelimiterCommand().queries_iter(sql)) == expected


@pytest.mark.parametrize(
    'body',
    [
        'BEGIN REPEAT SET i = i + 1; UNTIL i > 3 END REPEAT; SELECT i; END',
        'BEGIN l: REPEAT SET i = i + 1; UNTIL i > 3 end\n  repeat l; SELECT i; END',
        'BEGIN REPEAT IF i = 2 THEN SELECT REPEAT("x", 3); END IF; UNTIL i > 3 END REPEAT; SELECT i; END',
        'BEGIN REPEAT REPEAT SELECT 1; UNTIL 1 END REPEAT; UNTIL 1 END REPEAT; WHILE 0 DO SELECT 1; END WHILE; END',
    ],
)
def test_queries_iter_keeps_routine_with_repeat_loop_whole(body: str) -> None:
    routine = f'CREATE PROCEDURE p()\n{body}'

    assert list(DelimiterCommand().queries_iter(routine)) == [routine]
    assert list(DelimiterCommand().queries_iter(f'{routine}; SELECT 1;')) == [routine, 'SELECT 1']


def test_queries_iter_handles_delimiter_change_reducing_remaining_query_count() -> None:
    command = DelimiterCommand()
    queries = command.queries_iter('select 1; delimiter $$; select 2; select 3;')

    assert next(queries) == 'select 1'
    assert next(queries) == 'delimiter $$'

    command.set('$$')

    assert list(queries) == ['select 2; select 3;']


def test_queries_iter_handles_delimiter_change_with_nothing_after_it() -> None:
    command = DelimiterCommand()
    queries = command.queries_iter('select 1; delimiter $$;\n')

    assert next(queries) == 'select 1'
    assert next(queries) == 'delimiter $$'

    command.set('$$')

    assert list(queries) == []


@pytest.mark.parametrize(
    ('script', 'expected', 'delimiter'),
    [
        (
            'DELIMITER //\nselect 1; select 2 //\nDELIMITER ;\nselect 3;\nselect 4;',
            ['select 1; select 2 ', 'select 3', 'select 4'],
            ';',
        ),
        # The form mysqldump uses, after another statement.
        (
            'select 1;\nDELIMITER ;;\nselect 2; select 3;;\nDELIMITER ;\nselect 4;',
            ['select 1', 'select 2; select 3', 'select 4'],
            ';',
        ),
        # The current delimiter ends the second DELIMITER command.
        (
            'DELIMITER //\nselect 1 //\nDELIMITER ;//\nselect 2;\nselect 3;',
            ['select 1 ', 'select 2', 'select 3'],
            ';',
        ),
        ('DELIMITER "//"\nselect 1 //\nselect 2 //', ['select 1 ', 'select 2 '], '//'),
        # A comment must still end at its line break.
        (
            'DELIMITER $$\nif @a then\n  select 1; -- one\n  select 2;\nend if$$\nDELIMITER ;\nselect 3; -- three\nselect 4;',
            ['if @a then\n  select 1; -- one\n  select 2;\nend if', 'select 3; -- three', 'select 4'],
            ';',
        ),
    ],
)
def test_queries_iter_runs_script_with_delimiter_commands(script: str, expected: list[str], delimiter: str) -> None:
    command = DelimiterCommand()
    queries = []
    for query in command.queries_iter(script):
        if query.startswith('DELIMITER '):
            command.set(query.removeprefix('DELIMITER '))
        else:
            queries.append(query)

    assert queries == expected
    assert command.current == delimiter


def test_queries_iter_does_not_resplit_whole_input_after_every_delimiter_command(monkeypatch: pytest.MonkeyPatch) -> None:
    characters_read = 0
    tokenize = split_utils.sqlglot.tokenize

    def counting_tokenize(sql: str, read: str) -> list[Any]:
        nonlocal characters_read
        characters_read += len(sql)
        return tokenize(sql, read=read)

    monkeypatch.setattr(split_utils.sqlglot, 'tokenize', counting_tokenize)
    script = 'DELIMITER ;;\nselect 1; select 2;;\nDELIMITER ;\nselect 3;\n' * 200
    command = DelimiterCommand()
    queries = []
    for query in command.queries_iter(script):
        if query.startswith('DELIMITER '):
            command.set(query.removeprefix('DELIMITER '))
        else:
            queries.append(query)

    assert queries == ['select 1; select 2', 'select 3'] * 200
    # The input is split again after each of the 400 commands, but only one chunk of it.
    assert 0 < characters_read <= 400 * split_utils.CHUNK_SIZE


def test_custom_delimiter_ends_a_block() -> None:
    delimiter = DelimiterCommand()
    delimiter.set('//')
    sql = 'create procedure p() begin select 1; end// create procedure q() begin select 2; // select 3//'
    assert list(delimiter.queries_iter(sql)) == [
        'create procedure p() begin select 1; end',
        'create procedure q() begin select 2; ',
        'select 3',
    ]
