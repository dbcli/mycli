from types import SimpleNamespace
from typing import Any, cast

import pytest

from mycli import client_query
import mycli.client as mycli_client
from mycli.packages.special_commands import llm as llm_module
from mycli.packages.sql_result.sql_result import SQLResult
from mycli.types import Query
from mycli_test.utils import (  # type: ignore[attr-defined]
    FakeCursorBase,
    ReusableLock,
    make_bare_mycli,
)


def make_refresh_cli() -> tuple[Any, dict[str, Any]]:
    cli = make_bare_mycli()
    state: dict[str, Any] = {
        'stopped': [],
        'completion_stopped': [],
        'refresh_calls': [],
        'set_dbname_calls': [],
    }
    callback = object()
    cli.schema_prefetcher = SimpleNamespace(stop=lambda: state['stopped'].append(True))
    cli.sql_execute = SimpleNamespace(dbname='current')
    cli._on_completions_refreshed = callback
    cli.completer = SimpleNamespace(
        config_property_names=('main.show_warnings',),
        frecency_provider=lambda: {'select': 1.0},
        completion_match_order=('under_words', 'regex'),
        completion_tiebreaker='length',
        rapidfuzz_min_length=2,
        rapidfuzz_length_coverage=0.5,
        rapidfuzz_score_cutoff=82.5,
        regex_match_distance=5,
        keyword_casing='upper',
        indexed_column_suffix=' [indexed]',
        set_dbname=lambda dbname: state['set_dbname_calls'].append(dbname),
    )
    cli.main_formatter = SimpleNamespace(supported_formats=['ascii', 'csv'])
    cli.completion_refresher = SimpleNamespace(
        stop=lambda: state['completion_stopped'].append(True),
        refresh=lambda executor, callbacks, options: state['refresh_calls'].append((executor, callbacks, options)),
    )
    cli.smart_completion = True
    state['callback'] = callback
    return cli, state


def test_refresh_completions_stops_prefetch() -> None:
    cli, state = make_refresh_cli()

    mycli_client.MyCli.refresh_completions(cli)

    assert state['stopped'] == [True]


def test_refresh_completions_clears_llm_cache() -> None:
    cli, _state = make_refresh_cli()
    llm_module.SCHEMA_DATA_CACHE['current'] = 'cached schema'
    llm_module.SAMPLE_DATA_CACHE['current'] = {'cached': 'sample'}

    mycli_client.MyCli.refresh_completions(cli)

    assert llm_module.SCHEMA_DATA_CACHE == {}
    assert llm_module.SAMPLE_DATA_CACHE == {}


def test_refresh_completions_returns_started_status() -> None:
    cli, _state = make_refresh_cli()

    result: list[SQLResult] = mycli_client.MyCli.refresh_completions(cli)

    assert result == [SQLResult(status='Auto-completion refresh started in the background.')]


def test_refresh_completions_passes_options_to_refresher() -> None:
    cli, state = make_refresh_cli()

    mycli_client.MyCli.refresh_completions(cli)

    assert state['refresh_calls'] == [
        (
            cli.sql_execute,
            state['callback'],
            {
                'smart_completion': True,
                'supported_formats': ['ascii', 'csv'],
                'keyword_casing': 'upper',
                'indexed_column_suffix': ' [indexed]',
                'config_property_names': ('main.show_warnings',),
                'frecency_provider': cli.completer.frecency_provider,
                'completion_match_order': ('under_words', 'regex'),
                'completion_tiebreaker': 'length',
                'rapidfuzz_min_length': 2,
                'rapidfuzz_length_coverage': 0.5,
                'rapidfuzz_score_cutoff': 82.5,
                'regex_match_distance': 5,
            },
        )
    ]


def test_refresh_completions_does_not_update_dbname_without_reset() -> None:
    cli, state = make_refresh_cli()

    mycli_client.MyCli.refresh_completions(cli)

    assert state['set_dbname_calls'] == []
    assert state['completion_stopped'] == []


