from __future__ import annotations

from io import BytesIO, TextIOWrapper
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from configobj import ConfigObj
import pytest

from mycli import cli_runner, main
from mycli.main_modes import batch as batch_mode
from mycli.packages.credentials.password_sources import (
    KNOWN_PASSWORD_SOURCES,
)
from mycli.packages.special_commands.dsn_aliases import DsnAliases
from mycli.packages.special_commands.special_command_utils import format_connection_dsn


class DummyLogger:
    def __init__(self) -> None:
        self.debug_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def debug(self, *args: Any, **kwargs: Any) -> None:
        self.debug_calls.append((args, kwargs))


class DummyMyCli:
    def __init__(
        self,
        *,
        config: dict[str, Any] | None = None,
        my_cnf: dict[str, Any] | None = None,
        config_without_package_defaults: dict[str, Any] | None = None,
    ) -> None:
        self.config = config or default_config()
        self.my_cnf = my_cnf or {'client': {}, 'mysqld': {}}
        self.config_without_package_defaults = config_without_package_defaults or {}
        self.default_keepalive_ticks = 5
        self.default_ssl_mode: str | None = None
        self.requested_ssl_mode: str | None = None
        self.prompt_format = 'configured> '
        self.logger = DummyLogger()
        self.dsn_alias: str | None = None
        self.ssh_tunnel: Any = None
        self.connect_calls: list[dict[str, Any]] = []
        self.run_cli_called = False
        self.close_called = False

    def connect(self, **kwargs: Any) -> None:
        self.connect_calls.append(dict(kwargs))

    def run_cli(self) -> None:
        self.run_cli_called = True

    def close(self) -> None:
        if getattr(self, 'ssh_tunnel', None) is not None:
            self.ssh_tunnel.close()
        self.close_called = True


def default_config() -> dict[str, Any]:
    return {
        'main': {'use_keyring': 'false'},
        'connection': {'default_keepalive_ticks': 0},
        'vault': {},
        'alias_dsn': {},
        'init-commands': {},
        'alias_dsn.init-commands': {},
    }


def make_cli_args() -> main.CliArgs:
    cli_args = main.CliArgs()
    cli_args.format = None
    return cli_args


def run_with_client(
    monkeypatch: pytest.MonkeyPatch,
    cli_args: main.CliArgs,
    client: DummyMyCli,
) -> DummyMyCli:
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 4)
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli_runner.sys.stderr, 'isatty', lambda: False)
    cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)
    return client


def resolve_connect_password(connect_call: dict[str, Any]) -> tuple[str, str | int] | None:
    selected = connect_call['password_candidates'].resolve(KNOWN_PASSWORD_SOURCES)
    if selected is None:
        return None
    return selected.source, selected.value


def test_expand_dsn_alias_env_var_returns_none() -> None:
    assert cli_runner.expand_dsn_alias_env_var(None, 'prod') is None


@pytest.mark.parametrize('username', ('team/alice', 'team%2Falice', 'name@example.com', '团队/用户'))
@pytest.mark.parametrize('expand_env', (False, True))
@pytest.mark.parametrize('socket', (None, '/tmp/mysql.sock'))
def test_run_from_cli_args_preserves_saved_dsn_username(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, username: str, expand_env: bool, socket: str | None
) -> None:
    dsn = format_connection_dsn(
        user=username,
        host='db.example.com',
        port=3307,
        database='prod',
        socket=socket,
        character_set='utf8mb4',
    )
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[alias_dsn]\n', encoding='utf-8')
    aliases = DsnAliases(ConfigObj(str(config_file), encoding='utf-8', list_values=False))
    aliases.save('prod', dsn)
    saved_config = ConfigObj(str(config_file), encoding='utf-8', list_values=False)
    config = default_config()
    config['main']['expand_dsn_alias_env_vars'] = str(expand_env)
    config['alias_dsn'] = dict(saved_config['alias_dsn'])
    client = DummyMyCli(config=config)
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'

    run_with_client(monkeypatch, cli_args, client)

    connection = client.connect_calls[-1]
    assert (connection['user'], connection['host'], connection['port'], connection['database'], connection['socket']) == (
        username,
        'db.example.com',
        None if socket else 3307,
        'prod',
        socket,
    )


@pytest.mark.parametrize('expand_env', (False, True))
@pytest.mark.parametrize(
    ('path', 'expected'),
    (
        ('sales%20data', 'sales data'),
        ('caf%C3%A9', 'café'),
        ('rate%25', 'rate%'),
        ('rate%2520', 'rate%20'),
        ('sales+data', 'sales+data'),
    ),
)
def test_run_from_cli_args_decodes_dsn_database(monkeypatch: pytest.MonkeyPatch, expand_env: bool, path: str, expected: str) -> None:
    cli_args = make_cli_args()
    uri = f'mysql://user@host/{path}'
    config = default_config()
    cli_args.dsn = 'prod' if expand_env else uri
    config['main']['expand_dsn_alias_env_vars'] = str(expand_env)
    config['alias_dsn'] = {'prod': uri}
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['database'] == expected


