from __future__ import annotations

from typing import IO, TYPE_CHECKING, Any

import click
from pymysql.cursors import Cursor

from mycli.packages import special_commands
from mycli.packages.completion.sql_completer import SQLCompleter
from mycli.packages.sql_result.sql_result import SQLResult


class QueryError(Exception):
    """An error reported while consuming query results."""


class ClientQueryMixin:
    # Set in batch mode while no statement has returned a result set to put the header on.
    batch_header_pending = False

    if TYPE_CHECKING:
        schema_prefetcher: Any
        sql_execute: Any
        _completer_lock: Any
        completer: Any
        completion_refresher: Any
        smart_completion: bool
        main_formatter: Any
        redirect_formatter: Any
        explorer_formatter: Any
        prompt_session: Any
        null_string: str | None
        numeric_alignment: str | None
        binary_display: str | None
        query_history: list[Any]
        checkpoint: IO | None

        def log_query(self, query: str) -> None: ...
        def log_output(self, output: str) -> None: ...
        def format_sqlresult(self, *args: Any, **kwargs: Any) -> Any: ...

    def refresh_completions(self, reset: bool = False) -> list[SQLResult]:
        special_commands.clear_llm_cache()
        # Cancel any in-flight schema prefetch before the completer is
        # replaced.  Loaded-schema bookkeeping is intentionally preserved
        # so switching between already-loaded schemas does not re-fetch.
        self.schema_prefetcher.stop()

        assert self.sql_execute is not None
        if reset:
            self.completion_refresher.stop()
            # Update the active completer's current-schema pointer right
            # away so unqualified completions reflect a schema switch
            # even before the background refresh finishes.
            with self._completer_lock:
                self.completer.set_dbname(self.sql_execute.dbname)
        self.completion_refresher.refresh(
            self.sql_execute,
            self._on_completions_refreshed,
            {
                "smart_completion": self.smart_completion,
                "supported_formats": self.main_formatter.supported_formats,
                "keyword_casing": self.completer.keyword_casing,
                "indexed_column_suffix": self.completer.indexed_column_suffix,
                "config_property_names": self.completer.config_property_names,
                'frecency_provider': self.completer.frecency_provider,
                'completion_match_order': self.completer.completion_match_order,
                'completion_tiebreaker': self.completer.completion_tiebreaker,
                'rapidfuzz_min_length': self.completer.rapidfuzz_min_length,
                'rapidfuzz_length_coverage': self.completer.rapidfuzz_length_coverage,
                'rapidfuzz_score_cutoff': self.completer.rapidfuzz_score_cutoff,
                'regex_match_distance': self.completer.regex_match_distance,
            },
        )

        return [SQLResult(status="Auto-completion refresh started in the background.")]

    def _on_completions_refreshed(self, new_completer: SQLCompleter) -> None:
        """Swap the completer object in cli with the newly created completer."""
        with self._completer_lock:
            new_completer.copy_other_schemas_from(self.completer, exclude=new_completer.dbname)
            # The F2 key may have changed this since startup.
            new_completer.smart_completion = self.completer.smart_completion
            self.completer = new_completer

        if self.prompt_session:
            # After refreshing, redraw the CLI to clear the statusbar
            # "Refreshing completions..." indicator
            self.prompt_session.app.invalidate()

        # Kick off background prefetch for any extra schemas configured
        # via ``prefetch_schemas_mode`` so users get cross-schema completions.
        self.schema_prefetcher.start_configured()

    def run_query(
        self,
        query: str,
        checkpoint: str | None = None,
        new_line: bool = True,
        raise_on_error: bool = False,
    ) -> bool:
        """Runs *query*. Returns whether it had a result set with a header."""
        assert self.sql_execute is not None
        self.log_query(query)
        if checkpoint and not self.checkpoint:
            self.checkpoint = click.open_file(checkpoint, mode='a', encoding='utf-8')
        results = self.sql_execute.run(query)
        wrote_header = False
        for result in results:
            wrote_header = wrote_header or bool(result.header)
            self.main_formatter.query = query
            self.redirect_formatter.query = query
            self.explorer_formatter.query = query
            if result.is_error and raise_on_error:
                message = result.status_plain or 'Query failed.'
                self.log_output(message)
                raise QueryError(message)
            output = self.format_sqlresult(
                result,
                is_expanded=special_commands.is_expanded_output(),
                is_redirected=special_commands.is_redirected(),
                null_string=self.null_string,
                numeric_alignment=self.numeric_alignment,
                binary_display=self.binary_display,
            )
            for line in output:
                self.log_output(line)
                click.echo(line, nl=new_line)

            # get and display warnings if enabled
            if special_commands.is_show_warnings_enabled() and isinstance(result.rows, Cursor) and result.rows.warning_count > 0:
                warnings = self.sql_execute.run("SHOW WARNINGS")
                for warning in warnings:
                    output = self.format_sqlresult(
                        warning,
                        is_expanded=special_commands.is_expanded_output(),
                        is_redirected=special_commands.is_redirected(),
                        null_string=self.null_string,
                        numeric_alignment=self.numeric_alignment,
                        binary_display=self.binary_display,
                        is_warnings_style=True,
                    )
                    for line in output:
                        click.echo(line, nl=new_line)
        if self.checkpoint:
            self.checkpoint.write(query.rstrip('\n') + '\n')
            self.checkpoint.flush()
        return wrote_header

    def get_last_query(self) -> str | None:
        """Get the last query executed or None."""
        return self.query_history[-1][0] if self.query_history else None
