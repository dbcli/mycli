from __future__ import annotations

import os
import sys
import time
from typing import TYPE_CHECKING

import click
import prompt_toolkit
from prompt_toolkit.shortcuts import ProgressBar
from prompt_toolkit.shortcuts.progress_bar import formatters as progress_bar_formatters
import pymysql
from yaspin import yaspin

from mycli.compat import tty_path
from mycli.packages.sql_result.sql_result import QueryError
from mycli.packages.utils.batch_utils import statements_from_filehandle
from mycli.packages.utils.interactive_utils import confirm_destructive_query
from mycli.packages.utils.sql_utils import is_destructive

if TYPE_CHECKING:
    from mycli.client import MyCli
    from mycli.main import CliArgs


class CheckpointReplayError(Exception):
    pass


def batch_file_encoding(batch_path: str) -> str | None:
    # Leave standard input to click, which picks the console encoding.
    # utf-8-sig drops a leading byte order mark, as the vendor client does.
    return None if batch_path == '-' else 'utf-8-sig'


def replay_checkpoint_file(
    batch_path: str,
    checkpoint_path: str | None,
    resume: bool,
    progress: bool = False,
) -> int:
    if not resume:
        return 0

    if checkpoint_path is None:
        return 0

    if not os.path.exists(checkpoint_path):
        return 0

    if batch_path == '-':
        raise CheckpointReplayError('--resume is incompatible with reading from the standard input.')

    completed_count = 0
    if progress:
        spinner = yaspin(text='replaying checkpoint', side='right', stream=sys.stderr)
        spinner.start()
    try:
        with (
            click.open_file(batch_path, encoding=batch_file_encoding(batch_path)) as batch_h,
            click.open_file(checkpoint_path, mode='r', encoding='utf-8-sig') as checkpoint_h,
        ):
            try:
                batch_gen = statements_from_filehandle(batch_h)
            except ValueError as e:
                if progress:
                    spinner.fail('✘')
                raise CheckpointReplayError(f'Error reading --batch file: {batch_path}: {e}') from None
            # Compare the checkpoint as text. It holds each statement as it ran,
            # without its custom delimiter, so it can't be split back apart.
            checkpoint_text = checkpoint_h.read().rstrip('\n')
            matched_chars = 0  # how much of the checkpoint the batch statements have accounted for
            while matched_chars < len(checkpoint_text):
                try:
                    batch_statement, _batch_counter = next(batch_gen)
                except StopIteration:
                    if progress:
                        spinner.fail('✘')
                    raise CheckpointReplayError('Checkpoint script longer than batch script.') from None
                except ValueError as e:
                    if progress:
                        spinner.fail('✘')
                    raise CheckpointReplayError(f'Error reading --batch file: {batch_path}: {e}') from None
                expected = batch_statement.rstrip('\n')
                statement_end = matched_chars + len(expected)
                if not checkpoint_text.startswith(expected, matched_chars) or checkpoint_text[statement_end : statement_end + 1] not in (
                    '',
                    '\n',
                ):
                    if progress:
                        spinner.fail('✘')
                    mismatch = checkpoint_text[matched_chars:].partition('\n')[0]
                    raise CheckpointReplayError(f'Statement mismatch: {mismatch}.')
                matched_chars = statement_end + 1
                completed_count += 1
            if progress:
                spinner.ok('✔')
    except ValueError as e:
        if progress:
            spinner.fail('✘')
        raise CheckpointReplayError(f'Error reading --checkpoint file: {checkpoint_path}: {e}') from None
    except FileNotFoundError as e:
        if progress:
            spinner.fail('✘')
        raise CheckpointReplayError(f'FileNotFoundError: {e}') from None
    except OSError as e:
        if progress:
            spinner.fail('✘')
        raise CheckpointReplayError(f'OSError: {e}') from None

    return completed_count


def dispatch_batch_statements(
    mycli: 'MyCli',
    cli_args: 'CliArgs',
    statements: str,
    batch_counter: int,
    header_printed: bool,
) -> bool:
    """Runs *statements*. Returns whether the batch has printed a header so far."""
    if header_printed:
        if cli_args.format == 'csv':
            mycli.main_formatter.format_name = 'csv-noheader'
        elif cli_args.format == 'tsv':
            mycli.main_formatter.format_name = 'tsv_noheader'
        elif cli_args.format == 'table':
            mycli.main_formatter.format_name = 'ascii'
        else:
            mycli.main_formatter.format_name = 'tsv'
    else:
        if cli_args.format == 'csv':
            mycli.main_formatter.format_name = 'csv'
        elif cli_args.format == 'tsv':
            mycli.main_formatter.format_name = 'tsv'
        elif cli_args.format == 'table':
            mycli.main_formatter.format_name = 'ascii'
        else:
            mycli.main_formatter.format_name = 'tsv'

    execution_confirmed: bool | None = True
    if cli_args.warn_batch and is_destructive(mycli.destructive_keywords, statements):
        try:
            # this seems to work, even though we are reading from stdin above
            sys.stdin = open(tty_path())
            execution_confirmed = confirm_destructive_query(mycli.destructive_keywords, statements)
        except (IOError, OSError) as e:
            mycli.logger.warning('Unable to open TTY as stdin.')
            raise e
    if execution_confirmed:
        if cli_args.throttle > 0 and batch_counter >= 1:
            time.sleep(cli_args.throttle)
        # Stop before a failed /source command is recorded in the checkpoint.
        results = mycli.run_query(statements, checkpoint=cli_args.checkpoint, new_line=True, raise_on_error=True)
        # statements such as USE or SET have no header, so it waits for the first result set
        header_printed = header_printed or any(result.header for result in results)
    return header_printed


