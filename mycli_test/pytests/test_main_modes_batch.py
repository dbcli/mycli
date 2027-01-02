from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO, StringIO, TextIOWrapper
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from typing import Any, Literal, cast

from click.testing import CliRunner
import pytest

import mycli.cli_runner as cli_runner
import mycli.main_modes.batch as batch_mode
from mycli.packages.sql_result.sql_result import SQLResult
import mycli_test.pytests.test_main as test_main_module
import mycli_test.utils as test_utils

noninteractive_mock_mycli = cast(Any, test_main_module).noninteractive_mock_mycli
TEMPFILE_PREFIX = cast(str, cast(Any, test_utils).TEMPFILE_PREFIX)


@dataclass
class DummyCliArgs:
    format: str = 'tsv'
    warn_batch: bool = False
    throttle: float = 0.0
    checkpoint: str | TextIOWrapper | None = None
    batch: str | None = None
    resume: bool = False


@dataclass
class DummyFormatter:
    format_name: str | None = None


class DummyLogger:
    def __init__(self) -> None:
        self.warning_messages: list[str] = []

    def warning(self, message: str) -> None:
        self.warning_messages.append(message)


class DummyMyCli:
    def __init__(self, destructive_warning: bool = False, run_query_error: Exception | None = None) -> None:
        self.main_formatter = DummyFormatter()
        self.destructive_warning = destructive_warning
        self.destructive_keywords = ('drop',)
        self.logger = DummyLogger()
        self.run_query_error = run_query_error
        self.ran_queries: list[tuple[str, str | TextIOWrapper | None, bool]] = []
        self.used_formats: list[str | None] = []

    def run_query(
        self, query: str, checkpoint: str | TextIOWrapper | None = None, new_line: bool = True, raise_on_error: bool = False
    ) -> list[SQLResult]:
        if self.run_query_error is not None:
            raise self.run_query_error
        self.ran_queries.append((query, checkpoint, new_line))
        self.used_formats.append(self.main_formatter.format_name)
        return [SQLResult(header=['1'])] if query.startswith('select') else [SQLResult(status='Query OK')]


class DummyFile:
    def __init__(self, name: str) -> None:
        self.name = name
        self.closed = False

    def close(self) -> None:
        self.closed = True


class DummyStream:
    def __init__(self, tty: bool = False) -> None:
        self.closed = False
        self.tty = tty
        self.writes: list[str] = []

    def isatty(self) -> bool:
        return self.tty

    def write(self, value: str) -> int:
        self.writes.append(value)
        return len(value)

    def flush(self) -> None:
        return None


class DummyProgressBar:
    calls: list[list[int]] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self) -> 'DummyProgressBar':
        return self

    def __exit__(self, exc_type, exc, tb) -> Literal[False]:
        return False

    def __call__(self, iterable) -> list[int]:
        values = list(iterable)
        DummyProgressBar.calls.append(values)
        return values


class DummySpinner:
    instances: list['DummySpinner'] = []

    def __init__(self, *args, **kwargs) -> None:
        self.fail_calls: list[str] = []
        self.ok_calls: list[str] = []
        self.started = False
        DummySpinner.instances.append(self)

    def __enter__(self) -> 'DummySpinner':
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> Literal[False]:
        return False

    def start(self) -> None:
        self.started = True

    def fail(self, text: str) -> None:
        self.fail_calls.append(text)

    def ok(self, text: str) -> None:
        self.ok_calls.append(text)


def dispatch_batch_statements(
    mycli: DummyMyCli,
    cli_args: DummyCliArgs,
    statements: str,
    batch_counter: int,
    header_printed: bool = False,
) -> bool:
    return batch_mode.dispatch_batch_statements(cast(Any, mycli), cast(Any, cli_args), statements, batch_counter, header_printed)


def main_batch_with_progress_bar(mycli: DummyMyCli, cli_args: DummyCliArgs) -> int:
    return batch_mode.main_batch_with_progress_bar(cast(Any, mycli), cast(Any, cli_args))


def main_batch_without_progress_bar(mycli: DummyMyCli, cli_args: DummyCliArgs) -> int:
    return batch_mode.main_batch_without_progress_bar(cast(Any, mycli), cast(Any, cli_args))


