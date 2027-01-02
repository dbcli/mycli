from __future__ import annotations

import builtins
import importlib.util
import sys
from types import ModuleType, SimpleNamespace
from typing import Any, Literal, cast

from configobj import ConfigObj
import pymysql
from pymysql.constants.ER import MUST_CHANGE_PASSWORD_LOGIN
import pytest

from mycli import client_connection
from mycli.client_connection import ClientConnectionMixin
from mycli.constants import DEFAULT_CHARSET, EMPTY_PASSWORD_FLAG_SENTINEL
from mycli.packages.credentials.password_sources import KNOWN_PASSWORD_SOURCES, PasswordCandidates


class DummyLogger:
    def __init__(self) -> None:
        self.debug_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.error_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def debug(self, *args: Any, **kwargs: Any) -> None:
        self.debug_calls.append((args, kwargs))

    def error(self, *args: Any, **kwargs: Any) -> None:
        self.error_calls.append((args, kwargs))


class DummyClient(ClientConnectionMixin):
    def __init__(
        self,
        *,
        cnf: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
        config_without_package_defaults: dict[str, Any] | None = None,
        verbosity: int = 0,
    ) -> None:
        self.cnf = cnf or default_cnf()
        self.mylogin_cnf = object()
        self.config = ConfigObj(config) or ConfigObj({
            'main': {
                'password_sources': KNOWN_PASSWORD_SOURCES,
                'keyring_sources': ['prompt', 'literal', 'file', 'environment', 'dsn', 'login_path', 'fallback'],
            },
            'connection': {},
        })
        self.config_without_package_defaults = config_without_package_defaults or {}
        self.keepalive_ticks: int | None = None
        self.sandbox_mode = False
        self.verbosity = verbosity
        self.sql_execute: Any = None
        self.logger = DummyLogger()
        self.echo_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def read_mylogin_cnf(self, cnf: Any) -> dict[str, Any]:
        assert cnf is self.mylogin_cnf
        return dict(self.cnf)

    def echo(self, *args: Any, **kwargs: Any) -> None:
        self.echo_calls.append((args, kwargs))


class WritableConfig(dict[str, Any]):
    encoding: str | None = None

    def __init__(self, value: dict[str, Any]) -> None:
        super().__init__(value)
        self.write_calls = 0

    def write(self) -> None:
        self.write_calls += 1


class FakeSQLExecute:
    calls: list[dict[str, Any]] = []
    effects: list[Any] = []
    sandbox_mode_value = False

    def __init__(self, **kwargs: Any) -> None:
        type(self).calls.append(dict(kwargs))
        if type(self).effects:
            effect = type(self).effects.pop(0)
            if isinstance(effect, BaseException):
                raise effect
            if callable(effect):
                effect(kwargs)
        self.kwargs = kwargs
        self.sandbox_mode = type(self).sandbox_mode_value


def default_cnf() -> dict[str, Any]:
    return {
        'user': None,
        'password': None,
        'host': None,
        'port': None,
        'socket': None,
    }


@pytest.fixture(autouse=True)
def reset_fake_sql_execute(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSQLExecute.calls = []
    FakeSQLExecute.effects = []
    FakeSQLExecute.sandbox_mode_value = False
    monkeypatch.setattr(client_connection, 'SQLExecute', FakeSQLExecute)
    monkeypatch.setattr(client_connection, 'WIN', False)
    monkeypatch.setattr(client_connection, 'guess_socket_location', lambda: None)


def op_error(code: int, message: str = 'error') -> pymysql.OperationalError:
    return pymysql.OperationalError(code, message)


def load_without_pwd_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    assert client_connection.__file__ is not None
    module_name = 'test_client_connection_without_pwd'
    spec = importlib.util.spec_from_file_location(module_name, client_connection.__file__)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    original_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == 'pwd':
            raise ImportError('no pwd')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', fake_import)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    return module


def test_import_swallows_missing_pwd_module(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_without_pwd_module(monkeypatch)

    assert not hasattr(module, 'getpwuid')


def test_connect_defaults_to_port_socket_and_config_character_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = DummyClient(config={'connection': {'default_character_set': 'latin1'}, 'main': {'password_sources': KNOWN_PASSWORD_SOURCES}})
    monkeypatch.setenv('USER', 'env_user')
    monkeypatch.setattr(client_connection, 'guess_socket_location', lambda: '/tmp/mysql.sock')
    monkeypatch.setattr(client_connection, 'WIN', True)

    client.connect(host='')

    call = FakeSQLExecute.calls[-1]
    assert call['user'] == 'env_user'
    assert call['port'] == 3306
    assert call['socket'] == '/tmp/mysql.sock'
    assert call['character_set'] == 'latin1'
    assert call['ssl'] == {}


def test_connect_uses_character_set_from_connection_config() -> None:
    client = DummyClient(config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'connection': {'default_character_set': 'utf16'}})

    client.connect(host='db', port=3307)

    assert FakeSQLExecute.calls[-1]['character_set'] == 'utf16'


def test_connect_migrates_deprecated_character_set_from_main_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_wo = WritableConfig({'main': {'password_sources': KNOWN_PASSWORD_SOURCES, 'default_character_set': 'utf32'}})
    client = DummyClient(
        config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'connection': {'default_character_set': 'utf16'}},
        config_without_package_defaults=config_wo,
    )
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        client_connection.click,
        'secho',
        lambda message, **kwargs: secho_calls.append((message, kwargs)),
    )

    client.connect(host='db', port=3307)

    assert FakeSQLExecute.calls[-1]['character_set'] == 'utf32'
    assert config_wo.encoding == 'utf-8'
    assert config_wo['connection']['default_character_set'] == 'utf32'
    assert 'default_character_set' not in config_wo['main']
    assert config_wo.write_calls == 1
    assert secho_calls == [
        (
            'Mycli 2.0 migration: automatically moving default_character_set from [main] to [connection] in ~/.myclirc .',
            {'err': True, 'fg': 'red'},
        )
    ]


def test_connect_uses_existing_connection_character_set_when_migrating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_wo = WritableConfig({
        'main': {'default_character_set': 'utf32'},
        'connection': {'default_character_set': 'utf16'},
    })
    client = DummyClient(
        config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'connection': {'default_character_set': 'latin1'}},
        config_without_package_defaults=config_wo,
    )
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        client_connection.click,
        'secho',
        lambda message, **kwargs: secho_calls.append((message, kwargs)),
    )

    client.connect(host='db', port=3307)

    assert FakeSQLExecute.calls[-1]['character_set'] == 'utf16'
    assert config_wo['connection']['default_character_set'] == 'utf16'
    assert 'default_character_set' not in config_wo['main']
    assert config_wo.write_calls == 1
    assert secho_calls == [
        (
            'Mycli 2.0 migration: automatically moving default_character_set from [main] to [connection] in ~/.myclirc .',
            {'err': True, 'fg': 'red'},
        ),
        (
            'But connection.default_character_set already existed, with the value: "utf16".',
            {'err': True, 'fg': 'red'},
        ),
    ]


def test_connect_uses_default_character_set_when_none_configured() -> None:
    client = DummyClient()

    client.connect(host='db', port=3307)

    assert FakeSQLExecute.calls[-1]['character_set'] == DEFAULT_CHARSET


