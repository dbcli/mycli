import re
import shlex
from shutil import which

from prompt_toolkit import search
from prompt_toolkit.key_binding.key_processor import KeyPressEvent

from mycli.packages.integrations.fzf.fzf import Fzf
from mycli.packages.prompt_toolkit.history import FileHistoryWithTimestamp
from mycli.packages.prompt_toolkit.style import sql_color_overrides
from mycli.packages.prompt_toolkit.utils import safe_invalidate_display
from mycli.packages.pygments import preview_formatter


def highlight_command(style: str, cli_style: dict[str, str]) -> str:
    """Return the shell command which highlights the preview with the user's colors."""
    command = ['pygmentize', '-l', 'mysql', '-P', f'style={style}']
    if colors := sql_color_overrides(cli_style):
        # The CLI only accepts the name of a style, so a custom formatter applies the colors.
        command += ['-x', '-f', f'{preview_formatter.__file__}:preview_formatter']
        for token_name, color in colors.items():
            command += ['-P', f'{token_name}={color}']
    return shlex.join(command)


def search_history(
    event: KeyPressEvent,
    highlight_preview: bool = False,
    highlight_style: str = 'default',
    incremental: bool = False,
    cli_style: dict[str, str] | None = None,
) -> None:
    buffer = event.current_buffer
    history = buffer.history

    fzf = Fzf()

    if incremental or not fzf.is_available() or not isinstance(history, FileHistoryWithTimestamp):
        # Fallback to default reverse incremental search
        search.start_search(direction=search.SearchDirection.BACKWARD)
        return

    history_items_with_timestamp = history.load_history_with_timestamp()

    formatted_history_items = []
    original_history_items = []
    seen = {}
    for item, timestamp in history_items_with_timestamp:
        formatted_item = re.sub(r'\s+', ' ', item)
        timestamp = timestamp.split(".")[0] if "." in timestamp else timestamp
        if formatted_item in seen:
            continue
        seen[formatted_item] = True
        formatted_history_items.append(f"{timestamp}  {formatted_item}")
        original_history_items.append(item)

    options = [
        '--info=hidden',
        '--scheme=history',
        '--tiebreak=index',
        '--bind=ctrl-r:up,alt-r:up',
        '--preview-window=down:wrap:nohidden',
        '--no-height',
    ]

    if highlight_preview and which('pygmentize'):
        options.append(f'--preview=printf \'%s\' {{}} | {highlight_command(highlight_style, cli_style or {})}')
    else:
        options.append('--preview=printf \'%s\' {}')

    result = fzf.prompt(
        formatted_history_items,
        options=options,
    )
    safe_invalidate_display(event.app)

    if result:
        selected_index = formatted_history_items.index(result)
        buffer.text = original_history_items[selected_index]
        buffer.cursor_position = len(buffer.text)