def main_batch_from_stdin(mycli: DummyMyCli, cli_args: DummyCliArgs) -> int:
    return batch_mode.main_batch_from_stdin(cast(Any, mycli), cast(Any, cli_args))


def make_fake_sys(stdin_tty: bool, stderr_tty: bool | None = None) -> SimpleNamespace:
    stderr = DummyStream(bool(stderr_tty))
    return SimpleNamespace(
        stdin=SimpleNamespace(isatty=lambda: stdin_tty),
        stderr=stderr,
        exit=sys.exit,
    )


def patch_progress_mode(monkeypatch, mycli_main, mycli_main_batch) -> None:
    DummyProgressBar.calls.clear()
    monkeypatch.setattr(mycli_main_batch, 'ProgressBar', DummyProgressBar)
    monkeypatch.setattr(mycli_main_batch.prompt_toolkit.output, 'create_output', lambda **kwargs: object())
    fake_sys = make_fake_sys(stdin_tty=False, stderr_tty=True)
    monkeypatch.setattr(cli_runner, 'sys', fake_sys)
    monkeypatch.setattr(mycli_main, 'sys', fake_sys)
    monkeypatch.setattr(mycli_main_batch, 'sys', fake_sys)


def invoke_click_batch(
    runner: CliRunner,
    mycli_main,
    contents: str,
    args: list[str] | None = None,
):
    with NamedTemporaryFile(prefix=TEMPFILE_PREFIX, mode='w', delete=False) as batch_file:
        batch_file.write(contents)
        batch_file.flush()

    try:
        result = runner.invoke(
            mycli_main.click_entrypoint,
            args=['--batch', batch_file.name] + (args or []),
        )
        return result, batch_file.name
    finally:
        if os.path.exists(batch_file.name):
            os.remove(batch_file.name)


def write_batch_file(tmp_path: Path, contents: str) -> str:
    batch_path = tmp_path / 'batch.sql'
    batch_path.write_text(contents, encoding='utf-8')
    return str(batch_path)


def write_checkpoint_file(tmp_path: Path, contents: str) -> str:
    checkpoint_path = tmp_path / 'checkpoint.sql'
    checkpoint_path.write_text(contents, encoding='utf-8')
    return str(checkpoint_path)


def test_replay_checkpoint_file_returns_zero_without_replayable_batch(tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    assert batch_mode.replay_checkpoint_file(batch_path, None, resume=True) == 0

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match='incompatible with reading from the standard input'):
        batch_mode.replay_checkpoint_file('-', checkpoint, resume=True)


def test_replay_checkpoint_file_returns_zero_when_checkpoint_is_missing(tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')
    checkpoint_path = str(tmp_path / 'missing-checkpoint.sql')

    assert batch_mode.replay_checkpoint_file(batch_path, checkpoint_path, resume=True) == 0


@pytest.mark.parametrize(
    'batch',
    (
        'delimiter //\nselect 1//\nselect 2//\n',
        'delimiter $$\ncreate procedure p() begin select 1; select 2; end$$\ndelimiter ;\nselect 3;\n',
    ),
)
def test_replay_checkpoint_file_replays_custom_delimiter_batch(tmp_path: Path, batch: str) -> None:
    batch_path = write_batch_file(tmp_path, batch)
    with open(batch_path, encoding='utf-8') as batch_h:
        statements = [statement for statement, _counter in batch_mode.statements_from_filehandle(batch_h)]
    # written the way run_query writes it
    checkpoint = write_checkpoint_file(tmp_path, ''.join(statement.rstrip('\n') + '\n' for statement in statements))

    assert batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True) == len(statements)


def test_replay_checkpoint_file_rejects_checkpoint_longer_than_batch(tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\nselect 2;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match='Checkpoint script longer than batch script.'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True)


def test_replay_checkpoint_file_marks_progress_failed_when_checkpoint_is_longer(
    monkeypatch,
    tmp_path: Path,
) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')
    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\nselect 2;\n')
    DummySpinner.instances.clear()
    monkeypatch.setattr(batch_mode, 'yaspin', DummySpinner)

    with pytest.raises(batch_mode.CheckpointReplayError, match='Checkpoint script longer than batch script.'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True, progress=True)

    assert DummySpinner.instances[0].fail_calls == ['✘']


