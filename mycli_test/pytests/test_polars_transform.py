from __future__ import annotations

import datetime
from decimal import Decimal
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Sequence
from unittest.mock import MagicMock

from pymysql.constants import FIELD_TYPE, FLAG
from pymysql.cursors import Cursor, SSCursor
import pytest

from mycli.packages.dataframes import transform as polars_transform
from mycli.packages.dataframes.transform import (
    PolarsPipeline,
    PolarsTransform,
    PolarsTransformError,
    parse_polars_transform,
    prepare_polars_transform,
    run_polars_transform,
)
from mycli.packages.redirection.hybrid_redirection import ShellRedirect
from mycli.packages.special_commands import io_commands
from mycli.packages.sql_result.sql_result import SQLResult
from mycli.types import ImageProtocol, OutputMode


class FakeDataFrame:
    written_paths: list[str] = []
    written_dataframes: list['FakeDataFrame'] = []
    written_metadata: list[dict[str, str]] = []

    def __init__(
        self,
        rows: list[tuple[Any, ...]] | list[Any],
        schema: list[str],
        orient: str | None = None,
        *,
        infer_schema_length: int | None = 100,
    ) -> None:
        if orient is None:
            self.rows = [(value,) for value in rows]
        else:
            assert orient == 'row'
            self.rows = rows
        self.columns = schema
        self.parquet_paths: list[str] = []

    def iter_rows(self) -> Iterator[tuple[Any, ...]]:
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def write_parquet(self, path: str, *, metadata: dict[str, str]) -> None:
        Path(path).touch()
        self.parquet_paths.append(path)
        self.written_paths.append(path)
        self.written_dataframes.append(self)
        self.written_metadata.append(metadata)


class FakeSeries:
    def __init__(
        self,
        name: str | Sequence[Any],
        values: list[Any] | None = None,
        *,
        strict: bool = True,
    ) -> None:
        if values is None:
            self.name = ''
            self.values = list(name)
        else:
            assert isinstance(name, str)
            self.name = name
            self.values = values

    def __iter__(self) -> Iterator[Any]:
        return iter(self.values)

    def rename(self, name: str) -> 'FakeSeries':
        return FakeSeries(name, self.values)

    def to_frame(self) -> FakeDataFrame:
        return FakeDataFrame([(value,) for value in self.values], [self.name], 'row')


class FakePolars:
    DataFrame = FakeDataFrame
    Series = FakeSeries


class FailingDataFrame(FakeDataFrame):
    def write_parquet(self, path: str, *, metadata: dict[str, str]) -> None:
        raise OSError('disk full')


class FailingPolars:
    DataFrame = FailingDataFrame


class ScalarConstructionFailingDataFrame(FakeDataFrame):
    def __init__(
        self,
        rows: list[tuple[Any, ...]] | list[Any],
        schema: list[str],
        orient: str | None = None,
        *,
        infer_schema_length: int | None = 100,
    ) -> None:
        if orient is None:
            raise TypeError('invalid scalar')
        super().__init__(rows, schema, orient, infer_schema_length=infer_schema_length)


class ScalarConstructionFailingPolars:
    DataFrame = ScalarConstructionFailingDataFrame
    Series = FakeSeries


class SequenceConstructionFailingSeries(FakeSeries):
    def __init__(
        self,
        name: str | Sequence[Any],
        values: list[Any] | None = None,
        *,
        strict: bool = True,
    ) -> None:
        if values is None:
            raise TypeError('invalid sequence')
        super().__init__(name, values, strict=strict)


class SequenceConstructionFailingPolars:
    DataFrame = FakeDataFrame
    Series = SequenceConstructionFailingSeries


class FakeTopLevelMixin:
    pass


class FakePlot(FakeTopLevelMixin):
    formats: list[str] = []
    scale_factors: list[float] = []
    ppis: list[int] = []
    saved_paths: list[str] = []

    def __init__(self, _data: FakeDataFrame) -> None:
        self.save_calls: list[str] = []

    def save(self, file: Any, **kwargs: Any) -> None:
        self.save_calls.append(kwargs['format'])
        self.formats.append(kwargs['format'])
        if 'scale_factor' in kwargs:
            self.scale_factors.append(float(kwargs['scale_factor']))
        if 'ppi' in kwargs:
            self.ppis.append(kwargs['ppi'])
        if isinstance(file, str):
            self.saved_paths.append(file)
        else:
            file.write(b'png image')


class FailingPlot(FakeTopLevelMixin):
    def save(self, _file: Any, **_kwargs: str) -> None:
        raise OSError('renderer failed')


class FakeTheme:
    enabled: list[str] = []

    @classmethod
    def enable(cls, name: str) -> None:
        cls.enabled.append(name)


class FakeAltair:
    TopLevelMixin = FakeTopLevelMixin
    theme = FakeTheme

    @staticmethod
    def Plot(data: FakeDataFrame) -> FakePlot:
        return FakePlot(data)


class FailingAltair:
    TopLevelMixin = FakeTopLevelMixin
    theme = FakeTheme

    @staticmethod
    def Plot(_data: FakeDataFrame) -> FailingPlot:
        return FailingPlot()


def make_transform(expression: str) -> PolarsTransform:
    return PolarsTransform(
        sql='SELECT id FROM orders',
        expression=expression,
        code=compile(expression, '<test>', 'eval'),
        polars=FakePolars,
        altair=FakeAltair,
    )


def test_parse_polars_transform_splits_sql_and_preserves_expression() -> None:
    assert parse_polars_transform("SELECT * FROM orders .| df.filter(pl.col('state') == 'open')") == PolarsPipeline(
        sql='SELECT * FROM orders',
        expression="df.filter(pl.col('state') == 'open')",
        output_path=None,
        output_mode='tabular',
    )


def test_parse_polars_transform_finds_operators_after_call() -> None:
    assert parse_polars_transform('CALL p() .| df.head(2)') == PolarsPipeline('CALL p()', 'df.head(2)', None, 'tabular')
    assert parse_polars_transform('CALL p() .> out.parquet') == PolarsPipeline('CALL p()', None, 'out.parquet', 'tabular')
    assert parse_polars_transform('CALL p()') is None


@pytest.mark.parametrize(
    ('suffix', 'redirect'),
    [
        ('$| sort', ShellRedirect('sort', None, None)),
        ('$| sort $| head -n 2', ShellRedirect('sort | head -n 2', None, None)),
        ('$> "two words.csv";', ShellRedirect(None, '>', 'two words.csv')),
        ('$>> result.csv', ShellRedirect(None, '>>', 'result.csv')),
        ('$| sort $> result.csv', ShellRedirect('sort', '>', 'result.csv')),
        ('$| cat --number', ShellRedirect('cat --number', None, None)),
        ('$| cat --number $> out.csv', ShellRedirect('cat --number', '>', 'out.csv')),
        ('''$| printf '%s' '.| $|' ''', ShellRedirect("printf '%s' '.| $|'", None, None)),
    ],
)
def test_parse_transform_with_shell_suffix(suffix: str, redirect: ShellRedirect) -> None:
    pipeline = parse_polars_transform(f'SELECT 1 .| df.head(2) {suffix}')
    assert pipeline == PolarsPipeline('SELECT 1', 'df.head(2)', None, 'tabular', redirect)


@pytest.mark.parametrize('ending', [' -- comment', '; /* comment */', " -- user's $| cat .| df"])
def test_transform_shell_redirect_ignores_trailing_sql_comments(ending: str) -> None:
    pipeline = parse_polars_transform(f'SELECT 1 .| df $| cat{ending}')
    assert pipeline == PolarsPipeline('SELECT 1', 'df', None, 'tabular', ShellRedirect('cat', None, None))