def test_connect_accepts_local_infile_true() -> None:
    client = DummyClient()

    client.connect(host='db', port=3307, local_infile=True)

    assert FakeSQLExecute.calls[-1]['local_infile'] is True


@pytest.mark.parametrize('default_value', ['True', True])
def test_connect_local_infile_false_overrides_config_default(default_value: str | bool) -> None:
    client = DummyClient(config_without_package_defaults={'connection': {'default_local_infile': default_value}})

    client.connect(host='db', port=3307, local_infile=False)

    assert FakeSQLExecute.calls[-1]['local_infile'] is False


def test_connect_local_infile_true_overrides_config_false() -> None:
    client = DummyClient(config_without_package_defaults={'connection': {'default_local_infile': 'False'}})

    client.connect(host='db', port=3307, local_infile=True)

    assert FakeSQLExecute.calls[-1]['local_infile'] is True


@pytest.mark.parametrize(
    ('default_value', 'expected'),
    [
        ('True', True),
        ('False', False),
        ('', False),
    ],
)
def test_connect_uses_default_local_infile_when_not_passed(default_value: str, expected: bool) -> None:
    client = DummyClient(config_without_package_defaults={'connection': {'default_local_infile': default_value}})

    client.connect(host='db', port=3307)
    assert FakeSQLExecute.calls[-1]['local_infile'] is expected

    client.connect(host='db', port=3307, local_infile=None)
    assert FakeSQLExecute.calls[-1]['local_infile'] is expected


def test_connect_rejects_invalid_default_local_infile() -> None:
    client = DummyClient(config_without_package_defaults={'connection': {'default_local_infile': 'yes'}})

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db', port=3307)

    assert excinfo.value.code == 1
    assert FakeSQLExecute.calls == []
    assert client.echo_calls[-1] == (
        ('Error: Invalid config option: default_local_infile must be a boolean.',),
        {'err': True, 'fg': 'red'},
    )

    client.connect(host='db', port=3307, local_infile=False)
    client.connect(host='db', port=3307, local_infile=True)
    assert [call['local_infile'] for call in FakeSQLExecute.calls] == [False, True]


def test_connect_retrieves_password_from_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    get_password_calls: list[tuple[str, str]] = []

    def fake_get_password(domain: str, identifier: str) -> str:
        get_password_calls.append((domain, identifier))
        return 'from-keyring'

    monkeypatch.setattr(client_connection.keyring, 'get_password', fake_get_password)
    writes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(client_connection, 'set_keyring_password', lambda *args: writes.append(args))

    client.connect(user='alice', host='db', port=3307, use_keyring=True)

    assert FakeSQLExecute.calls[-1]['password'] == 'from-keyring'
    assert get_password_calls == [('mycli.net', 'alice@db:3307:')]
    assert writes == []


def test_connect_uses_mylogin_password_before_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient(cnf={**default_cnf(), 'password': 'from-mylogin'})
    get_password_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        client_connection.keyring,
        'get_password',
        lambda domain, identifier: get_password_calls.append((domain, identifier)) or 'from-mylogin',  # type: ignore[func-returns-value]
    )
    monkeypatch.setattr(client_connection, 'set_keyring_password', lambda *_args: None)

    client.connect(user='alice', host='db', port=3307, use_keyring=True)

    assert FakeSQLExecute.calls[-1]['password'] == 'from-mylogin'
    assert get_password_calls == [('mycli.net', 'alice@db:3307:')]


def test_connect_resolves_supplied_candidates_after_connection_details(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient(cnf={**default_cnf(), 'password': 'from-mylogin'})
    candidates = PasswordCandidates()
    candidates.add_value('dsn', 'from-dsn')
    keyring_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        client_connection.keyring,
        'get_password',
        lambda domain, identifier: keyring_calls.append((domain, identifier)) or 'from-dsn',  # type: ignore[func-returns-value]
    )
    monkeypatch.setattr(client_connection, 'set_keyring_password', lambda *_args: None)

    client.connect(user='alice', host='db', port=3307, password_candidates=candidates, use_keyring=True)

    assert FakeSQLExecute.calls[-1]['password'] == 'from-dsn'
    assert keyring_calls == [('mycli.net', 'alice@db:3307:')]


def test_connect_prompts_for_cli_password_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    candidates = PasswordCandidates()
    candidates.add_value('prompt', EMPTY_PASSWORD_FLAG_SENTINEL)
    prompts: list[str] = []
    monkeypatch.setattr(
        client_connection.click,
        'prompt',
        lambda text, **_kwargs: prompts.append(text) or 'prompted-secret',  # type: ignore[func-returns-value]
    )

    client.connect(user='alice', host='db', port=3307, password_candidates=candidates)

    assert prompts == ['Enter password for alice']
    assert FakeSQLExecute.calls[-1]['password'] == 'prompted-secret'


def test_connect_saves_selected_password_to_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    candidates = PasswordCandidates()
    candidates.add_value('dsn', 'new-secret')
    set_password_calls: list[tuple[str, str, str]] = []
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(client_connection.keyring, 'get_password', lambda *_args: 'old-secret')
    monkeypatch.setattr(
        client_connection,
        'set_keyring_password',
        lambda domain, identifier, password: set_password_calls.append((domain, identifier, password)),
    )
    monkeypatch.setattr(client_connection.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))

    client.connect(user='alice', host='db', port=3307, password_candidates=candidates, use_keyring=True)

    assert set_password_calls == [('mycli.net', 'alice@db:3307:', 'new-secret')]
    assert secho_calls == [('Password from source: "dsn" saved to the system keyring at mycli.net/alice@db:3307:', {'err': True})]


def test_connect_reports_keyring_save_error(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    candidates = PasswordCandidates()
    candidates.add_value('dsn', 'new-secret')
    secho_calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(client_connection.keyring, 'get_password', lambda *_args: 'old-secret')

    def fail_set_password(*_args: Any) -> None:
        raise RuntimeError('locked')

    monkeypatch.setattr(client_connection, 'set_keyring_password', fail_set_password)
    monkeypatch.setattr(client_connection.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))

    client.connect(user='alice', host='db', port=3307, password_candidates=candidates, use_keyring=True)

    assert secho_calls == [('Password not saved to the system keyring: locked', {'err': True, 'fg': 'red'})]


def test_connect_saves_fallback_password_when_keyring_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(1045), None]
    writes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(client_connection.keyring, 'get_password', lambda *_args: None)
    monkeypatch.setattr(client_connection.click, 'prompt', lambda *_args, **_kwargs: 'new-secret')
    monkeypatch.setattr(client_connection, 'set_keyring_password', lambda *args: writes.append(args))

    client.connect(user='alice', host='db', port=3307, use_keyring=True)

    assert writes == [('mycli.net', 'alice@db:3307:', 'new-secret')]


def test_connect_does_not_rewrite_rejected_keyring_password(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(1045)]
    writes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(client_connection.keyring, 'get_password', lambda *_args: 'old-secret')
    monkeypatch.setattr(client_connection, 'set_keyring_password', lambda *args: writes.append(args))

    with pytest.raises(SystemExit):
        client.connect(user='alice', host='db', port=3307, use_keyring=True)

    assert writes == []


