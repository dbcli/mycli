import builtins
from collections.abc import Iterator
import importlib
import importlib.util
import sys
from types import ModuleType
from typing import Any, cast

import pytest

from mycli.constants import DOCS_URL, ISSUES_URL
from mycli.packages.special_commands import main as special_commands_main
from mycli.packages.sql_result.sql_result import SQLResult


@pytest.fixture
def restore_commands() -> Iterator[None]:
    original_commands = special_commands_main.COMMANDS.copy()
    original_case_sensitive_commands = special_commands_main.CASE_SENSITIVE_COMMANDS.copy()
    original_case_insensitive_commands = special_commands_main.CASE_INSENSITIVE_COMMANDS.copy()
    try:
        yield
    finally:
        special_commands_main.COMMANDS.clear()
        special_commands_main.COMMANDS.update(original_commands)
        special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
        special_commands_main.CASE_SENSITIVE_COMMANDS.update(original_case_sensitive_commands)
        special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()
        special_commands_main.CASE_INSENSITIVE_COMMANDS.update(original_case_insensitive_commands)


class FakeHelpCursor:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, object]] = []
        self.description: list[tuple[str, object | None]] | None = None
        self.rowcount = 0

    def execute(self, query: str, params: object) -> None:
        self.calls.append((query, params))
        response = self._responses.pop(0)
        self.description = response['description']
        self.rowcount = response['rowcount']


def load_isolated_special_commands_main(module_name: str) -> ModuleType:
    assert special_commands_main.__file__ is not None
    spec = importlib.util.spec_from_file_location(module_name, special_commands_main.__file__)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


@pytest.mark.parametrize(
    ('sql', 'expected'),
    [
        ('help select', ('help', special_commands_main.CommandVerbosity.NORMAL, 'select')),
        (r'/llm+ prompt', (r'/llm', special_commands_main.CommandVerbosity.VERBOSE, 'prompt')),
        (r'/llm- prompt', (r'/llm', special_commands_main.CommandVerbosity.SUCCINCT, 'prompt')),
        ('help   spaced   ', ('help', special_commands_main.CommandVerbosity.NORMAL, 'spaced')),
    ],
)
def test_parse_special_command(sql: str, expected: tuple[str, special_commands_main.CommandVerbosity, str]) -> None:
    assert special_commands_main.parse_special_command(sql) == expected


def test_is_special_command() -> None:
    assert special_commands_main.is_special_command('help') is True
    assert special_commands_main.is_special_command('HELP select') is True
    assert special_commands_main.is_special_command('select 1') is False


def test_register_special_command_adds_primary_and_alias_entries(restore_commands: None) -> None:
    def handler() -> None:
        return None

    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        handler,
        'Demo',
        'demo',
        'Description',
        aliases=[special_commands_main.SpecialCommandAlias(r'\d', case_sensitive=False)],
        completion_snippet='Manage demos.',
    )

    assert special_commands_main.COMMANDS['demo'] == special_commands_main.SpecialCommand(
        handler,
        'Demo',
        'demo',
        'Description',
        arg_type=special_commands_main.ArgType.PARSED_QUERY,
        hidden=False,
        case_sensitive=False,
        aliases=[special_commands_main.SpecialCommandAlias(r'\d', case_sensitive=False)],
        backslash_only=False,
        completion_snippet='Manage demos.',
    )
    assert special_commands_main.COMMANDS['/d'] == special_commands_main.SpecialCommand(
        handler,
        'Demo',
        'demo',
        'Description',
        arg_type=special_commands_main.ArgType.PARSED_QUERY,
        hidden=True,
        case_sensitive=False,
        aliases=None,
        backslash_only=False,
        completion_snippet='Manage demos.',
    )
    assert special_commands_main.COMMANDS['/demo'].completion_snippet == 'Manage demos.'
    assert special_commands_main.COMMANDS['/d'].completion_snippet == 'Manage demos.'