def test_refresh_completions_stops_completion_worker_when_reset() -> None:
    cli, state = make_refresh_cli()

    mycli_client.MyCli.refresh_completions(cli, reset=True)

    assert state['completion_stopped'] == [True]


def test_refresh_completions_updates_dbname_when_reset() -> None:
    cli = make_bare_mycli()
    set_dbname_calls: list[str] = []
    cli.schema_prefetcher = SimpleNamespace(stop=lambda: None)
    cli.sql_execute = SimpleNamespace(dbname='next_db')
    cli.completer = SimpleNamespace(
        config_property_names=(),
        frecency_provider=None,
        completion_match_order=(),
        completion_tiebreaker='frecency',
        rapidfuzz_min_length=4,
        rapidfuzz_length_coverage=0.67,
        rapidfuzz_score_cutoff=75.0,
        regex_match_distance=3,
        keyword_casing='lower',
        indexed_column_suffix='*',
        set_dbname=lambda dbname: set_dbname_calls.append(dbname),
    )
    cli.main_formatter = SimpleNamespace(supported_formats=['table'])
    cli.completion_refresher = SimpleNamespace(stop=lambda: None, refresh=lambda executor, callbacks, options: None)

    mycli_client.MyCli.refresh_completions(cli, reset=True)

    assert set_dbname_calls == ['next_db']


def test_refresh_completions_uses_lock_when_reset() -> None:
    cli = make_bare_mycli()
    entered_lock = {'count': 0}
    cli.schema_prefetcher = SimpleNamespace(stop=lambda: None)
    cli.sql_execute = SimpleNamespace(dbname='next_db')
    cli._completer_lock = cast(Any, ReusableLock(lambda: entered_lock.__setitem__('count', entered_lock['count'] + 1)))
    cli.completer = SimpleNamespace(
        config_property_names=(),
        frecency_provider=None,
        completion_match_order=(),
        completion_tiebreaker='frecency',
        rapidfuzz_min_length=4,
        rapidfuzz_length_coverage=0.67,
        rapidfuzz_score_cutoff=75.0,
        regex_match_distance=3,
        keyword_casing='lower',
        indexed_column_suffix='*',
        set_dbname=lambda dbname: None,
    )
    cli.main_formatter = SimpleNamespace(supported_formats=['table'])
    cli.completion_refresher = SimpleNamespace(stop=lambda: None, refresh=lambda executor, callbacks, options: None)

    mycli_client.MyCli.refresh_completions(cli, reset=True)

    assert entered_lock == {'count': 1}


def make_refreshed_cli() -> tuple[Any, Any, Any, dict[str, Any]]:
    cli = make_bare_mycli()
    state: dict[str, Any] = {
        'entered_lock': {'count': 0},
        'invalidated': [],
        'prefetch_started': [],
        'copy_calls': [],
    }
    old_completer = SimpleNamespace(dbmetadata={'old': object()}, smart_completion=True)
    new_completer = SimpleNamespace(
        dbname='current',
        copy_other_schemas_from=lambda source, exclude: state['copy_calls'].append((source, exclude)),
    )
    cli._completer_lock = cast(
        Any,
        ReusableLock(lambda: state['entered_lock'].__setitem__('count', state['entered_lock']['count'] + 1)),
    )
    cli.completer = old_completer
    cli.prompt_session = SimpleNamespace(app=SimpleNamespace(invalidate=lambda: state['invalidated'].append(True)))
    cli.schema_prefetcher = SimpleNamespace(start_configured=lambda: state['prefetch_started'].append(True))
    return cli, old_completer, new_completer, state


def test_on_completions_refreshed_swaps_completer() -> None:
    cli, _old_completer, new_completer, _state = make_refreshed_cli()

    mycli_client.MyCli._on_completions_refreshed(cli, new_completer)

    assert cli.completer is new_completer


def test_on_completions_refreshed_copies_other_schemas() -> None:
    cli, old_completer, new_completer, state = make_refreshed_cli()

    mycli_client.MyCli._on_completions_refreshed(cli, new_completer)

    assert state['copy_calls'] == [(old_completer, 'current')]