@pytest.mark.parametrize('reset', [False, True])
def test_connect_only_rewrites_unchanged_password_for_reset(monkeypatch: pytest.MonkeyPatch, reset: bool) -> None:
    client = DummyClient()
    candidates = PasswordCandidates()
    candidates.add_value('literal', 'secret')
    writes: list[tuple[str, str, str]] = []
    monkeypatch.setattr(client_connection.keyring, 'get_password', lambda *_args: 'secret')
    monkeypatch.setattr(client_connection, 'set_keyring_password', lambda *args: writes.append(args))

    client.connect(user='alice', host='db', port=3307, password_candidates=candidates, use_keyring=True, reset_keyring=reset)

    assert writes == ([('mycli.net', 'alice@db:3307:', 'secret')] if reset else [])


def test_connect_uses_ssh_jump_with_remote_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    tunnel_calls: list[dict[str, Any]] = []

    class FakeTunnel:
        local_socket = '/tmp/mycli-ssh.sock'
        remote_socket = '/var/run/mysqld/mysqld.sock'

        @classmethod
        def from_target(
            cls,
            ssh_jump: str,
            *,
            remote_host: str,
            remote_port: int,
            remote_socket: str | None = None,
            ssh_executable: str = 'ssh',
            ssh_config_options: str | None = None,
            ssh_cli_options: str | None = None,
            tunnel_method: Literal['auto', 'socket', 'port'] = 'auto',
        ) -> 'FakeTunnel':
            tunnel_calls.append({
                'ssh_jump': ssh_jump,
                'remote_host': remote_host,
                'remote_port': remote_port,
                'remote_socket': remote_socket,
                'ssh_executable': ssh_executable,
                'ssh_config_options': None,
                'ssh_cli_options': None,
            })
            return cls()

        def start(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    client = DummyClient(
        config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'ssh': {'ssh_executable': '/opt/bin/ssh'}, 'connection': {}}
    )

    client.connect(
        user='alice',
        host=None,
        port=None,
        socket='/var/run/mysqld/mysqld.sock',
        ssh_jump='bastion',
    )

    assert tunnel_calls == [
        {
            'ssh_jump': 'bastion',
            'remote_host': 'localhost',
            'remote_port': 3306,
            'remote_socket': '/var/run/mysqld/mysqld.sock',
            'ssh_executable': '/opt/bin/ssh',
            'ssh_config_options': None,
            'ssh_cli_options': None,
        }
    ]
    assert FakeSQLExecute.calls[-1]['host'] is None
    assert FakeSQLExecute.calls[-1]['port'] is None
    assert FakeSQLExecute.calls[-1]['socket'] == '/tmp/mycli-ssh.sock'
    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://alice@localhost?socket=%2Fvar%2Frun%2Fmysqld%2Fmysqld.sock&ssh_jump=bastion'