@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_replay_checkpoint_file_rejects_batch_read_error(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: (_ for _ in ()).throw(ValueError('bad batch')))

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match=f'Error reading --batch file: {batch_path}: bad batch'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True)


@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_replay_checkpoint_file_marks_progress_failed_for_batch_read_error(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')
    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')
    DummySpinner.instances.clear()
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: (_ for _ in ()).throw(ValueError('bad batch')))
    monkeypatch.setattr(batch_mode, 'yaspin', DummySpinner)

    with pytest.raises(batch_mode.CheckpointReplayError, match=f'Error reading --batch file: {batch_path}: bad batch'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True, progress=True)

    assert DummySpinner.instances[0].fail_calls == ['✘']


@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_replay_checkpoint_file_rejects_batch_iteration_error(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    def raise_on_next():
        raise ValueError('bad batch iterator')
        yield

    def fake_statements_from_filehandle(handle):
        if handle.name == batch_path:
            return raise_on_next()
        return iter([('select 1;', 0)])

    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', fake_statements_from_filehandle)

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match=f'Error reading --batch file: {batch_path}: bad batch iterator'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True)


@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_replay_checkpoint_file_marks_progress_failed_for_batch_iteration_error(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    def raise_on_next():
        raise ValueError('bad batch iterator')
        yield

    def fake_statements_from_filehandle(handle):
        if handle.name == batch_path:
            return raise_on_next()
        return iter([('select 1;', 0)])

    DummySpinner.instances.clear()
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', fake_statements_from_filehandle)
    monkeypatch.setattr(batch_mode, 'yaspin', DummySpinner)

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match=f'Error reading --batch file: {batch_path}: bad batch iterator'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True, progress=True)

    assert DummySpinner.instances[0].fail_calls == ['✘']


