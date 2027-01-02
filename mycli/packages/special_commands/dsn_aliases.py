from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mycli.config import read_config_file, str_to_bool
from mycli.constants import DEFAULT_CHARSET, DEFAULT_PROMPT, KNOWN_DSN_QUERY_PARAMS
from mycli.packages.utils.dsn_utils import INVALID_DSN_ALIAS_ERROR, is_valid_dsn_alias, merge_shared_dsns

if TYPE_CHECKING:
    from mycli.client import MyCli

DSN_SUBCOMMANDS = {'help', 'list', 'show', 'save', 'edit', 'delete'}
MISSING = object()

SSL_QUERY_PARAMS = {
    'ssl_ca': 'ca',
    'ssl_capath': 'capath',
    'ssl_cert': 'cert',
    'ssl_cipher': 'cipher',
    'ssl_key': 'key',
    'ssl_verify_server_cert': 'check_hostname',
    'tls_version': 'tls_version',
}


def _config_bool(value: Any) -> bool:
    try:
        return str_to_bool(value)
    except (TypeError, ValueError):
        return False


def _query_value(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def _is_unset_query_value(value: Any, *, false_means_set: bool = False) -> bool:
    # Compare False by identity: 0 == False, but keepalive_ticks=0 is a real setting.
    return value is None or value == '' or (not false_means_set and value is False)


class DsnAliases:
    section_name: str = 'alias_dsn'

    usage = """
DSN aliases are a way to save frequently used connections
with a short alias.  You can manage them by editing ~/.myclirc
directly or by using this command.

The only way to include a password in a DSN alias is by editing
~/.myclirc directly.

Examples:

    # Show a DSN for the current connection
    mysql> /dsn show
    mysql://mycli@localhost/mysql

    # Include non-default connection settings
    mysql> /dsn show --more
    mysql://mycli@localhost/mysql?prompt=%5Cd%3E%5C_

    # Save a DSN alias based on the current connection
    # The password will not be saved!
    mysql> /dsn save rocks

    # Include non-default connection settings in the saved DSN
    # The password will still not be saved!
    mysql> /dsn save --more rocks

    # List all persisted DSN aliases, some of which might have been
    # saved with --more
    mysql> /dsn list
    ┌───────┬──────────────────────────────────────────────────┐
    │ Alias │ DSN                                              │
    ├───────┼──────────────────────────────────────────────────┤
    │ rocks │ mysql://mycli@localhost/mysql?prompt=%5Cd%3E%5C_ │
    └───────┴──────────────────────────────────────────────────┘

    # Edit a DSN saved alias in an external editor.
    mysql> /dsn edit rocks

    # Delete a DSN alias.
    mysql> /dsn delete rocks
"""

    # Class-level variable, for convenience to use as a singleton.
    instance: DsnAliases

    def __init__(self, config: Any, mycli: MyCli | None = None, config_file: str | None = None) -> None:
        self.config = config
        self.mycli = mycli
        self.config_file = config_file

    @classmethod
    def from_config(
        cls,
        config: Any,
        mycli: MyCli | None = None,
        config_file: str | None = None,
        shared_dsns_file: str | None = None,
    ) -> DsnAliases:
        aliases = cls(config, mycli, config_file)
        merge_shared_dsns(config, shared_dsns_file)
        return aliases

    def _config_for_write(self) -> Any:
        if self.config_file is None:
            return self.config

        config = read_config_file(self.config_file, preserve_quotes=True)
        if config is None:
            raise OSError(f"Unable to read config file '{os.path.expanduser(self.config_file)}'.")
        return config

    def _set_alias(self, config: Any, alias: str, dsn: str) -> None:
        if self.section_name not in config:
            config[self.section_name] = {}
        config[self.section_name][alias] = dsn

    def _query_param_defaults(self) -> dict[str, Any]:
        if self.mycli is None:
            return {}

        main_config = self.config.get('main', {})
        connection_config = self.config.get('connection', {})
        vault_config = self.config.get('vault', {})
        return {
            'character_set': connection_config.get('default_character_set') or DEFAULT_CHARSET,
            'keepalive_ticks': self.mycli.default_keepalive_ticks,
            'prompt': main_config.get('prompt') or DEFAULT_PROMPT,
            'socket': connection_config.get('default_socket') or '',
            'ssl_ca': connection_config.get('default_ssl_ca') or '',
            'ssl_capath': connection_config.get('default_ssl_capath') or connection_config.get('default_ssl_ca_path') or '',
            'ssl_cert': connection_config.get('default_ssl_cert') or '',
            'ssl_cipher': connection_config.get('default_ssl_cipher') or '',
            'ssl_key': connection_config.get('default_ssl_key') or '',
            'ssl_mode': self.mycli.default_ssl_mode,
            'ssl_verify_server_cert': _config_bool(connection_config.get('default_ssl_verify_server_cert')),
            'vault_address': vault_config.get('address') or '',
            'vault_mount': vault_config.get('default_mount') or '',
            'vault_password_field': vault_config.get('default_password_field') or 'password',
            'vault_username_field': vault_config.get('default_username_field') or 'username',
        }

    def dsn_more(self, dsn: str) -> str:
        if self.mycli is None or self.mycli.sql_execute is None:
            return dsn

        parsed = urlsplit(dsn)
        query_params: dict[str, Any] = {
            key: value for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key in KNOWN_DSN_QUERY_PARAMS
        }
        sql_execute = self.mycli.sql_execute
        query_params.update({
            'character_set': sql_execute.character_set,
            'keepalive_ticks': self.mycli.keepalive_ticks,
            'prompt': self.mycli.prompt_format,
            # Not in sql_execute.ssl, which is empty when the mode is off.
            'ssl_mode': self.mycli.requested_ssl_mode,
        })
        ssl = sql_execute.ssl or {}
        query_params.update({query_param: ssl.get(ssl_key) for query_param, ssl_key in SSL_QUERY_PARAMS.items()})
        # Auto mode over a local socket turns check_hostname off without the user asking.
        if getattr(sql_execute, 'socket', None) and ssl.get('mode') == 'auto' and query_params.get('ssl_verify_server_cert') is False:
            query_params['ssl_verify_server_cert'] = None

        defaults = self._query_param_defaults()
        more_params = [
            (key, _query_value(query_params[key]))
            for key in sorted(KNOWN_DSN_QUERY_PARAMS)
            if not _is_unset_query_value(query_params.get(key), false_means_set=key == 'ssl_verify_server_cert')
            and _query_value(query_params[key]) != _query_value(defaults.get(key, ''))
        ]
        return urlunsplit(parsed._replace(query=urlencode(more_params)))

    def list(self) -> list[str]:
        return [alias for alias in self.config.get(self.section_name, {}) if is_valid_dsn_alias(alias)]

    def get(self, alias: str) -> str | None:
        if not is_valid_dsn_alias(alias):
            return None
        return self.config.get(self.section_name, {}).get(alias, None)

    def save(self, alias: str, dsn: str) -> str:
        if not is_valid_dsn_alias(alias):
            return INVALID_DSN_ALIAS_ERROR

        config = self._config_for_write()
        config.encoding = 'utf-8'
        section_existed = self.section_name in config
        previous_dsn = config.get(self.section_name, {}).get(alias, MISSING)
        self._set_alias(config, alias, dsn)
        try:
            config.write()
        except Exception:
            if previous_dsn is MISSING:
                del config[self.section_name][alias]
                if not section_existed:
                    del config[self.section_name]
            else:
                config[self.section_name][alias] = previous_dsn
            raise

        if config is not self.config:
            self._set_alias(self.config, alias, dsn)
        return f'Saved: {alias}'

    def delete(self, alias: str) -> str:
        if not is_valid_dsn_alias(alias):
            return INVALID_DSN_ALIAS_ERROR
        try:
            self.config[self.section_name][alias]
        except KeyError:
            return f'Not Found: {alias}'

        config = self._config_for_write()
        if alias in config.get(self.section_name, {}):
            dsn = config[self.section_name][alias]
            del config[self.section_name][alias]
            try:
                config.write()
            except Exception:
                config[self.section_name][alias] = dsn
                raise

        if config is not self.config:
            del self.config[self.section_name][alias]
        return f'Deleted: {alias}'
