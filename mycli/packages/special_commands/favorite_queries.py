from __future__ import annotations

from collections.abc import Mapping
import logging
import os
import re
from typing import IO, Any

from configobj import ConfigObjError
from jinja2 import meta, nodes
from jinja2.sandbox import SandboxedEnvironment

from mycli.config import TripleQuotedConfigValue, log, read_config_file, read_config_files
from mycli.packages.utils.terminator import EXPANDED, EXPLORER

logger = logging.getLogger(__name__)

MISSING = object()
FAVORITE_SUBCOMMANDS = ('help', 'list', 'reload', 'run', 'eval', 'save', 'edit', 'delete')
FAVORITE_COMMAND_HELP = '''
Favorite Queries are a way to save frequently used queries
with a short name.
Examples:

    # Save a new favorite query.
    > /favorite save simple SELECT * FROM abc WHERE a IS NOT NULL;

    # When multi-line mode is on, pressing Return twice is needed to save.
    # This supports multi-statement favorites.

    # List all favorite queries.
    > /favorite list
    ╒═══════════╤══════════════════════════════════════════════════╕
    │ Name      │ Query                                            │
    ╞═══════════╪══════════════════════════════════════════════════╡
    │ simple    │ SELECT * FROM abc WHERE a IS NOT NULL            │
    │ find_user │ SELECT * FROM users WHERE name = '{{ kv.name }}' │
    ╘═══════════╧══════════════════════════════════════════════════╛

    # Run a favorite query.
    > /favorite run simple
    ╒════════╤════════╕
    │ a      │ b      │
    ╞════════╪════════╡
    │ 日本語 │ 日本語 │
    ╘════════╧════════╛

    # Run a favorite query containing {{ kv.name }} in the template.
    > /favorite run find_user --name=henry
    > /favorite run find_user --name henry

    # Run a favorite query containing positional parameter $1 in the
    # template.
    > /favorite run find_user henry

    # Use -- to disambiguate positional parameters such as $1, especially
    # if the positional value starts with a dash.
    > /favorite run query --key=value -- positional-value
    > /favorite run query -- --positional-value-which-looks-like-a-flag--

    # Expand a favorite query into the command-line buffer without running it.
    > /favorite eval find_user --name=henry

    # Edit a favorite query in an external editor.
    > /favorite edit simple

    # Delete a favorite query.
    > /favorite delete simple
    simple: Deleted.

    # Reload favorite queries from the configuration files.
    > /favorite reload

    See also the alternative interface /f, /fs, /fd.'''

favorite_query_template_environment = SandboxedEnvironment(autoescape=False)
favorite_query_variable_pattern = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')


class FavoriteQueryReloadError(Exception):
    pass


def analyze_favorite_query_template(query: str) -> tuple[set[str], bool]:
    """Return statically referenced keys and whether ``kv`` is used dynamically."""
    parsed_template = favorite_query_template_environment.parse(query)
    if 'kv' not in meta.find_undeclared_variables(parsed_template):
        return set(), False

    keys: set[str] = set()
    called_attributes: set[int] = set()
    accessed_names: set[int] = set()
    dynamic_access = False
    for call in parsed_template.find_all(nodes.Call):
        called = call.node
        if isinstance(called, nodes.Getattr) and isinstance(called.node, nodes.Name) and called.node.name == 'kv':
            called_attributes.add(id(called))
            accessed_names.add(id(called.node))
            if called.attr == 'get' and call.args:
                key = call.args[0]
                if isinstance(key, nodes.Const) and isinstance(key.value, str):
                    keys.add(key.value)
                else:
                    dynamic_access = True
            else:
                dynamic_access = True

    for attribute in parsed_template.find_all(nodes.Getattr):
        if isinstance(attribute.node, nodes.Name) and attribute.node.name == 'kv':
            accessed_names.add(id(attribute.node))
            if id(attribute) not in called_attributes:
                keys.add(attribute.attr)

    for item in parsed_template.find_all(nodes.Getitem):
        if isinstance(item.node, nodes.Name) and item.node.name == 'kv':
            accessed_names.add(id(item.node))
            key = item.arg
            if isinstance(key, nodes.Const) and isinstance(key.value, str):
                keys.add(key.value)
            else:
                dynamic_access = True

    if any(name.name == 'kv' and id(name) not in accessed_names for name in parsed_template.find_all(nodes.Name)):
        dynamic_access = True

    return keys, dynamic_access


