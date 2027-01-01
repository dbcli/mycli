from typing import Generator

import pytest
import sqlglot

from mycli.packages.redirection import hybrid_redirection
from mycli.packages.special_commands import io_commands


def tokenize(command: str) -> list[sqlglot.Token]:
    return sqlglot.tokenize(command)


@pytest.fixture()
def reset_hybrid_redirection(monkeypatch) -> Generator[None, None, None]:
    monkeypatch.setattr(hybrid_redirection, 'WIN', False)
    original_delimiter = io_commands.delimiter_command.current
    io_commands.delimiter_command._delimiter = ';'
    yield
    io_commands.delimiter_command._delimiter = original_delimiter


def test_find_token_indices_tracks_true_dollars_and_operators() -> None:
    tokens = tokenize('select 1 $| cat $>> out.txt')

    assert hybrid_redirection.find_token_indices(tokens) == {
        'raw_dollar': [2, 5],
        'true_dollar': [2, 5],
        'angle_bracket': [6],
        'pipe': [3],
    }


def test_find_token_indices_ignores_non_redirect_dollars() -> None:
    tokens = tokenize('select 1 $ $> output.txt')

    assert hybrid_redirection.find_token_indices(tokens) == {
        'raw_dollar': [2, 3],
        'true_dollar': [3],
        'angle_bracket': [4],
        'pipe': [],
    }


# todo there are still corner cases combining custom delimiters and redirection
def test_find_sql_part_handles_valid_parse_custom_delimiter_and_invalid_sql(reset_hybrid_redirection) -> None:
    io_commands.set_delimiter('$$')
    valid_tokens = tokenize('select 1 $$ $> out.txt')
    assert hybrid_redirection.find_sql_part('select 1 $$ $> out.txt', valid_tokens, [3]) == 'select 1'

    invalid_tokens = tokenize('select from $> out.txt')
    assert hybrid_redirection.find_sql_part('select from $> out.txt', invalid_tokens, [2]) == ''

    multiple_tokens = tokenize('select 1; select 2 $> out.txt')
    assert hybrid_redirection.find_sql_part('select 1; select 2 $> out.txt', multiple_tokens, [5]) == ''


@pytest.mark.parametrize(
    ('command', 'expected'),
    [
        ('/source query.sql $> out.txt', '/source query.sql'),
        ('source "query file.sql" $| cat', 'source "query file.sql"'),
        ('/source query file.sql $> out.txt', ''),
        ('/source "" $> out.txt', ''),
    ],
)
def test_find_sql_part_handles_source_commands(command: str, expected: str) -> None:
    tokens = tokenize(command)
    indices = hybrid_redirection.find_token_indices(tokens)

    assert hybrid_redirection.find_sql_part(command, tokens, indices['true_dollar']) == expected


def test_find_command_and_file_tokens_extract_expected_parts() -> None:
    tokens = tokenize('select 1 $| cat $>> out.txt')
    indices = hybrid_redirection.find_token_indices(tokens)

    file_tokens, file_index, operator = hybrid_redirection.find_file_tokens(tokens, indices['angle_bracket'])
    command_tokens = hybrid_redirection.find_command_tokens(tokens[0:file_index], indices['true_dollar'])

    assert operator == '>>'
    assert file_index == 6
    assert hybrid_redirection.assemble_tokens(file_tokens) == 'out.txt'
    assert hybrid_redirection.assemble_tokens(command_tokens) == 'cat'


def test_find_file_tokens_returns_empty_when_no_redirect_file() -> None:
    tokens = tokenize('select 1 $| cat')

    file_tokens, file_index, operator = hybrid_redirection.find_file_tokens(tokens, [])

    assert file_tokens == []
    assert file_index == len(tokens)
    assert operator is None


def test_assemble_tokens_quotes_identifier_and_string() -> None:
    identifier_tokens = tokenize('echo hi $> "quoted.txt"')[4:]
    string_tokens = tokenize("echo hi $| 'printf'")[4:]

    assert hybrid_redirection.assemble_tokens(identifier_tokens) == '"quoted.txt"'
    assert hybrid_redirection.assemble_tokens(string_tokens) == "'printf'"


@pytest.mark.parametrize(
    ('file_part', 'expected'),
    [
        (None, None),
        ('out.txt', 'out.txt'),
        (r'C:\Users\alice\output.csv', r'C:\Users\alice\output.csv'),
        ("'two words.txt'", 'two words.txt'),
        ('"two words.txt"', 'two words.txt'),
        ('two words.txt', None),
        ("'missing quote", None),
        ('', None),
    ],
)
def test_parse_redirect_filename(file_part: str | None, expected: str | None) -> None:
    assert hybrid_redirection.parse_redirect_filename(file_part) == expected