@pytest.mark.parametrize('ending', [' -- comment', '; /* comment */', " -- user's $| cat .| df"])
def test_transform_file_redirect_ignores_trailing_sql_comments(ending: str) -> None:
    pipeline = parse_polars_transform(f'SELECT 1 .| df $| cat --number $> "out file.csv"{ending}')
    assert pipeline == PolarsPipeline('SELECT 1', 'df', None, 'tabular', ShellRedirect('cat --number', '>', 'out file.csv'))


def test_parse_transform_ignores_quoted_shell_operators() -> None:
    pipeline = parse_polars_transform("SELECT '$|' .| df.select(pl.lit('$>')) $| cat")
    assert pipeline == PolarsPipeline("SELECT '$|'", "df.select(pl.lit('$>'))", None, 'tabular', ShellRedirect('cat', None, None))


def test_parse_transform_shell_suffix_preserves_expanded_mode() -> None:
    pipeline = parse_polars_transform(r'SELECT 1 .| df \G $| cat;')
    assert pipeline == PolarsPipeline('SELECT 1', 'df', None, 'expanded', ShellRedirect('cat', None, None))


@pytest.mark.parametrize(
    'command',
    [
        'SELECT 1 $| cat .| df',
        'SELECT 1 $| cat --number .| df',
        'SELECT 1 .| df $| cat --number .> out.parquet',
        'SELECT 1 .| df $| cat --number .| df',
        "SELECT 1 .| df $| cat --number 'unterminated",
        'SELECT 1 .| df $| cat .> result.parquet',
        'SELECT 1 .| df .> result.parquet $| cat',
        'SELECT 1 .> result.parquet $> result.csv',
        'SELECT 1 .| df $|',
        'SELECT 1 .| df $>',
        'SELECT 1 .| df $| cat $>',
        'SELECT 1 .| df $| $| cat',
        'SELECT 1 .| df $> a.csv $| cat',
        r'SELECT 1 .| df \x $| cat',
    ],
)
def test_parse_transform_rejects_invalid_shell_combinations(command: str) -> None:
    with pytest.raises(PolarsTransformError):
        parse_polars_transform(command)


@pytest.mark.parametrize('image_protocol', ['none', 'iterm2', 'kitty'])
def test_transform_rejects_shell_plots_before_rendering(monkeypatch: pytest.MonkeyPatch, image_protocol: ImageProtocol) -> None:
    def unexpected_renderer() -> None:
        pytest.fail('Plot rendering must not start for shell redirection')

    monkeypatch.setattr(polars_transform, '_load_vl_convert', unexpected_renderer)
    with pytest.raises(PolarsTransformError, match='Altair plots cannot use shell redirection'):
        run_polars_transform(
            make_transform('alt.Plot(df)'),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            image_protocol=image_protocol,
            allow_plots=False,
        )


@pytest.mark.parametrize(
    ('command', 'output_mode'),
    [
        (r'SELECT * FROM orders \x .| df', 'explorer'),
        (r'SELECT * FROM orders .| df \x', 'explorer'),
        (r'SELECT * FROM orders .| df \G', 'expanded'),
        (r'SELECT * FROM orders .| df \G;', 'expanded'),
        (r'SELECT * FROM orders .| df \x;', 'explorer'),
        (r'SELECT * FROM orders \G; .| df', 'expanded'),
    ],
)
def test_parse_polars_transform_returns_output_mode(command: str, output_mode: OutputMode) -> None:
    assert parse_polars_transform(command) == PolarsPipeline(
        sql='SELECT * FROM orders',
        expression='df',
        output_path=None,
        output_mode=output_mode,
    )


def test_parse_polars_transform_takes_off_one_terminator() -> None:
    pipeline = parse_polars_transform(r'SELECT 1 .| df\x\G')
    assert pipeline == PolarsPipeline('SELECT 1', r'df\x', None, 'expanded')


@pytest.mark.parametrize('delimiter', ['//', '$$', ';;'])
def test_parse_polars_transform_uses_active_delimiter(monkeypatch: pytest.MonkeyPatch, delimiter: str) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', ';')
    io_commands.set_delimiter(delimiter)

    assert parse_polars_transform(f'SELECT 1 .| df.head(2) {delimiter}') == PolarsPipeline('SELECT 1', 'df.head(2)', None, 'tabular')
    assert parse_polars_transform(f'SELECT 1 .> orders.parquet {delimiter}') == PolarsPipeline(
        'SELECT 1', None, 'orders.parquet', 'tabular'
    )
    assert parse_polars_transform(f'SELECT 1 .| df $| cat {delimiter}') == PolarsPipeline(
        'SELECT 1', 'df', None, 'tabular', ShellRedirect('cat', None, None)
    )
    assert parse_polars_transform(f'SELECT 1 {delimiter} .| df') == PolarsPipeline('SELECT 1', 'df', None, 'tabular')

    io_commands.set_delimiter(';')
    assert parse_polars_transform('SELECT 1 .| df;') == PolarsPipeline('SELECT 1', 'df', None, 'tabular')
    assert parse_polars_transform('SELECT 1 .> orders.parquet;') == PolarsPipeline('SELECT 1', None, 'orders.parquet', 'tabular')


def test_parse_polars_transform_still_strips_semicolon_with_custom_delimiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_commands.delimiter_command, '_delimiter', ';')
    io_commands.set_delimiter('//')

    assert parse_polars_transform('SELECT 1 .| df.head(2);') == PolarsPipeline('SELECT 1', 'df.head(2)', None, 'tabular')
    assert parse_polars_transform('SELECT 1 .> orders.parquet;') == PolarsPipeline('SELECT 1', None, 'orders.parquet', 'tabular')
    assert parse_polars_transform('SELECT 1; .| df.head(2) //') == PolarsPipeline('SELECT 1', 'df.head(2)', None, 'tabular')
    assert parse_polars_transform('SELECT 1 .| df.head(2) $| cat;') == PolarsPipeline(
        'SELECT 1', 'df.head(2)', None, 'tabular', ShellRedirect('cat', None, None)
    )


@pytest.mark.parametrize(
    ('command', 'expression', 'path'),
    [
        ('SELECT * FROM orders .> orders.parquet', None, 'orders.parquet'),
        ('SELECT * FROM orders .> orders.parquet;', None, 'orders.parquet'),
        (r'SELECT * FROM orders .> orders.parquet \g', None, 'orders.parquet'),
        ("SELECT * FROM orders .> 'order exports.parquet'", None, 'order exports.parquet'),
        ('SELECT * FROM orders .| df.head(10) .> orders.parquet', 'df.head(10)', 'orders.parquet'),
        ('SELECT * FROM orders .| alt.Plot(df) .> orders.png', 'alt.Plot(df)', 'orders.png'),
        (r"SELECT * FROM orders .| alt.Plot(df) .> 'order plot.png' \g", 'alt.Plot(df)', 'order plot.png'),
        ('SELECT * FROM orders .| alt.Plot(df) .> orders.pdf', 'alt.Plot(df)', 'orders.pdf'),
        (r"SELECT * FROM orders .| alt.Plot(df) .> 'order plot.SVG' \g", 'alt.Plot(df)', 'order plot.SVG'),
        (r"SELECT * FROM orders .| alt.Plot(df) .> 'order plot.HTML' \g", 'alt.Plot(df)', 'order plot.HTML'),
    ],
)
def test_parse_polars_transform_parses_file_redirect(
    command: str,
    expression: str | None,
    path: str,
) -> None:
    assert parse_polars_transform(command) == PolarsPipeline(
        sql='SELECT * FROM orders',
        expression=expression,
        output_path=path,
        output_mode='tabular',
    )


