from __future__ import annotations

import builtins
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from types import SimpleNamespace
from typing import Any, Literal, cast
from unittest.mock import Mock, call

from cli_helpers.tabular_output import TabularOutputFormatter
from configobj import ConfigObj
from prompt_toolkit.formatted_text import to_formatted_text, to_plain_text
import pymysql
from pymysql.constants.SERVER_STATUS import SERVER_STATUS_AUTOCOMMIT, SERVER_STATUS_IN_TRANS
import pytest

import mycli.main_modes.repl as repl_mode
from mycli.output import OutputMixin
from mycli.packages.execution.background_runner import BackgroundRunner, rendering_output
from mycli.packages.execution.sql_execute import SQLExecute
from mycli.packages.redirection import hybrid_redirection
from mycli.packages.special_commands import io_commands
from mycli.packages.special_commands.favorite_queries import FavoriteQueries
from mycli.packages.sql_result.sql_result import SQLResult
from mycli.packages.utils import interactive_utils
from mycli.types import Query
from mycli_test.utils import make_streaming_cursor  # type: ignore[attr-defined]


class DummyLogger:
    def __init__(self) -> None:
        self.debug_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.error_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def debug(self, *args: Any, **kwargs: Any) -> None:
        self.debug_calls.append((args, kwargs))

    def error(self, *args: Any, **kwargs: Any) -> None:
        self.error_calls.append((args, kwargs))


class HashableNamespace:
    pass


@dataclass
class DummyFormatterWithQuery:
    query: str = ''


class FakeApp:
    def __init__(self, text: str = '', render_counter: int = 0) -> None:
        self.current_buffer = SimpleNamespace(text=text)
        self.render_counter = render_counter
        self.ttimeoutlen: float | None = None


class FakePromptOutput:
    def __init__(self, columns: int = 80, rows: int = 24) -> None:
        self.columns = columns
        self.rows = rows
        self.bell_count = 0

    def get_size(self) -> SimpleNamespace:
        return SimpleNamespace(columns=self.columns, rows=self.rows)

    def bell(self) -> None:
        self.bell_count += 1


class FakePromptSession:
    def __init__(self, responses: list[Any] | None = None, columns: int = 80, rows: int = 24) -> None:
        self.responses = list(responses or [])
        self.output = FakePromptOutput(columns=columns, rows=rows)
        self.app = FakeApp()
        self.prompt_calls: list[dict[str, Any]] = []

    def prompt(self, **kwargs: Any) -> str:
        self.prompt_calls.append(dict(kwargs))
        if not self.responses:
            raise EOFError()
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class FakeCursorBase:
    def __init__(
        self,
        rows: list[tuple[Any, ...]] | None = None,
        rowcount: int = 0,
        warning_count: int = 0,
    ) -> None:
        self._rows = list(rows or [])
        self.rowcount = rowcount
        self.warning_count = warning_count

    def __iter__(self) -> Iterator[tuple[Any, ...]]:
        return iter(self._rows)


class FakeConnection:
    def __init__(self, ping_exc: Exception | None = None, cursor_value: Any = 'cursor') -> None:
        self.ping_exc = ping_exc
        self.cursor_value = cursor_value

    def ping(self) -> None:
        if self.ping_exc is not None:
            raise self.ping_exc

    def cursor(self) -> Any:
        return self.cursor_value


class ReusableLock:
    def __enter__(self) -> 'ReusableLock':
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Literal[False]:
        return False


def sqlresult_generator(*results: SQLResult) -> Generator[SQLResult, None, None]:
    for result in results:
        yield result


class FakeResourceTree:
    def __init__(self, files: dict[str, str], path: str | None = None) -> None:
        self.files = files
        self.path = path

    def joinpath(self, path: str) -> 'FakeResourceTree':
        return FakeResourceTree(self.files, path)

    def open(self, mode: str, encoding: str | None = None) -> StringIO:
        assert self.path is not None
        if self.path not in self.files:
            raise FileNotFoundError(self.path)
        return StringIO(self.files[self.path])


def make_repl_cli(sql_execute: Any | None = None) -> Any:
    cli: Any = HashableNamespace()
    cli.logger = DummyLogger()
    cli.query_history = []
    cli.last_prompt_message = repl_mode.ANSI('')
    cli.last_custom_toolbar_message = repl_mode.ANSI('')
    cli.prompt_lines = 0
    cli.default_prompt = r'\t \u@\h:\d> '
    cli.default_prompt_splitln = r'\u@\h\n(\t):\d>'
    cli.max_len_prompt = 45
    cli.prompt_format = cli.default_prompt
    cli.multiline_continuation_char = '>'
    cli.toolbar_format = 'default'
    cli.verbosity = -1
    cli.keepalive_ticks = None
    cli._keepalive_counter = 0
    cli.auto_vertical_output = False
    cli.beep_after_seconds = 0.0
    cli.show_warnings = False
    cli.null_string = '<null>'
    cli.numeric_alignment = 'right'
    cli.binary_display = None
    cli.image_protocol = 'none'
    cli.plot_scale_factor = 1.0
    cli.plot_ppi = 200
    cli.plot_theme = 'carbong90'
    cli.prompt_session = None
    cli.post_redirect_command = None
    cli.logfile = None
    cli.smart_completion = False
    cli.config = ConfigObj({
        'main': {
            'history_file': '~/.mycli-history-testing',
            'show_query_state_interval': 0.5,
        },
        'editor': {'editor_command': ''},
    })
    cli.key_bindings = 'emacs'
    cli.wider_completion_menu = False
    cli.login_path = None
    cli.login_path_as_host = False
    cli.dsn_alias = None
    cli.terminal_tab_title_format = ''
    cli.terminal_window_title_format = ''
    cli.multiplex_window_title_format = ''
    cli.multiplex_pane_title_format = ''
    cli._completer_lock = ReusableLock()
    cli.completer = object()
    cli.syntax_style = 'native'
    cli.cli_style = {}
    cli.emacs_ttimeoutlen = 1.0
    cli.vi_ttimeoutlen = 2.0
    cli.sandbox_mode = False
    cli.destructive_warning = False
    cli.destructive_keywords = ['drop']
    cli.llm_prompt_field_truncate = 0
    cli.llm_prompt_section_truncate = 0
    cli.main_formatter = DummyFormatterWithQuery()
    cli.redirect_formatter = DummyFormatterWithQuery()
    cli.explorer_formatter = DummyFormatterWithQuery()
    cli.pager_configured = 0
    refresh_calls: list[bool] = []
    output_calls: list[tuple[list[str], Any, bool]] = []
    echo_calls: list[str] = []
    timing_calls: list[tuple[str, bool]] = []
    log_queries: list[str] = []
    cli.refresh_calls = refresh_calls
    cli.completion_stop_calls = []
    cli.output_calls = output_calls
    cli.echo_calls = echo_calls
    cli.timing_calls = timing_calls
    cli.log_queries = log_queries
    cli.logged_output = []
    cli.title_calls = 0
    cli.sql_execute = sql_execute
    cli.get_reserved_space = lambda: 3
    cli.get_last_query = lambda: cli.query_history[-1].query if cli.query_history else None
    cli.configure_pager = lambda: setattr(cli, 'pager_configured', cli.pager_configured + 1)

    def refresh_completions(reset: bool = False) -> list[SQLResult]:
        cli.refresh_calls.append(reset)
        return [SQLResult(status='refresh')]

    cli.refresh_completions = refresh_completions
    cli.completion_refresher = SimpleNamespace(stop=lambda: cli.completion_stop_calls.append(True))

    def output_timing(timing: str, is_warnings_style: bool = False) -> None:
        cli.timing_calls.append((timing, is_warnings_style))

    cli.output_timing = output_timing

    def log_query(text: str) -> None:
        cli.log_queries.append(text)

    cli.log_query = log_query
    cli.log_output = lambda output: cli.logged_output.append(output)
    cli.reconnect = lambda database='': False

    def echo(message: Any, **kwargs: Any) -> None:
        cli.echo_calls.append(str(message))

    cli.echo = echo

    def format_sqlresult(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        return iter([str(kwargs.get('max_width')), result.status_plain or 'row'])

    cli.format_sqlresult = format_sqlresult

    def output(formatted: Any, result: Any, is_warnings_style: bool = False) -> None:
        cli.output_calls.append((list(formatted), result, is_warnings_style))

    cli.output = output
    return cli


def patch_repl_runtime_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repl_mode.special_commands, 'set_expanded_output', lambda value: None)
    monkeypatch.setattr(repl_mode.special_commands, 'set_forced_horizontal_output', lambda value: None)
    monkeypatch.setattr(repl_mode.special_commands, 'is_llm_command', lambda text: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'write_tee', lambda *args, **kwargs: None)
    monkeypatch.setattr(repl_mode.special_commands, 'unset_once_if_written', lambda *args, **kwargs: None)
    monkeypatch.setattr(repl_mode.special_commands, 'flush_pipe_once_if_written', lambda *args, **kwargs: None)
    monkeypatch.setattr(repl_mode.special_commands, 'close_tee', lambda: None)
    monkeypatch.setattr(repl_mode, 'handle_editor_command', lambda mycli, text, inputhook, loaded_message_fn: text)
    monkeypatch.setattr(repl_mode, 'handle_clip_command', lambda mycli, text: False)
    monkeypatch.setattr(repl_mode, 'is_redirect_command', lambda text: False)
    monkeypatch.setattr(repl_mode, 'confirm_destructive_query', lambda keywords, text: None)
    monkeypatch.setattr(repl_mode, 'need_completion_refresh', lambda text: False)
    monkeypatch.setattr(repl_mode, 'need_completion_reset', lambda text: False)
    monkeypatch.setattr(repl_mode, 'is_dropping_database', lambda text, dbname: False)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)


@pytest.fixture
def redirect_cli(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, BackgroundRunner, Mock]]:
    patch_repl_runtime_defaults(monkeypatch)
    monkeypatch.setattr(repl_mode, 'is_redirect_command', hybrid_redirection.is_redirect_command)
    for name in ('is_redirected', 'unset_once_if_written', 'flush_pipe_once_if_written'):
        monkeypatch.setattr(repl_mode.special_commands, name, getattr(io_commands, name))
    monkeypatch.setattr(io_commands, 'once_file', None)
    monkeypatch.setattr(io_commands, 'written_to_once_file', False)
    monkeypatch.setattr(io_commands, 'PIPE_ONCE', {})
    io_commands._reset_one_time_redirects()
    runner = BackgroundRunner(0)
    runner.show_state = True
    runner.interval = 0.01
    monkeypatch.setattr(runner, '_display', Mock())
    process = Mock(returncode=0)
    process.communicate.return_value = ('', '')
    monkeypatch.setattr(io_commands.subprocess, 'Popen', Mock(return_value=process))
    monkeypatch.setattr(io_commands, '_kill_pipe_process', Mock())

    def run(text: str) -> Iterator[SQLResult]:
        if text.startswith('/'):
            yield from repl_mode.special_commands.execute(None, text)
        else:
            runner.call(lambda: None)
            yield SQLResult(header=['id'], rows=[(1,)], status='1 row in set')

    sql = SimpleNamespace(dbname='db', connection_id=42, run=Mock(side_effect=run), background_runner=runner, connect=Mock())
    cli = make_repl_cli(sql)
    cli.reconnect = Mock()
    cli.redirect_formatter = TabularOutputFormatter(format_name='csv')
    cli.main_formatter = TabularOutputFormatter(format_name='csv')
    cli.helpers_style = cli.helpers_warnings_style = cli.prompt_toolkit_style = None
    cli.explicit_pager = False
    cli.get_output_margin = lambda status: 0
    cli.format_sqlresult = lambda *args, **kwargs: OutputMixin.format_sqlresult(cli, *args, **kwargs)
    cli.output = lambda *args, **kwargs: OutputMixin.output(cli, *args, **kwargs)
    try:
        yield cli, runner, process
    finally:
        io_commands.abort_redirect()
        runner.close()


def arm_test_redirect(cli: Any, mode: str, destination: Path, *, transform: bool = False) -> str:
    query = 'SELECT 1' + (' .| df' if transform else '')
    if mode in ('/once', '/pipe_once'):
        argument = str(destination) if mode == '/once' else 'cat'
        repl_mode._one_iteration(cli, repl_mode.ReplState(), f'{mode} {argument}')
        assert cli.query_history[-1].successful, cli.echo_calls
        assert io_commands.is_redirected()
        return query
    return f'{query} $| cat' if mode == '$|' else f'{query} {mode} "{destination}"'


@pytest.mark.parametrize('mode', ['$>', '$>>', '$|', '/once', '/pipe_once'])
@pytest.mark.parametrize('transform', [False, True])
def test_redirect_output_uses_redirecting_state(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    transform: bool,
) -> None:
    cli, runner, _ = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv', transform=transform)
    observed: list[repl_mode.QueryState] = []
    original_format = cli.format_sqlresult

    @rendering_output
    def format_result(client: Any, *args: Any, **kwargs: Any) -> Any:
        observed.append(runner._local_state())
        return original_format(*args, **kwargs)

    cli.format_sqlresult = lambda *args, **kwargs: format_result(cli, *args, **kwargs)
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert cli.query_history[-1].successful, cli.echo_calls
    assert observed == [repl_mode.QueryState.REDIRECTING]
    assert not io_commands.is_redirected()
    assert runner._render_thread is None


@pytest.mark.parametrize('mode', ['$|', '/pipe_once'])
def test_redirect_pipeline_wait_has_live_progress(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli, runner, process = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    updated = Event()
    monkeypatch.setattr(runner, '_display', lambda elapsed, state: updated.set() if state == 'redirecting' else None)

    def communicate(**kwargs: Any) -> tuple[str, str]:
        updated.clear()
        assert updated.wait(2)
        assert not runner._output_started
        return '', ''

    process.communicate.side_effect = communicate
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)
    assert cli.query_history[-1].successful, cli.echo_calls
    assert runner._render_thread is None


@pytest.mark.parametrize('mode', ['$|', '$>', '$>>', '/once', '/pipe_once'])
def test_local_special_command_redirect_has_live_progress(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli, runner, process = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    if mode in ('/once', '/pipe_once'):
        command = '/favorite list'
    else:
        command = '/source --special local.sql' + command.removeprefix('SELECT 1')
        original_run = cli.sql_execute.run.side_effect

        def run(text: str) -> Iterator[SQLResult]:
            assert text == '/source --special local.sql'
            yield from original_run('/favorite list')

        cli.sql_execute.run.side_effect = run
    cli.post_redirect_command = 'post {}'
    monkeypatch.setattr(
        io_commands.FavoriteQueries,
        'instance',
        io_commands.FavoriteQueries(ConfigObj({'favorite_queries': {'sample': 'SELECT 1'}})),
        raising=False,
    )
    database_call = Mock(side_effect=AssertionError('Local command should not execute SQL'))
    monkeypatch.setattr(runner, 'call', database_call)
    updated = Event()
    monkeypatch.setattr(runner, '_display', lambda elapsed, state: updated.set() if state == 'redirecting' else None)

    def wait_for_progress(*args: Any, **kwargs: Any) -> tuple[str, str]:
        updated.clear()
        assert updated.wait(2), 'No progress while finalizing the local redirect'
        return '', ''

    wait = Mock(side_effect=wait_for_progress)
    if mode in ('$|', '/pipe_once'):
        process.communicate.side_effect = wait
    else:
        monkeypatch.setattr(io_commands, '_run_post_redirect_hook', wait)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert cli.query_history[-1].successful, cli.echo_calls
    wait.assert_called_once()
    database_call.assert_not_called()
    assert runner._render_thread is None


@pytest.mark.parametrize('mode', ['$>', '$>>', '/once'])
def test_redirect_hook_has_live_progress(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli, runner, _ = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    updated = Event()
    monkeypatch.setattr(runner, '_display', lambda elapsed, state: updated.set() if state == 'redirecting' else None)

    def hook(*args: Any) -> None:
        updated.clear()
        assert updated.wait(2)

    hook_mock = Mock(side_effect=hook)
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook_mock)
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)
    hook_mock.assert_called_once()
    assert cli.query_history[-1].successful, cli.echo_calls
    assert runner._render_thread is None


