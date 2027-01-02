from __future__ import annotations

import os
import sys
import traceback
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote as urlquote

import click
import keyring
import pymysql
from pymysql.constants.CR import CR_SERVER_LOST
from pymysql.constants.ER import ACCESS_DENIED_ERROR, HANDSHAKE_ERROR, MUST_CHANGE_PASSWORD_LOGIN

from mycli.compat import WIN
from mycli.config import str_to_bool
from mycli.constants import (
    DEFAULT_CHARSET,
    DEFAULT_HOST,
    DEFAULT_PORT,
    EMPTY_PASSWORD_FLAG_SENTINEL,
)
from mycli.packages.credentials.password_sources import PasswordCandidates
from mycli.packages.execution.sql_execute import SQLExecute
from mycli.packages.integrations.boundary.boundary_tunnel import BoundaryTunnel, BoundaryTunnelError
from mycli.packages.integrations.kubernetes.kubectl_tunnel import KubectlTunnel, KubectlTunnelError
from mycli.packages.integrations.openssh.ssh_tunnel import SshTunnel, SshTunnelError
from mycli.packages.special_commands.special_command_utils import format_connection_dsn
from mycli.packages.utils.keyring_utils import set_keyring_password
from mycli.packages.utils.path_utils import guess_socket_location

try:
    from pwd import getpwuid
except ImportError:
    pass


