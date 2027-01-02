from __future__ import annotations

import builtins
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

import pytest

from mycli import compat
import mycli.main_modes.execute as execute_mode


@dataclass
class DummyCliArgs:
    execute: str | None
    format: str = 'tsv'
    batch: str | None = None
    warn_batch: bool = False
    checkpoint: str | None = None


@dataclass
class DummyFormatter:
    format_name: str | None = None


class DummyLogger:
    def __init__(self) -> None:
        self.warning_calls: list[str] = []

    def warning(self, message: str) -> None:
        self.warning_calls.append(message)


class DummyMyCli:
    def __init__(self, run_query_error: Exception | None = None) -> None:
        self.main_formatter = DummyFormatter()
        self.run_query_error = run_query_error
        self.ran_queries: list[tuple[str, str | None, bool]] = []
        self.destructive_keywords = ['drop']
        self.logger = DummyLogger()

    def run_query(self, query: str, checkpoint: str | None = None, raise_on_error: bool = False) -> None:
        if self.run_query_error is not None:
            raise self.run_query_error
        self.ran_queries.append((query, checkpoint, raise_on_error))


def main_execute_from_cli(mycli: DummyMyCli, cli_args: DummyCliArgs) -> int:
    return execute_mode.main_execute_from_cli(cast(Any, mycli), cast(Any, cli_args))


def fake_sys(stdin_tty: bool) -> SimpleNamespace:
    return SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: stdin_tty))


def test_main_execute_from_cli_returns_error_when_execute_is_missing() -> None:
    assert main_execute_from_cli(DummyMyCli(), DummyCliArgs(execute=None)) == 1


@pytest.mark.parametrize(
    ('format_name', 'original_sql', 'expected_format', 'expected_sql'),
    (
        ('csv', r'select 1\G', 'csv', 'select 1'),
        ('tsv', r'select 2\G', 'tsv', 'select 2'),
        ('table', r'select 3\G', 'ascii', 'select 3'),
        ('vertical', r'select 4\G', 'tsv', r'select 4\G'),
        ('csv', r'select 5\G;', 'csv', 'select 5'),
        ('tsv', 'select 6\\x ; \n', 'tsv', 'select 6'),
        ('table', 'select 7\\g\n', 'ascii', 'select 7'),
        ('vertical', r'select 8\G;', 'tsv', r'select 8\G;'),
        # Without a terminator, the statement is not changed.
        ('csv', 'select 9; ', 'csv', 'select 9; '),
        ('csv', r"select '\G';", 'csv', r"select '\G';"),
        # A saved favorite query keeps its terminator.
        ('csv', r'/fs name select 10\G;', 'csv', r'/fs name select 10\G;'),
    ),
)
def test_main_execute_from_cli_sets_format_and_runs_query(
    monkeypatch,
    format_name: str,
    original_sql: str,
    expected_format: str,
    expected_sql: str,
) -> None:
    secho_calls: list[tuple[str, bool, str]] = []
    mycli = DummyMyCli()
    cli_args = DummyCliArgs(
        execute=original_sql,
        format=format_name,
        batch='batch.sql',
        checkpoint='cp',
    )

    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=False))
    monkeypatch.setattr(
        execute_mode.click,
        'secho',
        lambda message, err, fg: secho_calls.append((message, err, fg)),
    )

    result = main_execute_from_cli(mycli, cli_args)

    assert result == 0
    assert mycli.main_formatter.format_name == expected_format
    assert mycli.ran_queries == [(expected_sql, 'cp', True)]
    assert secho_calls == [
        ('Ignoring STDIN since --execute was also given.', True, 'red'),
        ('Ignoring --batch since --execute was also given.', True, 'red'),
    ]


def test_main_execute_from_cli_does_not_warn_when_stdin_is_tty_and_batch_is_unset(monkeypatch) -> None:
    secho_calls: list[tuple[str, bool, str]] = []
    mycli = DummyMyCli()

    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=True))
    monkeypatch.setattr(
        execute_mode.click,
        'secho',
        lambda message, err, fg: secho_calls.append((message, err, fg)),
    )

    result = main_execute_from_cli(mycli, DummyCliArgs(execute='select 1', format='csv'))

    assert result == 0
    assert mycli.main_formatter.format_name == 'csv'
    assert mycli.ran_queries == [('select 1', None, True)]
    assert secho_calls == []