@pytest.mark.parametrize('mode', ['$>', '$>>', '$|', '/once', '/pipe_once'])
@pytest.mark.parametrize('show_state', [False, True])
def test_redirect_output_interrupt_is_local(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    show_state: bool,
) -> None:
    cli, runner, _ = redirect_cli
    runner.show_state = show_state
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    cli.output = Mock(side_effect=KeyboardInterrupt)
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)
    assert 'Query cancelled.' in cli.echo_calls
    assert not cli.query_history[-1].successful
    cli.sql_execute.connect.assert_not_called()
    cli.reconnect.assert_not_called()
    assert runner.control is None
    assert not io_commands.is_redirected()
    assert runner._render_thread is None
    cli.output = Mock()
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 2')
    assert cli.query_history[-1].successful


@pytest.mark.parametrize('mode', ['$|', '/pipe_once', '$>', '/once'])
def test_redirect_finalization_interrupt_is_local(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli, runner, process = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    if mode in ('$|', '/pipe_once'):
        process.communicate.side_effect = [KeyboardInterrupt(), ('', '')]
    else:
        monkeypatch.setattr(io_commands, '_run_post_redirect_hook', Mock(side_effect=KeyboardInterrupt))
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)
    assert 'Query cancelled.' in cli.echo_calls
    assert not cli.query_history[-1].successful
    cli.sql_execute.connect.assert_not_called()
    cli.reconnect.assert_not_called()
    assert not io_commands.is_redirected()
    assert runner._render_thread is None


@pytest.mark.parametrize('mode', ['/once', '/pipe_once'])
def test_empty_command_leaves_one_time_redirect_armed(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
) -> None:
    cli, runner, process = redirect_cli
    arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    cli.sql_execute.run.side_effect = lambda text: iter([SQLResult(status='OK')])
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SET @a = 1')
    assert io_commands.is_redirected()
    process.communicate.assert_not_called()
    assert runner._render_thread is None


@pytest.mark.parametrize('mode', ['/once', '/pipe_once'])
@pytest.mark.parametrize(
    'error',
    [
        pymysql.err.InterfaceError(0, ''),
        pymysql.err.OperationalError(2003, 'cannot connect'),
        pymysql.err.OperationalError(2006, 'server has gone away'),
        pymysql.err.OperationalError(2013, 'lost connection'),
    ],
)
def test_one_time_redirect_survives_database_retry(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    error: Exception,
) -> None:
    cli, _, process = redirect_cli
    destination = tmp_path / 'rows.csv'
    command = arm_test_redirect(cli, mode, destination)
    original_run = cli.sql_execute.run.side_effect
    pending_file = io_commands.once_file
    attempts = 0

    def run(text: str) -> Iterator[SQLResult]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise error
        if mode == '/once':
            assert io_commands.once_file is pending_file
            assert pending_file is not None and not pending_file.closed
        else:
            assert io_commands.PIPE_ONCE['process'] is process
            process.communicate.assert_not_called()
        yield from original_run(text)

    cli.sql_execute.run.side_effect = run
    cli.reconnect.return_value = True
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert cli.query_history[-1].successful, cli.echo_calls
    assert attempts == 2
    cli.reconnect.assert_called_once_with()
    if mode == '/once':
        assert destination.read_text().splitlines() == ['"id"', '"1"']
    else:
        process.communicate.assert_called_once_with(input='"id"\n"1"\n', timeout=60)
    assert not io_commands.is_redirected()


@pytest.mark.parametrize('mode', ['/once', '/pipe_once'])
def test_failed_reconnect_leaves_one_time_redirect_pending(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
) -> None:
    cli, _, process = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')
    pending_file = io_commands.once_file

    def run(text: str) -> Iterator[SQLResult]:
        yield from ()
        raise pymysql.err.OperationalError(2006, 'server has gone away')

    cli.sql_execute.run.side_effect = run
    cli.reconnect.return_value = False
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    cli.reconnect.assert_called_once_with()
    assert io_commands.is_redirected()
    if mode == '/once':
        assert io_commands.once_file is pending_file
        assert pending_file is not None and not pending_file.closed
    else:
        assert io_commands.PIPE_ONCE['process'] is process
        process.communicate.assert_not_called()


@pytest.mark.parametrize('mode', ['/once', '/pipe_once'])
@pytest.mark.parametrize('error', [pymysql.err.OperationalError(1064, 'syntax error'), ValueError('failed')])
def test_nonretryable_error_cleans_up_one_time_redirect(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
    error: Exception,
) -> None:
    cli, _, _ = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')

    def run(text: str) -> Iterator[SQLResult]:
        yield from ()
        raise error

    cli.sql_execute.run.side_effect = run
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert not cli.query_history[-1].successful
    assert not io_commands.is_redirected()
    cli.reconnect.assert_not_called()


@pytest.mark.parametrize('mode', ['/once', '/pipe_once'])
def test_input_which_is_not_run_again_cleans_up_one_time_redirect(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    mode: str,
) -> None:
    cli, _, _ = redirect_cli
    command = arm_test_redirect(cli, mode, tmp_path / 'rows.csv')

    def run(text: str) -> Iterator[SQLResult]:
        yield SQLResult(status='OK')
        raise pymysql.err.OperationalError(2013, 'lost connection')

    cli.sql_execute.run.side_effect = run
    cli.reconnect.return_value = True
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    cli.reconnect.assert_called_once_with()
    assert not io_commands.is_redirected()


def test_redirecting_does_not_override_active_database_interrupt(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
) -> None:
    cli, runner, _ = redirect_cli
    runner._busy = True
    try:
        with pytest.raises(KeyboardInterrupt):
            with repl_mode._redirecting(cli):
                raise KeyboardInterrupt
    finally:
        runner._busy = False


@pytest.mark.parametrize('reason', ['sandbox', 'declined'])
def test_rejected_query_does_not_create_redirect(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    cli, _, _ = redirect_cli
    destination = tmp_path / 'rows.csv'
    if reason == 'sandbox':
        cli.sandbox_mode = True
    else:
        cli.destructive_warning = True
        monkeypatch.setattr(repl_mode, 'confirm_destructive_query', lambda *args: False)
    repl_mode._one_iteration(cli, repl_mode.ReplState(), f'SELECT 1 $> "{destination}"')
    assert not destination.exists()
    assert not io_commands.is_redirected()


@pytest.mark.parametrize('error', [pymysql.err.InterfaceError(0, ''), pymysql.err.OperationalError(2006, 'lost')])
def test_hybrid_redirect_retries_complete_command(
    redirect_cli: tuple[Any, BackgroundRunner, Mock],
    tmp_path: Path,
    error: Exception,
) -> None:
    cli, _, _ = redirect_cli
    cli.reconnect.return_value = True
    cli.sql_execute.run.side_effect = [error, iter([SQLResult(header=['id'], rows=[(1,)])])]
    destination = tmp_path / 'rows.csv'
    repl_mode._one_iteration(cli, repl_mode.ReplState(), f'SELECT 1 $> "{destination}"')
    assert cli.query_history[-1].successful, cli.echo_calls
    assert destination.read_text().splitlines() == ['"id"', '"1"']
    cli.reconnect.assert_called_once_with()


def test_complete_while_typing_filter_covers_threshold_and_word_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repl_mode, 'MIN_COMPLETION_TRIGGER', 3)
    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='ab')))
    assert repl_mode.complete_while_typing_filter() is False

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='abc')))
    assert repl_mode.complete_while_typing_filter() is True

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='source xyz')))
    assert repl_mode.complete_while_typing_filter() is True

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='source x/')))
    assert repl_mode.complete_while_typing_filter() is False

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='/. abc')))
    assert repl_mode.complete_while_typing_filter() is True

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='/. a/')))
    assert repl_mode.complete_while_typing_filter() is False

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='select abc')))
    assert repl_mode.complete_while_typing_filter() is True

    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='select a!')))
    assert repl_mode.complete_while_typing_filter() is False

    monkeypatch.setattr(repl_mode, 'MIN_COMPLETION_TRIGGER', 1)
    assert repl_mode.complete_while_typing_filter() is True


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('/', True),
        ('/d', True),
        ('/dsn', True),
        ('  /d', True),
        ('/dsn ', False),
        ('/dsn d', False),
        ('/dsn del', True),
    ],
)
def test_complete_while_typing_filter_bypasses_threshold_for_initial_slash_command_only(
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    expected: bool,
) -> None:
    monkeypatch.setattr(repl_mode, 'MIN_COMPLETION_TRIGGER', 3)
    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text=text)))

    assert repl_mode.complete_while_typing_filter() is expected


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('/config get ma', False),
        ('/config get mai', True),
        ('/config get main.', True),
        ('/config get main.s', True),
        (r'\config get main.', True),
        ('/CONFIG GET main.', True),
        ('/config get main.-', False),
        ('/config search main.', False),
        ('select main.', False),
    ],
)
def test_complete_while_typing_filter_treats_periods_as_config_property_characters(
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    expected: bool,
) -> None:
    monkeypatch.setattr(repl_mode, 'MIN_COMPLETION_TRIGGER', 3)
    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text=text)))

    assert repl_mode.complete_while_typing_filter() is expected


def test_complete_while_typing_filter_does_not_treat_block_comments_as_slash_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(repl_mode, 'MIN_COMPLETION_TRIGGER', 3)
    monkeypatch.setattr(repl_mode, 'get_app', lambda: SimpleNamespace(current_buffer=SimpleNamespace(text='/*')))

    assert repl_mode.complete_while_typing_filter() is False


