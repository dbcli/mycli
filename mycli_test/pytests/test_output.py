from __future__ import annotations

import itertools
import json
import shutil
import sys
from threading import Event
from time import monotonic
from types import ModuleType, SimpleNamespace
from typing import Any, cast

from cli_helpers.tabular_output import TabularOutputFormatter
import click
from configobj import ConfigObj
import prompt_toolkit
from prompt_toolkit.formatted_text import ANSI, FormattedText, to_plain_text
import pytest

from mycli import compat
from mycli import output as output_module
from mycli.output import OutputMixin
from mycli.packages.execution.background_runner import BackgroundRunner
from mycli.packages.execution.sql_execute import SQLExecute
from mycli.packages.sql_result.sql_result import SQLResult
from mycli.packages.tabular_output import sql_format
from mycli.types import ImageProtocol
from mycli_test.utils import DummyFormatter, FakeCursorBase, make_bare_mycli, make_streaming_cursor  # type: ignore[attr-defined]


def test_output_timing_logs_and_prints_with_default_style(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    logged: list[Any] = []
    printed: list[tuple[Any, Any]] = []
    cli.log_output = lambda value: logged.append(value)  # type: ignore[assignment]
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: printed.append((text, style)))

    OutputMixin.output_timing(cli, '0.12 sec')

    assert logged == ['0.12 sec']
    assert to_plain_text(printed[0][0]) == '0.12 sec'
    assert list(printed[0][0])[0][0].strip() == 'class:output.timing'
    assert printed[0][1] == cli.prompt_toolkit_style


def test_output_timing_uses_warning_style(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.log_output = lambda value: None  # type: ignore[assignment]
    printed: list[Any] = []
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: printed.append(text))

    OutputMixin.output_timing(cli, '0.34 sec', is_warnings_style=True)

    assert list(printed[0])[0][0].strip() == 'class:warnings.timing'


def test_log_query_and_log_output_write_plain_text(tmp_path) -> None:
    cli = make_bare_mycli()
    logfile = tmp_path / 'audit.log'

    with logfile.open('w+', encoding='utf-8') as handle:
        cli.logfile = handle
        OutputMixin.log_query(cli, 'select 1')
        OutputMixin.log_output(cli, ANSI('\x1b[31mhello\x1b[0m'))
        handle.seek(0)
        contents = handle.read()

    assert 'select 1' in contents
    assert 'hello' in contents
    assert '\x1b[31m' not in contents


def test_log_output_ignores_missing_logfile() -> None:
    cli = make_bare_mycli()
    cli.logfile = None

    OutputMixin.log_output(cli, 'nothing to write')


