from __future__ import annotations

import re
from typing import Generator

import sqlparse

from mycli.packages.sql_result.sql_result import SQLResult
from mycli.packages.utils.sqlparse_utils import is_single_statement, use_mysql_lexer_patterns

sqlparse.engine.grouping.MAX_GROUPING_DEPTH = None  # type: ignore[assignment]
sqlparse.engine.grouping.MAX_GROUPING_TOKENS = None  # type: ignore[assignment]
use_mysql_lexer_patterns()


class DelimiterCommand:
    def __init__(self) -> None:
        self._delimiter = ";"

    def _split(self, sql: str) -> Generator[str, None, None]:
        """Temporary workaround until sqlparse.split() learns about custom
        delimiters."""

        # The consumer may change the delimiter between the statements.
        delimiter = self._delimiter
        placeholder = "\ufffc"  # unicode object replacement character
        delimiter_placeholder = "\ufffb"  # interlinear annotation terminator

        if delimiter == ";":
            yield from self._split_lazily(sql)
            return

        # We must find strings that original sql does not contain.
        # Most likely, our placeholders are enough, but if not, keep looking
        while placeholder in sql:
            placeholder += placeholder[0]
        while delimiter_placeholder in sql:
            delimiter_placeholder += delimiter_placeholder[0]
        # Replace the delimiter first, since it may contain a semicolon, e.g. ";;".
        sql = sql.replace(delimiter, delimiter_placeholder)
        sql = sql.replace(";", placeholder)
        sql = sql.replace(delimiter_placeholder, ";")

        for stmt in self._split_lazily(sql):
            yield stmt.replace(";", delimiter).replace(placeholder, ";")

    @staticmethod
    def _split_lazily(sql: str) -> Generator[str, None, None]:
        """Yield what sqlparse.split() returns, reading only as far as needed."""

        # Text with more DELIMITER commands is split again after each of them, so
        # don't read all of it to find out if it is a single statement.
        if "delimiter" not in sql.lower() and is_single_statement(sql):
            if sql.strip():
                yield sql.strip()
            return

        for stmt in sqlparse.engine.FilterStack().run(sql):
            yield str(stmt).strip()

    def _match_command(self, input_str: str, position: int) -> re.Match[str] | None:
        """Match a DELIMITER command, and the current delimiter if it follows."""

        delimiter = re.escape(self._delimiter)
        # The current delimiter ends the command in "DELIMITER ;//", but it is
        # a part of the new one in "DELIMITER ;;".
        argument = rf'''(['"]).*?\2|(?!{delimiter})\S+?|\S+'''
        command = rf'\s*(/?delimiter\s+(?:{argument}))(?:\s*{delimiter})?(?!\S)'
        return re.compile(command, re.IGNORECASE).match(input_str, position)

    def queries_iter(self, input_str: str) -> Generator[str, None, None]:
        """Iterate over queries in the input string."""

        position = 0
        queries = self._split(input_str)
        while True:
            delimiter = self._delimiter
            # Splitting may cut a DELIMITER command short, so match it whole.
            command = self._match_command(input_str, position)
            if command:
                position = command.end()
                yield command.group(1)
            else:
                sql = next(queries, None)
                if sql is None:
                    return
                position = input_str.index(sql, position) + len(sql)
                yield sql.removesuffix(delimiter)

            # What follows was split by the old delimiter.  Split the original
            # input again, as joining the queries would lose its line breaks.
            if command or self._delimiter != delimiter:
                queries = self._split(input_str[position:])

    def set(self, arg: str, **_) -> list[SQLResult]:
        """Change delimiter.

        Since `arg` is everything that follows the DELIMITER token
        after sqlparse (it may include other statements separated by
        the new delimiter), we want to set the delimiter to the first
        word of it.

        """
        # A quoted delimiter, such as ";;", is taken without its quotes.
        match = arg and re.match(r"""\s*(?:(['"])(.*?)\1|(\S+))""", arg)
        delimiter = match and (match.group(2) if match.group(1) else match.group(3))
        if not delimiter:
            message = "Missing required argument, delimiter"
            return [SQLResult(status=message)]

        if delimiter.lower() == "delimiter":
            return [SQLResult(status='Invalid delimiter "delimiter"')]

        self._delimiter = delimiter
        return [SQLResult(status=f'Changed delimiter to {delimiter}')]

    @property
    def current(self) -> str:
        return self._delimiter