def test_repl_create_history(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli()
    cli.config['main']['frecency_history_entries'] = '25'
    cli.config['main']['frecency_refresh_interval'] = '10'
    monkeypatch.setenv('MYCLI_HISTFILE', '~/override-history')
    monkeypatch.setattr(repl_mode, 'dir_path_exists', lambda path: True)
    monkeypatch.setattr(
        repl_mode,
        'FileHistoryWithTimestamp',
        lambda path, frecency_history_entries, frecency_refresh_interval: (
            f'history:{path}:{frecency_history_entries}:{frecency_refresh_interval}'
        ),
    )
    history = cast(Any, repl_mode._create_history(cli))
    assert history == f'history:{os.path.expanduser("~/override-history")}:25:10'

    monkeypatch.delenv('MYCLI_HISTFILE')
    monkeypatch.setattr(repl_mode, 'dir_path_exists', lambda path: False)
    assert repl_mode._create_history(cli) is None
    assert 'Unable to open the history file' in cli.echo_calls[-1]


@pytest.mark.parametrize('configured_history_entries', ['', '0'])
def test_repl_create_history_can_disable_frecency(
    monkeypatch: pytest.MonkeyPatch,
    configured_history_entries: str,
) -> None:
    cli = make_repl_cli()
    cli.config['main']['frecency_history_entries'] = configured_history_entries
    monkeypatch.setattr(repl_mode, 'dir_path_exists', lambda path: True)
    history_arguments: dict[str, int] = {}

    def create_history(
        path: str,
        frecency_history_entries: int,
        frecency_refresh_interval: int,
    ) -> str:
        history_arguments['frecency_history_entries'] = frecency_history_entries
        return path

    monkeypatch.setattr(repl_mode, 'FileHistoryWithTimestamp', create_history)

    repl_mode._create_history(cli)

    assert history_arguments['frecency_history_entries'] == 0


def test_repl_picker_helpers_cover_present_and_missing_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {
        'AUTHORS.txt': '* Alice\n* Bob\n',
        'SPONSORS.txt': '* Carol\n',
        'TIPS.txt': '# comment\nTip 1\n\nTip 2\n',
    }
    monkeypatch.setattr(repl_mode.resources, 'files', lambda package: FakeResourceTree(files))
    monkeypatch.setattr(repl_mode.random, 'choice', lambda seq: seq[0])
    assert repl_mode._contributors_picker() == 'Alice'
    assert repl_mode._sponsors_picker() == 'Carol'
    assert repl_mode._tips_picker() == 'Tip 1'

    monkeypatch.setattr(repl_mode.resources, 'files', lambda package: FakeResourceTree({}))
    assert repl_mode._contributors_picker() == 'our contributors'
    assert repl_mode._sponsors_picker() == 'our sponsors'
    assert repl_mode._tips_picker() == r'/? or /help for help!'


def test_repl_picker_helpers_do_not_use_locale_encoding() -> None:
    # EncodingWarning is raised for any open() that falls back to the locale encoding.
    script = '\n'.join((
        'from mycli.main_modes import repl',
        'repl._contributors_picker()',
        'repl._sponsors_picker()',
        'repl._tips_picker()',
    ))
    result = subprocess.run(
        [sys.executable, '-X', 'warn_default_encoding', '-W', 'error::EncodingWarning', '-c', script],
        capture_output=True,
        encoding='utf8',
        errors='replace',
    )
    assert result.returncode == 0, result.stderr


def test_configure_editor_uses_configured_editor(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli()
    cli.config['editor']['editor_command'] = 'nano'
    monkeypatch.delenv('VISUAL', raising=False)

    repl_mode._configure_editor(cli)

    assert os.environ['VISUAL'] == 'nano'


def test_configure_editor_uses_code_when_no_editor_environment_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli()
    monkeypatch.delenv('VISUAL', raising=False)
    monkeypatch.delenv('EDITOR', raising=False)
    monkeypatch.setattr(repl_mode.shutil, 'which', lambda name: '/usr/bin/code' if name == 'code' else None)

    repl_mode._configure_editor(cli)

    assert os.environ['VISUAL'] == 'code --wait'


def test_configure_editor_falls_back_to_vi_when_no_editor_is_available(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli()
    monkeypatch.delenv('VISUAL', raising=False)
    monkeypatch.delenv('EDITOR', raising=False)
    monkeypatch.setattr(repl_mode.shutil, 'which', lambda name: None)
    monkeypatch.setattr(repl_mode, 'WIN', False)

    repl_mode._configure_editor(cli)

    assert os.environ['VISUAL'] == 'vi'


def test_configure_editor_falls_back_to_edit_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli()
    monkeypatch.delenv('VISUAL', raising=False)
    monkeypatch.delenv('EDITOR', raising=False)
    monkeypatch.setattr(repl_mode.shutil, 'which', lambda name: None)
    monkeypatch.setattr(repl_mode, 'WIN', True)

    repl_mode._configure_editor(cli)

    assert os.environ['VISUAL'] == 'edit'


def test_repl_show_startup_banner_and_prompt_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace(server_info='Server'))
    printed: list[str] = []
    monkeypatch.setattr(builtins, 'print', lambda *args, **kwargs: printed.append(' '.join(str(x) for x in args)))
    monkeypatch.setattr(repl_mode.random, 'random', lambda: 0.4)
    monkeypatch.setattr(repl_mode, '_contributors_picker', lambda: 'Alice')
    monkeypatch.setattr(repl_mode, '_sponsors_picker', lambda: 'Carol')
    monkeypatch.setattr(repl_mode, '_tips_picker', lambda: 'Tip')

    cli.verbosity = 0
    repl_mode._show_startup_banner(cli, cli.sql_execute)
    monkeypatch.setattr(repl_mode.random, 'random', lambda: 0.6)
    repl_mode._show_startup_banner(cli, cli.sql_execute)
    cli.verbosity = -1
    repl_mode._show_startup_banner(cli, cli.sql_execute)
    assert any('Thanks to the contributor' in line for line in printed)
    assert any('Tip — Tip' in line for line in printed)

    monkeypatch.setattr(
        repl_mode,
        'render_prompt_string',
        lambda mycli, string, render_counter: to_formatted_text('0123456') if string == cli.default_prompt else 'a\nb',
    )
    cli.max_len_prompt = 5
    prompt_text = to_plain_text(repl_mode._get_prompt_message(cli, cast(Any, FakeApp(text='', render_counter=2))))
    assert prompt_text == 'a\nb'
    assert cli.prompt_lines == 2

    cli.last_prompt_message = repl_mode.ANSI('cached')
    assert to_plain_text(repl_mode._get_prompt_message(cli, cast(Any, FakeApp(text='typing', render_counter=3)))) == 'cached'

    cli.prompt_format = 'custom'
    cli.prompt_lines = 0
    monkeypatch.setattr(repl_mode, 'render_prompt_string', lambda mycli, string, render_counter: to_formatted_text('single'))
    assert to_plain_text(repl_mode._get_prompt_message(cli, cast(Any, FakeApp(text='', render_counter=4)))) == 'single'
    assert cli.prompt_lines == 1

    assert repl_mode._get_continuation(cli, 4, 0, 0) == [('class:continuation', '  > ')]
    cli.multiline_continuation_char = ''
    assert repl_mode._get_continuation(cli, 4, 0, 0) == [('class:continuation', '')]
    cli.multiline_continuation_char = None
    assert repl_mode._get_continuation(cli, 4, 0, 0) == [('class:continuation', ' ')]


def test_repl_show_startup_banner_thanks_sponsor(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace(server_info='Server'))
    cli.verbosity = 0
    printed: list[str] = []
    monkeypatch.setattr(builtins, 'print', lambda *args, **kwargs: printed.append(' '.join(str(x) for x in args)))
    monkeypatch.setattr(repl_mode.random, 'random', lambda: 0.25)
    monkeypatch.setattr(repl_mode, '_sponsors_picker', lambda: 'Carol')

    repl_mode._show_startup_banner(cli, cli.sql_execute)

    assert any('Thanks to the sponsor' in line and 'Carol' in line for line in printed)


def test_prompt_toolbar_and_title_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    class PromptCursor:
        def __enter__(self) -> 'PromptCursor':
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Literal[False]:
            return False

    class PromptConnection:
        def cursor(self) -> PromptCursor:
            return PromptCursor()

    sql_execute = SimpleNamespace(
        user='alice',
        host='127.0.0.1',
        dbname='db',
        port=3307,
        socket='/tmp/mysql.sock',
        server_info=SimpleNamespace(species=SimpleNamespace(name='TiDB')),
        conn=None,
    )
    cli = make_repl_cli(sql_execute)
    cli.login_path = 'prod'
    cli.login_path_as_host = True
    cli.dsn_alias = 'dsn'
    prompt = repl_mode.render_prompt_string(cli, r'\h|\H|\A|\y|\Y|\T|\w|\W', 0)
    prompt_plain = to_plain_text(prompt)
    assert prompt_plain == 'prod|prod|dsn|(none)|(none)|(none)|(none)|'

    sql_execute.conn = PromptConnection()
    cli.login_path_as_host = False
    monkeypatch.setattr(repl_mode, 'get_uptime', lambda cur: 123)
    monkeypatch.setattr(repl_mode, 'format_uptime', lambda uptime: f'uptime:{uptime}')
    monkeypatch.setattr(repl_mode, 'get_ssl_version', lambda cur: 'TLSv1.3')
    monkeypatch.setattr(repl_mode, 'get_warning_count', lambda cur: 7)
    prompt = repl_mode.render_prompt_string(cli, r'\H|\y|\Y|\T|\w|\W', 1)
    prompt_plain = to_plain_text(prompt)
    assert prompt_plain == '127.0.0.1|123|uptime:123|TLSv1.3|7|7'

    cli.prompt_session = None
    assert to_plain_text(repl_mode.get_custom_toolbar(cli, 'fmt')) == ''
    cli.prompt_session = cast(Any, SimpleNamespace(app=None))
    assert to_plain_text(repl_mode.get_custom_toolbar(cli, 'fmt')) == ''

    cli.prompt_session = cast(Any, FakePromptSession())
    cli.last_custom_toolbar_message = repl_mode.ANSI('cached')
    cli.prompt_session.app.current_buffer.text = 'typing'
    assert repl_mode.get_custom_toolbar(cli, 'fmt') == cli.last_custom_toolbar_message

    cli.prompt_session.app.current_buffer.text = ''
    monkeypatch.setattr(repl_mode, 'render_prompt_string', lambda mycli, string, render_counter: f'title:{string}')
    assert 'title:fmt' in str(repl_mode.get_custom_toolbar(cli, 'fmt'))

    cli.terminal_tab_title_format = 'tab'
    cli.terminal_window_title_format = 'window'
    cli.multiplex_window_title_format = 'mux-window'
    cli.multiplex_pane_title_format = 'mux-pane'
    monkeypatch.setattr(repl_mode, 'sanitize_terminal_title', lambda title: title.upper())
    monkeypatch.setattr(repl_mode.sys.stderr, 'isatty', lambda: True)
    printed: list[str] = []
    monkeypatch.setattr(builtins, 'print', lambda *args, **kwargs: printed.append(args[0]))
    tmux_calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(repl_mode.subprocess, 'run', lambda *args, **kwargs: tmux_calls.append(args))
    monkeypatch.setenv('TMUX', '1')
    repl_mode.set_all_external_titles(cli)
    assert printed[0].startswith('\x1b]1;TITLE:TAB')
    assert printed[1].startswith('\x1b]2;TITLE:WINDOW')
    assert printed[2].startswith('\x1b]2;TITLE:MUX-PANE')
    assert tmux_calls

    monkeypatch.setattr(repl_mode.sys.stderr, 'isatty', lambda: False)
    repl_mode.set_external_terminal_tab_title(cli)
    repl_mode.set_external_terminal_window_title(cli)
    repl_mode.set_external_multiplex_pane_title(cli)
    monkeypatch.delenv('TMUX', raising=False)
    repl_mode.set_external_multiplex_window_title(cli)
    monkeypatch.setenv('TMUX', '1')
    monkeypatch.setattr(repl_mode.subprocess, 'run', lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError()))
    repl_mode.set_external_multiplex_window_title(cli)


def test_prompt_and_title_helper_early_returns_and_remaining_prompt_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    class PromptCursor:
        def __enter__(self) -> 'PromptCursor':
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Literal[False]:
            return False

    class PromptConnection:
        def cursor(self) -> PromptCursor:
            return PromptCursor()

    cli = make_repl_cli(
        SimpleNamespace(
            user='alice',
            host=None,
            dbname='db',
            port=3306,
            socket=None,
            server_info=SimpleNamespace(species=SimpleNamespace(name='MySQL')),
            conn=PromptConnection(),
        )
    )
    cli.prompt_session = cast(Any, FakePromptSession())

    monkeypatch.setattr(repl_mode, 'get_uptime', lambda cur: 123)
    monkeypatch.setattr(repl_mode, 'format_uptime', lambda uptime: f'uptime:{uptime}')
    monkeypatch.setattr(repl_mode, 'get_ssl_version', lambda cur: 'TLSv1.3')
    monkeypatch.setattr(repl_mode, 'get_warning_count', lambda cur: 7)

    prompt = repl_mode.render_prompt_string(cli, r'\h|\H|\y|\Y', 0)
    prompt_plain = to_plain_text(prompt)
    assert prompt_plain == f'{repl_mode.DEFAULT_HOST}|{repl_mode.DEFAULT_HOST}|123|uptime:123'

    prompt = repl_mode.render_prompt_string(cli, r'\h|\H|\w|\W', 1)
    prompt_plain = to_plain_text(prompt)
    assert prompt_plain == f'{repl_mode.DEFAULT_HOST}|{repl_mode.DEFAULT_HOST}|7|7'

    prompt = repl_mode.render_prompt_string(cli, r'\h|\H|\T', 2)
    prompt_plain = to_plain_text(prompt)
    assert prompt_plain == f'{repl_mode.DEFAULT_HOST}|{repl_mode.DEFAULT_HOST}|TLSv1.3'

    monkeypatch.setattr(repl_mode.sys.stderr, 'isatty', lambda: True)
    monkeypatch.setattr(builtins, 'print', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('unexpected print')))
    monkeypatch.setattr(
        repl_mode.subprocess,
        'run',
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('unexpected tmux call')),
    )

    cli.terminal_tab_title_format = ''
    repl_mode.set_external_terminal_tab_title(cli)
    cli.terminal_tab_title_format = 'tab'
    cli.prompt_session = None
    repl_mode.set_external_terminal_tab_title(cli)

    cli.prompt_session = cast(Any, FakePromptSession())
    cli.terminal_window_title_format = ''
    repl_mode.set_external_terminal_window_title(cli)
    cli.terminal_window_title_format = 'window'
    cli.prompt_session = None
    repl_mode.set_external_terminal_window_title(cli)

    cli.prompt_session = cast(Any, FakePromptSession())
    cli.multiplex_window_title_format = ''
    repl_mode.set_external_multiplex_window_title(cli)
    cli.multiplex_window_title_format = 'mux-window'
    monkeypatch.setenv('TMUX', '1')
    cli.prompt_session = None
    repl_mode.set_external_multiplex_window_title(cli)

    cli.prompt_session = cast(Any, FakePromptSession())
    cli.multiplex_pane_title_format = ''
    repl_mode.set_external_multiplex_pane_title(cli)
    cli.multiplex_pane_title_format = 'mux-pane'
    monkeypatch.delenv('TMUX', raising=False)
    repl_mode.set_external_multiplex_pane_title(cli)
    monkeypatch.setenv('TMUX', '1')
    cli.prompt_session = None
    repl_mode.set_external_multiplex_pane_title(cli)


def test_maybe_html_escape() -> None:
    assert repl_mode.maybe_html_escape('plain', False) == 'plain'
    assert repl_mode.maybe_html_escape('a&b<1>', True) == 'a&amp;b&lt;1&gt;'


def make_transaction_prompt_cli(connection: Any) -> Any:
    return make_repl_cli(
        SimpleNamespace(
            user='alice',
            host='db.example.com',
            dbname='nameprod',
            port=3306,
            socket=None,
            server_info=None,
            conn=connection,
        )
    )


@pytest.mark.parametrize(('status', 'expected'), [(0, ''), (1, '[TX]'), (2, ''), (3, '[TX]'), (9, '[TX]'), (None, '')])
def test_transaction_prompt_reads_refreshed_flag(status: int | None, expected: str) -> None:
    connection = SimpleNamespace(server_status=0 if expected else 1, cursor=pytest.fail)

    def ping() -> None:
        connection.server_status = status

    connection.ping = ping
    cli = make_transaction_prompt_cli(connection)

    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\b', 0)) == expected


@pytest.mark.parametrize('connection', [None, SimpleNamespace(ping=Mock())])
def test_transaction_prompt_handles_unavailable_connection_status(connection: Any) -> None:
    cli = make_transaction_prompt_cli(connection)

    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\b', 0)) == ''


def test_transaction_prompt_handles_missing_connection_attribute() -> None:
    cli = make_transaction_prompt_cli(None)
    del cli.sql_execute.conn

    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\b', 0)) == ''


def test_transaction_prompt_updates_on_new_render() -> None:
    connection = SimpleNamespace(server_status=0, ping=Mock())
    cli = make_transaction_prompt_cli(connection)

    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\b', 0)) == ''
    connection.server_status = 1
    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\b', 1)) == '[TX]'
    connection.server_status = 0
    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\b', 2)) == ''


@pytest.mark.parametrize('status', [0, 1])
@pytest.mark.parametrize(
    ('format_string', 'active', 'idle'),
    [
        (r'\b|\b', '[TX]|[TX]', '|'),
        (r'\\b', r'\b', r'\b'),
        (r'\x1b[31m\b\x1b[0m', '[TX]', ''),
        (r'\<html><b>\b</b>\</html>', '[TX]', ''),
    ],
)
def test_transaction_prompt_preserves_formatting(status: int, format_string: str, active: str, idle: str) -> None:
    cli = make_transaction_prompt_cli(SimpleNamespace(server_status=status, ping=Mock()))

    assert to_plain_text(repl_mode.render_prompt_string(cli, format_string, 0)) == (active if status else idle)


@pytest.mark.parametrize(('format_string', 'expected_calls'), [(r'\b|\b', 1), (r'\\b', 0), ('plain', 0)])
def test_transaction_prompt_pings_only_for_active_escape(format_string: str, expected_calls: int) -> None:
    ping = Mock()
    cli = make_transaction_prompt_cli(SimpleNamespace(server_status=0, ping=ping))

    repl_mode.render_prompt_string(cli, format_string, 0)

    assert ping.call_count == expected_calls


def test_transaction_prompt_reuses_cached_render_without_ping() -> None:
    ping = Mock()
    cli = make_transaction_prompt_cli(SimpleNamespace(server_status=0, ping=ping))

    repl_mode.render_prompt_string(cli, r'\b', 0)
    repl_mode.render_prompt_string(cli, r'\b', 0)

    ping.assert_called_once_with()


@pytest.mark.parametrize('escape', [r'\h', r'\H'])
@pytest.mark.parametrize(
    ('host', 'expected'),
    [('::1', '[::1]:3306'), ('2001:db8::1', '[2001:db8::1]:3306'), ('fe80::1%en0', '[fe80::1%en0]:3306'), ('[::1]', '[::1]:3306')],
)
def test_render_prompt_string_brackets_ipv6_host(escape: str, host: str, expected: str) -> None:
    cli = make_repl_cli(SimpleNamespace(user='alice', host=host, dbname='db', port=3306, socket=None, server_info=None, conn=None))

    prompt = repl_mode.render_prompt_string(cli, escape + r':\p', 0)

    assert to_plain_text(prompt) == expected


@pytest.mark.parametrize('escape', [r'\h', r'\H'])
def test_render_prompt_string_preserves_colon_in_login_path(escape: str) -> None:
    cli = make_repl_cli(SimpleNamespace(user='alice', host='::1', dbname='db', port=3306, socket=None, server_info=None, conn=None))
    cli.login_path = 'prod:readonly'
    cli.login_path_as_host = True

    assert to_plain_text(repl_mode.render_prompt_string(cli, escape, 0)) == 'prod:readonly'


def test_render_prompt_string_includes_current_edit_mode() -> None:
    cli = make_repl_cli(
        SimpleNamespace(
            user='alice',
            host='db.example.com',
            dbname='nameprod',
            port=3306,
            socket=None,
            server_info=SimpleNamespace(species=SimpleNamespace(name='MySQL')),
            conn=None,
        )
    )
    cli.prompt_session = SimpleNamespace(editing_mode=repl_mode.EditingMode.VI)

    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\e', 0)) == 'vi:I'

    cli.prompt_session.editing_mode = repl_mode.EditingMode.EMACS
    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\e', 1)) == 'emacs'

    cli.prompt_session = None
    cli.key_bindings = 'vi'
    assert to_plain_text(repl_mode.render_prompt_string(cli, r'\e', 2)) == 'vi'


def test_render_prompt_string_html() -> None:
    repl_mode.render_prompt_string.cache_clear()

    cli = make_repl_cli(
        SimpleNamespace(
            user='ab',
            host='db.example.com',
            dbname='nameprod',
            port=3306,
            socket=None,
            server_info=SimpleNamespace(species=SimpleNamespace(name='MySQL')),
            conn=None,
        )
    )
    cli.dsn_alias = 'aliasone'

    html_prompt = repl_mode.render_prompt_string(cli, r'\<html><b>\u@\d|\A</b>\</html>', 0)
    assert to_plain_text(html_prompt) == 'ab@nameprod|aliasone'

    bad_html_prompt = repl_mode.render_prompt_string(cli, r'\<html><b>\u', 1)
    assert to_plain_text(bad_html_prompt) == '(cannot parse HTML prompt string)'

    ansi_prompt = repl_mode.render_prompt_string(cli, r'\x1b[31mred\x1b[0m', 2)
    assert to_plain_text(ansi_prompt) == 'red'


def test_render_prompt_string_ansi() -> None:
    repl_mode.render_prompt_string.cache_clear()

    cli = make_repl_cli(
        SimpleNamespace(
            user='ab',
            host='db.example.com',
            dbname='nameprod',
            port=3306,
            socket=None,
            server_info=SimpleNamespace(species=SimpleNamespace(name='MySQL')),
            conn=None,
        )
    )
    cli.dsn_alias = 'aliasone'

    ansi_prompt = repl_mode.render_prompt_string(cli, r'\x1b[31mred\x1b[0m', 2)
    assert to_plain_text(ansi_prompt) == 'red'