def test_echo_logs_and_prints(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    logged: list[str] = []
    printed: list[tuple[str, dict[str, Any]]] = []
    cli.log_output = lambda value: logged.append(value)  # type: ignore[assignment]
    monkeypatch.setattr(click, 'secho', lambda value, **kwargs: printed.append((value, kwargs)))

    OutputMixin.echo(cli, 'message', fg='red')

    assert logged == ['message']
    assert printed == [('message', {'fg': 'red'})]


def test_output_emits_iterm2_image_without_text_sinks(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.explicit_pager = False
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    logged: list[Any] = []
    emitted: list[str] = []
    cli.log_output = lambda value: logged.append(value)  # type: ignore[assignment]
    monkeypatch.setattr(click, 'echo', lambda value=None, **_kwargs: emitted.append(value))

    OutputMixin.output(cli, itertools.chain(), SQLResult(image=b'png', image_protocol='iterm2'))

    assert logged == []
    assert emitted == ['\x1b]1337;File=name=Y2hhcnQucG5n;size=3;width=auto;height=auto;preserveAspectRatio=1;inline=1:cG5n\x07']


def test_output_emits_kitty_image_in_base64_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.explicit_pager = False
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    emitted: list[tuple[str | None, dict[str, Any]]] = []
    monkeypatch.setattr(click, 'echo', lambda value=None, **kwargs: emitted.append((value, kwargs)))
    image = b'x' * 4000

    OutputMixin.output(cli, itertools.chain(), SQLResult(image=image, image_protocol='kitty'))

    encoded = output_module.base64.b64encode(image).decode('ascii')
    assert emitted == [
        (f'\x1b_Ga=T,f=100,m=1;{encoded[:4096]}\x1b\\', {'nl': False}),
        (f'\x1b_Gm=0;{encoded[4096:]}\x1b\\', {'nl': False}),
        (None, {}),
    ]


@pytest.mark.parametrize('image_protocol', ['iterm2', 'kitty'])
def test_output_suppresses_images_in_windows_console(
    monkeypatch: pytest.MonkeyPatch,
    image_protocol: ImageProtocol,
) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = cast(
        Any,
        SimpleNamespace(output=SimpleNamespace(get_size=lambda: SimpleNamespace(columns=80, rows=24))),
    )
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    emitted: list[str | None] = []
    monkeypatch.setattr(output_module, 'is_windows_console', lambda output: True)
    monkeypatch.setattr(click, 'echo', lambda value=None, **_kwargs: emitted.append(value))

    OutputMixin.output(cli, itertools.chain(), SQLResult(image=b'png', image_protocol=image_protocol))

    assert emitted == []


def test_is_windows_console_detects_prompt_toolkit_backends(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeWin32Output:
        pass

    class FakeWindows10Output:
        pass

    class FakeConEmuOutput:
        pass

    modules = (
        ('prompt_toolkit.output.win32', 'Win32Output', FakeWin32Output),
        ('prompt_toolkit.output.windows10', 'Windows10_Output', FakeWindows10Output),
        ('prompt_toolkit.output.conemu', 'ConEmuOutput', FakeConEmuOutput),
    )
    for module_name, class_name, output_class in modules:
        module = ModuleType(module_name)
        setattr(module, class_name, output_class)
        monkeypatch.setitem(sys.modules, module_name, module)
    monkeypatch.setattr(compat.sys, 'platform', 'win32')

    assert compat.is_windows_console(FakeWin32Output())
    assert compat.is_windows_console(FakeWindows10Output())
    assert compat.is_windows_console(FakeConEmuOutput())
    assert not compat.is_windows_console(object())


def test_is_windows_console_ignores_non_windows_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compat.sys, 'platform', 'cygwin')

    assert not compat.is_windows_console(object())


def test_get_output_margin_renders_prompt_once_and_counts_status_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_lines = 0
    cli.prompt_format = 'ignored'
    cli.prompt_session = None
    cli.get_reserved_space = lambda: 2  # type: ignore[assignment]
    monkeypatch.setattr(output_module.repl_mode, 'render_prompt_string', lambda *_args: FormattedText([('', 'one\ntwo')]))
    monkeypatch.setattr(output_module.special_commands, 'is_timing_enabled', lambda: True)

    margin = OutputMixin.get_output_margin(cli, 'ok\nwarning')

    assert margin == 7
    assert cli.prompt_lines == 2


def test_get_output_margin_uses_prompt_session_render_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_lines = 0
    cli.prompt_session = cast(Any, SimpleNamespace(app=SimpleNamespace(render_counter=9)))
    cli.get_reserved_space = lambda: 1  # type: ignore[assignment]
    render_counters: list[int] = []

    def render_prompt_string(_cli: Any, _prompt_format: str, render_counter: int) -> FormattedText:
        render_counters.append(render_counter)
        return FormattedText([('', 'prompt')])

    monkeypatch.setattr(output_module.repl_mode, 'render_prompt_string', render_prompt_string)
    monkeypatch.setattr(output_module.special_commands, 'is_timing_enabled', lambda: False)

    assert OutputMixin.get_output_margin(cli) == 2
    assert render_counters == [9]


def test_output_writes_lines_sinks_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    logged: list[Any] = []
    tee: list[str] = []
    once: list[str] = []
    pipe_once: list[str] = []
    printed_lines: list[str] = []
    printed_status: list[Any] = []
    cli.log_output = lambda value: logged.append(value)  # type: ignore[assignment]
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: tee.append(value))
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: once.append(value))
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: pipe_once.append(value))
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: False)
    monkeypatch.setattr(click, 'secho', lambda value, **_kwargs: printed_lines.append(value))
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: printed_status.append(text))

    OutputMixin.output(cli, itertools.chain(['row 1', 'row 2']), SQLResult(status='done'))

    assert logged == ['row 1', 'row 2', 'done']
    assert tee == ['row 1', 'row 2']
    assert once == ['row 1', 'row 2']
    assert pipe_once == ['row 1', 'row 2']
    assert printed_lines == ['row 1', 'row 2']
    assert to_plain_text(printed_status[0]) == 'done'
    assert list(printed_status[0])[0][0].strip() == 'class:output.status'


