from __future__ import annotations

from io import TextIOWrapper
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from cli_helpers.tabular_output import TabularOutputFormatter
import pytest

import mycli.client as client_module
from mycli.client import MyCli
from mycli.packages.special_commands.dsn_aliases import DsnAliases
from mycli.packages.special_commands.favorite_queries import FavoriteQueries
from mycli.packages.tabular_output import sql_format
from mycli.packages.utils import batch_utils


def write_myclirc(tmp_path: Path, content: str) -> str:
    myclirc = tmp_path / 'myclirc'
    myclirc.write_text(content, encoding='utf-8')
    return str(myclirc)


def patch_constructor_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MyCli, 'system_config_files', [])
    monkeypatch.setattr(MyCli, 'initialize_logging', lambda self: None)
    monkeypatch.setattr(MyCli, 'register_special_commands', lambda self: None)
    monkeypatch.setattr(client_module, 'get_mylogin_cnf_path', lambda: None)


def test_init_configures_completion_ranking(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(tmp_path, '[main]\ncompletion_match_order = CAMEL_CASE, under_words\n')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.completion_match_order == ('camel_case', 'under_words')


@pytest.mark.parametrize(
    ('section', 'setting', 'attribute'),
    [
        ('main', 'table_format', 'main_formatter'),
        ('main', 'redirect_format', 'redirect_formatter'),
        ('explorer', 'format', 'explorer_formatter'),
    ],
)
@pytest.mark.parametrize('format_name', sql_format.supported_formats)
def test_init_accepts_sql_formats_from_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, section: str, setting: str, attribute: str, format_name: str
) -> None:
    patch_constructor_side_effects(monkeypatch)
    # Start from a fresh process state, where the sql-* formats are not registered yet.
    output_formats = {
        name: handler for name, handler in TabularOutputFormatter._output_formats.items() if name not in sql_format.supported_formats
    }
    monkeypatch.setattr(TabularOutputFormatter, '_output_formats', output_formats)
    myclirc = write_myclirc(tmp_path, f'[{section}]\n{setting} = {format_name}\n')

    cli = MyCli(myclirc=myclirc)

    assert getattr(cli, attribute).format_name == format_name


@pytest.mark.parametrize(
    ('section', 'setting', 'attribute'),
    [
        ('main', 'table_format', 'main_formatter'),
        ('main', 'redirect_format', 'redirect_formatter'),
        ('explorer', 'format', 'explorer_formatter'),
    ],
)
def test_init_leaves_empty_format_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, section: str, setting: str, attribute: str
) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(tmp_path, f'[{section}]\n{setting} =\n')

    cli = MyCli(myclirc=myclirc)

    assert getattr(cli, attribute).format_name is None


@pytest.mark.parametrize(
    ('value', 'expected'),
    [(None, 'frecency'), ('', 'frecency'), ('length', 'length'), ('LEXICOGRAPHIC', 'lexicographic'), ('invalid', 'frecency')],
)
def test_init_configures_completion_tiebreaker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None, expected: str) -> None:
    patch_constructor_side_effects(monkeypatch)
    messages: list[str] = []
    monkeypatch.setattr(MyCli, 'echo', lambda self, message, **kwargs: messages.append(message))
    setting = f'completion_tiebreaker = {value}\n' if value is not None else ''
    cli = MyCli(myclirc=write_myclirc(tmp_path, f'[main]\n{setting}'))

    assert cli.completer.completion_tiebreaker == expected
    assert messages == (['Invalid completion_tiebreaker; using frecency.'] if value == 'invalid' else [])


@pytest.mark.parametrize(('value', 'expected'), [(None, 100_000), ('', 0), ('0', 0), ('7', 7)])
def test_init_configures_batch_max_statement_lines(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None, expected: int
) -> None:
    patch_constructor_side_effects(monkeypatch)
    monkeypatch.setattr(batch_utils, 'MAX_MULTILINE_BATCH_STATEMENT', 1)
    setting = f'max_statement_lines = {value}\n' if value is not None else ''

    MyCli(myclirc=write_myclirc(tmp_path, f'[batch]\n{setting}'))

    assert batch_utils.MAX_MULTILINE_BATCH_STATEMENT == expected