@pytest.mark.parametrize('paged', [False, True])
def test_output_results_keeps_state_visible_between_formatting_and_output(monkeypatch: pytest.MonkeyPatch, paged: bool) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    runner = BackgroundRunner(0)
    runner.show_state = True
    runner.interval = 60
    runner.started = 0.0
    runner.visible = True
    cli = make_repl_cli(SimpleNamespace(background_runner=runner))
    cli.main_formatter = TabularOutputFormatter(format_name='csv')
    cli.helpers_style = cli.helpers_warnings_style = None
    cli.explicit_pager = paged
    cli.get_output_margin = lambda status: 0
    monkeypatch.setattr(repl_mode.special_commands, 'is_explorer_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_pager_enabled', lambda: paged)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: False)
    printed: list[str] = []

    def format_result(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        thread = runner._render_thread
        assert thread is not None
        formatted = OutputMixin.format_sqlresult(cli, result, **kwargs)
        assert runner.visible
        assert runner._render_thread is thread

        def consume() -> Iterator[str]:
            assert runner.visible
            assert runner._render_thread is thread
            yield from formatted

        return consume()

    def print_line(line: str, **kwargs: Any) -> None:
        assert not runner.visible
        assert runner._render_thread is None
        printed.append(line)

    cli.format_sqlresult = format_result
    cli.output = lambda *args, **kwargs: OutputMixin.output(cli, *args, **kwargs)
    monkeypatch.setattr(repl_mode.click, 'secho', print_line)
    monkeypatch.setattr(repl_mode.click, 'echo_via_pager', lambda lines: print_line(''.join(lines)))
    try:
        repl_mode._output_results(cli, repl_mode.ReplState(), [SQLResult(header=['id'], rows=[(1,)])], 0.0)
        assert printed == (['"id"\n"1"\n'] if paged else ['"id"', '"1"'])
        assert runner._render_depth == 0
    finally:
        runner.close()


@pytest.mark.parametrize('phase', ['format_sqlresult', 'output'])
@pytest.mark.parametrize('error', [RuntimeError('failed'), KeyboardInterrupt()])
def test_output_results_cleans_up_shared_rendering_scope_on_error(
    monkeypatch: pytest.MonkeyPatch, phase: str, error: BaseException
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    runner = BackgroundRunner(0)
    runner.show_state = True
    runner.interval = 60
    runner.visible = True
    cli = make_repl_cli(SimpleNamespace(background_runner=runner))
    setattr(cli, phase, Mock(side_effect=error))
    try:
        expected = repl_mode.QueryCancelled if isinstance(error, KeyboardInterrupt) else type(error)
        with pytest.raises(expected):
            repl_mode._output_results(cli, repl_mode.ReplState(), [SQLResult(header=['id'], rows=[(1,)])], 0.0, raise_interrupts=True)
        assert not runner.visible
        assert runner._render_thread is None
        assert runner._render_depth == 0
    finally:
        runner.close()


def test_output_results_stops_rendering_before_result_separator(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    runner = BackgroundRunner(0)
    runner.show_state = True
    runner.interval = 60
    cli = make_repl_cli(SimpleNamespace(background_runner=runner))
    separators: list[str] = []

    def format_result(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        assert runner._render_thread is not None
        runner.visible = True
        return iter(['row'])

    def echo(message: str, **kwargs: Any) -> None:
        assert not runner.visible
        assert runner._render_thread is None
        assert runner._render_stop.is_set()
        separators.append(message)

    cli.format_sqlresult = format_result
    cli.echo = echo
    try:
        repl_mode._output_results(cli, repl_mode.ReplState(), [SQLResult(), SQLResult()], 0.0)
        assert separators == ['']
    finally:
        runner.close()


def test_output_results_stops_rendering_before_timing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: True)
    runner = BackgroundRunner(0)
    runner.visible = True
    cli = make_repl_cli(SimpleNamespace(background_runner=runner))

    def timing(message: str) -> None:
        assert not runner.visible
        assert runner._render_stop.is_set()

    cli.output_timing = timing
    try:
        repl_mode._output_results(cli, repl_mode.ReplState(), [SQLResult()], 0.0)
    finally:
        runner.close()


def test_redirecting_without_runner_converts_interrupt_to_local_cancellation() -> None:
    cli = make_repl_cli(SimpleNamespace())

    with pytest.raises(repl_mode.QueryCancelled) as raised:
        with repl_mode._redirecting(cli):
            raise KeyboardInterrupt

    assert not raised.value.disconnected


@pytest.mark.parametrize('redirected', [False, True])
def test_output_results_propagates_interrupt_between_results(monkeypatch: pytest.MonkeyPatch, redirected: bool) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: redirected)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: False)
    cli = make_repl_cli(SimpleNamespace())
    cli.echo = Mock(side_effect=KeyboardInterrupt)
    first = SQLResult(status='first result')
    second = SQLResult(status='second result')
    expected_error = repl_mode.QueryCancelled if redirected else KeyboardInterrupt

    with pytest.raises(expected_error):
        repl_mode._output_results(cli, repl_mode.ReplState(), [first, second], 0.0, raise_interrupts=not redirected)

    cli.echo.assert_called_once_with('')
    assert [result for _, result, _ in cli.output_calls] == [first]


def test_output_results_clears_progress_before_warning_separator(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: True)
    monkeypatch.setattr(repl_mode, 'Cursor', FakeCursorBase)
    runner = BackgroundRunner(0)

    def run(text: str) -> Iterator[SQLResult]:
        assert text == 'SHOW WARNINGS'
        runner.visible = True
        yield SQLResult(status='warning', rows=[('warning text',)])

    cli = make_repl_cli(SimpleNamespace(background_runner=runner, run=run))
    separator_states: list[tuple[str, bool]] = []
    cli.echo = lambda message: separator_states.append((message, runner.visible))
    rows = cast(Any, FakeCursorBase(rowcount=1, warning_count=1))
    try:
        repl_mode._output_results(cli, repl_mode.ReplState(), [SQLResult(rows=rows, status='Query OK')], 0.0)
        assert separator_states == [('', False)]
    finally:
        runner.close()


def test_output_results_covers_watch_warning_timing_beep_and_interrupts(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeSQLExecute:
        def run(self, text: str) -> list[SQLResult]:
            assert text == 'SHOW WARNINGS'
            return [SQLResult(status='warning', rows=[('warn',)])]

    cli = make_repl_cli(FakeSQLExecute())
    cli.auto_vertical_output = True
    cli.prompt_session = FakePromptSession(columns=91)
    cli.beep_after_seconds = 0.1
    state = repl_mode.ReplState()
    format_widths: list[int | None] = []

    def format_sqlresult(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        format_widths.append(kwargs.get('max_width'))
        return iter([result.status_plain or 'row'])

    cli.format_sqlresult = format_sqlresult
    time_values = iter([0.2, 1.0, 2.0, 3.0, 3.2])
    monkeypatch.setattr(repl_mode.time, 'time', lambda: next(time_values))
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: True)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: True)
    monkeypatch.setattr(repl_mode, 'Cursor', FakeCursorBase)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: False)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: status == 'mut')

    results = sqlresult_generator(
        SQLResult(status='watch', command={'name': 'watch', 'seconds': '1'}),
        SQLResult(status='mut', rows=cast(Any, FakeCursorBase(rowcount=1, warning_count=1))),
    )

    repl_mode._output_results(cli, state, results, start=0.0)

    assert state.mutating is True
    assert format_widths[:2] == [91, 91]
    assert cli.prompt_session.output.bell_count == 2
    assert '' in cli.echo_calls
    assert any(is_warnings_style is True for _, _, is_warnings_style in cli.output_calls)
    assert any(is_warnings_style is False for _, is_warnings_style in cli.timing_calls)
    assert any(is_warnings_style is True for _, is_warnings_style in cli.timing_calls)

    cli_interrupt = make_repl_cli(SimpleNamespace())
    cli_interrupt.echo = lambda message, **kwargs: (
        (_ for _ in ()).throw(KeyboardInterrupt()) if message == '' else cli_interrupt.echo_calls.append(str(message))
    )
    cli_interrupt.output = lambda formatted, result, is_warnings_style=False: (_ for _ in ()).throw(KeyboardInterrupt())
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: False)
    monkeypatch.setattr(repl_mode.time, 'time', lambda: 0.0)
    repl_mode._output_results(
        cli_interrupt,
        repl_mode.ReplState(),
        sqlresult_generator(SQLResult(status='first'), SQLResult(status='second')),
        start=0.0,
    )


def test_output_results_handles_abort_default_width_and_bad_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.auto_vertical_output = True
    widths: list[int | None] = []

    def format_sqlresult_with_width(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        widths.append(kwargs.get('max_width'))
        return iter([result.status_plain or 'row'])

    cli.format_sqlresult = format_sqlresult_with_width
    monkeypatch.setattr(repl_mode, 'Cursor', FakeCursorBase)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: status == 'select')
    monkeypatch.setattr(repl_mode, 'confirm', lambda text: False)
    repl_mode._output_results(
        cli,
        repl_mode.ReplState(),
        sqlresult_generator(SQLResult(status='select', rows=cast(Any, FakeCursorBase(rowcount=1001)))),
        start=0.0,
    )
    assert 'The result set has more than 1000 rows.' in cli.echo_calls
    assert 'Aborted!' in cli.echo_calls

    repl_mode._output_results(
        cli,
        repl_mode.ReplState(),
        sqlresult_generator(SQLResult(status='ok')),
        start=0.0,
    )
    assert widths[-1] == repl_mode.DEFAULT_WIDTH

    monkeypatch.setattr(repl_mode, 'is_select', lambda status: False)
    with pytest.raises(SystemExit):
        repl_mode._output_results(
            cli,
            repl_mode.ReplState(),
            sqlresult_generator(
                SQLResult(status='watch', command={'name': 'watch', 'seconds': '1'}),
                SQLResult(status='watch', command={'name': 'watch', 'seconds': 'bad'}),
            ),
            start=0.0,
        )


def test_output_results_moves_set_buffer_command_to_repl_state() -> None:
    cli = make_repl_cli(SimpleNamespace())
    state = repl_mode.ReplState()
    result = SQLResult(
        status='Error: /favorite eval is only available in the interactive REPL.',
        command={'name': 'set_buffer', 'text': 'select 1'},
    )

    repl_mode._output_results(cli, state, iter([result]), start=0.0)

    assert state.buffer_text == 'select 1'
    assert cli.output_calls == []


@pytest.mark.parametrize('rows', [['first', 'second'], ['first', '', 'last'], ['first', '']])
def test_source_pager_preserves_only_requested_line_breaks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], rows: list[str]
) -> None:
    cli = make_repl_cli(SimpleNamespace())
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    cli.format_sqlresult = lambda result, **kwargs: iter(rows)
    results = sqlresult_generator(SQLResult(command={'name': 'source_page'}), SQLResult())

    repl_mode._output_results(cli, repl_mode.ReplState(), results, start=0.0)

    assert capsys.readouterr().out == '\n'.join(rows) + '\n'


@pytest.mark.parametrize('error', [ValueError('query failed'), KeyboardInterrupt()])
@pytest.mark.parametrize('started', [True, False])
def test_source_pager_finishes_partial_output_on_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: BaseException, started: bool
) -> None:
    cli = make_repl_cli(SimpleNamespace())
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    cli.format_sqlresult = lambda result, **kwargs: iter(['a', 'b'])

    def results() -> Iterator[SQLResult]:
        yield SQLResult(command={'name': 'source_page'})
        if started:
            yield SQLResult()
        raise error

    if isinstance(error, KeyboardInterrupt):
        repl_mode._output_results(cli, repl_mode.ReplState(), results(), start=0.0)
    else:
        with pytest.raises(ValueError, match='query failed'):
            repl_mode._output_results(cli, repl_mode.ReplState(), results(), start=0.0)

    assert capsys.readouterr().out == ('a\nb\n' if started else '')


def test_output_results_pages_entire_source_with_show_and_timing(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.format_sqlresult = lambda result, **kwargs: iter([f'table:{result.status_plain}'])
    state = repl_mode.ReplState()
    pager_calls: list[str] = []
    monkeypatch.setattr(repl_mode.click, 'echo_via_pager', lambda output: pager_calls.append(''.join(output)))
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: True)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'write_tee', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_once', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_pipe_once', lambda line: None)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: False)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: status == 'second')
    times = iter([1.0, 2.0, 3.0, 4.0])
    monkeypatch.setattr(repl_mode.time, 'time', lambda: next(times))

    results = sqlresult_generator(
        SQLResult(command={'name': 'source_page'}),
        SQLResult(command={'name': 'source_show', 'text': 'select 1;'}),
        SQLResult(status='first'),
        SQLResult(command={'name': 'source_show', 'text': 'select 2;'}),
        SQLResult(status='second'),
    )
    repl_mode._output_results(cli, state, results, start=0.0)

    assert pager_calls == ['> select 1;\ntable:first\nfirst\nTime: 1.000s\n> select 2;\n\ntable:second\nsecond\nTime: 1.000s']
    assert state.mutating is True
    assert cli.output_calls == []


def test_output_results_stops_source_when_pager_exits_early(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.format_sqlresult = lambda result, **kwargs: iter([result.status_plain or ''])
    executed: list[int] = []
    closed: list[bool] = []

    def source_results() -> Generator[SQLResult, None, None]:
        try:
            yield SQLResult(command={'name': 'source_page'})
            executed.append(1)
            yield SQLResult(status='first')
            executed.append(2)
            yield SQLResult(status='second')
        finally:
            closed.append(True)

    def stop_pager(output: Generator[str, None, None]) -> None:
        assert next(output) == 'first'

    monkeypatch.setattr(repl_mode.click, 'echo_via_pager', stop_pager)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'write_tee', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_once', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_pipe_once', lambda line: None)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: False)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)

    repl_mode._output_results(cli, repl_mode.ReplState(), source_results(), start=0.0)

    assert executed == [1]
    assert closed == [True]


def test_source_pager_suppresses_query_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = BackgroundRunner(0)
    runner.show_state = True
    cli = make_repl_cli(SimpleNamespace(background_runner=runner))
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)

    def pager(output: Any) -> None:
        assert runner._suppressed == 1
        with runner.rendering():
            assert runner._render_thread is None

    monkeypatch.setattr(repl_mode.click, 'echo_via_pager', pager)

    # The real paged generator supports close(), including on early pager exit.
    def paged(*args: Any) -> Generator[str, None, None]:
        yield 'row'

    monkeypatch.setattr(repl_mode, '_single_paged_output_results', paged)
    try:
        results = [SQLResult(command={'name': 'source_page'})]
        repl_mode._output_results(cli, repl_mode.ReplState(), results, 0.0)
        assert runner._suppressed == 0
    finally:
        runner.close()


def test_output_results_redirect_bypasses_source_pager(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: True)
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: False)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: False)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)
    monkeypatch.setattr(
        repl_mode.click,
        'echo_via_pager',
        lambda output: (_ for _ in ()).throw(AssertionError('pager should not run')),
    )

    repl_mode._output_results(
        cli,
        repl_mode.ReplState(),
        sqlresult_generator(SQLResult(command={'name': 'source_page'}), SQLResult(status='result')),
        start=0.0,
    )

    assert cli.output_calls == [(['None', 'result'], SQLResult(status='result'), False)]
    assert cli.echo_calls == []


def test_output_results_handles_empty_source_show_and_pager_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    shown: list[str] = []
    monkeypatch.setattr(repl_mode.click, 'secho', lambda message: shown.append(message))
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)

    repl_mode._output_results(cli, repl_mode.ReplState(), iter([]), start=0.0)
    repl_mode._output_results(
        cli,
        repl_mode.ReplState(),
        iter([SQLResult(command={'name': 'source_show', 'text': 'select 1;'})]),
        start=0.0,
    )
    monkeypatch.setattr(
        repl_mode.click,
        'echo_via_pager',
        lambda output: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    repl_mode._output_results(
        cli,
        repl_mode.ReplState(),
        iter([SQLResult(command={'name': 'source_page'})]),
        start=0.0,
    )

    assert shown == ['> select 1;']


def patch_single_paged_output_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'write_tee', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_once', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_pipe_once', lambda line: None)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)


