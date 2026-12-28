from __future__ import annotations

import builtins
from dataclasses import dataclass
import datetime
import decimal
import fractions
from io import BytesIO
import os
import tempfile
from types import CodeType
from typing import TYPE_CHECKING, Any, Iterable, Sequence

from pymysql.constants import FIELD_TYPE, FLAG
from pymysql.cursors import Cursor
import sqlglot

from mycli.packages.redirection.hybrid_redirection import (
    RedirectDialect,
    ShellRedirect,
    find_token_indices,
    parse_shell_redirect,
    tokenize_shell_suffix,
)
from mycli.packages.special_commands.delimiter_command import DelimiterCommand
from mycli.packages.sql_result.sql_result import SQLResult
from mycli.packages.utils.terminator import HORIZONTAL, find_terminator, split_terminator
from mycli.types import ImageProtocol, OutputMode

if TYPE_CHECKING:
    from polars.datatypes import DataType

delimiter_command = DelimiterCommand()
PLOT_FORMATS = ('png', 'pdf', 'svg', 'html')
PARQUET_QUERY_METADATA_KEY = 'mycli_query'
# todo what about temporal intervals?
DATETIME_FIELD_TYPES = {
    FIELD_TYPE.DATETIME,
    FIELD_TYPE.TIMESTAMP,
}
DATE_FIELD_TYPES = {
    FIELD_TYPE.DATE,
    FIELD_TYPE.NEWDATE,
}
TIME_FIELD_TYPES = {
    FIELD_TYPE.TIME,
}
NULL_FIELD_TYPES = {
    FIELD_TYPE.NULL,
}
FLOAT_FIELD_TYPES = {
    FIELD_TYPE.FLOAT,
    FIELD_TYPE.DOUBLE,
}
DECIMAL_FIELD_TYPES = {
    FIELD_TYPE.DECIMAL,
    FIELD_TYPE.NEWDECIMAL,
}
BINARY_FIELD_TYPES = {
    FIELD_TYPE.BIT,
    FIELD_TYPE.GEOMETRY,
}
STRING_BINARY_FIELD_TYPES = {
    FIELD_TYPE.VARCHAR,
    FIELD_TYPE.VAR_STRING,
    FIELD_TYPE.STRING,
    FIELD_TYPE.TINY_BLOB,
    FIELD_TYPE.MEDIUM_BLOB,
    FIELD_TYPE.LONG_BLOB,
    FIELD_TYPE.BLOB,
}
STRING_FIELD_TYPES = {
    FIELD_TYPE.ENUM,
    FIELD_TYPE.JSON,
    FIELD_TYPE.SET,
}


class PolarsTransformError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PolarsPipeline:
    sql: str
    expression: str | None
    output_path: str | None
    output_mode: OutputMode
    shell_redirect: ShellRedirect | None = None


@dataclass(frozen=True, slots=True)
class PolarsTransform:
    sql: str
    expression: str | None
    code: CodeType
    polars: Any
    altair: Any | None


def _unique_column_names(names: list[str]) -> list[str]:
    """Number repeated names, since Polars needs unique column names but MySQL does not."""
    taken = set(names)
    seen: set[str] = set()
    unique_names = []
    for name in names:
        unique_name = name
        suffix = 1
        while unique_name in seen or (suffix > 1 and unique_name in taken):
            unique_name = f'{name}_{suffix}'
            suffix += 1
        seen.add(unique_name)
        unique_names.append(unique_name)
    return unique_names


def _is_coerceable_scalarish(value: Any) -> bool:
    # pretend str/bytes are scalars
    return isinstance(
        value,
        (
            bool,
            int,
            float,
            complex,
            bytes,
            str,
            datetime.date,
            datetime.datetime,
            datetime.time,
            datetime.timedelta,
            decimal.Decimal,
            fractions.Fraction,
        ),
    )