def test_output_uses_prompt_session_size(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = cast(
        Any,
        SimpleNamespace(output=SimpleNamespace(get_size=lambda: SimpleNamespace(columns=80, rows=24))),
    )
    cli.explicit_pager = False
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    printed_lines: list[str] = []
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: False)
    monkeypatch.setattr(click, 'secho', lambda value, **_kwargs: printed_lines.append(value))

    OutputMixin.output(cli, itertools.chain(['row']), SQLResult())

    assert printed_lines == ['row']


@pytest.mark.parametrize('paged', [False, True])
def test_rendering_stops_before_terminal_output(monkeypatch: pytest.MonkeyPatch, paged: bool) -> None:
    cli = make_bare_mycli()
    runner = BackgroundRunner(0)
    runner.show_state = True
    runner.started = monotonic() - 1
    cli.sql_execute = cast(Any, SimpleNamespace(background_runner=runner))
    cli.prompt_session = None
    cli.explicit_pager = paged
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    rendered = Event()
    printed: list[str] = []
    monkeypatch.setattr(runner, '_display', lambda *args: rendered.set())
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: paged)

    def rows() -> Any:
        assert rendered.wait(2)
        yield 'row'

    def print_line(line: str, **kwargs: Any) -> None:
        assert runner._render_thread is None
        assert not runner.visible
        printed.append(line)

    monkeypatch.setattr(click, 'secho', print_line)
    monkeypatch.setattr(click, 'echo_via_pager', lambda lines: print_line(''.join(lines)))
    try:
        OutputMixin.output(cli, itertools.chain(rows()), SQLResult())
        assert printed == ['row\n' if paged else 'row']
    finally:
        runner.close()


def test_output_flushes_buffer_when_content_does_not_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: output_module.DEFAULT_HEIGHT  # type: ignore[assignment]
    printed_lines: list[str] = []
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: False)
    monkeypatch.setattr(click, 'secho', lambda value, **_kwargs: printed_lines.append(value))

    OutputMixin.output(cli, itertools.chain(['row 1', 'row 2']), SQLResult())

    assert printed_lines == ['row 1', 'row 2']


def test_output_switches_to_pager_when_content_does_not_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: output_module.DEFAULT_HEIGHT  # type: ignore[assignment]
    paged_lines: list[str] = []
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: True)
    monkeypatch.setattr(click, 'echo_via_pager', lambda values: paged_lines.extend(list(values)))

    OutputMixin.output(cli, itertools.chain(['row']), SQLResult())

    assert paged_lines == ['row\n']


def test_output_ignores_style_escapes_when_checking_width(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    printed_lines: list[str] = []
    header = '| ' + ' | '.join(f'\x1b[38;5;47;01mcol{i}\x1b[39;00m' for i in range(5)) + ' |'
    assert len(header) > output_module.DEFAULT_WIDTH
    assert len(output_module.strip_ansi(header)) < output_module.DEFAULT_WIDTH
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: True)
    monkeypatch.setattr(click, 'secho', lambda value, **_kwargs: printed_lines.append(value))
    monkeypatch.setattr(click, 'echo_via_pager', lambda values: pytest.fail('a result that fits the terminal must not be paged'))

    OutputMixin.output(cli, itertools.chain([header]), SQLResult())

    assert printed_lines == [header]


def test_output_redirected_skips_screen_printing(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    printed_lines: list[str] = []
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: True)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: False)
    monkeypatch.setattr(click, 'secho', lambda value, **_kwargs: printed_lines.append(value))

    OutputMixin.output(cli, itertools.chain(['row']), SQLResult())

    assert printed_lines == []


def test_output_uses_warning_status_style(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    printed_status: list[Any] = []
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: printed_status.append(text))

    OutputMixin.output(cli, itertools.chain([]), SQLResult(status='warning'), is_warnings_style=True)

    assert list(printed_status[0])[0][0].strip() == 'class:warnings.status'