def test_single_paged_output_reports_final_streaming_count(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_explorer_output', lambda: False)
    cli.main_formatter = TabularOutputFormatter(format_name='csv')
    cli.helpers_style = cli.helpers_warnings_style = None
    cli.format_sqlresult = lambda *args, **kwargs: OutputMixin.format_sqlresult(cli, *args, **kwargs)
    result = SQLExecute.__new__(SQLExecute).get_result(make_streaming_cursor([(1,), (2,)]))

    output = list(repl_mode._single_paged_output_results(cli, repl_mode.ReplState(), iter([result]), 0))

    assert output[-1] == '2 rows in set\n'


def test_single_paged_output_handles_set_buffer_command() -> None:
    cli = make_repl_cli(SimpleNamespace())
    state = repl_mode.ReplState()

    output = list(
        repl_mode._single_paged_output_results(
            cli,
            state,
            iter([SQLResult(command={'name': 'set_buffer', 'text': 'select 1'})]),
            start=0.0,
        )
    )

    assert state.buffer_text == 'select 1'
    assert output == []


def test_single_paged_output_handles_watch_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.time, 'time', lambda: 2.0)

    output = list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([
                SQLResult(status='first watch', command={'name': 'watch', 'seconds': '1'}),
                SQLResult(status='second watch', command={'name': 'watch', 'seconds': '1'}),
                SQLResult(status='bad watch', command={'name': 'watch', 'seconds': 'bad'}),
            ]),
            start=0.0,
        )
    )

    assert output[-1].startswith('Invalid watch sleep time provided')


def test_single_paged_output_uses_terminal_width(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.auto_vertical_output = True
    cli.prompt_session = FakePromptSession(columns=91)
    widths: list[int | None] = []

    def format_sqlresult(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        widths.append(kwargs.get('max_width'))
        return iter([result.status_plain or 'row'])

    cli.format_sqlresult = format_sqlresult
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.time, 'time', lambda: 0.0)

    list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([SQLResult(status='result')]),
            start=0.0,
        )
    )

    assert widths == [91]


def test_single_paged_output_uses_default_width_without_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.auto_vertical_output = True
    widths: list[int | None] = []

    def format_sqlresult(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        widths.append(kwargs.get('max_width'))
        return iter([result.status_plain or 'row'])

    cli.format_sqlresult = format_sqlresult
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.time, 'time', lambda: 0.0)

    list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([SQLResult(status='default width')]),
            start=0.0,
        )
    )

    assert widths[-1] == repl_mode.DEFAULT_WIDTH


def test_single_paged_output_beeps_after_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.prompt_session = FakePromptSession()
    cli.beep_after_seconds = 0.5
    patch_single_paged_output_runtime(monkeypatch)
    monkeypatch.setattr(repl_mode.time, 'time', lambda: 1.0)

    list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([SQLResult(status='result')]),
            start=0.0,
        )
    )

    assert cli.prompt_session.output.bell_count == 1


def make_single_paged_warning_cli(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    class FakeSQLExecute:
        def run(self, query: str) -> list[SQLResult]:
            assert query == 'SHOW WARNINGS'
            return [SQLResult(status='warning')]

    cli = make_repl_cli(FakeSQLExecute())

    def format_sqlresult(result: SQLResult, **kwargs: Any) -> Iterator[str]:
        prefix = 'warning' if kwargs.get('is_warnings_style') else 'result'
        return iter([f'{prefix} row'])

    cli.format_sqlresult = format_sqlresult
    times = iter([1.0, 2.0, 3.0])
    monkeypatch.setattr(repl_mode.time, 'time', lambda: next(times))
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_show_warnings_enabled', lambda: True)
    monkeypatch.setattr(repl_mode.special_commands, 'write_tee', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_once', lambda line: None)
    monkeypatch.setattr(repl_mode.special_commands, 'write_pipe_once', lambda line: None)
    monkeypatch.setattr(repl_mode, 'Cursor', FakeCursorBase)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)
    rows = cast(Any, FakeCursorBase(rowcount=1, warning_count=1))
    return cli, rows


def test_single_paged_output_renders_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    cli, rows = make_single_paged_warning_cli(monkeypatch)

    output = list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([SQLResult(status='result', rows=rows)]),
            start=0.0,
        )
    )

    assert output == [
        'result row\n',
        'result\n',
        '\n',
        'warning row\n',
        'warning\n',
    ]


def test_single_paged_output_reports_warning_timing(monkeypatch: pytest.MonkeyPatch) -> None:
    cli, rows = make_single_paged_warning_cli(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: True)

    output = list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([SQLResult(status='result', rows=rows)]),
            start=0.0,
        )
    )

    assert output[-1] == 'Time: 1.000s\n'


def test_single_paged_output_writes_warning_rows_to_output_sinks(monkeypatch: pytest.MonkeyPatch) -> None:
    cli, rows = make_single_paged_warning_cli(monkeypatch)
    writes: list[tuple[str, str]] = []
    monkeypatch.setattr(repl_mode.special_commands, 'write_tee', lambda line: writes.append(('tee', line)))
    monkeypatch.setattr(repl_mode.special_commands, 'write_once', lambda line: writes.append(('once', line)))
    monkeypatch.setattr(repl_mode.special_commands, 'write_pipe_once', lambda line: writes.append(('pipe', line)))

    list(
        repl_mode._single_paged_output_results(
            cli,
            repl_mode.ReplState(),
            iter([SQLResult(status='result', rows=rows)]),
            start=0.0,
        )
    )

    assert writes == [
        ('tee', 'result row'),
        ('once', 'result row'),
        ('pipe', 'result row'),
        ('tee', 'warning row'),
        ('once', 'warning row'),
        ('pipe', 'warning row'),
    ]


def test_one_iteration_prefills_and_clears_pending_buffer_text(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    cli = make_repl_cli(SimpleNamespace())
    cli.prompt_session = FakePromptSession([''])
    state = repl_mode.ReplState(buffer_text='select 1')

    repl_mode._one_iteration(cli, state)

    assert cli.prompt_session.prompt_calls[0]['default'] == 'select 1'
    assert state.buffer_text is None
    assert cli.query_history == []


def test_keepalive_hook_covers_threshold_and_errors() -> None:
    cli = make_repl_cli(SimpleNamespace(conn=FakeConnection()))
    repl_mode._keepalive_hook(cli, None)
    assert cli._keepalive_counter == 0

    cli.keepalive_ticks = 0
    repl_mode._keepalive_hook(cli, None)
    assert cli._keepalive_counter == 0

    cli.keepalive_ticks = 1
    repl_mode._keepalive_hook(cli, None)
    assert cli._keepalive_counter == 1
    repl_mode._keepalive_hook(cli, None)
    assert cli._keepalive_counter == 0

    cli.sql_execute.conn = FakeConnection(ping_exc=RuntimeError('boom'))
    repl_mode._keepalive_hook(cli, None)
    repl_mode._keepalive_hook(cli, None)
    assert any('keepalive ping error' in call[0][0] for call in cli.logger.debug_calls)


def test_build_prompt_session_covers_toolbar_modes_and_editing_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_kwargs: list[dict[str, Any]] = []
    toolbar_help: list[bool] = []

    def fake_prompt_session(**kwargs: Any) -> FakePromptSession:
        captured_kwargs.append(kwargs)
        return FakePromptSession()

    monkeypatch.setattr(repl_mode, 'PromptSession', fake_prompt_session)
    monkeypatch.setattr(repl_mode, 'style_factory_prompt_toolkit', lambda *args, **kwargs: 'style')
    monkeypatch.setattr(repl_mode, 'repl_is_multiline', lambda mycli: False)

    def fake_toolbar_tokens(mycli: Any, show_help: Any, fmt: str, custom_toolbar: Any) -> str:
        toolbar_help.append(show_help())
        assert callable(custom_toolbar)
        return 'toolbar'

    monkeypatch.setattr(repl_mode, 'create_toolbar_tokens_func', fake_toolbar_tokens)

    cli = make_repl_cli(SimpleNamespace())
    state = repl_mode.ReplState()
    cli.toolbar_format = 'none'
    cli.key_bindings = 'vi'
    cli.wider_completion_menu = True
    repl_mode._build_prompt_session(cli, state, history=cast(Any, 'history'), key_bindings=cast(Any, 'bindings'))
    first_kwargs = captured_kwargs[-1]
    assert first_kwargs['bottom_toolbar'] is None
    assert first_kwargs['complete_style'] == repl_mode.CompleteStyle.MULTI_COLUMN
    assert first_kwargs['editing_mode'] == repl_mode.EditingMode.VI
    assert cli.prompt_session.app.ttimeoutlen == cli.vi_ttimeoutlen

    cli.toolbar_format = 'default'
    cli.key_bindings = 'emacs'
    cli.wider_completion_menu = False
    state.iterations = 0
    repl_mode._build_prompt_session(cli, state, history=cast(Any, 'history'), key_bindings=cast(Any, 'bindings'))
    latest_kwargs = captured_kwargs[-1]
    assert latest_kwargs['bottom_toolbar'] == 'toolbar'
    assert latest_kwargs['complete_style'] == repl_mode.CompleteStyle.COLUMN
    assert latest_kwargs['editing_mode'] == repl_mode.EditingMode.EMACS
    assert toolbar_help == [True]
    assert cli.prompt_session.app.ttimeoutlen == cli.emacs_ttimeoutlen
    assert latest_kwargs['prompt_continuation'](4, 0, 0) == [('class:continuation', '  > ')]


def test_one_iteration_handles_prompt_interrupt_empty_editor_clip_and_clip_true(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    cli = make_repl_cli(SimpleNamespace(run=lambda text: iter([SQLResult(status='ok')]), conn=FakeConnection()))
    cli.keepalive_ticks = 1
    cli.prompt_session = FakePromptSession([KeyboardInterrupt(), '   ', 'edit-error', 'clip-error', 'clip-stop'])

    repl_mode._one_iteration(cli, repl_mode.ReplState())
    assert cli.query_history == []

    repl_mode._one_iteration(cli, repl_mode.ReplState())
    assert cli.query_history == []
    inputhook = cli.prompt_session.prompt_calls[-1]['inputhook']
    assert inputhook is not None
    inputhook(None)

    monkeypatch.setattr(repl_mode, 'handle_editor_command', lambda *args: (_ for _ in ()).throw(RuntimeError('edit boom')))
    repl_mode._one_iteration(cli, repl_mode.ReplState())
    assert 'edit boom' in cli.echo_calls[-1]

    monkeypatch.setattr(repl_mode, 'handle_editor_command', lambda mycli, text, inputhook, loaded_message_fn: text)
    monkeypatch.setattr(repl_mode, 'handle_clip_command', lambda mycli, text: (_ for _ in ()).throw(RuntimeError('clip boom')))
    repl_mode._one_iteration(cli, repl_mode.ReplState())
    assert 'clip boom' in cli.echo_calls[-1]

    monkeypatch.setattr(repl_mode, 'handle_clip_command', lambda mycli, text: True)
    repl_mode._one_iteration(cli, repl_mode.ReplState())
    assert cli.query_history == []


def test_one_iteration_covers_llm_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    click_output: list[str] = []
    monkeypatch.setattr(repl_mode.click, 'echo', lambda message='', **kwargs: click_output.append(str(message)))
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: True)
    monkeypatch.setattr(repl_mode.special_commands, 'is_llm_command', lambda text: text.startswith('/llm'))

    class FakeSQLExecute:
        def __init__(self) -> None:
            self.dbname = 'db'
            self.conn = FakeConnection(cursor_value='cursor')

        def run(self, text: str) -> Iterator[SQLResult]:
            return iter([SQLResult(status=f'ran:{text}')])

    monkeypatch.setattr(
        repl_mode.special_commands,
        'handle_llm',
        lambda text, cur, dbname, field_truncate, section_truncate: ('context', 'select 1', 1.25),
    )
    cli = make_repl_cli(FakeSQLExecute())
    cli.prompt_session = FakePromptSession(['/llm ask', 'select 1'])
    repl_mode._one_iteration(
        cli,
        repl_mode.ReplState(),
    )
    assert click_output[:3] == ['LLM Response:', 'context', '---']
    assert cli.output_calls[0][0] == ['None', 'ran:select 1']

    cli_finish = make_repl_cli(FakeSQLExecute())
    cli_finish.prompt_session = FakePromptSession(['/llm finish'])
    cli_finish.format_sqlresult = lambda result, **kwargs: iter([result.status_plain or 'row'])
    monkeypatch.setattr(
        repl_mode.special_commands,
        'handle_llm',
        lambda *args, **kwargs: (_ for _ in ()).throw(repl_mode.special_commands.FinishIteration(iter([SQLResult(status='done')]))),
    )
    repl_mode._one_iteration(cli_finish, repl_mode.ReplState())
    assert cli_finish.output_calls[0][0] == ['done']

    cli_empty = make_repl_cli(FakeSQLExecute())
    cli_empty.prompt_session = FakePromptSession(['/llm empty'])
    monkeypatch.setattr(
        repl_mode.special_commands,
        'handle_llm',
        lambda *args, **kwargs: (_ for _ in ()).throw(repl_mode.special_commands.FinishIteration(None)),
    )
    repl_mode._one_iteration(cli_empty, repl_mode.ReplState())
    assert cli_empty.output_calls == []

    cli_err = make_repl_cli(FakeSQLExecute())
    cli_err.prompt_session = FakePromptSession(['/llm err'])
    monkeypatch.setattr(
        repl_mode.special_commands,
        'handle_llm',
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('llm boom')),
    )
    repl_mode._one_iteration(cli_err, repl_mode.ReplState())
    assert 'llm boom' in cli_err.echo_calls[-1]

    cli_interrupt = make_repl_cli(FakeSQLExecute())
    cli_interrupt.prompt_session = FakePromptSession(['/llm stop'])
    monkeypatch.setattr(
        repl_mode.special_commands,
        'handle_llm',
        lambda *args, **kwargs: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    repl_mode._one_iteration(cli_interrupt, repl_mode.ReplState())
    assert cli_interrupt.output_calls == []

    cli_quiet = make_repl_cli(FakeSQLExecute())
    cli_quiet.prompt_session = FakePromptSession(['/llm quiet', 'select 2'])
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: False)
    monkeypatch.setattr(
        repl_mode.special_commands,
        'handle_llm',
        lambda text, cur, dbname, field_truncate, section_truncate: ('', 'select 2', 0.5),
    )
    repl_mode._one_iteration(cli_quiet, repl_mode.ReplState())
    assert cli_quiet.output_calls[0][0] == ['None', 'ran:select 2']


@pytest.mark.parametrize(
    'text, expected',
    [
        ('', True),
        ('  ', True),
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'new'", True),
        ('alter user root identified by "pw"', True),
        ("SET PASSWORD = 'newpass'", True),
        ("set password = 'newpass'", True),
        ('quit', True),
        ('exit', True),
        ('/q', True),
        ('SELECT 1', False),
        ('DROP TABLE t', False),
        ('USE mydb', False),
        ('SHOW DATABASES', False),
    ],
)
def test_is_sandbox_allowed(text: str, expected: bool) -> None:
    from mycli.packages.utils.sql_utils import is_sandbox_allowed

    assert is_sandbox_allowed(text) is expected


@pytest.mark.parametrize(
    'text, expected',
    [
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'new'", True),
        ("SET PASSWORD = 'newpass'", True),
        ('SELECT 1', False),
        ('quit', False),
    ],
)
def test_is_password_change(text: str, expected: bool) -> None:
    from mycli.packages.utils.sql_utils import is_password_change

    assert is_password_change(text) is expected