@pytest.mark.parametrize('path', ('${MYCLI_TEST_DSN_DATABASE}', '%24%7BMYCLI_TEST_DSN_DATABASE%7D'))
def test_run_from_cli_args_preserves_literal_database_env_value(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    monkeypatch.setenv('MYCLI_TEST_DSN_DATABASE', 'sales%20data')
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    config = default_config()
    config['main']['expand_dsn_alias_env_vars'] = 'true'
    config['alias_dsn'] = {'prod': f'mysql://user@host/{path}'}
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['database'] == 'sales%20data'


def test_split_dsn_netloc_handles_user_without_password() -> None:
    assert cli_runner.split_dsn_netloc('user@host:3306') == ('user', None, 'host', '3306')


def test_split_dsn_netloc_handles_empty_host() -> None:
    assert cli_runner.split_dsn_netloc('user:pass@') == ('user', 'pass', None, None)


def test_split_dsn_netloc_handles_bracketed_ipv6_host() -> None:
    assert cli_runner.split_dsn_netloc('user:pass@[::1]:3306') == ('user', 'pass', '::1', '3306')


@pytest.mark.parametrize(
    ('netloc', 'expected'),
    (
        ('host', (None, None, 'host', None)),
        ('[::1', (None, None, '[', ':1')),
    ),
)
def test_split_dsn_netloc_handles_host_without_user_info(
    netloc: str,
    expected: tuple[str | None, str | None, str | None, str | None],
) -> None:
    assert cli_runner.split_dsn_netloc(netloc) == expected


def test_expand_dsn_alias_env_vars_rejects_non_integer_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('MYCLI_TEST_DSN_PORT', 'not-an-int')

    with pytest.raises(cli_runner.DsnAliasEnvVarError) as excinfo:
        cli_runner.expand_dsn_alias_env_vars('mysql://user:pass@host:${MYCLI_TEST_DSN_PORT}/db', 'prod')

    assert str(excinfo.value) == 'Port in DSN alias prod must be an integer.'


def test_run_from_cli_args_emits_requested_completions(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.completions = 'fish'
    completion_calls: list[str] = []
    monkeypatch.setattr(cli_runner, 'main_completions', completion_calls.append)

    cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: pytest.fail('client factory called'))

    assert completion_calls == ['fish']


def test_run_from_cli_args_checkup_exits_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.checkup = True
    client = DummyMyCli()
    checkup_calls: list[DummyMyCli] = []
    monkeypatch.setattr(cli_runner, 'main_checkup', lambda value: checkup_calls.append(value))
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert excinfo.value.code == 0
    assert checkup_calls == [client]


@pytest.mark.parametrize(
    ('csv', 'table', 'format_name', 'message'),
    (
        (True, False, 'table', 'Conflicting --csv and --format arguments.'),
        (False, True, 'csv', 'Conflicting --table and --format arguments.'),
    ),
)
def test_run_from_cli_args_rejects_conflicting_format_flags(
    monkeypatch: pytest.MonkeyPatch,
    csv: bool,
    table: bool,
    format_name: str,
    message: str,
) -> None:
    cli_args = make_cli_args()
    cli_args.csv = csv
    cli_args.table = table
    cli_args.format = format_name
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: DummyMyCli())

    assert excinfo.value.code == 1
    assert secho_calls == [(message, {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_treats_database_as_dsn_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = 'prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://u:p@h/db'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.dsn_alias == 'prod'
    connect_call = client.connect_calls[-1]
    assert connect_call['user'] == 'u'
    assert resolve_connect_password(connect_call) == ('dsn', 'p')
    assert connect_call['host'] == 'h'
    assert connect_call['database'] == 'db'


@pytest.mark.parametrize('argument', ['dsn', 'database', 'positional_database'])
def test_run_from_cli_args_rejects_dash_prefixed_dsn_alias(
    monkeypatch: pytest.MonkeyPatch,
    argument: str,
) -> None:
    cli_args = make_cli_args()
    setattr(cli_args, argument, '-prod')
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'-prod': 'mysql://u:p@h/db'},
        }
    )
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert secho_calls == [
        ('Error: DSN aliases cannot start with a dash.', {'err': True, 'fg': 'red'}),
    ]
    assert client.connect_calls == []


def test_run_from_cli_args_reports_ambiguous_database_alias_with_connection_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = 'prod'
    cli_args.user = 'alice'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://u:p@h/db'},
        }
    )
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert secho_calls == [
        (
            'Interpreting ambiguous positional database/DSN-alias argument "prod" as a database name.',
            {'err': True, 'fg': 'yellow'},
        )
    ]
    assert client.dsn_alias is None
    assert client.connect_calls[-1]['database'] == 'prod'


def test_run_from_cli_args_silently_treats_ambiguous_positional_alias_as_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = 'prod'
    cli_args.user = 'alice'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://u:p@h/db'},
        }
    )
    secho_calls: list[str] = []
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **_kwargs: secho_calls.append(text))
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: True))

    cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert secho_calls == []
    assert client.connect_calls[-1]['database'] == 'prod'


@pytest.mark.parametrize(
    ('positional_database', 'database_option', 'dsn', 'expected_database'),
    (
        ('mysql://ignored@ignored/ignored-db', None, 'mysql://user@host/dsn-db', 'dsn-db'),
        ('positional-db', 'option-db', None, 'option-db'),
        ('positional-db', None, None, 'positional-db'),
    ),
)
def test_run_from_cli_args_resolves_positional_database_variants(
    monkeypatch: pytest.MonkeyPatch,
    positional_database: str,
    database_option: str | None,
    dsn: str | None,
    expected_database: str,
) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = positional_database
    cli_args.database = database_option
    if dsn is not None:
        cli_args.dsn = dsn
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['database'] == expected_database


def test_run_from_cli_args_treats_database_option_as_dsn_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.database = 'prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://user@host/dsn-db'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.dsn_alias == 'prod'
    assert client.connect_calls[-1]['database'] == 'dsn-db'


def test_run_from_cli_args_treats_database_option_as_dsn_alias_with_positional_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = 'positional-db'
    cli_args.database = 'prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://user@host/dsn-db'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.dsn_alias == 'prod'
    connect_call = client.connect_calls[-1]
    assert connect_call['host'] == 'host'
    assert connect_call['database'] == 'dsn-db'


def test_run_from_cli_args_prefers_database_option_dsn_over_positional_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = 'prod'
    cli_args.database = 'mysql://option-user@option-host/option-db'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://alias-user@alias-host/alias-db'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.dsn_alias is None
    connect_call = client.connect_calls[-1]
    assert connect_call['user'] == 'option-user'
    assert connect_call['host'] == 'option-host'
    assert connect_call['database'] == 'option-db'


def test_run_from_cli_args_treats_ambiguous_database_option_as_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.database = 'prod'
    cli_args.user = 'alice'
    cli_args.verbose = 2
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://user@host/dsn-db'},
        }
    )
    secho_calls: list[str] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **_kwargs: secho_calls.append(text))

    run_with_client(monkeypatch, cli_args, client)

    assert secho_calls == [
        'Interpreting ambiguous --database argument "prod" as a database name, not a DSN alias, '
        ' since other connection coordinates were given.'
    ]
    assert client.connect_calls[-1]['database'] == 'prod'


def test_run_from_cli_args_silently_treats_ambiguous_database_option_as_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.database = 'prod'
    cli_args.user = 'alice'
    cli_args.verbose = 1
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://user@host/dsn-db'},
        }
    )
    secho_calls: list[str] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **_kwargs: secho_calls.append(text))

    run_with_client(monkeypatch, cli_args, client)

    assert secho_calls == []
    assert client.connect_calls[-1]['database'] == 'prod'


