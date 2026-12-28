import http.client
import importlib.metadata
import json
from types import SimpleNamespace
import urllib.error

import pytest

from mycli.main_modes import checkup


class FakeUrlResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self) -> 'FakeUrlResponse':
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode('utf8')


def test_pypi_api_fetch_success(monkeypatch) -> None:
    def fake_urlopen(url: str, timeout: int) -> FakeUrlResponse:
        assert url == 'https://pypi.org/pypi/mycli/json'
        assert timeout == 5
        return FakeUrlResponse({'info': {'version': '1.2.3'}})

    monkeypatch.setattr(checkup.urllib.request, 'urlopen', fake_urlopen)

    assert checkup.pypi_api_fetch('/mycli/json') == {'info': {'version': '1.2.3'}}


def test_pypi_api_fetch_url_error(monkeypatch, capsys) -> None:
    def fake_urlopen(url: str, timeout: int) -> FakeUrlResponse:
        raise urllib.error.URLError('offline')

    monkeypatch.setattr(checkup.urllib.request, 'urlopen', fake_urlopen)

    assert checkup.pypi_api_fetch('mycli/json') == {}
    assert 'Failed to connect to PyPi on https://pypi.org/pypi/mycli/json' in capsys.readouterr().err


@pytest.mark.parametrize(
    'error',
    [
        TimeoutError('timed out'),
        http.client.RemoteDisconnected('closed without response'),
        http.client.IncompleteRead(b''),
    ],
)
def test_pypi_api_fetch_response_error(monkeypatch, capsys, error) -> None:
    def fake_urlopen(url: str, timeout: int) -> FakeUrlResponse:
        raise error

    monkeypatch.setattr(checkup.urllib.request, 'urlopen', fake_urlopen)

    assert checkup.pypi_api_fetch('mycli/json') == {}
    assert 'Failed to connect to PyPi on https://pypi.org/pypi/mycli/json' in capsys.readouterr().err


def test_pypi_api_fetch_invalid_json(monkeypatch, capsys) -> None:
    class HtmlResponse(FakeUrlResponse):
        def read(self) -> bytes:
            return b'<html>Sign in to the network</html>'

    monkeypatch.setattr(checkup.urllib.request, 'urlopen', lambda url, timeout: HtmlResponse({}))

    assert checkup.pypi_api_fetch('mycli/json') == {}
    assert 'Failed to connect to PyPi on https://pypi.org/pypi/mycli/json' in capsys.readouterr().err


def test_dependencies_checkup(monkeypatch, capsys) -> None:
    versions = {
        'cli_helpers': '1.0.0',
        'click': '2.0.0',
        'prompt_toolkit': '3.0.0',
        'pymysql': '4.0.0',
        'pygments': '2.19.2',
        'sqlglot': '30.7.0',
        'sqlglotc': '30.7.0',
        'tabulate': '0.10.0',
        'llm': '0.30',
        'polars': '1.42.1',
        'altair': '6.2.2',
        'vl-convert-python': '1.9.0',
    }

    def fake_version(name: str) -> str:
        if name == 'tabulate':
            raise importlib.metadata.PackageNotFoundError
        return versions[name]

    def fake_pypi_api_fetch(fragment: str) -> dict:
        dependency = fragment.strip('/').removesuffix('/json')
        return {'info': {'version': f'latest-{dependency}'}}

    monkeypatch.setattr(checkup.importlib.metadata, 'version', fake_version)
    monkeypatch.setattr(checkup, 'pypi_api_fetch', fake_pypi_api_fetch)

    checkup._dependencies_checkup()
    output = capsys.readouterr().out

    assert '### Key Python dependencies:' in output
    rows = [line.split() for line in output.splitlines()]
    assert ['cli_helpers', '1.0.0', 'latest-cli_helpers', 'required'] in rows
    assert ['click', '2.0.0', 'latest-click', 'required'] in rows
    assert ['prompt_toolkit', '3.0.0', 'latest-prompt_toolkit', 'required'] in rows
    assert ['pymysql', '4.0.0', 'latest-pymysql', 'required'] in rows
    assert ['tabulate', 'latest-tabulate', 'required'] in rows


def test_executables_checkup(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        checkup.shutil,
        'which',
        lambda executable: f'/usr/bin/{executable}' if executable != 'fzf' else None,
    )

    checkup._executables_checkup()
    output = capsys.readouterr().out

    assert '### External executables:' in output
    rows = [line.split() for line in output.splitlines()]
    assert ['less', 'found', 'required', 'for', 'paging'] in rows
    assert ['fzf', 'MISSING', 'optional', 'for', 'history', 'search', 'and', r'\x'] in rows
    assert ['pygmentize', 'found', 'optional', 'for', 'history', 'search'] in rows


def test_environment_checkup(monkeypatch, capsys) -> None:
    monkeypatch.setenv('EDITOR', 'vim')
    monkeypatch.delenv('VISUAL', raising=False)

    checkup._environment_checkup()
    output = capsys.readouterr().out

    assert '### Environment variables:' in output
    rows = [line.split() for line in output.splitlines()]
    assert ['$EDITOR', 'vim', 'optional', 'for', r'/edit', 'and', 'C-x', 'C-e'] in rows
    assert ['$VISUAL', 'UNSET', 'optional', 'for', r'/edit', 'and', 'C-x', 'C-e'] in rows