@pytest.mark.parametrize(
    'text, expected',
    [
        ("ALTER USER 'root'@'localhost' IDENTIFIED BY 'newpass'", 'newpass'),
        ("SET PASSWORD = 'secret123'", 'secret123'),
        ("ALTER USER root IDENTIFIED BY 'p@ss w0rd!'", 'p@ss w0rd!'),
        ('ALTER USER root IDENTIFIED WITH mysql_native_password', None),
        ('SELECT 1', None),
    ],
)
def test_extract_new_password(text: str, expected: str | None) -> None:
    from mycli.packages.utils.sql_utils import extract_new_password

    assert extract_new_password(text) == expected


def test_one_iteration_blocks_disallowed_in_sandbox_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        def __init__(self) -> None:
            self.dbname = 'db'
            self.connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            return iter([SQLResult(status=f'ran:{text}')])

    cli = make_repl_cli(FakeSQLExecute())
    cli.sandbox_mode = True

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 1')
    assert any('ERROR 1820' in msg for msg in cli.echo_calls)
    assert not cli.query_history


def test_one_iteration_allows_alter_user_in_sandbox_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        def __init__(self) -> None:
            self.dbname = 'db'
            self.connection_id = 0
            self.password = 'old'
            self.connect_calls: list[bool] = []

        def connect(self) -> None:
            self.connect_calls.append(True)

        def run(self, text: str) -> Iterator[SQLResult]:
            return iter([SQLResult(status='OK')])

    sql_execute = FakeSQLExecute()
    cli = make_repl_cli(sql_execute)
    cli.sandbox_mode = True
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), "ALTER USER 'root'@'localhost' IDENTIFIED BY 'newpass'")
    assert cli.sandbox_mode is False
    assert sql_execute.password == 'newpass'
    assert sql_execute.connect_calls == [True]
    assert any('Reconnected' in msg for msg in cli.echo_calls)


def test_one_iteration_sandbox_reconnect_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        def __init__(self) -> None:
            self.dbname = 'db'
            self.connection_id = 0
            self.password = 'old'

        def connect(self) -> None:
            raise RuntimeError('connection refused')

        def run(self, text: str) -> Iterator[SQLResult]:
            return iter([SQLResult(status='OK')])

    sql_execute = FakeSQLExecute()
    cli = make_repl_cli(sql_execute)
    cli.sandbox_mode = True
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), "ALTER USER 'root'@'localhost' IDENTIFIED BY 'newpass'")
    assert cli.sandbox_mode is False
    assert any('reconnection failed' in msg for msg in cli.echo_calls)


def test_one_iteration_enters_sandbox_mode_on_must_change_password_error(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            raise pymysql.OperationalError(repl_mode.MUST_CHANGE_PASSWORD, 'must change password')

    cli = make_repl_cli(FakeSQLExecute())

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 1')

    assert cli.sandbox_mode is True
    assert any('ERROR 1820' in msg for msg in cli.echo_calls)
    assert cli.query_history[-1].query == 'SELECT 1'
    assert cli.query_history[-1].successful is False


def test_one_iteration_covers_redirect_destructive_success_refresh_and_logfile(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        def __init__(self) -> None:
            self.dbname: str | None = 'db'
            self.connection_id = 0
            self.calls: list[str] = []

        def connect(self) -> None:
            self.calls.append('connect')

        def run(self, text: str) -> Iterator[SQLResult]:
            self.calls.append(text)
            return iter([SQLResult(status='DROP 1')])

    sql_execute = FakeSQLExecute()
    cli = make_repl_cli(sql_execute)
    cli.completion_refresher = SimpleNamespace(stop=lambda: sql_execute.calls.append('stop'))
    cli.logfile = False
    cli.destructive_warning = True
    monkeypatch.setattr(repl_mode, 'is_redirect_command', lambda text: text == 'redirect')
    monkeypatch.setattr(repl_mode, 'get_redirect_components', lambda text: ('dropdb', 'tee', '>', 'out.txt'))
    redirects: list[tuple[Any, ...]] = []
    monkeypatch.setattr(io_commands, 'set_redirect', lambda *args, **kwargs: redirects.append(args))
    monkeypatch.setattr(
        repl_mode,
        'confirm_destructive_query',
        lambda keywords, text: None if text == 'dropdb' else (True if text == 'approved' else False),
    )
    monkeypatch.setattr(repl_mode, 'is_dropping_database', lambda text, dbname: text == 'dropdb')
    monkeypatch.setattr(repl_mode, 'need_completion_refresh', lambda text: text == 'dropdb')
    monkeypatch.setattr(repl_mode, 'need_completion_reset', lambda text: text == 'dropdb')
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: True)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'redirect')
    assert redirects == [('tee', '>', 'out.txt')]
    assert cli.refresh_calls == [True]
    assert cli.query_history[-1].query == 'dropdb'
    assert cli.query_history[-1].successful is True
    assert cli.query_history[-1].mutating is True
    assert sql_execute.dbname is None
    assert sql_execute.calls == ['stop', 'dropdb', 'connect']
    assert 'Warning: This query was not logged.' in cli.echo_calls

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'approved')
    assert 'Your call!' in cli.echo_calls

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'denied')
    assert 'Wise choice!' in cli.echo_calls