def test_output_preserves_formatted_status(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    printed_status: list[Any] = []
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: printed_status.append(text))
    status = FormattedText([('class:custom', 'formatted')])

    OutputMixin.output(cli, itertools.chain([]), SQLResult(status=status))

    assert to_plain_text(printed_status[0]) == 'formatted'


def test_output_sends_buffer_to_pager_when_pager_is_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = True
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    paged_lines: list[str] = []
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_pager_enabled', lambda: True)
    monkeypatch.setattr(click, 'echo_via_pager', lambda values: paged_lines.extend(list(values)))
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: None)

    OutputMixin.output(cli, itertools.chain(['row 1', 'row 2']), SQLResult())

    assert paged_lines == ['row 1\n', 'row 2\n']


def test_output_sends_buffer_to_explorer_and_clears_temporary_pager(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.explorer_command = 'explorer-cmd'
    cli.explorer_exists = lambda: True  # type: ignore[method-assign]
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    paged_lines: list[str] = []
    monkeypatch.delenv('PAGER', raising=False)
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: True)
    monkeypatch.setattr(click, 'echo_via_pager', lambda values: paged_lines.extend(list(values)))
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: None)

    OutputMixin.output(cli, itertools.chain(['row 1', 'row 2']), SQLResult())

    assert paged_lines == ['row 1\n', 'row 2\n']
    assert 'PAGER' not in output_module.os.environ


def test_output_sends_buffer_to_explorer_and_restores_existing_pager(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.explorer_command = 'explorer-cmd'
    cli.explorer_exists = lambda: True  # type: ignore[method-assign]
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    paged_lines: list[str] = []
    monkeypatch.setenv('PAGER', 'original-pager')
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: True)
    monkeypatch.setattr(click, 'echo_via_pager', lambda values: paged_lines.extend(list(values)))
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: None)

    OutputMixin.output(cli, itertools.chain(['row']), SQLResult())

    assert paged_lines == ['row\n']
    assert output_module.os.environ['PAGER'] == 'original-pager'


@pytest.mark.parametrize('original_pager', [None, '', 'original-pager'])
@pytest.mark.parametrize('fails', [False, True])
def test_explorer_restores_pager_even_on_error(monkeypatch: pytest.MonkeyPatch, original_pager: str | None, fails: bool) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.explorer_command = 'explorer-cmd'
    cli.explorer_exists = lambda: True  # type: ignore[method-assign]
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    if original_pager is None:
        monkeypatch.delenv('PAGER', raising=False)
    else:
        monkeypatch.setenv('PAGER', original_pager)
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: True)

    def run_pager(values: Any) -> None:
        assert output_module.os.environ['PAGER'] == 'explorer-cmd'
        assert list(values) == ['row\n']
        if fails:
            raise OSError('unable to start explorer')

    monkeypatch.setattr(click, 'echo_via_pager', run_pager)
    if fails:
        with pytest.raises(OSError, match='unable to start explorer'):
            OutputMixin.output(cli, itertools.chain(['row']), SQLResult())
    else:
        OutputMixin.output(cli, itertools.chain(['row']), SQLResult())

    assert output_module.os.environ.get('PAGER') == original_pager


def test_output_reports_missing_configured_explorer(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.prompt_session = None
    cli.explicit_pager = False
    cli.explorer_command = 'missing-explorer'
    cli.explorer_exists = lambda: False  # type: ignore[method-assign]
    cli.log_output = lambda value: None  # type: ignore[assignment]
    cli.get_output_margin = lambda status=None: 1  # type: ignore[assignment]
    printed_lines: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(output_module.special_commands, 'write_tee', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'write_pipe_once', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: True)
    monkeypatch.setattr(click, 'secho', lambda value, **kwargs: printed_lines.append((value, kwargs)))
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, style=None: None)

    OutputMixin.output(cli, itertools.chain(['row']), SQLResult())

    assert printed_lines == [('Configured explorer command not found: missing-explorer.', {'err': True, 'fg': 'red'})]