def test_register_special_command_tracks_case_insensitive_commands(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
    special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()

    special_commands_main.register_special_command(
        lambda: None,
        'Demo',
        'demo',
        'Description',
        aliases=[special_commands_main.SpecialCommandAlias(r'\d', case_sensitive=False)],
    )

    assert special_commands_main.CASE_SENSITIVE_COMMANDS == set()
    assert special_commands_main.CASE_INSENSITIVE_COMMANDS == {'demo', '/demo', r'\d', '/d'}


def test_special_command_decorator_registers_case_sensitive_command(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
    special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()

    @special_commands_main.special_command(
        'Camel',
        'Camel',
        'Description',
        case_sensitive=True,
        completion_snippet='Run Camel.',
    )
    def handler() -> None:
        return None

    assert special_commands_main.COMMANDS['Camel'].handler is handler
    assert special_commands_main.COMMANDS['Camel'].completion_snippet == 'Run Camel.'
    assert 'Camel' in special_commands_main.CASE_SENSITIVE_COMMANDS
    assert '/Camel' in special_commands_main.CASE_SENSITIVE_COMMANDS
    assert special_commands_main.CASE_INSENSITIVE_COMMANDS == set()
    assert 'camel' not in special_commands_main.COMMANDS
    assert '/camel' not in special_commands_main.COMMANDS


def test_execute_raises_when_command_is_missing() -> None:
    with pytest.raises(special_commands_main.CommandNotFound, match='Command not found: missing'):
        special_commands_main.execute(cast(Any, None), 'missing')


def test_execute_raises_for_case_sensitive_mismatch(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(lambda: None, 'Camel', 'Camel', 'Description', case_sensitive=True)

    with pytest.raises(special_commands_main.CommandNotFound, match='Command not found: camel'):
        special_commands_main.execute(cast(Any, None), 'camel')


def test_execute_raises_for_case_sensitive_alias_lookup(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        lambda: None,
        'Demo',
        'Demo',
        'Description',
        case_sensitive=True,
        aliases=[special_commands_main.SpecialCommandAlias('demo', case_sensitive=True)],
    )

    with pytest.raises(special_commands_main.CommandNotFound, match='Command not found: DEMO'):
        special_commands_main.execute(cast(Any, None), 'DEMO')


def test_execute_raises_when_case_sensitive_exact_lookup_falls_back_to_lowercase(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
    special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()
    special_commands_main.COMMANDS['camel'] = special_commands_main.SpecialCommand(
        lambda: None,
        'Camel',
        'Camel',
        'Description',
        arg_type=special_commands_main.ArgType.NO_ARGUMENT,
        hidden=False,
        case_sensitive=True,
        aliases=None,
        backslash_only=False,
    )
    special_commands_main.CASE_SENSITIVE_COMMANDS.add('Camel')

    with pytest.raises(special_commands_main.CommandNotFound, match='Command not found: Camel'):
        special_commands_main.execute(cast(Any, None), 'Camel')


def test_execute_dispatches_no_query_command(restore_commands: None) -> None:
    calls: list[str] = []

    def handler() -> list[SQLResult]:
        calls.append('called')
        return [SQLResult(status='ok')]

    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        handler,
        'demo',
        'demo',
        'Description',
        arg_type=special_commands_main.ArgType.NO_ARGUMENT,
    )

    assert special_commands_main.execute(cast(Any, None), 'demo') == [SQLResult(status='ok')]
    assert calls == ['called']


def test_execute_uses_lowercase_lookup_for_case_insensitive_command(restore_commands: None) -> None:
    calls: list[str] = []

    def handler() -> list[SQLResult]:
        calls.append('called')
        return [SQLResult(status='ok')]

    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        handler,
        'demo',
        'demo',
        'Description',
        arg_type=special_commands_main.ArgType.NO_ARGUMENT,
    )

    assert special_commands_main.execute(cast(Any, None), 'DEMO') == [SQLResult(status='ok')]
    assert calls == ['called']


def test_execute_dispatches_parsed_query_command(restore_commands: None) -> None:
    calls: list[tuple[object, str, bool]] = []

    def handler(*, cur: object, arg: str, command_verbosity: bool) -> list[SQLResult]:
        calls.append((cur, arg, command_verbosity))
        return [SQLResult(status='parsed')]

    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        handler,
        'demo',
        'demo',
        'Description',
        arg_type=special_commands_main.ArgType.PARSED_QUERY,
    )

    cur = object()
    assert special_commands_main.execute(cast(Any, cur), 'demo+ value') == [SQLResult(status='parsed')]
    assert calls == [(cur, 'value', True)]


def test_execute_dispatches_raw_query_command(restore_commands: None) -> None:
    calls: list[tuple[object, str]] = []

    def handler(*, cur: object, query: str) -> list[SQLResult]:
        calls.append((cur, query))
        return [SQLResult(status='raw')]

    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        handler,
        'demo',
        'demo',
        'Description',
        arg_type=special_commands_main.ArgType.RAW_QUERY,
        case_sensitive=True,
    )

    cur = object()
    assert special_commands_main.execute(cast(Any, cur), 'demo payload') == [SQLResult(status='raw')]
    assert calls == [(cur, 'demo payload')]