@pytest.mark.parametrize(
    ('destructive_warning', 'answer', 'expected_questions', 'expected_runs'),
    [
        (True, True, 1, ['/f cleanup']),
        (True, False, 1, []),
        (False, False, 0, ['/f cleanup']),
    ],
)
def test_one_iteration_confirms_destructive_favorite_query_once(
    monkeypatch: pytest.MonkeyPatch,
    destructive_warning: bool,
    answer: bool,
    expected_questions: int,
    expected_runs: list[str],
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    monkeypatch.setattr(repl_mode, 'confirm_destructive_query', interactive_utils.confirm_destructive_query)
    monkeypatch.setattr(interactive_utils.sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    prompt = Mock(return_value=answer)
    monkeypatch.setattr(interactive_utils, 'prompt', prompt)
    favorite_queries = FavoriteQueries({'favorite_queries': {'cleanup': 'delete from t; drop table t'}})
    monkeypatch.setattr(FavoriteQueries, 'instance', favorite_queries, raising=False)
    run = Mock(return_value=iter([]))
    cli = make_repl_cli(SimpleNamespace(dbname='db', connection_id=0, run=run))
    cli.destructive_warning = destructive_warning
    cli.destructive_keywords = ['delete', 'drop']

    repl_mode._one_iteration(cli, repl_mode.ReplState(), '/f cleanup')

    assert prompt.call_count == expected_questions
    assert run.call_args_list == [call(text) for text in expected_runs]


def test_one_iteration_restarts_completions_when_active_database_drop_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            raise pymysql.OperationalError(1064, 'drop failed')

    cli = make_repl_cli(FakeSQLExecute())
    monkeypatch.setattr(repl_mode, 'is_dropping_database', lambda text, dbname: True)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'drop database db')

    assert cli.completion_stop_calls == [True]
    assert cli.refresh_calls == [False]
    assert cli.sql_execute.dbname == 'db'


@pytest.mark.parametrize(
    ('terminator', 'setter_name'),
    [(r'\x', 'set_explorer_output'), (r'\G', 'set_expanded_output')],
)
def test_one_iteration_runs_polars_transform_and_preserves_full_command(
    monkeypatch: pytest.MonkeyPatch,
    terminator: str,
    setter_name: str,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def __init__(self) -> None:
            self.calls: list[str] = []

        def run(self, text: str) -> Iterator[SQLResult]:
            self.calls.append(text)
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    sql_execute = FakeSQLExecute()
    cli = make_repl_cli(sql_execute)
    transform = object()
    prepare_calls: list[tuple[str, str]] = []
    run_calls: list[tuple[object, str, float, int, str]] = []
    output_flags: list[bool] = []
    hook_calls: list[tuple[str, str]] = []

    def prepare(sql: str, expression: str) -> object:
        prepare_calls.append((sql, expression))
        return transform

    def run(
        received_transform: object,
        results: Iterator[SQLResult],
        *,
        image_protocol: str,
        plot_scale_factor: float,
        plot_ppi: int,
        plot_theme: str,
        allow_plots: bool,
    ) -> SQLResult:
        assert allow_plots
        run_calls.append((received_transform, image_protocol, plot_scale_factor, plot_ppi, plot_theme))
        assert list(results) == [SQLResult(header=['id'], rows=[(1,)])]
        return SQLResult(header=['count'], rows=[(1,)])

    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', prepare)
    monkeypatch.setattr(repl_mode, 'run_polars_transform', run)
    monkeypatch.setattr(repl_mode.special_commands, setter_name, output_flags.append)

    monkeypatch.setattr(
        repl_mode.special_commands,
        'run_post_redirect_hook',
        lambda command, filename: hook_calls.append((command, filename)),
    )
    cli.post_redirect_command = 'post {}'
    cli.image_protocol = 'iterm2'
    cli.plot_scale_factor = 1.5
    cli.plot_ppi = 144
    cli.plot_theme = 'dark'

    command = f'SELECT * FROM orders .| df.group_by(\'customer_id\').len() {terminator}'
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert sql_execute.calls == ['SELECT * FROM orders']
    assert prepare_calls == [('SELECT * FROM orders', "df.group_by('customer_id').len()")]
    assert run_calls == [(transform, 'iterm2', 1.5, 144, 'dark')]
    assert output_flags == [True]
    assert hook_calls == []
    assert cli.log_queries == [command]
    assert cli.query_history[-1].query == command
    assert cli.query_history[-1].successful is True
    assert cli.output_calls[-1][1] == SQLResult(header=['count'], rows=[(1,)])


@pytest.mark.parametrize(
    ('sql', 'suffix'),
    [
        (r"SELECT 'can\'t';", ''),
        (r"SELECT 'can\'t'", ' .| df'),
        ("SELECT 'literal .| df .> output.parquet $| cat $> output.csv'", ''),
    ],
)
def test_one_iteration_respects_mysql_quoted_strings(monkeypatch: pytest.MonkeyPatch, sql: str, suffix: str) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    result = SQLResult(header=['value'], rows=[('value',)])
    execute = SimpleNamespace(dbname='db', connection_id=0, run=Mock(return_value=iter([result])))
    cli = make_repl_cli(execute)
    prepare = Mock(return_value=object())
    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', prepare)
    monkeypatch.setattr(repl_mode, 'run_polars_transform', Mock(return_value=result))

    repl_mode._one_iteration(cli, repl_mode.ReplState(), sql + suffix)

    execute.run.assert_called_once_with(sql)
    if suffix:
        prepare.assert_called_once_with(sql, 'df')
    else:
        prepare.assert_not_called()
    assert cli.query_history[-1].successful


@pytest.mark.parametrize('command', ['SELECT 1 .| df', 'SELECT 1 .| df .> result.parquet', 'SELECT 1 .> result.parquet'])
def test_polars_pipeline_shows_transforming_state(monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    runner = BackgroundRunner(0)
    runner.show_state = True
    rendered = Event()
    states: list[str] = []

    def display(elapsed: float, state: str) -> None:
        states.append(state)
        rendered.set()

    monkeypatch.setattr(runner, '_display', display)
    monkeypatch.setattr(repl_mode.special_commands, 'run_post_redirect_hook', lambda *args: None)
    sql = SimpleNamespace(dbname='db', connection_id=0, background_runner=runner, run=lambda text: iter(()))
    cli = make_repl_cli(sql)
    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', lambda *args: object())

    def transform(*args: Any, **kwargs: Any) -> SQLResult:
        runner.call(lambda: None)
        assert rendered.wait(2)
        return SQLResult(header=['id'], rows=[(1,)])

    monkeypatch.setattr(repl_mode, 'run_polars_transform', transform)
    try:
        repl_mode._one_iteration(cli, repl_mode.ReplState(), command)
        assert cli.query_history[-1].successful
        assert states and all(state == 'transforming' for state in states)
        assert runner._render_thread is None
        assert runner._render_state == repl_mode.QueryState.RENDERING
    finally:
        runner.close()


@pytest.mark.skipif(os.name == 'nt', reason='Uses a POSIX shell pipeline')
@pytest.mark.parametrize('suffix', ['$| cat $>', '$>', '$>>', '$| cat $>>'])
def test_transform_shell_redirect_writes_formatted_transformed_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    suffix: str,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', io_commands.is_redirected)
    monkeypatch.setattr(repl_mode.special_commands, 'is_explorer_output', lambda: False)
    sql = SimpleNamespace(dbname='db', connection_id=0, run=Mock(return_value=iter([SQLResult(header=['id'], rows=[(1,), (2,)])])))
    cli = make_repl_cli(sql)
    cli.redirect_formatter = TabularOutputFormatter(format_name='csv')
    cli.helpers_style = None
    cli.helpers_warnings_style = None
    cli.prompt_toolkit_style = None
    cli.explicit_pager = False
    cli.get_output_margin = lambda status: 0
    cli.format_sqlresult = lambda *args, **kwargs: OutputMixin.format_sqlresult(cli, *args, **kwargs)
    cli.output = lambda *args, **kwargs: OutputMixin.output(cli, *args, **kwargs)
    destination = tmp_path / 'result rows.csv'
    destination.write_text('old\n')
    hook = Mock()
    monkeypatch.setattr(io_commands, '_run_post_redirect_hook', hook)
    command = f'SELECT id FROM orders .| df.head(1) {suffix} "{destination}"'

    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert cli.query_history[-1].successful, cli.echo_calls
    sql.run.assert_called_once_with('SELECT id FROM orders')
    assert cli.log_queries == [command]
    assert cli.query_history[-1].query == command
    assert destination.read_text().splitlines() == (['old'] if suffix.endswith('>>') else []) + ['"id"', '"1"']
    hook.assert_called_once_with(None, str(destination))
    assert not io_commands.is_redirected()


@pytest.mark.parametrize('error', [pymysql.err.InterfaceError(0, ''), pymysql.err.OperationalError(2006, 'lost')])
def test_transform_redirect_survives_database_reconnect(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    error: Exception,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    sql = SimpleNamespace(dbname='db', run=Mock(side_effect=[error, iter([SQLResult(header=['id'], rows=[(1,)])])]))
    cli = make_repl_cli(sql)
    cli.reconnect = Mock(return_value=True)
    output = tmp_path / 'out.csv'
    command = f'SELECT 1 .| df $> "{output}"'

    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert cli.query_history[-1].successful, cli.echo_calls
    assert cli.query_history[-1].query == command
    assert cli.log_queries == [command, command]
    assert output.exists()
    cli.reconnect.assert_called_once_with()


@pytest.mark.parametrize('expression', ['1 / 0', 'alt.Chart(df).mark_point()'])
def test_transform_failure_does_not_start_shell_or_open_file(
    monkeypatch: pytest.MonkeyPatch,
    expression: str,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    cli = make_repl_cli(SimpleNamespace(dbname='db', run=lambda text: iter([SQLResult(header=['id'], rows=[(1,)])])))
    redirect = Mock()
    monkeypatch.setattr(repl_mode, 'temporary_redirect', redirect)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), f'SELECT 1 .| {expression} $| cat $> output.csv')

    redirect.assert_not_called()
    assert not cli.query_history[-1].successful
    assert cli.echo_calls


@pytest.mark.parametrize('error', [ValueError('format failed'), KeyboardInterrupt()])
def test_transform_redirect_output_failure_does_not_leak_to_next_query(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    error: BaseException,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    cli = make_repl_cli(SimpleNamespace(dbname='db', connection_id=0, run=lambda text: iter([SQLResult(header=['id'], rows=[(1,)])])))
    cli.output = Mock(side_effect=error)
    destination = tmp_path / 'output.csv'

    repl_mode._one_iteration(cli, repl_mode.ReplState(), f'SELECT 1 .| df $> "{destination}"')

    assert not cli.query_history[-1].successful
    assert not io_commands.is_redirected()
    assert destination.read_text() == ''
    cli.output = Mock()
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 2')
    assert cli.query_history[-1].successful
    assert destination.read_text() == ''


def test_one_iteration_reports_polars_parse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    cli = make_repl_cli(object())

    def parse_error(command: str) -> None:
        raise repl_mode.PolarsTransformError('invalid Polars transform')

    monkeypatch.setattr(repl_mode, 'parse_polars_transform', parse_error)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 1 .| df')

    assert cli.echo_calls == ['invalid Polars transform']
    assert cli.query_history == []


def test_one_iteration_writes_polars_parquet_without_rendering_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def __init__(self) -> None:
            self.calls: list[str] = []

        def run(self, text: str) -> Iterator[SQLResult]:
            self.calls.append(text)
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    sql_execute = FakeSQLExecute()
    cli = make_repl_cli(sql_execute)
    cli.post_redirect_command = 'post {}'
    transform = object()
    prepare_calls: list[tuple[str, str | None]] = []
    run_calls: list[tuple[object, str, str]] = []

    def prepare(sql: str, expression: str | None) -> object:
        prepare_calls.append((sql, expression))
        return transform

    def run(
        received_transform: object,
        results: Iterator[SQLResult],
        path: str,
        *,
        original_query: str,
        image_protocol: str,
        plot_scale_factor: float,
        plot_ppi: int,
        plot_theme: str,
    ) -> SQLResult:
        assert image_protocol == 'none'
        assert plot_scale_factor == 1.0
        assert plot_ppi == 200
        assert plot_theme == 'carbong90'
        assert list(results) == [SQLResult(header=['id'], rows=[(1,)])]
        run_calls.append((received_transform, path, original_query))
        return SQLResult(status=f'Wrote 1 rows to {path}.')

    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', prepare)
    monkeypatch.setattr(repl_mode, 'run_polars_transform', run)
    hook_calls: list[tuple[str, str]] = []

    def run_hook(command: str, filename: str) -> None:
        assert cli.output_calls[-1][1] == SQLResult(status='Wrote 1 rows to orders.parquet.')
        hook_calls.append((command, filename))

    monkeypatch.setattr(repl_mode.special_commands, 'run_post_redirect_hook', run_hook)

    command = 'SELECT * FROM orders .> orders.parquet'
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert sql_execute.calls == ['SELECT * FROM orders']
    assert prepare_calls == [('SELECT * FROM orders', None)]
    assert run_calls == [(transform, 'orders.parquet', command)]
    assert cli.output_calls[-1][1] == SQLResult(status='Wrote 1 rows to orders.parquet.')
    assert cli.output_calls[-1][1].rows is None
    assert hook_calls == [('post {}', 'orders.parquet')]
    assert cli.log_queries == [command]
    assert cli.query_history[-1].query == command
    assert cli.query_history[-1].successful is True


def test_one_iteration_writes_transformed_polars_parquet(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            assert text == 'SELECT * FROM orders'
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    cli = make_repl_cli(FakeSQLExecute())
    cli.post_redirect_command = 'post {}'
    transform = object()
    prepare_calls: list[tuple[str, str | None]] = []
    run_calls: list[tuple[str, str]] = []

    def prepare(sql: str, expression: str | None) -> object:
        prepare_calls.append((sql, expression))
        return transform

    def run(
        received_transform: object,
        results: Iterator[SQLResult],
        path: str,
        *,
        original_query: str,
        image_protocol: str,
        plot_scale_factor: float,
        plot_ppi: int,
        plot_theme: str,
    ) -> SQLResult:
        assert image_protocol == 'none'
        assert plot_scale_factor == 1.0
        assert plot_ppi == 200
        assert plot_theme == 'carbong90'
        assert received_transform is transform
        assert list(results) == [SQLResult(header=['id'], rows=[(1,)])]
        run_calls.append((path, original_query))
        return SQLResult(status=f'Wrote 1 rows to {path}.')

    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', prepare)
    monkeypatch.setattr(repl_mode, 'run_polars_transform', run)
    hook_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        repl_mode.special_commands,
        'run_post_redirect_hook',
        lambda command, filename: hook_calls.append((command, filename)),
    )

    command = 'SELECT * FROM orders .| df.filter(pl.col(\'id\') > 0) .> orders.parquet'
    repl_mode._one_iteration(
        cli,
        repl_mode.ReplState(),
        command,
    )

    assert prepare_calls == [('SELECT * FROM orders', "df.filter(pl.col('id') > 0)")]
    assert run_calls == [('orders.parquet', command)]
    assert hook_calls == [('post {}', 'orders.parquet')]


@pytest.mark.parametrize('path', ['orders.png', 'orders.pdf', 'orders.svg', 'orders.html', '~/x.parquet'])
def test_one_iteration_writes_polars_plot_and_runs_post_redirect_hook(
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            assert text == 'SELECT * FROM orders'
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    cli = make_repl_cli(FakeSQLExecute())
    cli.post_redirect_command = 'post {}'
    transform = object()
    run_calls: list[str] = []
    hook_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', lambda sql, expression: transform)

    def run(
        received_transform: object,
        results: Iterator[SQLResult],
        path: str,
        *,
        original_query: str,
        image_protocol: str,
        plot_scale_factor: float,
        plot_ppi: int,
        plot_theme: str,
    ) -> SQLResult:
        assert received_transform is transform
        assert list(results) == [SQLResult(header=['id'], rows=[(1,)])]
        assert original_query == f'SELECT * FROM orders .| alt.Plot(df) .> {path}'
        assert image_protocol == 'none'
        assert plot_scale_factor == 1.0
        assert plot_ppi == 200
        assert plot_theme == 'carbong90'
        run_calls.append(path)
        return SQLResult(status=f'Wrote plot to {path}.')

    monkeypatch.setattr(repl_mode, 'run_polars_transform', run)
    monkeypatch.setattr(
        repl_mode.special_commands,
        'run_post_redirect_hook',
        lambda command, filename: hook_calls.append((command, filename)),
    )

    repl_mode._one_iteration(
        cli,
        repl_mode.ReplState(),
        f'SELECT * FROM orders .| alt.Plot(df) .> {path}',
    )

    assert run_calls == [path]
    assert hook_calls == [('post {}', os.path.expanduser(path))]


def test_one_iteration_reports_polars_post_redirect_hook_error(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            assert text == 'SELECT * FROM orders'
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    cli = make_repl_cli(FakeSQLExecute())
    cli.post_redirect_command = 'post {}'
    transform = object()

    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', lambda sql, expression: transform)
    monkeypatch.setattr(
        repl_mode,
        'run_polars_transform',
        lambda received_transform, results, path, *, original_query, image_protocol, plot_scale_factor, plot_ppi, plot_theme: SQLResult(
            status=f'Wrote 1 rows to {path}.'
        ),
    )

    def raise_hook_error(command: str, filename: str) -> None:
        assert (command, filename) == ('post {}', 'orders.parquet')
        raise OSError('Redirect post hook failed: hook failed')

    monkeypatch.setattr(repl_mode.special_commands, 'run_post_redirect_hook', raise_hook_error)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT * FROM orders .> orders.parquet')

    assert cli.output_calls[-1][1] == SQLResult(status='Wrote 1 rows to orders.parquet.')
    assert cli.echo_calls[-1] == 'Redirect post hook failed: hook failed'
    assert cli.query_history[-1].successful is False


def test_one_iteration_does_not_run_hook_after_failed_polars_parquet_write(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            assert text == 'SELECT * FROM orders'
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    cli = make_repl_cli(FakeSQLExecute())
    cli.post_redirect_command = 'post {}'
    hook_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', lambda sql, expression: object())

    def fail_write(
        received_transform: object,
        results: Iterator[SQLResult],
        path: str,
        *,
        original_query: str,
        image_protocol: str,
        plot_scale_factor: float,
        plot_ppi: int,
        plot_theme: str,
    ) -> SQLResult:
        raise repl_mode.PolarsTransformError('write failed')

    monkeypatch.setattr(repl_mode, 'run_polars_transform', fail_write)
    monkeypatch.setattr(
        repl_mode.special_commands,
        'run_post_redirect_hook',
        lambda command, filename: hook_calls.append((command, filename)),
    )

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT * FROM orders .> orders.parquet')

    assert hook_calls == []
    assert cli.echo_calls[-1] == 'write failed'
    assert cli.query_history[-1].successful is False


def test_one_iteration_reports_polars_expression_error_without_output(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            assert text == 'SELECT * FROM orders'
            return iter([SQLResult(header=['id'], rows=[(1,)])])

    cli = make_repl_cli(FakeSQLExecute())
    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', lambda sql, expression: object())
    monkeypatch.setattr(
        repl_mode,
        'run_polars_transform',
        lambda transform, results, *, image_protocol, plot_scale_factor, plot_ppi, plot_theme, allow_plots: (_ for _ in ()).throw(
            repl_mode.PolarsTransformError('Polars expression failed')
        ),
    )

    command = 'SELECT * FROM orders .| df.bad_method()'
    repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

    assert cli.output_calls == []
    assert 'Polars expression failed' in cli.echo_calls
    assert cli.query_history[-1].query == command
    assert cli.query_history[-1].successful is False


@pytest.mark.parametrize('show_state', [False, True])
@pytest.mark.parametrize('unbuffered', [False, True])
@pytest.mark.parametrize('save', [False, True])
def test_transform_interrupt_does_not_cancel_remote_query(
    monkeypatch: pytest.MonkeyPatch,
    show_state: bool,
    unbuffered: bool,
    save: bool,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    runner = BackgroundRunner(0)
    runner.show_state = show_state
    runner.interval = 60
    connection = pymysql.Connection(
        defer_connect=True,
        cursorclass=pymysql.cursors.SSCursor if unbuffered else pymysql.cursors.Cursor,
    )
    connection.server_thread_id = (42,)
    connection._sock = Mock()
    runner.attach(connection, Mock())
    sql = SimpleNamespace(dbname='db', connection_id=42, conn=connection, background_runner=runner, connect=Mock())
    cli = make_repl_cli(sql)
    cli.reconnect = Mock()
    sql.run = Mock(side_effect=lambda text: iter([SQLResult(header=['id'], rows=[(1,)])]))
    remote_cancel = Mock()
    hook = Mock()
    monkeypatch.setattr(runner, '_control', remote_cancel)
    monkeypatch.setattr(repl_mode.special_commands, 'run_post_redirect_hook', hook)
    monkeypatch.setattr(repl_mode, 'prepare_polars_transform', lambda *args: object())

    def interrupt_transform(transform: Any, results: Iterator[SQLResult], *args: Any, **kwargs: Any) -> SQLResult:
        list(results)
        raise KeyboardInterrupt

    monkeypatch.setattr(repl_mode, 'run_polars_transform', interrupt_transform)
    command = 'SELECT 1 .| df.head()' + (' .> result.parquet' if save else '')
    try:
        repl_mode._one_iteration(cli, repl_mode.ReplState(), command)

        sql.run.assert_called_once_with('SELECT 1')
        remote_cancel.assert_not_called()
        sql.connect.assert_not_called()
        cli.reconnect.assert_not_called()
        hook.assert_not_called()
        assert cli.output_calls == []
        assert 'Query cancelled.' in cli.echo_calls
        assert cli.query_history[-1].successful is False
        assert cli.query_history[-1].query == command
        assert runner._render_depth == 0
        assert runner._render_thread is None
        assert not runner.visible
        assert sql.conn is connection and connection.open

        repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 2')
        assert bool(cli.query_history[-1].successful)
        remote_cancel.assert_not_called()
        sql.connect.assert_not_called()
        cli.reconnect.assert_not_called()
    finally:
        runner.close()
        connection._force_close()


@pytest.mark.parametrize('show_state', [False, True])
@pytest.mark.parametrize('lazy', [False, True])
def test_rendering_interrupt_does_not_cancel_remote_query(
    monkeypatch: pytest.MonkeyPatch,
    show_state: bool,
    lazy: bool,
) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    runner = BackgroundRunner(0)
    runner.show_state = show_state
    runner.interval = 60
    connection = pymysql.Connection(defer_connect=True)
    connection.server_thread_id = (42,)
    connection._sock = Mock()
    runner.attach(connection, Mock())
    sql = SimpleNamespace(dbname='db', connection_id=42, conn=connection, background_runner=runner, connect=Mock())
    cli = make_repl_cli(sql)
    cli.reconnect = Mock()
    remote_cancel = Mock()
    monkeypatch.setattr(runner, '_control', remote_cancel)
    statements: list[str] = []

    def results(text: str) -> Iterator[SQLResult]:
        statements.append(text)
        yield SQLResult(header=['id'], rows=[(1,)])
        statements.append('second statement')
        yield SQLResult(header=['id'], rows=[(2,)])

    sql.run = results

    def interrupted_rows() -> Iterator[str]:
        yield 'header'
        raise KeyboardInterrupt

    if lazy:
        cli.format_sqlresult = lambda *args, **kwargs: interrupted_rows()
        output = cli.output

        @rendering_output
        def consume(client: Any, formatted: Any, result: SQLResult) -> None:
            output(formatted, result)

        cli.output = lambda formatted, result: consume(cli, formatted, result)
    else:
        cli.format_sqlresult = Mock(side_effect=KeyboardInterrupt)

    try:
        repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 1; SELECT 2')

        assert statements == ['SELECT 1; SELECT 2']
        remote_cancel.assert_not_called()
        sql.connect.assert_not_called()
        cli.reconnect.assert_not_called()
        assert 'Query cancelled.' in cli.echo_calls
        assert cli.query_history[-1].successful is False
        assert not runner.visible
        assert runner._render_thread is None
        assert runner._render_depth == 0
        assert sql.conn is connection
        assert connection.open
        cli.format_sqlresult = lambda *args, **kwargs: iter(['row'])
        repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 3')
        assert bool(cli.query_history[-1].successful)
        remote_cancel.assert_not_called()
        sql.connect.assert_not_called()
        cli.reconnect.assert_not_called()
    finally:
        runner.close()
        connection._force_close()


@pytest.mark.parametrize('disconnected', [False, True])
def test_one_iteration_does_not_replay_cancelled_query(monkeypatch: pytest.MonkeyPatch, disconnected: bool) -> None:
    patch_repl_runtime_defaults(monkeypatch)
    sql = SimpleNamespace(dbname='db', connection_id=42)
    cli = make_repl_cli(sql)
    calls: list[str] = []

    def cancelled(text: str) -> Iterator[SQLResult]:
        calls.append(text)
        raise repl_mode.QueryCancelled(disconnected)

    sql.run = cancelled
    reconnect = Mock(return_value=True)
    cli.reconnect = reconnect
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT SLEEP(10)')
    assert calls == ['SELECT SLEEP(10)']
    assert reconnect.call_count == int(disconnected)
    assert cli.query_history[-1].successful is False


def test_one_iteration_covers_reconnect_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class InterfaceSQLExecute:
        def __init__(self) -> None:
            self.dbname: str | None = 'db'
            self.connection_id = 0
            self.calls: list[str] = []

        def run(self, text: str) -> Iterator[SQLResult]:
            self.calls.append(text)
            if text == 'iface' and self.calls.count('iface') == 1:
                raise pymysql.err.InterfaceError()
            return iter([SQLResult(status=f'ok:{text}')])

    interface_sql = InterfaceSQLExecute()
    cli_interface = make_repl_cli(interface_sql)
    interface_reconnect_calls: list[str] = []
    interface_results = iter([True])

    def interface_reconnect(database: str = '') -> bool:
        interface_reconnect_calls.append(database)
        return next(interface_results)

    cli_interface.reconnect = interface_reconnect

    repl_mode._one_iteration(cli_interface, repl_mode.ReplState(), 'iface')
    assert interface_sql.calls.count('iface') == 2
    assert cli_interface.query_history[-1].query == 'iface'
    assert interface_reconnect_calls == ['']

    cli_interface_false = make_repl_cli(InterfaceSQLExecute())
    false_calls: list[str] = []

    def interface_reconnect_false(database: str = '') -> bool:
        false_calls.append(database)
        return False

    cli_interface_false.reconnect = interface_reconnect_false
    repl_mode._one_iteration(cli_interface_false, repl_mode.ReplState(), 'iface')
    assert false_calls == ['']

    class ErrorSQLExecute:
        def __init__(self) -> None:
            self.dbname: str | None = 'db'
            self.connection_id = 0
            self.calls: list[str] = []

        def run(self, text: str) -> Iterator[SQLResult]:
            self.calls.append(text)
            if text == 'oplost' and self.calls.count('oplost') == 1:
                raise pymysql.OperationalError(2003, 'lost')
            if text == 'opbad':
                raise pymysql.OperationalError(9999, 'bad op')
            if text == 'nyi':
                raise NotImplementedError()
            if text == 'boom':
                raise RuntimeError('boom')
            if text == 'eof':
                raise EOFError()
            return iter([SQLResult(status=f'ok:{text}')])

    error_sql = ErrorSQLExecute()
    cli_error = make_repl_cli(error_sql)
    error_reconnect_calls: list[str] = []

    def error_reconnect(database: str = '') -> bool:
        error_reconnect_calls.append(database)
        return True

    cli_error.reconnect = error_reconnect

    repl_mode._one_iteration(cli_error, repl_mode.ReplState(), 'oplost')
    assert error_sql.calls.count('oplost') == 2
    repl_mode._one_iteration(cli_error, repl_mode.ReplState(), 'opbad')
    repl_mode._one_iteration(cli_error, repl_mode.ReplState(), 'nyi')
    repl_mode._one_iteration(cli_error, repl_mode.ReplState(), 'boom')
    assert any('bad op' in line for line in cli_error.echo_calls)
    assert 'Not Yet Implemented.' in cli_error.echo_calls
    assert any('boom' in line for line in cli_error.echo_calls)
    assert error_reconnect_calls == ['']

    cli_error_false = make_repl_cli(ErrorSQLExecute())
    false_reconnect_calls: list[str] = []

    def error_reconnect_false(database: str = '') -> bool:
        false_reconnect_calls.append(database)
        return False

    cli_error_false.reconnect = error_reconnect_false
    repl_mode._one_iteration(cli_error_false, repl_mode.ReplState(), 'oplost')
    assert false_reconnect_calls == ['']

    with pytest.raises(EOFError):
        repl_mode._one_iteration(cli_error, repl_mode.ReplState(), 'eof')


class LosingSQLExecute:
    """Yield the given results, then lose the connection, on each of the first *losses* runs."""

    def __init__(
        self,
        error: Exception,
        results: list[SQLResult] | None = None,
        losses: int = 1,
        server_status: int = SERVER_STATUS_AUTOCOMMIT,
    ) -> None:
        self.dbname = 'db'
        self.connection_id = 0
        self.conn = SimpleNamespace(server_status=server_status)
        self.error = error
        self.results = results or []
        self.losses = losses
        self.calls: list[str] = []

    def run(self, text: str) -> Iterator[SQLResult]:
        self.calls.append(text)
        yield from self.results
        if len(self.calls) <= self.losses:
            raise self.error
        yield SQLResult(status='OK')


def make_losing_cli(monkeypatch: pytest.MonkeyPatch, sql: LosingSQLExecute, new_status: int = SERVER_STATUS_AUTOCOMMIT) -> Any:
    patch_repl_runtime_defaults(monkeypatch)
    cli = make_repl_cli(sql)

    def reconnect() -> bool:
        sql.conn = SimpleNamespace(server_status=new_status)
        return True

    cli.reconnect = Mock(side_effect=reconnect)
    return cli


LOST_CONNECTION_ERRORS = [pymysql.err.InterfaceError(0, ''), pymysql.err.OperationalError(2013, 'lost')]


@pytest.mark.parametrize('error', LOST_CONNECTION_ERRORS)
@pytest.mark.parametrize(
    ('server_status', 'reason'),
    [
        (SERVER_STATUS_AUTOCOMMIT | SERVER_STATUS_IN_TRANS, 'A transaction was open.'),
        (0, 'Autocommit was off.'),
    ],
)
def test_lost_transaction_is_not_continued_on_new_connection(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    server_status: int,
    reason: str,
) -> None:
    sql = LosingSQLExecute(error, server_status=server_status)
    cli = make_losing_cli(monkeypatch, sql)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'UPDATE t SET a = 1')

    assert sql.calls == ['UPDATE t SET a = 1']
    cli.reconnect.assert_called_once_with()
    assert f'{reason} The input was not run again.' in cli.echo_calls
    assert cli.query_history == [Query('UPDATE t SET a = 1', False, False)]

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 1')
    assert sql.calls[1:] == ['SELECT 1']


@pytest.mark.parametrize('error', LOST_CONNECTION_ERRORS)
def test_completed_statements_are_not_run_again_after_reconnect(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    sql = LosingSQLExecute(error, results=[SQLResult(status='Query OK, 1 row affected')])
    cli = make_losing_cli(monkeypatch, sql)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'INSERT INTO a VALUES (1); INSERT INTO b VALUES (2)')

    assert len(sql.calls) == 1
    cli.reconnect.assert_called_once_with()
    assert 'Part of the input had already run. The input was not run again.' in cli.echo_calls


@pytest.mark.parametrize('error', LOST_CONNECTION_ERRORS)
def test_input_is_run_again_only_once(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    sql = LosingSQLExecute(error, losses=5)
    cli = make_losing_cli(monkeypatch, sql)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'UPDATE t SET a = a + 1')

    assert len(sql.calls) == 2
    assert cli.reconnect.call_count == 2
    assert 'The connection was lost again. The input was not run again.' in cli.echo_calls


def test_input_is_run_again_after_earlier_successful_input(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = LosingSQLExecute(pymysql.err.OperationalError(2013, 'lost'), losses=0)
    cli = make_losing_cli(monkeypatch, sql)
    state = repl_mode.ReplState()

    repl_mode._one_iteration(cli, state, 'SELECT 1')
    sql.losses = 2
    repl_mode._one_iteration(cli, state, 'SELECT 2')

    assert sql.calls == ['SELECT 1', 'SELECT 2', 'SELECT 2']
    assert cli.query_history[-1].successful


def test_input_is_run_again_when_server_does_not_report_autocommit(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = LosingSQLExecute(pymysql.err.OperationalError(2013, 'lost'), server_status=0)
    cli = make_losing_cli(monkeypatch, sql, new_status=0)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'SELECT 1')

    assert sql.calls == ['SELECT 1', 'SELECT 1']


def test_source_markers_do_not_prevent_running_again(monkeypatch: pytest.MonkeyPatch) -> None:
    marker = SQLResult(command={'name': 'source_show', 'text': 'SELECT 1'})
    sql = LosingSQLExecute(pymysql.err.OperationalError(2013, 'lost'), results=[marker])
    cli = make_losing_cli(monkeypatch, sql)

    repl_mode._one_iteration(cli, repl_mode.ReplState(), '/source --show file.sql')

    assert len(sql.calls) == 2
    assert cli.query_history[-1].successful


def test_one_iteration_reraises_eoferror(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class EofSQLExecute:
        dbname = 'db'
        connection_id = 0

        def run(self, text: str) -> Iterator[SQLResult]:
            raise EOFError()

    with pytest.raises(EOFError):
        repl_mode._one_iteration(make_repl_cli(EofSQLExecute()), repl_mode.ReplState(), 'eof')


def test_one_iteration_covers_cancel_paths_and_redirect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_repl_runtime_defaults(monkeypatch)

    class FakeSQLExecute:
        def __init__(self) -> None:
            self.dbname = 'db'
            self.connection_id = 0

        def connect(self) -> None:
            return None

        def run(self, text: str) -> Iterator[SQLResult]:
            if text == 'cancel-ok':
                self.connection_id = 7
                raise KeyboardInterrupt()
            if text == 'kill 7':
                return iter([SQLResult(status='OK')])
            if text == 'cancel-fail':
                self.connection_id = 8
                raise KeyboardInterrupt()
            if text == 'kill 8':
                return iter([SQLResult(status='failed')])
            if text == 'cancel-error':
                self.connection_id = 9
                raise KeyboardInterrupt()
            if text == 'kill 9':
                raise RuntimeError('kill failed')
            if text == 'cancel-missing':
                self.connection_id = 0
                raise KeyboardInterrupt()
            return iter([SQLResult(status='ok')])

    cli = make_repl_cli(FakeSQLExecute())
    monkeypatch.setattr(repl_mode, 'is_redirect_command', lambda text: text == 'redirect-bad')
    monkeypatch.setattr(repl_mode, 'get_redirect_components', lambda text: ('sql', 'tee', '>', 'out.txt'))
    monkeypatch.setattr(io_commands, 'set_redirect', lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('redirect boom')))
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'redirect-bad')
    assert 'redirect boom' in cli.echo_calls[-1]

    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'cancel-ok')
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'cancel-fail')
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'cancel-error')
    repl_mode._one_iteration(cli, repl_mode.ReplState(), 'cancel-missing')
    assert 'Cancelled query id: 7' in cli.echo_calls
    assert any('Failed to confirm query cancellation' in line for line in cli.echo_calls)
    assert any('Encountered error while cancelling query' in line for line in cli.echo_calls)
    assert 'Did not get a connection id, skip cancelling query' in cli.echo_calls


@pytest.mark.parametrize('exit_error', [EOFError(), RuntimeError('iteration failed')], ids=['eof', 'error'])
def test_main_repl_manages_background_runner_lifecycle(monkeypatch: pytest.MonkeyPatch, exit_error: Exception) -> None:
    sql = Mock(spec=repl_mode.SQLExecute)
    cli = make_repl_cli(sql)
    cli.config['main']['show_query_state_interval'] = '0.25'
    runner = Mock(spec=BackgroundRunner)
    create_runner = Mock(return_value=runner)
    lifecycle = Mock()
    lifecycle.attach_mock(sql.set_background_runner, 'set_background_runner')
    lifecycle.attach_mock(runner.close, 'close')
    monkeypatch.setattr(repl_mode, 'BackgroundRunner', create_runner)
    monkeypatch.setattr(repl_mode, '_configure_editor', Mock())
    monkeypatch.setattr(repl_mode, '_create_history', Mock(return_value=None))
    monkeypatch.setattr(repl_mode, 'mycli_bindings', Mock())
    monkeypatch.setattr(repl_mode, '_show_startup_banner', Mock())
    monkeypatch.setattr(repl_mode, '_build_prompt_session', Mock())
    monkeypatch.setattr(repl_mode, 'set_all_external_titles', Mock())
    monkeypatch.setattr(repl_mode.special_commands, 'close_tee', Mock())

    def iteration(mycli: Any, state: repl_mode.ReplState) -> None:
        sql.set_background_runner.assert_called_once_with(runner)
        runner.close.assert_not_called()
        raise exit_error

    monkeypatch.setattr(repl_mode, '_one_iteration', iteration)

    if isinstance(exit_error, EOFError):
        repl_mode.main_repl(cli)
    else:
        with pytest.raises(RuntimeError, match='iteration failed') as exc_info:
            repl_mode.main_repl(cli)
        assert exc_info.value is exit_error

    create_runner.assert_called_once_with(0.25)
    assert lifecycle.mock_calls == [call.set_background_runner(runner), call.set_background_runner(None), call.close()]


def test_output_results_resets_query_progress_before_large_result_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = Mock(spec=BackgroundRunner)
    cli = make_repl_cli(SimpleNamespace(background_runner=runner))
    monkeypatch.setattr(repl_mode, 'Cursor', FakeCursorBase)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    result = SQLResult(status='select', rows=cast(Any, FakeCursorBase(rowcount=1001)))

    def confirm(message: str) -> bool:
        runner.reset_progress.assert_called_once_with()
        assert message == 'Do you want to continue?'
        return False

    monkeypatch.setattr(repl_mode, 'confirm', confirm)

    repl_mode._output_results(cli, repl_mode.ReplState(), [result], start=0.0)

    runner.reset_progress.assert_called_once_with()
    assert cli.echo_calls == ['The result set has more than 1000 rows.', 'Aborted!']
    assert cli.output_calls == []


def test_main_repl_covers_setup_loop_and_goodbye(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.verbosity = 0
    cli.smart_completion = True
    loop_iterations: list[int] = []
    history = SimpleNamespace(frecency={'select': 1.0})
    cli.completer = SimpleNamespace(frecency_provider=None)
    monkeypatch.setattr(repl_mode, '_create_history', lambda mycli: history)
    monkeypatch.setattr(repl_mode, 'mycli_bindings', lambda mycli: 'bindings')
    monkeypatch.setattr(repl_mode, '_show_startup_banner', lambda mycli, sql_execute: None)
    monkeypatch.setattr(
        repl_mode,
        '_build_prompt_session',
        lambda mycli, state, history, key_bindings: setattr(mycli, 'prompt_session', FakePromptSession()),
    )

    def fake_one_iteration(mycli: Any, state: repl_mode.ReplState) -> None:
        loop_iterations.append(state.iterations)
        if len(loop_iterations) == 2:
            raise EOFError()

    closed: list[bool] = []
    monkeypatch.setattr(repl_mode, '_one_iteration', fake_one_iteration)
    monkeypatch.setattr(repl_mode.special_commands, 'close_tee', lambda: closed.append(True))
    monkeypatch.setattr(repl_mode, 'set_all_external_titles', lambda mycli: setattr(mycli, 'title_calls', mycli.title_calls + 1))

    repl_mode.main_repl(cli)

    assert cli.pager_configured == 1
    assert cli.completer.frecency_provider() == {'select': 1.0}
    assert cli.refresh_calls == [False]
    assert cli.title_calls == 1
    assert loop_iterations == [0, 1]
    assert closed == [True]
    assert cli.echo_calls[-1] == 'Goodbye!'


def test_main_repl_covers_no_refresh_and_quiet_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_repl_cli(SimpleNamespace())
    cli.verbosity = -1
    cli.smart_completion = False
    history = SimpleNamespace(frecency={})
    cli.completer = SimpleNamespace(frecency_provider=None)
    monkeypatch.setattr(repl_mode, '_create_history', lambda mycli: history)
    monkeypatch.setattr(repl_mode, 'mycli_bindings', lambda mycli: 'bindings')
    monkeypatch.setattr(repl_mode, '_show_startup_banner', lambda mycli, sql_execute: None)
    monkeypatch.setattr(
        repl_mode,
        '_build_prompt_session',
        lambda mycli, state, history, key_bindings: setattr(mycli, 'prompt_session', FakePromptSession()),
    )
    monkeypatch.setattr(repl_mode, '_one_iteration', lambda mycli, state: (_ for _ in ()).throw(EOFError()))
    monkeypatch.setattr(repl_mode.special_commands, 'close_tee', lambda: None)
    monkeypatch.setattr(repl_mode, 'set_all_external_titles', lambda mycli: setattr(mycli, 'title_calls', mycli.title_calls + 1))

    repl_mode.main_repl(cli)

    assert cli.refresh_calls == []
    assert cli.echo_calls == []


def test_output_results_covers_remaining_watch_select_and_warning_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    class WarninglessSQLExecute:
        def run(self, text: str) -> list[SQLResult]:
            assert text == 'SHOW WARNINGS'
            return []

    cli = make_repl_cli(WarninglessSQLExecute())
    cli.show_warnings = True
    cli.auto_vertical_output = False
    cli.prompt_session = FakePromptSession(columns=77)
    monkeypatch.setattr(repl_mode, 'Cursor', FakeCursorBase)
    monkeypatch.setattr(repl_mode, 'is_mutating', lambda status: False)
    monkeypatch.setattr(repl_mode, 'confirm', lambda text: True)
    monkeypatch.setattr(repl_mode.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(repl_mode.special_commands, 'is_timing_enabled', lambda: True)
    monkeypatch.setattr(repl_mode, 'is_select', lambda status: status == 'select')
    monkeypatch.setattr(repl_mode.time, 'time', lambda: 0.0)

    repl_mode._output_results(
        cli,
        repl_mode.ReplState(),
        sqlresult_generator(
            SQLResult(status='watch', command={'name': 'watch', 'seconds': '1'}),
            SQLResult(status='watch', command={'name': 'watch', 'seconds': '2'}),
            SQLResult(status='select', rows=cast(Any, FakeCursorBase(rowcount=1001, warning_count=1))),
        ),
        start=0.0,
    )
    assert cli.output_calls
