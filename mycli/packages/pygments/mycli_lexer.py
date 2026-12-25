from collections.abc import Callable, Generator
from typing import Any

from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.lexers import PygmentsLexer
from prompt_toolkit.styles.pygments import pygments_token_to_classname
from pygments.lexer import inherit
from pygments.lexers.sql import MySqlLexer
from pygments.token import Keyword, Name, Whitespace


class MyCliLexer(MySqlLexer):
    """Extends MySQL lexer to add keywords."""

    tokens = {
        "root": [
            (r'^[/\\]', Name),
            (r"\brepair\b", Keyword),
            (r"\boffset\b", Keyword),
            inherit,
        ],
    }


class IncrementalMyCliLexer(PygmentsLexer):
    """Incrementally lex `MyCliLexer` documents across edits."""

    RESYNC_LOOKBACK = 5

    def __init__(self) -> None:
        super().__init__(MyCliLexer)
        self._token_styles: dict[Any, str] = {}
        self._last: tuple[list[str], list[StyleAndTextTuples], list[int]] = ([], [], [])

    def _style_for_token(self, token: Any) -> str:
        style = self._token_styles.get(token)
        if style is None:
            style = 'class:' + pygments_token_to_classname(token)
            self._token_styles[token] = style
        return style

    def lex_document(self, document: Document) -> Callable[[int], StyleAndTextTuples]:
        lines = document.lines
        old_lines, old_fragments, old_checkpoints = self._last
        first_diff = next(
            (i for i, (old_line, new_line) in enumerate(zip(old_lines, lines, strict=False)) if old_line != new_line),
            min(len(old_lines), len(lines)),
        )
        max_start = min(first_diff - self.RESYNC_LOOKBACK, len(old_fragments))
        start = next((cp for cp in reversed(old_checkpoints) if cp <= max_start), 0)

        fragments: list[StyleAndTextTuples] = old_fragments[:start]
        checkpoints: list[int] = [cp for cp in old_checkpoints if cp <= start]

        def generate_lines() -> Generator[bool, None, None]:
            current: StyleAndTextTuples = []
            line_no = start
            prev_word = ''
            skip_leading_newline = start > 0
            text = ('\n' if skip_leading_newline else '') + '\n'.join(lines[start:])
            for _, token_type, value in self.pygments_lexer.get_tokens_unprocessed(text):
                style = self._style_for_token(token_type)
                parts = value.split('\n')
                for part in parts[:-1]:
                    if skip_leading_newline:
                        skip_leading_newline = False
                        continue
                    current.append((style, part))
                    fragments.append(current)
                    current = []
                    line_no += 1
                    # Only `MySqlLexer`'s root state emits `Whitespace`.
                    # Avoid restarting right after `character`, which can span a newline into `set`.
                    if token_type is Whitespace and prev_word != 'character':
                        checkpoints.append(line_no)
                    yield True
                current.append((style, parts[-1]))
                if token_type is not Whitespace:
                    prev_word = value.lower()
            fragments.append(current)
            yield True

        line_generator = generate_lines()
        self._last = (lines, fragments, checkpoints)

        def get_line(lineno: int) -> StyleAndTextTuples:
            if lineno < 0:
                return []
            while len(fragments) <= lineno:
                if not next(line_generator, False):
                    return []
            return fragments[lineno]

        return get_line