@pytest.mark.parametrize(('value', 'expected'), [(None, 3), ('', 3), ('5', 5), ('0', 0), ('-1', 0)])
def test_init_configures_regex_match_distance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None, expected: int) -> None:
    patch_constructor_side_effects(monkeypatch)
    setting = f'regex_match_distance = {value}\n' if value is not None else ''
    myclirc = write_myclirc(tmp_path, f'[main]\n{setting}')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.regex_match_distance == expected


@pytest.mark.parametrize(('value', 'expected'), [(None, 4), ('', 4), ('2', 2), ('0', 0), ('-1', 0)])
def test_init_configures_rapidfuzz_min_length(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None, expected: int) -> None:
    patch_constructor_side_effects(monkeypatch)
    setting = f'rapidfuzz_min_length = {value}\n' if value is not None else ''
    myclirc = write_myclirc(tmp_path, f'[main]\n{setting}')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.rapidfuzz_min_length == expected


@pytest.mark.parametrize(('value', 'expected'), [(None, 0.67), ('', 0.67), ('0.5', 0.5), ('0', 0.0), ('-1', 0.0)])
def test_init_configures_rapidfuzz_length_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None, expected: float
) -> None:
    patch_constructor_side_effects(monkeypatch)
    setting = f'rapidfuzz_length_coverage = {value}\n' if value is not None else ''
    myclirc = write_myclirc(tmp_path, f'[main]\n{setting}')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.rapidfuzz_length_coverage == expected


@pytest.mark.parametrize(('value', 'expected'), [(None, 75.0), ('', 75.0), ('82.5', 82.5), ('0', 0.0), ('-1', 0.0), ('101', 100.0)])
def test_init_configures_rapidfuzz_score_cutoff(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None, expected: float
) -> None:
    patch_constructor_side_effects(monkeypatch)
    setting = f'rapidfuzz_score_cutoff = {value}\n' if value is not None else ''
    myclirc = write_myclirc(tmp_path, f'[main]\n{setting}')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.rapidfuzz_score_cutoff == expected


@pytest.mark.parametrize('value', ['', 'rapidfuzz'])
def test_init_reads_empty_or_single_match_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(tmp_path, f'[main]\ncompletion_match_order = {value}\n')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.completion_match_order[0] == (value or 'perfect')


def test_init_reports_invalid_completion_match_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    messages: list[str] = []
    monkeypatch.setattr(MyCli, 'echo', lambda self, message, **kwargs: messages.append(message))
    myclirc = write_myclirc(tmp_path, '[main]\ncompletion_match_order = invalid\n')

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.completion_match_order == ('perfect', 'regex', 'under_words', 'slash_words', 'camel_case', 'rapidfuzz')
    assert messages == ['Invalid completion_match_order; using the default order.']