class ClientConnectionMixin:
    if TYPE_CHECKING:
        mylogin_cnf: Any
        config: Any
        config_without_package_defaults: Any
        keepalive_ticks: int | None
        sandbox_mode: bool
        verbosity: int
        sql_execute: Any
        logger: Any
        boundary_tunnel: BoundaryTunnel | None
        kubectl_tunnel: KubectlTunnel | None

        def read_mylogin_cnf(self, cnf: Any) -> dict[str, Any]: ...
        def echo(self, *args: Any, **kwargs: Any) -> None: ...

    def connect(
        self,
        database: str | None = "",
        user: str | None = "",
        password_candidates: PasswordCandidates | None = None,
        host: str | None = "",
        port: str | int | None = "",
        socket: str | None = "",
        character_set: str | None = "",
        local_infile: bool | None = None,
        ssl: dict[str, Any] | None = None,
        init_command: str | None = "",
        unbuffered: bool | None = None,
        use_keyring: bool | None = None,
        reset_keyring: bool | None = None,
        keepalive_ticks: int | None = None,
        ssh_jump: str | None = None,
        ssh_cli_options: str | None = None,
        kubectl_resource: str | None = None,
        kubectl_cli_options: str | None = None,
        vault_address: str | None = None,
        vault_mount: str | None = None,
        vault_secret: str | None = None,
        vault_password_field: str | None = None,
        vault_username_field: str | None = None,
        vault_username_from_vault: bool = False,
        boundary_target_id: str | None = None,
    ) -> None:
        mylogin_cnf: dict[str, Any] = self.read_mylogin_cnf(self.mylogin_cnf)
        # Fall back to .mylogin.cnf values only if user did not specify a value.
        user = user or mylogin_cnf["user"] or os.getenv("USER")
        host = host or mylogin_cnf["host"]
        port = port or mylogin_cnf["port"]
        ssl_config: dict[str, Any] = ssl or {}
        user_connection_config = self.config_without_package_defaults.get('connection', {})
        self.keepalive_ticks = keepalive_ticks
        self.ssh_tunnel = None
        self.kubectl_tunnel = None
        self.selected_password = None
        self.boundary_tunnel = None

        socket_was_given = bool(socket)
        try:
            tcp_fallback = self.config['connection'].as_bool('tcp_fallback')
        except (KeyError, ValueError):
            tcp_fallback = True

        int_port = port and int(port)
        if not int_port:
            int_port = DEFAULT_PORT
            if not host or host == DEFAULT_HOST:
                socket = socket or user_connection_config.get("default_socket") or mylogin_cnf["socket"] or guess_socket_location()

        if self.config.get('main', {}).get('password_sources'):
            password_source_precedence = self.config.get('main').as_list('password_sources')
        else:
            password_source_precedence = ['prompt']

        if self.config.get('main', {}).get('keyring_sources'):
            keyring_sources = self.config.get('main').as_list('keyring_sources')
        else:
            keyring_sources = []

        if ssh_jump:
            remote_host = host or DEFAULT_HOST
            remote_port = int_port or DEFAULT_PORT
            remote_socket = socket or None
            ssh_executable = self.config.get('ssh', {}).get('ssh_executable', 'ssh') or 'ssh'
            ssh_config_options = self.config.get('ssh', {}).get('ssh_options')
            tunnel_method: Literal['auto', 'socket', 'port'] = self.config.get('ssh', {}).get('tunnel_method', 'auto').lower() or 'auto'
            try:
                self.ssh_tunnel = SshTunnel.from_target(
                    ssh_jump,
                    remote_host=remote_host,
                    remote_port=int(remote_port),
                    remote_socket=remote_socket,
                    ssh_executable=ssh_executable,
                    ssh_config_options=ssh_config_options,
                    ssh_cli_options=ssh_cli_options,
                    tunnel_method=tunnel_method,
                )
                self.ssh_tunnel.start()
            except (OSError, ValueError, SshTunnelError) as exc:
                click.secho(f'Error: Unable to start SSH tunnel: {exc}', err=True, fg='red')
                try:
                    if self.ssh_tunnel:
                        self.ssh_tunnel.close()
                except Exception:
                    pass
                sys.exit(1)
        elif kubectl_resource:
            use_keyring = False
            kubectl_executable = self.config.get('kubectl', {}).get('kubectl_executable', 'kubectl') or 'kubectl'
            kubectl_config_options = self.config.get('kubectl', {}).get('kubectl_options') or None
            try:
                self.kubectl_tunnel = KubectlTunnel(
                    resource=kubectl_resource,
                    remote_port=int(int_port),
                    kubectl_executable=kubectl_executable,
                    kubectl_config_options=kubectl_config_options,
                    kubectl_cli_options=kubectl_cli_options,
                )
                self.kubectl_tunnel.start()
                socket = None
            except (OSError, ValueError, KubectlTunnelError) as exc:
                click.secho(f'Error: Unable to start kubectl tunnel: {exc}', err=True, fg='red')
                try:
                    if self.kubectl_tunnel:
                        self.kubectl_tunnel.close()
                except Exception:
                    pass
                sys.exit(1)
        elif boundary_target_id:
            use_keyring = False
            boundary_executable = self.config.get('boundary', {}).get('boundary_executable', 'boundary') or 'boundary'
            boundary_address = self.config.get('boundary', {}).get('address') or None
            boundary_auth_method_id = self.config.get('boundary', {}).get('auth_method_id') or None
            boundary_options = self.config.get('boundary', {}).get('boundary_options') or None
            boundary_test_command = self.config.get('boundary', {}).get('boundary_test_command') or None
            boundary_auth_command = self.config.get('boundary', {}).get('boundary_auth_command') or None
            try:
                self.boundary_tunnel = BoundaryTunnel(
                    target_id=boundary_target_id,
                    boundary_executable=boundary_executable,
                    address=boundary_address,
                    auth_method_id=boundary_auth_method_id,
                    boundary_options=boundary_options,
                    boundary_test_command=boundary_test_command,
                    boundary_auth_command=boundary_auth_command,
                )
                self.boundary_tunnel.start(show_expiration_warning=self.verbosity >= 0)
                if self.verbosity >= 0:
                    click.secho(
                        f'The Boundary db connection will expire at: {self.boundary_tunnel.expiry}',
                        fg='white',
                        bg='red',
                        bold=True,
                        err=True,
                    )
                if self.verbosity >= 2:
                    click.secho(f'Temporary username: {self.boundary_tunnel.username}', err=True)
                    click.secho(f'Temporary password: {self.boundary_tunnel.password}', err=True)
                    click.secho(f'Temporary host:     {self.boundary_tunnel.local_host}', err=True)
                    click.secho(f'Temporary port:     {self.boundary_tunnel.local_port}', err=True)
                socket = None
            except (OSError, BoundaryTunnelError) as exc:
                click.secho(f'Error: Unable to start Boundary tunnel: {exc}', err=True, fg='red')
                try:
                    if self.boundary_tunnel:
                        self.boundary_tunnel.close()
                except Exception:
                    pass
                sys.exit(1)

        if password_candidates is None:
            password_candidates = PasswordCandidates()
        if self.boundary_tunnel:
            password_candidates.add_value('boundary', self.boundary_tunnel.password)

        if not character_set:
            if 'main' in self.config_without_package_defaults and 'default_character_set' in self.config_without_package_defaults['main']:
                # migration with notice added with mycli 2.0.0 in 2026-07
                # todo: entirely remove support for default_character_set in [main]
                click.secho(
                    'Mycli 2.0 migration: automatically moving default_character_set from [main] to [connection] in ~/.myclirc .',
                    err=True,
                    fg='red',
                )
                character_set = self.config_without_package_defaults['main']['default_character_set']

                self.config_without_package_defaults.encoding = 'utf-8'
                if 'connection' not in self.config_without_package_defaults:
                    self.config_without_package_defaults['connection'] = {}
                if self.config_without_package_defaults['connection'].get('default_character_set', None) in (None, ''):
                    self.config_without_package_defaults['connection']['default_character_set'] = character_set
                else:
                    character_set = self.config_without_package_defaults["connection"].get("default_character_set")
                    click.secho(
                        f'But connection.default_character_set already existed, with the value: "{character_set}".',
                        err=True,
                        fg='red',
                    )
                del self.config_without_package_defaults['main']['default_character_set']
                self.config_without_package_defaults.write()

            if not character_set and 'default_character_set' in self.config['connection']:
                character_set = self.config['connection']['default_character_set']
        if not character_set:
            character_set = DEFAULT_CHARSET

        # Favor whichever local_infile option is set.
        use_local_infile = False
        if local_infile is not None:
            use_local_infile = local_infile
        else:
            default_local_infile = user_connection_config.get('default_local_infile')
            if default_local_infile not in (None, ''):
                try:
                    use_local_infile = str_to_bool(default_local_infile)
                except (TypeError, ValueError):
                    self.echo('Error: Invalid config option: default_local_infile must be a boolean.', err=True, fg='red')
                    sys.exit(1)

        # Documented [connection] defaults apply when that option was not passed.
        # An explicit value already in ssl_config wins. Skip this when SSL is
        # off so a configured CA cannot turn a cleartext connection into SSL.
        connection = self.config.get('connection', {})
        if ssl is not None and ssl_config.get('mode') != 'off':
            for config_key, ssl_key in (
                ('default_ssl_ca', 'ca'),
                ('default_ssl_capath', 'capath'),
                ('default_ssl_cert', 'cert'),
                ('default_ssl_key', 'key'),
            ):
                if ssl_config.get(ssl_key):
                    continue
                value = connection.get(config_key)
                if not isinstance(value, str) or not value.strip():
                    continue
                ssl_config[ssl_key] = os.path.expanduser(value)
            if not ssl_config.get('cipher'):
                cipher = connection.get('default_ssl_cipher')
                if isinstance(cipher, str) and cipher.strip():
                    ssl_config['cipher'] = cipher
            # Apply config default only when neither CLI nor DSN set check_hostname.
            if ssl_config.get('check_hostname') is None and 'default_ssl_verify_server_cert' in connection:
                verify_server = connection['default_ssl_verify_server_cert']
                if verify_server in (None, ''):
                    ssl_config['check_hostname'] = False
                else:
                    try:
                        ssl_config['check_hostname'] = str_to_bool(verify_server)
                    except (TypeError, ValueError):
                        self.echo('Error: Invalid config option: default_ssl_verify_server_cert must be a boolean.', err=True, fg='red')
                        sys.exit(1)
            # Legacy key. default_ssl_capath above wins when both are set.
            if 'default_ssl_ca_path' in connection and not ssl_config.get('capath'):
                legacy_ca_path = connection['default_ssl_ca_path']
                ssl_config['capath'] = os.path.expanduser(legacy_ca_path) if isinstance(legacy_ca_path, str) and legacy_ca_path else False

        # prune lone check_hostname=False
        if not any(v for v in ssl_config.values()):
            ssl_config = {}

        ssh_tunnel_field = urlquote(ssh_jump or '')
        if ssh_tunnel_field:
            ssh_tunnel_field = ':' + ssh_tunnel_field
        keyring_identifier = f'{user}@{host}:{"" if socket else int_port}:{socket or ""}{ssh_tunnel_field}'
        keyring_domain = 'mycli.net'
        keyring_retrieved_cleanly = False

        password_candidates.add_value('login_path', mylogin_cnf['password'])
        if use_keyring and not reset_keyring:
            password_candidates.add_loader('keyring', lambda: keyring.get_password(keyring_domain, keyring_identifier))

        self.selected_password = password_candidates.resolve(password_source_precedence)
        passwd = self.selected_password.value if self.selected_password is not None else None
        keyring_retrieved_cleanly = self.selected_password is not None and self.selected_password.source == 'keyring'

        # prompt for password if requested by user
        if passwd == EMPTY_PASSWORD_FLAG_SENTINEL:
            passwd = click.prompt(f"Enter password for {user}", hide_input=True, show_default=False, default='', type=str, err=True)

        # should not fail, but will help the typechecker
        assert not isinstance(passwd, int)

        display_dsn = None
        display_dsn_user = None if vault_username_from_vault else user
        if self.ssh_tunnel:
            display_dsn = format_connection_dsn(
                user=display_dsn_user,
                host=remote_host,
                port=remote_port,
                socket=remote_socket,
                database=database,
                character_set=character_set,
                ssh_jump=ssh_jump,
                vault_address=vault_address,
                vault_mount=vault_mount,
                vault_secret=vault_secret,
                vault_password_field=vault_password_field,
                vault_username_field=vault_username_field,
            )
        elif self.kubectl_tunnel:
            display_dsn = format_connection_dsn(
                user=display_dsn_user,
                host=host,
                port=int_port,
                socket=None,
                database=database,
                character_set=character_set,
                kubectl_resource=kubectl_resource,
                vault_address=vault_address,
                vault_mount=vault_mount,
                vault_secret=vault_secret,
                vault_password_field=vault_password_field,
                vault_username_field=vault_username_field,
            )
        elif self.boundary_tunnel:
            display_dsn = format_connection_dsn(
                user=None,
                host=host,
                port=None,
                socket=None,
                database=database,
                character_set=character_set,
                boundary_id=boundary_target_id,
            )
        elif vault_secret:
            display_dsn = format_connection_dsn(
                user=display_dsn_user,
                host=host,
                port=int_port,
                socket=socket,
                database=database,
                character_set=character_set,
                ssh_jump=ssh_jump,
                vault_address=vault_address,
                vault_mount=vault_mount,
                vault_secret=vault_secret,
                vault_password_field=vault_password_field,
                vault_username_field=vault_username_field,
            )

        connection_info: dict[str, Any] = {
            'database': database,
            'user': user,
            'password': passwd,
            'character_set': character_set,
            'local_infile': use_local_infile,
            'ssl': ssl_config,
            'init_command': init_command,
            'unbuffered': unbuffered,
            'display_dsn': display_dsn,
        }
        if self.ssh_tunnel and self.ssh_tunnel.local_socket:
            connection_info['host'] = None
            connection_info['port'] = None
            connection_info['socket'] = self.ssh_tunnel.local_socket
        elif self.ssh_tunnel:
            connection_info['host'] = self.ssh_tunnel.local_host
            connection_info['port'] = self.ssh_tunnel.local_port
            connection_info['socket'] = None
        elif self.kubectl_tunnel:
            connection_info['host'] = self.kubectl_tunnel.local_host
            connection_info['port'] = self.kubectl_tunnel.local_port
            connection_info['socket'] = None
        elif self.boundary_tunnel:
            connection_info['user'] = self.boundary_tunnel.username
            connection_info['host'] = self.boundary_tunnel.local_host
            connection_info['port'] = self.boundary_tunnel.local_port
            connection_info['socket'] = None
        else:
            connection_info['host'] = host
            connection_info['port'] = int_port
            connection_info['socket'] = socket
            # Auto mode doesn't need SSL over a local socket, so don't verify the server there.
            if socket and ssl_config.get('mode') == 'auto' and ssl_config.get('check_hostname'):
                connection_info['ssl'] = {**ssl_config, 'check_hostname': False}

        def _update_keyring(
            password: str | None,
            password_source: str | None,
            keyring_retrieved_cleanly: bool,
        ):
            if not password:
                return
            if password_source not in keyring_sources:
                return
            if reset_keyring or (use_keyring and not keyring_retrieved_cleanly):
                try:
                    saved_pw = keyring.get_password(keyring_domain, keyring_identifier)
                    if password != saved_pw or reset_keyring:
                        set_keyring_password(keyring_domain, keyring_identifier, password)
                        click.secho(
                            f'Password from source: "{password_source}" '
                            f'saved to the system keyring at {keyring_domain}/{keyring_identifier}',
                            err=True,
                        )
                except Exception as e:
                    click.secho(f'Password not saved to the system keyring: {e}', err=True, fg='red')

        def _connect(
            retry_ssl: bool = False,
            retry_password: bool = False,
            keyring_save_eligible: bool = True,
            keyring_retrieved_cleanly: bool = False,
        ) -> None:
            try:
                if keyring_save_eligible:
                    _update_keyring(
                        connection_info["password"],
                        self.selected_password.source if self.selected_password else None,
                        keyring_retrieved_cleanly=keyring_retrieved_cleanly,
                    )
                self.sql_execute = SQLExecute(**connection_info)
            except pymysql.OperationalError as e1:
                if e1.args[0] == HANDSHAKE_ERROR and ssl is not None and ssl.get("mode", None) == "auto":
                    # if we already tried and failed to connect without SSL, raise the error
                    if retry_ssl:
                        raise e1
                    # cleartext would skip the server verification that the user asked for
                    if (connection_info["ssl"] or {}).get("check_hostname"):
                        raise e1
                    # disable SSL and try to connect again
                    connection_info["ssl"] = None
                    _connect(
                        retry_ssl=True, keyring_retrieved_cleanly=keyring_retrieved_cleanly, keyring_save_eligible=keyring_save_eligible
                    )
                elif e1.args[0] == ACCESS_DENIED_ERROR and connection_info["password"] is None and 'fallback' in password_source_precedence:
                    # if we already tried and failed to connect with a new password, raise the error
                    if retry_password:
                        raise e1
                    password_candidates.add_loader(
                        'fallback',
                        lambda: click.prompt(
                            f"Enter password for {user}", hide_input=True, show_default=False, default='', type=str, err=True
                        ),
                    )
                    self.selected_password = password_candidates.resolve(['fallback'])
                    connection_info["password"] = self.selected_password.value if self.selected_password else None
                    keyring_retrieved_cleanly = False
                    _connect(
                        retry_password=True,
                        keyring_retrieved_cleanly=keyring_retrieved_cleanly,
                        keyring_save_eligible=keyring_save_eligible,
                    )
                elif e1.args[0] == MUST_CHANGE_PASSWORD_LOGIN:
                    self.echo(
                        "Your password has expired and the server rejected the connection.",
                        err=True,
                        fg='red',
                    )
                    raise e1
                elif e1.args[0] == CR_SERVER_LOST:
                    self.echo(
                        (
                            "Connection to server lost. If this error persists, it may be a mismatch between the server and "
                            "client SSL configuration. To troubleshoot the issue, try --ssl-mode=off or --ssl-mode=on."
                        ),
                        err=True,
                        fg='red',
                    )
                    raise e1
                else:
                    raise e1

        try:
            if not WIN and socket:
                try:
                    socket_owner = getpwuid(os.stat(socket).st_uid).pw_name
                except KeyError:
                    socket_owner = '<unknown>'
                except FileNotFoundError:
                    socket_owner = '<unknown>'
                self.echo(f"Connecting to socket {socket}, owned by user {socket_owner}", err=True)
                try:
                    _connect(keyring_retrieved_cleanly=keyring_retrieved_cleanly)
                except pymysql.OperationalError as e:
                    # These are "Can't open socket" and 2x "Can't connect"
                    # Like the vendor client, don't replace a socket that the user asked for.
                    # With an SSH tunnel, localhost is not the server that the user asked for.
                    if tcp_fallback and not socket_was_given and not self.ssh_tunnel and e.args[0] in (2001, 2002, 2003):
                        self.logger.debug("Database connection failed: %r.", e)
                        self.logger.error("traceback: %r", traceback.format_exc())
                        self.logger.debug("Retrying over TCP/IP")
                        self.echo(f"Failed to connect to local MySQL server through socket '{socket}':", err=True)
                        self.echo(str(e), err=True)
                        self.echo("Retrying over TCP/IP", err=True)

                        # Else fall back to TCP/IP localhost
                        connection_info['socket'] = None
                        connection_info['host'] = DEFAULT_HOST
                        connection_info['ssl'] = ssl_config
                        # todo should reload the keyring identifier here instead of invalidating
                        _connect(keyring_save_eligible=False)
                    else:
                        raise e
            else:
                host = host or DEFAULT_HOST
                port = port or DEFAULT_PORT
                # could try loading the keyring again here instead of assuming nothing important changed

                # Bad ports give particularly daft error messages
                try:
                    port = int(port)
                except ValueError:
                    self.echo(f"Error: Invalid port number: '{port}'.", err=True, fg="red")
                    sys.exit(1)

                _connect(keyring_retrieved_cleanly=keyring_retrieved_cleanly)

            # Check if SQLExecute detected sandbox mode during connection
            if self.sql_execute and self.sql_execute.sandbox_mode:
                self.sandbox_mode = True
                self.echo(
                    "Your password has expired. Use ALTER USER or SET PASSWSORD to set a new password, or quit.",
                    err=True,
                    fg='yellow',
                )
        except Exception as e:  # Connecting to a database could fail.
            self.logger.debug("Database connection failed: %r.", e)
            self.logger.error("traceback: %r", traceback.format_exc())
            self.echo(str(e), err=True, fg="red")
            sys.exit(1)

    def reconnect(self, database: str = "") -> bool:
        """
        Attempt to reconnect to the server. Return True if successful,
        False if unsuccessful.

        The "database" argument is used only to improve messages.
        """
        assert self.sql_execute is not None
        assert self.sql_execute.conn is not None

        # First pass with ping() and minimal feedback levels.  This definitely works as
        # expected, and is a good idea especially when "connect" was used as a synonym
        # for "use".  Note that the default behavior of ping() changed in PyMySQL 1.2.x:
        # it no longer reconnects.
        try:
            self.sql_execute.conn.ping()
            if not database:
                self.echo("Already connected.", fg="yellow")
            return True
        except pymysql.err.Error:
            pass

        # Second pass with sql_execute.connect() should always work, and always resets
        # session state.
        try:
            self.logger.debug("Creating new connection")
            self.echo("Creating new connection...", fg="yellow")
            self.sql_execute.connect()
            self.logger.debug("New connection created successfully.")
            self.echo("New connection created successfully.", fg="yellow")
            self.echo("Any session state was reset.", fg="red")
            return True
        except pymysql.OperationalError as e:
            self.logger.debug("Reconnect failed. e: %r", e)
            self.echo(str(e), err=True, fg="red")
            return False