@pytest.mark.parametrize(
    ('database_option', 'dsn', 'expected_database'),
    (
        ('mysql://ignored@ignored/ignored-db', 'mysql://user@host/dsn-db', 'dsn-db'),
        ('mysql://user@host/uri-db', None, 'uri-db'),
    ),
)
def test_run_from_cli_args_resolves_database_option_dsn_variants(
    monkeypatch: pytest.MonkeyPatch,
    database_option: str,
    dsn: str | None,
    expected_database: str,
) -> None:
    cli_args = make_cli_args()
    cli_args.database = database_option
    if dsn is not None:
        cli_args.dsn = dsn
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['database'] == expected_database


def test_run_from_cli_args_preserves_connection_options_over_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.database = 'cli-db'
    cli_args.dsn = 'mysql://dsn-user@dsn-host:3307/dsn-db?keepalive_ticks=9'
    cli_args.user = 'cli-user'
    cli_args.host = 'cli-host'
    cli_args.port = 3308
    cli_args.keepalive_ticks = 10
    cli_args.format = 'json'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    connect_call = client.connect_calls[-1]
    assert cli_args.format == 'json'
    assert connect_call['database'] == 'cli-db'
    assert connect_call['user'] == 'cli-user'
    assert connect_call['host'] == 'cli-host'
    assert connect_call['port'] == 3308
    assert connect_call['keepalive_ticks'] == 10


def test_run_from_cli_args_allows_dash_prefixed_database_with_connection_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = '-prod'
    cli_args.user = 'alice'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'-prod': 'mysql://u:p@h/alias-db'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.dsn_alias is None
    assert client.connect_calls[-1]['database'] == '-prod'


def test_run_from_cli_args_loads_password_from_file(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.password_file = 'password.txt'
    client = DummyMyCli()
    password_file_calls: list[str] = []

    def get_password_from_file(path: str) -> str:
        password_file_calls.append(path)
        return 'file-secret'

    monkeypatch.setattr(main, 'get_password_from_file', get_password_from_file)

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('file', 'file-secret')
    assert password_file_calls == ['password.txt']


def test_run_from_cli_args_uses_mysql_pwd_password(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    client = DummyMyCli()
    monkeypatch.setenv('MYSQL_PWD', 'environment-secret')

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('environment', 'environment-secret')


def test_run_from_cli_args_keeps_empty_cli_password_over_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user:dsn-secret@host/db'
    cli_args.password = ''
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('literal', '')


def test_run_from_cli_args_preserves_cli_password_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.password = cli_runner.EMPTY_PASSWORD_FLAG_SENTINEL
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == (
        'prompt',
        cli_runner.EMPTY_PASSWORD_FLAG_SENTINEL,
    )


def test_run_from_cli_args_leaves_dsn_alias_env_vars_disabled_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    monkeypatch.setenv('MYCLI_TEST_DSN_USER', 'env_user')
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://${MYCLI_TEST_DSN_USER}:pass@host:3306/db'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == '${MYCLI_TEST_DSN_USER}'


def test_run_from_cli_args_expands_whole_dsn_alias_env_vars_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    monkeypatch.setenv('MYCLI_TEST_DSN_USER', 'env_user')
    monkeypatch.setenv('MYCLI_TEST_DSN_PASSWORD', 'env_pass')
    monkeypatch.setenv('MYCLI_TEST_DSN_HOST', 'env-host')
    monkeypatch.setenv('MYCLI_TEST_DSN_PORT', '3308')
    monkeypatch.setenv('MYCLI_TEST_DSN_DATABASE', 'env_db')
    monkeypatch.setenv('MYCLI_TEST_DSN_CHARSET', 'utf8mb4')
    monkeypatch.setenv('MYCLI_TEST_DSN_KEEPALIVE', '9')
    monkeypatch.setenv('MYCLI_TEST_DSN_PROMPT', r'\u@\h:\d> ')
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'true'}
    config['alias_dsn'] = {
        'prod': (
            'mysql://${MYCLI_TEST_DSN_USER}:${MYCLI_TEST_DSN_PASSWORD}'
            '@${MYCLI_TEST_DSN_HOST}:${MYCLI_TEST_DSN_PORT}/${MYCLI_TEST_DSN_DATABASE}'
            '?character_set=${MYCLI_TEST_DSN_CHARSET}&keepalive_ticks=${MYCLI_TEST_DSN_KEEPALIVE}'
            '&prompt=${MYCLI_TEST_DSN_PROMPT}'
        )
    }
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == 'env_user'
    assert resolve_connect_password(client.connect_calls[-1]) == ('dsn', 'env_pass')
    assert client.connect_calls[-1]['host'] == 'env-host'
    assert client.connect_calls[-1]['port'] == 3308
    assert client.connect_calls[-1]['database'] == 'env_db'
    assert client.connect_calls[-1]['character_set'] == 'utf8mb4'
    assert client.connect_calls[-1]['keepalive_ticks'] == 9
    assert client.prompt_format == r'\u@\h:\d> '


def test_run_from_cli_args_expands_dsn_alias_ssh_jump_env_var_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    monkeypatch.setenv('MYCLI_TEST_DSN_SSH_JUMP', 'env-bastion')
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'true'}
    config['alias_dsn'] = {'prod': 'mysql://user@host/db?ssh_jump=${MYCLI_TEST_DSN_SSH_JUMP}'}
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssh_jump'] == 'env-bastion'


def test_run_from_cli_args_does_not_expand_partial_values_or_query_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    monkeypatch.setenv('MYCLI_TEST_DSN_USER', 'env_user')
    monkeypatch.setenv('MYCLI_TEST_DSN_QUERY_KEY', 'character_set')
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'true'}
    config['alias_dsn'] = {
        'prod': ('mysql://user-${MYCLI_TEST_DSN_USER}:pass@host:3306/db?${MYCLI_TEST_DSN_QUERY_KEY}=utf8mb4&character_set=utf8')
    }
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == 'user-${MYCLI_TEST_DSN_USER}'
    assert client.connect_calls[-1]['character_set'] == 'utf8'


def test_run_from_cli_args_does_not_expand_unbraced_dsn_alias_env_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    monkeypatch.setenv('MYCLI_TEST_DSN_USER', 'env_user')
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'true'}
    config['alias_dsn'] = {'prod': 'mysql://$MYCLI_TEST_DSN_USER:pass@host:3306/db'}
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == '$MYCLI_TEST_DSN_USER'


def test_run_from_cli_args_warns_about_unknown_dsn_query_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?unknown=value'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['database'] == 'db'
    assert secho_calls == [
        (
            'Warning: Ignored unknown DSN URI query parameters: unknown.',
            {'err': True, 'fg': 'yellow'},
        )
    ]