@pytest.mark.parametrize(
    ('file_part', 'command_part', 'expected'),
    [
        ('two words.txt', None, False),
        ('bad>file.txt', None, True),
        (None, None, True),
        ('out.txt', None, False),
        (None, 'cat', False),
    ],
)
def test_invalid_shell_part(file_part: str | None, command_part: str | None, expected: bool) -> None:
    assert hybrid_redirection.invalid_shell_part(file_part, command_part) is expected


@pytest.mark.parametrize('operator', ['$>', '$>>'])
@pytest.mark.parametrize('filename', ['out.csv', 'out--backup.csv', '"two words.csv"', "'two words.csv'"])
@pytest.mark.parametrize(
    'ending',
    [
        ' -- comment',
        ' /* comment */',
        '; -- comment',
        '; /* comment */',
        ' /* comment */;',
        " -- user's export",
        ' -- ignore $| cat .| df',
        ' /* first */ /* second */',
    ],
)
def test_file_redirect_ignores_trailing_sql_comments(operator: str, filename: str, ending: str) -> None:
    command = f'SELECT 1 {operator} {filename}{ending}'
    assert hybrid_redirection.get_redirect_components(command) == (
        'SELECT 1',
        None,
        operator[1:],
        filename.strip('"').strip("'"),
    )


@pytest.mark.parametrize('ending', [' -- comment', '; -- comment', ' /* comment */', '; /* comment */', ' /* comment */;'])
def test_shell_redirect_ignores_trailing_sql_comments(ending: str) -> None:
    assert hybrid_redirection.get_redirect_components(f'SELECT 1 $| cat{ending}') == ('SELECT 1', 'cat', None, None)