@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_replay_checkpoint_file_rejects_checkpoint_read_error(tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')
    Path(checkpoint).write_bytes(b'\xff')  # not UTF-8

    with pytest.raises(batch_mode.CheckpointReplayError, match=f'Error reading --checkpoint file: {checkpoint}: .*invalid start byte'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True)


@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_replay_checkpoint_file_marks_progress_failed_for_checkpoint_read_error(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    DummySpinner.instances.clear()
    monkeypatch.setattr(batch_mode, 'yaspin', DummySpinner)

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')
    Path(checkpoint).write_bytes(b'\xff')  # not UTF-8

    with pytest.raises(batch_mode.CheckpointReplayError, match=f'Error reading --checkpoint file: {checkpoint}: .*invalid start byte'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True, progress=True)

    assert DummySpinner.instances[0].fail_calls == ['✘']


def test_replay_checkpoint_file_rejects_missing_files(tmp_path: Path) -> None:
    batch_path = str(tmp_path / 'missing.sql')

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match='FileNotFoundError'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True)


def test_replay_checkpoint_file_marks_progress_failed_for_missing_files(monkeypatch, tmp_path: Path) -> None:
    batch_path = str(tmp_path / 'missing.sql')
    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')
    DummySpinner.instances.clear()
    monkeypatch.setattr(batch_mode, 'yaspin', DummySpinner)

    with pytest.raises(batch_mode.CheckpointReplayError, match='FileNotFoundError'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True, progress=True)

    assert DummySpinner.instances[0].fail_calls == ['✘']


def test_replay_checkpoint_file_rejects_open_errors(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')

    monkeypatch.setattr(batch_mode.click, 'open_file', lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError('open failed')))

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    with pytest.raises(batch_mode.CheckpointReplayError, match='OSError'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True)


def test_replay_checkpoint_file_marks_progress_failed_for_open_errors(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')
    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')
    DummySpinner.instances.clear()
    monkeypatch.setattr(batch_mode.click, 'open_file', lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError('open failed')))
    monkeypatch.setattr(batch_mode, 'yaspin', DummySpinner)

    with pytest.raises(batch_mode.CheckpointReplayError, match='OSError'):
        batch_mode.replay_checkpoint_file(batch_path, checkpoint, resume=True, progress=True)

    assert DummySpinner.instances[0].fail_calls == ['✘']


@pytest.mark.parametrize(
    ('format_name', 'header_printed', 'expected'),
    (
        ('csv', True, 'csv-noheader'),
        ('tsv', True, 'tsv_noheader'),
        ('table', True, 'ascii'),
        ('vertical', True, 'tsv'),
        ('csv', False, 'csv'),
        ('tsv', False, 'tsv'),
        ('table', False, 'ascii'),
        ('vertical', False, 'tsv'),
    ),
)
def test_dispatch_batch_statements_sets_expected_output_format(
    format_name: str,
    header_printed: bool,
    expected: str,
) -> None:
    mycli = DummyMyCli()
    cli_args = DummyCliArgs(format=format_name, checkpoint='cp')

    dispatch_batch_statements(mycli, cli_args, 'select 1;', 0, header_printed)

    assert mycli.main_formatter.format_name == expected
    assert mycli.ran_queries == [('select 1;', 'cp', True)]


@pytest.mark.parametrize(
    ('statement', 'header_printed', 'expected'),
    (
        ('use db;', False, False),
        ('select 1;', False, True),
        ('use db;', True, True),
    ),
)
def test_dispatch_batch_statements_returns_whether_a_header_was_printed(statement: str, header_printed: bool, expected: bool) -> None:
    assert dispatch_batch_statements(DummyMyCli(), DummyCliArgs(format='csv'), statement, 0, header_printed) is expected


def test_dispatch_batch_statements_confirms_destructive_queries_before_running(monkeypatch) -> None:
    mycli = DummyMyCli(destructive_warning=True)
    cli_args = DummyCliArgs(warn_batch=True)
    opened_tty = object()

    monkeypatch.setattr(batch_mode, 'is_destructive', lambda _keywords, _statement: True)
    monkeypatch.setattr(batch_mode, 'confirm_destructive_query', lambda _keywords, _statement: True)
    monkeypatch.setattr(batch_mode, 'open', lambda _path: opened_tty, raising=False)
    monkeypatch.setattr(batch_mode, 'sys', SimpleNamespace(stdin=None))

    dispatch_batch_statements(mycli, cli_args, 'drop table demo;', 0)

    assert batch_mode.sys.stdin is opened_tty
    assert mycli.ran_queries == [('drop table demo;', None, True)]


def test_dispatch_batch_statements_skips_query_when_destructive_confirmation_is_rejected(monkeypatch) -> None:
    mycli = DummyMyCli(destructive_warning=True)
    cli_args = DummyCliArgs(warn_batch=True)

    monkeypatch.setattr(batch_mode, 'is_destructive', lambda _keywords, _statement: True)
    monkeypatch.setattr(batch_mode, 'confirm_destructive_query', lambda _keywords, _statement: False)
    monkeypatch.setattr(batch_mode, 'open', lambda _path: object(), raising=False)
    monkeypatch.setattr(batch_mode, 'sys', SimpleNamespace(stdin=None))

    dispatch_batch_statements(mycli, cli_args, 'drop table demo;', 0)

    assert mycli.ran_queries == []


def test_dispatch_batch_statements_raises_when_tty_cannot_be_opened(monkeypatch) -> None:
    mycli = DummyMyCli(destructive_warning=True)
    cli_args = DummyCliArgs(warn_batch=True)

    monkeypatch.setattr(batch_mode, 'is_destructive', lambda _keywords, _statement: True)
    monkeypatch.setattr(batch_mode, 'open', lambda _path: (_ for _ in ()).throw(OSError('tty unavailable')), raising=False)

    with pytest.raises(OSError, match='tty unavailable'):
        dispatch_batch_statements(mycli, cli_args, 'drop table demo;', 0)

    assert mycli.logger.warning_messages == ['Unable to open TTY as stdin.']


def test_dispatch_batch_statements_sleeps_and_reraises_query_errors(monkeypatch) -> None:
    mycli = DummyMyCli(run_query_error=RuntimeError('boom'))
    cli_args = DummyCliArgs(throttle=0.25)
    sleep_calls: list[float] = []
    secho_calls: list[tuple[str, bool, str]] = []

    monkeypatch.setattr(batch_mode.time, 'sleep', lambda seconds: sleep_calls.append(seconds))
    monkeypatch.setattr(
        batch_mode.click,
        'secho',
        lambda message, err, fg: secho_calls.append((message, err, fg)),
    )

    with pytest.raises(RuntimeError, match='boom'):
        dispatch_batch_statements(mycli, cli_args, 'select 1;', 1)

    assert sleep_calls == [0.25]
    assert secho_calls == []


def test_main_batch_with_progress_bar_returns_error_when_batch_is_missing() -> None:
    assert main_batch_with_progress_bar(DummyMyCli(), DummyCliArgs()) == 1


def test_main_batch_with_progress_bar_rejects_non_files(monkeypatch, tmp_path) -> None:
    messages: list[tuple[str, bool, str]] = []
    cli_args = DummyCliArgs(batch=str(tmp_path))

    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert '--progress is only compatible with a plain file.' in messages[0][0]
    assert messages[0][1] is True
    assert messages[0][2] == 'red'


def test_main_batch_with_progress_bar_handles_open_errors(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    cli_args = DummyCliArgs(batch='missing.sql')

    monkeypatch.setattr(batch_mode.os.path, 'exists', lambda _path: False)
    monkeypatch.setattr(batch_mode.click, 'open_file', lambda _path, **_kwargs: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert messages == [('Failed to open --batch file: missing.sql', True, 'red')]


def test_main_batch_with_progress_bar_handles_counting_value_errors(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    count_handle = DummyFile('count')
    cli_args = DummyCliArgs(batch='statements.sql')

    monkeypatch.setattr(batch_mode.os.path, 'exists', lambda _path: False)
    monkeypatch.setattr(batch_mode.click, 'open_file', lambda _path, **_kwargs: count_handle)
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: (_ for _ in ()).throw(ValueError('bad sql')))
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert messages == [('Error reading --batch file: statements.sql: bad sql', True, 'red')]


def test_main_batch_with_progress_bar_processes_all_statements(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    count_handle = DummyFile('count')
    run_handle = DummyFile('run')
    open_calls: list[str] = []
    dispatch_calls: list[tuple[str, int]] = []
    cli_args = DummyCliArgs(batch='statements.sql')

    def fake_open_file(path: str, **_kwargs: Any) -> DummyFile:
        open_calls.append(path)
        return count_handle if len(open_calls) == 1 else run_handle

    def fake_statements_from_filehandle(handle: DummyFile):
        if handle is count_handle:
            return iter([('select 1;', 0), ('select 2;', 1)])
        return iter([('select 1;', 0), ('select 2;', 1)])

    DummyProgressBar.calls.clear()
    monkeypatch.setattr(batch_mode.os.path, 'exists', lambda _path: False)
    monkeypatch.setattr(batch_mode.click, 'open_file', fake_open_file)
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', fake_statements_from_filehandle)
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'ProgressBar', DummyProgressBar)
    monkeypatch.setattr(batch_mode.prompt_toolkit.output, 'create_output', lambda **_kwargs: object())
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=False))

    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert messages == [('Ignoring STDIN since --batch was also given.', True, 'yellow')]
    assert dispatch_calls == [('select 1;', 0), ('select 2;', 1)]
    assert DummyProgressBar.calls == [[0, 1]]
    assert count_handle.closed is True
    assert run_handle.closed is True


def test_main_batch_with_progress_bar_returns_error_when_dispatch_fails(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    count_handle = DummyFile('count')
    run_handle = DummyFile('run')
    open_calls = 0
    cli_args = DummyCliArgs(batch='statements.sql')

    def fake_open_file(_path: str, **_kwargs: Any) -> DummyFile:
        nonlocal open_calls
        open_calls += 1
        return count_handle if open_calls == 1 else run_handle

    def fake_statements_from_filehandle(handle: DummyFile):
        if handle is count_handle:
            return iter([('select 1;', 0)])
        return iter([('select 1;', 0)])

    monkeypatch.setattr(batch_mode.os.path, 'exists', lambda _path: False)
    monkeypatch.setattr(batch_mode.click, 'open_file', fake_open_file)
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', fake_statements_from_filehandle)
    monkeypatch.setattr(batch_mode, 'ProgressBar', DummyProgressBar)
    monkeypatch.setattr(batch_mode.prompt_toolkit.output, 'create_output', lambda **_kwargs: object())
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, _statement, _counter, _header_printed: (_ for _ in ()).throw(OSError('dispatch failed')),
    )
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert messages == [('dispatch failed', True, 'red')]
    assert run_handle.closed is True


def test_main_batch_without_progress_bar_returns_error_when_batch_is_missing() -> None:
    assert main_batch_without_progress_bar(DummyMyCli(), DummyCliArgs()) == 1


def test_main_batch_without_progress_bar_handles_open_errors(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    cli_args = DummyCliArgs(batch='missing.sql')

    monkeypatch.setattr(batch_mode.click, 'open_file', lambda _path, **_kwargs: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert messages == [('Failed to open --batch file: missing.sql', True, 'red')]


def test_main_batch_without_progress_bar_processes_statements(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    batch_handle = DummyFile('run')
    dispatch_calls: list[tuple[str, int]] = []
    cli_args = DummyCliArgs(batch='statements.sql')

    monkeypatch.setattr(batch_mode.click, 'open_file', lambda _path, **_kwargs: batch_handle)
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: iter([('select 1;', 0), ('select 2;', 1)]))
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=False))

    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert messages == [('Ignoring STDIN since --batch was also given.', True, 'red')]
    assert dispatch_calls == [('select 1;', 0), ('select 2;', 1)]
    assert batch_handle.closed is True


def test_batch_stops_on_source_error_without_checkpointing_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    cli = cast(Any, test_utils).make_bare_mycli()
    cli.sql_execute = SimpleNamespace(run=lambda query: cli.execute_from_file(query.split(maxsplit=1)[1]))
    checkpoint = tmp_path / 'done.sql'
    args = DummyCliArgs(batch=write_batch_file(tmp_path, '/source missing.sql\n'), checkpoint=str(checkpoint))

    result = main_batch_without_progress_bar(cli, args)
    cli.checkpoint.close()

    assert result == 1
    assert 'missing.sql' in capsys.readouterr().err
    assert checkpoint.read_text(encoding='utf-8') == ''


def test_main_batch_without_progress_bar_skips_checkpoint_prefix(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\nselect 2;\nselect 3;\n')
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\nselect 2;\n')

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert dispatch_calls == [('select 3;', 2)]


def test_main_batch_without_progress_bar_reads_utf8_batch_and_checkpoint(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, "select 'Łukasz ✨';\nselect 2;\n")
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, "select 'Łukasz ✨';\n")

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert dispatch_calls == [('select 2;', 1)]


def test_main_batch_without_progress_bar_ignores_leading_byte_order_mark(monkeypatch, tmp_path: Path) -> None:
    batch_path = tmp_path / 'batch.sql'
    batch_path.write_bytes(b'\xef\xbb\xbfselect 1;\nselect 2;\n')
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    cli_args = DummyCliArgs(batch=str(batch_path))
    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert dispatch_calls == [('select 1;', 0), ('select 2;', 1)]


def test_main_batch_without_progress_bar_skips_only_matching_duplicate_prefix(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\nselect 1;\nselect 2;\n')
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert dispatch_calls == [('select 1;', 1), ('select 2;', 2)]


def test_main_batch_without_progress_bar_fails_on_mismatched_checkpoint(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\nselect 2;\n')
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, 'select 9;\n')

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert dispatch_calls == []


def test_main_batch_without_progress_bar_succeeds_when_checkpoint_skips_all(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\nselect 2;\n')
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\nselect 2;\n')

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert dispatch_calls == []


def test_main_batch_with_progress_bar_skips_checkpoint_prefix_and_counts_all_statements(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\nselect 2;\nselect 3;\n')
    dispatch_calls: list[tuple[str, int]] = []

    DummyProgressBar.calls.clear()
    monkeypatch.setattr(batch_mode, 'ProgressBar', DummyProgressBar)
    monkeypatch.setattr(batch_mode.prompt_toolkit.output, 'create_output', lambda **_kwargs: object())
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, 'select 1;\n')

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 0
    assert dispatch_calls == [('select 2;', 1), ('select 3;', 2)]
    assert DummyProgressBar.calls == [[0, 1, 2]]


def test_main_batch_with_progress_bar_reads_utf8_batch(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, "select 'Łukasz ✨';\nselect 2;\n")
    dispatch_calls: list[tuple[str, int]] = []

    DummyProgressBar.calls.clear()
    monkeypatch.setattr(batch_mode, 'ProgressBar', DummyProgressBar)
    monkeypatch.setattr(batch_mode.prompt_toolkit.output, 'create_output', lambda **_kwargs: object())
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_with_progress_bar(DummyMyCli(), DummyCliArgs(batch=batch_path))

    assert result == 0
    assert dispatch_calls == [("select 'Łukasz ✨';", 0), ('select 2;', 1)]


def test_main_batch_with_progress_bar_returns_error_when_checkpoint_replay_fails(monkeypatch, tmp_path: Path) -> None:
    batch_path = write_batch_file(tmp_path, 'select 1;\n')
    messages: list[tuple[str, bool, str]] = []

    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    checkpoint = write_checkpoint_file(tmp_path, 'select 9;\n')

    cli_args = DummyCliArgs(batch=batch_path, checkpoint=checkpoint, resume=True)
    result = main_batch_with_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert messages == [(f'Error replaying --checkpoint file: {checkpoint}: Statement mismatch: select 9;.', True, 'red')]


def test_main_batch_without_progress_bar_returns_error_when_iteration_fails(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []
    batch_handle = DummyFile('run')
    cli_args = DummyCliArgs(batch='statements.sql')

    monkeypatch.setattr(batch_mode.click, 'open_file', lambda _path, **_kwargs: batch_handle)
    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: (_ for _ in ()).throw(ValueError('bad sql')))
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))
    monkeypatch.setattr(batch_mode, 'sys', make_fake_sys(stdin_tty=True))

    result = main_batch_without_progress_bar(DummyMyCli(), cli_args)

    assert result == 1
    assert messages == [('bad sql', True, 'red')]


def test_main_batch_from_stdin_processes_statements(monkeypatch) -> None:
    dispatch_calls: list[tuple[str, int]] = []

    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: iter([('select 1;', 0), ('select 2;', 1)]))
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, counter, _header_printed: dispatch_calls.append((statement, counter)),
    )

    result = main_batch_from_stdin(DummyMyCli(), DummyCliArgs())

    assert result == 0
    assert dispatch_calls == [('select 1;', 0), ('select 2;', 1)]