def find_favorite_query_template_keys(query: str) -> set[str]:
    """Return statically referenced keys from the template's ``kv`` dictionary."""
    keys, _dynamic_access = analyze_favorite_query_template(query)
    return keys


class FavoriteQueries:
    section_name: str = "favorite_queries"

    usage = """
Favorite Queries are a way to save frequently used queries
with a short name.
Examples:

    # Save a new favorite query.
    > /fs simple SELECT * FROM abc WHERE a IS NOT NULL;

    # When multi-line mode is on, pressing Return twice is needed to save.
    # This supports multi-statement favorites.

    # List all favorite queries.
    > /f
    ╒═══════════╤══════════════════════════════════════════════════╕
    │ Name      │ Query                                            │
    ╞═══════════╪══════════════════════════════════════════════════╡
    │ simple    │ SELECT * FROM abc WHERE a IS NOT NULL            │
    │ find_user │ SELECT * FROM users WHERE name = '{{ kv.name }}' │
    ╘═══════════╧══════════════════════════════════════════════════╛

    # Run a favorite query.
    > /f simple
    ╒════════╤════════╕
    │ a      │ b      │
    ╞════════╪════════╡
    │ 日本語 │ 日本語 │
    ╘════════╧════════╛

    # Run a favorite query containing {{ kv.name }} in the template.
    > /f find_user --name=henry
    > /f find_user --name henry

    # Run a favorite query containing positional parameter $1 in the
    # template.
    > /f find_user henry

    # Use -- to disambiguate positional parameters such as $1, especially
    # if the positional value starts with a dash.
    > /f query --key=value -- positional-value
    > /f query -- --positional-value-which-looks-like-a-flag--

    # Delete a favorite query.
    > /fd simple
    simple: Deleted.

    See also the alternative interface /favorite.
"""

    # Class-level variable, for convenience to use as a singleton.
    instance: FavoriteQueries

    def __init__(
        self,
        config: Any,
        config_file: str | None = None,
        shared_favorites_file: str | None = None,
        system_config_files: list[str | IO[str]] | None = None,
    ) -> None:
        self.config = config
        self.config_file = config_file
        self.shared_favorites_file = shared_favorites_file
        self.system_config_files = list(system_config_files or [])

    @classmethod
    def from_config(
        cls,
        config: Any,
        config_file: str | None = None,
        shared_favorites_file: str | None = None,
        system_config_files: list[str | IO[str]] | None = None,
    ) -> FavoriteQueries:
        if not shared_favorites_file:
            return cls(config, config_file, system_config_files=system_config_files)

        shared_favorites_file = os.path.expanduser(shared_favorites_file)
        if not os.path.isabs(shared_favorites_file):
            log(
                logger,
                logging.WARNING,
                f"Shared favorites file path must be absolute: '{shared_favorites_file}'.",
            )
            return cls(config, config_file, system_config_files=system_config_files)

        favorites = cls(config, config_file, shared_favorites_file, system_config_files)

        if not os.path.isfile(shared_favorites_file):
            log(
                logger,
                logging.WARNING,
                f"Unable to read shared favorites file '{shared_favorites_file}'.",
            )
            return favorites

        shared_config = read_config_file(shared_favorites_file)
        if shared_config is None:
            return favorites

        configured_queries = config.get(cls.section_name, {})
        shared_queries = shared_config.get(cls.section_name, {})
        config[cls.section_name] = {}
        config[cls.section_name].update(shared_queries)
        config[cls.section_name].update(configured_queries)
        return favorites

    def _reload_queries(self, path: str, description: str) -> dict[str, str]:
        expanded_path = os.path.expanduser(path)
        if not os.path.isfile(expanded_path):
            raise FavoriteQueryReloadError(f"unable to read {description} file '{expanded_path}'")
        try:
            config = read_config_file(expanded_path, raise_errors=True)
        except (ConfigObjError, OSError, UnicodeError) as exc:
            raise FavoriteQueryReloadError(
                f"unable to read {description} file '{expanded_path}': {exc}",
            ) from exc

        assert config is not None
        configured_queries = config.get(self.section_name, {})
        if not isinstance(configured_queries, Mapping) or any(
            not isinstance(name, str) or not isinstance(query, str) for name, query in configured_queries.items()
        ):
            raise FavoriteQueryReloadError(
                f"invalid [{self.section_name}] section in {description} file '{expanded_path}'",
            )
        return dict(configured_queries)

    def reload(self) -> None:
        if self.config_file is None:
            raise FavoriteQueryReloadError('no user configuration file is configured')

        user_queries = self._reload_queries(self.config_file, 'user configuration')
        system_config = read_config_files(self.system_config_files, ignore_package_defaults=True)
        system_queries = system_config.get(self.section_name, {})
        if not isinstance(system_queries, Mapping) or any(
            not isinstance(name, str) or not isinstance(query, str) for name, query in system_queries.items()
        ):
            raise FavoriteQueryReloadError(f'invalid [{self.section_name}] section in system configuration files')
        queries: dict[str, str] = {}
        if self.shared_favorites_file is not None:
            try:
                queries.update(self._reload_queries(self.shared_favorites_file, 'shared favorites'))
            except FavoriteQueryReloadError as exc:
                log(logger, logging.WARNING, str(exc))
        queries.update(system_queries)
        queries.update(user_queries)
        self.config[self.section_name] = queries

    def _clean_query(self, query: str | None) -> str | None:
        if not query:
            return query

        query = query.lstrip(' \t\n\r')
        query = query.rstrip(' \t\n\r')
        query = query.removesuffix(';')
        query = query.removesuffix(EXPANDED.text)
        query = query.removesuffix(EXPLORER.text)
        query = query.rstrip(' \t\n\r')
        return query

    def _config_for_write(self) -> Any:
        if self.config_file is None:
            return self.config

        config = read_config_file(self.config_file, preserve_quotes=True)
        if config is None:
            raise OSError(f"Unable to read config file '{os.path.expanduser(self.config_file)}'.")
        return config

    def check_config_file(self) -> None:
        """Raise ``OSError`` if queries can't be saved to the config file."""
        self._config_for_write()

    def _set_query(self, config: Any, name: str, query: str) -> None:
        if self.section_name not in config:
            config[self.section_name] = {}
        config[self.section_name][name] = query

    def list(self) -> list[str]:
        return list(self.config.get(self.section_name, {}))

    def get(self, name) -> str | None:
        return self._clean_query(self.config.get(self.section_name, {}).get(name, None))

    def save(self, name: str, query: str) -> None:
        config = self._config_for_write()
        query = self._clean_query(query) or ''
        config.encoding = "utf-8"
        section_existed = self.section_name in config
        previous_query = config.get(self.section_name, {}).get(name, MISSING)
        self._set_query(config, name, TripleQuotedConfigValue(query))
        try:
            config.write()
        except Exception:
            if previous_query is MISSING:
                del config[self.section_name][name]
                if not section_existed:
                    del config[self.section_name]
            else:
                config[self.section_name][name] = previous_query
            raise

        if config is not self.config:
            self._set_query(self.config, name, query)

    def delete(self, name: str) -> str:
        try:
            self.config[self.section_name][name]
        except KeyError:
            return f'{name}: Not Found.'

        config = self._config_for_write()
        if name in config.get(self.section_name, {}):
            query = config[self.section_name][name]
            del config[self.section_name][name]
            try:
                config.write()
            except Exception:
                config[self.section_name][name] = query
                raise

        if config is not self.config:
            del self.config[self.section_name][name]
        return f'{name}: Deleted.'