def test_run_from_cli_args_warns_once_about_sorted_unknown_dsn_query_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?zzz=1&aaa&character_set=utf8&aaa=2'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['character_set'] == 'utf8'
    assert secho_calls == [
        (
            'Warning: Ignored unknown DSN URI query parameters: aaa, zzz.',
            {'err': True, 'fg': 'yellow'},
        )
    ]


def test_run_from_cli_args_warns_about_unknown_alias_dsn_query_parameter_with_env_expansion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    monkeypatch.setenv('MYCLI_TEST_DSN_CHARSET', 'utf8')
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'true'}
    config['alias_dsn'] = {'prod': 'mysql://user@host/db?unknown=value&character_set=${MYCLI_TEST_DSN_CHARSET}'}
    client = DummyMyCli(config=config)
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['character_set'] == 'utf8'
    assert secho_calls == [
        (
            'Warning: Ignored unknown DSN URI query parameters: unknown.',
            {'err': True, 'fg': 'yellow'},
        )
    ]


def test_run_from_cli_args_reports_missing_dsn_alias_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'true'}
    config['alias_dsn'] = {'prod': 'mysql://${MYCLI_TEST_MISSING_DSN_USER}:pass@host:3306/db'}
    client = DummyMyCli(config=config)
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert secho_calls == [
        (
            'Environment variable MYCLI_TEST_MISSING_DSN_USER referenced by DSN alias prod is not set.',
            {'err': True, 'fg': 'red'},
        )
    ]
    assert client.connect_calls == []


def test_run_from_cli_args_reports_missing_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'missing'
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner, 'is_valid_connection_scheme', lambda value: (False, None))
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: DummyMyCli())

    assert excinfo.value.code == 1
    assert secho_calls == [
        (
            'Could not find the specified DSN in the config file. Please check the "[alias_dsn]" section in your myclirc.',
            {'err': True, 'fg': 'red'},
        )
    ]


def test_run_from_cli_args_rejects_unknown_positional_dsn_scheme(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.positional_database = 'ssh://user@example.com/db'
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, DummyMyCli())

    assert excinfo.value.code == 1
    assert secho_calls == [
        (
            'Error: Unknown connection scheme provided for DSN URI (ssh://)',
            {'err': True, 'fg': 'red'},
        )
    ]


def test_run_from_cli_args_rejects_unknown_alias_dsn_scheme(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'legacy_ssh'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'legacy_ssh': 'ssh://user@example.com/db'},
        }
    )
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert secho_calls == [
        (
            'Error: Unknown connection scheme provided for DSN URI (ssh://)',
            {'err': True, 'fg': 'red'},
        )
    ]


def test_run_from_cli_args_accepts_mysql_plus_dsn_scheme(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql+pymysql://user:pass@host:3306/db'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == 'user'
    assert resolve_connect_password(client.connect_calls[-1]) == ('dsn', 'pass')
    assert client.connect_calls[-1]['host'] == 'host'
    assert client.connect_calls[-1]['port'] == 3306
    assert client.connect_calls[-1]['database'] == 'db'


def test_run_from_cli_args_maps_dsn_ssh_jump_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?ssh_jump=bastion'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssh_jump'] == 'bastion'


def test_run_from_cli_args_maps_dsn_kubectl_resource_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host:3307/db?kubectl_resource=service%2Fmysql'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['kubectl_resource'] == 'service/mysql'
    assert client.connect_calls[-1]['port'] == 3307


def test_run_from_cli_args_prefers_cli_kubectl_resource_over_dsn_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?kubectl_resource=service%2Fdsn'
    cli_args.kubectl_resource = 'pod/cli'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['kubectl_resource'] == 'pod/cli'


def test_run_from_cli_args_maps_known_dsn_boundary_id_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?boundary_id=ttcp_dsn'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['boundary_target_id'] == 'ttcp_dsn'
    assert secho_calls == []


def test_run_from_cli_args_prefers_cli_boundary_id_over_dsn_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?boundary_id=ttcp_dsn'
    cli_args.boundary_id = 'ttcp_cli'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['boundary_target_id'] == 'ttcp_cli'


@pytest.mark.parametrize(
    ('ssh_jump', 'boundary_id', 'dsn'),
    [
        ('cli-bastion', 'ttcp_cli', ''),
        ('cli-bastion', None, 'mysql://user@host/db?boundary_id=ttcp_dsn'),
        (None, 'ttcp_cli', 'mysql://user@host/db?ssh_jump=dsn-bastion'),
        (None, None, 'mysql://user@host/db?ssh_jump=dsn-bastion&boundary_id=ttcp_dsn'),
    ],
)
def test_run_from_cli_args_rejects_ssh_and_boundary_tunnels(
    monkeypatch: pytest.MonkeyPatch,
    ssh_jump: str | None,
    boundary_id: str | None,
    dsn: str,
) -> None:
    cli_args = make_cli_args()
    cli_args.ssh_jump = ssh_jump
    cli_args.boundary_id = boundary_id
    cli_args.dsn = dsn
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert client.connect_calls == []
    assert secho_calls == [
        (
            'Error: --ssh-jump, --kubectl-resource, and --boundary-id are mutually exclusive.',
            {'err': True, 'fg': 'red'},
        )
    ]


@pytest.mark.parametrize(
    ('kubectl_resource', 'ssh_jump', 'boundary_id'),
    [
        ('service/mysql', 'bastion', None),
        ('service/mysql', None, 'ttcp_123'),
        ('service/mysql', 'bastion', 'ttcp_123'),
    ],
)
def test_run_from_cli_args_rejects_kubectl_with_other_tunnels(
    monkeypatch: pytest.MonkeyPatch,
    kubectl_resource: str,
    ssh_jump: str | None,
    boundary_id: str | None,
) -> None:
    cli_args = make_cli_args()
    cli_args.kubectl_resource = kubectl_resource
    cli_args.ssh_jump = ssh_jump
    cli_args.boundary_id = boundary_id
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert client.connect_calls == []
    assert secho_calls == [
        (
            'Error: --ssh-jump, --kubectl-resource, and --boundary-id are mutually exclusive.',
            {'err': True, 'fg': 'red'},
        )
    ]