def test_execute_routes_help_with_argument_to_keyword_help(monkeypatch) -> None:
    calls: list[tuple[object, str]] = []

    def fake_show_keyword_help(cur: object, arg: str) -> list[SQLResult]:
        calls.append((cur, arg))
        return [SQLResult(status='keyword')]

    monkeypatch.setattr(special_commands_main, 'show_keyword_help', fake_show_keyword_help)

    cur = object()
    assert special_commands_main.execute(cast(Any, cur), 'help select') == [SQLResult(status='keyword')]
    assert calls == [(cur, 'select')]


def test_execute_routes_uppercase_help_with_argument_to_keyword_help(monkeypatch) -> None:
    calls: list[tuple[object, str]] = []

    def fake_show_keyword_help(cur: object, arg: str) -> list[SQLResult]:
        calls.append((cur, arg))
        return [SQLResult(status='keyword')]

    monkeypatch.setattr(special_commands_main, 'show_keyword_help', fake_show_keyword_help)

    cur = object()
    assert special_commands_main.execute(cast(Any, cur), 'HELP select') == [SQLResult(status='keyword')]
    assert calls == [(cur, 'select')]


def test_execute_raises_for_unknown_arg_type(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
    special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()
    special_commands_main.COMMANDS['demo'] = special_commands_main.SpecialCommand(
        lambda: None,
        'demo',
        'demo',
        'Description',
        arg_type=cast(Any, object()),
        hidden=False,
        case_sensitive=False,
        aliases=None,
        backslash_only=False,
    )
    special_commands_main.CASE_INSENSITIVE_COMMANDS.add('demo')

    with pytest.raises(special_commands_main.CommandNotFound, match='Command type not found: demo'):
        special_commands_main.execute(cast(Any, None), 'demo')


def test_show_help_lists_only_visible_commands(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        lambda: None,
        'visible',
        '/visible',
        'Visible command',
        aliases=[special_commands_main.SpecialCommandAlias(r'\v', case_sensitive=False)],
        completion_snippet='Complete visible.',
    )
    special_commands_main.register_special_command(lambda: None, 'hidden', 'hidden', 'Hidden command', hidden=True)

    result = special_commands_main.show_help()[0]

    assert result.header == ['Command', 'Alias', 'Usage', 'Description']
    assert result.rows == [('/visible', '/v', '/visible', 'Visible command')]
    assert f'Docs index — {DOCS_URL}' in result.postamble


def test_register_backslash_only_alias_omits_slash_variant(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        lambda: None,
        r'\demo',
        r'\demo',
        'Demo command',
        aliases=[special_commands_main.SpecialCommandAlias(r'\d', case_sensitive=True)],
        backslash_only=True,
    )

    assert set(special_commands_main.COMMANDS) == {r'\demo', r'\d'}
    alias = special_commands_main.COMMANDS[r'\d']
    assert alias.backslash_only is True
    assert alias.hidden is True
    assert alias.case_sensitive is True


@pytest.mark.parametrize('case_sensitive', [True, False])
def test_register_backslash_only_omits_slash_variants_from_command_sets(
    restore_commands: None,
    case_sensitive: bool,
) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
    special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()
    special_commands_main.register_special_command(
        lambda: None,
        r'\Demo',
        r'\Demo',
        'Demo command',
        case_sensitive=case_sensitive,
        aliases=[special_commands_main.SpecialCommandAlias(r'\D', case_sensitive=case_sensitive)],
        backslash_only=True,
    )

    for slash_name in ('/Demo', '/demo', '/D', '/d'):
        assert slash_name not in special_commands_main.COMMANDS
        assert slash_name not in special_commands_main.CASE_SENSITIVE_COMMANDS
        assert slash_name not in special_commands_main.CASE_INSENSITIVE_COMMANDS
        assert not special_commands_main.is_special_command(slash_name)
        with pytest.raises(special_commands_main.CommandNotFound, match='Command not found'):
            special_commands_main.execute(cast(Any, None), slash_name)


@pytest.mark.parametrize('command', ['/G', '/g', '/x'])
def test_backslash_only_builtins_do_not_match_slash_variants(restore_commands: None, command: str) -> None:
    assert special_commands_main.is_special_command(command) is False
    with pytest.raises(special_commands_main.CommandNotFound, match='Command not found'):
        special_commands_main.execute(cast(Any, None), command)


def test_keyword_help_for_backslash_only_slash_name_does_not_raise(restore_commands: None) -> None:
    cur = FakeHelpCursor([
        {'description': None, 'rowcount': 0},
        {'description': None, 'rowcount': 0},
    ])

    result = special_commands_main.execute(cast(Any, cur), 'help /G')

    assert result[0].status == 'No help found for "/G".'


def test_show_help_without_alias(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(lambda: None, 'demo', '/demo', 'Demo command')

    assert special_commands_main.show_help()[0].rows == [('/demo', None, '/demo', 'Demo command')]


def test_show_help_preserves_backslash_only_names(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.register_special_command(
        lambda: None,
        r'\demo',
        r'\demo',
        'Demo command',
        aliases=[special_commands_main.SpecialCommandAlias(r'\d', case_sensitive=True)],
        backslash_only=True,
    )

    assert special_commands_main.show_help()[0].rows == [(r'\demo', r'\d', r'\demo', 'Demo command')]


def test_show_keyword_help_for_special_command(restore_commands: None) -> None:
    special_commands_main.COMMANDS.clear()
    special_commands_main.CASE_SENSITIVE_COMMANDS.clear()
    special_commands_main.CASE_INSENSITIVE_COMMANDS.clear()
    special_commands_main.register_special_command(lambda: None, 'demo', 'demo <arg>', 'Demo command')

    result = special_commands_main.show_keyword_help(cast(Any, None), 'demo+')[0]

    assert result.header == ['name', 'description', 'example']
    assert result.rows == [('demo', 'demo <arg>\nDemo command', '')]


def test_show_keyword_help_for_case_sensitive_special_alias() -> None:
    result = special_commands_main.show_keyword_help(cast(Any, None), r'/e')[0]

    assert result.header == ['name', 'description', 'example']
    assert result.rows == [
        (
            r'/e',
            '/edit <file> | <query>\\edit\nEdit query with editor (via $VISUAL/$EDITOR).',
            '',
        )
    ]


def test_show_keyword_help_exact_match() -> None:
    cur = FakeHelpCursor([
        {'description': [('name', None)], 'rowcount': 1},
    ])

    result = special_commands_main.show_keyword_help(cast(Any, cur), '"select"')[0]

    assert cur.calls == [('help %s', 'select')]
    assert result.header == ['name']
    assert cast(Any, result.rows) is cur


def test_show_keyword_help_similar_match() -> None:
    cur = FakeHelpCursor([
        {'description': None, 'rowcount': 0},
        {'description': [('name', None)], 'rowcount': 2},
    ])

    result = special_commands_main.show_keyword_help(cast(Any, cur), "'select'")[0]

    assert cur.calls == [('help %s', 'select'), ('help %s', ('%select%',))]
    assert result.preamble == 'Similar terms:'
    assert result.header == ['name']
    assert cast(Any, result.rows) is cur


def test_show_keyword_help_no_match() -> None:
    cur = FakeHelpCursor([
        {'description': None, 'rowcount': 0},
        {'description': None, 'rowcount': 0},
    ])

    result = special_commands_main.show_keyword_help(cast(Any, cur), 'missing')[0]

    assert result.status == 'No help found for "missing".'


def test_file_bug_opens_browser(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(special_commands_main.webbrowser, 'open_new_tab', lambda url: calls.append(url))

    result = special_commands_main.file_bug()[0]

    assert calls == [ISSUES_URL]
    assert result.status == f'{ISSUES_URL} — press "New Issue"'


def test_quit_command_raises_eoferror() -> None:
    with pytest.raises(EOFError):
        special_commands_main.quit_()


def test_stub_command_raises_not_implemented() -> None:
    with pytest.raises(NotImplementedError):
        special_commands_main.stub()

    with pytest.raises(NotImplementedError):
        special_commands_main.terminator_stub()


def test_llm_stub_raises_not_implemented_when_present() -> None:
    if hasattr(special_commands_main, 'llm_stub'):
        with pytest.raises(NotImplementedError):
            special_commands_main.llm_stub()


def test_reload_special_commands_main_without_llm_support(monkeypatch) -> None:
    with monkeypatch.context() as m:
        m.setenv('MYCLI_LLM_OFF', '1')
        isolated_main = load_isolated_special_commands_main('test_special_commands_main_without_llm')
        try:
            assert isolated_main.LLM_IMPORTED is False
            assert r'/llm' not in isolated_main.COMMANDS
            assert r'/ai' not in isolated_main.COMMANDS
        finally:
            sys.modules.pop('test_special_commands_main_without_llm', None)


def test_reload_special_commands_main_handles_llm_import_error(monkeypatch) -> None:
    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        if name == 'llm':
            raise ImportError('no llm')
        return original_import(name, globals, locals, fromlist, level)

    with monkeypatch.context() as m:
        m.delenv('MYCLI_LLM_OFF', raising=False)
        m.setattr(builtins, '__import__', fake_import)
        isolated_main = load_isolated_special_commands_main('test_special_commands_main_import_error')
        try:
            assert isolated_main.LLM_IMPORTED is False
            assert r'/llm' not in isolated_main.COMMANDS
            assert r'/ai' not in isolated_main.COMMANDS
        finally:
            sys.modules.pop('test_special_commands_main_import_error', None)
