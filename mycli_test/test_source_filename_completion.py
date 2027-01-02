"""Pure completion/parser tests without the database fixtures in pytests/."""

from pathlib import Path

from prompt_toolkit.completion import CompleteEvent, Completion
from prompt_toolkit.document import Document
import pytest

from mycli.packages.completion import sql_completer
from mycli.packages.special_commands import source


@pytest.fixture(params=[True, False], ids=['windows-parser', 'posix-parser'])
def platform_branch(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    win = request.param
    monkeypatch.setattr(sql_completer, 'WIN', win)
    monkeypatch.setattr(source, 'WIN', win)
    return win


def complete_filename(text: str) -> tuple[str, Completion]:
    completions = list(sql_completer.SQLCompleter().get_completions(Document(text), CompleteEvent()))
    assert len(completions) == 1
    completion = completions[0]
    completed = text[: len(text) + completion.start_position] + completion.text
    return completed, completion


@pytest.mark.parametrize('quote', ['', "'", '"'], ids=['bare', 'single-quoted', 'double-quoted'])
@pytest.mark.parametrize('filename', ['report.sql', 'report archive.sql', "report's.sql", "report's archive.sql"])
def test_source_completion_preserves_real_filename(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform_branch: bool,
    filename: str,
    quote: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / filename).touch()
    text = f'/source {quote}rep'

    completed, completion = complete_filename(text)
    arguments = source.parse_source_arguments(completed.removeprefix('/source '))

    assert completion.start_position == -len(f'{quote}rep')
    assert arguments.filename == filename
    assert Path(arguments.filename).resolve() == tmp_path / filename


@pytest.mark.parametrize('quote', ['', "'", '"'], ids=['bare', 'single-quoted', 'double-quoted'])
@pytest.mark.parametrize('directory', ['reports', 'reports folder', "report's folder"])
def test_source_directory_completion_can_continue_to_a_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform_branch: bool,
    directory: str,
    quote: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    query = tmp_path / directory / 'example.sql'
    query.parent.mkdir()
    query.touch()

    completed_directory, _completion = complete_filename(f'/source {quote}rep')
    completed_file, _completion = complete_filename(f'{completed_directory}exa')
    arguments = source.parse_source_arguments(completed_file.removeprefix('/source '))

    assert Path(arguments.filename).resolve() == query


@pytest.mark.parametrize('quote', ['', "'", '"'], ids=['bare', 'single-quoted', 'double-quoted'])
@pytest.mark.parametrize('filename', ['report.sql', 'report archive.sql', "report's.sql", "report's archive.sql"])
@pytest.mark.parametrize('style', ['native', 'forward'])
def test_windows_absolute_completion_preserves_separators_and_filename(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    quote: str,
    style: str,
) -> None:
    monkeypatch.setattr(sql_completer, 'WIN', True)
    monkeypatch.setattr(source, 'WIN', True)
    query = tmp_path / filename
    query.touch()
    prefix = str(tmp_path / 'rep') if style == 'native' else f'{tmp_path.as_posix()}/rep'

    completed, completion = complete_filename(f'/source {quote}{prefix}')
    arguments = source.parse_source_arguments(completed.removeprefix('/source '))

    assert completion.start_position == -len(f'{quote}{prefix}')
    assert Path(arguments.filename) == query


@pytest.mark.parametrize('quote', ['', "'", '"'], ids=['bare', 'single-quoted', 'double-quoted'])
@pytest.mark.parametrize('filename', [r'report\backup.sql', r'report\\backup.sql', 'report"notes.sql', 'report\'"notes.sql'])
def test_posix_filename_quoting_round_trips_literal_backslashes_and_quotes(
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    quote: str,
) -> None:
    # These are valid POSIX filenames even on a host that cannot create them.
    monkeypatch.setattr(sql_completer, 'WIN', False)
    monkeypatch.setattr(source, 'WIN', False)

    completion = sql_completer.SQLCompleter._quote_source_path(filename, quote or None)
    arguments = source.parse_source_arguments(completion)

    assert arguments.filename == filename


def test_source_options_survive_quoted_filename_completion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform_branch: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    filename = "report's archive.sql"
    (tmp_path / filename).touch()

    completed, _completion = complete_filename("/source --show --throttle 0.5 'rep")
    arguments = source.parse_source_arguments(completed.removeprefix('/source '))

    assert arguments.filename == filename
    assert arguments.show_queries is True
    assert arguments.throttle == 0.5


@pytest.mark.parametrize('directory', [r'reports\archive', r'reports\\archive', r'reports\archived files'])
def test_posix_double_quoted_directory_can_continue_to_a_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    directory: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sql_completer, 'WIN', False)
    monkeypatch.setattr(source, 'WIN', False)
    query = tmp_path / directory / 'example.sql'
    query.parent.mkdir(parents=True)
    query.touch()
    quoted_directory = sql_completer.SQLCompleter._quote_source_path(f'{directory}/', '"')
    completed, _completion = complete_filename(f'/source {quoted_directory}exa')
    arguments = source.parse_source_arguments(completed.removeprefix('/source '))

    assert Path(arguments.filename).resolve() == query


@pytest.mark.parametrize(
    'prefix, expected',
    [
        ('rep/../exa', 'reports/../example.sql'),
        ('rep/./exa', 'reports/./example.sql'),
    ],
)
def test_source_completes_explicit_dot_path_components(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str, expected: str) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'reports').mkdir()
    (tmp_path / 'reports' / 'example.sql').touch()
    (tmp_path / 'example.sql').touch()
    completed, _completion = complete_filename(f'/source {prefix}')
    arguments = source.parse_source_arguments(completed.removeprefix('/source '))
    assert arguments.filename == expected
    assert Path(arguments.filename).is_file()