def test_run_from_cli_args_rejects_kubectl_options_without_jump(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.kubectl_options = '--namespace database'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert client.connect_calls == []
    assert secho_calls == [('Error: --kubectl-options requires --kubectl-resource.', {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_maps_percent_encoded_dsn_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?prompt=%5Cu%40%5Ch%3A%5Cd%3E+'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert client.prompt_format == r'\u@\h:\d> '
    assert secho_calls == []


def test_run_from_cli_args_maps_dsn_alias_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://user@host/db?prompt=prod%3E+'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.prompt_format == 'prod> '


def test_run_from_cli_args_prefers_cli_prompt_over_dsn_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?prompt=dsn%3E+'
    cli_args.prompt = 'cli> '
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.prompt_format == 'cli> '


def test_run_from_cli_args_ignores_empty_dsn_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?prompt='
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.prompt_format == 'configured> '


def test_run_from_cli_args_does_not_warn_about_known_dsn_query_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?ssh_jump=bastion'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssh_jump'] == 'bastion'
    assert secho_calls == []


def test_run_from_cli_args_prefers_cli_ssh_jump_over_dsn_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?ssh_jump=dsn-bastion'
    cli_args.ssh_jump = 'cli-bastion'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssh_jump'] == 'cli-bastion'


def test_run_from_cli_args_maps_dsn_ssl_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = (
        'mysql://user:pass@host:3306/db?ssl_mode=on&ssl_ca=~/ca.pem&ssl_capath=~/capath'
        '&ssl_cert=~/cert.pem&ssl_key=~/key.pem&ssl_cipher=AES256&tls_version=TLSv1.3'
        '&ssl_verify_server_cert=true'
    )
    client = DummyMyCli()
    secho_calls: list[str] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **_kwargs: secho_calls.append(text))

    run_with_client(monkeypatch, cli_args, client)

    ssl = client.connect_calls[-1]['ssl']
    assert ssl == {
        'mode': 'on',
        'ca': cli_runner.os.path.expanduser('~/ca.pem'),
        'capath': cli_runner.os.path.expanduser('~/capath'),
        'cert': cli_runner.os.path.expanduser('~/cert.pem'),
        'key': cli_runner.os.path.expanduser('~/key.pem'),
        'cipher': 'AES256',
        'tls_version': 'TLSv1.3',
        'check_hostname': True,
    }


def test_run_from_cli_args_merges_global_list_and_alias_scalar_init_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    cli_args.init_command = 'set cli=1'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://u:p@h/db'},
            'init-commands': {'first': ['set global=1', 'set global=2']},
            'alias_dsn.init-commands': {'prod': 'set alias=1'},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['init_command'] == 'set global=1; set global=2; set alias=1; set cli=1'


def test_run_from_cli_args_resets_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.use_keyring = 'reset'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['use_keyring'] is True
    assert client.connect_calls[-1]['reset_keyring'] is True


def test_run_from_cli_args_uses_explicit_keyring_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.use_keyring = 'true'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['use_keyring'] is True
    assert client.connect_calls[-1]['reset_keyring'] is False


def test_run_from_cli_args_reads_password_from_vault_when_password_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.user = 'existing-user'
    cli_args.vault_secret = 'database/prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'vault': {
                'vault_executable': '/opt/bin/vault',
                'address': 'https://vault.config',
                'default_mount': 'kv',
                'default_password_field': 'mysql_password',
            },
        }
    )
    vault_calls: list[dict[str, str | None]] = []

    def fake_get_field_from_vault(field: str, secret: str, **kwargs: str | None) -> str:
        vault_calls.append({'field': field, 'secret': secret, **kwargs})
        return 'vault-secret'

    monkeypatch.delenv('VAULT_ADDR', raising=False)
    monkeypatch.setattr(cli_runner, 'get_field_from_vault', fake_get_field_from_vault)

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('vault', 'vault-secret')
    assert vault_calls == [
        {
            'secret': 'database/prod',
            'executable': '/opt/bin/vault',
            'field': 'mysql_password',
            'mount': 'kv',
            'address': 'https://vault.config',
        }
    ]


def test_run_from_cli_args_reads_username_from_vault_when_user_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.password = 'existing-password'
    cli_args.vault_secret = 'database/prod'
    cli_args.vault_username_field = 'mysql_username'
    client = DummyMyCli(
        config={
            **default_config(),
            'vault': {
                'vault_executable': '/opt/bin/vault',
                'address': 'https://vault.config',
                'default_mount': 'kv',
            },
        }
    )
    vault_calls: list[dict[str, str | None]] = []

    def fake_get_field_from_vault(field: str, secret: str, **kwargs: str | None) -> str:
        vault_calls.append({'field': field, 'secret': secret, **kwargs})
        return 'vault-user'

    monkeypatch.delenv('VAULT_ADDR', raising=False)
    monkeypatch.setattr(cli_runner, 'get_field_from_vault', fake_get_field_from_vault)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == 'vault-user'
    assert client.connect_calls[-1]['vault_username_from_vault'] is True
    assert vault_calls == [
        {
            'secret': 'database/prod',
            'executable': '/opt/bin/vault',
            'field': 'mysql_username',
            'mount': 'kv',
            'address': 'https://vault.config',
        }
    ]


