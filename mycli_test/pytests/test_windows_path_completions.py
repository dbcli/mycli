from pathlib import Path

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
import pytest

from mycli.packages.completion.sql_completer import Fuzziness, SQLCompleter
from mycli.packages.special_commands.source import parse_source_arguments
from mycli.packages.utils import path_utils


def _prefix(root: Path, style: str) -> str:
    if style == 'native':
        return str(root / 'directory' / 'subdirectory' / 'exa')
    if style == 'mixed':
        return f'{root}/dir/sub/exa'
    return f'{root.as_posix()}/dir/sub/exa'


def _make_query(root: Path) -> Path:
    query = root / 'directory' / 'subdirectory' / 'example.sql'
    query.parent.mkdir(parents=True)
    query.touch()
    return query


@pytest.mark.parametrize('style', ['native', 'mixed', 'forward'])
def test_absolute_prefix_finds_query(tmp_path: Path, style: str) -> None:
    query = _make_query(tmp_path)

    assert path_utils.suggest_path_by_prefix(_prefix(tmp_path, style)) == [query.as_posix()]


@pytest.mark.parametrize('style', ['native', 'mixed', 'forward'])
def test_source_completion_preserves_absolute_filename(tmp_path: Path, style: str) -> None:
    query = _make_query(tmp_path)
    prefix = _prefix(tmp_path, style)
    text = f'/source "{prefix}'
    completer = SQLCompleter(completion_match_order=('slash_words',))

    completions = list(completer.get_completions(Document(text), CompleteEvent()))

    assert len(completions) == 1
    completion = completions[0]
    assert completion.start_position == -len(f'"{prefix}')
    completed = text[: len(text) + completion.start_position] + completion.text
    assert completed == f'/source "{query.as_posix()}"'
    arguments = parse_source_arguments(completed.removeprefix('/source '))
    assert Path(arguments.filename) == query


def test_source_completion_keeps_quotes_for_spaces(tmp_path: Path) -> None:
    query = tmp_path / 'directory with spaces' / 'example.sql'
    query.parent.mkdir()
    query.touch()
    prefix = (query.parent / 'exa').as_posix()
    completer = SQLCompleter(completion_match_order=('slash_words',))

    completions = list(completer.get_completions(Document(f'/source "{prefix}'), CompleteEvent()))

    assert len(completions) == 1
    assert completions[0].text == f'"{query.as_posix()}"'
    assert parse_source_arguments(completions[0].text).filename == query.as_posix()


def test_disabled_slash_matching_preserves_existing_control(tmp_path: Path) -> None:
    _make_query(tmp_path)
    completer = SQLCompleter(completion_match_order=('perfect',))

    assert list(completer.find_files(_prefix(tmp_path, 'forward'))) == []


def test_perfect_matching_keeps_bare_filename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'example.sql').touch()
    completer = SQLCompleter(completion_match_order=('perfect',))

    assert list(completer.find_files('exa')) == [('example.sql', Fuzziness.PERFECT)]


@pytest.mark.parametrize('sql_only', [True, False])
def test_prefix_keeps_file_filter_and_directory_order(tmp_path: Path, sql_only: bool) -> None:
    (tmp_path / 'example.sql').touch()
    (tmp_path / 'example.txt').touch()
    (tmp_path / 'example directory').mkdir()
    expected = [f'{tmp_path.as_posix()}/example.sql']
    if not sql_only:
        expected.append(f'{tmp_path.as_posix()}/example.txt')
    expected.append(f'{tmp_path.as_posix()}/example directory/')

    assert path_utils.suggest_path_by_prefix(f'{tmp_path.as_posix()}/exa', sql_only=sql_only) == expected