def test_connect_uses_ssh_jump_with_local_port(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTunnel:
        local_socket = None
        local_host = '127.0.0.1'
        local_port = 4406

        @classmethod
        def from_target(
            cls,
            _ssh_jump: str,
            *,
            remote_host: str,
            remote_port: int,
            remote_socket: str | None = None,
            ssh_executable: str = 'ssh',
            ssh_config_options: str | None = None,
            ssh_cli_options: str | None = None,
            tunnel_method: Literal['auto', 'socket', 'port'] = 'auto',
        ) -> 'FakeTunnel':
            return cls()

        def start(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    client = DummyClient()

    client.connect(user='alice', host='db.internal', port=3307, ssh_jump='bastion')

    assert FakeSQLExecute.calls[-1]['host'] == '127.0.0.1'
    assert FakeSQLExecute.calls[-1]['port'] == 4406
    assert FakeSQLExecute.calls[-1]['socket'] is None
    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://alice@db.internal:3307?ssh_jump=bastion'


def test_connect_uses_kubectl_tunnel_with_resolved_database_port(monkeypatch: pytest.MonkeyPatch) -> None:
    tunnel_calls: list[dict[str, Any]] = []
    keyring_calls: list[tuple[Any, ...]] = []

    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406

        def __init__(self, **kwargs: Any) -> None:
            tunnel_calls.append(kwargs)

        def start(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'KubectlTunnel', FakeTunnel)
    monkeypatch.setattr(
        client_connection.keyring,
        'get_password',
        lambda domain, identifier: keyring_calls.append(('get', domain, identifier)),
    )
    monkeypatch.setattr(
        client_connection,
        'set_keyring_password',
        lambda domain, identifier, password: keyring_calls.append(('set', domain, identifier, password)),
    )
    password_candidates = PasswordCandidates()
    password_candidates.add_value('literal', 'secret')
    client = DummyClient(
        config={
            'main': {
                'password_sources': ['literal'],
                'keyring_sources': ['literal'],
            },
            'connection': {},
            'kubectl': {
                'kubectl_executable': '/opt/bin/kubectl',
                'kubectl_options': '--context prod',
            },
        }
    )

    client.connect(
        user='alice',
        host='db.internal',
        port=3307,
        socket='/tmp/mysql.sock',
        use_keyring=True,
        password_candidates=password_candidates,
        kubectl_resource='service/mysql',
        kubectl_cli_options='--namespace database',
    )

    assert tunnel_calls == [
        {
            'resource': 'service/mysql',
            'remote_port': 3307,
            'kubectl_executable': '/opt/bin/kubectl',
            'kubectl_config_options': '--context prod',
            'kubectl_cli_options': '--namespace database',
        }
    ]
    assert FakeSQLExecute.calls[-1]['host'] == '127.0.0.1'
    assert FakeSQLExecute.calls[-1]['port'] == 4406
    assert FakeSQLExecute.calls[-1]['socket'] is None
    assert FakeSQLExecute.calls[-1]['password'] == 'secret'
    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://alice@db.internal:3307?kubectl_resource=service%2Fmysql'
    assert keyring_calls == []


def test_connect_kubectl_tunnel_uses_default_database_port(monkeypatch: pytest.MonkeyPatch) -> None:
    remote_ports: list[int] = []

    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406

        def __init__(self, *, remote_port: int, **_kwargs: Any) -> None:
            remote_ports.append(remote_port)

        def start(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'KubectlTunnel', FakeTunnel)
    client = DummyClient()

    client.connect(user='alice', kubectl_resource='pod/mysql-0')

    assert remote_ports == [3306]
    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://alice@localhost:3306?kubectl_resource=pod%2Fmysql-0'


def test_connect_reports_kubectl_tunnel_start_error_and_closes_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    close_calls: list[bool] = []
    secho_calls: list[tuple[str, dict[str, Any]]] = []

    class FakeTunnel:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def start(self) -> None:
            raise client_connection.KubectlTunnelError('no resource')

        def close(self) -> None:
            close_calls.append(True)

    monkeypatch.setattr(client_connection, 'KubectlTunnel', FakeTunnel)
    monkeypatch.setattr(client_connection.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))
    client = DummyClient()

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db.internal', kubectl_resource='service/mysql')

    assert excinfo.value.code == 1
    assert close_calls == [True]
    assert secho_calls == [('Error: Unable to start kubectl tunnel: no resource', {'err': True, 'fg': 'red'})]
    assert FakeSQLExecute.calls == []


def test_connect_swallows_kubectl_tunnel_cleanup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTunnel:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def start(self) -> None:
            raise OSError('no process')

        def close(self) -> None:
            raise RuntimeError('close failed')

    monkeypatch.setattr(client_connection, 'KubectlTunnel', FakeTunnel)
    client = DummyClient()

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db.internal', kubectl_resource='service/mysql')

    assert excinfo.value.code == 1


def test_connect_with_vault_password_keeps_explicit_user_in_display_dsn() -> None:
    client = DummyClient()

    client.connect(user='alice', host='db.internal', port=3307, vault_secret='database/prod')

    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://alice@db.internal:3307?vault_secret=database%2Fprod'


def test_connect_with_vault_username_omits_user_from_display_dsn() -> None:
    client = DummyClient()

    client.connect(
        user='vault-user',
        host='db.internal',
        port=3307,
        vault_secret='database/prod',
        vault_username_from_vault=True,
    )

    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://db.internal:3307?vault_secret=database%2Fprod'


def test_connect_with_ssh_jump_and_vault_username_omits_user_from_display_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeTunnel:
        local_socket = None
        local_host = '127.0.0.1'
        local_port = 4406

        @classmethod
        def from_target(
            cls,
            _ssh_jump: str,
            *,
            remote_host: str,
            remote_port: int,
            remote_socket: str | None = None,
            ssh_executable: str = 'ssh',
            ssh_config_options: str | None = None,
            ssh_cli_options: str | None = None,
            tunnel_method: Literal['auto', 'socket', 'port'] = 'auto',
        ) -> 'FakeTunnel':
            return cls()

        def start(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    client = DummyClient()

    client.connect(
        user='vault-user',
        host='db.internal',
        port=3307,
        ssh_jump='bastion',
        vault_secret='database/prod',
        vault_username_from_vault=True,
    )

    assert FakeSQLExecute.calls[-1]['display_dsn'] == ('mysql://db.internal:3307?ssh_jump=bastion&vault_secret=database%2Fprod')


def test_connect_passes_config_and_cli_ssh_options(monkeypatch: pytest.MonkeyPatch) -> None:
    tunnel_calls: list[dict[str, Any]] = []

    class FakeTunnel:
        local_socket = '/tmp/mycli-ssh.sock'

        @classmethod
        def from_target(
            cls,
            ssh_jump: str,
            *,
            remote_host: str,
            remote_port: int,
            remote_socket: str | None = None,
            ssh_executable: str = 'ssh',
            ssh_config_options: str | None = None,
            ssh_cli_options: str | None = None,
            tunnel_method: Literal['auto', 'socket', 'port'] = 'auto',
        ) -> 'FakeTunnel':
            tunnel_calls.append({
                'ssh_jump': ssh_jump,
                'ssh_config_options': ssh_config_options,
                'ssh_cli_options': ssh_cli_options,
            })
            return cls()

        def start(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    client = DummyClient(
        config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'ssh': {'ssh_options': '-o LogLevel=ERROR'}, 'connection': {}}
    )

    client.connect(host='db.internal', ssh_jump='bastion', ssh_cli_options='-o Compression=yes')

    assert tunnel_calls == [
        {
            'ssh_jump': 'bastion',
            'ssh_config_options': '-o LogLevel=ERROR',
            'ssh_cli_options': '-o Compression=yes',
        }
    ]


def test_connect_reports_ssh_jump_start_error_and_closes_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    close_calls: list[bool] = []
    secho_calls: list[tuple[str, dict[str, Any]]] = []

    class FakeTunnel:
        local_socket = '/tmp/mycli-ssh.sock'
        remote_socket = None

        @classmethod
        def from_target(
            cls,
            _ssh_jump: str,
            *,
            remote_host: str,
            remote_port: int,
            remote_socket: str | None = None,
            ssh_executable: str = 'ssh',
            ssh_config_options: str | None = None,
            ssh_cli_options: str | None = None,
            tunnel_method: Literal['auto', 'socket', 'port'] = 'auto',
        ) -> 'FakeTunnel':
            return cls()

        def start(self) -> None:
            raise client_connection.SshTunnelError('no tunnel')

        def close(self) -> None:
            close_calls.append(True)

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    monkeypatch.setattr(client_connection.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))
    client = DummyClient()

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db.internal', ssh_jump='bastion')

    assert excinfo.value.code == 1
    assert close_calls == [True]
    assert secho_calls == [('Error: Unable to start SSH tunnel: no tunnel', {'err': True, 'fg': 'red'})]
    assert FakeSQLExecute.calls == []


def test_connect_swallows_ssh_jump_cleanup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTunnel:
        local_socket = '/tmp/mycli-ssh.sock'
        remote_socket = None

        @classmethod
        def from_target(
            cls,
            _ssh_jump: str,
            *,
            remote_host: str,
            remote_port: int,
            remote_socket: str | None = None,
            ssh_executable: str = 'ssh',
            ssh_config_options: str | None = None,
            ssh_cli_options: str | None = None,
            tunnel_method: Literal['auto', 'socket', 'port'] = 'auto',
        ) -> 'FakeTunnel':
            return cls()

        def start(self) -> None:
            raise OSError('no process')

        def close(self) -> None:
            raise RuntimeError('close failed')

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    client = DummyClient()

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db.internal', ssh_jump='bastion')
    assert excinfo.value.code == 1


@pytest.mark.parametrize(
    ('verbosity', 'expected_warning', 'expected_credentials'),
    [
        (-1, False, []),
        (
            0,
            True,
            [
                (
                    'The Boundary db connection will expire at: 03:04:05 Wed 02 Jan 2030',
                    {'fg': 'white', 'bg': 'red', 'bold': True, 'err': True},
                ),
            ],
        ),
        (
            1,
            True,
            [
                (
                    'The Boundary db connection will expire at: 03:04:05 Wed 02 Jan 2030',
                    {'fg': 'white', 'bg': 'red', 'bold': True, 'err': True},
                ),
            ],
        ),
        (
            2,
            True,
            [
                (
                    'The Boundary db connection will expire at: 03:04:05 Wed 02 Jan 2030',
                    {'fg': 'white', 'bg': 'red', 'bold': True, 'err': True},
                ),
                ('Temporary username: 1234', {'err': True}),
                ('Temporary password: 5678', {'err': True}),
                ('Temporary host:     127.0.0.1', {'err': True}),
                ('Temporary port:     4406', {'err': True}),
            ],
        ),
    ],
)
def test_connect_uses_boundary_tunnel(
    monkeypatch: pytest.MonkeyPatch,
    verbosity: int,
    expected_warning: bool,
    expected_credentials: list[tuple[str, dict[str, bool]]],
) -> None:
    tunnel_calls: list[dict[str, Any]] = []
    warning_calls: list[bool] = []
    secho_calls: list[tuple[str, dict[str, Any]]] = []

    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406
        username = '1234'
        password = '5678'
        expiry = '03:04:05 Wed 02 Jan 2030'

        def __init__(
            self,
            *,
            target_id: str,
            boundary_executable: str,
            address: str | None,
            auth_method_id: str | None,
            boundary_options: str | None,
            boundary_test_command: str | None,
            boundary_auth_command: str | None,
        ) -> None:
            tunnel_calls.append({
                'target_id': target_id,
                'boundary_executable': boundary_executable,
                'address': address,
                'auth_method_id': auth_method_id,
                'boundary_options': boundary_options,
                'boundary_test_command': boundary_test_command,
                'boundary_auth_command': boundary_auth_command,
            })

        def start(self, *, show_expiration_warning: bool) -> None:
            warning_calls.append(show_expiration_warning)

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'BoundaryTunnel', FakeTunnel)
    monkeypatch.setattr(client_connection.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'boundary': {
                'boundary_executable': '/opt/bin/boundary',
                'address': 'https://boundary.example.com',
                'auth_method_id': 'ampw_123',
                'boundary_options': '-token env://BOUNDARY_TOKEN',
                'boundary_test_command': 'boundary authenticate status',
                'boundary_auth_command': 'boundary authenticate password',
            },
            'connection': {},
        },
        verbosity=verbosity,
    )

    client.connect(
        user='alice',
        host='db.internal',
        port=3307,
        socket='/tmp/mysql.sock',
        boundary_target_id='ttcp_123',
    )

    assert tunnel_calls == [
        {
            'target_id': 'ttcp_123',
            'boundary_executable': '/opt/bin/boundary',
            'address': 'https://boundary.example.com',
            'auth_method_id': 'ampw_123',
            'boundary_options': '-token env://BOUNDARY_TOKEN',
            'boundary_test_command': 'boundary authenticate status',
            'boundary_auth_command': 'boundary authenticate password',
        }
    ]
    assert warning_calls == [expected_warning]
    assert secho_calls == expected_credentials
    assert FakeSQLExecute.calls[-1]['host'] == '127.0.0.1'
    assert FakeSQLExecute.calls[-1]['port'] == 4406
    assert FakeSQLExecute.calls[-1]['socket'] is None
    assert FakeSQLExecute.calls[-1]['password'] == '5678'
    assert FakeSQLExecute.calls[-1]['display_dsn'] == 'mysql://db.internal?boundary_id=ttcp_123'
    assert client.selected_password is not None
    assert client.selected_password.source == 'boundary'


