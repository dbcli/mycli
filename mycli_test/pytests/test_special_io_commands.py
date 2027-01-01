# type: ignore

import builtins
import gzip
import os
from pathlib import Path
import platform
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
from time import monotonic, sleep, time
from types import SimpleNamespace
from typing import Any, Generator
from unittest.mock import Mock, patch

from jinja2 import TemplateError
from pymysql import ProgrammingError
import pytest

from mycli.packages.redirection.hybrid_redirection import parse_shell_redirect
import mycli.packages.special_commands
from mycli.packages.special_commands import io_commands
from mycli.packages.special_commands.favorite_queries import (
    FavoriteQueryReloadError,
    analyze_favorite_query_template,
    find_favorite_query_template_keys,
)
from mycli.packages.sql_result.sql_result import SQLResult
from mycli_test.utils import TEMPFILE_PREFIX, db_connection, dbtest


class FakeFavoriteQueries:
    usage = '\nFAKE FAVORITES'

    def __init__(self, queries: dict[str, str] | None = None) -> None:
        self.queries = {} if queries is None else dict(queries)
        self.saved: list[tuple[str, str]] = []
        self.deleted: list[str] = []
        self.reload_calls = 0

    def list(self) -> list[str]:
        return list(self.queries)

    def get(self, name: str) -> str | None:
        return self.queries.get(name)

    def check_config_file(self) -> None:
        pass

    def save(self, name: str, query: str) -> None:
        self.saved.append((name, query))
        self.queries[name] = query

    def delete(self, name: str) -> str:
        self.deleted.append(name)
        return f'{name}: Deleted.'

    def reload(self) -> None:
        self.reload_calls += 1


class FakeDsnAliases:
    usage = '\nFAKE DSN USAGE'

    def __init__(self, aliases: dict[str, str] | None = None) -> None:
        self.aliases = {} if aliases is None else dict(aliases)
        self.saved: list[tuple[str, str]] = []
        self.deleted: list[str] = []
        self.completed: list[str] = []

    def list(self) -> list[str]:
        return list(self.aliases)

    def get(self, alias: str) -> str | None:
        return self.aliases.get(alias)

    def save(self, alias: str, dsn: str) -> str:
        self.saved.append((alias, dsn))
        self.aliases[alias] = dsn
        return f'Saved: {alias}'

    def delete(self, alias: str) -> str:
        self.deleted.append(alias)
        return f'Deleted: {alias}'

    def dsn_more(self, dsn: str) -> str:
        self.completed.append(dsn)
        return f'{dsn}?prompt=prod%3E+'


class FakeCursor:
    def __init__(self, descriptions: dict[str, list[tuple[str]] | None] | None = None) -> None:
        self.descriptions = {} if descriptions is None else descriptions
        self.description: list[tuple[str]] | None = None
        self.executed: list[str] = []

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        self.description = self.descriptions.get(sql)

    def nextset(self) -> None:
        return None


class SequenceCursor:
    def __init__(self, descriptions: list[list[tuple[str]] | None]) -> None:
        self.descriptions = descriptions
        self.description: list[tuple[str]] | None = None
        self.executed: list[str] = []

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        self.description = self.descriptions.pop(0)

    def nextset(self) -> None:
        return None


class ProcedureCursor:
    """Return two result sets and the empty one that ends a CALL."""

    def __init__(self) -> None:
        self.pending: list[list[tuple[str]] | None] = []
        self.description: list[tuple[str]] | None = None

    def execute(self, sql: str) -> None:
        self.pending = [[('a',)], [('b',)], None] if sql.startswith('call') else [[('c',)]]
        self.description = self.pending.pop(0)

    def nextset(self) -> bool | None:
        if not self.pending:
            return None
        self.description = self.pending.pop(0)
        return True


class FakeProcess:
    def __init__(
        self,
        *,
        stdout: bytes | str = b'',
        stderr: bytes | str = b'',
        returncode: int = 0,
        raise_timeout: bool = False,
    ) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.raise_timeout = raise_timeout
        self.communicate_calls = 0
        self.communicate_timeouts: list[int | None] = []
        self.killed = False

    def communicate(self, input: str | None = None, timeout: int | None = None) -> tuple[bytes | str, bytes | str]:  # noqa: A002
        self.communicate_calls += 1
        self.communicate_timeouts.append(timeout)
        if self.raise_timeout and self.communicate_calls == 1:
            raise subprocess.TimeoutExpired(cmd='fake', timeout=timeout or 0)
        return (self.stdout, self.stderr)

    def kill(self) -> None:
        self.killed = True


@pytest.fixture(autouse=True)
def reset_io_commands_state(monkeypatch) -> Generator[None, None, None]:
    original_timing = io_commands.TIMING_ENABLED
    original_pager = io_commands.PAGER_ENABLED
    original_show_favorite = io_commands.SHOW_FAVORITE_QUERY
    original_force_horizontal = io_commands.force_horizontal_output
    original_destructive_keywords = list(io_commands.DESTRUCTIVE_KEYWORDS)
    original_once_file = io_commands.once_file
    original_tee_file = io_commands.tee_file
    original_written = io_commands.written_to_once_file
    original_pipe_once = dict(io_commands.PIPE_ONCE)
    original_favorite_queries = io_commands.favorite_queries
    had_instance = hasattr(io_commands.FavoriteQueries, 'instance')
    original_instance = getattr(io_commands.FavoriteQueries, 'instance', None)
    had_dsn_instance = hasattr(io_commands.DsnAliases, 'instance')
    original_dsn_instance = getattr(io_commands.DsnAliases, 'instance', None)

    yield

    if io_commands.once_file and io_commands.once_file is not original_once_file:
        io_commands.once_file.close()
    if io_commands.tee_file and io_commands.tee_file is not original_tee_file:
        io_commands.tee_file.close()

    io_commands.TIMING_ENABLED = original_timing
    io_commands.PAGER_ENABLED = original_pager
    io_commands.SHOW_FAVORITE_QUERY = original_show_favorite
    io_commands.force_horizontal_output = original_force_horizontal
    io_commands.DESTRUCTIVE_KEYWORDS = original_destructive_keywords
    io_commands.once_file = original_once_file
    io_commands.tee_file = original_tee_file
    io_commands.written_to_once_file = original_written
    io_commands.PIPE_ONCE.clear()
    io_commands.PIPE_ONCE.update(original_pipe_once)
    io_commands.favorite_queries = original_favorite_queries
    if had_instance:
        io_commands.FavoriteQueries.instance = original_instance
    if had_dsn_instance:
        io_commands.DsnAliases.instance = original_dsn_instance