def test_init_reports_invalid_ssl_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    echo_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(MyCli, 'echo', lambda self, message, **kwargs: echo_calls.append((message, kwargs)))
    myclirc = write_myclirc(
        tmp_path,
        """
        [connection]
        default_ssl_mode = invalid
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.default_ssl_mode == 'auto'
    assert echo_calls == [('Invalid config option provided for ssl_mode (invalid); using auto.', {'err': True, 'fg': 'red'})]


def test_init_configures_image_protocol(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(
        tmp_path,
        """
        [dataframe]
        image_protocol = iterm2
        plot_scale_factor = 1.5
        plot_ppi = 144
        plot_theme = dark
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.image_protocol == 'iterm2'
    assert cli.plot_scale_factor == 1.5
    assert cli.plot_ppi == 144
    assert isinstance(cli.plot_ppi, int)
    assert cli.plot_theme == 'dark'


def test_init_uses_default_plot_theme_for_empty_value(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(
        tmp_path,
        """
        [dataframe]
        plot_theme =
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.plot_theme == 'carbong90'


def test_init_configures_indexed_column_suffix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(
        tmp_path,
        """
        [main]
        indexed_column_suffix = " [indexed]"
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.indexed_column_suffix == ' [indexed]'


def test_init_allows_empty_indexed_column_suffix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(
        tmp_path,
        """
        [main]
        indexed_column_suffix =
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.completer.indexed_column_suffix == ''


def test_init_configures_visible_config_property_names(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(
        tmp_path,
        """
        [custom]
        setting = value
        [alias_dsn]
        prod = mysql://user:password@host/database
        [favorite_queries]
        report = select secret from reports
        [alias_dsn.init-commands]
        prod = set visible=1
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert 'custom.setting' in cli.completer.config_property_names
    assert 'alias_dsn.init-commands.prod' in cli.completer.config_property_names
    assert 'alias_dsn.prod' not in cli.completer.config_property_names
    assert 'favorite_queries.report' not in cli.completer.config_property_names


def test_init_configures_kitty_image_protocol(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(
        tmp_path,
        """
        [dataframe]
        image_protocol = kitty
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.image_protocol == 'kitty'


def test_init_reports_invalid_image_protocol(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    echo_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(MyCli, 'echo', lambda self, message, **kwargs: echo_calls.append((message, kwargs)))
    myclirc = write_myclirc(
        tmp_path,
        """
        [dataframe]
        image_protocol = sixel
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.image_protocol == 'none'
    assert echo_calls == [('Invalid config option provided for image_protocol (sixel); disabling.', {'err': True, 'fg': 'red'})]


def test_init_honors_explicit_show_warnings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    show_warnings_calls: list[bool] = []
    monkeypatch.setattr(client_module.special_commands, 'set_show_warnings_enabled', lambda value: show_warnings_calls.append(value))
    myclirc = write_myclirc(tmp_path, '')

    MyCli(myclirc=myclirc, show_warnings=True)

    assert show_warnings_calls == [True]


def test_init_uses_cli_verbosity_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(tmp_path, '')

    cli = MyCli(myclirc=myclirc, cli_verbosity=2)

    assert cli.verbosity == 2


def test_init_uses_existing_xdg_config_when_myclirc_is_not_given(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    xdg_config = tmp_path / 'xdg' / 'mycli' / 'myclirc'
    xdg_config.parent.mkdir(parents=True)
    xdg_config.write_text('', encoding='utf-8')
    monkeypatch.setattr(MyCli, 'xdg_config_file', str(xdg_config))

    cli = MyCli(myclirc=None)

    assert cli.config.filename == str(xdg_config)
    assert cli.myclirc_path == str(xdg_config.resolve())


def test_init_configures_favorite_queries_with_user_config_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(tmp_path, '')

    cli = MyCli(myclirc=myclirc)

    assert FavoriteQueries.instance.config is cli.config
    assert FavoriteQueries.instance.config_file == myclirc
    assert cli.myclirc_path == str(Path(myclirc).resolve())


def test_init_loads_shared_favorite_queries(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    shared_file = tmp_path / 'shared-myclirc'
    shared_file.write_text(
        """[favorite_queries]
shared = select 1
overridden = select 'shared'
""",
        encoding='utf-8',
    )
    myclirc = write_myclirc(
        tmp_path,
        f"""[main]
shared_favorites_file = {shared_file}

[favorite_queries]
local = select 2
overridden = select 'local'
""",
    )

    cli = MyCli(myclirc=myclirc)

    assert FavoriteQueries.instance.config is cli.config
    assert FavoriteQueries.instance.get('shared') == 'select 1'
    assert FavoriteQueries.instance.get('local') == 'select 2'
    assert FavoriteQueries.instance.get('overridden') == "select 'local'"


def test_init_configures_dsn_aliases_with_user_config_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    myclirc = write_myclirc(tmp_path, '')

    cli = MyCli(myclirc=myclirc)

    assert DsnAliases.instance.config is cli.config
    assert DsnAliases.instance.mycli is cli
    assert DsnAliases.instance.config_file == myclirc


def test_init_loads_shared_dsn_aliases(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    shared_file = tmp_path / 'shared-myclirc'
    shared_file.write_text(
        """[alias_dsn]
shared = mysql://shared/db
overridden = mysql://shared/override
""",
        encoding='utf-8',
    )
    myclirc = write_myclirc(
        tmp_path,
        f"""[main]
shared_dsns_file = {shared_file}

[alias_dsn]
local = mysql://local/db
overridden = mysql://local/override
""",
    )

    cli = MyCli(myclirc=myclirc)

    assert DsnAliases.instance.config is cli.config
    assert DsnAliases.instance.get('shared') == 'mysql://shared/db'
    assert DsnAliases.instance.get('local') == 'mysql://local/db'
    assert DsnAliases.instance.get('overridden') == 'mysql://local/override'


def test_init_uses_default_myclirc_when_xdg_config_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_constructor_side_effects(monkeypatch)
    config_file_args: list[list[str | Any]] = []
    monkeypatch.setattr(MyCli, 'xdg_config_file', '/missing/xdg/myclirc')
    monkeypatch.setattr(client_module.os.path, 'exists', lambda path: False)
    monkeypatch.setattr(client_module, 'write_default_config', lambda destination: None)

    original_read_config_files = client_module.read_config_files

    def read_config_files(files: list[str | Any], *args: Any, **kwargs: Any) -> Any:
        config_file_args.append(files)
        return original_read_config_files(files, *args, **kwargs)

    monkeypatch.setattr(client_module, 'read_config_files', read_config_files)

    cli = MyCli(myclirc=None)

    assert config_file_args[0] == ['~/.myclirc']
    assert cli.myclirc_path == os.path.abspath(os.path.expanduser('~/.myclirc'))


def test_init_writes_default_config_when_user_config_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    write_calls: list[str] = []
    myclirc = tmp_path / 'missing-myclirc'
    monkeypatch.setattr(client_module, 'write_default_config', lambda destination: write_calls.append(destination))

    MyCli(myclirc=str(myclirc))

    assert write_calls == [str(myclirc)]


def test_init_opens_audit_log_from_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    audit_log = tmp_path / 'audit.log'
    myclirc = write_myclirc(
        tmp_path,
        f"""
        [main]
        audit_log = {audit_log}
        """,
    )

    cli = MyCli(myclirc=myclirc)
    try:
        assert isinstance(cli.logfile, TextIOWrapper)
        assert Path(cli.logfile.name) == audit_log
        assert cli.logfile.encoding.lower().replace('_', '-') == 'utf-8'
    finally:
        if isinstance(cli.logfile, TextIOWrapper):
            cli.logfile.close()


def test_init_disables_audit_log_when_file_cannot_be_opened(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    echo_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(MyCli, 'echo', lambda self, message, **kwargs: echo_calls.append((message, kwargs)))
    myclirc = write_myclirc(
        tmp_path,
        f"""
        [main]
        audit_log = {tmp_path}
        """,
    )

    cli = MyCli(myclirc=myclirc)

    assert cli.logfile is False
    assert echo_calls == [
        (
            'Error: Unable to open the audit log file. Your queries will not be logged.',
            {'err': True, 'fg': 'red'},
        )
    ]


def test_init_reports_unreadable_mylogin_cnf(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    patch_constructor_side_effects(monkeypatch)
    mylogin_path = tmp_path / 'mylogin.cnf'
    mylogin_path.write_text('bad', encoding='utf-8')
    monkeypatch.setattr(client_module, 'get_mylogin_cnf_path', lambda: str(mylogin_path))
    monkeypatch.setattr(client_module, 'open_mylogin_cnf', lambda path: None)
    myclirc = write_myclirc(tmp_path, '')

    MyCli(myclirc=myclirc)

    assert 'Error: Unable to read login path file.' in capsys.readouterr().out


def test_init_reads_mylogin_cnf(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    patch_constructor_side_effects(monkeypatch)
    mylogin_handle = object()
    read_calls: list[object] = []
    monkeypatch.setattr(client_module, 'get_mylogin_cnf_path', lambda: '/tmp/mylogin.cnf')
    monkeypatch.setattr(client_module, 'open_mylogin_cnf', lambda path: mylogin_handle)

    def fake_read_config_file(handle: object, list_values: bool = True) -> dict[str, str]:
        read_calls.append(handle)
        assert list_values is False
        return {'client': 'config'}

    monkeypatch.setattr(client_module, 'read_config_file', fake_read_config_file)
    myclirc = write_myclirc(tmp_path, '')

    cli = MyCli(myclirc=myclirc)

    assert read_calls == [mylogin_handle]
    assert cli.mylogin_cnf == {'client': 'config'}


def test_close_stops_refreshers_before_closing_connection_and_tunnels() -> None:
    cli = MyCli.__new__(MyCli)
    calls: list[str] = []
    cli.completion_refresher = SimpleNamespace(stop=lambda: calls.append('completion'))
    cli.schema_prefetcher = SimpleNamespace(stop=lambda: calls.append('prefetch'))
    cli.sql_execute = SimpleNamespace(close=lambda: calls.append('connection'))  # type: ignore[assignment]
    cast(Any, cli).ssh_tunnel = SimpleNamespace(close=lambda: calls.append('ssh'))
    cast(Any, cli).kubectl_tunnel = SimpleNamespace(close=lambda: calls.append('kubectl'))

    def close_boundary() -> None:
        calls.append('boundary')

    cli.boundary_tunnel = SimpleNamespace(close=close_boundary)  # type: ignore[assignment]

    MyCli.close(cli)

    assert calls == ['completion', 'prefetch', 'connection', 'ssh', 'kubectl', 'boundary']


def test_close_swallows_cleanup_errors() -> None:
    cli = MyCli.__new__(MyCli)

    def fail() -> None:
        raise RuntimeError('cleanup failed')

    cli.completion_refresher = SimpleNamespace(stop=fail)
    cli.schema_prefetcher = SimpleNamespace(stop=fail)
    cli.sql_execute = SimpleNamespace(close=fail)  # type: ignore[assignment]
    cast(Any, cli).ssh_tunnel = SimpleNamespace(close=fail)
    cast(Any, cli).kubectl_tunnel = SimpleNamespace(close=fail)
    cli.boundary_tunnel = SimpleNamespace(close=lambda **kwargs: fail())  # type: ignore[assignment]
    MyCli.close(cli)


def test_close_swallows_boundary_tunnel_close_error() -> None:
    cli = MyCli.__new__(MyCli)
    cli.completion_refresher = SimpleNamespace(stop=lambda: None)
    cli.schema_prefetcher = SimpleNamespace(stop=lambda: None)
    cli.sql_execute = None
    tunnel_closed: list[bool] = []
    cast(Any, cli).ssh_tunnel = SimpleNamespace(close=lambda: tunnel_closed.append(True))
    cast(Any, cli).kubectl_tunnel = None
    boundary_close_calls: list[bool] = []

    def close_boundary() -> None:
        boundary_close_calls.append(True)
        raise RuntimeError('close failed')

    cli.boundary_tunnel = SimpleNamespace(close=close_boundary)  # type: ignore[assignment]
    MyCli.close(cli)

    assert boundary_close_calls == [True]


def test_invalidate_prompt_session_invalidates_prompt_app() -> None:
    cli = MyCli.__new__(MyCli)
    invalidate_calls: list[bool] = []
    cast(Any, cli).prompt_session = SimpleNamespace(app=SimpleNamespace(invalidate=lambda: invalidate_calls.append(True)))

    MyCli._invalidate_prompt_session(cli)

    assert invalidate_calls == [True]


def test_run_cli_delegates_to_main_repl(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = MyCli.__new__(MyCli)
    calls: list[MyCli] = []
    monkeypatch.setattr(client_module.repl_package, 'main_repl', lambda target: calls.append(target))

    MyCli.run_cli(cli)

    assert calls == [cli]