def test_run_from_cli_args_prefers_dsn_user_over_vault_username(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://dsn-user@host/db'
    cli_args.password = 'existing-password'
    cli_args.vault_secret = 'database/prod'
    cli_args.vault_username_field = 'mysql_username'
    client = DummyMyCli()
    vault_calls: list[dict[str, str | None]] = []

    def fake_get_field_from_vault(field: str, secret: str, **kwargs: str | None) -> str:
        vault_calls.append({'field': field, 'secret': secret, **kwargs})
        return 'vault-user'

    monkeypatch.setattr(cli_runner, 'get_field_from_vault', fake_get_field_from_vault)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['user'] == 'dsn-user'
    assert client.connect_calls[-1]['vault_username_from_vault'] is False
    assert vault_calls == []


def test_run_from_cli_args_reports_vault_username_error(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.password = 'existing-password'
    cli_args.vault_secret = 'database/prod'
    cli_args.vault_username_field = 'mysql_username'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))
    monkeypatch.setattr(
        cli_runner,
        'get_field_from_vault',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(cli_runner.VaultError('permission denied')),
    )

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert client.connect_calls == []
    assert secho_calls == [('Error reading username from Vault: permission denied', {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_prefers_dsn_password_over_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user:dsn-secret@host/db'
    cli_args.vault_secret = 'database/prod'
    client = DummyMyCli()
    vault_calls: list[dict[str, str | None]] = []

    def fake_get_field_from_vault(field: str, secret: str, **kwargs: str | None) -> str:
        vault_calls.append({'field': field, 'secret': secret, **kwargs})
        return 'vault-secret'

    monkeypatch.setattr(cli_runner, 'get_field_from_vault', fake_get_field_from_vault)

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('dsn', 'dsn-secret')
    assert vault_calls == []


def test_run_from_cli_args_prefers_vault_cli_values_and_env_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.user = 'existing-user'
    cli_args.vault_secret = 'database/prod'
    cli_args.vault_mount = 'cli-mount'
    cli_args.vault_password_field = 'cli-field'
    client = DummyMyCli(
        config={
            **default_config(),
            'vault': {
                'vault_executable': '/opt/bin/vault',
                'address': 'https://vault.config',
                'default_mount': 'config-mount',
                'default_password_field': 'config-field',
            },
        }
    )
    vault_calls: list[dict[str, str | None]] = []
    monkeypatch.setenv('VAULT_ADDR', 'https://vault.env')

    def fake_get_field_from_vault(field: str, secret: str, **kwargs: str | None) -> str:
        vault_calls.append({'field': field, 'secret': secret, **kwargs})
        return 'vault-secret'

    monkeypatch.setattr(cli_runner, 'get_field_from_vault', fake_get_field_from_vault)

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('vault', 'vault-secret')
    assert client.connect_calls[-1]['vault_username_from_vault'] is False
    assert vault_calls == [
        {
            'secret': 'database/prod',
            'executable': '/opt/bin/vault',
            'field': 'cli-field',
            'mount': 'cli-mount',
            'address': 'https://vault.env',
        }
    ]


def test_run_from_cli_args_prefers_vault_cli_address_over_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.user = 'existing-user'
    cli_args.vault_secret = 'database/prod'
    cli_args.vault_address = 'https://vault.cli'
    client = DummyMyCli()
    vault_calls: list[dict[str, str | None]] = []
    monkeypatch.setenv('VAULT_ADDR', 'https://vault.env')

    def fake_get_field_from_vault(field: str, secret: str, **kwargs: str | None) -> str:
        vault_calls.append({'field': field, 'secret': secret, **kwargs})
        return 'vault-secret'

    monkeypatch.setattr(cli_runner, 'get_field_from_vault', fake_get_field_from_vault)

    run_with_client(monkeypatch, cli_args, client)

    assert resolve_connect_password(client.connect_calls[-1]) == ('vault', 'vault-secret')
    assert vault_calls[-1]['address'] == 'https://vault.cli'


def test_run_from_cli_args_reports_vault_error(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.user = 'existing-user'
    cli_args.vault_secret = 'database/prod'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))
    monkeypatch.setattr(
        cli_runner,
        'get_field_from_vault',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(cli_runner.VaultError('permission denied')),
    )

    run_with_client(monkeypatch, cli_args, client)

    with pytest.raises(SystemExit) as excinfo:
        resolve_connect_password(client.connect_calls[-1])

    assert excinfo.value.code == 1
    assert secho_calls == [('Error reading password from Vault: permission denied', {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_passes_ssh_options_to_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.ssh_options = '-o Compression=yes'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssh_cli_options'] == '-o Compression=yes'


def test_run_from_cli_args_passes_kubectl_options_to_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.kubectl_resource = 'service/mysql'
    cli_args.kubectl_options = '--namespace database'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['kubectl_resource'] == 'service/mysql'
    assert client.connect_calls[-1]['kubectl_cli_options'] == '--namespace database'


@pytest.mark.parametrize(
    ('ssh_connection', 'expected_use_keyring'),
    (
        (None, True),
        ('client-ip client-port server-ip server-port', False),
    ),
)
def test_run_from_cli_args_uses_auto_keyring_flag(
    monkeypatch: pytest.MonkeyPatch,
    ssh_connection: str | None,
    expected_use_keyring: bool,
) -> None:
    cli_args = make_cli_args()
    cli_args.use_keyring = 'auto'
    client = DummyMyCli()
    if ssh_connection is None:
        monkeypatch.delenv('SSH_CONNECTION', raising=False)
    else:
        monkeypatch.setenv('SSH_CONNECTION', ssh_connection)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['use_keyring'] is expected_use_keyring
    assert client.connect_calls[-1]['reset_keyring'] is False


@pytest.mark.parametrize(
    ('ssh_connection', 'expected_use_keyring'),
    (
        (None, True),
        ('client-ip client-port server-ip server-port', False),
    ),
)
def test_run_from_cli_args_uses_auto_keyring_config(
    monkeypatch: pytest.MonkeyPatch,
    ssh_connection: str | None,
    expected_use_keyring: bool,
) -> None:
    cli_args = make_cli_args()
    config = default_config()
    config['main'] = {**config['main'], 'use_keyring': 'auto'}
    client = DummyMyCli(config=config)
    if ssh_connection is None:
        monkeypatch.delenv('SSH_CONNECTION', raising=False)
    else:
        monkeypatch.setenv('SSH_CONNECTION', ssh_connection)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['use_keyring'] is expected_use_keyring
    assert client.connect_calls[-1]['reset_keyring'] is False


def test_run_from_cli_args_rejects_invalid_use_keyring_config(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    config = default_config()
    config['main'] = {**config['main'], 'use_keyring': 'yes'}
    client = DummyMyCli(config=config)
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert client.connect_calls == []
    assert secho_calls == [('Error: Invalid config option: use_keyring must be auto or a boolean.', {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_ignores_blank_use_keyring_config(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    config = default_config()
    config['main'] = {**config['main'], 'use_keyring': ''}
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['use_keyring'] is False
    assert client.connect_calls[-1]['reset_keyring'] is False


def test_run_from_cli_args_rejects_invalid_expand_dsn_alias_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': 'yes'}
    config['alias_dsn'] = {'prod': 'mysql://user:pass@host/db'}
    client = DummyMyCli(config=config)
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert client.connect_calls == []
    assert secho_calls == [('Error: Invalid config option: expand_dsn_alias_env_vars must be a boolean.', {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_ignores_blank_expand_dsn_alias_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    config = default_config()
    config['main'] = {**config['main'], 'expand_dsn_alias_env_vars': ''}
    config['alias_dsn'] = {'prod': 'mysql://user:pass@host/db'}
    client = DummyMyCli(config=config)

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['host'] == 'host'


@pytest.mark.parametrize(
    ('flag_name', 'expected_format'),
    (
        ('csv', 'csv'),
        ('table', 'table'),
    ),
)
def test_run_from_cli_args_sets_legacy_format_flags(
    monkeypatch: pytest.MonkeyPatch,
    flag_name: str,
    expected_format: str,
) -> None:
    cli_args = make_cli_args()
    setattr(cli_args, flag_name, True)
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert cli_args.format == expected_format


def test_run_from_cli_args_list_dsn_exits_with_mode_result(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.list_dsn = True
    config = ConfigObj({'main': {'less_chatty': False}, 'alias_dsn': {}})
    list_dsn_calls: list[tuple[ConfigObj, int]] = []
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner, 'load_list_dsn_config', lambda path: config)

    def fake_main_list_dsn(value: ConfigObj, verbosity: int) -> int:
        list_dsn_calls.append((value, verbosity))
        return 7

    monkeypatch.setattr(cli_runner, 'main_list_dsn', fake_main_list_dsn)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: pytest.fail('client factory called'))

    assert excinfo.value.code == 7
    assert list_dsn_calls == [(config, 0)]


def test_run_from_cli_args_maps_dsn_socket_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user@host/db?socket=/tmp/mysql.sock'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['socket'] == '/tmp/mysql.sock'


def test_run_from_cli_args_maps_dsn_vault_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.user = 'existing-user'
    cli_args.password = 'existing-password'
    cli_args.dsn = (
        'mysql://host/db?vault_address=https%3A%2F%2Fvault.example.com&vault_mount=kv'
        '&vault_secret=database%2Fprod&vault_password_field=mysql_password'
        '&vault_username_field=mysql_username'
    )
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    connect_call = client.connect_calls[-1]
    assert connect_call['vault_address'] == 'https://vault.example.com'
    assert connect_call['vault_mount'] == 'kv'
    assert connect_call['vault_secret'] == 'database/prod'
    assert connect_call['vault_password_field'] == 'mysql_password'
    assert connect_call['vault_username_field'] == 'mysql_username'


def test_run_from_cli_args_uses_no_ssl_for_auto_ssl_over_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.socket = '/tmp/mysql.sock'
    client = DummyMyCli()
    client.default_ssl_mode = 'auto'

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl'] is None


@pytest.mark.parametrize(
    ('option', 'dsn', 'expected'),
    [
        (None, '', 'auto'),
        ('off', '', 'off'),
        (None, 'mysql://host/db?ssl_mode=off', 'off'),
        ('on', 'mysql://host/db?ssl_mode=off', 'on'),
    ],
)
def test_run_from_cli_args_keeps_ssl_mode_of_connection(
    monkeypatch: pytest.MonkeyPatch,
    option: str | None,
    dsn: str,
    expected: str,
) -> None:
    cli_args = make_cli_args()
    if option:
        cli_args.ssl_mode = option
    cli_args.dsn = dsn
    client = DummyMyCli()
    client.default_ssl_mode = 'auto'

    run_with_client(monkeypatch, cli_args, client)

    assert client.requested_ssl_mode == expected


def test_run_from_cli_args_merges_scalar_global_and_alias_list_init_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://u:p@h/db'},
            'init-commands': {'global': 'set global=1'},
            'alias_dsn.init-commands': {'prod': ['set alias=1', 'set alias=2']},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['init_command'] == 'set global=1; set alias=1; set alias=2'


def test_run_from_cli_args_ignores_empty_global_and_alias_init_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'prod'
    client = DummyMyCli(
        config={
            **default_config(),
            'alias_dsn': {'prod': 'mysql://u:p@h/db'},
            'init-commands': {'empty': ''},
            'alias_dsn.init-commands': {'prod': ''},
        }
    )

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['init_command'] == ''


def test_run_from_cli_args_execute_mode_exits_with_mode_result(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.execute = 'select 1'
    client = DummyMyCli()
    execute_calls: list[tuple[DummyMyCli, main.CliArgs]] = []
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli_runner.sys.stderr, 'isatty', lambda: False)

    def fake_main_execute_from_cli(mycli: DummyMyCli, args: main.CliArgs) -> int:
        execute_calls.append((mycli, args))
        return 11

    monkeypatch.setattr(cli_runner, 'main_execute_from_cli', fake_main_execute_from_cli)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert excinfo.value.code == 11
    assert execute_calls == [(client, cli_args)]
    assert client.close_called is True


def test_run_from_cli_args_batch_with_progress_exits_with_mode_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.batch = 'input.sql'
    cli_args.progress = True
    client = DummyMyCli()
    batch_calls: list[tuple[DummyMyCli, main.CliArgs]] = []
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli_runner.sys.stderr, 'isatty', lambda: True)

    def fake_main_batch_with_progress_bar(mycli: DummyMyCli, args: main.CliArgs) -> int:
        batch_calls.append((mycli, args))
        return 12

    monkeypatch.setattr(cli_runner, 'main_batch_with_progress_bar', fake_main_batch_with_progress_bar)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert excinfo.value.code == 12
    assert batch_calls == [(client, cli_args)]
    assert client.close_called is True


def test_run_from_cli_args_batch_without_progress_exits_with_mode_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_args = make_cli_args()
    cli_args.batch = 'input.sql'
    client = DummyMyCli()
    batch_calls: list[tuple[DummyMyCli, main.CliArgs]] = []
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli_runner.sys.stderr, 'isatty', lambda: False)

    def fake_main_batch_without_progress_bar(mycli: DummyMyCli, args: main.CliArgs) -> int:
        batch_calls.append((mycli, args))
        return 13

    monkeypatch.setattr(cli_runner, 'main_batch_without_progress_bar', fake_main_batch_without_progress_bar)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert excinfo.value.code == 13
    assert batch_calls == [(client, cli_args)]
    assert client.close_called is True


def test_run_from_cli_args_stdin_batch_exits_with_mode_result(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    client = DummyMyCli()
    batch_calls: list[tuple[DummyMyCli, main.CliArgs]] = []
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr(cli_runner.sys.stderr, 'isatty', lambda: False)

    def fake_main_batch_from_stdin(mycli: DummyMyCli, args: main.CliArgs) -> int:
        batch_calls.append((mycli, args))
        return 14

    monkeypatch.setattr(cli_runner, 'main_batch_from_stdin', fake_main_batch_from_stdin)

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert excinfo.value.code == 14
    assert batch_calls == [(client, cli_args)]
    assert client.close_called is True


@pytest.mark.parametrize('batch', [None, '-'])
def test_run_from_cli_args_keeps_sql_after_a_password_from_stdin(monkeypatch: pytest.MonkeyPatch, batch: str | None) -> None:
    cli_args = make_cli_args()
    cli_args.batch = batch
    client = DummyMyCli()
    passwords: list[str] = []
    statements: list[str] = []
    stdin = TextIOWrapper(BytesIO("secret\nselect 'é';\nselect 2;\n".encode()), encoding='cp1252')
    monkeypatch.setattr(main, 'preprocess_cli_args', lambda args, scheme_validator: 0)
    monkeypatch.setattr(cli_runner.sys, 'stdin', stdin)
    # Without a terminal, a password prompt reads from standard input.
    monkeypatch.setattr(client, 'connect', lambda **_kwargs: passwords.append(stdin.readline()))
    monkeypatch.setattr(
        batch_mode,
        'dispatch_batch_statements',
        lambda _mycli, _args, statement, _counter, _header_printed: statements.append(statement),
    )

    with pytest.raises(SystemExit) as excinfo:
        cli_runner.run_from_cli_args(cli_args, lambda **_kwargs: client)

    assert excinfo.value.code == 0
    assert passwords == ['secret\n']
    assert statements == ["select 'é';", 'select 2;']


def test_run_from_cli_args_passes_boundary_target_id(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.boundary_id = 'ttcp_123'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['boundary_target_id'] == 'ttcp_123'


def test_run_from_cli_args_closes_client_when_mode_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.execute = 'select 1'
    client = DummyMyCli()
    monkeypatch.setattr(cli_runner, 'main_execute_from_cli', lambda _mycli, _cli_args: 7)

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 7
    assert client.close_called is True


@pytest.mark.parametrize(
    'dsn',
    [
        'mysql://user:pass@host:abc/db',
        'mysql://user:pass@host:99999/db',
        'mysql://user:pass@[::1/db',
    ],
)
def test_run_from_cli_args_rejects_malformed_dsn_uri(monkeypatch: pytest.MonkeyPatch, dsn: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = dsn
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, DummyMyCli())

    assert excinfo.value.code == 1
    assert len(secho_calls) == 1
    assert secho_calls[0][0].startswith('Error: Invalid DSN URI')
    assert secho_calls[0][1] == {'err': True, 'fg': 'red'}


@pytest.mark.parametrize(
    ('value', 'expected'),
    [('true', True), ('True', True), ('1', True), ('on', True), ('false', False), ('0', False), ('off', False)],
)
def test_run_from_cli_args_reads_dsn_ssl_verify_server_cert(monkeypatch: pytest.MonkeyPatch, value: str, expected: bool) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?ssl_verify_server_cert={value}'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl'] == {'mode': 'on', 'check_hostname': expected}


@pytest.mark.parametrize('value', ['yes', 'ture'])
def test_run_from_cli_args_rejects_unknown_dsn_ssl_verify_server_cert(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?ssl_verify_server_cert={value}'
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, DummyMyCli())

    assert excinfo.value.code == 1
    assert secho_calls == [('Error: Invalid DSN URI: ssl_verify_server_cert must be a boolean', {'err': True, 'fg': 'red'})]


@pytest.mark.parametrize('value', ['abc', '1.5'])
def test_run_from_cli_args_rejects_non_integer_dsn_keepalive_ticks(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?keepalive_ticks={value}'
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, DummyMyCli())

    assert excinfo.value.code == 1
    assert secho_calls == [('Error: Invalid DSN URI: keepalive_ticks must be an integer', {'err': True, 'fg': 'red'})]


def test_run_from_cli_args_ignores_blank_dsn_keepalive_ticks(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user:pass@host/db?keepalive_ticks='

    run_with_client(monkeypatch, cli_args, DummyMyCli())

    assert cli_args.keepalive_ticks is None


@pytest.mark.parametrize('value', ['on', 'On', 'AUTO'])
def test_run_from_cli_args_accepts_dsn_ssl_mode_in_any_case(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?ssl_mode={value}'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl']['mode'] == value.lower()


@pytest.mark.parametrize('value', ['required', 'verify_identity', 'true'])
def test_run_from_cli_args_rejects_unknown_dsn_ssl_mode(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?ssl_mode={value}'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert secho_calls == [('Error: Invalid DSN URI: ssl_mode must be auto, on or off', {'err': True, 'fg': 'red'})]
    assert client.connect_calls == []


@pytest.mark.parametrize(
    ('value', 'expected'),
    [('tlsv1', 'TLSv1'), ('TLSV1.1', 'TLSv1.1'), ('tlsV1.2', 'TLSv1.2'), ('tlsv1.3', 'TLSv1.3'), ('TLSv1.3', 'TLSv1.3')],
)
def test_run_from_cli_args_normalizes_dsn_tls_version_case(monkeypatch: pytest.MonkeyPatch, value: str, expected: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?tls_version={value}'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl'] == {'mode': 'on', 'tls_version': expected}


@pytest.mark.parametrize('value', ['SSLv3', 'TLSv1.4', '1.3', 'invalid'])
def test_run_from_cli_args_rejects_unknown_dsn_tls_version(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = f'mysql://user:pass@host/db?tls_version={value}'
    client = DummyMyCli()
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cli_runner.click, 'secho', lambda text, **kwargs: secho_calls.append((text, kwargs)))

    with pytest.raises(SystemExit) as excinfo:
        run_with_client(monkeypatch, cli_args, client)

    assert excinfo.value.code == 1
    assert secho_calls == [('Error: Invalid DSN URI: tls_version must be TLSv1, TLSv1.1, TLSv1.2 or TLSv1.3', {'err': True, 'fg': 'red'})]
    assert client.connect_calls == []


def test_run_from_cli_args_ignores_blank_dsn_tls_version(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user:pass@host/db?tls_version='
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert cli_args.tls_version is None
    assert client.connect_calls[-1]['ssl'] is None


def test_run_from_cli_args_prefers_cli_tls_version_over_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user:pass@host/db?tls_version=TLSv1.2'
    cli_args.tls_version = 'TLSv1.3'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl'] == {'mode': 'on', 'tls_version': 'TLSv1.3'}


def test_run_from_cli_args_omits_check_hostname_when_ssl_verify_server_cert_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.ssl_mode = 'on'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl'] == {'mode': 'on'}


def test_run_from_cli_args_prefers_cli_ssl_verify_server_cert_over_dsn_false(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.ssl_verify_server_cert = True
    cli_args.dsn = 'mysql://user:pass@host/db?ssl_verify_server_cert=false'
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert client.connect_calls[-1]['ssl'] == {'mode': 'on', 'check_hostname': True}


def test_run_from_cli_args_ignores_blank_dsn_ssl_verify_server_cert(monkeypatch: pytest.MonkeyPatch) -> None:
    cli_args = make_cli_args()
    cli_args.dsn = 'mysql://user:pass@host/db?ssl_verify_server_cert='
    client = DummyMyCli()

    run_with_client(monkeypatch, cli_args, client)

    assert cli_args.ssl_verify_server_cert is None
    assert client.connect_calls[-1]['ssl'] is None
