from prompt_toolkit.application import get_app
from prompt_toolkit.enums import DEFAULT_BUFFER
from prompt_toolkit.filters import Condition, Filter

from mycli.packages.special_commands import io_commands
from mycli.packages.special_commands.main import (
    CASE_INSENSITIVE_COMMANDS,
    CASE_SENSITIVE_COMMANDS,
)
from mycli.packages.utils.terminator import find_terminator


def repl_is_multiline(mycli) -> Filter:
    @Condition
    def cond():
        if not mycli.multi_line:
            return False
        else:
            doc = get_app().layout.get_buffer_by_name(DEFAULT_BUFFER).document
            return not _multiline_exception(doc.text)

    return cond


def _multiline_exception(text: str) -> bool:
    orig = text
    text = text.strip()
    first_word = text.split(maxsplit=1)[0] if text else ''

    # Multi-statement favorite query is a special case. Because there will
    # be a semicolon separating statements, we can't consider semicolon an
    # EOL. Let's consider an empty line an EOL instead.
    if io_commands.is_favorite_save_command(text):
        return orig.endswith("\n")

    return (
        # Special Command
        first_word.startswith("\\")
        or (first_word.startswith('/') and not first_word.startswith('/*'))
        or text.endswith((
            # Ended with the current delimiter (usually a semi-column)
            io_commands.get_current_delimiter(),
            # or ended with certain commands
            r"\e",
            r"\edit",
            r"\clip",
        ))
        or find_terminator(text) is not None
        or
        # non-backslashed special commands such as "exit" or "help" don't need semicolon
        first_word in CASE_SENSITIVE_COMMANDS
        or
        # uppercase variants accepted
        first_word.lower() in CASE_INSENSITIVE_COMMANDS
        or
        # just a plain enter without any text
        (first_word == "")
    )