def parse_polars_transform(command: str) -> PolarsPipeline | None:
    """Parse a SQL statement with optional Polars transform and file output."""
    try:
        tokens = sqlglot.tokenize(command, read=RedirectDialect)
    except sqlglot.errors.TokenError as exc:
        raise PolarsTransformError(f'Unable to parse Polars transform: {exc}') from exc

    pipe_index, parquet_index = _pipeline_operator_indexes(command, tokens)

    shell_indexes = find_token_indices(tokens)['true_dollar']
    if shell_indexes:
        suffix = command[tokens[shell_indexes[0]].start :]
        try:
            shell_tokens = tokenize_shell_suffix(suffix)
        except sqlglot.errors.TokenError as exc:
            raise PolarsTransformError(f'Unable to parse shell redirection: {exc}') from exc
        shell_operators = _pipeline_operator_indexes(suffix, shell_tokens)
        if any(index is not None for index in shell_operators):
            raise PolarsTransformError('Shell redirections must follow all transform stages.')
    if pipe_index is None and parquet_index is None:
        return None
    shell_redirect = None
    if shell_indexes:
        shell_index = shell_indexes[0]
        if parquet_index is not None:
            raise PolarsTransformError('The ".>" operator cannot be combined with shell redirection.')
        shell_start = tokens[shell_index].start
        try:
            shell_redirect = parse_shell_redirect(command[shell_start:])
        except (ValueError, sqlglot.errors.TokenError) as exc:
            raise PolarsTransformError(str(exc)) from exc
        command = command[:shell_start].rstrip()
    if parquet_index is not None and pipe_index is not None and parquet_index < pipe_index:
        raise PolarsTransformError('The ".>" operator must follow the ".|" operator.')

    first_index = pipe_index if pipe_index is not None else parquet_index
    assert first_index is not None
    sql = command[: tokens[first_index].start].strip().removesuffix(delimiter_command.current).rstrip()
    expression: str | None = None
    output_path: str | None = None
    if pipe_index is not None:
        pipe_operator = tokens[pipe_index + 1]
        expression_end = tokens[parquet_index].start if parquet_index is not None else len(command)
        expression = command[pipe_operator.end + 1 : expression_end].strip().removesuffix(delimiter_command.current).rstrip()
    if parquet_index is not None:
        parquet_operator = tokens[parquet_index + 1]
        output_path = command[parquet_operator.end + 1 :].strip()
        output_path = output_path.removesuffix(delimiter_command.current).rstrip()
        output_path = output_path.removesuffix(HORIZONTAL.text).rstrip()

    found = [terminator for value in (sql, expression, output_path) if value is not None and (terminator := find_terminator(value))]
    has_explorer = any(terminator.explorer for terminator in found)
    has_expanded = any(terminator.expanded for terminator in found)
    if output_path is not None and (has_explorer or has_expanded):
        raise PolarsTransformError('File saves cannot use special display terminators.')
    if has_explorer:
        output_mode: OutputMode = 'explorer'
    elif has_expanded:
        output_mode = 'expanded'
    else:
        output_mode = 'tabular'

    if shell_redirect is not None and output_mode == 'explorer':
        raise PolarsTransformError('Explorer output cannot be combined with shell redirection.')

    sql, _terminator = split_terminator(sql)
    if expression is not None:
        expression, _terminator = split_terminator(expression)

    if not sql:
        raise PolarsTransformError('Polars transforms require a SQL statement.')
    if expression is not None and not expression:
        raise PolarsTransformError('Polars transforms require a Python expression.')
    if output_path is not None:
        if not output_path:
            raise PolarsTransformError('File saves require a destination path.')
        output_path = _parse_output_path(output_path)
    _validate_sql(sql)
    return PolarsPipeline(
        sql=sql,
        expression=expression,
        output_path=output_path,
        output_mode=output_mode,
        shell_redirect=shell_redirect,
    )


def _pipeline_operator_indexes(
    command: str,
    tokens: list[sqlglot.Token],
    *,
    require_operands: bool = True,
) -> tuple[int | None, int | None]:
    """Locate transform and redirect operators in tokenized command text."""

    pipe_index: int | None = None
    parquet_index: int | None = None
    for index, token in enumerate(tokens[:-1]):
        following = tokens[index + 1]
        if token.token_type != sqlglot.TokenType.DOT:
            continue
        if token.start == 0 or not command[token.start - 1].isspace():
            continue
        if following.token_type not in (sqlglot.TokenType.PIPE, sqlglot.TokenType.GT):
            continue
        if following.end + 1 >= len(command) and require_operands:
            if following.token_type == sqlglot.TokenType.PIPE:
                raise PolarsTransformError('Polars transforms require a Python expression.')
            raise PolarsTransformError('File saves require a destination path.')
        if following.end + 1 < len(command) and not command[following.end + 1].isspace():
            continue
        if following.token_type == sqlglot.TokenType.PIPE:
            if pipe_index is not None:
                raise PolarsTransformError('Polars transforms support only one ".|" operator.')
            pipe_index = index
        else:
            if parquet_index is not None:
                raise PolarsTransformError('File saves support only one ".>" operator.')
            parquet_index = index
    return pipe_index, parquet_index