@pytest.mark.parametrize(
    ('password_sources', 'expected_source', 'expected_password'),
    [
        (['dsn', 'boundary'], 'dsn', 'dsn-secret'),
        (['boundary', 'dsn'], 'boundary', '5678'),
        (['dsn'], 'dsn', 'dsn-secret'),
    ],
)
def test_connect_boundary_tunnel_respects_password_source_precedence(
    monkeypatch: pytest.MonkeyPatch,
    password_sources: list[str],
    expected_source: str,
    expected_password: str,
) -> None:
    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406
        username = '1234'
        password = '5678'
        expiry = '03:04:05 Wed 02 Jan 2030'

        def __init__(
            self,
            *,
            target_id: str,
            boundary_executable: str,
            address: str | None,
            auth_method_id: str | None,
            boundary_options: str | None,
            boundary_test_command: str | None,
            boundary_auth_command: str | None,
        ) -> None:
            pass

        def start(self, *, show_expiration_warning: bool) -> None:
            pass

        def close(self) -> None:
            pass

    candidates = PasswordCandidates()
    candidates.add_value('dsn', 'dsn-secret')
    monkeypatch.setattr(client_connection, 'BoundaryTunnel', FakeTunnel)
    client = DummyClient(
        config={'main': {'password_sources': password_sources}, 'connection': {}},
        verbosity=-1,
    )

    client.connect(
        host='db.internal',
        password_candidates=candidates,
        boundary_target_id='ttcp_123',
    )

    assert FakeSQLExecute.calls[-1]['user'] == '1234'
    assert FakeSQLExecute.calls[-1]['password'] == expected_password
    assert client.selected_password is not None
    assert client.selected_password.source == expected_source


def test_connect_boundary_tunnel_uses_default_config(monkeypatch: pytest.MonkeyPatch) -> None:
    tunnel_calls: list[tuple[str, str | None, str | None, str | None, str | None, str | None]] = []
    warning_calls: list[bool] = []

    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406
        username = '1234'
        password = '5678'
        expiry = '03:04:05 Wed 02 Jan 2030'

        def __init__(
            self,
            *,
            target_id: str,
            boundary_executable: str,
            address: str | None,
            auth_method_id: str | None,
            boundary_options: str | None,
            boundary_test_command: str | None,
            boundary_auth_command: str | None,
        ) -> None:
            tunnel_calls.append((
                boundary_executable,
                address,
                auth_method_id,
                boundary_options,
                boundary_test_command,
                boundary_auth_command,
            ))

        def start(self, *, show_expiration_warning: bool) -> None:
            warning_calls.append(show_expiration_warning)

        def close(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'BoundaryTunnel', FakeTunnel)
    client = DummyClient()

    client.connect(host='db.internal', boundary_target_id='ttcp_123')

    assert tunnel_calls == [('boundary', None, None, None, None, None)]
    assert warning_calls == [True]


def test_connect_boundary_tunnel_disables_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    get_password_calls: list[tuple[str, str]] = []

    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406
        username = '1234'
        password = '5678'

        def __init__(
            self,
            *,
            target_id: str,
            boundary_executable: str,
            address: str | None,
            auth_method_id: str | None,
            boundary_options: str | None,
            boundary_test_command: str | None,
            boundary_auth_command: str | None,
        ) -> None:
            pass

        def start(self, *, show_expiration_warning: bool) -> None:
            pass

        def close(self) -> None:
            pass

    def fake_get_password(domain: str, identifier: str) -> None:
        get_password_calls.append((domain, identifier))
        return None

    monkeypatch.setattr(client_connection, 'BoundaryTunnel', FakeTunnel)
    monkeypatch.setattr(client_connection.keyring, 'get_password', fake_get_password)
    client = DummyClient(verbosity=-1)

    client.connect(user='alice', host='db.internal', port=3307, use_keyring=True, boundary_target_id='ttcp_123')

    assert get_password_calls == []
    assert FakeSQLExecute.calls[-1]['password'] == '5678'
    assert client.selected_password is not None
    assert client.selected_password.source == 'boundary'


def test_connect_reports_boundary_tunnel_start_error_and_closes_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    close_calls: list[bool] = []
    secho_calls: list[tuple[str, dict[str, Any]]] = []

    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406
        username = '1234'
        password = '5678'

        def __init__(
            self,
            *,
            target_id: str,
            boundary_executable: str,
            address: str | None,
            auth_method_id: str | None,
            boundary_options: str | None,
            boundary_test_command: str | None,
            boundary_auth_command: str | None,
        ) -> None:
            pass

        def start(self, *, show_expiration_warning: bool) -> None:
            raise client_connection.BoundaryTunnelError('no tunnel')

        def close(self) -> None:
            close_calls.append(True)

    monkeypatch.setattr(client_connection, 'BoundaryTunnel', FakeTunnel)
    monkeypatch.setattr(client_connection.click, 'secho', lambda message, **kwargs: secho_calls.append((message, kwargs)))
    client = DummyClient()

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db.internal', boundary_target_id='ttcp_123')

    assert excinfo.value.code == 1
    assert close_calls == [True]
    assert secho_calls == [('Error: Unable to start Boundary tunnel: no tunnel', {'err': True, 'fg': 'red'})]
    assert FakeSQLExecute.calls == []