@pytest.mark.parametrize(
    'command',
    [
        "SELECT '.|' AS marker",
        'SELECT 1 /* .| df */',
        'SELECT 1.| df',
        'SELECT table.| df',
        'SELECT 1 .|df',
        'SELECT 1 .+ df',
    ],
)
def test_parse_polars_transform_ignores_non_suffix_markers(command: str) -> None:
    assert parse_polars_transform(command) is None


@pytest.mark.parametrize(
    ('command', 'message'),
    [
        (' .| df', 'require a SQL statement'),
        ('SELECT 1 .| ', 'require a Python expression'),
        ('SELECT 1 .|', 'require a Python expression'),
        ('SELECT 1; SELECT 2 .| df', 'exactly one SQL statement'),
        ('SELECT 1 .>', 'require a destination path'),
        ('SELECT 1 .> export.csv', 'end in ".parquet", ".png", ".pdf", ".svg", or ".html"'),
        ('SELECT 1 .> export file.parquet', 'must be quoted'),
        ('SELECT 1 .> export.parquet .| df', 'must follow'),
        ('SELECT 1 .| df .> export.parquet \\x', 'cannot use special display terminators'),
        ('SELECT 1 .| df .> export.parquet \\G', 'cannot use special display terminators'),
        ('SELECT 1 .| df \\G; .> export.parquet', 'cannot use special display terminators'),
        ('SELECT 1 .| df .| df', 'only one ".|"'),
        ('SELECT 1 .> first.parquet .> second.parquet', 'only one ".>"'),
        ('SELECT 1 .> ;', 'require a destination path'),
    ],
)
def test_parse_polars_transform_rejects_invalid_commands(command: str, message: str) -> None:
    with pytest.raises(PolarsTransformError, match=message):
        parse_polars_transform(command)


def test_parse_polars_transform_reports_tokenizer_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_tokenize(command: str, *, read: str | None = None) -> list[Any]:
        raise polars_transform.sqlglot.errors.TokenError('bad token')

    monkeypatch.setattr(polars_transform.sqlglot, 'tokenize', fail_tokenize)

    with pytest.raises(PolarsTransformError, match='Unable to parse Polars transform'):
        parse_polars_transform('SELECT 1 .| df')


@pytest.mark.parametrize('suffix', ['$| cat', '$> output.csv', '$>> output.csv'])
def test_parse_polars_transform_reports_shell_tokenizer_error(monkeypatch: pytest.MonkeyPatch, suffix: str) -> None:
    error = polars_transform.sqlglot.errors.TokenError('invalid shell suffix')

    def fail_tokenize_shell_suffix(text: str) -> list[Any]:
        assert text == suffix
        raise error

    monkeypatch.setattr(polars_transform, 'tokenize_shell_suffix', fail_tokenize_shell_suffix)

    with pytest.raises(PolarsTransformError, match='Unable to parse shell redirection: invalid shell suffix') as exc_info:
        parse_polars_transform(f'SELECT 1 .| df {suffix}')

    assert exc_info.value.__cause__ is error


def test_parse_polars_transform_reports_sql_parser_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_parse(sql: str, *, read: str) -> list[Any]:
        raise polars_transform.sqlglot.errors.ParseError('bad SQL')

    monkeypatch.setattr(polars_transform.sqlglot, 'parse', fail_parse)

    with pytest.raises(PolarsTransformError, match='Unable to parse SQL before Polars transform'):
        parse_polars_transform('SELECT 1 .| df')


def test_parse_output_path_rejects_mismatched_quotes() -> None:
    with pytest.raises(PolarsTransformError, match='matching quotes'):
        polars_transform._parse_output_path("'orders.parquet")


def test_prepare_polars_transform_compiles_expression_and_loads_polars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('mycli.packages.dataframes.transform._load_polars', lambda: FakePolars)

    transform = prepare_polars_transform('SELECT id FROM orders', 'df')

    assert transform.sql == 'SELECT id FROM orders'
    assert transform.expression == 'df'
    assert transform.polars is FakePolars


def test_prepare_polars_transform_rejects_invalid_expression() -> None:
    with pytest.raises(PolarsTransformError, match='Invalid Polars transform expression'):
        prepare_polars_transform('SELECT 1', 'df[')


def test_prepare_polars_transform_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_polars() -> Any:
        raise PolarsTransformError('Polars transforms require Polars.')

    monkeypatch.setattr('mycli.packages.dataframes.transform._load_polars', missing_polars)

    with pytest.raises(PolarsTransformError, match='require Polars'):
        prepare_polars_transform('SELECT 1', 'df')


def test_load_polars_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = __import__

    def fail_polars_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == 'polars':
            raise ImportError('not installed')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr('builtins.__import__', fail_polars_import)

    with pytest.raises(PolarsTransformError, match='require Polars'):
        polars_transform._load_polars()