def _parse_output_path(path: str) -> str:
    if path[0] in ("'", '"'):
        if len(path) < 2 or path[-1] != path[0]:
            raise PolarsTransformError('File save paths must use matching quotes.')
        path = path[1:-1]
    elif any(character.isspace() for character in path):
        raise PolarsTransformError('File save paths containing spaces must be quoted.')
    if not path.lower().endswith(('.parquet', '.png', '.pdf', '.svg', '.html')):
        raise PolarsTransformError('File save paths must end in ".parquet", ".png", ".pdf", ".svg", or ".html".')
    return path


def _plot_format_for_path(path: str) -> str | None:
    path = path.lower()
    return next((plot_format for plot_format in PLOT_FORMATS if path.endswith(f'.{plot_format}')), None)


def _validate_sql(sql: str) -> None:
    try:
        statements = sqlglot.parse(sql, read='mysql')
    except sqlglot.errors.ParseError as exc:
        raise PolarsTransformError(f'Unable to parse SQL before Polars transform: {exc}') from exc
    if len(statements) != 1:
        raise PolarsTransformError('Polars transforms support exactly one SQL statement.')


def prepare_polars_transform(sql: str, expression: str | None) -> PolarsTransform:
    """Compile a transform expression and load its optional dependency."""
    try:
        code = (
            compile(expression, '<mycli Polars transform>', 'eval')
            if expression is not None
            else compile('df', '<mycli Polars transform>', 'eval')
        )
    except SyntaxError as exc:
        raise PolarsTransformError(f'Invalid Polars transform expression: "{expression}": {exc.msg}') from exc
    return PolarsTransform(
        sql=sql,
        expression=expression,
        code=code,
        polars=_load_polars(),
        altair=_load_altair() if expression is not None else None,
    )


def _load_polars() -> Any:
    try:
        import polars as pl
    except ImportError as exc:
        raise PolarsTransformError("Polars transforms require Polars to be installed.") from exc
    return pl


def _load_altair() -> Any:
    try:
        import altair as alt
    except ImportError as exc:
        raise PolarsTransformError("Polars transforms require Altair to be installed.") from exc
    return alt


def _load_vl_convert() -> None:
    try:
        import vl_convert  # noqa: F401
    except ImportError as exc:
        raise PolarsTransformError('Altair plot rendering requires vl-convert-python. Install mycli[dataframe].') from exc


