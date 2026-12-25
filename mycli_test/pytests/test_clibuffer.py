from dataclasses import dataclass
from types import SimpleNamespace

from prompt_toolkit.document import Document
from prompt_toolkit.lexers import PygmentsLexer
import pytest

from mycli.packages.prompt_toolkit import multiline
from mycli.packages.pygments.mycli_lexer import IncrementalMyCliLexer, MyCliLexer


@dataclass
class DummyDocument:
    text: str


@dataclass
class DummyBuffer:
    document: DummyDocument


@dataclass
class DummyLayout:
    buffer: DummyBuffer
    requested_names: list[str]

    def get_buffer_by_name(self, name: str) -> DummyBuffer:
        self.requested_names.append(name)
        return self.buffer


def make_app_for_text(text: str) -> tuple[SimpleNamespace, DummyLayout]:
    layout = DummyLayout(
        buffer=DummyBuffer(document=DummyDocument(text=text)),
        requested_names=[],
    )
    return SimpleNamespace(layout=layout), layout


@pytest.mark.parametrize('command', [r'\fs', '/fs', r'\favorite save', '/favorite save'])
def test_multiline_exception_handles_favorite_queries_only_after_blank_line(command: str) -> None:
    text = f'{command} demo select 1; select 2'

    assert multiline._multiline_exception(text) is False
    assert multiline._multiline_exception(f'{text}\n') is True


@pytest.mark.parametrize(
    ('text', 'expected'),
    (
        (r'\dt', True),
        ('select 1 //', True),
        ('select 1 \\g', True),
        ('select 1 \\G', True),
        ('select 1 \\e', True),
        ('select 1 \\edit', True),
        ('select 1 \\clip', True),
        ('help topic', True),
        ('HELP topic', True),
        ('   ', True),
        ('select 1', False),
    ),
)
def test_multiline_exception_detects_commands_terminators_and_plain_sql(
    monkeypatch,
    text: str,
    expected: bool,
) -> None:
    monkeypatch.setattr(multiline.io_commands, 'get_current_delimiter', lambda: '//')
    monkeypatch.setattr(multiline, 'CASE_SENSITIVE_COMMANDS', {'Camel'})
    monkeypatch.setattr(multiline, 'CASE_INSENSITIVE_COMMANDS', {'help', 'exit'})

    assert multiline._multiline_exception(text) is expected


def test_repl_is_multiline_returns_false_when_multiline_mode_is_disabled(monkeypatch) -> None:
    mycli = SimpleNamespace(multi_line=False)

    def fail_get_app() -> None:
        raise AssertionError('get_app() should not be called when multiline mode is disabled')

    monkeypatch.setattr(multiline, 'get_app', fail_get_app)

    multiline_filter = multiline.repl_is_multiline(mycli)

    assert multiline_filter() is False


@pytest.mark.parametrize('text', ('help\tselect', 'HELP\nselect'))
def test_multiline_exception_recognizes_non_backslashed_special_commands_with_general_whitespace(
    monkeypatch,
    text: str,
) -> None:
    monkeypatch.setattr(multiline.io_commands, 'get_current_delimiter', lambda: ';')
    monkeypatch.setattr(multiline, 'CASE_SENSITIVE_COMMANDS', {'Camel'})
    monkeypatch.setattr(multiline, 'CASE_INSENSITIVE_COMMANDS', {'help', 'exit'})

    assert multiline._multiline_exception(text) is True


@pytest.mark.parametrize(
    ('text', 'expected'),
    (
        ('select 1', True),
        ('help select', False),
    ),
)
def test_repl_is_multiline_uses_buffer_text_when_multiline_mode_is_enabled(
    monkeypatch,
    text: str,
    expected: bool,
) -> None:
    app, layout = make_app_for_text(text)
    mycli = SimpleNamespace(multi_line=True)

    monkeypatch.setattr(multiline, 'get_app', lambda: app)
    monkeypatch.setattr(multiline.io_commands, 'get_current_delimiter', lambda: ';')
    monkeypatch.setattr(multiline, 'CASE_SENSITIVE_COMMANDS', {'Camel'})
    monkeypatch.setattr(multiline, 'CASE_INSENSITIVE_COMMANDS', {'help'})

    multiline_filter = multiline.repl_is_multiline(mycli)

    assert multiline_filter() is expected
    assert layout.requested_names == [multiline.DEFAULT_BUFFER]


def test_incremental_mycli_lexer_matches_pygments_lexer_across_edits() -> None:
    reference = PygmentsLexer(MyCliLexer)
    incremental = IncrementalMyCliLexer()

    base_lines = [f"INSERT INTO t VALUES ({i}, 'row {i}');" for i in range(40)]
    documents = [
        '\n'.join(base_lines),
        '\n'.join([*base_lines, 'SELECT * FROM t WHERE id = 1']),
        '\n'.join([*base_lines[:15], "/* multi-line\ncomment */", *base_lines[15:]]),
        '\n'.join([*base_lines[:15], "SELECT 'unclosed", *base_lines[15:]]),
        '\n'.join([*base_lines[:10], '/status', '\\dt', 'CHARACTER', 'SET utf8mb4;', *base_lines[10:]]),
        '',
    ]

    for text in documents:
        doc = Document(text)
        expected_get_line = reference.lex_document(doc)
        actual_get_line = incremental.lex_document(doc)
        for lineno in range(len(doc.lines)):
            assert actual_get_line(lineno) == expected_get_line(lineno)
        assert actual_get_line(-1) == []
        assert actual_get_line(len(doc.lines)) == []


def test_incremental_mycli_lexer_reuses_unchanged_prefix_on_edit(monkeypatch: pytest.MonkeyPatch) -> None:
    incremental = IncrementalMyCliLexer()
    lines = [f"INSERT INTO t VALUES ({i}, 'row {i}');" for i in range(50)]
    doc1 = Document('\n'.join(lines))
    get_line1 = incremental.lex_document(doc1)
    for i in range(len(doc1.lines)):
        get_line1(i)

    lexed_texts: list[str] = []
    original = incremental.pygments_lexer.get_tokens_unprocessed

    def recording(text: str):
        lexed_texts.append(text)
        return original(text)

    monkeypatch.setattr(incremental.pygments_lexer, 'get_tokens_unprocessed', recording)

    doc2 = Document('\n'.join([*lines, 'SELECT 1']))
    get_line2 = incremental.lex_document(doc2)
    assert get_line2(len(doc2.lines) - 1) == PygmentsLexer(MyCliLexer).lex_document(doc2)(len(doc2.lines) - 1)
    assert len(lexed_texts) == 1
    assert len(lexed_texts[0].splitlines()) < 15