@pytest.mark.parametrize('ending', ['$$ -- comment', '$$ /* comment */', ' /* comment */$$'])
def test_shell_redirect_comments_respect_custom_delimiter(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', '$$')
    assert hybrid_redirection.parse_shell_redirect(f'$| cat{ending}') == hybrid_redirection.ShellRedirect('cat', None, None)


def test_shell_redirect_preserves_options_and_quoted_comments() -> None:
    suffix = '''$| printf '%s' '-- literal /* comment */' $| cat --number; -- user's export'''
    assert hybrid_redirection.parse_shell_redirect(suffix) == hybrid_redirection.ShellRedirect(
        "printf '%s' '-- literal /* comment */' | cat --number", None, None
    )


def test_shell_options_and_quoted_comment_markers_survive_file_comment_parsing() -> None:
    command = '''SELECT 1 $| printf '%s' '$> -- literal' $| cat --number $> "file -- name.csv"; -- user's export'''
    assert hybrid_redirection.get_redirect_components(command) == (
        'SELECT 1',
        "printf '%s' '$> -- literal' | cat --number",
        '>',
        'file -- name.csv',
    )


def test_file_redirect_comment_without_filename_is_rejected() -> None:
    assert hybrid_redirection.get_redirect_components('SELECT 1 $> -- comment') == (None, None, None, None)


@pytest.mark.parametrize('ending', ['$$ -- comment', '$$ /* comment */', ' /* comment */$$'])
def test_file_redirect_comments_respect_custom_delimiter(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', '$$')
    assert hybrid_redirection.parse_shell_redirect(f'$> out.csv{ending}') == hybrid_redirection.ShellRedirect(None, '>', 'out.csv')


def test_get_redirect_components_valid_paths_and_logging() -> None:
    assert hybrid_redirection.get_redirect_components('select 1 $>> out.txt') == (
        'select 1',
        None,
        '>>',
        'out.txt',
    )
    assert hybrid_redirection.get_redirect_components('select 1 $| cat $> out.txt') == (
        'select 1',
        'cat',
        '>',
        'out.txt',
    )
    assert hybrid_redirection.get_redirect_components('select 1 $> "two words.txt"') == (
        'select 1',
        None,
        '>',
        'two words.txt',
    )
    assert hybrid_redirection.get_redirect_components("select 1 $>> 'two words.txt'") == (
        'select 1',
        None,
        '>>',
        'two words.txt',
    )
    assert hybrid_redirection.get_redirect_components(r'select 1 $> C:\Users\alice\output.csv') == (
        'select 1',
        None,
        '>',
        r'C:\Users\alice\output.csv',
    )


@pytest.mark.parametrize('sql', [r"SELECT 'it\'s'", "SELECT `it's`", 'SELECT 1 # $> no\n+ 1'])
def test_get_redirect_components_reads_sql_as_mysql(sql: str) -> None:
    assert hybrid_redirection.get_redirect_components(f'{sql} $> out.txt') == (sql, None, '>', 'out.txt')


@pytest.mark.parametrize('sql', ['CALL p()', "CALL p(1, '$> no')", 'EXECUTE s USING @a', 'OPTIMIZE TABLE t'])
def test_get_redirect_components_finds_operator_after_call(caplog: pytest.LogCaptureFixture, sql: str) -> None:
    assert hybrid_redirection.get_redirect_components(f'{sql} $> out.txt') == (sql, None, '>', 'out.txt')
    assert hybrid_redirection.get_redirect_components(f'{sql} $| cat') == (sql, 'cat', None, None)
    assert hybrid_redirection.get_redirect_components(sql) == (None, None, None, None)
    assert not [record for record in caplog.records if record.name == 'sqlglot']


@pytest.mark.parametrize('sql', ['SELECT $>=1 FROM t', 'SELECT $||1 FROM t'])
def test_get_redirect_components_keeps_comparisons_with_a_dollar_column(sql: str) -> None:
    assert hybrid_redirection.get_redirect_components(f'{sql} $>> out.txt') == (sql, None, '>>', 'out.txt')


def test_get_redirect_components_ignores_operator_in_mysql_comment() -> None:
    assert hybrid_redirection.get_redirect_components('SELECT 1 # $> out.txt') == (None, None, None, None)


def test_get_redirect_components_keeps_shell_quoting_after_operator() -> None:
    assert hybrid_redirection.get_redirect_components(r"SELECT 'it\'s' $| tr '\' '/' $> out.txt") == (
        r"SELECT 'it\'s'",
        r"tr '\' '/'",
        '>',
        'out.txt',
    )


@pytest.mark.parametrize('path', ['query#1.sql', r"'C:\sql\'"])
def test_get_redirect_components_does_not_read_source_path_as_mysql(path: str) -> None:
    assert hybrid_redirection.get_redirect_components(f'/source {path} $> out.txt') == (f'/source {path}', None, '>', 'out.txt')


@pytest.mark.parametrize('option', ['--special', '--show', '--page', '--throttle 0.25', '--throttle=0.25'])
def test_get_redirect_components_preserves_source_options(option: str) -> None:
    command = f'/source {option} query.sql $> out.txt'

    assert hybrid_redirection.get_redirect_components(command) == (
        f'/source {option} query.sql',
        None,
        '>',
        'out.txt',
    )


@pytest.mark.parametrize('option', ['--special', '--show', '--page', '--throttle 0.25', '--throttle=0.25'])
def test_get_redirect_components_preserves_source_options_after_filename(option: str) -> None:
    command = f'/source query.sql {option} $> out.txt'

    assert hybrid_redirection.get_redirect_components(command) == (
        f'/source query.sql {option}',
        None,
        '>',
        'out.txt',
    )


def test_get_redirect_components_handles_combined_source_options_and_redirects() -> None:
    command = '/source --page --show --special query.sql $| cat $>> out.txt'

    assert hybrid_redirection.get_redirect_components(command) == (
        '/source --page --show --special query.sql',
        'cat',
        '>>',
        'out.txt',
    )


def test_get_redirect_components_returns_none_on_token_error(monkeypatch) -> None:
    monkeypatch.setattr(
        hybrid_redirection.sqlglot, 'tokenize', lambda command, **kwargs: (_ for _ in ()).throw(sqlglot.errors.TokenError('bad token'))
    )

    assert hybrid_redirection.get_redirect_components('select 1 $> out.txt') == (None, None, None, None)


def test_get_redirect_components_rejects_invalid_forms() -> None:
    assert hybrid_redirection.get_redirect_components('select 1') == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components('select 1 $> out.txt $> other.txt') == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components('select 1 $> out.txt $| cat') == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components('select from $> out.txt') == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components('select 1 $> two words.txt') == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components("select 1 $> 'missing quote") == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components('select 1 $> "bad>file.txt"') == (None, None, None, None)


def test_get_redirect_components_rejects_multiple_pipes_on_windows(monkeypatch) -> None:
    monkeypatch.setattr(hybrid_redirection, 'WIN', True)

    assert hybrid_redirection.get_redirect_components('select 1 $| cat $| more') == (
        None,
        None,
        None,
        None,
    )


def test_is_redirect_command_reflects_component_parsing() -> None:
    assert hybrid_redirection.is_redirect_command('select 1 $| cat') is True
    assert hybrid_redirection.is_redirect_command('select 1') is False


def test_parse_shell_redirect_requires_leading_operator() -> None:
    with pytest.raises(ValueError, match='requires an operator'):
        hybrid_redirection.parse_shell_redirect('cat')


def test_parse_shell_redirect_rejects_multiple_windows_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hybrid_redirection, 'WIN', True)
    with pytest.raises(ValueError, match='not supported on Windows'):
        hybrid_redirection.parse_shell_redirect('$| cat $| more')


def test_get_redirect_components_skips_tokenizing_without_redirect_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    hybrid_redirection._get_redirect_components.cache_clear()
    calls = 0
    original_tokenize = hybrid_redirection.sqlglot.tokenize

    def counting_tokenize(sql: str, **kwargs):
        nonlocal calls
        calls += 1
        return original_tokenize(sql, **kwargs)

    monkeypatch.setattr(hybrid_redirection.sqlglot, 'tokenize', counting_tokenize)

    assert hybrid_redirection.get_redirect_components("INSERT INTO t VALUES (1, 'a'), (2, '$100')") == (None, None, None, None)
    assert calls == 0


def test_get_redirect_components_handles_comment_between_dollar_and_operator() -> None:
    hybrid_redirection._get_redirect_components.cache_clear()
    assert hybrid_redirection.get_redirect_components('SELECT 1 $ /* note */ > out.txt') == (
        'SELECT 1',
        None,
        '>',
        'out.txt',
    )


def test_tokenize_command_does_not_retokenize_quoted_redirect_operators(monkeypatch: pytest.MonkeyPatch) -> None:
    hybrid_redirection._get_redirect_components.cache_clear()
    calls = 0
    original_tokenize = hybrid_redirection.sqlglot.tokenize

    def counting_tokenize(sql: str, **kwargs):
        nonlocal calls
        calls += 1
        return original_tokenize(sql, **kwargs)

    monkeypatch.setattr(hybrid_redirection.sqlglot, 'tokenize', counting_tokenize)
    rows = ', '.join("('^a$|^b$', '$>x')" for _ in range(50))
    query = f'INSERT INTO t VALUES {rows}'

    assert hybrid_redirection.get_redirect_components(query) == (None, None, None, None)
    assert calls == 1

    calls = 0
    with_redirect = f'{query} $> out.txt'
    assert hybrid_redirection.tokenize_command(with_redirect)
    assert calls == 2
    assert hybrid_redirection.get_redirect_components(with_redirect) == (query, None, '>', 'out.txt')


@pytest.mark.parametrize('delimiter', ['//', '$$', ';;'])
def test_get_redirect_components_uses_active_delimiter(monkeypatch: pytest.MonkeyPatch, delimiter: str) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', ';')
    io_commands.set_delimiter(delimiter)

    assert hybrid_redirection.get_redirect_components(f'SELECT 1 $> out.txt {delimiter}') == ('SELECT 1', None, '>', 'out.txt')
    assert hybrid_redirection.get_redirect_components(f'SELECT 1 $| cat {delimiter}') == ('SELECT 1', 'cat', None, None)
    assert hybrid_redirection.get_redirect_components(f'SELECT 1 {delimiter} $> out.txt') == ('SELECT 1', None, '>', 'out.txt')
    assert hybrid_redirection.get_redirect_components(f'SELECT 1 $| cat $> out.txt {delimiter}') == ('SELECT 1', 'cat', '>', 'out.txt')


def test_get_redirect_components_cache_respects_delimiter_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', ';')
    command = 'SELECT 1 $> out.txt //'

    assert hybrid_redirection.get_redirect_components(command) == (None, None, None, None)

    io_commands.set_delimiter('//')
    assert hybrid_redirection.get_redirect_components(command) == ('SELECT 1', None, '>', 'out.txt')

    io_commands.set_delimiter(';')
    assert hybrid_redirection.get_redirect_components(command) == (None, None, None, None)
    assert hybrid_redirection.get_redirect_components('SELECT 1 $> out.txt;') == ('SELECT 1', None, '>', 'out.txt')


def test_get_redirect_components_still_strips_semicolon_with_custom_delimiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', ';')
    io_commands.set_delimiter('//')

    assert hybrid_redirection.get_redirect_components('SELECT 1 $> out.txt;') == ('SELECT 1', None, '>', 'out.txt')
    assert hybrid_redirection.get_redirect_components('SELECT 1 $> out.txt ;') == ('SELECT 1', None, '>', 'out.txt')
    assert hybrid_redirection.get_redirect_components('SELECT 1 $| cat;') == ('SELECT 1', 'cat', None, None)
    assert hybrid_redirection.get_redirect_components('SELECT 1; $> out.txt') == ('SELECT 1', None, '>', 'out.txt')
    assert hybrid_redirection.get_redirect_components('SELECT 1 $> out.txt; //') == ('SELECT 1', None, '>', 'out.txt')
    assert hybrid_redirection.parse_shell_redirect('$> out.csv; -- comment') == hybrid_redirection.ShellRedirect(None, '>', 'out.csv')