def run_polars_transform(
    transform: PolarsTransform,
    results: Iterable[SQLResult],
    output_path: str | None = None,
    *,
    original_query: str | None = None,
    image_protocol: ImageProtocol = 'none',
    plot_scale_factor: float = 1.0,
    plot_ppi: int = 200,
    plot_theme: str = 'carbong90',
    allow_plots: bool = True,
) -> SQLResult:
    iterator = iter(results)
    try:
        result = next(iterator)
    except StopIteration as exc:
        raise PolarsTransformError('Polars transforms require a tabular SQL result.') from exc

    # Read these first.  After a CALL, looking for the next result moves the cursor away from this one.
    rows = [] if result.rows is None else list(result.rows)
    description = result.rows.description if isinstance(result.rows, Cursor) else None
    converters = getattr(getattr(result.rows, '_result', None), 'converters', ())
    fields = getattr(getattr(result.rows, '_result', None), 'fields', ())

    try:
        next(iterator)
    except StopIteration:
        pass
    else:
        raise PolarsTransformError('Polars transforms do not support multiple result sets.')

    if not isinstance(result.header, list) or result.rows is None:
        raise PolarsTransformError('Polars transforms require a tabular SQL result.')

    column_names = _unique_column_names(result.header)

    if description is not None:
        # should be faster than inferring

        def get_polars_dtype(field_index: int, mysql_type: int) -> DataType | None:
            # nulls
            if mysql_type in NULL_FIELD_TYPES:
                return transform.polars.Null

            # decimals
            if mysql_type in DECIMAL_FIELD_TYPES:
                if field_index >= len(fields):
                    return None
                field = fields[field_index]
                length = getattr(field, 'length', None)
                scale = getattr(field, 'scale', None)
                flags = getattr(field, 'flags', None)
                if type(length) is not int or type(scale) is not int or type(flags) is not int:
                    return None
                # Protocol widths include the decimal point and, for signed fields, the sign.
                precision = length - (1 if scale > 0 else 0) - (0 if flags & FLAG.UNSIGNED else 1)
                if not 1 <= precision <= 38 or not 0 <= scale <= precision:
                    return None
                return transform.polars.Decimal(precision=precision, scale=scale)

            # stings and blobs
            if mysql_type in STRING_FIELD_TYPES:
                return transform.polars.String
            if mysql_type in BINARY_FIELD_TYPES:
                return transform.polars.Binary
            if mysql_type in STRING_BINARY_FIELD_TYPES:
                if field_index >= len(converters):
                    return None
                # PyMySQL resolves charset and use_unicode into a per-column encoding.
                encoding, _converter = converters[field_index]
                # todo should "encoding" be only if utf8mb4? testing worked with a latin1
                # column under two connection charsets, but checks were not extensive
                return transform.polars.String if encoding is not None else transform.polars.Binary

            # temporal units
            if mysql_type in DATETIME_FIELD_TYPES:
                return transform.polars.Datetime
            if mysql_type in DATE_FIELD_TYPES:
                return transform.polars.Date
            if mysql_type in TIME_FIELD_TYPES:
                return transform.polars.Time

            # floats
            # use wider than expected float types so that ordinary transform arithmetic such as df.sum()
            # does not overflow Polars widths
            if mysql_type in FLOAT_FIELD_TYPES:
                return transform.polars.Float64

            # integers
            # use wider than expected integer types so that ordinary transform arithmetic such as df.sum()
            # does not overflow Polars widths
            if mysql_type == FIELD_TYPE.YEAR:
                return transform.polars.Int64
            if mysql_type in (FIELD_TYPE.TINY, FIELD_TYPE.SHORT, FIELD_TYPE.LONG, FIELD_TYPE.INT24):
                return transform.polars.Int64
            if mysql_type == FIELD_TYPE.LONGLONG:
                if field_index >= len(fields):
                    return None
                return transform.polars.UInt64 if fields[field_index].flags & FLAG.UNSIGNED else transform.polars.Int64

            # fallback to inference
            return None

        polars_types = [get_polars_dtype(field_index, tup[1]) for field_index, tup in enumerate(description)]

        # MySQL zero/invalid dates are decoded as strings rather than temporal values.
        #
        # This is subtle: we use the Polars temporal DataTypes to identify the fields of
        # interest, but the native Python "str" type to detect invalid dates which have been
        # elsewhere stringified.  Then, when needed, we set the schema value for the field
        # to the _Polars_ String type, but then uniformly stringify the rest of the date values
        # using _native Python_ str.  transform.polars.String is a type, not a constructor for
        # Polars strings.
        string_dates = {
            index
            for index, dtype in enumerate(polars_types)
            if dtype
            in (
                transform.polars.Date,
                transform.polars.Datetime,
                transform.polars.Time,
            )
            and any(isinstance(row[index], str) for row in rows)
        }
        if string_dates:
            for index in string_dates:
                polars_types[index] = transform.polars.String
            rows = [
                tuple(str(value) if index in string_dates and value is not None else value for index, value in enumerate(row))
                for row in rows
            ]

        schema = list(zip(column_names, polars_types, strict=True))
        dataframe = transform.polars.DataFrame(rows, schema=schema, orient='row', infer_schema_length=None)
    else:
        dataframe = transform.polars.DataFrame(rows, schema=column_names, orient='row', infer_schema_length=None)

    try:
        value = eval(
            transform.code,
            {
                '__builtins__': builtins,
                'df': dataframe,
                'pl': transform.polars,
                'alt': transform.altair,
            },
        )
    except Exception as exc:
        raise PolarsTransformError(f'Polars expression failed: {type(exc).__name__}: {exc}') from exc

    if _is_coerceable_scalarish(value):
        try:
            value = transform.polars.DataFrame([value], schema=[str(value)])
        except Exception as exc:
            raise PolarsTransformError(f'Unable to render scalar as DataFrame: {type(exc).__name__}: {exc}') from exc
    elif isinstance(value, dict):
        try:
            value = transform.polars.DataFrame(value)
        except Exception as exc:
            raise PolarsTransformError(f'Unable to render dictionary as DataFrame: {type(exc).__name__}: {exc}') from exc
    elif isinstance(value, Sequence):
        try:
            value = transform.polars.Series(value, strict=False)
        except Exception as exc:
            raise PolarsTransformError(f'Unable to render Sequence as Series: {type(exc).__name__}: {exc}') from exc

    if isinstance(value, transform.polars.DataFrame):
        if output_path is not None:
            if not output_path.lower().endswith('.parquet'):
                raise PolarsTransformError('Polars DataFrame results can only be written to ".parquet" files.')
            try:
                _write_parquet(value, output_path, original_query or transform.sql)
            except Exception as exc:
                raise PolarsTransformError(f'Unable to write Parquet file "{output_path}": {type(exc).__name__}: {exc}') from exc
            return SQLResult(status=f'Wrote {len(value)} rows to {output_path}.')
        return SQLResult(header=list(value.columns), rows=list(value.iter_rows()))
    elif isinstance(value, transform.polars.Series):
        column_name = value.name or 'value'
        if output_path is not None:
            if not output_path.lower().endswith('.parquet'):
                raise PolarsTransformError('Polars Series results can only be written to ".parquet" files.')
            try:
                series_dataframe = value.rename(column_name).to_frame()
                _write_parquet(series_dataframe, output_path, original_query or transform.sql)
            except Exception as exc:
                raise PolarsTransformError(f'Unable to write Parquet file "{output_path}": {type(exc).__name__}: {exc}') from exc
            return SQLResult(status=f'Wrote {len(series_dataframe)} rows to {output_path}.')
        return SQLResult(header=[column_name], rows=[(item,) for item in value])
    elif transform.altair is not None and isinstance(value, transform.altair.TopLevelMixin):
        if not allow_plots:
            raise PolarsTransformError('Altair plots cannot use shell redirection. Use ".>" to save a plot file.')
        plot_format = _plot_format_for_path(output_path) if output_path is not None else None
        if output_path is not None and plot_format is None:
            raise PolarsTransformError('Altair plots can only be written to ".png", ".pdf", ".svg", or ".html" files.')
        if output_path is None and image_protocol == 'none':
            return SQLResult(status='image_protocol is unset in ~/.myclirc. Inline plotting is disabled.')
        if plot_format != 'html':
            _load_vl_convert()
        try:
            transform.altair.theme.enable(plot_theme)
        except Exception as exc:
            raise PolarsTransformError(f'Unable to enable Altair plot theme "{plot_theme}": {type(exc).__name__}: {exc}') from exc
        if output_path is not None:
            assert plot_format is not None
            save_kwargs: dict[str, Any] = {
                'format': plot_format,
            }
            if plot_format != 'html':
                save_kwargs['scale_factor'] = plot_scale_factor
            if plot_format == 'png':
                save_kwargs['ppi'] = plot_ppi
            try:
                value.save(os.path.expanduser(output_path), **save_kwargs)
            except Exception as exc:
                raise PolarsTransformError(
                    f'Unable to write {plot_format.upper()} file "{output_path}": {type(exc).__name__}: {exc}'
                ) from exc
            output_kind = 'document' if plot_format == 'html' else 'image'
            return SQLResult(status=f'Wrote {plot_format.upper()} {output_kind} to {output_path}.')
        png = BytesIO()
        try:
            value.save(
                png,
                format='png',
                scale_factor=plot_scale_factor,
                ppi=plot_ppi,
            )
        except Exception as exc:
            raise PolarsTransformError(f'Unable to render Altair plot: {type(exc).__name__}: {exc}') from exc
        return SQLResult(image=png.getvalue(), image_protocol=image_protocol)
    elif value is None:
        return SQLResult()

    return SQLResult(status=f'Nothing could be displayed for return type: {type(value)}')


def _write_parquet(dataframe: Any, parquet_path: str, original_query: str) -> None:
    # Write to a temporary file first, so a failed write does not truncate an existing file.
    parquet_path = os.path.realpath(os.path.expanduser(parquet_path))
    with tempfile.TemporaryDirectory(dir=os.path.dirname(parquet_path)) as temp_directory:
        temp_path = os.path.join(temp_directory, os.path.basename(parquet_path))
        dataframe.write_parquet(temp_path, metadata={PARQUET_QUERY_METADATA_KEY: original_query})
        os.replace(temp_path, parquet_path)