def test_connect_swallows_boundary_tunnel_cleanup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTunnel:
        local_host = '127.0.0.1'
        local_port = 4406
        username = '1234'
        password = '5678'

        def __init__(
            self,
            *,
            target_id: str,
            boundary_executable: str,
            address: str | None,
            auth_method_id: str | None,
            boundary_options: str | None,
            boundary_test_command: str | None,
            boundary_auth_command: str | None,
        ) -> None:
            pass

        def start(self, *, show_expiration_warning: bool) -> None:
            raise OSError('no process')

        def close(self) -> None:
            raise RuntimeError('close failed')

    monkeypatch.setattr(client_connection, 'BoundaryTunnel', FakeTunnel)
    client = DummyClient()

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db.internal', boundary_target_id='ttcp_123')
    assert excinfo.value.code == 1


def test_connect_retries_without_ssl_for_auto_handshake_error() -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(client_connection.HANDSHAKE_ERROR), None]

    client.connect(host='db', port=3307, ssl={'mode': 'auto', 'ca': '/ca.pem'})

    assert len(FakeSQLExecute.calls) == 2
    assert FakeSQLExecute.calls[0]['ssl'] == {'mode': 'auto', 'ca': '/ca.pem'}
    assert FakeSQLExecute.calls[1]['ssl'] is None


@pytest.mark.parametrize('verify_default', ['True', 'False'])
def test_connect_does_not_retry_without_ssl_when_server_is_verified(verify_default: str) -> None:
    client = DummyClient(config={'connection': {'default_ssl_verify_server_cert': verify_default}})
    FakeSQLExecute.effects = [op_error(client_connection.HANDSHAKE_ERROR), None]

    ssl_arg: dict[str, Any] = {'mode': 'auto'}
    if verify_default == 'False':
        ssl_arg['check_hostname'] = True
    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db', port=3307, ssl=ssl_arg)

    assert excinfo.value.code == 1
    assert [call['ssl'] for call in FakeSQLExecute.calls] == [{'mode': 'auto', 'check_hostname': True}]


@pytest.mark.parametrize(('mode', 'verify_on_socket'), [('auto', False), ('on', True)])
def test_connect_verifies_server_on_default_socket_only_when_ssl_is_required(
    monkeypatch: pytest.MonkeyPatch, mode: str, verify_on_socket: bool
) -> None:
    # Windows has no getpwuid
    monkeypatch.setattr(client_connection, 'getpwuid', lambda uid: SimpleNamespace(pw_name='socket-owner'), raising=False)
    client = DummyClient(config_without_package_defaults={'connection': {'default_socket': '/default/mysql.sock'}})
    FakeSQLExecute.effects = [op_error(2003, 'no socket'), None]

    client.connect(user='alice', port=None, ssl={'mode': mode, 'check_hostname': True})

    assert [(call['socket'], call['ssl']['check_hostname']) for call in FakeSQLExecute.calls] == [
        ('/default/mysql.sock', verify_on_socket),
        (None, True),
    ]


def test_connect_verifies_server_on_ssh_tunnel_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    tunnel = SimpleNamespace(local_socket='/tmp/mycli-ssh.sock', start=lambda: None, close=lambda: None)
    monkeypatch.setattr(client_connection.SshTunnel, 'from_target', lambda *_args, **_kwargs: tunnel)
    client = DummyClient()

    client.connect(host='db', port=3307, ssh_jump='bastion', ssl={'mode': 'auto', 'check_hostname': True})

    assert FakeSQLExecute.calls[-1]['socket'] == '/tmp/mycli-ssh.sock'
    assert FakeSQLExecute.calls[-1]['ssl'] == {'mode': 'auto', 'check_hostname': True}


def test_connect_adds_default_ssl_ca_path() -> None:
    client = DummyClient(config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'connection': {'default_ssl_ca_path': '/ca/path'}})

    client.connect(host='db', port=3307, ssl={'mode': 'on'})

    assert FakeSQLExecute.calls[-1]['ssl'] == {'mode': 'on', 'capath': '/ca/path'}


def test_connect_expands_tilde_in_default_ssl_ca_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HOME', '/home/alice')
    client = DummyClient(config={'main': {'password_sources': KNOWN_PASSWORD_SOURCES}, 'connection': {'default_ssl_ca_path': '~/certs'}})

    client.connect(host='db', port=3307, ssl={'mode': 'on'})

    assert FakeSQLExecute.calls[-1]['ssl'] == {'mode': 'on', 'capath': '/home/alice/certs'}


def test_connect_applies_documented_ssl_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('HOME', '/home/alice')
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {
                'default_ssl_ca': '~/certs/ca.pem',
                'default_ssl_capath': '~/certs',
                'default_ssl_ca_path': '/legacy/capath',
                'default_ssl_cert': '~/certs/client.pem',
                'default_ssl_key': '~/certs/client.key',
                'default_ssl_cipher': 'AES128-SHA',
                'default_ssl_verify_server_cert': 'True',
            },
        }
    )

    # Omitting check_hostname lets default_ssl_verify_server_cert apply.
    client.connect(host='db', port=3307, ssl={'mode': 'on'})

    assert FakeSQLExecute.calls[-1]['ssl'] == {
        'mode': 'on',
        'ca': '/home/alice/certs/ca.pem',
        'capath': '/home/alice/certs',
        'cert': '/home/alice/certs/client.pem',
        'key': '/home/alice/certs/client.key',
        'cipher': 'AES128-SHA',
        'check_hostname': True,
    }


def test_connect_prefers_explicit_ssl_over_documented_defaults() -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {
                'default_ssl_ca': '/default/ca.pem',
                'default_ssl_capath': '/default/certs',
                'default_ssl_cert': '/default/client.pem',
                'default_ssl_key': '/default/client.key',
                'default_ssl_cipher': 'DEFAULT-CIPHER',
                'default_ssl_verify_server_cert': 'False',
            },
        }
    )

    client.connect(
        host='db',
        port=3307,
        ssl={
            'mode': 'on',
            'ca': '/explicit/ca.pem',
            'capath': '/explicit/certs',
            'check_hostname': True,
        },
    )

    assert FakeSQLExecute.calls[-1]['ssl'] == {
        'mode': 'on',
        'ca': '/explicit/ca.pem',
        'capath': '/explicit/certs',
        'cert': '/default/client.pem',
        'key': '/default/client.key',
        'cipher': 'DEFAULT-CIPHER',
        'check_hostname': True,
    }


def test_connect_does_not_apply_ssl_defaults_when_ssl_is_disabled() -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {
                'default_ssl_ca': '/certs/ca.pem',
                'default_ssl_ca_path': '/legacy/capath',
                'default_ssl_cert': '/certs/client.pem',
                'default_ssl_key': '/certs/client.key',
                'default_ssl_cipher': 'AES128-SHA',
                'default_ssl_verify_server_cert': 'True',
            },
        }
    )

    client.connect(host='db', port=3307)

    assert FakeSQLExecute.calls[-1]['ssl'] == {}


def test_connect_rejects_unknown_default_ssl_verify_server_cert() -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {'default_ssl_verify_server_cert': 'yes'},
        }
    )

    with pytest.raises(SystemExit):
        client.connect(host='db', port=3307, ssl={'mode': 'on'})

    assert FakeSQLExecute.calls == []
    assert client.echo_calls[-1][0][0] == 'Error: Invalid config option: default_ssl_verify_server_cert must be a boolean.'

    # an explicit --ssl-verify-server-cert wins, and without SSL there is nothing to verify
    client.connect(host='db', port=3307, ssl={'mode': 'on', 'check_hostname': True})
    client.connect(host='db', port=3307)
    assert [call['ssl'] for call in FakeSQLExecute.calls] == [{'mode': 'on', 'check_hostname': True}, {}]