def read_stdin_statements(monkeypatch, stdin: TextIOWrapper) -> list[str]:
    statements: list[str] = []
    monkeypatch.setattr(sys, 'stdin', stdin)
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _cli_args, statement, _counter, _header_printed: statements.append(statement),
    )

    cli_runner.read_stdin_as_utf8()

    assert main_batch_from_stdin(DummyMyCli(), DummyCliArgs()) == 0
    return statements


@pytest.mark.parametrize('byte_order_mark', [b'', b'\xef\xbb\xbf'])
def test_main_batch_from_stdin_reads_utf8(monkeypatch, byte_order_mark: bytes) -> None:
    contents = byte_order_mark + "select 'Łukasz ✨';\nselect 2;\n".encode()
    # Python opens redirected input like this on Windows.
    stdin = TextIOWrapper(BytesIO(contents), encoding='cp1252', errors='surrogateescape')

    assert read_stdin_statements(monkeypatch, stdin) == ["select 'Łukasz ✨';", 'select 2;']


def test_main_batch_from_stdin_keeps_line_endings_in_strings(monkeypatch) -> None:
    # Python opens redirected input like this on Linux and macOS.
    stdin = TextIOWrapper(BytesIO(b"select 'a\r\nb\rc';\n"), encoding='utf-8', newline='\n')

    assert read_stdin_statements(monkeypatch, stdin) == ["select 'a\r\nb\rc';"]


