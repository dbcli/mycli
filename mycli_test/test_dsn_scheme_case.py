"""DSN scheme regressions through the public CLI without database fixtures."""

from types import SimpleNamespace
from typing import Literal
from unittest.mock import Mock

import pytest

from mycli import cli_runner, main
from mycli.constants import EMPTY_PASSWORD_FLAG_SENTINEL
from mycli.packages.credentials.password_sources import PasswordCandidates
from mycli.packages.utils.cli_utils import is_valid_connection_scheme

EntryPoint = Literal['dsn', 'alias', 'password_uri']


@pytest.mark.parametrize(
    ('uri', 'expected'),
    [
        ('mysql://user@db/app', (True, None)),
        ('MYSQL://user@db/app', (True, None)),
        ('MySQLX://user@db/app', (True, None)),
        ('mysql+pymysql://user@db/app', (True, None)),
        ('MySQL+pymysql://user@db/app', (True, None)),
        ('mysqlx://user@db/app', (True, None)),
        ('DatabaseName', (False, None)),
        ('POSTGRESQL://user@db/app', (False, 'POSTGRESQL')),
        ('MySQLish://user@db/app', (False, 'MySQLish')),
    ],
)
def test_connection_scheme_case(uri: str, expected: tuple[bool, str | None]) -> None:
    assert is_valid_connection_scheme(uri) == expected


def make_cli_input(monkeypatch: pytest.MonkeyPatch, uri: str, entry: EntryPoint) -> tuple[main.CliArgs, Mock, Mock]:
    client = Mock()
    client.config = {
        'main': {'use_keyring': 'false'},
        'connection': {'default_keepalive_ticks': 0},
        'vault': {},
        'alias_dsn': {},
        'init-commands': {},
        'alias_dsn.init-commands': {},
    }
    client.default_keepalive_ticks = 5
    client.default_ssl_mode = None
    client.prompt_format = 'ConfiguredPrompt'
    client.dsn_alias = None
    factory = Mock(return_value=client)
    cli_args = main.CliArgs()
    cli_args.format = None
    cli_args.verbose = 2
    if entry == 'dsn':
        cli_args.dsn = uri
    elif entry == 'alias':
        cli_args.dsn = 'MixedAlias'
        client.config['alias_dsn']['MixedAlias'] = uri
    else:
        cli_args.password = uri

    # Use the existing client factory seam and the ordinary terminal branch.
    monkeypatch.setattr(cli_runner.sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    return cli_args, client, factory


@pytest.mark.parametrize('entry', ['dsn', 'alias', 'password_uri'])
@pytest.mark.parametrize('scheme', ['mysql', 'MySQL', 'MYSQLX', 'MySQL+pymysql'])
def test_cli_dispatch_preserves_case_sensitive_values(monkeypatch: pytest.MonkeyPatch, entry: EntryPoint, scheme: str) -> None:
    uri = f'{scheme}://CaseUser:CasePass@db.example:3307/CaseDB?prompt=CasePrompt&ssl_mode=off'
    cli_args, client, factory = make_cli_input(monkeypatch, uri, entry)

    cli_runner.run_from_cli_args(cli_args, client_factory=factory)

    factory.assert_called_once()
    # Real preprocessing returns the requested verbosity, rather than a stub.
    assert factory.call_args.kwargs['cli_verbosity'] == 2
    client.connect.assert_called_once()
    connection = client.connect.call_args.kwargs
    assert connection['user'] == 'CaseUser'
    assert connection['host'] == 'db.example'
    assert connection['port'] == 3307
    assert connection['database'] == 'CaseDB'
    assert connection['ssl'] is None
    assert client.prompt_format == 'CasePrompt'
    candidates = connection['password_candidates']
    assert isinstance(candidates, PasswordCandidates)
    # This candidate is the literal DSN value and has no external loader.
    selected = candidates.resolve(['dsn'])
    assert selected is not None
    assert selected.source == 'dsn'
    assert selected.value == 'CasePass'
    if entry == 'alias':
        assert cli_args.dsn == 'MixedAlias'
        assert client.dsn_alias == 'MixedAlias'
        assert client.config['alias_dsn']['MixedAlias'] == uri
    else:
        assert cli_args.dsn == uri
    if entry == 'password_uri':
        assert cli_args.positional_database == uri
        assert cli_args.password == EMPTY_PASSWORD_FLAG_SENTINEL
    client.run_cli.assert_called_once_with()
    client.close.assert_called_once_with()


@pytest.mark.parametrize('entry', ['dsn', 'alias', 'password_uri'])
def test_cli_rejects_unknown_scheme_with_original_spelling(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], entry: EntryPoint
) -> None:
    cli_args, client, factory = make_cli_input(monkeypatch, 'POSTGRESQL://user@db/app', entry)

    with pytest.raises(SystemExit) as error:
        cli_runner.run_from_cli_args(cli_args, client_factory=factory)

    assert error.value.code == 1
    assert 'Unknown connection scheme provided for DSN URI (POSTGRESQL://)' in capsys.readouterr().err
    client.connect.assert_not_called()
    if entry == 'password_uri':
        factory.assert_not_called()
    else:
        factory.assert_called_once()
        assert factory.call_args.kwargs['cli_verbosity'] == 2