@pytest.fixture
def favorite_queries_instance(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', io_commands.favorite_queries, raising=False)


def test_set_get_pager(monkeypatch):
    monkeypatch.setenv('PAGER', '')
    mycli.packages.special_commands.set_pager_enabled(True)
    assert mycli.packages.special_commands.is_pager_enabled()
    mycli.packages.special_commands.set_pager_enabled(False)
    assert not mycli.packages.special_commands.is_pager_enabled()
    mycli.packages.special_commands.set_pager("less")
    assert os.environ["PAGER"] == "less"
    mycli.packages.special_commands.set_pager(False)
    assert os.environ["PAGER"] == "less"
    del os.environ["PAGER"]
    mycli.packages.special_commands.set_pager(False)
    mycli.packages.special_commands.disable_pager()
    assert not mycli.packages.special_commands.is_pager_enabled()


def test_set_get_timing():
    mycli.packages.special_commands.set_timing_enabled(True)
    assert mycli.packages.special_commands.is_timing_enabled()
    mycli.packages.special_commands.set_timing_enabled(False)
    assert not mycli.packages.special_commands.is_timing_enabled()


def test_set_get_expanded_output():
    mycli.packages.special_commands.set_expanded_output(True)
    assert mycli.packages.special_commands.is_expanded_output()
    mycli.packages.special_commands.set_expanded_output(False)
    assert not mycli.packages.special_commands.is_expanded_output()


def test_editor_command(monkeypatch):
    monkeypatch.setenv('EDITOR', 'true')
    monkeypatch.setenv('VISUAL', 'true')

    assert mycli.packages.special_commands.editor_command(r"hello\e")
    assert mycli.packages.special_commands.editor_command(r"hello\edit")
    assert mycli.packages.special_commands.editor_command(r"/e hello")
    assert mycli.packages.special_commands.editor_command(r"/edit hello")
    assert mycli.packages.special_commands.editor_command('/edit')

    assert not mycli.packages.special_commands.editor_command(r"HELP \e")
    assert not mycli.packages.special_commands.editor_command(r"help \edit\g")
    assert not mycli.packages.special_commands.editor_command(r"hello")
    assert not mycli.packages.special_commands.editor_command(r"/ehello")
    assert not mycli.packages.special_commands.editor_command(r"/edithello")

    assert mycli.packages.special_commands.get_filename(r"/e filename") == "filename"
    assert mycli.packages.special_commands.get_editor_query('/edit') == ''

    if os.name != "nt":
        assert mycli.packages.special_commands.open_external_editor(sql=r"select 1") == ('select 1', None)
    else:
        pytest.skip("Skipping on Windows platform.")


def test_tee_command():
    mycli.packages.special_commands.write_tee("hello world")  # write without file set
    # keep Windows from locking the file with delete=False
    with tempfile.NamedTemporaryFile(prefix=TEMPFILE_PREFIX, delete=False) as f:
        mycli.packages.special_commands.execute(None, "tee " + f.name)
        mycli.packages.special_commands.write_tee("hello world")
        if os.name == "nt":
            assert f.read() == b"hello world\r\n"
        else:
            assert f.read() == b"hello world\n"

        mycli.packages.special_commands.execute(None, "tee -o " + f.name)
        mycli.packages.special_commands.write_tee("hello world")
        f.seek(0)
        if os.name == "nt":
            assert f.read() == b"hello world\r\n"
        else:
            assert f.read() == b"hello world\n"

        mycli.packages.special_commands.execute(None, "notee")
        mycli.packages.special_commands.write_tee("hello world")
        f.seek(0)
        if os.name == "nt":
            assert f.read() == b"hello world\r\n"
        else:
            assert f.read() == b"hello world\n"

    # remove temp file
    # delete=False means we should try to clean up
    try:
        if os.path.exists(f.name):
            os.remove(f.name)
    except Exception as e:
        print(f"An error occurred while attempting to delete the file: {e}")


def test_tee_and_once_files_are_opened_as_utf8(tmp_path: Path) -> None:
    tee_path = tmp_path / 'tee.out'
    once_path = tmp_path / 'once.out'
    try:
        mycli.packages.special_commands.execute(None, f'tee {tee_path}')
        assert io_commands.tee_file.encoding.lower().replace('_', '-') == 'utf-8'
        io_commands.write_tee('日本語 🙂')
        mycli.packages.special_commands.execute(None, 'notee')

        io_commands._set_once_file(str(once_path), 'w')
        assert io_commands.once_file.encoding.lower().replace('_', '-') == 'utf-8'
    finally:
        io_commands.unset_once_if_written('')
        io_commands.close_tee()
    assert '日本語 🙂' in tee_path.read_text(encoding='utf-8')


@pytest.mark.skipif('wsl2' in platform.uname().release.lower(), reason='todo: unknown')
def test_tee_command_error():
    with pytest.raises(ValueError):
        mycli.packages.special_commands.execute(None, "tee")

    with pytest.raises(OSError):
        with tempfile.NamedTemporaryFile(prefix=TEMPFILE_PREFIX) as f:
            os.chmod(f.name, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            mycli.packages.special_commands.execute(None, f"tee {f.name}")


@dbtest
@pytest.mark.skipif(os.name == "nt", reason="Bug: fails on Windows, needs fixing, singleton of FQ not working right")
def test_favorite_query(favorite_queries_instance) -> None:
    with db_connection().cursor() as cur:
        query = 'select "✔"'
        mycli.packages.special_commands.execute(cur, f"/fs check {query}")
        assert next(mycli.packages.special_commands.execute(cur, "/f check")).preamble == "> " + query


@dbtest
@pytest.mark.skipif(os.name == "nt", reason="Bug: fails on Windows, needs fixing, singleton of FQ not working right")
def test_special_favorite_query(favorite_queries_instance) -> None:
    with db_connection().cursor() as cur:
        query = '/help'
        mycli.packages.special_commands.execute(cur, f"/fs special {query}")
        assert (r'\G', None, r'<query>\G', 'Display results vertically.') in next(
            mycli.packages.special_commands.execute(cur, r'/f special')
        ).rows


def test_once_command():
    with pytest.raises(ValueError):
        mycli.packages.special_commands.execute(None, "/once")

    with pytest.raises(OSError):
        mycli.packages.special_commands.execute(None, "/once /proc/access-denied")

    mycli.packages.special_commands.write_once("hello world")  # write without file set
    # keep Windows from locking the file with delete=False
    with tempfile.NamedTemporaryFile(prefix=TEMPFILE_PREFIX, delete=False) as f:
        mycli.packages.special_commands.execute(None, "/once " + f.name)
        mycli.packages.special_commands.write_once("hello world")
        if os.name == "nt":
            assert f.read() == b"hello world\r\n"
        else:
            assert f.read() == b"hello world\n"

        mycli.packages.special_commands.execute(None, "/once -o " + f.name)
        mycli.packages.special_commands.write_once("hello world line 1")
        mycli.packages.special_commands.write_once("hello world line 2")
        f.seek(0)
        if os.name == "nt":
            assert f.read() == b"hello world line 1\r\nhello world line 2\r\n"
        else:
            assert f.read() == b"hello world line 1\nhello world line 2\n"
    # delete=False means we should try to clean up
    try:
        if os.path.exists(f.name):
            os.remove(f.name)
    except Exception as e:
        print(f"An error occurred while attempting to delete the file: {e}")


def test_pipe_once_command():
    with pytest.raises(IOError):
        mycli.packages.special_commands.execute(None, "/pipe_once")

    with pytest.raises(OSError):
        mycli.packages.special_commands.execute(None, "/pipe_once /proc/access-denied")
        mycli.packages.special_commands.write_pipe_once("select 1")
        mycli.packages.special_commands.flush_pipe_once_if_written(None)

    if os.name == "nt":
        mycli.packages.special_commands.execute(None, '/pipe_once python -c "import sys; print(len(sys.stdin.read().strip()))"')
        mycli.packages.special_commands.write_once("hello world")
        mycli.packages.special_commands.flush_pipe_once_if_written(None)
    else:
        with tempfile.NamedTemporaryFile(prefix=TEMPFILE_PREFIX) as f:
            mycli.packages.special_commands.execute(None, "/pipe_once tee " + f.name)
            mycli.packages.special_commands.write_pipe_once("hello world")
            mycli.packages.special_commands.flush_pipe_once_if_written(None)
            f.seek(0)
            assert f.read() == b"hello world\n"


def test_parseargfile():
    """Test that parseargfile expands the user directory."""
    expected = (os.path.join(os.path.expanduser("~"), "filename"), "a")

    if os.name == "nt":
        assert expected == mycli.packages.special_commands.io_commands.parseargfile("~\\filename")
    else:
        assert expected == mycli.packages.special_commands.io_commands.parseargfile("~/filename")

    expected = (os.path.join(os.path.expanduser("~"), "filename"), "w")
    if os.name == "nt":
        assert expected == mycli.packages.special_commands.io_commands.parseargfile("-o ~\\filename")
    else:
        assert expected == mycli.packages.special_commands.io_commands.parseargfile("-o ~/filename")


@pytest.mark.parametrize(
    ('arg', 'expected'),
    [
        ('"my logs/out.txt"', ('my logs/out.txt', 'a')),
        ("'my logs/out.txt'", ('my logs/out.txt', 'a')),
        ('-o "my logs/out.txt"', ('my logs/out.txt', 'w')),
        ('  logs/out.txt  ', ('logs/out.txt', 'a')),
        ('logs/out.txt -o', ('logs/out.txt', 'w')),
        ('-- -out.txt', ('-out.txt', 'a')),
    ],
)
def test_parseargfile_arguments(arg: str, expected: tuple[str, str]) -> None:
    assert io_commands.parseargfile(arg) == expected


def test_parseargfile_preserves_windows_backslashes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands, 'WIN', True)

    assert io_commands.parseargfile(r'C:\logs\out.txt') == (r'C:\logs\out.txt', 'a')
    assert io_commands.parseargfile(r'-o "C:\my logs\out.txt"') == (r'C:\my logs\out.txt', 'w')


@pytest.mark.parametrize(
    ('arg', 'message'),
    [
        ('my logs/out.txt', 'Unrecognized arguments: logs/out.txt. Quote a filename with spaces.'),
        ("'out.txt' extra", 'Unrecognized arguments: extra. Quote a filename with spaces.'),
        ('-a out.txt', 'Unrecognized arguments: -a. Quote a filename with spaces.'),
        ("'out.txt", 'Invalid filename: No closing quotation.'),
    ],
)
def test_parseargfile_bad_arguments(arg: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        io_commands.parseargfile(arg)


def test_parseargfile_leading_dash(monkeypatch: pytest.MonkeyPatch) -> None:
    """As in a shell, quotes don't turn an option into a filename."""
    monkeypatch.setattr(io_commands, 'WIN', False)

    with pytest.raises(ValueError, match='Unrecognized arguments: -x. .* Write a name like -x as ./-x.'):
        io_commands.parseargfile('"-x"')
    assert io_commands.parseargfile('./-x') == ('./-x', 'a')


def test_tee_and_once_open_quoted_filename_with_spaces(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / 'my logs').mkdir()
    monkeypatch.chdir(tmp_path)
    try:
        io_commands.set_tee(arg='"my logs/tee.txt"')
        io_commands.write_tee('select 1')
        io_commands.set_once(arg="-o 'my logs/once.txt'")
        io_commands.write_once('select 2')
    finally:
        io_commands.close_tee()
        io_commands.abort_redirect()

    assert (tmp_path / 'my logs' / 'tee.txt').read_text(encoding='utf-8') == 'select 1\n'
    assert (tmp_path / 'my logs' / 'once.txt').read_text(encoding='utf-8') == 'select 2\n'
    assert sorted(path.name for path in tmp_path.iterdir()) == ['my logs']


def test_parseargfile_no_file():
    """Test that parseargfile raises a ValueError if there is no filename."""
    for arg in ('', '-o', '""'):
        with pytest.raises(ValueError, match='You must provide a filename.'):
            mycli.packages.special_commands.io_commands.parseargfile(arg)


@dbtest
def test_watch_query_iteration():
    """Test that a single iteration of the result of `watch_query` executes
    the desired query and returns the given results."""
    expected_value = "1"
    query = f"SELECT {expected_value}"
    expected_preamble = f"> {query}"
    with db_connection().cursor() as cur:
        result = next(mycli.packages.special_commands.io_commands.watch_query(arg=query, cur=cur))
    assert result.preamble == expected_preamble
    assert result.header[0] == expected_value


@dbtest
def test_watch_query_full(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that `watch_query`:

    * Returns the expected results.
    * Sleeps for the configured interval after each result.
    * Stops at Ctrl-C

    """
    watch_seconds = 0.3
    expected_value = "1"
    query = f"SELECT {expected_value}"
    expected_preamble = f"> {query}"
    sleep_calls: list[float] = []

    def interrupt_after_four_calls(seconds: float) -> None:
        sleep_calls.append(seconds)
        if len(sleep_calls) == 4:
            raise KeyboardInterrupt

    monkeypatch.setattr(io_commands, 'sleep', interrupt_after_four_calls)

    with db_connection().cursor() as cur:
        results = list(mycli.packages.special_commands.io_commands.watch_query(arg=f"{watch_seconds} {query}", cur=cur))

    assert sleep_calls == [watch_seconds] * 4
    assert len(results) == 4
    for result in results:
        assert result.preamble == expected_preamble
        assert result.header[0] == expected_value


@dbtest
@patch("click.clear")
def test_watch_query_clear(clear_mock):
    """Test that the screen is cleared with the -c flag of `watch` command
    before execute the query."""
    with db_connection().cursor() as cur:
        watch_gen = mycli.packages.special_commands.io_commands.watch_query(arg="0.1 -c select 1;", cur=cur)
        assert not clear_mock.called
        next(watch_gen)
        assert clear_mock.called
        clear_mock.reset_mock()
        next(watch_gen)
        assert clear_mock.called
        clear_mock.reset_mock()


@dbtest
def test_watch_query_bad_arguments():
    """Test different incorrect combinations of arguments for `watch`
    command."""
    watch_query = mycli.packages.special_commands.io_commands.watch_query
    with db_connection().cursor() as cur:
        with pytest.raises(ProgrammingError):
            next(watch_query("a select 1;", cur=cur))
        with pytest.raises(ProgrammingError):
            next(watch_query("-a select 1;", cur=cur))
        with pytest.raises(ProgrammingError):
            next(watch_query("1 -a select 1;", cur=cur))
        with pytest.raises(ProgrammingError):
            next(watch_query("-c -a select 1;", cur=cur))


@pytest.mark.parametrize('interval', ['-1', '-0.5', 'nan', 'inf', '-inf'])
def test_watch_query_rejects_bad_interval(monkeypatch: pytest.MonkeyPatch, interval: str) -> None:
    cur = Mock()
    sleep_calls: list[float] = []
    monkeypatch.setattr(io_commands, 'sleep', sleep_calls.append)

    results = list(io_commands.watch_query(arg=f'-c {interval} select 1', cur=cur))

    assert [result.status for result in results] == [f'Invalid watch interval: {interval}. Use a number of seconds, 0 or more.']
    cur.execute.assert_not_called()
    assert sleep_calls == []


@dbtest
@patch("click.clear")
def test_watch_query_interval_clear(clear_mock):
    """Test `watch` command with interval and clear flag."""

    def test_asserts(gen):
        clear_mock.reset_mock()
        start = time()
        next(gen)
        assert clear_mock.called
        next(gen)
        exec_time = time() - start
        assert exec_time > seconds and exec_time < (seconds + seconds)

    seconds = 1.0
    watch_query = mycli.packages.special_commands.io_commands.watch_query
    with db_connection().cursor() as cur:
        test_asserts(watch_query(f"{seconds} -c select 1;", cur=cur))
        test_asserts(watch_query(f"-c {seconds} select 1;", cur=cur))


def test_split_sql_by_delimiter():
    for delimiter_str in (";", "$", "😀"):
        mycli.packages.special_commands.set_delimiter(delimiter_str)
        sql_input = f"select 1{delimiter_str} select \ufffc2"
        queries = ("select 1", "select \ufffc2")
        for query, parsed_query in zip(queries, mycli.packages.special_commands.split_queries(sql_input), strict=True):
            assert query == parsed_query


def test_switch_delimiter_within_query():
    mycli.packages.special_commands.set_delimiter(";")
    sql_input = "select 1; delimiter $$ select 2 $$ select 3 $$"
    queries = ("select 1", "delimiter $$", "select 2 $$ select 3 $$")
    for query, parsed_query in zip(queries, mycli.packages.special_commands.split_queries(sql_input), strict=True):
        assert query == parsed_query


def test_set_delimiter():
    for delim in ("foo", "bar"):
        mycli.packages.special_commands.set_delimiter(delim)
        assert mycli.packages.special_commands.get_current_delimiter() == delim


def teardown_function():
    mycli.packages.special_commands.set_delimiter(";")


@pytest.mark.parametrize('enabled', [False, True])
def test_explorer_output_setting(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    monkeypatch.setattr(io_commands, 'use_explorer_output', not enabled)

    io_commands.set_explorer_output(enabled)

    assert io_commands.is_explorer_output() is enabled


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        ('', False),
        ('   ', False),
        (r'\fs sample SELECT 1', True),
        ('  /fs sample SELECT 1; SELECT 2', True),
        (r'\favorite save sample SELECT 1', True),
        ('/FAVORITE SAVE sample SELECT 1', True),
        ('/favorite run sample', False),
        ('/favorite', False),
        ('SELECT 1', False),
    ],
)
def test_is_favorite_save_command(statement: str, expected: bool) -> None:
    assert io_commands.is_favorite_save_command(statement) is expected


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        (r'\f sample', 'SELECT 1'),
        ('/f  sample', 'SELECT 1'),
        ('/f+ sample', 'SELECT 1'),
        (r'/f sample\G', 'SELECT 1'),
        (r'/f sample \g', 'SELECT 1'),
        (r'/f sample\x', 'SELECT 1'),
        ('/f sample\n\\G', 'SELECT 1'),
        (r'/f sample\G\x', None),
        (r'\favorite run sample', 'SELECT 1'),
        ('/FAVORITE Run\tsample', 'SELECT 1'),
        ('/f args 2 --name=x', "SELECT 2, 'x'"),
        ('/favorite run args 2 --name=x', "SELECT 2, 'x'"),
        # This isn't at the end, so it's an argument.
        ('/f args --name=x \\g ', "SELECT g, 'x'"),
        ('/f args', None),
        ('/f unknown', None),
        ('/f', None),
        ('/F sample', None),
        ('/favorite', None),
        ('/favorite run', None),
        ('/favorite sample', None),
        ('/favorite eval sample', None),
        ('/favorite delete sample', None),
        ('/fs sample SELECT 2', None),
        ('/fd sample', None),
        ('SELECT 1', None),
    ],
)
def test_expand_favorite_run_command(monkeypatch, statement: str, expected: str | None) -> None:
    favorite_queries = FakeFavoriteQueries({'sample': 'SELECT 1', 'args': "SELECT $1, '{{ kv.name }}'"})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert io_commands.expand_favorite_run_command(statement) == expected


def test_simple_setters_and_toggle_timing() -> None:
    config = {'favorite_queries': {'demo': 'select 1'}}

    io_commands.set_favorite_queries(config)
    assert io_commands.favorite_queries.config is config

    io_commands.set_show_favorite_query(False)
    assert io_commands.is_show_favorite_query() is False

    io_commands.set_show_warnings_enabled(True)
    assert io_commands.is_show_warnings_enabled() is True
    io_commands.set_show_warnings_enabled(False)
    assert io_commands.is_show_warnings_enabled() is False

    io_commands.set_destructive_keywords(['drop'])
    assert io_commands.DESTRUCTIVE_KEYWORDS == ['drop']

    io_commands.set_forced_horizontal_output(True)
    assert io_commands.forced_horizontal() is True

    io_commands.set_timing_enabled(False)
    assert io_commands.toggle_timing()[0].status == 'Timing is on.'
    assert io_commands.toggle_timing()[0].status == 'Timing is off.'


def test_enable_show_warnings_updates_special_state() -> None:
    result = next(io_commands.enable_show_warnings())

    assert result.status == 'Show warnings enabled.'
    assert io_commands.is_show_warnings_enabled() is True


def test_disable_show_warnings_updates_special_state() -> None:
    result = next(io_commands.disable_show_warnings())

    assert result.status == 'Show warnings disabled.'
    assert io_commands.is_show_warnings_enabled() is False


def test_editor_helpers_strip_commands() -> None:
    assert io_commands.get_filename(r'/edit  ') is None
    assert io_commands.get_filename('select 1') is None
    assert io_commands.get_editor_query(r' select * from style\edit\e ') == 'select * from style'


def test_open_external_editor_filename_paths(monkeypatch, tmp_path: Path) -> None:
    filename = tmp_path / 'query.sql'
    filename.write_text('select 1\n', encoding='utf-8')
    edit_calls: list[str] = []

    monkeypatch.setattr(io_commands.click, 'edit', lambda filename: edit_calls.append(filename))
    query, message = io_commands.open_external_editor(filename=f'{filename} ignored', sql='unused')

    assert query == 'select 1'
    assert message is None
    assert edit_calls == [str(filename)]

    def raise_ioerror(*_args, **_kwargs):
        raise IOError('boom')

    monkeypatch.setattr(io_commands.click, 'edit', lambda filename: None)
    monkeypatch.setattr(builtins, 'open', raise_ioerror)

    query, message = io_commands.open_external_editor(filename=str(filename))

    assert query == ''
    assert message == f'Error reading file: {filename}'


@pytest.mark.parametrize('quoted', ['"{}"', "'{}'"])
def test_open_external_editor_quoted_filename_with_spaces(monkeypatch, tmp_path: Path, quoted: str) -> None:
    filename = tmp_path / 'my queries' / 'query.sql'
    filename.parent.mkdir()
    filename.write_text('select 1\n', encoding='utf-8')
    edit_calls: list[str] = []

    monkeypatch.setattr(io_commands.click, 'edit', lambda filename: edit_calls.append(filename))
    query, message = io_commands.open_external_editor(filename=quoted.format(filename) + ' ignored')

    assert query == 'select 1'
    assert message is None
    assert edit_calls == [str(filename)]


def test_open_external_editor_unclosed_quote(monkeypatch) -> None:
    edit_calls: list[str] = []

    monkeypatch.setattr(io_commands.click, 'edit', lambda filename: edit_calls.append(filename))
    query, message = io_commands.open_external_editor(filename="'query.sql")

    assert query == ''
    assert message == 'Invalid filename: No closing quotation.'
    assert edit_calls == []


def test_open_external_editor_expands_user_in_filename(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / 'query.sql').write_text('select 1\n', encoding='utf-8')
    edit_calls: list[str] = []

    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    monkeypatch.setattr(io_commands.click, 'edit', lambda filename: edit_calls.append(filename))
    query, message = io_commands.open_external_editor(filename='~/query.sql')

    assert query == 'select 1'
    assert message is None
    assert edit_calls == [os.path.expanduser('~/query.sql')]


def test_open_external_editor_filename_does_not_use_locale_encoding(tmp_path: Path) -> None:
    # EncodingWarning is raised for any open() that falls back to the locale encoding.
    filename = tmp_path / 'query.sql'
    filename.write_text('select "caf\u00e9";\n', encoding='utf-8')
    script = '\n'.join((
        'import sys',
        'import click',
        'click.edit = lambda filename: None',
        'from mycli.packages.special_commands import io_commands',
        'query, message = io_commands.open_external_editor(filename=sys.argv[1])',
        'assert message is None, message',
        'assert query == \'select "caf\\u00e9";\', query',
    ))
    result = subprocess.run(
        [sys.executable, '-X', 'warn_default_encoding', '-W', 'error::EncodingWarning', '-c', script, str(filename)],
        capture_output=True,
        encoding='utf8',
        errors='replace',
    )
    assert result.returncode == 0, result.stderr


def test_open_external_editor_without_filename(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []
    marker = '# Type your query above this line.\n'

    def fake_edit(text: str, extension: str) -> str:
        calls.append((text, extension))
        return f'select 1\n\n{marker}ignored'

    monkeypatch.setattr(io_commands.click, 'edit', fake_edit)
    query, message = io_commands.open_external_editor(sql='select 1')

    assert query == 'select 1'
    assert message is None
    assert calls == [(f'select 1\n\n{marker}', '.sql')]

    monkeypatch.setattr(io_commands.click, 'edit', lambda text, extension: None)
    query, message = io_commands.open_external_editor(sql='select fallback')

    assert query == 'select fallback'
    assert message is None


def test_clip_helpers_and_clipboard(monkeypatch) -> None:
    assert io_commands.clip_command(r'/clip select 1')
    assert io_commands.clip_command(r'select 1 \clip')
    assert not io_commands.clip_command(r'select 1')
    assert io_commands.get_clip_query(r'/clip select 1\clip') == ' select 1'

    copied: list[str] = []
    monkeypatch.setattr(io_commands.pyperclip, 'copy', lambda text: copied.append(text))
    assert io_commands.copy_query_to_clipboard('select 1') is None
    assert copied == ['select 1']

    def raise_runtime_error(_text: str) -> None:
        raise RuntimeError('no clipboard')

    monkeypatch.setattr(io_commands.pyperclip, 'copy', raise_runtime_error)
    assert io_commands.copy_query_to_clipboard() == 'Error clipping query: no clipboard.'


@pytest.mark.parametrize('pipe', [False, True])
def test_temporary_redirect_finalizes_empty_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pipe: bool) -> None:
    process = Mock(returncode=0)
    process.communicate.return_value = (b'', b'')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    destination = tmp_path / 'empty.csv'
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)
    previous_pipe = dict(io_commands.PIPE_ONCE)

    with io_commands.temporary_redirect('cat' if pipe else None, '>', str(destination), 'post {}'):
        assert io_commands.is_redirected()

    assert destination.read_text() == ''
    hook.assert_called_once_with('post {}', str(destination))
    assert io_commands.PIPE_ONCE == previous_pipe
    if pipe:
        process.communicate.assert_called_once_with(input=b'', timeout=60)


@pytest.mark.parametrize('stdout', [b'"id"\n"1"\n', b'"id"\n"1"'])
@pytest.mark.parametrize(('operator', 'before'), [('>', b''), ('>>', b'existing data\n')])
def test_temporary_pipe_writes_file_without_blank_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stdout: bytes,
    operator: str,
    before: bytes,
) -> None:
    process = Mock(returncode=0)
    process.communicate.return_value = (stdout, b'')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    destination = tmp_path / 'output.csv'
    destination.write_bytes(b'existing data\n')

    with io_commands.temporary_redirect('cat', operator, str(destination), None):
        io_commands.write_pipe_once('row')

    assert destination.read_bytes() == before + stdout


@pytest.mark.skipif(os.name == 'nt', reason='Requires a POSIX shell.')
@pytest.mark.parametrize(('operator', 'before'), [('>', b''), ('>>', b'existing data\n')])
def test_temporary_pipe_writes_readable_gzip_file(tmp_path: Path, operator: str, before: bytes) -> None:
    destination = tmp_path / 'output.gz'
    destination.write_bytes(gzip.compress(b'existing data\n'))

    with io_commands.temporary_redirect('gzip -c', operator, str(destination), None):
        io_commands.write_pipe_once('caf\u00e9')

    assert gzip.decompress(destination.read_bytes()) == before + 'caf\u00e9\n'.encode()


@pytest.mark.parametrize('output', [b'caf\xe9', b'a\x00b\x00', b'a\r\nb\r\n', b'a\nb\n', b'caf\xc3\xa9'])
def test_temporary_pipe_keeps_output_bytes(tmp_path: Path, output: bytes) -> None:
    python = Path(sys.executable).as_posix()
    command = f'"{python}" -c "import sys; sys.stdout.buffer.write(bytes.fromhex(\'{output.hex()}\'))"'
    destination = tmp_path / 'output'

    with io_commands.temporary_redirect(command, '>', str(destination), None):
        pass

    assert destination.read_bytes() == output


@pytest.mark.skipif(os.name == 'nt', reason='Requires a POSIX shell.')
def test_temporary_pipe_to_file_shows_undecodable_stderr(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secho = Mock()
    monkeypatch.setattr(io_commands.click, 'secho', secho)

    with io_commands.temporary_redirect(r"printf '50%%\rna\357ve\r\n' >&2", '>', str(tmp_path / 'output'), None):
        pass

    secho.assert_called_once_with('50%\nna\ufffdve', err=True, fg='red')


@pytest.mark.parametrize('stdout', ['', 'partial output'])
@pytest.mark.parametrize('operator', ['>', '>>'])
def test_failed_temporary_pipe_preserves_file_and_skips_hook(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stdout: str,
    operator: str,
) -> None:
    process = Mock(returncode=1)
    process.communicate.return_value = (stdout, 'command failed\n')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)
    secho = Mock()
    monkeypatch.setattr(io_commands.click, 'secho', secho)
    destination = tmp_path / 'output.csv'
    destination.write_text('existing data\n')
    previous_pipe = dict(io_commands.PIPE_ONCE)

    with pytest.raises(OSError, match='process exited with nonzero code 1'):
        with io_commands.temporary_redirect('failing-command', operator, str(destination), 'post {}'):
            io_commands.write_pipe_once('row')

    assert destination.read_text() == 'existing data\n'
    hook.assert_not_called()
    secho.assert_called_once_with('command failed', err=True, fg='red')
    assert io_commands.PIPE_ONCE == previous_pipe


def test_failed_pipe_without_file_preserves_diagnostic_output(monkeypatch: pytest.MonkeyPatch) -> None:
    process = Mock(returncode=1)
    process.communicate.return_value = ('partial output\n', 'command failed\n')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    output: list[str] = []
    monkeypatch.setattr(io_commands.click, 'secho', lambda text, **kwargs: output.append(text))

    with pytest.raises(OSError, match='process exited with nonzero code 1'):
        with io_commands.temporary_redirect('failing-command', None, None, None):
            io_commands.write_pipe_once('row')

    assert output == ['partial output', 'command failed']


@pytest.mark.parametrize('error', [ValueError('format failed'), KeyboardInterrupt()])
@pytest.mark.parametrize('windows', [False, True])
def test_temporary_redirect_kills_process_on_output_error(
    monkeypatch: pytest.MonkeyPatch,
    error: BaseException,
    windows: bool,
) -> None:
    if os.name == 'nt' and not windows:
        pytest.skip('POSIX shell process groups')
    monkeypatch.setattr(io_commands, 'WIN', windows)
    killpg = Mock()
    monkeypatch.setattr(io_commands.os, 'killpg', killpg, raising=False)
    process = Mock(pid=12345)
    process.poll.return_value = None
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    previous_pipe = dict(io_commands.PIPE_ONCE)
    with pytest.raises(type(error)) as raised:
        with io_commands.temporary_redirect('cat', None, None, None):
            raise error
    assert raised.value is error
    if windows:
        process.kill.assert_called_once_with()
        killpg.assert_not_called()
    else:
        killpg.assert_called_once_with(process.pid, signal.SIGKILL)
        process.kill.assert_not_called()
    process.communicate.assert_called_once_with(timeout=2)
    assert io_commands.PIPE_ONCE == previous_pipe


@pytest.mark.skipif(os.name == 'nt', reason='POSIX shell process groups')
@pytest.mark.parametrize('shell_exits_first', [False, True])
@pytest.mark.parametrize('error', [ValueError('format failed'), KeyboardInterrupt()])
def test_temporary_redirect_abort_stops_pipeline_children(
    tmp_path: Path,
    shell_exits_first: bool,
    error: BaseException,
) -> None:
    started = tmp_path / 'started'
    finished = tmp_path / 'finished'
    child = f'printf ready > {shlex.quote(str(started))}; sleep 2; printf late > {shlex.quote(str(finished))}'
    command = f'({child}) &' if shell_exits_first else f'({child}) | cat'
    process = None
    try:
        with pytest.raises(type(error)) as raised:
            with io_commands.temporary_redirect(command, None, None, None):
                process = io_commands.PIPE_ONCE['process']
                deadline = monotonic() + 5
                while not started.exists() and monotonic() < deadline:
                    sleep(0.01)
                assert started.exists(), 'Child did not start'
                if shell_exits_first:
                    assert process.wait(timeout=5) == 0
                raise error
        assert raised.value is error
        assert process.poll() is not None
        sleep(2.1)
        assert not finished.exists(), 'Child continued executing after abort'
        assert not io_commands.is_redirected()
    finally:
        if process is not None:
            process.communicate(timeout=5)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX shell process groups')
def test_kill_pipe_process_tolerates_already_exited_group(monkeypatch: pytest.MonkeyPatch) -> None:
    killpg = Mock(side_effect=ProcessLookupError())
    monkeypatch.setattr(io_commands.os, 'killpg', killpg, raising=False)
    process = Mock(pid=12345)
    io_commands._kill_pipe_process(process, process_group=True)
    killpg.assert_called_once_with(12345, signal.SIGKILL)
    process.kill.assert_not_called()


@pytest.mark.skipif(os.name == 'nt', reason='POSIX shell process groups')
@pytest.mark.parametrize('returncode', [0, -9])
def test_temporary_redirect_timeout_kills_group(monkeypatch: pytest.MonkeyPatch, returncode: int) -> None:
    monkeypatch.setattr(io_commands, 'WIN', False)
    process = Mock(pid=12345, returncode=returncode)
    process.communicate.side_effect = [subprocess.TimeoutExpired('pipeline', 60), ('', '')]
    popen = Mock(return_value=process)
    monkeypatch.setattr(io_commands.subprocess, 'Popen', popen)
    killpg = Mock()
    monkeypatch.setattr(io_commands.os, 'killpg', killpg, raising=False)

    with pytest.raises(OSError, match='process timed out after 60 seconds'):
        with io_commands.temporary_redirect('cat | cat', None, None, None):
            io_commands.write_pipe_once('row')

    assert popen.call_args.kwargs['start_new_session'] is True
    killpg.assert_called_once_with(process.pid, signal.SIGKILL)
    process.communicate.assert_called_with(timeout=2)
    process.kill.assert_not_called()
    assert not io_commands.is_redirected()


@pytest.mark.parametrize('stdout', ['', 'partial output'])
@pytest.mark.parametrize('mode', ['w', 'a'])
@pytest.mark.parametrize('existing', [False, True])
@pytest.mark.parametrize('force', [False, True])
def test_timed_out_pipe_does_not_publish_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stdout: str, mode: str, existing: bool, force: bool
) -> None:
    process = FakeProcess(stdout=stdout, stderr='diagnostic\n', returncode=0, raise_timeout=True)
    destination = tmp_path / 'output.csv'
    if existing:
        destination.write_text('existing data\n')
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)
    secho = Mock()
    monkeypatch.setattr(io_commands.click, 'secho', secho)
    io_commands.PIPE_ONCE.update(process=process, stdin=['row'], stdout_file=str(destination), stdout_mode=mode)

    with pytest.raises(OSError, match='process timed out after 60 seconds'):
        io_commands.flush_pipe_once_if_written('post {}', force=force)

    assert process.killed
    if existing:
        assert destination.read_text() == 'existing data\n'
    else:
        assert not destination.exists()
    hook.assert_not_called()
    secho.assert_called_once_with('diagnostic', err=True, fg='red')
    assert io_commands.PIPE_ONCE == {'process': None, 'stdin': [], 'stdout_file': None, 'stdout_mode': None, 'process_group': False}


def test_temporary_redirect_closes_streams_after_cleanup_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands, 'WIN', True)
    process = Mock()
    process.poll.return_value = None
    process.communicate.side_effect = subprocess.TimeoutExpired('cat', 2)
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    with pytest.raises(ValueError, match='format failed'):
        with io_commands.temporary_redirect('cat', None, None, None):
            raise ValueError('format failed')
    for stream in (process.stdin, process.stdout, process.stderr):
        stream.close.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=2)


def test_temporary_redirect_preserves_output_error_when_cleanup_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands, 'WIN', True)
    process = Mock()
    process.kill.side_effect = OSError('cleanup failed')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    with pytest.raises(ValueError, match='format failed'):
        with io_commands.temporary_redirect('cat', None, None, None):
            raise ValueError('format failed')
    assert io_commands.PIPE_ONCE['process'] is None


def test_temporary_redirect_restores_pending_redirects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    previous_once = Mock()
    monkeypatch.setattr(io_commands, 'once_file', previous_once)
    monkeypatch.setattr(io_commands, 'written_to_once_file', True)
    previous_process = Mock()
    monkeypatch.setitem(io_commands.PIPE_ONCE, 'process', previous_process)
    previous = dict(io_commands.PIPE_ONCE)
    with io_commands.temporary_redirect(None, '>', str(tmp_path / 'out.csv'), None):
        assert io_commands.once_file is not previous_once
    assert io_commands.once_file is previous_once
    assert io_commands.written_to_once_file is True
    assert io_commands.PIPE_ONCE == previous
    previous_once.close.assert_not_called()
    previous_process.kill.assert_not_called()


@pytest.mark.parametrize('pipe', [False, True])
def test_temporary_redirect_cleans_up_after_post_hook_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pipe: bool) -> None:
    monkeypatch.setattr(io_commands, '_kill_pipe_process', Mock())
    process = Mock(returncode=0)
    process.poll.return_value = 0
    process.communicate.return_value = (b'row', b'')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', Mock(side_effect=OSError('hook failed')))
    with pytest.raises(OSError, match='hook failed'):
        with io_commands.temporary_redirect('cat' if pipe else None, '>', str(tmp_path / 'out.csv'), 'post {}'):
            pass
    assert not io_commands.is_redirected()


def test_temporary_redirect_restores_state_on_process_start_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(side_effect=OSError('cannot start')))
    previous = dict(io_commands.PIPE_ONCE)
    with pytest.raises(OSError, match='cannot start'):
        with io_commands.temporary_redirect('cat', '>', 'out.csv', None):
            pytest.fail('Must not enter context')
    assert io_commands.PIPE_ONCE == previous


def test_set_redirect_routes_to_pipe_once_and_once(monkeypatch) -> None:
    pipe_calls: list[str] = []
    once_calls: list[tuple[str, str]] = []

    def fake_set_pipe_once(arg: str, *, start_new_session: bool = False) -> list[tuple[str]]:
        assert not start_new_session
        pipe_calls.append(arg)
        return [('pipe',)]

    def fake_set_once(filename: str, mode: str) -> list[tuple[str]]:
        once_calls.append((filename, mode))
        return [('once',)]

    monkeypatch.setattr(io_commands, 'set_pipe_once', fake_set_pipe_once)
    monkeypatch.setattr(io_commands, '_set_once_file', fake_set_once)

    io_commands.PIPE_ONCE['stdout_file'] = None
    io_commands.PIPE_ONCE['stdout_mode'] = None
    result = io_commands.set_redirect('cat', '>', 'out.txt')
    assert result == [('pipe',)]
    assert pipe_calls == ['cat']
    assert io_commands.PIPE_ONCE['stdout_file'] == 'out.txt'
    assert io_commands.PIPE_ONCE['stdout_mode'] == 'w'

    assert io_commands.set_redirect(None, '>', 'other.txt') == [('once',)]
    assert io_commands.set_redirect(None, None, 'append.txt') == [('once',)]
    assert once_calls == [('other.txt', 'w'), ('append.txt', 'a')]


@pytest.mark.parametrize('quote', ['"', "'"])
@pytest.mark.parametrize(('operator', 'expected'), [('>>', 'existing\nnew\n'), ('>', 'new\n')])
def test_file_redirect_treats_option_like_filename_literally(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, quote: str, operator: str, expected: str
) -> None:
    monkeypatch.chdir(tmp_path)
    intended = tmp_path / '-o out.csv'
    intended.write_text('existing\n')
    unrelated = tmp_path / 'out.csv'
    unrelated.write_text('untouched\n')
    redirect = parse_shell_redirect(f'${operator} {quote}-o out.csv{quote}')

    with io_commands.temporary_redirect(redirect.command, redirect.file_operator, redirect.filename, None):
        io_commands.write_once('new')

    assert intended.read_text() == expected
    assert unrelated.read_text() == 'untouched\n'


@pytest.mark.parametrize('filename', [None, ''])
def test_file_redirect_requires_filename(filename: str | None) -> None:
    with pytest.raises(TypeError, match='You must provide a filename'):
        io_commands.set_redirect(None, '>', filename)


def test_execute_favorite_query_list_missing_and_bad_args(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries({'demo': 'select $1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    listed = SQLResult(status='listed')
    monkeypatch.setattr(io_commands, 'list_favorite_queries', lambda: [listed])
    assert list(io_commands.execute_favorite_query(FakeCursor(), '')) == [listed]

    missing = list(io_commands.execute_favorite_query(FakeCursor(), 'unknown'))
    assert missing[0].status == 'No favorite query: unknown'
    assert missing[0].is_error

    bad_args = list(io_commands.execute_favorite_query(FakeCursor(), 'demo'))
    assert bad_args[0].status == 'missing substitution for $1 in query:\n  select $1'
    assert bad_args[0].is_error


@pytest.mark.parametrize('arg', ['', 'help', 'HELP', 'unknown', 'list extra'])
def test_favorite_command_shows_help_for_non_list_forms(monkeypatch, arg: str) -> None:
    favorite_queries = FakeFavoriteQueries({'demo': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert io_commands.favorite(arg=arg) == [SQLResult(preamble=io_commands.FAVORITE_COMMAND_HELP)]
    assert io_commands.FAVORITE_COMMAND_HELP != favorite_queries.usage


@pytest.mark.parametrize('arg', ['list', 'LIST'])
def test_favorite_command_delegates_list(monkeypatch, arg: str) -> None:
    listed = SQLResult(status='listed')
    include_usage_values: list[bool] = []

    def list_favorite_queries(include_usage: bool = True) -> list[SQLResult]:
        include_usage_values.append(include_usage)
        return [listed]

    monkeypatch.setattr(io_commands, 'list_favorite_queries', list_favorite_queries)

    assert io_commands.favorite(arg=arg) == [listed]
    assert include_usage_values == [False]


def test_favorite_list_empty_does_not_show_legacy_help(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    result = io_commands.favorite(arg='list')[0]

    assert result.status == '\nNo favorite queries found.'
    assert favorite_queries.usage not in result.status


@pytest.mark.parametrize('command', ['/favorite reload', r'\favorite RELOAD'])
def test_favorite_reload_command(monkeypatch, command: str) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert mycli.packages.special_commands.execute(FakeCursor(), command) == [SQLResult(status='Favorite queries reloaded.')]
    assert favorite_queries.reload_calls == 1


def test_favorite_reload_command_reports_errors(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries()

    def fail_reload() -> None:
        raise FavoriteQueryReloadError('unable to read user configuration file')

    favorite_queries.reload = fail_reload
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert io_commands.favorite(arg='reload') == [
        SQLResult(status='Error: Unable to reload favorite queries: unable to read user configuration file.')
    ]


def test_favorite_reload_command_rejects_arguments() -> None:
    assert io_commands.favorite(arg='reload extra') == [SQLResult(status='Syntax: /favorite reload.')]


def test_favorite_help_documents_reload() -> None:
    assert '> /favorite reload' in io_commands.FAVORITE_COMMAND_HELP


@pytest.mark.parametrize(
    'command',
    [
        '/favorite run report value --user=henry',
        r'\favorite RUN report value --user=henry',
    ],
)
def test_favorite_run_command_executes_with_arguments(monkeypatch, command: str) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select $1; select {{ kv.user }}'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    cursor = FakeCursor()

    results = list(mycli.packages.special_commands.execute(cursor, command))

    assert [result.preamble for result in results] == ['> select value', '> select henry']
    assert cursor.executed == ['select value', 'select henry']


def test_favorite_command_delegates_run_lazily(monkeypatch) -> None:
    cursor = FakeCursor()
    calls: list[tuple[FakeCursor, str]] = []

    def execute(cur: FakeCursor, arg: str):
        calls.append((cur, arg))
        yield SQLResult(status='ran')

    monkeypatch.setattr(io_commands, 'execute_favorite_query', execute)

    results = io_commands.favorite(cur=cursor, arg='run report positional --user=henry')

    assert calls == []
    assert list(results) == [SQLResult(status='ran')]
    assert calls == [(cursor, 'report positional --user=henry')]


def test_favorite_command_reports_run_usage() -> None:
    assert io_commands.favorite(arg='run') == [SQLResult(status='Syntax: /favorite run <name> [args..] [--key=value].')]


@pytest.mark.parametrize(
    'command',
    [
        '/favorite eval report value --user=henry',
        r'\favorite EVAL report value --user=henry',
    ],
)
def test_favorite_eval_command_expands_without_execution(monkeypatch, command: str) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select $1; select {{ kv.user }}'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    cursor = FakeCursor()

    assert mycli.packages.special_commands.execute(cursor, command) == [
        SQLResult(
            status='Error: /favorite eval is only available in the interactive REPL.',
            command={'name': 'set_buffer', 'text': 'select value; select henry;'},
        )
    ]
    assert cursor.executed == []


def test_favorite_command_reports_eval_usage() -> None:
    assert io_commands.favorite(arg='eval') == [SQLResult(status='Syntax: /favorite eval <name> [args..] [--key=value].')]


@pytest.mark.parametrize(
    ('query', 'delimiter', 'expected'),
    [
        ('select 1', ';', 'select 1;'),
        ('select 1;', ';', 'select 1;'),
        ('select 1\\G', ';', 'select 1\\G'),
        ('select 1\\g', ';', 'select 1\\g'),
        ('select 1\\x', ';', 'select 1\\x'),
        ('select 1   ', ';', 'select 1;'),
        ('select 1//', '//', 'select 1//'),
        ('select 1;', '//', 'select 1;//'),
        ('', ';', ';'),
    ],
)
def test_favorite_eval_uses_active_terminator(monkeypatch, query: str, delimiter: str, expected: str) -> None:
    monkeypatch.setattr(io_commands, 'get_current_delimiter', lambda: delimiter)

    assert io_commands._terminate_favorite_eval_query(query) == expected


def test_favorite_eval_termination_does_not_change_shared_expansion(monkeypatch) -> None:
    monkeypatch.setattr(
        io_commands.FavoriteQueries,
        'instance',
        FakeFavoriteQueries({'report': 'select 1'}),
        raising=False,
    )

    assert io_commands.expand_favorite_query('report') == ('select 1', None)
    assert io_commands.favorite(arg='eval report')[0].command == {'name': 'set_buffer', 'text': 'select 1;'}


@pytest.mark.parametrize('arg', ['save report select 1; select 2', 'SAVE report select 1; select 2'])
def test_favorite_command_saves_query(monkeypatch, arg: str) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert io_commands.favorite(arg=arg) == [SQLResult(status='Saved.')]
    assert favorite_queries.saved == [('report', 'select 1; select 2')]


@pytest.mark.parametrize('command', ['/favorite save report select 1', r'\favorite SAVE report select 1'])
def test_favorite_save_command_is_registered(monkeypatch, command: str) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert mycli.packages.special_commands.execute(None, command) == [SQLResult(status='Saved.')]
    assert favorite_queries.saved == [('report', 'select 1')]


@pytest.mark.parametrize('command', ['/fs', r'\fs', '/favorite save'])
@pytest.mark.parametrize('separator', ['\n', '\t', ' \n', '\n\n  '])
def test_favorite_save_command_accepts_query_on_next_line(monkeypatch, command: str, separator: str) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    query = 'select *\nfrom t'

    results = mycli.packages.special_commands.execute(None, f'{command} report{separator}{query}')

    assert results == [SQLResult(status='Saved.')]
    assert favorite_queries.saved == [('report', query)]


@pytest.mark.parametrize('arg', ['save', 'save report'])
def test_favorite_command_reports_save_usage(monkeypatch, arg: str) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    usage = 'Syntax: /favorite save <name> <query>.'

    result = io_commands.favorite(arg=arg)[0]

    if arg == 'save':
        assert result.status == usage
    else:
        assert result.status == usage + ' Err: Both name and query are required.'


@pytest.mark.parametrize('command', ['/favorite edit report', r'\favorite EDIT report'])
def test_favorite_edit_command_edits_and_saves_query(monkeypatch, command: str) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    edit_calls: list[tuple[str, str]] = []

    def edit(query: str, extension: str) -> str:
        edit_calls.append((query, extension))
        return 'select 2\n'

    monkeypatch.setattr(io_commands.click, 'edit', edit)

    assert mycli.packages.special_commands.execute(None, command) == [SQLResult(status='report: Edited.')]
    assert edit_calls == [('select 1', '.sql')]
    assert favorite_queries.saved == [('report', 'select 2\n')]


def test_favorite_edit_command_reports_missing_and_unknown_names(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    edit_calls: list[str] = []
    monkeypatch.setattr(io_commands.click, 'edit', lambda query, extension: edit_calls.append(query))

    assert io_commands.favorite(arg='edit') == [SQLResult(status='Syntax: /favorite edit <name>.')]
    assert io_commands.favorite(arg='edit unknown') == [SQLResult(status='No favorite query: unknown')]
    assert edit_calls == []
    assert favorite_queries.saved == []


@pytest.mark.parametrize(
    ('edited_query', 'expected_status'),
    [
        (None, 'report: Not Changed.'),
        ('', 'report: Edited.'),
    ],
)
def test_favorite_edit_command_handles_unchanged_and_empty_queries(
    monkeypatch,
    edited_query: str | None,
    expected_status: str,
) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    monkeypatch.setattr(io_commands.click, 'edit', lambda query, extension: edited_query)

    assert io_commands.favorite(arg='edit report') == [SQLResult(status=expected_status)]
    assert favorite_queries.saved == ([] if edited_query is None else [('report', '')])


@pytest.mark.parametrize(
    ('error', 'expected_status'),
    [
        (KeyboardInterrupt(), 'report: Edit Cancelled.'),
        (io_commands.click.ClickException('editor failed'), 'Unable to edit favorite "report": editor failed'),
        (OSError('editor unavailable'), 'Unable to edit favorite "report": editor unavailable'),
    ],
)
def test_favorite_edit_command_reports_editor_errors(monkeypatch, error: BaseException, expected_status: str) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    def edit(query: str, extension: str) -> str:
        raise error

    monkeypatch.setattr(io_commands.click, 'edit', edit)

    assert io_commands.favorite(arg='edit report') == [SQLResult(status=expected_status)]
    assert favorite_queries.saved == []


def test_favorite_edit_command_reports_save_error(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    monkeypatch.setattr(io_commands.click, 'edit', lambda query, extension: 'select 2\n')

    def save(name: str, query: str) -> None:
        raise OSError('write failed')

    monkeypatch.setattr(favorite_queries, 'save', save)

    assert io_commands.favorite(arg='edit report') == [SQLResult(status='Unable to edit favorite "report": write failed')]


def test_favorite_edit_command_checks_config_file_before_editing(monkeypatch, tmp_path: Path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\nreport = select id\n  from orders\n', encoding='utf-8')
    favorite_queries = io_commands.FavoriteQueries({'favorite_queries': {'report': 'select id'}}, str(config_file))
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    edit_calls: list[str] = []
    monkeypatch.setattr(io_commands.click, 'edit', lambda query, extension: edit_calls.append(query))

    [result] = io_commands.favorite(arg='edit report')

    assert result.status is not None
    assert 'Unable to parse line 3' in str(result.status)
    assert edit_calls == []


def test_favorite_edit_command_creates_local_override_for_shared_query(monkeypatch, tmp_path: Path) -> None:
    shared_file = tmp_path / 'shared-myclirc'
    shared_contents = '[favorite_queries]\nreport = select 1\n'
    shared_file.write_text(shared_contents, encoding='utf-8')
    config_file = tmp_path / 'myclirc'
    config_file.write_text('# User config.\n', encoding='utf-8')
    favorite_queries = io_commands.FavoriteQueries.from_config(
        io_commands.ConfigObj(),
        str(config_file),
        str(shared_file),
    )
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    monkeypatch.setattr(io_commands.click, 'edit', lambda query, extension: 'select 2\n')

    assert io_commands.favorite(arg='edit report') == [SQLResult(status='report: Edited.')]
    assert shared_file.read_text(encoding='utf-8') == shared_contents
    assert "report = '''select 2'''" in config_file.read_text(encoding='utf-8')
    assert favorite_queries.get('report') == 'select 2'


@pytest.mark.parametrize('arg', ['delete report', 'DELETE report'])
def test_favorite_command_deletes_query(monkeypatch, arg: str) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert io_commands.favorite(arg=arg) == [SQLResult(status='report: Deleted.')]
    assert favorite_queries.deleted == ['report']


@pytest.mark.parametrize('command', ['/favorite delete report', r'\favorite DELETE report'])
def test_favorite_delete_command_is_registered(monkeypatch, command: str) -> None:
    favorite_queries = FakeFavoriteQueries({'report': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    assert mycli.packages.special_commands.execute(None, command) == [SQLResult(status='report: Deleted.')]
    assert favorite_queries.deleted == ['report']


def test_favorite_command_reports_delete_usage(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    usage = 'Syntax: /favorite delete <name>.'

    assert io_commands.favorite(arg='delete') == [SQLResult(status=usage)]
    assert favorite_queries.deleted == []


def test_execute_favorite_query_special_and_plain_sql(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries({'combo': 'help demo; select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    monkeypatch.setattr(io_commands, 'SPECIAL_COMMANDS', {'help': object()})
    monkeypatch.setattr(io_commands, 'special_execute', lambda cur, sql: [SQLResult(status=f'ran {sql}')])

    cursor = FakeCursor({'select 1': None})
    results = list(io_commands.execute_favorite_query(cursor, 'combo'))

    assert results[0].status == 'ran help demo'
    assert results[0].preamble == '> help demo'
    assert results[1].preamble == '> select 1'
    assert results[1].header is None
    assert cursor.executed == ['select 1']


@pytest.mark.parametrize('outer_expanded', [False, True])
def test_execute_favorite_query_applies_terminators_per_statement(monkeypatch, outer_expanded: bool) -> None:
    query = r'select 1\G; select 2 \g; select 3\x; select 4'
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'mixed': query}), raising=False)
    io_commands.set_expanded_output(outer_expanded)
    io_commands.set_forced_horizontal_output(False)
    io_commands.set_explorer_output(False)

    cursor = FakeCursor({'select 1': [('a',)], 'select 2': [('b',)], 'select 3': [('c',)], 'select 4': [('d',)]})
    output_modes = []
    try:
        for _result in io_commands.execute_favorite_query(cursor, 'mixed'):
            output_modes.append((io_commands.is_expanded_output(), io_commands.forced_horizontal(), io_commands.is_explorer_output()))
    finally:
        io_commands.set_expanded_output(False)
        io_commands.set_forced_horizontal_output(False)
        io_commands.set_explorer_output(False)

    assert cursor.executed == ['select 1', 'select 2', 'select 3', 'select 4']
    assert output_modes == [
        (True, False, False),
        (False, True, False),
        (False, False, True),
        (outer_expanded, False, False),
    ]


def test_execute_favorite_query_recognizes_use_after_comment(monkeypatch: pytest.MonkeyPatch) -> None:
    favorite_queries = FakeFavoriteQueries({'switch': '/* c */ USE foo; /* c */ select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    monkeypatch.setattr(io_commands, 'SPECIAL_COMMANDS', {'use': object()})
    monkeypatch.setattr(io_commands, 'special_execute', lambda cur, sql: [SQLResult(status=f'ran {sql}')])

    cursor = FakeCursor({'/* c */ select 1': None})
    results = list(io_commands.execute_favorite_query(cursor, 'switch'))

    assert results[0].status == 'ran use foo'
    assert results[0].preamble == '> /* c */ USE foo'
    assert cursor.executed == ['/* c */ select 1']


@pytest.mark.parametrize(
    'query',
    [
        '/f other',
        r'select 1; \f other $1;',
        'select 1; /f+ other; select 2',
        '/favorite run other',
        r'\Favorite  RUN other',
        '/f unknown',
        '/f outer x',
    ],
)
def test_execute_favorite_query_does_not_run_another_favorite_query(monkeypatch, query: str) -> None:
    favorite_queries = FakeFavoriteQueries({'outer': query, 'other': 'delete from t'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)
    cursor = FakeCursor()
    arg = 'outer x' if '$1' in query else 'outer'

    with pytest.raises(ValueError, match='A favorite query cannot run another favorite query.'):
        list(io_commands.execute_favorite_query(cursor, arg))

    assert cursor.executed == []


def test_execute_favorite_query_can_list_favorite_queries(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries({'names': r'/favorite list; /f; /f \G ;'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    results = list(io_commands.execute_favorite_query(FakeCursor(), 'names'))

    assert [result.header for result in results] == [['Name', 'Query']] * 3


@pytest.mark.parametrize(
    ('show_query', 'expected_preamble'),
    [
        (True, '> /system ls\nfile.txt\n'),
        (False, 'file.txt\n'),
    ],
)
def test_execute_favorite_query_keeps_special_command_output(monkeypatch, show_query: bool, expected_preamble: str) -> None:
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'files': '/system ls'}), raising=False)
    monkeypatch.setattr(io_commands, 'SHOW_FAVORITE_QUERY', show_query)
    monkeypatch.setattr(io_commands.subprocess, 'Popen', lambda *_args, **_kwargs: FakeProcess(stdout=b'file.txt\n'))

    results = list(io_commands.execute_favorite_query(FakeCursor(), 'files'))

    assert [result.preamble for result in results] == [expected_preamble]


@pytest.mark.parametrize(
    ('show_query', 'expected_preamble'),
    [
        (True, '> /watch 1 select 1'),
        (False, None),
    ],
)
def test_execute_favorite_query_does_not_repeat_watched_query(monkeypatch, show_query: bool, expected_preamble: str | None) -> None:
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'poll': '/watch 1 select 1'}), raising=False)
    monkeypatch.setattr(io_commands, 'SHOW_FAVORITE_QUERY', show_query)

    result = next(io_commands.execute_favorite_query(FakeCursor({'select 1': [('1',)]}), 'poll'))

    assert result.preamble == expected_preamble


def test_execute_favorite_query_returns_header_for_result_sets(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'rows': 'select 2'}), raising=False)

    cursor = FakeCursor({'select 2': [('col',)]})
    results = list(io_commands.execute_favorite_query(cursor, 'rows'))

    assert results[0].preamble == '> select 2'
    assert results[0].query == 'select 2'
    assert results[0].header == ['col']
    assert results[0].rows is cursor


def test_execute_favorite_query_returns_all_result_sets_of_a_procedure(monkeypatch) -> None:
    favorite_queries = FakeFavoriteQueries({'proc': 'call p(); select c'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', favorite_queries, raising=False)

    results = list(io_commands.execute_favorite_query(ProcedureCursor(), 'proc'))

    assert [(result.preamble, result.header) for result in results] == [
        ('> call p()', ['a']),
        (None, ['b']),
        ('> select c', ['c']),
    ]


@pytest.mark.parametrize(
    ('arg_str', 'expected_positional', 'expected_template_values'),
    (
        ('', [], {}),
        ('first second', ['first', 'second'], {}),
        ('--user=henry', [], {'user': 'henry'}),
        ('--user "Henry Ford"', [], {'user': 'Henry Ford'}),
        ('--empty=', [], {'empty': ''}),
        ('--start-date 2026-08-01', [], {'start-date': '2026-08-01'}),
        (
            '--start-date=one --start_date=two',
            [],
            {'start-date': 'one', 'start_date': 'two'},
        ),
        (
            'first --user=henry second -- --literal --other=value',
            ['first', 'second', '--literal', '--other=value'],
            {'user': 'henry'},
        ),
    ),
)
def test_parse_favorite_query_args(
    arg_str: str,
    expected_positional: list[str],
    expected_template_values: dict[str, str],
) -> None:
    assert io_commands.parse_favorite_query_args(arg_str) == (expected_positional, expected_template_values)


@pytest.mark.parametrize(
    ('arg_str', 'message'),
    (
        ('--user', 'option --user requires a value'),
        ('--user --other=value', 'option --user requires a value'),
        ('--=value', 'invalid template variable name: --=value'),
        ('--1name=value', 'invalid template variable name: 1name'),
        ('--start-date=one --start-date=two', 'duplicate template variable: start-date'),
    ),
)
def test_parse_favorite_query_args_rejects_invalid_options(arg_str: str, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        io_commands.parse_favorite_query_args(arg_str)


def test_parse_favorite_query_args_rejects_malformed_quoting() -> None:
    with pytest.raises(ValueError, match='No closing quotation'):
        io_commands.parse_favorite_query_args('--user="henry')


def test_render_favorite_query_supports_jinja_features_and_missing_values() -> None:
    query = '{% for item in kv.item_list.split(",") %}{{ item|upper }} {% endfor %}{% if kv.enabled %}enabled{% endif %} {{ kv.missing }}'

    assert io_commands.render_favorite_query(query, {'item_list': 'one,two', 'enabled': 'yes'}) == 'ONE TWO enabled '


def test_find_favorite_query_template_keys_excludes_jinja_locals_and_globals() -> None:
    query = '{% set local = kv.user %}{% for item in range(kv.limit|int) %}{{ local }} {{ item }}{% endfor %}'

    assert find_favorite_query_template_keys(query) == {'user', 'limit'}


def test_find_favorite_query_template_keys_supports_dictionary_access_forms() -> None:
    query = "{{ kv.range }} {{ kv['dict'] }} {{ kv.get('namespace') }} {{ range(2) }} {{ kv.items() }}"

    assert find_favorite_query_template_keys(query) == {'range', 'dict', 'namespace'}
    assert (
        io_commands.render_favorite_query(
            "{{ kv.range }} {{ kv['dict'] }} {{ kv.get('namespace') }}",
            {'range': 'one', 'dict': 'two', 'namespace': 'three'},
        )
        == 'one two three'
    )


@pytest.mark.parametrize(
    ('query', 'expected_keys'),
    (
        ('{{ kv }}', set()),
        ('{% for key, value in kv.items() %}{{ key }}={{ value }} {% endfor %}', set()),
        ('{% set values = kv %}{{ values.user }}', set()),
        ('{{ kv[kv.which] }}', {'which'}),
        ('{{ kv.get(kv.which) }}', {'which'}),
    ),
)
def test_analyze_favorite_query_template_detects_dynamic_access(query: str, expected_keys: set[str]) -> None:
    assert analyze_favorite_query_template(query) == (expected_keys, True)


def test_render_favorite_query_rejects_unused_values() -> None:
    with pytest.raises(io_commands.FavoriteQueryArgumentError, match='unused template variable: extra, unused'):
        io_commands.render_favorite_query('select {{ kv.used }}', {'used': '1', 'unused': '2', 'extra': '3'})


@pytest.mark.parametrize(
    ('query', 'template_values', 'expected'),
    (
        ('{{ kv.user }} {{ kv }}', {'user': 'henry', 'extra': 'value'}, "henry {'user': 'henry', 'extra': 'value'}"),
        (
            '{% for key, value in kv.items()|sort %}{{ key }}={{ value }} {% endfor %}',
            {'user': 'henry', 'role': 'admin'},
            'role=admin user=henry ',
        ),
        ('{% set values = kv %}{{ values.user }}', {'user': 'henry'}, 'henry'),
        ('{{ kv[kv.which] }}', {'which': 'user', 'user': 'henry'}, 'henry'),
        ('{{ kv.get(kv.which) }}', {'which': 'user', 'user': 'henry'}, 'henry'),
    ),
)
def test_render_favorite_query_allows_dynamic_template_values(
    query: str,
    template_values: dict[str, str],
    expected: str,
) -> None:
    assert io_commands.render_favorite_query(query, template_values) == expected


def test_render_favorite_query_uses_sandbox() -> None:
    with pytest.raises(TemplateError, match='unsafe'):
        io_commands.render_favorite_query("{{ ''.__class__.__mro__ }}", {})


def test_execute_favorite_query_renders_named_and_positional_values(monkeypatch) -> None:
    query = """select '$1', '{{ kv.user }}', '{{ kv["start-date"] }}', '{{ kv.literal }}'"""
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'report': query}), raising=False)
    cursor = FakeCursor()

    results = list(
        io_commands.execute_favorite_query(
            cursor,
            "report positional --user=henry --start-date 2026-08-01 --literal='$1'",
        )
    )

    expected_query = "select 'positional', 'henry', '2026-08-01', '$1'"
    assert cursor.executed == [expected_query]
    assert results[0].preamble == f'> {expected_query}'


def test_execute_favorite_query_does_not_render_runtime_values_as_jinja(monkeypatch) -> None:
    query = "select '$1', '{{ kv.literal }}'"
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'report': query}), raising=False)
    cursor = FakeCursor()

    results = list(io_commands.execute_favorite_query(cursor, "report '{{ 2 * 3 }}' --literal='$1'"))

    expected_query = "select '{{ 2 * 3 }}', '$1'"
    assert cursor.executed == [expected_query]
    assert results[0].preamble == f'> {expected_query}'


@pytest.mark.parametrize(
    ('query', 'arg', 'status_prefix'),
    (
        ('select {{ kv.user }}', 'report --user', 'Invalid favorite query arguments:'),
        ('select {{ kv.user }}', 'report --unused=value', 'Invalid favorite query arguments:'),
        ('select {{', 'report', 'Favorite query template error:'),
        ("select {{ ''.__class__.__mro__ }}", 'report', 'Favorite query template error:'),
        ('select {{ range(10**100) }}', 'report', 'Favorite query template error:'),
        ('select {{ range(1, 2, 0) }}', 'report', 'Favorite query template error:'),
        ('select {{ kv.user + 1 }}', 'report --user=2', 'Favorite query template error:'),
    ),
)
def test_execute_favorite_query_reports_template_argument_errors_without_execution(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    arg: str,
    status_prefix: str,
) -> None:
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries({'report': query}), raising=False)
    cursor = FakeCursor()

    results = list(io_commands.execute_favorite_query(cursor, arg))
    expanded_query, expansion_error = io_commands.expand_favorite_query(arg)

    assert results[0].status is not None
    assert results[0].status.startswith(status_prefix)
    assert expanded_query is None
    assert expansion_error == results[0].status
    assert cursor.executed == []


@pytest.mark.parametrize(
    ('query', 'arg'),
    [
        (None, 'unknown'),
        ('select $1', 'report'),
        ('select 1', 'report "'),
    ],
)
def test_favorite_eval_errors_match_execution(monkeypatch, query: str | None, arg: str) -> None:
    queries = {} if query is None else {'report': query}
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', FakeFavoriteQueries(queries), raising=False)

    execution_result = next(io_commands.execute_favorite_query(FakeCursor(), arg))
    eval_result = io_commands.favorite(arg=f'eval {arg}')[0]

    assert eval_result.status == execution_result.status
    assert eval_result.command is None


def test_subst_favorite_query_args_with_two_digit_parameters() -> None:
    query = 'select ' + ', '.join(f'${i}' for i in range(1, 12))
    args = [f'v{i}' for i in range(1, 12)]
    assert io_commands.subst_favorite_query_args(query, args) == [
        'select ' + ', '.join(args),
        None,
    ]
    assert io_commands.subst_favorite_query_args('select $1, $10', ['x']) == [
        None,
        'missing substitution for $10 in query:\n  select x, $10',
    ]
    assert io_commands.subst_favorite_query_args('select $10', ['x']) == [
        None,
        'query does not have substitution parameter $1:\n  select $10',
    ]


def test_list_substitute_save_delete_and_redirect_state(tmp_path: Path, monkeypatch) -> None:
    empty_favorites = FakeFavoriteQueries()
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', empty_favorites, raising=False)
    empty_result = io_commands.list_favorite_queries()[0]
    assert empty_result.header == ['Name', 'Query']
    assert empty_result.rows == []
    assert empty_result.status == '\nNo favorite queries found.' + empty_favorites.usage

    populated_favorites = FakeFavoriteQueries({'demo': 'select 1'})
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', populated_favorites, raising=False)
    rows_result = io_commands.list_favorite_queries()[0]
    assert rows_result.rows == [('demo', 'select 1')]
    assert rows_result.status == ''

    assert io_commands.subst_favorite_query_args('select $1', ['x']) == ['select x', None]
    assert io_commands.subst_favorite_query_args('select $1, $2', ['$2', 'second']) == ['select $2, second', None]
    assert io_commands.subst_favorite_query_args('select 1', ['x']) == [None, 'query does not have substitution parameter $1:\n  select 1']
    assert io_commands.subst_favorite_query_args('select $1, $2', ['x']) == [None, 'missing substitution for $2 in query:\n  select x, $2']

    assert io_commands.save_favorite_query('', cur=None)[0].status == 'Syntax: /fs name query.\n\n' + populated_favorites.usage
    assert io_commands.save_favorite_query('onlyname', cur=None)[0].status == (
        'Syntax: /fs name query.\n\n' + populated_favorites.usage + ' Err: Both name and query are required.'
    )
    assert io_commands.save_favorite_query('saved select 2', cur=None)[0].status == 'Saved.'
    assert populated_favorites.saved == [('saved', 'select 2')]

    assert 'cannot contain a semicolon' in io_commands.save_favorite_query('q; select 1', cur=None)[0].status
    assert populated_favorites.saved == [('saved', 'select 2')]

    assert io_commands.delete_favorite_query('', cur=None)[0].status == 'Syntax: /fd name.\n\n' + populated_favorites.usage
    assert io_commands.delete_favorite_query('saved', cur=None)[0].status == 'saved: Deleted.'
    assert populated_favorites.deleted == ['saved']

    io_commands.once_file = None
    io_commands.PIPE_ONCE['process'] = None
    assert io_commands.is_redirected() is False
    redirect_file = (tmp_path / 'redirect.txt').open('w', encoding='utf-8')
    io_commands.once_file = redirect_file
    assert io_commands.is_redirected() is True
    redirect_file.close()
    io_commands.once_file = None
    io_commands.PIPE_ONCE['process'] = SimpleNamespace()
    assert io_commands.is_redirected() is True


def test_dsn_command_shows_current_connection(monkeypatch) -> None:
    monkeypatch.setattr(io_commands, 'compute_current_dsn', lambda cur: 'mysql://user@host/db')
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', FakeDsnAliases(), raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='show')[0]

    assert result.header == ['Current Connection']
    assert result.rows == [('mysql://user@host/db',)]


def test_dsn_command_shows_more_current_connection_settings(monkeypatch) -> None:
    aliases = FakeDsnAliases()
    monkeypatch.setattr(io_commands, 'compute_current_dsn', lambda cur: 'mysql://user@host/db')
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='show --more')[0]

    assert result.header == ['Current Connection']
    assert result.rows == [('mysql://user@host/db?prompt=prod%3E+',)]
    assert aliases.completed == ['mysql://user@host/db']


def test_dsn_command_lists_aliases(monkeypatch) -> None:
    aliases = FakeDsnAliases({'prod': 'mysql://prod/db'})
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='list')[0]

    assert result.status is None
    assert result.header == ['Alias', 'DSN']
    assert result.rows == [('prod', 'mysql://prod/db')]


def test_dsn_command_reports_empty_alias_list(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', FakeDsnAliases(), raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='list')[0]

    assert result.status == 'No DSN Aliases found.'
    assert result.header == ['Alias', 'DSN']
    assert result.rows == []


def test_dsn_command_saves_current_connection(monkeypatch) -> None:
    aliases = FakeDsnAliases()
    monkeypatch.setattr(io_commands, 'compute_current_dsn', lambda cur: 'mysql://user@host/db')
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='save prod')[0]

    assert result.status == 'Saved: prod'
    assert aliases.saved == [('prod', 'mysql://user@host/db')]


def test_dsn_command_saves_more_current_connection_settings(monkeypatch) -> None:
    aliases = FakeDsnAliases()
    monkeypatch.setattr(io_commands, 'compute_current_dsn', lambda cur: 'mysql://user@host/db')
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='save --more prod')[0]

    assert result.status == 'Saved: prod'
    assert aliases.completed == ['mysql://user@host/db']
    assert aliases.saved == [('prod', 'mysql://user@host/db?prompt=prod%3E+')]


@pytest.mark.parametrize('arg', ['save -prod', 'save --more -prod'])
def test_dsn_command_rejects_dash_prefixed_alias_before_computing_dsn(monkeypatch, arg: str) -> None:
    aliases = FakeDsnAliases()
    monkeypatch.setattr(
        io_commands,
        'compute_current_dsn',
        lambda cur: pytest.fail('The DSN should not be computed for an invalid alias.'),
    )
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg=arg)[0]

    assert result.status == 'Error: DSN aliases cannot start with a dash.'
    assert aliases.saved == []
    assert aliases.completed == []


def test_dsn_command_rejects_save_without_single_alias(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', FakeDsnAliases(), raising=False)

    error = 'Error: a single alias-name argument is required to save.'
    for arg in ['save', 'save --more', 'save one two', 'save one --more', 'save --unknown one', 'save --more one two']:
        assert io_commands.dsn(cur=FakeCursor(), arg=arg)[0].status == error


def test_dsn_command_edits_alias(monkeypatch) -> None:
    aliases = FakeDsnAliases({'prod': 'mysql://prod/db'})
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)
    monkeypatch.setattr(io_commands.click, 'edit', lambda dsn: '  mysql://new/db\n')

    result = io_commands.dsn(cur=FakeCursor(), arg='edit prod')[0]

    assert result.status == 'prod: Edited.'
    assert aliases.saved == [('prod', 'mysql://new/db')]


def test_dsn_command_reports_missing_edit_alias(monkeypatch) -> None:
    aliases = FakeDsnAliases()
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    assert io_commands.dsn(cur=FakeCursor(), arg='edit unknown')[0].status == 'No DSN alias: unknown'


@pytest.mark.parametrize(
    ('editor_result', 'expected_status', 'expected_saved'),
    [
        (None, 'prod: Not Changed.', []),
        ('', 'prod: Edited.', [('prod', '')]),
    ],
)
def test_dsn_command_handles_unchanged_and_empty_edits(
    monkeypatch,
    editor_result: str | None,
    expected_status: str,
    expected_saved: list[tuple[str, str]],
) -> None:
    aliases = FakeDsnAliases({'prod': 'mysql://prod/db'})
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)
    monkeypatch.setattr(io_commands.click, 'edit', lambda dsn: editor_result)

    result = io_commands.dsn(cur=FakeCursor(), arg='edit prod')[0]

    assert result.status == expected_status
    assert aliases.saved == expected_saved


@pytest.mark.parametrize(
    ('error', 'expected_status'),
    [
        (KeyboardInterrupt(), 'prod: Edit Cancelled.'),
        (OSError('editor failed'), 'Unable to edit DSN alias "prod": editor failed'),
        (io_commands.click.ClickException('editor failed'), 'Unable to edit DSN alias "prod": editor failed'),
    ],
)
def test_dsn_command_reports_edit_errors(monkeypatch, error: BaseException, expected_status: str) -> None:
    aliases = FakeDsnAliases({'prod': 'mysql://prod/db'})
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    def fail_edit(dsn: str) -> None:
        raise error

    monkeypatch.setattr(io_commands.click, 'edit', fail_edit)

    assert io_commands.dsn(cur=FakeCursor(), arg='edit prod')[0].status == expected_status
    assert aliases.saved == []


def test_dsn_command_reports_edit_save_error(monkeypatch) -> None:
    aliases = FakeDsnAliases({'prod': 'mysql://prod/db'})

    def fail_save(alias: str, dsn: str) -> str:
        raise OSError('write failed')

    aliases.save = fail_save
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)
    monkeypatch.setattr(io_commands.click, 'edit', lambda dsn: 'mysql://new/db')

    assert io_commands.dsn(cur=FakeCursor(), arg='edit prod')[0].status == 'Unable to edit DSN alias "prod": write failed'


def test_dsn_command_rejects_edit_without_single_valid_alias(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', FakeDsnAliases(), raising=False)

    error = 'Error: a single alias-name argument is required to edit.'
    assert io_commands.dsn(cur=FakeCursor(), arg='edit')[0].status == error
    assert io_commands.dsn(cur=FakeCursor(), arg='edit one two')[0].status == error
    assert io_commands.dsn(cur=FakeCursor(), arg='edit -legacy')[0].status == io_commands.INVALID_DSN_ALIAS_ERROR


def test_dsn_command_deletes_alias(monkeypatch) -> None:
    aliases = FakeDsnAliases({'prod': 'mysql://prod/db'})
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='delete prod')[0]

    assert result.status == 'Deleted: prod'
    assert aliases.deleted == ['prod']


def test_dsn_command_rejects_legacy_dash_prefixed_alias(monkeypatch) -> None:
    aliases = FakeDsnAliases({'-legacy': 'mysql://legacy/db'})
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    result = io_commands.dsn(cur=FakeCursor(), arg='delete -legacy')[0]

    assert result.status == 'Error: DSN aliases cannot start with a dash.'
    assert aliases.deleted == []


def test_dsn_command_rejects_delete_without_single_alias(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', FakeDsnAliases(), raising=False)

    assert io_commands.dsn(cur=FakeCursor(), arg='delete')[0].status == ('Error: a single alias-name argument is required to delete.')
    assert io_commands.dsn(cur=FakeCursor(), arg='delete one two')[0].status == (
        'Error: a single alias-name argument is required to delete.'
    )


def test_dsn_command_shows_usage_for_help_and_unknown_subcommands(monkeypatch) -> None:
    aliases = FakeDsnAliases()
    monkeypatch.setattr(io_commands.DsnAliases, 'instance', aliases, raising=False)

    assert io_commands.dsn(cur=FakeCursor(), arg='help')[0].preamble == aliases.usage
    assert io_commands.dsn(cur=FakeCursor(), arg='unknown')[0].preamble == aliases.usage
    assert io_commands.dsn(cur=FakeCursor(), arg='show --unknown')[0].preamble == aliases.usage
    assert io_commands.dsn(cur=FakeCursor(), arg='list --unknown')[0].preamble == aliases.usage
    assert io_commands.dsn(cur=FakeCursor(), arg='list --more')[0].preamble == aliases.usage


def test_execute_system_command_usage_parse_and_cd(monkeypatch) -> None:
    usage = 'Syntax: /system [-r] [command].\n-r denotes "raw" mode, in which output is passed through without formatting.'
    assert io_commands.execute_system_command('')[0].status == usage
    assert io_commands.execute_system_command('-r')[0].status == usage

    def raise_value_error(*_args, **_kwargs):
        raise ValueError('bad quoting')

    monkeypatch.setattr(io_commands.shlex, 'split', raise_value_error)
    assert io_commands.execute_system_command('broken')[0].status == 'Cannot parse system command: bad quoting'

    monkeypatch.setattr(io_commands.shlex, 'split', lambda arg, posix: ['cd', '/tmp'])
    monkeypatch.setattr(io_commands, 'handle_cd_command', lambda command: (False, 'cd failed'))
    assert io_commands.execute_system_command('cd /tmp')[0].status == 'cd failed'

    monkeypatch.setattr(io_commands, 'handle_cd_command', lambda command: (True, None))
    success_result = io_commands.execute_system_command('cd /tmp')[0]
    assert success_result.status is None
    assert success_result.preamble is None


@pytest.mark.parametrize(
    ('command', 'returncode', 'expected_status'),
    [
        ('-r echo ok', 0, None),
        ('vim file.sql', 1, 'Command exited with return code 1'),
        ('clear', 1, 'Command exited with return code 1'),
    ],
)
def test_execute_system_command_raw_modes(
    monkeypatch,
    command: str,
    returncode: int,
    expected_status: str | None,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], check: bool = False) -> SimpleNamespace:
        calls.append(cmd)
        return SimpleNamespace(returncode=returncode)

    monkeypatch.setattr(io_commands.subprocess, 'run', fake_run)
    result = io_commands.execute_system_command(command)[0]

    assert calls
    assert result.status == expected_status


@pytest.mark.parametrize('command', ['clear', 'CLEAR', '-r clear'])
def test_execute_system_clear_returns_no_result(monkeypatch, command: str) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], check: bool = False) -> SimpleNamespace:
        calls.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(io_commands.subprocess, 'run', fake_run)

    assert io_commands.execute_system_command(command) == []
    assert calls == [[part for part in command.split() if part != '-r']]


def test_execute_system_command_undecodable_output(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.locale, 'getpreferredencoding', lambda do_setlocale: 'utf-8')
    process = FakeProcess(stdout=b'caf\xe9 ok', stderr=b'', returncode=0)
    monkeypatch.setattr(io_commands.subprocess, 'Popen', lambda command, stdout, stderr: process)

    result = io_commands.execute_system_command('echo x')[0]

    assert result.preamble == 'caf\ufffd ok'
    assert result.status is None


def test_execute_system_command_keeps_stdout_on_successful_stderr(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.locale, 'getpreferredencoding', lambda do_setlocale: 'utf-8')
    process = FakeProcess(stdout=b'result\n', stderr=b'warning\n', returncode=0)
    monkeypatch.setattr(io_commands.subprocess, 'Popen', lambda command, stdout, stderr: process)

    result = io_commands.execute_system_command('echo x')[0]

    assert result.preamble == 'result\nwarning\n'
    assert result.status is None


def test_execute_system_command_nonraw_paths(monkeypatch) -> None:
    monkeypatch.setattr(io_commands.locale, 'getpreferredencoding', lambda do_setlocale: 'utf-8')

    timeout_process = FakeProcess(stdout=b'timed out output', stderr=b'', returncode=0, raise_timeout=True)
    timeout_popen_calls: list[tuple[list[str], int, int]] = []

    def fake_timeout_popen(command: list[str], stdout: int, stderr: int) -> FakeProcess:
        timeout_popen_calls.append((command, stdout, stderr))
        return timeout_process

    monkeypatch.setattr(
        io_commands.subprocess,
        'Popen',
        fake_timeout_popen,
    )
    result = io_commands.execute_system_command('echo slow')[0]
    assert result.preamble == 'timed out output'
    assert result.status is None
    assert timeout_popen_calls == [
        (
            ['echo', 'slow'],
            io_commands.subprocess.PIPE,
            io_commands.subprocess.PIPE,
        )
    ]
    assert timeout_process.communicate_timeouts == [60, None]
    assert timeout_process.killed is True

    error_process = FakeProcess(stdout=b'ignored', stderr=b'boom', returncode=7)
    error_popen_calls: list[tuple[list[str], int, int]] = []

    def fake_error_popen(command: list[str], stdout: int, stderr: int) -> FakeProcess:
        error_popen_calls.append((command, stdout, stderr))
        return error_process

    monkeypatch.setattr(
        io_commands.subprocess,
        'Popen',
        fake_error_popen,
    )
    error_result = io_commands.execute_system_command('echo fail')[0]
    assert error_result.preamble == 'boom'
    assert error_result.status == 'Command exited with return code 7'
    assert error_popen_calls == [
        (
            ['echo', 'fail'],
            io_commands.subprocess.PIPE,
            io_commands.subprocess.PIPE,
        )
    ]
    assert error_process.communicate_timeouts == [60]

    def raise_oserror(command, stdout, stderr):
        raise OSError(0, 'bad command')

    monkeypatch.setattr(io_commands.subprocess, 'Popen', raise_oserror)
    assert io_commands.execute_system_command('echo nope')[0].status == 'OSError: bad command'


def test_close_tee_without_active_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands, 'tee_file', None)

    io_commands.close_tee()

    assert io_commands.tee_file is None


def test_write_tee_without_newline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / 'tee.txt'
    with target.open('w', encoding='utf-8') as stream:
        monkeypatch.setattr(io_commands, 'tee_file', stream)

        io_commands.write_tee('row', nl=False)

        assert target.read_text(encoding='utf-8') == 'row'


@pytest.mark.parametrize('written', [False, True])
def test_unset_once_without_file_skips_hook(monkeypatch: pytest.MonkeyPatch, written: bool) -> None:
    monkeypatch.setattr(io_commands, 'once_file', None)
    monkeypatch.setattr(io_commands, 'written_to_once_file', written)
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)

    io_commands.unset_once_if_written('post {}')

    hook.assert_not_called()


def test_unset_once_preserves_unwritten_file(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = Mock()
    monkeypatch.setattr(io_commands, 'once_file', stream)
    monkeypatch.setattr(io_commands, 'written_to_once_file', False)
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)

    io_commands.unset_once_if_written('post {}')

    assert io_commands.once_file is stream
    stream.close.assert_not_called()
    hook.assert_not_called()


@pytest.mark.parametrize(('line', 'process'), [('', Mock()), ('row', None)])
def test_write_pipe_once_ignores_inactive_output(monkeypatch: pytest.MonkeyPatch, line: str, process: Mock | None) -> None:
    monkeypatch.setattr(io_commands, 'PIPE_ONCE', {'process': process, 'stdin': []})

    io_commands.write_pipe_once(line)

    assert io_commands.PIPE_ONCE['stdin'] == []


def test_cleanup_pipe_process_handles_absent_streams() -> None:
    process = Mock(stdin=None, stdout=Mock(), stderr=None)
    process.communicate.side_effect = subprocess.TimeoutExpired('command', 2)

    io_commands._cleanup_pipe_process(process, process_group=False)

    process.kill.assert_called_once_with()
    process.communicate.assert_called_once_with(timeout=2)
    process.stdout.close.assert_called_once_with()
    process.wait.assert_called_once_with(timeout=2)


def test_unset_once_and_post_redirect_hook(monkeypatch, tmp_path: Path) -> None:
    target = tmp_path / 'once.txt'
    io_commands.once_file = target.open('w', encoding='utf-8')
    io_commands.written_to_once_file = True
    hook_calls: list[tuple[str, str]] = []
    original_run_post_redirect_hook = io_commands._run_post_redirect_hook

    def fake_run_post_redirect_hook(command: str, filename: str) -> None:
        hook_calls.append((command, filename))

    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', fake_run_post_redirect_hook)

    io_commands.unset_once_if_written('post {}')

    assert io_commands.once_file is None
    assert hook_calls == [('post {}', str(target))]  # type: ignore[unreachable]
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', original_run_post_redirect_hook)

    run_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def fake_run(*args, **kwargs) -> SimpleNamespace:
        run_calls.append((args, kwargs))
        return SimpleNamespace(wait=lambda: 0)

    monkeypatch.setattr(io_commands.subprocess, 'Popen', fake_run)
    io_commands._run_post_redirect_hook('', str(target))
    assert run_calls == []

    io_commands._run_post_redirect_hook('cat {}', str(target))
    assert run_calls[0][0] == ('cat ' + io_commands.shlex.quote(str(target)),)
    assert run_calls[0][1] == {
        'shell': True,
        'stdin': io_commands.subprocess.DEVNULL,
        'stdout': io_commands.subprocess.DEVNULL,
        'stderr': io_commands.subprocess.DEVNULL,
        'start_new_session': not io_commands.WIN,
    }

    def raise_run(*_args, **_kwargs):
        raise RuntimeError('hook failed')

    monkeypatch.setattr(io_commands.subprocess, 'Popen', raise_run)
    with pytest.raises(OSError, match='Redirect post hook failed: hook failed'):
        io_commands._run_post_redirect_hook('cat {}', str(target))


def test_run_post_redirect_hook_delegates_to_private_helper(monkeypatch) -> None:
    hook_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        io_commands,
        '_run_post_redirect_hook',
        lambda command, filename: hook_calls.append((command, filename)),
    )

    io_commands.run_post_redirect_hook('post {}', 'output.parquet')

    assert hook_calls == [('post {}', 'output.parquet')]


@pytest.mark.parametrize('windows', [False, True])
def test_interrupted_post_redirect_hook_is_reaped(monkeypatch: pytest.MonkeyPatch, windows: bool) -> None:
    monkeypatch.setattr(io_commands, 'WIN', windows)
    process = Mock()
    process.wait.side_effect = KeyboardInterrupt
    popen = Mock(return_value=process)
    kill = Mock()
    monkeypatch.setattr(io_commands.subprocess, 'Popen', popen)
    monkeypatch.setattr(io_commands, '_kill_pipe_process', kill)

    with pytest.raises(KeyboardInterrupt):
        io_commands._run_post_redirect_hook('post {}', 'some file.csv')

    assert popen.call_args.kwargs['start_new_session'] is not windows
    kill.assert_called_once_with(process, process_group=not windows)
    process.communicate.assert_called_once_with(timeout=2)


def test_nonzero_post_redirect_hook_reports_error(monkeypatch: pytest.MonkeyPatch) -> None:
    process = Mock()
    process.wait.return_value = 7
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    monkeypatch.setattr(io_commands, '_kill_pipe_process', Mock())
    with pytest.raises(OSError, match='Redirect post hook failed: .*exit status 7'):
        io_commands._run_post_redirect_hook('post {}', 'file.csv')


def test_pipe_output_clears_progress_before_printing(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess(stdout='rows\n', stderr='diagnostic\n', returncode=0)
    io_commands.PIPE_ONCE.update(process=process, stdin=['row'])
    events: list[str] = []
    monkeypatch.setattr(io_commands.click, 'secho', lambda message, **kwargs: events.append(message))

    io_commands.flush_pipe_once_if_written(None, before_output=lambda: events.append('clear'))

    assert events == ['clear', 'rows', 'clear', 'diagnostic']


@pytest.mark.parametrize('error', [OSError('close failed'), KeyboardInterrupt()])
def test_abort_redirect_recovers_from_file_close_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: BaseException,
) -> None:
    output_file = Mock()
    output_file.close.side_effect = error
    process = Mock()
    monkeypatch.setattr(io_commands, 'once_file', output_file)
    monkeypatch.setattr(io_commands, 'written_to_once_file', True)
    monkeypatch.setattr(
        io_commands,
        'PIPE_ONCE',
        {'process': process, 'stdin': ['row'], 'stdout_file': 'rows.csv', 'stdout_mode': 'w', 'process_group': False},
    )
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)

    with caplog.at_level('DEBUG', logger=io_commands.__name__):
        io_commands.abort_redirect()

    output_file.close.assert_called_once_with()
    process.kill.assert_called_once_with()
    process.communicate.assert_called_once_with(timeout=2)
    hook.assert_not_called()
    assert io_commands.once_file is None
    assert io_commands.written_to_once_file is False
    assert io_commands.PIPE_ONCE == {
        'process': None,
        'stdin': [],
        'stdout_file': None,
        'stdout_mode': None,
        'process_group': False,
    }
    assert any(
        record.message == 'Redirect cleanup failed' and record.exc_info is not None and record.exc_info[1] is error
        for record in caplog.records
    )


def test_repeated_interrupt_during_redirect_cleanup_resets_state(monkeypatch: pytest.MonkeyPatch) -> None:
    process = Mock()
    process.communicate.side_effect = KeyboardInterrupt
    io_commands.PIPE_ONCE.update(process=process, stdin=['row'])
    monkeypatch.setattr(io_commands, '_kill_pipe_process', Mock())
    io_commands.abort_redirect()
    assert not io_commands.is_redirected()
    assert io_commands.PIPE_ONCE['stdin'] == []


@pytest.mark.skipif(os.name == 'nt', reason='POSIX shell process groups')
def test_pipe_once_abort_stops_pipeline_children(tmp_path: Path) -> None:
    started, finished = tmp_path / 'started', tmp_path / 'finished'
    command = f'(printf ready > {shlex.quote(str(started))}; sleep 2; touch {shlex.quote(str(finished))}) | cat'
    io_commands.set_pipe_once(command)
    process = io_commands.PIPE_ONCE['process']
    try:
        deadline = monotonic() + 5
        while not started.exists() and monotonic() < deadline:
            sleep(0.01)
        assert started.exists(), 'Child did not start'
        io_commands.abort_redirect()
        assert process.poll() is not None
        sleep(2.1)
        assert not finished.exists(), 'Child continued executing after abort'
    finally:
        io_commands.abort_redirect()
        process.communicate(timeout=5)


@pytest.mark.skipif(os.name == 'nt', reason='Requires a POSIX shell.')
def test_pipe_once_undecodable_output(monkeypatch: pytest.MonkeyPatch) -> None:
    secho = Mock()
    monkeypatch.setattr(io_commands.click, 'secho', secho)
    io_commands.set_pipe_once(r"printf 'caf\351 ok'; printf 'na\357ve' >&2")

    io_commands.flush_pipe_once_if_written(None, force=True)

    assert [call.args[0] for call in secho.call_args_list] == ['caf\ufffd ok', 'na\ufffdve']
    assert io_commands.PIPE_ONCE['process'] is None


def test_set_pipe_once_and_flush_short_circuits(monkeypatch) -> None:
    popen_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(io_commands, 'WIN', True)
    monkeypatch.setattr(io_commands.shlex, 'split', lambda arg: ['cmd', '/c', arg])

    def fake_popen(*args, **kwargs) -> SimpleNamespace:
        popen_calls.append((args, kwargs))
        return SimpleNamespace()

    monkeypatch.setattr(io_commands.subprocess, 'Popen', fake_popen)

    assert io_commands.set_pipe_once('echo test')[0].status == ''
    assert popen_calls == [
        (
            (['cmd', '/c', 'echo test'],),
            {
                'stdin': io_commands.subprocess.PIPE,
                'stdout': io_commands.subprocess.PIPE,
                'stderr': io_commands.subprocess.PIPE,
                'encoding': 'UTF-8',
                'errors': 'replace',
                'universal_newlines': True,
                'start_new_session': False,
            },
        )
    ]

    io_commands.PIPE_ONCE['process'] = None
    io_commands.PIPE_ONCE['stdin'] = ['line']
    io_commands.flush_pipe_once_if_written('post {}')

    io_commands.PIPE_ONCE['process'] = SimpleNamespace()
    io_commands.PIPE_ONCE['stdin'] = []
    io_commands.flush_pipe_once_if_written('post {}')


def test_flush_pipe_once_timeout_and_nonzero_exit(monkeypatch, tmp_path: Path) -> None:
    output_file = tmp_path / 'pipe.txt'
    process = FakeProcess(stdout='stdout data', stderr='stderr data', returncode=9, raise_timeout=True)
    hook_calls: list[tuple[str, str]] = []
    secho_calls: list[tuple[str, dict[str, Any]]] = []

    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', lambda command, filename: hook_calls.append((command, filename)))
    monkeypatch.setattr(io_commands.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))

    io_commands.PIPE_ONCE['process'] = process
    io_commands.PIPE_ONCE['stdin'] = ['select 1']
    io_commands.PIPE_ONCE['stdout_file'] = str(output_file)
    io_commands.PIPE_ONCE['stdout_mode'] = 'w'

    with pytest.raises(OSError, match='process timed out after 60 seconds'):
        io_commands.flush_pipe_once_if_written('post {}')

    assert process.killed is True
    assert not output_file.exists()
    assert hook_calls == []
    assert secho_calls == [('stderr data', {'err': True, 'fg': 'red'})]
    assert io_commands.PIPE_ONCE == {
        'process': None,
        'stdin': [],
        'stdout_file': None,
        'stdout_mode': None,
        'process_group': False,
    }


@pytest.mark.parametrize('clear_screen', [False, True])
def test_watch_query_returns_rows_without_destructive_confirmation(monkeypatch: pytest.MonkeyPatch, clear_screen: bool) -> None:
    cursor = SequenceCursor([[('value',)]])
    monkeypatch.setattr(io_commands, 'confirm_destructive_query', Mock(return_value=None))
    clear = Mock()
    monkeypatch.setattr(io_commands.click, 'clear', clear)
    message = Mock()
    monkeypatch.setattr(io_commands.click, 'secho', message)
    generator = io_commands.watch_query('-c select 1;' if clear_screen else 'select 1;', cur=cursor)
    try:
        result = next(generator)

        assert cursor.executed == ['select 1']
        assert result.header == ['value']
        assert result.rows is cursor
        assert result.preamble == '> select 1;'
        assert result.query == 'select 1'
        assert result.command == {'name': 'watch', 'seconds': 5.0}
        assert clear.call_count == int(clear_screen)
        message.assert_not_called()
    finally:
        generator.close()


def test_watch_query_returns_all_result_sets_and_one_command_per_iteration(monkeypatch) -> None:
    sleep = Mock(side_effect=[None, KeyboardInterrupt])
    monkeypatch.setattr(io_commands, 'sleep', sleep)

    results = list(io_commands.watch_query('2 call p(); select c', cur=ProcedureCursor()))

    iteration = [
        ('> call p();', ['a'], {'name': 'watch', 'seconds': 2.0}),
        (None, ['b'], None),
        ('> select c', ['c'], None),
    ]
    assert [(result.preamble, result.header, result.command) for result in results] == iteration * 2


def test_watch_query_usage_and_destructive_cancel(monkeypatch) -> None:
    usage_results = list(io_commands.watch_query('', cur=SequenceCursor([None])))
    assert usage_results[0].status and usage_results[0].status.startswith('Syntax: /watch')

    usage_missing_statement = list(io_commands.watch_query('5 -c', cur=SequenceCursor([None])))
    assert usage_missing_statement[0].status and usage_missing_statement[0].status.startswith('Syntax: /watch')

    secho_calls: list[str] = []
    monkeypatch.setattr(io_commands, 'confirm_destructive_query', lambda keywords, statement: False)
    monkeypatch.setattr(io_commands.click, 'secho', lambda message, **kwargs: secho_calls.append(message))

    assert list(io_commands.watch_query('drop table t', cur=SequenceCursor([None]))) == []
    assert secho_calls == ['Wise choice!']


def test_watch_query_confirmed_without_description_and_keyboard_interrupt(monkeypatch) -> None:
    cursor = SequenceCursor([None])
    secho_calls: list[str] = []

    monkeypatch.setattr(io_commands, 'confirm_destructive_query', lambda keywords, statement: True)
    monkeypatch.setattr(io_commands.click, 'secho', lambda message, **kwargs: secho_calls.append(message))
    monkeypatch.setattr(io_commands, 'sleep', lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt()))

    io_commands.set_pager_enabled(True)
    generator = io_commands.watch_query('0.1 select 1;', cur=cursor)
    result = next(generator)

    assert result.preamble == '> select 1;'
    assert result.header is None
    assert result.command == {'name': 'watch', 'seconds': 0.1}
    assert io_commands.is_pager_enabled() is False

    with pytest.raises(StopIteration):
        next(generator)

    assert secho_calls == ['Your call!', '']
    assert io_commands.is_pager_enabled() is True


@pytest.mark.parametrize(
    ('command', 'expected'),
    [
        ('cd "my dir"', ['cd', 'my dir']),
        ("cd 'my dir'", ['cd', 'my dir']),
        (r'cd "C:\Program Files"', ['cd', r'C:\Program Files']),
        ('cd plain', ['cd', 'plain']),
    ],
)
def test_execute_system_command_strips_quotes_on_windows(monkeypatch, command: str, expected: list[str]) -> None:
    calls: list[list[str]] = []

    def fake_cd(parts: list[str]) -> tuple[bool, str | None]:
        calls.append(parts)
        return True, None

    monkeypatch.setattr(io_commands, 'WIN', True)
    monkeypatch.setattr(io_commands, 'handle_cd_command', fake_cd)
    io_commands.execute_system_command(command)

    assert calls == [expected]


def test_execute_system_command_passes_quoted_arguments_on_windows(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], check: bool = False) -> SimpleNamespace:
        calls.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(io_commands, 'WIN', True)
    monkeypatch.setattr(io_commands.subprocess, 'run', fake_run)
    io_commands.execute_system_command(r'-r "C:\Program Files\tool.exe" -c "print(1)"')

    assert calls == [[r'C:\Program Files\tool.exe', '-c', 'print(1)']]


def test_set_redirect_expands_user_in_pipe_output_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(io_commands.PIPE_ONCE, 'stdout_file', None)
    monkeypatch.setitem(io_commands.PIPE_ONCE, 'stdout_mode', None)
    monkeypatch.setattr(io_commands, 'set_pipe_once', lambda arg, **_: [])

    io_commands.set_redirect('cat', '>', '~/out.txt')

    assert io_commands.PIPE_ONCE['stdout_file'] == os.path.expanduser('~/out.txt')