@pytest.mark.parametrize(('format_name', 'later'), (('csv', 'csv-noheader'), ('tsv', 'tsv_noheader')))
def test_batch_header_waits_for_the_first_result_set(monkeypatch, format_name: str, later: str) -> None:
    mycli = DummyMyCli()
    monkeypatch.setattr(batch_mode, 'sys', SimpleNamespace(stdin=StringIO('use db;\nset @a = 1;\nselect 1;\nselect 2;\n')))

    assert main_batch_from_stdin(mycli, DummyCliArgs(format=format_name)) == 0
    assert mycli.used_formats == [format_name, format_name, format_name, later]


def test_resumed_batch_prints_no_header(tmp_path: Path) -> None:
    batch_path = tmp_path / 'batch.sql'
    batch_path.write_text('select 1;\nselect 2;\n', encoding='utf-8')
    checkpoint_path = tmp_path / 'checkpoint.sql'
    checkpoint_path.write_text('select 1;\n', encoding='utf-8')
    mycli = DummyMyCli()

    cli_args = DummyCliArgs(batch=str(batch_path), format='csv', checkpoint=str(checkpoint_path), resume=True)
    assert main_batch_without_progress_bar(mycli, cli_args) == 0
    assert mycli.used_formats == ['csv-noheader']


def test_main_batch_from_stdin_returns_error_for_value_errors(monkeypatch) -> None:
    messages: list[tuple[str, bool, str]] = []

    monkeypatch.setattr(batch_mode, 'statements_from_filehandle', lambda _handle: (_ for _ in ()).throw(ValueError('bad stdin')))
    monkeypatch.setattr(batch_mode.click, 'secho', lambda message, err, fg: messages.append((message, err, fg)))

    result = main_batch_from_stdin(DummyMyCli(), DummyCliArgs())

    assert result == 1
    assert messages == [('bad stdin', True, 'red')]