def test_configuration_checkup_missing_file(capsys) -> None:
    mycli = SimpleNamespace(
        config={},
        config_without_package_defaults={},
        config_without_user_options={},
    )

    checkup._configuration_checkup(mycli)
    output = capsys.readouterr().out

    assert '### Missing file:' in output
    assert 'The local ~/,myclirc is missing or empty.' in output
    assert f'{checkup.REPO_URL}/blob/main/mycli/myclirc' in output


def test_configuration_checkup_reports_missing_unsupported_and_deprecated(capsys) -> None:
    mycli = SimpleNamespace(
        config={
            'main': {
                'present': '',
                'missing_item': '',
            },
            'extra_section': {
                'extra_item': '',
            },
        },
        config_without_package_defaults={
            'main': {
                'present': '',
                'unsupported_item': '',
            },
            'unsupported_section': {
                'anything': '',
            },
            'colors': {
                'sql.keyword': '',
            },
            'favorite_queries': {
                'demo': 'select 1',
            },
        },
        config_without_user_options={
            'main': {
                'present': '',
            },
            'colors': {},
        },
    )

    checkup._configuration_checkup(mycli)
    output = capsys.readouterr().out

    assert '### Missing in user ~/.myclirc:' in output
    assert 'The entire section:\n\n    [extra_section]\n' in output
    assert 'The item:\n\n    [main]\n    missing_item =' in output
    assert '### Unsupported in user ~/.myclirc:' in output
    assert 'The entire section:\n\n    [unsupported_section]\n' in output
    assert 'The item:\n\n    [main]\n    unsupported_item =' in output
    assert f'{checkup.REPO_URL}/blob/main/mycli/myclirc' in output


def test_configuration_checkup_skips_transitioned_and_free_entry_items(capsys) -> None:
    mycli = SimpleNamespace(
        config={
            'extra_section': {
                'extra_item': '',
            },
            'connection': {
                'default_character_set': '',
            },
        },
        config_without_package_defaults={
            'connection': {},
            'unsupported_section': {
                'anything': '',
            },
            'favorite_queries': {
                'demo': 'select 1',
            },
        },
        config_without_user_options={
            'connection': {},
            'favorite_queries': {},
        },
    )

    checkup._configuration_checkup(mycli)
    output = capsys.readouterr().out

    assert 'Missing in user ~/.myclirc:' in output
    assert 'The entire section:\n\n    [extra_section]\n' in output
    assert 'Unsupported in user ~/.myclirc:' in output
    assert 'The entire section:\n\n    [unsupported_section]\n' in output
    assert '[favorite_queries]' not in output


@pytest.mark.parametrize('section_name', ['favorite_queries', 'init-commands', 'alias_dsn', 'alias_dsn.init-commands'])
def test_configuration_checkup_does_not_report_shared_entries_as_missing(section_name: str, capsys) -> None:
    mycli = SimpleNamespace(
        config={section_name: {'own': 'select 1', 'shared': 'select 2'}},
        config_without_package_defaults={section_name: {'own': 'select 1'}},
        config_without_user_options={section_name: {}},
    )

    checkup._configuration_checkup(mycli)
    output = capsys.readouterr().out

    assert 'User configuration all up to date!' in output
    assert 'shared =' not in output


def test_configuration_checkup_reports_deprecated_transition(capsys) -> None:
    mycli = SimpleNamespace(
        config={
            'main': {},
        },
        config_without_package_defaults={
            'main': {
                'ssl_mode': '',
            },
        },
        config_without_user_options={
            'main': {},
        },
    )

    checkup._configuration_checkup(mycli)
    output = capsys.readouterr().out

    assert '### Deprecated in user ~/.myclirc:' in output
    assert 'It is recommended to transition:\n\n    [main]\n    ssl_mode\n\nto\n\n    [connection]\n    default_ssl_mode' in output
    assert '### Unsupported in user ~/.myclirc:' not in output
    assert f'{checkup.REPO_URL}/blob/main/mycli/myclirc' in output


def test_configuration_checkup_up_to_date(capsys) -> None:
    mycli = SimpleNamespace(
        config={
            'main': {
                'prompt': '',
            },
        },
        config_without_package_defaults={
            'main': {
                'prompt': '',
            },
        },
        config_without_user_options={
            'main': {
                'prompt': '',
            },
        },
    )

    checkup._configuration_checkup(mycli)
    output = capsys.readouterr().out

    assert '### Configuration:' in output
    assert 'User configuration all up to date!' in output


def test_main_checkup_calls_all_sections(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []
    mycli = SimpleNamespace(name='mycli')

    monkeypatch.setattr(checkup, '_dependencies_checkup', lambda: calls.append(('dependencies', None)))
    monkeypatch.setattr(checkup, '_executables_checkup', lambda: calls.append(('executables', None)))
    monkeypatch.setattr(checkup, '_environment_checkup', lambda: calls.append(('environment', None)))
    monkeypatch.setattr(checkup, '_configuration_checkup', lambda arg: calls.append(('configuration', arg)))

    checkup.main_checkup(mycli)

    assert calls == [
        ('dependencies', None),
        ('executables', None),
        ('environment', None),
        ('configuration', mycli),
    ]