def test_configure_pager_uses_more_for_missing_less_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.config = ConfigObj({'main': {'pager': 'less', 'enable_pager': 'True'}})
    pager_calls: list[str] = []
    monkeypatch.setattr(output_module, 'WIN', True)
    monkeypatch.setattr(output_module.shutil, 'which', lambda value: None)
    monkeypatch.setattr(output_module.special_commands, 'set_pager', lambda value: pager_calls.append(value))
    monkeypatch.setattr(output_module.special_commands, 'disable_pager', lambda: None)

    OutputMixin.configure_pager(cli)

    assert pager_calls == ['more']


def test_configure_pager_uses_myclirc_pager_and_sets_less(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.config = ConfigObj({'main': {'pager': 'config-pager', 'enable_pager': 'True'}})
    pager_calls: list[str] = []
    disabled: list[bool] = []
    monkeypatch.delenv('LESS', raising=False)
    monkeypatch.setattr(output_module.special_commands, 'set_pager', lambda value: pager_calls.append(value))
    monkeypatch.setattr(output_module.special_commands, 'disable_pager', lambda: disabled.append(True))

    OutputMixin.configure_pager(cli)

    assert pager_calls == ['config-pager']
    assert disabled == []
    assert cli.explicit_pager is True
    assert output_module.os.environ['LESS'] == '-RXF'


def test_configure_pager_disables_pager_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.config = ConfigObj({'main': {'pager': '', 'enable_pager': 'False'}})
    pager_calls: list[str] = []
    disabled: list[bool] = []
    monkeypatch.setattr(output_module.special_commands, 'set_pager', lambda value: pager_calls.append(value))
    monkeypatch.setattr(output_module.special_commands, 'disable_pager', lambda: disabled.append(True))

    OutputMixin.configure_pager(cli)

    assert pager_calls == []
    assert disabled == [True]
    assert cli.explicit_pager is False


def test_explorer_exists_checks_command_name(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.explorer_command = 'explorer-cmd --with-args'
    checked: list[str] = []
    monkeypatch.setattr(output_module.shutil, 'which', lambda value: checked.append(value) or '/bin/explorer-cmd')  # type: ignore[func-returns-value]

    assert OutputMixin.explorer_exists(cli) is True
    assert checked == ['explorer-cmd']


def test_explorer_exists_returns_false_without_command() -> None:
    cli = make_bare_mycli()
    cli.explorer_command = ''

    assert OutputMixin.explorer_exists(cli) is False


@pytest.fixture
def streaming_output_cli(monkeypatch: pytest.MonkeyPatch) -> Any:
    cli = make_bare_mycli()
    cli.main_formatter = TabularOutputFormatter(format_name='csv')
    cli.redirect_formatter = TabularOutputFormatter(format_name='csv')
    cli.helpers_style = cli.helpers_warnings_style = cli.prompt_toolkit_style = None
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: False)
    return cli


@pytest.mark.parametrize('count', [0, 1, 3])
@pytest.mark.parametrize('redirected', [False, True])
def test_format_sqlresult_finalizes_streaming_count(
    streaming_output_cli: Any, monkeypatch: pytest.MonkeyPatch, count: int, redirected: bool
) -> None:
    cursor = make_streaming_cursor([(index,) for index in range(count)])
    monkeypatch.setattr(cursor, 'fetchall', lambda: pytest.fail('Must iterate without fetchall'))
    result = SQLExecute.__new__(SQLExecute).get_result(cursor)
    assert cursor.rownumber == 0
    formatted = OutputMixin.format_sqlresult(streaming_output_cli, result, is_redirected=redirected)
    assert result.status_plain is None

    list(formatted)

    assert result.status_plain == f'{count} row{"" if count == 1 else "s"} in set'


@pytest.mark.parametrize(
    ('rows', 'expected'),
    [
        ([], []),
        ([('',)], ['']),
        ([('',), ('x',)], ['', 'x']),
    ],
)
def test_format_sqlresult_minimal_redirect_has_a_line_per_row(
    streaming_output_cli: Any, rows: list[tuple[str]], expected: list[str]
) -> None:
    streaming_output_cli.redirect_formatter = TabularOutputFormatter(format_name='minimal')
    result = SQLResult(header=['a'], rows=rows)

    assert list(OutputMixin.format_sqlresult(streaming_output_cli, result, is_redirected=True)) == expected


def test_partial_streaming_output_does_not_finalize_status(streaming_output_cli: Any) -> None:
    cursor = make_streaming_cursor([(1,), (2,)])
    result = SQLExecute.__new__(SQLExecute).get_result(cursor)
    formatted = OutputMixin.format_sqlresult(streaming_output_cli, result)
    next(formatted)
    assert result.status is None


@pytest.mark.parametrize('error', [RuntimeError('fetch failed'), KeyboardInterrupt()])
def test_failed_streaming_output_does_not_finalize_status(
    streaming_output_cli: Any, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    cursor = make_streaming_cursor([])

    def fail() -> None:
        raise error

    monkeypatch.setattr(cursor, 'read_next', fail)
    result = SQLExecute.__new__(SQLExecute).get_result(cursor)
    with pytest.raises(type(error)):
        list(OutputMixin.format_sqlresult(streaming_output_cli, result))
    assert result.status is None


def test_streaming_status_is_stable_after_cursor_reuse(streaming_output_cli: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = make_streaming_cursor([(1,)])
    executor = SQLExecute.__new__(SQLExecute)
    first = executor.get_result(cursor)
    list(OutputMixin.format_sqlresult(streaming_output_cli, first))

    cursor.rownumber = 0
    rows = iter([(2,), (3,)])
    monkeypatch.setattr(cursor, 'read_next', lambda: next(rows, None))
    second = executor.get_result(cursor)
    list(OutputMixin.format_sqlresult(streaming_output_cli, second))

    assert first.status_plain == '1 row in set'
    assert second.status_plain == '2 rows in set'


def test_output_displays_final_streaming_count(streaming_output_cli: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    cli = streaming_output_cli
    cli.get_output_margin = lambda status=None: 0
    monkeypatch.setattr(output_module.special_commands, 'is_redirected', lambda: False)
    printed: list[str] = []
    monkeypatch.setattr(prompt_toolkit, 'print_formatted_text', lambda text, **kwargs: printed.append(to_plain_text(text)))
    result = SQLExecute.__new__(SQLExecute).get_result(make_streaming_cursor([(1,), (2,)]))

    OutputMixin.output(cli, OutputMixin.format_sqlresult(cli, result), result)

    assert printed == ['2 rows in set']


@pytest.mark.parametrize('format_name', ['jsonl', 'jsonl_escaped'])
@pytest.mark.parametrize('redirected', [False, True])
@pytest.mark.parametrize(('binary_display', 'expected'), [(None, '0x616263'), ('hex', '0x616263'), ('utf8', 'abc')])
def test_format_sqlresult_jsonl_respects_binary_display(
    format_name: str, redirected: bool, binary_display: str | None, expected: str
) -> None:
    cli = make_bare_mycli()
    formatter = TabularOutputFormatter(format_name=format_name)
    if redirected:
        cli.redirect_formatter = formatter
    else:
        cli.main_formatter = formatter
    result = SQLResult(header=['binary'], rows=iter([(b'abc',), (b'\xff\x00',)]))

    output = list(OutputMixin.format_sqlresult(cli, result, is_redirected=redirected, binary_display=binary_display))

    assert [json.loads(line) for line in output] == [{'binary': expected}, {'binary': '0xff00'}]


@pytest.mark.parametrize('format_name', ['jsonl', 'jsonl_escaped'])
def test_format_sqlresult_jsonl_hex_preserves_nonbinary_types(format_name: str) -> None:
    cli = make_bare_mycli()
    cli.main_formatter = TabularOutputFormatter(format_name=format_name)
    result = SQLResult(header=['integer', 'float', 'boolean', 'null', 'text'], rows=[(42, 1.25, True, None, 'caf\u00e9')])

    output = list(OutputMixin.format_sqlresult(cli, result, binary_display='hex'))

    assert output == [
        json.dumps(
            {'integer': 42, 'float': 1.25, 'boolean': True, 'null': None, 'text': 'caf\u00e9'},
            ensure_ascii=format_name == 'jsonl_escaped',
            separators=(',', ':'),
        )
    ]


def test_format_sqlresult_uses_redirect_formatter_and_appends_preamble_postamble() -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    cli.redirect_formatter = DummyFormatter()
    result = SQLResult(preamble='before', header=['id'], rows=[(1,)], postamble='after')

    formatted = list(OutputMixin.format_sqlresult(cli, result, is_redirected=True))

    assert formatted == ['before', 'plain output', 'after']
    assert cli.main_formatter.calls == []
    assert cli.redirect_formatter.calls


def test_format_sqlresult_uses_explorer_formatter_and_trims_footer(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    cli.explorer_formatter = DummyFormatter()
    cli.explorer_trim_footer = True
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: True)
    cli.explorer_formatter.format_output = lambda *args, **kwargs: ['header', 'row', 'footer']  # type: ignore[method-assign]
    result = SQLResult(header=['id'], rows=[(1,)])

    formatted = list(OutputMixin.format_sqlresult(cli, result))

    assert formatted == ['header', 'row']
    assert cli.main_formatter.calls == []


@pytest.mark.parametrize('rows', [[], [(1,)]])
def test_explorer_can_trim_to_empty_output(monkeypatch: pytest.MonkeyPatch, rows: list[tuple[int]]) -> None:
    cli = make_bare_mycli()
    cli.explorer_formatter = TabularOutputFormatter(format_name='jsonl')
    cli.explorer_trim_footer = True
    monkeypatch.setattr(output_module.special_commands, 'is_explorer_output', lambda: True)
    result = SQLResult(header=['id'], rows=rows, postamble='done')

    assert list(OutputMixin.format_sqlresult(cli, result, max_width=80)) == ['done']


def test_auto_vertical_with_no_formatted_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    monkeypatch.setattr(cli.main_formatter, 'format_output', lambda *args, **kwargs: iter(()))
    result = SQLResult(header=['id'], rows=[(1,)], preamble='before', postamble='after')

    assert list(OutputMixin.format_sqlresult(cli, result, max_width=80)) == ['before', 'after']


def test_format_sqlresult_uses_null_string_when_default_missing_value_is_configured() -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    result = SQLResult(header=['id'], rows=[(None,)])

    list(OutputMixin.format_sqlresult(cli, result, null_string='<null>'))

    _, kwargs = cli.main_formatter.calls[-1]
    assert kwargs['missing_value'] == '<null>'


@pytest.mark.parametrize(('format_name', 'regular'), [('csv', ['"value"', '""']), ('tsv', ['value', '']), ('jsonl', ['{"value":null}'])])
@pytest.mark.parametrize(('expanded', 'max_width'), [(True, None), (False, 4)])
def test_vertical_output_uses_null_string_for_export_formats(
    format_name: str, regular: list[str], expanded: bool, max_width: int | None
) -> None:
    cli = make_bare_mycli()
    cli.helpers_style = None
    cli.main_formatter = TabularOutputFormatter(format_name=format_name)
    result = SQLResult(header=['value'], rows=[(None,)])

    output = list(OutputMixin.format_sqlresult(cli, result, is_expanded=expanded, max_width=max_width, null_string='NULL'))

    assert output[0].endswith('value | NULL')
    assert list(OutputMixin.format_sqlresult(cli, result, null_string='NULL')) == regular


def test_format_sqlresult_for_cursor_sets_column_types_and_alignment(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    monkeypatch.setattr(output_module, 'Cursor', FakeCursorBase)
    rows = FakeCursorBase(rows=[(1, 'name')], rowcount=1, description=[('id', 3), ('name', 253)])
    result = SQLResult(header=['id', 'name'], rows=cast(Any, rows))

    assert list(OutputMixin.format_sqlresult(cli, result, numeric_alignment='left')) == ['plain output']

    _, kwargs = cli.main_formatter.calls[-1]
    assert kwargs['column_types'] == [int, str]
    assert kwargs['colalign'] == ['left', 'left']


def test_format_sqlresult_for_empty_cursor_uses_empty_column_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    monkeypatch.setattr(output_module, 'Cursor', FakeCursorBase)
    rows = FakeCursorBase(rowcount=0, description=[('id', 3)])
    result = SQLResult(header=['id'], rows=cast(Any, rows))

    list(OutputMixin.format_sqlresult(cli, result))

    _, kwargs = cli.main_formatter.calls[-1]
    assert kwargs['column_types'] == []
    assert kwargs['colalign'] == []


def test_format_sqlresult_materializes_cursor_rows_when_width_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    monkeypatch.setattr(output_module, 'Cursor', FakeCursorBase)
    rows = FakeCursorBase(rows=[(1,)], rowcount=1, description=[('id', 3)])
    result = SQLResult(header=['id'], rows=cast(Any, rows))

    list(OutputMixin.format_sqlresult(cli, result, max_width=100))

    formatted_rows = cli.main_formatter.calls[-1][0][0]
    assert formatted_rows == [(1,)]


def test_format_sqlresult_splits_string_formatter_output() -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    cli.main_formatter.format_output = lambda *args, **kwargs: 'one\ntwo'  # type: ignore[method-assign]
    result = SQLResult(header=['id'], rows=[(1,)])

    assert list(OutputMixin.format_sqlresult(cli, result)) == ['one', 'two']


def test_format_sqlresult_switches_to_vertical_when_first_line_is_too_wide() -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    result = SQLResult(header=['id'], rows=[(1,)])

    assert list(OutputMixin.format_sqlresult(cli, result, max_width=2)) == ['vertical output']


@pytest.mark.parametrize(
    ('header', 'max_width', 'expanded'),
    [('名前', 3, True), ('名前', 4, False), ('cafe\u0301', 4, False)],
)
def test_auto_vertical_uses_terminal_columns(header: str, max_width: int, expanded: bool) -> None:
    cli = make_bare_mycli()
    cli.helpers_style = 'native'
    cli.main_formatter = TabularOutputFormatter(format_name='plain')
    result = SQLResult(header=[header], rows=[('A',)])

    output = list(OutputMixin.format_sqlresult(cli, result, max_width=max_width))

    assert output == list(OutputMixin.format_sqlresult(cli, result, is_expanded=expanded))


def test_format_sqlresult_splits_string_vertical_output_when_table_is_too_wide() -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()

    def format_output(rows, header, format_name=None, **kwargs):
        if format_name == 'vertical':
            return 'vertical one\nvertical two'
        return ['too wide']

    cli.main_formatter.format_output = format_output  # type: ignore[method-assign]
    result = SQLResult(header=['id'], rows=[(1,)])

    assert list(OutputMixin.format_sqlresult(cli, result, max_width=2)) == ['vertical one', 'vertical two']


def test_format_sqlresult_keeps_table_when_first_line_fits_width() -> None:
    cli = make_bare_mycli()
    cli.main_formatter = DummyFormatter()
    result = SQLResult(header=['id'], rows=[(1,)])

    assert list(OutputMixin.format_sqlresult(cli, result, max_width=100)) == ['plain output']


def test_format_sqlresult_keeps_redirect_format_when_too_wide() -> None:
    cli = make_bare_mycli()
    cli.redirect_formatter = TabularOutputFormatter(format_name='csv')
    result = SQLResult(header=['id', 'name'], rows=[(1, 'a')])

    output = list(OutputMixin.format_sqlresult(cli, result, is_redirected=True, max_width=2))

    assert output == ['"id","name"', '"1","a"']


def test_get_reserved_space_caps_ratio(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    monkeypatch.setattr(shutil, 'get_terminal_size', lambda *args, **kwargs: (120, 40))

    assert OutputMixin.get_reserved_space(cli) == 8


def test_format_sqlresult_sql_insert_names_the_table_of_each_result(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = make_bare_mycli()
    formatters = [TabularOutputFormatter() for _ in range(3)]
    cli.main_formatter, cli.redirect_formatter, cli.explorer_formatter = formatters
    monkeypatch.setattr(sql_format, 'formatter', None, raising=False)
    for formatter in formatters:
        sql_format.register_new_formatter(formatter)
        formatter.format_name = 'sql-insert'
        formatter.mycli = cli
    cli.sql_execute = SimpleNamespace(conn=SimpleNamespace(escape=repr))
    results = [SQLResult(header=['id'], rows=[(1,)], query=f'select * from {table}') for table in ('a', 'b')]

    lines = [line for result in results for line in OutputMixin.format_sqlresult(cli, result)]

    assert [line for line in lines if line.startswith('INSERT')] == [
        'INSERT INTO `a` (`id`) VALUES',
        'INSERT INTO `b` (`id`) VALUES',
    ]
    assert [formatter.query for formatter in formatters] == ['select * from b'] * 3