@pytest.mark.parametrize(
    ('contents', 'extra_args', 'expected_queries', 'expected_progress'),
    (
        ('select 2;', [], ['select 2;'], None),
        ('select 2; select 3;\nselect 4;\n', [], ['select 2;', 'select 3;', 'select 4;'], None),
        ('select 2;\nselect 2;\nselect 2;\n', ['--progress'], ['select 2;', 'select 2;', 'select 2;'], [[0, 1, 2]]),
        ('select 2; select 3;\nselect 4;\n', ['--progress'], ['select 2;', 'select 3;', 'select 4;'], [[0, 1, 2]]),
    ),
)
def test_click_batch_file_modes(monkeypatch, contents: str, extra_args: list[str], expected_queries: list[str], expected_progress) -> None:
    mycli_main, mycli_main_batch, MockMyCli = noninteractive_mock_mycli(monkeypatch)
    runner = CliRunner()
    MockMyCli.ran_queries = []

    if '--progress' in extra_args:
        patch_progress_mode(monkeypatch, mycli_main, mycli_main_batch)

    result, _batch_file_name = invoke_click_batch(runner, mycli_main, contents, extra_args)

    assert result.exit_code == 0
    assert MockMyCli.ran_queries == expected_queries
    if expected_progress is not None:
        assert DummyProgressBar.calls == expected_progress