def main_batch_with_progress_bar(mycli: 'MyCli', cli_args: 'CliArgs') -> int:
    goal_statements = 0
    if cli_args.batch is None:
        return 1
    if not sys.stdin.isatty() and cli_args.batch != '-':
        click.secho('Ignoring STDIN since --batch was also given.', err=True, fg='yellow')
    if os.path.exists(cli_args.batch) and not os.path.isfile(cli_args.batch):
        click.secho('--progress is only compatible with a plain file.', err=True, fg='red')
        return 1
    try:
        completed_statement_count = replay_checkpoint_file(cli_args.batch, cli_args.checkpoint, cli_args.resume, progress=True)
        batch_count_h = click.open_file(cli_args.batch, encoding=batch_file_encoding(cli_args.batch))
        with yaspin(text='validating batch    ', side='right', stream=sys.stderr) as spinner:
            for _statement, _counter in statements_from_filehandle(batch_count_h):
                goal_statements += 1
            spinner.ok('✔')
        batch_count_h.close()
        batch_h = click.open_file(cli_args.batch, encoding=batch_file_encoding(cli_args.batch))
        batch_gen = statements_from_filehandle(batch_h)
    except (OSError, FileNotFoundError):
        click.secho(f'Failed to open --batch file: {cli_args.batch}', err=True, fg='red')
        return 1
    except ValueError as e:
        click.secho(f'Error reading --batch file: {cli_args.batch}: {e}', err=True, fg='red')
        return 1
    except CheckpointReplayError as e:
        name = cli_args.checkpoint if cli_args.checkpoint else 'None'
        click.secho(f'Error replaying --checkpoint file: {name}: {e}', err=True, fg='red')
        return 1
    # a resumed batch never prints a header
    header_printed = completed_statement_count > 0
    try:
        if goal_statements:
            pb_style = prompt_toolkit.styles.Style.from_dict({'bar-a': 'reverse'})
            custom_formatters = [
                progress_bar_formatters.Bar(start='running queries      [', end=']', sym_a=' ', sym_b=' ', sym_c=' '),
                progress_bar_formatters.Text(' '),
                progress_bar_formatters.Progress(),
                progress_bar_formatters.Text(' '),
                progress_bar_formatters.Text('eta ', style='class:time-left'),
                progress_bar_formatters.TimeLeft(),
                progress_bar_formatters.Text(' ', style='class:time-left'),
            ]
            err_output = prompt_toolkit.output.create_output(stdout=sys.stderr, always_prefer_tty=True)
            with ProgressBar(style=pb_style, formatters=custom_formatters, output=err_output) as pb:
                for _pb_counter in pb(range(goal_statements)):
                    statement, statement_counter = next(batch_gen)
                    if statement_counter < completed_statement_count:
                        continue
                    header_printed = dispatch_batch_statements(mycli, cli_args, statement, statement_counter, header_printed)
    except (ValueError, StopIteration, IOError, OSError, pymysql.err.Error, QueryError) as e:
        click.secho(str(e), err=True, fg='red')
        return 1
    finally:
        batch_h.close()
    return 0


def main_batch_without_progress_bar(mycli: 'MyCli', cli_args: 'CliArgs') -> int:
    if cli_args.batch is None:
        return 1
    if not sys.stdin.isatty() and cli_args.batch != '-':
        click.secho('Ignoring STDIN since --batch was also given.', err=True, fg='red')
    try:
        completed_statement_count = replay_checkpoint_file(cli_args.batch, cli_args.checkpoint, cli_args.resume)
        batch_h = click.open_file(cli_args.batch, encoding=batch_file_encoding(cli_args.batch))
    except (OSError, FileNotFoundError):
        click.secho(f'Failed to open --batch file: {cli_args.batch}', err=True, fg='red')
        return 1
    except CheckpointReplayError as e:
        name = cli_args.checkpoint if cli_args.checkpoint else 'None'
        click.secho(f'Error replaying --checkpoint file: {name}: {e}', err=True, fg='red')
        return 1
    # a resumed batch never prints a header
    header_printed = completed_statement_count > 0
    try:
        for statement, counter in statements_from_filehandle(batch_h):
            if counter < completed_statement_count:
                continue
            header_printed = dispatch_batch_statements(mycli, cli_args, statement, counter, header_printed)
    except (ValueError, StopIteration, IOError, OSError, pymysql.err.Error, QueryError) as e:
        click.secho(str(e), err=True, fg='red')
        return 1
    finally:
        batch_h.close()
    return 0


def main_batch_from_stdin(mycli: 'MyCli', cli_args: 'CliArgs') -> int:
    header_printed = False
    try:
        for statement, counter in statements_from_filehandle(sys.stdin):
            header_printed = dispatch_batch_statements(mycli, cli_args, statement, counter, header_printed)
    except (ValueError, StopIteration, IOError, OSError, pymysql.err.Error, QueryError) as e:
        click.secho(str(e), err=True, fg='red')
        return 1
    return 0
