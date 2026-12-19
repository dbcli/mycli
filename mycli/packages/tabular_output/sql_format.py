"""Format adapter for sql."""

from __future__ import annotations

from typing import Generator, Union

from cli_helpers.tabular_output import TabularOutputFormatter

from mycli.packages.utils.sql_utils import extract_tables_from_complete_statements

supported_formats = (
    "sql-insert",
    "sql-update",
    "sql-update-1",
    "sql-update-2",
)

preprocessors = ()

formatter: TabularOutputFormatter


def escape_for_sql_statement(value: Union[bytes, str]) -> str:
    if isinstance(value, bytes):
        # MySQL rejects "0x" with no digits.
        return f"0x{value.hex()}" if value else "X''"
    else:
        return formatter.mycli.sql_execute.conn.escape(value)


def quote_identifier(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def key_condition(name: str, value: Union[bytes, str, None]) -> str:
    # "= NULL" never matches a row, so a NULL key needs "IS NULL".
    if value is None:
        return f'{quote_identifier(name)} IS NULL'
    return f'{quote_identifier(name)} = {escape_for_sql_statement(value)}'


def adapter(data: list[str], headers: list[str], table_format: Union[str, None] = None, **kwargs) -> Generator[str, None, None]:
    tables = extract_tables_from_complete_statements(formatter.query)
    if len(tables) > 0:
        table = tables[0]
        if table[0]:
            table_name = f'{quote_identifier(table[0])}.{quote_identifier(table[1])}'
        else:
            table_name = quote_identifier(table[1])
    else:
        table_name = "`DUAL`"
    if table_format == "sql-insert":
        h = ", ".join(quote_identifier(header) for header in headers)
        prefix = "  "
        for d in data:
            # Emit the header lazily, as INSERT without any rows is not valid SQL.
            if prefix == "  ":
                yield f'INSERT INTO {table_name} ({h}) VALUES'
            values = ", ".join(escape_for_sql_statement(v) for i, v in enumerate(d))
            yield f'{prefix}({values})'
            if prefix == "  ":
                prefix = ", "
        if prefix == ", ":
            yield ";"
    if table_format and table_format.startswith("sql-update"):
        s = table_format.split("-")
        keys = 1
        if len(s) > 2:
            keys = int(s[-1])
        # With every column used as a key there is nothing to SET, and
        # "UPDATE ... SET WHERE ..." is not valid SQL.
        if len(headers) <= keys:
            return
        for d in data:
            yield f'UPDATE {table_name} SET'
            prefix = "  "
            for i, v in enumerate(d[keys:], keys):
                yield f'{prefix}{quote_identifier(headers[i])} = {escape_for_sql_statement(v)}'
                if prefix == "  ":
                    prefix = ", "
            where = (key_condition(headers[i], d[i]) for i in range(keys))
            yield f'WHERE {" AND ".join(where)};'


def register_new_formatter(tof: TabularOutputFormatter):
    global formatter
    formatter = tof
    for sql_format in supported_formats:
        tof.register_new_formatter(sql_format, adapter, preprocessors, {"table_format": sql_format})