def test_click_batch_file_skips_checkpoint_prefix(monkeypatch, tmp_path: Path) -> None:
    mycli_main, _mycli_main_batch, MockMyCli = noninteractive_mock_mycli(monkeypatch)
    runner = CliRunner()
    MockMyCli.ran_queries = []
    checkpoint_path = tmp_path / 'checkpoint.sql'
    checkpoint_path.write_text('select 2;\n', encoding='utf-8')

    result, _batch_file_name = invoke_click_batch(
        runner,
        mycli_main,
        'select 2;\nselect 3;\n',
        [f'--checkpoint={checkpoint_path}', '--resume'],
    )

    assert result.exit_code == 0
    assert MockMyCli.ran_queries == ['select 3;']


def test_batch_file_with_progress_requires_plain_file(monkeypatch, tmp_path) -> None:
    mycli_main, mycli_main_batch, MockMyCli = noninteractive_mock_mycli(monkeypatch)
    runner = CliRunner()

    patch_progress_mode(monkeypatch, mycli_main, mycli_main_batch)

    result = runner.invoke(
        mycli_main.click_entrypoint,
        args=['--batch', str(tmp_path), '--progress'],
    )

    assert result.exit_code != 0
    assert '--progress is only compatible with a plain file.' in result.output
    assert MockMyCli.ran_queries == []


def test_batch_file_open_error(monkeypatch) -> None:
    mycli_main, _mycli_main_batch, MockMyCli = noninteractive_mock_mycli(monkeypatch)
    runner = CliRunner()

    result = runner.invoke(mycli_main.click_entrypoint, args=['--batch', 'definitely_missing_file.sql'])

    assert result.exit_code != 0
    assert 'Failed to open --batch file' in result.output
    assert MockMyCli.ran_queries == []