@pytest.mark.parametrize('toggled', [True, False])
def test_on_completions_refreshed_keeps_smart_completion_toggle(toggled: bool) -> None:
    cli, old_completer, new_completer, _state = make_refreshed_cli()
    old_completer.smart_completion = toggled
    new_completer.smart_completion = not toggled

    mycli_client.MyCli._on_completions_refreshed(cli, new_completer)

    assert cli.completer.smart_completion is toggled


def test_on_completions_refreshed_uses_lock() -> None:
    cli, _old_completer, new_completer, state = make_refreshed_cli()

    mycli_client.MyCli._on_completions_refreshed(cli, new_completer)

    assert state['entered_lock'] == {'count': 1}


def test_on_completions_refreshed_invalidates_prompt() -> None:
    cli, _old_completer, new_completer, state = make_refreshed_cli()

    mycli_client.MyCli._on_completions_refreshed(cli, new_completer)

    assert state['invalidated'] == [True]


def test_on_completions_refreshed_starts_schema_prefetch() -> None:
    cli, _old_completer, new_completer, state = make_refreshed_cli()

    mycli_client.MyCli._on_completions_refreshed(cli, new_completer)

    assert state['prefetch_started'] == [True]


def run_query_with_state(
    monkeypatch, tmp_path, *, warnings_enabled: bool = True, query: str = 'select 1;\n', header: list[str] | None = None
) -> dict[str, Any]:
    cli = make_bare_mycli()
    normal_rows = FakeCursorBase(rows=[('one',)], warning_count=1)
    warning_rows = FakeCursorBase(rows=[('warning',)], warning_count=0)
    state: dict[str, Any] = {
        'run_calls': [],
        'logged_queries': [],
        'logged_output': [],
        'formatted': [],
        'echoed': [],
        'checkpoint_path': tmp_path / 'checkpoint.sql',
    }

    def run(sql: str) -> list[SQLResult]:
        state['run_calls'].append(sql)
        if sql == 'SHOW WARNINGS':
            return [SQLResult(rows=warning_rows, status='warnings')]
        return [SQLResult(header=header, rows=normal_rows, status='ok')]

    def format_sqlresult(result: SQLResult, **kwargs: Any) -> list[str]:
        state['formatted'].append((result, kwargs))
        return [str(result.status)]

    monkeypatch.setattr(client_query, 'Cursor', FakeCursorBase)
    monkeypatch.setattr(client_query.special_commands, 'is_expanded_output', lambda: True)
    monkeypatch.setattr(client_query.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(client_query.special_commands, 'is_show_warnings_enabled', lambda: warnings_enabled)
    monkeypatch.setattr(client_query.click, 'echo', lambda line, nl=True: state['echoed'].append((line, nl)))

    cli.sql_execute = SimpleNamespace(run=run)
    cli.log_query = lambda query: state['logged_queries'].append(query)
    cli.log_output = lambda line: state['logged_output'].append(line)
    cli.format_sqlresult = format_sqlresult
    state['wrote_header'] = mycli_client.MyCli.run_query(cli, query, checkpoint=str(state['checkpoint_path']), new_line=False)
    state['cli'] = cli
    return state


def test_run_query_executes_query(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['run_calls'] == ['select 1;\n']


@pytest.mark.parametrize(('header', 'expected'), ((['a'], True), (None, False)))
def test_run_query_reports_whether_it_wrote_a_header(monkeypatch, tmp_path, header: list[str] | None, expected: bool) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False, header=header)

    assert state['wrote_header'] is expected


def test_run_query_logs_query(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['logged_queries'] == ['select 1;\n']


def test_run_query_logs_output(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['logged_output'] == ['ok']


def test_run_query_echoes_output(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['echoed'] == [('ok', False)]


def test_run_query_sets_formatter_query(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)
    cli = state['cli']

    assert (cli.main_formatter.query, cli.redirect_formatter.query) == ('select 1;\n', 'select 1;\n')


def test_run_query_passes_display_flags_to_formatter(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['formatted'][0][1]['is_expanded'] is True


def test_run_query_uses_redirect_state_for_formatter(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['formatted'][0][1]['is_redirected'] is False


def test_run_query_does_not_style_regular_output_as_warnings(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['formatted'][0][1].get('is_warnings_style') is not True


def test_run_query_fetches_warnings_when_enabled(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path)

    assert state['run_calls'] == ['select 1;\n', 'SHOW WARNINGS']


def test_run_query_styles_warning_output(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path)

    assert state['formatted'][1][1]['is_warnings_style'] is True


def test_run_query_echoes_warning_output(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path)

    assert state['echoed'][-1] == ('warnings', False)


def test_run_query_writes_checkpoint(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False)

    assert state['checkpoint_path'].read_text(encoding='utf-8') == 'select 1;\n'


def test_run_query_writes_checkpoint_as_utf8(monkeypatch, tmp_path) -> None:
    state = run_query_with_state(monkeypatch, tmp_path, warnings_enabled=False, query="select 'Łukasz ✨';\n")

    assert state['checkpoint_path'].read_text(encoding='utf-8') == "select 'Łukasz ✨';\n"


def test_run_query_raises_for_error_result_when_requested(tmp_path) -> None:
    cli = make_bare_mycli()
    logged_output: list[str] = []
    checkpoint_path = tmp_path / 'checkpoint.sql'
    cli.sql_execute = SimpleNamespace(run=lambda query: [SQLResult(status='source failed', is_error=True)])
    cli.log_query = lambda query: None
    cli.log_output = logged_output.append

    with pytest.raises(client_query.QueryError, match='source failed'):
        mycli_client.MyCli.run_query(
            cli,
            '/source test.sql',
            checkpoint=str(checkpoint_path),
            raise_on_error=True,
        )

    assert logged_output == ['source failed']
    assert checkpoint_path.read_text(encoding='utf-8') == ''
    cli.checkpoint.close()


def test_run_query_displays_error_result_by_default(monkeypatch) -> None:
    cli = make_bare_mycli()
    result = SQLResult(status='source failed', is_error=True)
    echoed: list[str] = []
    cli.sql_execute = SimpleNamespace(run=lambda query: [result])
    cli.log_query = lambda query: None
    cli.log_output = lambda line: None
    cli.format_sqlresult = lambda result, **kwargs: [result.status_plain]
    monkeypatch.setattr(client_query.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(client_query.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(client_query.special_commands, 'is_show_warnings_enabled', lambda: False)
    monkeypatch.setattr(client_query.click, 'echo', lambda line, nl=True: echoed.append(line))

    mycli_client.MyCli.run_query(cli, '/source test.sql')

    assert echoed == ['source failed']


def test_run_query_displays_set_buffer_fallback_outside_repl(monkeypatch) -> None:
    cli = make_bare_mycli()
    status = 'Error: /favorite eval is only available in the interactive REPL.'
    result = SQLResult(status=status, command={'name': 'set_buffer', 'text': 'select 1'})
    echoed: list[str] = []
    cli.sql_execute = SimpleNamespace(run=lambda query: [result])
    cli.log_query = lambda query: None
    cli.log_output = lambda line: None
    cli.format_sqlresult = lambda result, **kwargs: [result.status_plain]
    monkeypatch.setattr(client_query.special_commands, 'is_expanded_output', lambda: False)
    monkeypatch.setattr(client_query.special_commands, 'is_redirected', lambda: False)
    monkeypatch.setattr(client_query.special_commands, 'is_show_warnings_enabled', lambda: False)
    monkeypatch.setattr(client_query.click, 'echo', lambda line, nl=True: echoed.append(line))

    mycli_client.MyCli.run_query(cli, '/favorite eval report')

    assert echoed == [status]


def test_get_last_query_returns_none() -> None:
    cli = make_bare_mycli()

    assert mycli_client.MyCli.get_last_query(cli) is None


def test_get_last_query_returns_latest_query() -> None:
    cli = make_bare_mycli()
    cli.query_history = [Query('select 1', True, False), Query('select 2', True, False)]

    assert mycli_client.MyCli.get_last_query(cli) == 'select 2'
