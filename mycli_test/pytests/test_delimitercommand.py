from __future__ import annotations

import pytest

from mycli.packages.special_commands.delimiter_command import DelimiterCommand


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

    assert command._split('select \ufffc1; select 2$$ select 3$$') == [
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

    assert command._split(sql) == [f"select '{literal};'$$", 'select 2$$']


def test_queries_iter_resplits_remaining_input_after_delimiter_change() -> None:
    command = DelimiterCommand()
    queries = command.queries_iter('select 1; delimiter $$ select 2$$ select 3$$')

    assert next(queries) == 'select 1'
    assert next(queries) == 'delimiter $$ select 2$$ select 3$$'

    command.set('$$')

    assert list(queries) == ['select 2', 'select 3']


def test_queries_iter_reappends_old_trailing_delimiter_before_resplitting(monkeypatch: pytest.MonkeyPatch) -> None:
    command = DelimiterCommand()
    command._delimiter = ';;'
    split_calls: list[str] = []

    def fake_split(sql: str) -> list[str]:
        split_calls.append(sql)
        if len(split_calls) == 1:
            return ['delimiter $$;;', 'select 2$$']
        return ['ignored', 'select 2']

    monkeypatch.setattr(command, '_split', fake_split)

    queries = command.queries_iter('ignored')

    assert next(queries) == 'delimiter $$'

    command.set('$$')

    assert list(queries) == ['select 2']
    assert split_calls == ['ignored', 'delimiter $$ select 2$$;;']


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

    assert list(queries) == ['select 2; select 3;;']


def test_queries_iter_handles_delimiter_change_collapsing_remaining_queries_to_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = DelimiterCommand()
    split_calls: list[str] = []

    def fake_split(sql: str) -> list[str]:
        split_calls.append(sql)
        if len(split_calls) == 1:
            return ['delimiter $$;', 'select 1;', 'select 2;']
        return ['delimiter $$']

    monkeypatch.setattr(command, '_split', fake_split)

    queries = command.queries_iter('ignored')

    assert next(queries) == 'delimiter $$'

    command.set('$$')

    assert list(queries) == []
