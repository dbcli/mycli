"""A formatter for the `pygmentize` CLI which can change the colors of a style.

`pygmentize` may belong to another Python installation, so this file can only
import from Pygments and the standard library.
"""

import os
from typing import Any

from pygments.formatter import Formatter
from pygments.formatters import Terminal256Formatter, TerminalFormatter, TerminalTrueColorFormatter
from pygments.styles import get_style_by_name
from pygments.token import string_to_tokentype


def preview_formatter(**options: Any) -> Formatter:
    """Return the formatter which `pygmentize` would choose for this terminal.

    Options such as "Token.Keyword=bold #008000" override the colors of the style.
    """
    colors = {string_to_tokentype(name): value for name, value in options.items() if name.startswith('Token.')}
    base_style = get_style_by_name(options.get('style', 'default'))

    class PreviewStyle(base_style):  # type: ignore[valid-type, misc]
        styles = {**base_style.styles, **colors}

    options['style'] = PreviewStyle

    if os.environ.get('COLORTERM', '') in ('truecolor', '24bit'):
        return TerminalTrueColorFormatter(**options)
    if '256' in os.environ.get('TERM', ''):
        return Terminal256Formatter(**options)
    return TerminalFormatter(**options)