def test_connect_ignores_blank_ssl_defaults() -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {
                'default_ssl_ca': '',
                'default_ssl_capath': '   ',
                'default_ssl_cert': '',
                'default_ssl_key': '',
                'default_ssl_cipher': '',
                'default_ssl_verify_server_cert': 'False',
                'default_ssl_ca_path': '/legacy/capath',
            },
        }
    )

    client.connect(host='db', port=3307, ssl={'mode': 'auto', 'check_hostname': False})

    assert FakeSQLExecute.calls[-1]['ssl'] == {'mode': 'auto', 'capath': '/legacy/capath', 'check_hostname': False}


@pytest.mark.parametrize('default_verify', ['True', 'yes'])
def test_connect_allows_explicit_check_hostname_false_to_override_config_default(default_verify: str) -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {'default_ssl_verify_server_cert': default_verify},
        }
    )

    client.connect(host='db', port=3307, ssl={'mode': 'on', 'check_hostname': False})

    assert FakeSQLExecute.calls[-1]['ssl'] == {'mode': 'on', 'check_hostname': False}


def test_connect_treats_blank_default_ssl_verify_server_cert_as_false() -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': KNOWN_PASSWORD_SOURCES},
            'connection': {
                'default_ssl_ca': '/ca.pem',
                'default_ssl_verify_server_cert': '',
            },
        }
    )

    client.connect(host='db', port=3307, ssl={'mode': 'on'})

    assert FakeSQLExecute.calls[-1]['ssl'] == {'mode': 'on', 'ca': '/ca.pem', 'check_hostname': False}


def test_connect_exits_when_ssl_retry_also_fails() -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [
        op_error(client_connection.HANDSHAKE_ERROR, 'first'),
        op_error(client_connection.HANDSHAKE_ERROR, 'second'),
    ]

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db', port=3307, ssl={'mode': 'auto'})

    assert excinfo.value.code == 1
    assert len(FakeSQLExecute.calls) == 2


def test_connect_prompts_and_retries_after_access_denied_without_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(client_connection.ACCESS_DENIED_ERROR), None]
    prompts: list[str] = []
    monkeypatch.setattr(
        client_connection.click,
        'prompt',
        lambda text, **_kwargs: prompts.append(text) or 'new-secret',  # type: ignore[func-returns-value]
    )

    client.connect(user='alice', host='db', port=3307)

    assert prompts == ['Enter password for alice']
    assert [call['password'] for call in FakeSQLExecute.calls] == [None, 'new-secret']


def test_connect_does_not_prompt_after_access_denied_when_fallback_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = DummyClient(
        config={
            'main': {'password_sources': [source for source in KNOWN_PASSWORD_SOURCES if source != 'fallback']},
            'connection': {},
        }
    )
    FakeSQLExecute.effects = [op_error(client_connection.ACCESS_DENIED_ERROR)]
    prompts: list[str] = []
    monkeypatch.setattr(
        client_connection.click,
        'prompt',
        lambda text, **_kwargs: prompts.append(text) or 'new-secret',  # type: ignore[func-returns-value]
    )

    with pytest.raises(SystemExit) as excinfo:
        client.connect(user='alice', host='db', port=3307)

    assert excinfo.value.code == 1
    assert prompts == []
    assert [call['password'] for call in FakeSQLExecute.calls] == [None]


def test_connect_exits_when_password_retry_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [
        op_error(client_connection.ACCESS_DENIED_ERROR, 'first'),
        op_error(client_connection.ACCESS_DENIED_ERROR, 'second'),
    ]
    monkeypatch.setattr(client_connection.click, 'prompt', lambda *_args, **_kwargs: 'new-secret')

    with pytest.raises(SystemExit) as excinfo:
        client.connect(user='alice', host='db', port=3307)

    assert excinfo.value.code == 1
    assert [call['password'] for call in FakeSQLExecute.calls] == [None, 'new-secret']


def test_connect_exits_when_password_retry_still_has_no_password(monkeypatch: pytest.MonkeyPatch) -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [
        op_error(client_connection.ACCESS_DENIED_ERROR, 'first'),
        op_error(client_connection.ACCESS_DENIED_ERROR, 'second'),
    ]
    monkeypatch.setattr(client_connection.click, 'prompt', lambda *_args, **_kwargs: None)

    with pytest.raises(SystemExit) as excinfo:
        client.connect(user='alice', host='db', port=3307)

    assert excinfo.value.code == 1
    assert [call['password'] for call in FakeSQLExecute.calls] == [None, None]


def test_connect_reports_expired_password_login_error() -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(MUST_CHANGE_PASSWORD_LOGIN, 'expired')]

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db', port=3307)

    assert excinfo.value.code == 1
    assert any('password has expired' in call[0][0] for call in client.echo_calls)


def test_connect_sets_sandbox_mode_when_sql_execute_enters_sandbox() -> None:
    client = DummyClient()
    FakeSQLExecute.sandbox_mode_value = True

    client.connect(host='db', port=3307)

    assert client.sandbox_mode is True
    assert any('password has expired' in call[0][0] for call in client.echo_calls)


@pytest.mark.parametrize(
    ('code', 'message'),
    (
        (
            client_connection.CR_SERVER_LOST,
            'Connection to server lost. If this error persists',
        ),
        (9999, 'other failure'),
    ),
)
def test_connect_exits_for_server_lost_and_other_operational_errors(code: int, message: str) -> None:
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(code, 'other failure')]

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db', port=3307)

    assert excinfo.value.code == 1
    assert any(message in call[0][0] for call in client.echo_calls)


def test_connect_reports_socket_owner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    socket_path = tmp_path / 'mysql.sock'
    socket_path.write_text('', encoding='utf-8')
    client = DummyClient()
    monkeypatch.setattr(client_connection, 'getpwuid', lambda uid: SimpleNamespace(pw_name='socket-owner'))

    client.connect(user='alice', socket=str(socket_path), port=None)

    assert any(f'Connecting to socket {socket_path}, owned by user socket-owner' in call[0][0] for call in client.echo_calls)
    assert len(FakeSQLExecute.calls) == 1


def test_connect_falls_back_to_tcp_after_socket_connection_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    socket_path = tmp_path / 'mysql.sock'
    socket_path.write_text('', encoding='utf-8')
    client = DummyClient(config_without_package_defaults={'connection': {'default_socket': str(socket_path)}})
    FakeSQLExecute.effects = [op_error(2002, 'no socket'), None]
    monkeypatch.setattr(client_connection, 'getpwuid', lambda uid: SimpleNamespace(pw_name='socket-owner'))

    client.connect(user='alice', port=None)

    assert any('Retrying over TCP/IP' in call[0][0] for call in client.echo_calls)
    assert all(call[1].get('err') for call in client.echo_calls)
    assert len(FakeSQLExecute.calls) == 2
    assert FakeSQLExecute.calls[0]['socket'] == str(socket_path)
    assert FakeSQLExecute.calls[1]['socket'] is None
    assert FakeSQLExecute.calls[1]['host'] == 'localhost'
    assert FakeSQLExecute.calls[1]['port'] == 3306