def test_load_polars_returns_imported_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = __import__

    def import_fake_polars(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == 'polars':
            return FakePolars
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr('builtins.__import__', import_fake_polars)

    assert polars_transform._load_polars() is FakePolars


def test_load_altair_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = __import__

    def fail_altair_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == 'altair':
            raise ImportError('not installed')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr('builtins.__import__', fail_altair_import)

    with pytest.raises(PolarsTransformError, match='require Altair'):
        polars_transform._load_altair()


def test_load_vl_convert_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = __import__

    def fail_vl_convert_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == 'vl_convert':
            raise ImportError('not installed')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr('builtins.__import__', fail_vl_convert_import)

    with pytest.raises(PolarsTransformError, match='requires vl-convert-python'):
        polars_transform._load_vl_convert()


def test_run_polars_transform_materializes_and_renders_returned_dataframe() -> None:
    result = run_polars_transform(
        make_transform('df'),
        iter([SQLResult(header=['id'], rows=[(1,), (2,)])]),
    )

    assert result == SQLResult(header=['id'], rows=[(1,), (2,)])


@pytest.mark.parametrize(
    ('mysql_type', 'value', 'dtype'),
    [
        (FIELD_TYPE.NULL, None, 'Null'),
        (FIELD_TYPE.JSON, '{"name": "caf\u00e9"}', 'String'),
        (FIELD_TYPE.ENUM, 'caf\u00e9', 'String'),
        (FIELD_TYPE.SET, 'one,two', 'String'),
        (FIELD_TYPE.SET, '', 'String'),
        (FIELD_TYPE.BIT, b'\xff\x00', 'Binary'),
        (FIELD_TYPE.GEOMETRY, bytes.fromhex('000000000101000000000000000000f03f0000000000000040'), 'Binary'),
        (FIELD_TYPE.FLOAT, 1.25, 'Float64'),
        (FIELD_TYPE.DOUBLE, 1.23456789012345, 'Float64'),
    ],
)
@pytest.mark.parametrize('row_kind', ['value', 'null', 'empty'])
def test_run_polars_transform_preserves_explicit_cursor_schema(mysql_type: int, value: Any, dtype: str, row_kind: str) -> None:
    pl = pytest.importorskip('polars')
    rows = {'value': [(value,), (None,)], 'null': [(None,)], 'empty': []}[row_kind]
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', mysql_type, None, None, None, None, True)]
    cursor.__iter__.return_value = iter(rows)
    expression = "pl.DataFrame({'dtype': [str(df.schema['value'])], 'rows': [df.height]})"
    transform = PolarsTransform('SELECT value', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['dtype', 'rows'], rows=[(dtype, len(rows))])


@pytest.mark.parametrize(
    ('mysql_type', 'value'),
    [
        (FIELD_TYPE.NULL, None),
        (FIELD_TYPE.JSON, '{"name": "caf\u00e9"}'),
        (FIELD_TYPE.ENUM, 'caf\u00e9'),
        (FIELD_TYPE.SET, 'one,two'),
        (FIELD_TYPE.SET, ''),
        (FIELD_TYPE.BIT, b'\xff\x00'),
        (FIELD_TYPE.GEOMETRY, bytes.fromhex('000000000101000000000000000000f03f0000000000000040')),
        (FIELD_TYPE.FLOAT, 1.25),
        (FIELD_TYPE.DOUBLE, 1.23456789012345),
    ],
)
def test_run_polars_transform_preserves_explicit_cursor_values(mysql_type: int, value: Any) -> None:
    pl = pytest.importorskip('polars')
    rows = [(value,), (None,)]
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', mysql_type, None, None, None, None, True)]
    cursor.__iter__.return_value = iter(rows)
    transform = PolarsTransform('SELECT value', 'df', compile('df', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value'], rows=rows)


@pytest.mark.parametrize('mysql_type', [FIELD_TYPE.FLOAT, FIELD_TYPE.DOUBLE])
@pytest.mark.parametrize(('values', 'expected'), [([16777216.0, 1.0], 16777217.0), ([2e38, 2e38], 4e38)])
def test_run_polars_transform_uses_wide_float_arithmetic(mysql_type: int, values: list[float], expected: float) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', mysql_type, None, None, None, None, True)]
    cursor.__iter__.return_value = iter((value,) for value in values)
    transform = PolarsTransform('SELECT value', 'df.sum()', compile('df.sum()', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value'], rows=[(expected,)])


@pytest.mark.parametrize('value', [42, 'text', b'\xff'])
def test_run_polars_transform_infers_unknown_field_type(value: int | str | bytes) -> None:
    pl = pytest.importorskip('polars')
    rows = [(None,)] * 101 + [(value,)]
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', -1, None, None, None, None, True)]
    cursor.__iter__.return_value = iter(rows)
    transform = PolarsTransform('SELECT value', 'df', compile('df', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value'], rows=rows)


def test_run_polars_transform_preserves_declared_types_for_null_cursor_values() -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [
        ('id', FIELD_TYPE.LONG, None, None, None, None, True),
        ('name', FIELD_TYPE.VAR_STRING, None, None, None, None, True),
    ]
    cursor.rowcount = 1
    cursor._result = SimpleNamespace(converters=[('ascii', None), ('utf8', None)])
    cursor.__iter__.return_value = iter([(None, None)])
    expression = "df.select(pl.lit(str(df.schema['id'])).alias('id_type'), pl.lit(str(df.schema['name'])).alias('name_type'))"
    transform = PolarsTransform(
        sql='SELECT id, name FROM records',
        expression=expression,
        code=compile(expression, '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    result = run_polars_transform(transform, [SQLResult(header=['id', 'name'], rows=cursor)])

    assert result == SQLResult(header=['id_type', 'name_type'], rows=[('Int64', 'String')])


@pytest.mark.parametrize(
    'mysql_type',
    [
        FIELD_TYPE.VARCHAR,
        FIELD_TYPE.VAR_STRING,
        FIELD_TYPE.STRING,
        FIELD_TYPE.TINY_BLOB,
        FIELD_TYPE.MEDIUM_BLOB,
        FIELD_TYPE.LONG_BLOB,
        FIELD_TYPE.BLOB,
    ],
)
@pytest.mark.parametrize(('encoding', 'value'), [('utf8', 'caf\u00e9'), (None, b'\xff\x00')])
def test_run_polars_transform_respects_text_binary_decoding(mysql_type: int, encoding: str | None, value: str | bytes) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', mysql_type, None, None, None, None, True)]
    cursor._result = SimpleNamespace(converters=[(encoding, None)])
    cursor.__iter__.return_value = iter([(value,), (None,)])
    transform = PolarsTransform('SELECT value FROM records', 'df', compile('df', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value'], rows=[(value,), (None,)])


@pytest.mark.parametrize('value', ['text', b'\xff'])
def test_run_polars_transform_infers_text_binary_type_without_decoder_metadata(value: str | bytes) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', FIELD_TYPE.BLOB, None, None, None, None, True)]
    cursor._result = None
    cursor.__iter__.return_value = iter([(value,)])
    transform = PolarsTransform('SELECT value FROM records', 'df', compile('df', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value'], rows=[(value,)])


@pytest.mark.parametrize(
    ('flags', 'value', 'dtype'),
    [
        (FLAG.UNSIGNED, 2**63, 'UInt64'),
        (FLAG.UNSIGNED | FLAG.NOT_NULL, 2**64 - 1, 'UInt64'),
        (FLAG.UNSIGNED, 0, 'UInt64'),
        (FLAG.UNSIGNED, None, 'UInt64'),
        (0, -(2**63), 'Int64'),
        (FLAG.NOT_NULL, 2**63 - 1, 'Int64'),
    ],
)
def test_run_polars_transform_respects_bigint_unsigned_flag(flags: int, value: int | None, dtype: str) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', FIELD_TYPE.LONGLONG, None, None, None, None, True)]
    cursor._result = SimpleNamespace(fields=[SimpleNamespace(flags=flags)])
    cursor.__iter__.return_value = iter([(value,)])
    expression = "df.with_columns(pl.lit(str(df.schema['value'])).alias('dtype'))"
    transform = PolarsTransform('SELECT value FROM records', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value', 'dtype'], rows=[(value, dtype)])


@pytest.mark.parametrize(
    ('mysql_type', 'flags', 'value'),
    [
        (FIELD_TYPE.TINY, 0, 127),
        (FIELD_TYPE.TINY, FLAG.UNSIGNED, 255),
        (FIELD_TYPE.SHORT, 0, 32767),
        (FIELD_TYPE.SHORT, FLAG.UNSIGNED, 65535),
        (FIELD_TYPE.INT24, 0, 8388607),
        (FIELD_TYPE.INT24, FLAG.UNSIGNED, 16777215),
        (FIELD_TYPE.LONG, 0, 2000000000),
        (FIELD_TYPE.LONG, FLAG.UNSIGNED, 4000000000),
        (FIELD_TYPE.YEAR, FLAG.UNSIGNED, 2155),
    ],
)
@pytest.mark.parametrize('expression', ['df.sum()', 'df * 2'])
def test_run_polars_transform_uses_wide_integer_arithmetic(mysql_type: int, flags: int, value: int, expression: str) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', mysql_type, None, None, None, None, True)]
    cursor._result = SimpleNamespace(fields=[SimpleNamespace(flags=flags)])
    cursor.__iter__.return_value = iter([(value,), (value,)])
    transform = PolarsTransform('SELECT value FROM records', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    expected_rows = [(value * 2,)] * (1 if expression == 'df.sum()' else 2)
    assert result == SQLResult(header=['value'], rows=expected_rows)


@pytest.mark.parametrize(
    ('mysql_type', 'valid', 'invalid', 'dtype'),
    [
        (FIELD_TYPE.DATE, datetime.date(2026, 1, 2), '0000-00-00', 'Date'),
        (FIELD_TYPE.DATE, datetime.date(2026, 1, 2), '2026-02-31', 'Date'),
        (FIELD_TYPE.DATETIME, datetime.datetime(2026, 1, 2, 3, 4, 5), '0000-00-00 00:00:00', "Datetime(time_unit='us', time_zone=None)"),
        (FIELD_TYPE.TIMESTAMP, datetime.datetime(2026, 1, 2, 3, 4, 5), '0000-00-00 00:00:00', "Datetime(time_unit='us', time_zone=None)"),
        (FIELD_TYPE.TIME, datetime.time(12, 30), '-01:00:00', 'Time'),
        (FIELD_TYPE.TIME, datetime.time(0, 0), '25:00:00', 'Time'),
        (FIELD_TYPE.TIME, datetime.time(23, 59, 59, 123456), '-838:59:59.123456', 'Time'),
        (FIELD_TYPE.TIME, datetime.time(12, 30, 0, 123456), '838:59:59.123456', 'Time'),
    ],
)
@pytest.mark.parametrize('values', ['invalid', 'mixed', 'valid', 'null', 'empty'])
def test_run_polars_transform_preserves_cursor_temporal_values(
    mysql_type: int, valid: datetime.date | datetime.time, invalid: str, dtype: str, values: str
) -> None:
    pl = pytest.importorskip('polars')
    cases: dict[str, list[tuple[datetime.date | datetime.time | str | None]]] = {
        'invalid': [(invalid,), (None,)],
        'mixed': [(valid,)] * 101 + [(invalid,), (None,)],
        'valid': [(valid,), (None,)],
        'null': [(None,)],
        'empty': [],
    }
    rows = cases[values]
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', mysql_type, None, None, None, None, True)]
    cursor.__iter__.return_value = iter(rows)
    expression = "df.with_columns(pl.lit(str(df.schema['value'])).alias('dtype'))"
    transform = PolarsTransform('SELECT value FROM records', expression, compile(expression, '<test>', 'eval'), pl, None)
    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    fallback = values in ('invalid', 'mixed')
    expected = [(str(value) if fallback and value is not None else value, 'String' if fallback else dtype) for (value,) in rows]
    assert result == SQLResult(header=['value', 'dtype'], rows=expected)


@pytest.mark.parametrize(
    ('header', 'expected'),
    [
        (['id', 'name', 'id'], ['id', 'name', 'id_1']),
        (['id', 'id', 'id'], ['id', 'id_1', 'id_2']),
        (['id', 'id', 'id_1'], ['id', 'id_2', 'id_1']),
        (['id_1', 'id', 'id'], ['id_1', 'id', 'id_2']),
        (['id', 'ID', 'name'], ['id', 'ID', 'name']),
    ],
)
@pytest.mark.parametrize('from_cursor', [True, False])
@pytest.mark.parametrize('rows', [[(1, 2, 3), (4, 5, 6)], []])
def test_run_polars_transform_numbers_repeated_columns(
    header: list[str], expected: list[str], from_cursor: bool, rows: list[tuple[int, int, int]]
) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [(name, FIELD_TYPE.LONG, None, None, None, None, True) for name in header]
    cursor.__iter__.return_value = iter(rows)
    transform = PolarsTransform('SELECT * FROM a JOIN b', 'df', compile('df', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=header, rows=cursor if from_cursor else rows)])

    assert result == SQLResult(header=expected, rows=rows)


def test_run_polars_transform_reads_rows_before_the_cursor_moves_on() -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('id', FIELD_TYPE.LONG)]
    cursor.__iter__.return_value = [(1,), (2,)]

    def results() -> Iterator[SQLResult]:
        yield SQLResult(header=['id'], rows=cursor)
        # A CALL ends with an empty result, which SQLExecute.run() skips.
        cursor.description = None
        cursor.__iter__.return_value = []

    transform = PolarsTransform('CALL p()', 'df', compile('df', '<test>', 'eval'), pl, None)
    result = run_polars_transform(transform, results())

    assert result.header == ['id']
    assert result.rows is not None
    assert [tuple(row) for row in result.rows] == [(1,), (2,)]


def test_run_polars_transform_infers_bigint_without_field_metadata() -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('value', FIELD_TYPE.LONGLONG, None, None, None, None, True)]
    cursor._result = None
    cursor.__iter__.return_value = iter([(2**64 - 1,)])
    transform = PolarsTransform('SELECT value FROM records', 'df', compile('df', '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['value'], rows=cursor)])

    assert result == SQLResult(header=['value'], rows=[(2**64 - 1,)])


@pytest.mark.parametrize('mysql_type', [FIELD_TYPE.DECIMAL, FIELD_TYPE.NEWDECIMAL])
@pytest.mark.parametrize('cursor_type', [Cursor, SSCursor])
@pytest.mark.parametrize(
    ('length', 'scale', 'flags', 'precision'),
    [
        (12, 4, 0, 10),
        (11, 4, FLAG.UNSIGNED | FLAG.NOT_NULL, 10),
        (11, 0, 0, 10),
        (10, 0, FLAG.UNSIGNED, 10),
        (6, 4, 0, 4),
        (40, 4, 0, 38),
        (39, 4, FLAG.UNSIGNED, 38),
    ],
)
@pytest.mark.parametrize('rows', [[], [(None,)], [(Decimal('0'),)]])
def test_run_polars_transform_uses_decimal_metadata(
    mysql_type: int,
    cursor_type: type[Cursor],
    length: int,
    scale: int,
    flags: int,
    precision: int,
    rows: list[tuple[Decimal | None]],
) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=cursor_type)
    cursor.description = [('amount', mysql_type, None, length, length, scale, True)]
    cursor._result = SimpleNamespace(fields=[SimpleNamespace(length=length, scale=scale, flags=flags)])
    cursor.__iter__.return_value = iter(rows)
    expression = "pl.DataFrame({'dtype': [str(df.schema['amount'])]})"
    transform = PolarsTransform('SELECT amount', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['amount'], rows=cursor)])

    assert result == SQLResult(header=['dtype'], rows=[(str(pl.Decimal(precision, scale)),)])


@pytest.mark.parametrize('mysql_type', [FIELD_TYPE.DECIMAL, FIELD_TYPE.NEWDECIMAL])
@pytest.mark.parametrize(
    'fields',
    [
        [],
        [SimpleNamespace()],
        [SimpleNamespace(length=None, scale=4, flags=0)],
        [SimpleNamespace(length=12, scale='4', flags=0)],
        [SimpleNamespace(length=12, scale=4, flags=None)],
        [SimpleNamespace(length=True, scale=0, flags=0)],
        [SimpleNamespace(length=0, scale=0, flags=0)],
        [SimpleNamespace(length=12, scale=-1, flags=0)],
        [SimpleNamespace(length=4, scale=4, flags=0)],
        [SimpleNamespace(length=67, scale=4, flags=0)],
        [SimpleNamespace(length=66, scale=4, flags=FLAG.UNSIGNED)],
    ],
)
def test_run_polars_transform_infers_decimal_with_unsupported_metadata(mysql_type: int, fields: list[Any]) -> None:
    pl = pytest.importorskip('polars')
    rows = [(Decimal('123.4500'),), (None,)]
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('amount', mysql_type, None, None, None, None, True)]
    cursor._result = SimpleNamespace(fields=fields)
    cursor.__iter__.return_value = iter(rows)
    expression = "pl.DataFrame({'dtype': [str(df.schema['amount'])]})"
    transform = PolarsTransform('SELECT amount', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['amount'], rows=cursor)])

    inferred = pl.DataFrame(rows, schema=['amount'], orient='row', infer_schema_length=None)
    assert result == SQLResult(header=['dtype'], rows=[(str(inferred.schema['amount']),)])


@pytest.mark.parametrize('cursor_type', [Cursor, SSCursor])
def test_run_polars_transform_writes_decimal_schema_to_parquet(tmp_path: Path, cursor_type: type[Cursor]) -> None:
    pl = pytest.importorskip('polars')
    rows = [(Decimal('-123.4500'), Decimal('42'), 1), (None, None, 2)]
    cursor = MagicMock(spec=cursor_type)
    cursor.description = [
        ('amount', FIELD_TYPE.NEWDECIMAL, None, 12, 12, 4, True),
        ('count', FIELD_TYPE.DECIMAL, None, 5, 5, 0, True),
        ('id', FIELD_TYPE.LONG, None, None, None, None, True),
    ]
    cursor._result = SimpleNamespace(
        fields=[
            SimpleNamespace(length=12, scale=4, flags=0),
            SimpleNamespace(length=5, scale=0, flags=FLAG.UNSIGNED),
            SimpleNamespace(flags=0),
        ]
    )
    cursor.__iter__.return_value = iter(rows)
    transform = PolarsTransform('SELECT amount, count, id', 'df', compile('df', '<test>', 'eval'), pl, None)
    path = tmp_path / 'decimals.parquet'

    run_polars_transform(transform, [SQLResult(header=['amount', 'count', 'id'], rows=cursor)], str(path))

    dataframe = pl.read_parquet(path)
    assert dataframe.schema == {'amount': pl.Decimal(10, 4), 'count': pl.Decimal(5, 0), 'id': pl.Int64}
    assert dataframe.rows() == rows
    assert dataframe['amount'][0].as_tuple().exponent == -4


@pytest.mark.parametrize('mysql_type', [FIELD_TYPE.DECIMAL, FIELD_TYPE.NEWDECIMAL])
def test_run_polars_transform_preserves_cursor_decimal_values(mysql_type: int) -> None:
    pl = pytest.importorskip('polars')
    rows = [(None,)] * 100 + [(Decimal('12345678901234567890.1234'),), (Decimal('-0.0001'),)]
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('amount', mysql_type, None, 27, 27, 4, True)]
    cursor.rowcount = len(rows)
    cursor._result = SimpleNamespace(fields=[SimpleNamespace(length=27, scale=4, flags=0)])
    cursor.__iter__.return_value = iter(rows)
    expression = "df.with_columns((pl.col('amount') * 2).alias('amount'))"
    transform = PolarsTransform(
        sql='SELECT amount FROM records',
        expression=expression,
        code=compile(expression, '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    result = run_polars_transform(transform, [SQLResult(header=['amount'], rows=cursor)])

    assert result == SQLResult(header=['amount'], rows=[(None,)] * 100 + [(Decimal('24691357802469135780.2468'),), (Decimal('-0.0002'),)])


@pytest.mark.parametrize('later_value', [1, 'value'])
def test_run_polars_transform_infers_types_from_all_rows(later_value: Any) -> None:
    pl = pytest.importorskip('polars')
    rows = [(None,)] * 100 + [(later_value,)]
    transform = PolarsTransform(
        sql='SELECT sparse_value FROM records',
        expression='df',
        code=compile('df', '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    result = run_polars_transform(
        transform,
        iter([SQLResult(header=['sparse_value'], rows=rows)]),
    )

    assert result == SQLResult(header=['sparse_value'], rows=rows)


@pytest.mark.parametrize(
    ('expression', 'column_name', 'value'),
    [
        ('42', '42', 42),
        ("'total'", 'total', 'total'),
    ],
)
def test_run_polars_transform_coerces_scalar_to_dataframe(
    expression: str,
    column_name: str,
    value: Any,
) -> None:
    result = run_polars_transform(
        make_transform(expression),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result == SQLResult(header=[column_name], rows=[(value,)])


@pytest.mark.parametrize(
    ('values', 'max_value'),
    [
        ([datetime.date(2026, 1, 2), datetime.date(2026, 3, 4)], datetime.date(2026, 3, 4)),
        ([datetime.time(9, 30), datetime.time(17, 5)], datetime.time(17, 5)),
        ([datetime.datetime(2026, 1, 2, 3, 4), datetime.datetime(2026, 3, 4, 5, 6)], datetime.datetime(2026, 3, 4, 5, 6)),
        ([datetime.timedelta(minutes=30), datetime.timedelta(hours=1)], datetime.timedelta(hours=1)),
    ],
)
def test_run_polars_transform_coerces_temporal_scalar_to_dataframe(values: list[Any], max_value: Any) -> None:
    pl = pytest.importorskip('polars')
    expression = "df['d'].max()"
    transform = PolarsTransform('SELECT d FROM t', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(
        transform,
        iter([SQLResult(header=['d'], rows=[(value,) for value in values])]),
    )

    assert result == SQLResult(header=[str(max_value)], rows=[(max_value,)])


@pytest.mark.parametrize(
    ('mysql_type', 'rows', 'max_value'),
    [
        (FIELD_TYPE.DATE, [(datetime.date(2026, 1, 2),), (None,), (datetime.date(2026, 3, 4),)], datetime.date(2026, 3, 4)),
        (FIELD_TYPE.TIME, [(datetime.time(9, 30),), (None,), (datetime.time(17, 5),)], datetime.time(17, 5)),
    ],
)
def test_run_polars_transform_coerces_cursor_temporal_scalar_to_dataframe(mysql_type: int, rows: list[tuple[Any]], max_value: Any) -> None:
    pl = pytest.importorskip('polars')
    cursor = MagicMock(spec=Cursor)
    cursor.description = [('d', mysql_type, None, None, None, None, True)]
    cursor.__iter__.return_value = iter(rows)
    expression = "df['d'].max()"
    transform = PolarsTransform('SELECT d FROM t', expression, compile(expression, '<test>', 'eval'), pl, None)

    result = run_polars_transform(transform, [SQLResult(header=['d'], rows=cursor)])

    assert result == SQLResult(header=[str(max_value)], rows=[(max_value,)])


def test_run_polars_transform_reports_invalid_scalar() -> None:
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression='42',
        code=compile('42', '<test>', 'eval'),
        polars=ScalarConstructionFailingPolars,
        altair=None,
    )

    with pytest.raises(PolarsTransformError, match='Unable to render scalar as DataFrame: TypeError: invalid scalar'):
        run_polars_transform(
            transform,
            iter([SQLResult(header=['id'], rows=[(1,)])]),
        )


@pytest.mark.parametrize(
    ('expression', 'header', 'rows'),
    [
        ("{'id': [1, 2], 'name': ['one', 'two']}", ['id', 'name'], [(1, 'one'), (2, 'two')]),
        ("{'id': 1, 'name': 'one'}", ['id', 'name'], [(1, 'one')]),
        ('{}', [], []),
    ],
)
def test_run_polars_transform_coerces_dictionary_to_dataframe(
    expression: str,
    header: list[str],
    rows: list[tuple[Any, ...]],
) -> None:
    import polars as pl

    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression=expression,
        code=compile(expression, '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    result = run_polars_transform(
        transform,
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result == SQLResult(header=header, rows=rows)


def test_run_polars_transform_coerces_sequence_to_series() -> None:
    result = run_polars_transform(
        make_transform('[1, None, 3]'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result == SQLResult(header=['value'], rows=[(1,), (None,), (3,)])


def test_run_polars_transform_reports_invalid_sequence() -> None:
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression='[1, 2]',
        code=compile('[1, 2]', '<test>', 'eval'),
        polars=SequenceConstructionFailingPolars,
        altair=None,
    )

    with pytest.raises(PolarsTransformError, match='Unable to render Sequence as Series: TypeError: invalid sequence'):
        run_polars_transform(
            transform,
            iter([SQLResult(header=['id'], rows=[(1,)])]),
        )


def test_run_polars_transform_returns_empty_result_for_none() -> None:
    result = run_polars_transform(
        make_transform('None'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result == SQLResult()


def test_run_polars_transform_reports_unsupported_return_type() -> None:
    result = run_polars_transform(
        make_transform('object()'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result.status_plain == "Nothing could be displayed for return type: <class 'object'>"


def test_run_polars_transform_reports_invalid_dictionary() -> None:
    import polars as pl

    expression = "{'id': [1, 2], 'name': ['one']}"
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression=expression,
        code=compile(expression, '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    with pytest.raises(PolarsTransformError, match='Unable to render dictionary as DataFrame'):
        run_polars_transform(
            transform,
            iter([SQLResult(header=['id'], rows=[(1,)])]),
        )


def test_run_polars_transform_writes_dictionary_to_parquet(tmp_path: Path) -> None:
    import polars as pl

    path = tmp_path / 'orders.parquet'
    expression = "{'id': [1, 2], 'name': ['one', 'two']}"
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression=expression,
        code=compile(expression, '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    result = run_polars_transform(
        transform,
        iter([SQLResult(header=['id'], rows=[(1,)])]),
        str(path),
    )

    assert result == SQLResult(status=f'Wrote 2 rows to {path}.')
    assert pl.read_parquet(path).to_dict(as_series=False) == {'id': [1, 2], 'name': ['one', 'two']}


@pytest.mark.parametrize(
    ('expression', 'header', 'rows'),
    [
        ("pl.Series('total', [1, None, 3])", ['total'], [(1,), (None,), (3,)]),
        ("pl.Series('', ['a', 'b'])", ['value'], [('a',), ('b',)]),
    ],
)
def test_run_polars_transform_renders_series(
    expression: str,
    header: list[str],
    rows: list[tuple[Any, ...]],
) -> None:
    result = run_polars_transform(
        make_transform(expression),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result == SQLResult(header=header, rows=rows)


def test_run_polars_transform_writes_raw_dataframe_to_parquet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    transform = make_transform('df')
    FakeDataFrame.written_paths = []
    FakeDataFrame.written_dataframes = []
    FakeDataFrame.written_metadata = []

    result = run_polars_transform(
        transform,
        iter([SQLResult(header=['id'], rows=[(1,), (2,)])]),
        'orders.parquet',
        original_query='SELECT * FROM orders .> orders.parquet',
    )

    assert result == SQLResult(status='Wrote 2 rows to orders.parquet.')
    assert [Path(path).name for path in FakeDataFrame.written_paths] == ['orders.parquet']
    assert list(tmp_path.iterdir()) == [tmp_path / 'orders.parquet']
    assert FakeDataFrame.written_metadata == [{polars_transform.PARQUET_QUERY_METADATA_KEY: 'SELECT * FROM orders .> orders.parquet'}]


def test_run_polars_transform_writes_query_to_parquet_file_metadata(tmp_path: Path) -> None:
    import polars as pl

    command = 'SELECT id FROM orders .| df.filter(pl.col(\'id\') > 0) .> orders.parquet'
    path = tmp_path / 'orders.parquet'
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression="df.filter(pl.col('id') > 0)",
        code=compile("df.filter(pl.col('id') > 0)", '<test>', 'eval'),
        polars=pl,
        altair=None,
    )

    result = run_polars_transform(
        transform,
        iter([SQLResult(header=['id'], rows=[(1,), (2,)])]),
        str(path),
        original_query=command,
    )

    assert result == SQLResult(status=f'Wrote 2 rows to {path}.')
    assert pl.read_parquet_metadata(path)[polars_transform.PARQUET_QUERY_METADATA_KEY] == command


@pytest.mark.parametrize(
    ('expression', 'column_name', 'rows'),
    [
        ("pl.Series('total', [1, None, 3])", 'total', [(1,), (None,), (3,)]),
        ("pl.Series('', ['a', 'b'])", 'value', [('a',), ('b',)]),
    ],
)
def test_run_polars_transform_writes_series_to_parquet(
    expression: str,
    column_name: str,
    rows: list[tuple[Any, ...]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    FakeDataFrame.written_paths = []
    FakeDataFrame.written_dataframes = []
    FakeDataFrame.written_metadata = []

    result = run_polars_transform(
        make_transform(expression),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
        'series.parquet',
        original_query=f'SELECT id FROM orders .| {expression} .> series.parquet',
    )

    assert result == SQLResult(status=f'Wrote {len(rows)} rows to series.parquet.')
    assert [Path(path).name for path in FakeDataFrame.written_paths] == ['series.parquet']
    assert list(tmp_path.iterdir()) == [tmp_path / 'series.parquet']
    assert FakeDataFrame.written_dataframes[-1].columns == [column_name]
    assert FakeDataFrame.written_dataframes[-1].rows == rows
    assert FakeDataFrame.written_metadata == [
        {polars_transform.PARQUET_QUERY_METADATA_KEY: (f'SELECT id FROM orders .| {expression} .> series.parquet')}
    ]


def test_run_polars_transform_reports_series_parquet_write_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_write(self: FakeDataFrame, path: str, *, metadata: dict[str, str]) -> None:
        raise OSError('disk full')

    monkeypatch.setattr(FakeDataFrame, 'write_parquet', fail_write)

    with pytest.raises(PolarsTransformError, match='Unable to write Parquet file'):
        run_polars_transform(
            make_transform("pl.Series('total', [1])"),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            'series.parquet',
        )


def test_run_polars_transform_reports_parquet_write_error() -> None:
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression='df',
        code=compile('df', '<test>', 'eval'),
        polars=FailingPolars,
        altair=FakeAltair,
    )

    with pytest.raises(PolarsTransformError, match='Unable to write Parquet file'):
        run_polars_transform(
            transform,
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            'orders.parquet',
        )


def test_run_polars_transform_parquet_write_error_keeps_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_partway(self: FakeDataFrame, path: str, *, metadata: dict[str, str]) -> None:
        Path(path).write_bytes(b'PAR1')
        raise OSError('disk full')

    monkeypatch.setattr(FakeDataFrame, 'write_parquet', fail_partway)
    path = tmp_path / 'orders.parquet'
    path.write_bytes(b'previous export')

    with pytest.raises(PolarsTransformError, match='disk full'):
        run_polars_transform(
            make_transform('df'),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            str(path),
        )

    assert path.read_bytes() == b'previous export'
    assert list(tmp_path.iterdir()) == [path]


def test_run_polars_transform_reports_disabled_altair_plot_output() -> None:
    result = run_polars_transform(
        make_transform('alt.Plot(df)'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
    )

    assert result.status_plain == 'image_protocol is unset in ~/.myclirc. Inline plotting is disabled.'


@pytest.mark.parametrize('image_protocol', ['iterm2', 'kitty'])
def test_run_polars_transform_renders_altair_plot_for_image_protocol(
    monkeypatch: pytest.MonkeyPatch,
    image_protocol: ImageProtocol,
) -> None:
    load_calls: list[None] = []
    FakePlot.scale_factors = []
    FakePlot.ppis = []
    FakeTheme.enabled = []
    monkeypatch.setattr(polars_transform, '_load_vl_convert', lambda: load_calls.append(None))

    result = run_polars_transform(
        make_transform('alt.Plot(df)'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
        image_protocol=image_protocol,
        plot_scale_factor=1.5,
        plot_ppi=144,
        plot_theme='dark',
    )

    assert load_calls == [None]
    assert FakePlot.scale_factors == [1.5]
    assert FakePlot.ppis == [144]
    assert FakeTheme.enabled == ['dark']
    assert result == SQLResult(image=b'png image', image_protocol=image_protocol)


@pytest.mark.parametrize(
    ('path', 'plot_format', 'expected_scale_factors', 'expected_ppis', 'expected_load_calls', 'output_kind'),
    [
        ('plot.png', 'png', [1.5], [144], [None], 'image'),
        ('plot.pdf', 'pdf', [1.5], [], [None], 'image'),
        ('plot.SVG', 'svg', [1.5], [], [None], 'image'),
        ('plot.html', 'html', [], [], [], 'document'),
    ],
)
def test_run_polars_transform_writes_altair_plot_to_file(
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    plot_format: str,
    expected_scale_factors: list[float],
    expected_ppis: list[int],
    expected_load_calls: list[None],
    output_kind: str,
) -> None:
    load_calls: list[None] = []
    FakePlot.formats = []
    FakePlot.scale_factors = []
    FakePlot.ppis = []
    FakePlot.saved_paths = []
    FakeTheme.enabled = []
    monkeypatch.setattr(polars_transform, '_load_vl_convert', lambda: load_calls.append(None))

    result = run_polars_transform(
        make_transform('alt.Plot(df)'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
        path,
        image_protocol='none',
        plot_scale_factor=1.5,
        plot_ppi=144,
        plot_theme='dark',
    )

    assert result == SQLResult(status=f'Wrote {plot_format.upper()} {output_kind} to {path}.')
    assert load_calls == expected_load_calls
    assert FakePlot.formats == [plot_format]
    assert FakePlot.saved_paths == [path]
    assert FakePlot.scale_factors == expected_scale_factors
    assert FakePlot.ppis == expected_ppis
    assert FakeTheme.enabled == ['dark']


@pytest.mark.parametrize('plot_format', ['png', 'pdf', 'svg', 'html'])
def test_run_polars_transform_reports_altair_file_write_error(
    monkeypatch: pytest.MonkeyPatch,
    plot_format: str,
) -> None:
    monkeypatch.setattr(polars_transform, '_load_vl_convert', lambda: None)
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression='alt.Plot(df)',
        code=compile('alt.Plot(df)', '<test>', 'eval'),
        polars=FakePolars,
        altair=FailingAltair,
    )

    path = f'plot.{plot_format}'
    with pytest.raises(
        PolarsTransformError,
        match=f'Unable to write {plot_format.upper()} file "{path}": OSError: renderer failed',
    ):
        run_polars_transform(
            transform,
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            path,
        )


def test_run_polars_transform_uses_integer_default_plot_ppi(monkeypatch: pytest.MonkeyPatch) -> None:
    FakePlot.ppis = []
    monkeypatch.setattr(polars_transform, '_load_vl_convert', lambda: None)

    run_polars_transform(
        make_transform('alt.Plot(df)'),
        iter([SQLResult(header=['id'], rows=[(1,)])]),
        image_protocol='kitty',
    )

    assert FakePlot.ppis == [200]


def test_run_polars_transform_reports_invalid_altair_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(polars_transform, '_load_vl_convert', lambda: None)

    def fail_enable(_name: str) -> None:
        raise ValueError('unknown theme')

    monkeypatch.setattr(FakeTheme, 'enable', fail_enable)

    with pytest.raises(PolarsTransformError, match='Unable to enable Altair plot theme "not-a-theme": ValueError: unknown theme'):
        run_polars_transform(
            make_transform('alt.Plot(df)'),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            image_protocol='kitty',
            plot_theme='not-a-theme',
        )


def test_run_polars_transform_reports_altair_plot_render_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(polars_transform, '_load_vl_convert', lambda: None)
    transform = PolarsTransform(
        sql='SELECT id FROM orders',
        expression='alt.Plot(df)',
        code=compile('alt.Plot(df)', '<test>', 'eval'),
        polars=FakePolars,
        altair=FailingAltair,
    )

    with pytest.raises(PolarsTransformError, match='Unable to render Altair plot: OSError: renderer failed'):
        run_polars_transform(
            transform,
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            image_protocol='iterm2',
        )


def test_run_polars_transform_reports_missing_altair_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_load() -> None:
        raise PolarsTransformError('Altair plot rendering requires vl-convert-python. Install mycli[dataframe].')

    monkeypatch.setattr(polars_transform, '_load_vl_convert', fail_load)

    with pytest.raises(PolarsTransformError, match='requires vl-convert-python'):
        run_polars_transform(
            make_transform('alt.Plot(df)'),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            image_protocol='iterm2',
        )


def test_run_polars_transform_rejects_altair_plot_parquet_output() -> None:
    with pytest.raises(PolarsTransformError, match='Altair plots can only be written'):
        run_polars_transform(
            make_transform('alt.Plot(df)'),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            'plot.parquet',
            image_protocol='iterm2',
        )


@pytest.mark.parametrize(
    ('expression', 'path', 'message'),
    [
        ('df', 'data.pdf', 'DataFrame results can only be written'),
        ("pl.Series('id', [1])", 'data.svg', 'Series results can only be written'),
        ('df', 'data.html', 'DataFrame results can only be written'),
    ],
)
def test_run_polars_transform_rejects_dataframe_and_series_plot_output(
    expression: str,
    path: str,
    message: str,
) -> None:
    with pytest.raises(PolarsTransformError, match=message):
        run_polars_transform(
            make_transform(expression),
            iter([SQLResult(header=['id'], rows=[(1,)])]),
            path,
        )


def test_prepare_polars_transform_supports_direct_parquet_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('mycli.packages.dataframes.transform._load_polars', lambda: FakePolars)

    transform = prepare_polars_transform('SELECT id FROM orders', None)

    assert transform.expression is None
    assert transform.altair is None


@pytest.mark.parametrize(
    'results',
    [
        iter([]),
        iter([SQLResult(status='OK')]),
        iter([SQLResult(header=['id'], rows=[(1,)]), SQLResult(status='OK')]),
    ],
)
def test_run_polars_transform_rejects_non_single_tabular_result(results: Iterator[SQLResult]) -> None:
    with pytest.raises(PolarsTransformError):
        run_polars_transform(make_transform('df'), results)


def test_run_polars_transform_reports_expression_error() -> None:
    with pytest.raises(PolarsTransformError, match='ZeroDivisionError'):
        run_polars_transform(make_transform('1 / 0'), iter([SQLResult(header=['id'], rows=[(1,)])]))


def test_run_polars_transform_expands_user_in_plot_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))

    result = run_polars_transform(make_transform('alt.Plot(df)'), iter([SQLResult(header=['id'], rows=[(1,)])]), '~/plot.html')

    assert FakePlot.saved_paths[-1] == os.path.expanduser('~/plot.html')
    assert result.status == 'Wrote HTML document to ~/plot.html.'