def test_main_execute_from_cli_reports_query_errors(monkeypatch) -> None:
    secho_calls: list[tuple[str, bool, str]] = []
    mycli = DummyMyCli(run_query_error=RuntimeError('boom'))

    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=True))
    monkeypatch.setattr(
        execute_mode.click,
        'secho',
        lambda message, err, fg: secho_calls.append((message, err, fg)),
    )

    result = main_execute_from_cli(mycli, DummyCliArgs(execute='select 1', format='table'))

    assert result == 1
    assert mycli.main_formatter.format_name == 'ascii'
    assert mycli.ran_queries == []
    assert secho_calls == [('boom', True, 'red')]


def test_main_execute_from_cli_confirms_destructive_query(monkeypatch) -> None:
    mycli = DummyMyCli()
    tty = object()
    confirm_calls: list[tuple[list[str], str]] = []

    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=True))
    monkeypatch.setattr(execute_mode, 'is_destructive', lambda keywords, query: True)
    monkeypatch.setattr(builtins, 'open', lambda path: tty)

    def confirm_destructive_query(keywords: list[str], query: str) -> bool:
        confirm_calls.append((keywords, query))
        return True

    monkeypatch.setattr(execute_mode, 'confirm_destructive_query', confirm_destructive_query)

    result = main_execute_from_cli(mycli, DummyCliArgs(execute='drop table t', warn_batch=True))

    assert result == 0
    assert execute_mode.sys.stdin is tty
    assert confirm_calls == [(['drop'], 'drop table t')]
    assert mycli.ran_queries == [('drop table t', None, True)]


@pytest.mark.parametrize(('win32', 'path'), ((True, 'CON'), (False, '/dev/tty')))
def test_main_execute_from_cli_opens_the_platform_terminal(monkeypatch, win32: bool, path: str) -> None:
    opened: list[str] = []

    monkeypatch.setattr(compat, '_is_win32', lambda: win32)
    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=True))
    monkeypatch.setattr(execute_mode, 'is_destructive', lambda keywords, query: True)
    monkeypatch.setattr(builtins, 'open', lambda path: opened.append(path))
    monkeypatch.setattr(execute_mode, 'confirm_destructive_query', lambda keywords, query: True)

    main_execute_from_cli(DummyMyCli(), DummyCliArgs(execute='drop table t', warn_batch=True))

    assert opened == [path]


def test_main_execute_from_cli_returns_error_when_destructive_query_is_rejected(monkeypatch) -> None:
    mycli = DummyMyCli()

    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=True))
    monkeypatch.setattr(execute_mode, 'is_destructive', lambda keywords, query: True)
    monkeypatch.setattr(builtins, 'open', lambda path: object())
    monkeypatch.setattr(execute_mode, 'confirm_destructive_query', lambda keywords, query: False)

    result = main_execute_from_cli(mycli, DummyCliArgs(execute='drop table t', warn_batch=True))

    assert result == 1
    assert mycli.ran_queries == []


def test_main_execute_from_cli_reports_tty_open_error_for_destructive_query(monkeypatch) -> None:
    secho_calls: list[tuple[str, bool, str]] = []
    mycli = DummyMyCli()

    monkeypatch.setattr(execute_mode, 'sys', fake_sys(stdin_tty=True))
    monkeypatch.setattr(execute_mode, 'is_destructive', lambda keywords, query: True)
    monkeypatch.setattr(builtins, 'open', lambda path: (_ for _ in ()).throw(OSError('no tty')))
    monkeypatch.setattr(
        execute_mode.click,
        'secho',
        lambda message, err, fg: secho_calls.append((message, err, fg)),
    )

    result = main_execute_from_cli(mycli, DummyCliArgs(execute='drop table t', warn_batch=True))

    assert result == 1
    assert mycli.logger.warning_calls == ['Unable to open TTY as stdin.']
    assert mycli.ran_queries == []
    assert secho_calls == [('no tty', True, 'red')]