@pytest.mark.parametrize('value', ['False', 'off', 'no'])
def test_connect_does_not_fall_back_to_tcp_when_disabled(value: str) -> None:
    client = DummyClient(
        config={'connection': {'tcp_fallback': value}},
        config_without_package_defaults={'connection': {'default_socket': '/default/mysql.sock'}},
    )
    FakeSQLExecute.effects = [op_error(2003, 'no socket'), None]

    with pytest.raises(SystemExit) as excinfo:
        client.connect(user='alice', port=None)

    assert excinfo.value.code == 1
    assert [call['socket'] for call in FakeSQLExecute.calls] == ['/default/mysql.sock']
    assert not any('Retrying over TCP/IP' in call[0][0] for call in client.echo_calls)
    assert any('no socket' in call[0][0] for call in client.echo_calls)


@pytest.mark.parametrize('value', ['True', '', 'maybe'])
def test_connect_falls_back_to_tcp_when_enabled_or_invalid(value: str) -> None:
    client = DummyClient(
        config={'connection': {'tcp_fallback': value}},
        config_without_package_defaults={'connection': {'default_socket': '/default/mysql.sock'}},
    )
    FakeSQLExecute.effects = [op_error(2003, 'no socket'), None]

    client.connect(user='alice', port=None)

    assert [call['socket'] for call in FakeSQLExecute.calls] == ['/default/mysql.sock', None]


@pytest.mark.parametrize('port', [None, 3307])
def test_connect_does_not_fall_back_to_tcp_when_the_socket_was_given(port: int | None) -> None:
    client = DummyClient(config_without_package_defaults={'connection': {'default_socket': '/default/mysql.sock'}})
    FakeSQLExecute.effects = [op_error(2003, 'no socket'), None]

    with pytest.raises(SystemExit) as excinfo:
        client.connect(user='alice', socket='/missing/mysql.sock', port=port)

    assert excinfo.value.code == 1
    assert len(FakeSQLExecute.calls) == 1
    assert FakeSQLExecute.calls[0]['socket'] == '/missing/mysql.sock'
    assert not any('Retrying over TCP/IP' in call[0][0] for call in client.echo_calls)
    assert any('no socket' in call[0][0] for call in client.echo_calls)


def test_connect_does_not_fall_back_to_local_tcp_with_ssh_jump(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTunnel:
        local_socket = '/tmp/mycli-ssh.sock'

        @classmethod
        def from_target(cls, ssh_jump: str, **kwargs: Any) -> 'FakeTunnel':
            return cls()

        def start(self) -> None:
            pass

    monkeypatch.setattr(client_connection, 'SshTunnel', FakeTunnel)
    client = DummyClient(config_without_package_defaults={'connection': {'default_socket': '/remote/mysql.sock'}})
    FakeSQLExecute.effects = [op_error(2003, 'no socket'), None]

    with pytest.raises(SystemExit) as excinfo:
        client.connect(user='alice', port=None, ssh_jump='bastion')

    assert excinfo.value.code == 1
    assert len(FakeSQLExecute.calls) == 1
    assert not any('Retrying over TCP/IP' in call[0][0] for call in client.echo_calls)
    assert any('no socket' in call[0][0] for call in client.echo_calls)


def test_connect_reports_unknown_socket_owner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    socket_path = tmp_path / 'mysql.sock'
    socket_path.write_text('', encoding='utf-8')
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(9999, 'bad socket')]

    def fail_getpwuid(uid: int) -> Any:
        raise KeyError(uid)

    monkeypatch.setattr(client_connection, 'getpwuid', fail_getpwuid)

    with pytest.raises(SystemExit):
        client.connect(socket=str(socket_path), port=None)

    assert any(f'Connecting to socket {socket_path}, owned by user <unknown>' in call[0][0] for call in client.echo_calls)


def test_connect_exits_for_unhandled_socket_connection_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    socket_path = tmp_path / 'mysql.sock'
    socket_path.write_text('', encoding='utf-8')
    client = DummyClient()
    FakeSQLExecute.effects = [op_error(9999, 'bad socket')]
    monkeypatch.setattr(client_connection, 'getpwuid', lambda uid: SimpleNamespace(pw_name='socket-owner'))

    with pytest.raises(SystemExit) as excinfo:
        client.connect(socket=str(socket_path), port=None)

    assert excinfo.value.code == 1


def test_connect_exits_for_invalid_port() -> None:
    client = DummyClient()

    class BadPort:
        def __init__(self) -> None:
            self.truth_values = iter([True, False, False, True])

        def __bool__(self) -> bool:
            return next(self.truth_values)

        def __int__(self) -> int:
            raise ValueError

        def __str__(self) -> str:
            return 'not-a-port'

    with pytest.raises(SystemExit) as excinfo:
        client.connect(host='db', port=cast(Any, BadPort()))

    assert excinfo.value.code == 1
    assert client.echo_calls == [(("Error: Invalid port number: 'not-a-port'.",), {'err': True, 'fg': 'red'})]


class FakeConn:
    def __init__(self, ping_effects: list[Any]) -> None:
        self.ping_effects = ping_effects
        self.select_db_calls: list[str] = []

    def ping(self, reconnect: bool = False) -> None:
        effect = self.ping_effects.pop(0)
        if isinstance(effect, BaseException):
            raise effect

    def select_db(self, dbname: str) -> None:
        self.select_db_calls.append(dbname)


class FakeReconnectSQLExecute:
    def __init__(self, conn: FakeConn, *, connection_id: int = 1, dbname: str = 'db') -> None:
        self.conn = conn
        self.connection_id = connection_id
        self.next_connection_id = connection_id + 1
        self.dbname = dbname
        self.connect_calls = 0

    def reset_connection_id(self) -> None:
        self.connection_id = self.next_connection_id

    def connect(self) -> None:
        self.connect_calls += 1


def test_reconnect_returns_true_when_ping_succeeds() -> None:
    client = DummyClient()
    client.sql_execute = FakeReconnectSQLExecute(FakeConn([None]))

    assert client.reconnect() is True
    assert client.echo_calls == [(('Already connected.',), {'fg': 'yellow'})]


def test_reconnect_reports_session_reset_when_connection_id_changes() -> None:
    client = DummyClient()
    conn = FakeConn([pymysql.err.Error('stale'), None])
    client.sql_execute = FakeReconnectSQLExecute(conn, connection_id=10, dbname='')

    assert client.reconnect(database='newdb') is True
    assert any(call[0] == ('Any session state was reset.',) for call in client.echo_calls)


def test_reconnect_creates_new_connection_after_ping_reconnect_fails() -> None:
    client = DummyClient()
    conn = FakeConn([pymysql.err.Error('stale'), pymysql.err.Error('still stale')])
    client.sql_execute = FakeReconnectSQLExecute(conn)

    assert client.reconnect() is True
    assert client.sql_execute.connect_calls == 1
    assert any(call[0] == ('New connection created successfully.',) for call in client.echo_calls)


def test_reconnect_returns_false_when_new_connection_fails() -> None:
    client = DummyClient()
    conn = FakeConn([pymysql.err.Error('stale'), pymysql.err.Error('still stale')])
    sql_execute = FakeReconnectSQLExecute(conn)

    def fail_connect() -> None:
        raise pymysql.OperationalError(2003, 'no route')

    sql_execute.connect = fail_connect  # type: ignore[method-assign]
    client.sql_execute = sql_execute

    assert client.reconnect() is False
    assert any('no route' in call[0][0] for call in client.echo_calls)
