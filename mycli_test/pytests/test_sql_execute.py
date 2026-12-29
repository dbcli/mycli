# type: ignore

from collections.abc import Callable
from datetime import time
import os
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from prompt_toolkit.formatted_text import FormattedText
import pymysql
import pytest

from mycli.constants import TEST_DATABASE
from mycli.packages.execution import sql_execute
from mycli.packages.execution.background_runner import BackgroundSSCursor
from mycli.packages.execution.sql_execute import ServerInfo, ServerSpecies, SQLExecute
from mycli.packages.special_commands import io_commands
from mycli.packages.sql_result.sql_result import SQLResult
from mycli_test.utils import dbtest, is_expanded_output, make_streaming_cursor, run, set_expanded_output


def assert_result_equal(
    result,
    preamble=None,
    header=None,
    rows=None,
    status=None,
    status_plain=None,
    postamble=None,
    auto_status=True,
    assert_contains=False,
):
    """Assert that an sql_execute.run() result matches the expected values."""
    if status_plain is None and auto_status and rows:
        status_plain = f"{len(rows)} row{'s' if len(rows) > 1 else ''} in set"
        status = FormattedText([('', status_plain)])
    fields = {
        "preamble": preamble,
        "header": header,
        "rows": rows,
        "postamble": postamble,
        "status": status,
        "status_plain": status_plain,
    }

    if assert_contains:
        # Do a loose match on the results using the *in* operator.
        for key, field in fields.items():
            if field:
                assert field in result[0][key]
    else:
        # Do an exact match on the fields.
        assert result == [fields]


@dbtest
def test_timediff_negative_value(executor):
    sql = "select timediff('2020-11-11 01:01:01', '2020-11-11 01:02:01')"
    result = run(executor, sql)
    # negative value comes back as str
    assert result[0]["rows"][0][0] == "-00:01:00"


@dbtest
def test_timediff_positive_value(executor):
    sql = "select timediff('2020-11-11 01:02:01', '2020-11-11 01:01:01')"
    result = run(executor, sql)
    # positive value comes back as datetime.time
    assert result[0]["rows"][0][0] == time(0, 1)


@dbtest
def test_get_result_status_without_warning(executor):
    sql = "select 1"
    result = run(executor, sql)
    assert result[0]["status_plain"] == "1 row in set"


@dbtest
def test_get_result_status_with_warning(executor):
    sql = "SELECT 1 + '0 foo'"
    result = run(executor, sql)
    assert result[0]["status"] == FormattedText([
        ('', '1 row in set'),
        ('', ', '),
        ('class:output.status.warning-count', '1 warning'),
    ])
    assert result[0]["status_plain"] == "1 row in set, 1 warning"


@dbtest
def test_conn(executor):
    run(executor, """create table test(a text)""")
    run(executor, """insert into test values('abc')""")
    results = run(executor, """select * from test""")

    assert_result_equal(results, header=["a"], rows=[("abc",)])


@dbtest
def test_bools(executor):
    run(executor, """create table test(a boolean)""")
    run(executor, """insert into test values(True)""")
    results = run(executor, """select * from test""")

    assert_result_equal(results, header=["a"], rows=[(1,)])


@dbtest
def test_binary(executor):
    run(executor, """create table bt(geom linestring NOT NULL)""")
    run(executor, "INSERT INTO bt VALUES (ST_GeomFromText('LINESTRING(116.37604 39.73979,116.375 39.73965)'));")
    results = run(executor, """select * from bt""")

    geom = (
        b"\x00\x00\x00\x00\x01\x02\x00\x00\x00\x02\x00\x00\x009\x7f\x13\n"
        b"\x11\x18]@4\xf4Op\xb1\xdeC@\x00\x00\x00\x00\x00\x18]@B>\xe8\xd9"
        b"\xac\xdeC@"
    )

    assert_result_equal(results, header=["geom"], rows=[(geom,)])


@dbtest
def test_table_and_columns_query(executor):
    run(executor, "create table a(x text, y text)")
    run(executor, "create table b(z text)")

    assert set(executor.tables()) == {("a",), ("b",)}
    assert set(executor.table_columns()) == {("a", "x"), ("a", "y"), ("b", "z")}


@dbtest
def test_database_list(executor):
    databases = executor.databases()
    assert TEST_DATABASE in databases


@dbtest
def test_invalid_syntax(executor):
    with pytest.raises(pymysql.ProgrammingError) as excinfo:
        run(executor, "invalid syntax!")
    assert "You have an error in your SQL syntax;" in str(excinfo.value)


@dbtest
def test_invalid_column_name(executor):
    with pytest.raises(pymysql.err.OperationalError) as excinfo:
        run(executor, "select invalid command")
    assert "Unknown column 'invalid' in 'field list'" in str(excinfo.value)


@dbtest
def test_unicode_support_in_output(executor):
    run(executor, "create table unicodechars(t text)")
    run(executor, "insert into unicodechars (t) values ('é')")

    # See issue #24, this raises an exception without proper handling
    results = run(executor, "select * from unicodechars")
    assert_result_equal(results, header=["t"], rows=[("é",)])


@dbtest
def test_multiple_queries_same_line(executor):
    results = run(executor, "select 'foo'; select 'bar'")

    expected = [
        {
            "preamble": None,
            "header": ["foo"],
            "rows": [("foo",)],
            "postamble": None,
            "status_plain": "1 row in set",
            'status': FormattedText([('', '1 row in set')]),
        },
        {
            "preamble": None,
            "header": ["bar"],
            "rows": [("bar",)],
            "postamble": None,
            "status_plain": "1 row in set",
            'status': FormattedText([('', '1 row in set')]),
        },
    ]
    assert expected == results


@dbtest
def test_multiple_queries_same_line_syntaxerror(executor):
    with pytest.raises(pymysql.ProgrammingError) as excinfo:
        run(executor, "select 'foo'; invalid syntax")
    assert "You have an error in your SQL syntax;" in str(excinfo.value)


@dbtest
@pytest.mark.skipif(os.name == "nt", reason="Bug: fails on Windows, needs fixing, singleton of FQ not working right")
def test_favorite_query(executor, monkeypatch):
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', io_commands.favorite_queries, raising=False)
    set_expanded_output(False)
    run(executor, "create table test(a text)")
    run(executor, "insert into test values('abc')")
    run(executor, "insert into test values('def')")

    results = run(executor, "\\fs test-a select * from test where a like 'a%'")
    assert_result_equal(results, status="Saved.", status_plain="Saved.")

    results = run(executor, "\\f test-a")
    assert_result_equal(results, preamble="> select * from test where a like 'a%'", header=["a"], rows=[("abc",)], auto_status=False)

    results = run(executor, "\\fd test-a")
    assert_result_equal(results, status="test-a: Deleted.", status_plain="test-a: Deleted.")


@dbtest
@pytest.mark.skipif(os.name == "nt", reason="Bug: fails on Windows, needs fixing, singleton of FQ not working right")
def test_favorite_query_multiple_statement(executor, monkeypatch):
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', io_commands.favorite_queries, raising=False)
    set_expanded_output(False)
    run(executor, "create table test(a text)")
    run(executor, "insert into test values('abc')")
    run(executor, "insert into test values('def')")

    results = run(executor, "\\fs test-ad select * from test where a like 'a%'; select * from test where a like 'd%'")
    assert_result_equal(results, status="Saved.", status_plain="Saved.")

    results = run(executor, "\\f test-ad")
    expected = [
        {
            "preamble": "> select * from test where a like 'a%'",
            "header": ["a"],
            "rows": [("abc",)],
            "postamble": None,
            "status": None,
            "status_plain": None,
        },
        {
            "preamble": "> select * from test where a like 'd%'",
            "header": ["a"],
            "rows": [("def",)],
            "postamble": None,
            "status": None,
            "status_plain": None,
        },
    ]
    assert expected == results

    results = run(executor, "\\fd test-ad")
    assert_result_equal(results, status="test-ad: Deleted.", status_plain="test-ad: Deleted.")


@dbtest
@pytest.mark.skipif(os.name == "nt", reason="Bug: fails on Windows, needs fixing, singleton of FQ not working right")
def test_favorite_query_expanded_output(executor, monkeypatch):
    monkeypatch.setattr(io_commands.FavoriteQueries, 'instance', io_commands.favorite_queries, raising=False)
    set_expanded_output(False)
    run(executor, """create table test(a text)""")
    run(executor, """insert into test values('abc')""")

    results = run(executor, "\\fs test-ae select * from test")
    assert_result_equal(results, status="Saved.", status_plain="Saved.")

    results = run(executor, "\\f test-ae \\G")
    assert is_expanded_output() is True
    assert_result_equal(results, preamble="> select * from test", header=["a"], rows=[("abc",)], auto_status=False)

    set_expanded_output(False)

    results = run(executor, "\\fd test-ae")
    assert_result_equal(results, status="test-ae: Deleted.", status_plain="test-ae: Deleted.")


@dbtest
def test_collapsed_output_special_command(executor):
    set_expanded_output(True)
    run(executor, "select 1\\g")
    assert is_expanded_output() is False


@dbtest
def test_expanded_output_applies_to_one_query(executor):
    set_expanded_output(False)
    run(executor, "select 1\\G")
    assert is_expanded_output() is True
    run(executor, "select 2")
    assert is_expanded_output() is False


@dbtest
def test_special_command(executor):
    results = run(executor, "\\?")
    assert_result_equal(results, rows=("/quit", "/q", "/quit", "Quit."), header="Command", assert_contains=True, auto_status=False)


@dbtest
def test_cd_command_without_a_folder_name(executor):
    results = run(executor, "system cd")
    assert_result_equal(
        results, status="Exactly one directory name must be provided.", status_plain="Exactly one directory name must be provided."
    )


@dbtest
@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_cd_command_with_one_nonexistent_folder_name(executor):
    results = run(executor, 'system cd nonexistent_folder_name')
    assert_result_equal(results, status='No such file or directory', status_plain='No such file or directory')


@dbtest
def test_cd_command_with_one_real_folder_name(executor, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    doc_dir = tmp_path / 'doc'
    doc_dir.mkdir()
    results = run(executor, 'system cd doc')
    # todo would be better to capture stderr but there was a problem with capsys
    assert results[0]['status_plain'] is None


@dbtest
def test_cd_command_with_two_folder_names(executor):
    results = run(executor, "system cd one two")
    assert_result_equal(
        results, status='Exactly one directory name must be provided.', status_plain='Exactly one directory name must be provided.'
    )


@dbtest
def test_cd_command_unbalanced(executor):
    results = run(executor, "system cd 'one")
    assert_result_equal(
        results,
        status='Cannot parse system command: No closing quotation',
        status_plain='Cannot parse system command: No closing quotation',
    )


@dbtest
def test_system_command_not_found(executor):
    results = run(executor, "system xyz")
    if os.name == "nt":
        assert_result_equal(results, status_plain="OSError: The system cannot find the file specified", assert_contains=True)
    else:
        assert_result_equal(results, status_plain="OSError: No such file or directory", assert_contains=True)


@dbtest
def test_system_command_output(executor):
    eol = os.linesep
    results = run(executor, "system echo mycli rocks")
    assert_result_equal(results, preamble=f"mycli rocks{eol}")


@dbtest
def test_cd_command_current_dir(executor):
    test_path = os.path.abspath(os.path.dirname(__file__))
    run(executor, f"system cd {test_path}")
    assert os.getcwd() == test_path


@dbtest
def test_unicode_support(executor):
    results = run(executor, "SELECT '日本語' AS japanese;")
    assert_result_equal(results, header=["japanese"], rows=[("日本語",)])


@dbtest
def test_timestamp_null(executor):
    run(executor, """create table ts_null(a timestamp null)""")
    run(executor, """insert into ts_null values(null)""")
    results = run(executor, """select * from ts_null""")
    assert_result_equal(results, header=["a"], rows=[(None,)])


@dbtest
def test_datetime_null(executor):
    run(executor, """create table dt_null(a datetime null)""")
    run(executor, """insert into dt_null values(null)""")
    results = run(executor, """select * from dt_null""")
    assert_result_equal(results, header=["a"], rows=[(None,)])


@dbtest
def test_date_null(executor):
    run(executor, """create table date_null(a date null)""")
    run(executor, """insert into date_null values(null)""")
    results = run(executor, """select * from date_null""")
    assert_result_equal(results, header=["a"], rows=[(None,)])


@dbtest
def test_time_null(executor):
    run(executor, """create table time_null(a time null)""")
    run(executor, """insert into time_null values(null)""")
    results = run(executor, """select * from time_null""")
    assert_result_equal(results, header=["a"], rows=[(None,)])


@dbtest
def test_multiple_results(executor):
    query = """CREATE PROCEDURE dmtest()
        BEGIN
          SELECT 1;
          SELECT 2;
        END"""
    executor.conn.cursor().execute(query)

    results = run(executor, "call dmtest;")
    expected = [
        {
            "preamble": None,
            "header": ["1"],
            "rows": [(1,)],
            "postamble": None,
            "status_plain": "1 row in set",
            'status': FormattedText([('', '1 row in set')]),
        },
        {
            "preamble": None,
            "header": ["2"],
            "rows": [(2,)],
            "postamble": None,
            "status_plain": "1 row in set",
            'status': FormattedText([('', '1 row in set')]),
        },
    ]
    assert results == expected


@pytest.mark.parametrize(
    "version_string, species, parsed_version_string, version",
    (
        ("5.7.25-TiDB-v6.1.0", "TiDB", "6.1.0", 60100),
        ("8.0.11-TiDB-v7.2.0-alpha-69-g96e9e68daa", "TiDB", "7.2.0", 70200),
        ("5.7.32-35", "Percona", "5.7.32", 50732),
        ("5.7.32-0ubuntu0.18.04.1", "MySQL", "5.7.32", 50732),
        ("10.5.8-MariaDB-1:10.5.8+maria~focal", "MariaDB", "10.5.8", 100508),
        ("5.5.5-10.5.8-MariaDB-1:10.5.8+maria~focal", "MariaDB", "10.5.8", 100508),
        ("10.6.19-15-MariaDB-enterprise-log", "MariaDB", "10.6.19", 100619),
        ("5.5.5-10.2.30-5-MariaDB-enterprise-log", "MariaDB", "10.2.30", 100230),
        ("5.0.16-pro-nt-log", "MySQL", "5.0.16", 50016),
        ("5.1.5a-alpha", "MySQL", "5.1.5", 50105),
        # Plain X.Y.Z with no suffix (e.g. Homebrew MySQL)
        ("5.7.99", "MySQL", "5.7.99", 50799),
        ("unexpected version string", None, "", 0),
        ("", None, "", 0),
        (None, None, "", 0),
    ),
)
def test_version_parsing(version_string, species, parsed_version_string, version):
    server_info = ServerInfo.from_version_string(version_string)
    assert (server_info.species and server_info.species.name) == species or ServerSpecies.MySQL
    assert server_info.version_str == parsed_version_string
    assert server_info.version == version


@pytest.mark.parametrize(
    'version_string, expected',
    (
        ('5.7.32', 50732),
        ('8.0.11', 80011),
        ('10.5.8', 100508),
    ),
)
def test_calc_mysql_version_value(version_string: str, expected: int) -> None:
    assert ServerInfo.calc_mysql_version_value(version_string) == expected


@pytest.mark.parametrize(
    'version_string',
    (
        None,
        '',
        123,
        '8.0',
        '8.0.11.1',
        'unexpected version string',
    ),
)
def test_calc_mysql_version_value_returns_zero_for_invalid_input(version_string: object) -> None:
    assert ServerInfo.calc_mysql_version_value(version_string) == 0


@pytest.mark.parametrize('version_string', ('8.0.x', '8.x.11', 'x.0.11'))
def test_calc_mysql_version_value_raises_for_non_numeric_parts(version_string: str) -> None:
    with pytest.raises(ValueError):
        ServerInfo.calc_mysql_version_value(version_string)


@pytest.mark.parametrize(
    ('server_info', 'expected'),
    (
        (ServerInfo(ServerSpecies.MySQL, '8.0.36'), 'MySQL 8.0.36'),
        (ServerInfo(None, '8.0.36'), '8.0.36'),
    ),
)
def test_server_info_string_representation(server_info: ServerInfo, expected: str) -> None:
    assert str(server_info) == expected


@pytest.mark.parametrize(
    'column_type, expected',
    (
        ("enum('small','medium','large')", ["small", "medium", "large"]),
        ("ENUM('yes','no')", ["yes", "no"]),
        ("enum('a,b','c')", ["a,b", "c"]),
        ("enum('it''s','can\\\\t')", ["it's", "can\\t"]),
    ),
)
def test_parse_enum_values(column_type: str, expected: list[str]) -> None:
    assert SQLExecute._parse_enum_values(column_type) == expected


@pytest.mark.parametrize(
    ('column_type', 'expected'),
    [("enum(", []), ("enum('first','unfinished", ['first']), ("enum('first'", ['first'])],
)
def test_parse_enum_values_tolerates_missing_closing_parenthesis(column_type: str, expected: list[str]) -> None:
    assert SQLExecute._parse_enum_values(column_type) == expected


def test_constructor_initializes_state_before_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    states: list[dict[str, object]] = []

    def connect(executor: SQLExecute) -> None:
        states.append(vars(executor).copy())

    monkeypatch.setattr(SQLExecute, 'connect', connect)
    ssl = {'ca': '/certs/ca.pem'}

    SQLExecute(
        database='database',
        user='user',
        password='password',
        host='host',
        port=3307,
        socket='/tmp/mysql.sock',
        character_set='utf8mb4',
        local_infile=True,
        ssl=ssl,
        init_command='select 1',
        unbuffered=True,
        display_dsn='mysql://user@host/database',
    )

    assert states == [
        {
            'dbname': 'database',
            'user': 'user',
            'password': 'password',
            'host': 'host',
            'port': 3307,
            'socket': '/tmp/mysql.sock',
            'character_set': 'utf8mb4',
            'local_infile': True,
            'ssl': ssl,
            'display_dsn': 'mysql://user@host/database',
            'server_info': None,
            'connection_id': None,
            'init_command': 'select 1',
            'unbuffered': True,
            'conn': None,
            'background_runner': None,
        }
    ]


@pytest.mark.parametrize('column_type', ('', 'varchar(255)', "set('a','b')", None))
def test_parse_enum_values_returns_empty_list_for_non_enum_input(column_type: str | None) -> None:
    assert SQLExecute._parse_enum_values(column_type) == []


class DummyConnection:
    def __init__(self, server_version: str, close_error: Exception | None = None) -> None:
        self.server_version = server_version
        self.host = 'initial-host'
        self.port = 3306
        self.close_calls = 0
        self.connect_calls = 0
        self.close_error = close_error

    def close(self) -> None:
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error

    def connect(self) -> None:
        self.connect_calls += 1


class FakeQueryCursor:
    def __init__(
        self,
        nextset_steps: list[tuple[bool, int, object | None]] | None = None,
    ) -> None:
        self.executed: list[str] = []
        self.rowcount = 1
        self.description: object | None = [('column',)]
        self.warning_count = 0
        self._nextset_steps = list(nextset_steps or [])

    def execute(self, sql: str) -> None:
        self.executed.append(sql)

    def nextset(self) -> bool:
        if not self._nextset_steps:
            return False

        has_next, rowcount, description = self._nextset_steps.pop(0)
        self.rowcount = rowcount
        self.description = description
        return has_next


class FakeQueryConnection:
    def __init__(self, cursors: list[FakeQueryCursor]) -> None:
        self.cursors = list(cursors)
        self.cursor_calls = 0

    def cursor(self) -> FakeQueryCursor:
        cursor = self.cursors[self.cursor_calls]
        self.cursor_calls += 1
        return cursor


class FakeMetadataCursor:
    def __init__(
        self,
        rows: list[tuple[object, ...]],
        execute_error: Exception | None = None,
    ) -> None:
        self.rows = rows
        self.execute_error = execute_error
        self.executed: list[tuple[str, tuple[object, ...] | None]] = []
        self.entered = False
        self.exited = False

    def __enter__(self) -> 'FakeMetadataCursor':
        self.entered = True
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.exited = True

    def execute(self, sql: str, params: tuple[object, ...] | None = None) -> None:
        self.executed.append((sql, params))
        if self.execute_error is not None:
            raise self.execute_error

    def fetchall(self) -> list[tuple[object, ...]]:
        return self.rows

    def fetchone(self) -> tuple[object, ...] | None:
        if self.rows:
            return self.rows[0]
        return None

    def __iter__(self):
        return iter(self.rows)


class FakeMetadataConnection:
    def __init__(self, cursor: FakeMetadataCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> FakeMetadataCursor:
        return self._cursor


class FakeConnectionIdCursor:
    def __init__(self, row: tuple[int] | None) -> None:
        self.row = row

    def fetchone(self) -> tuple[int] | None:
        return self.row


class FakeSelectableConnection:
    def __init__(self) -> None:
        self.selected_databases: list[str] = []

    def select_db(self, db: str) -> None:
        self.selected_databases.append(db)


class FakeSSLContext:
    def __init__(self) -> None:
        self.check_hostname = True
        self.verify_mode = None
        self.minimum_version = None
        self.maximum_version = None
        self.loaded_cert_chain: tuple[str, str | None] | None = None
        self.cipher_string: str | None = None

    def load_cert_chain(self, certfile: str, keyfile: str | None = None) -> None:
        self.loaded_cert_chain = (certfile, keyfile)

    def set_ciphers(self, cipher_string: str) -> None:
        self.cipher_string = cipher_string


def make_executor_for_connect_tests() -> SQLExecute:
    executor = SQLExecute.__new__(SQLExecute)
    executor.dbname = 'stored_db'
    executor.user = 'stored_user'
    executor.password = 'stored_password'
    executor.host = 'stored_host'
    executor.port = 3306
    executor.socket = '/tmp/mysql.sock'
    executor.character_set = 'utf8mb4'
    executor.local_infile = True
    executor.ssl = {'ca': '/stored/ca.pem'}
    executor.display_dsn = None
    executor.server_info = None
    executor.connection_id = None
    executor.init_command = 'select 1'
    executor.unbuffered = False
    executor.sandbox_mode = False
    executor.conn = None
    return executor


def make_executor_for_run_tests(conn: object | None = None) -> SQLExecute:
    executor = SQLExecute.__new__(SQLExecute)
    executor.conn = conn
    return executor


def test_connect_skips_doris_probe_for_mariadb(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None
    conn = DummyConnection('10.11.6-MariaDB')
    monkeypatch.setattr(sql_execute.pymysql, 'connect', Mock(return_value=conn))
    monkeypatch.setattr(executor, 'reset_connection_id', Mock())
    probe = Mock()
    monkeypatch.setattr(executor, '_probe_doris_version', probe)

    executor.connect()

    probe.assert_not_called()
    assert executor.server_info.species == ServerSpecies.MariaDB
    assert executor.server_info.version_str == '10.11.6'


def test_connect_reattaches_existing_background_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None
    executor.background_runner = Mock()
    executor.conn = DummyConnection('5.7.0')
    conn = DummyConnection('5.7.0')
    monkeypatch.setattr(sql_execute.pymysql, 'connect', Mock(return_value=conn))
    monkeypatch.setattr(executor, 'reset_connection_id', Mock())
    monkeypatch.setattr(executor, '_probe_doris_version', Mock(return_value=None))

    executor.connect()

    executor.background_runner.attach.assert_called_once_with(conn, executor.connect_query_monitor)


def test_connect_query_monitor_uses_isolated_connection_options(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None
    executor.unbuffered = True
    conn = DummyConnection('5.7.0')
    monitor = DummyConnection('5.7.0')
    connect = Mock(side_effect=[conn, monitor])
    monkeypatch.setattr(sql_execute.pymysql, 'connect', connect)
    monkeypatch.setattr(executor, 'reset_connection_id', Mock())
    monkeypatch.setattr(executor, '_probe_doris_version', Mock(return_value=None))
    executor.connect()
    session_options = connect.call_args.kwargs.copy()

    assert executor.connect_query_monitor() is monitor

    expected = dict(session_options)
    expected.update(
        database=None,
        init_command=None,
        cursorclass=sql_execute.Cursor,
        defer_connect=False,
        autocommit=True,
        connect_timeout=2,
        read_timeout=2,
        write_timeout=2,
    )
    assert connect.call_args.kwargs == expected
    assert session_options['database'] == 'stored_db'
    assert session_options['init_command'] == 'select 1'
    assert session_options['cursorclass'] is pymysql.cursors.SSCursor
    assert executor.conn is conn


def test_set_background_runner_attaches_to_connection() -> None:
    conn = DummyConnection('5.7.0')
    executor = make_executor_for_run_tests(conn)
    runner = Mock()

    executor.set_background_runner(runner)

    assert executor.background_runner is runner
    runner.attach.assert_called_once_with(conn, executor.connect_query_monitor)


def test_set_background_runner_detaches_previous_before_attaching_replacement() -> None:
    conn = DummyConnection('5.7.0')
    executor = make_executor_for_run_tests(conn)
    previous = Mock()
    executor.background_runner = previous
    runner = Mock()

    def attach(connection: object, factory: Callable[[], object]) -> None:
        previous.detach.assert_called_once_with()
        assert connection is conn
        assert factory == executor.connect_query_monitor

    runner.attach.side_effect = attach

    executor.set_background_runner(runner)

    assert executor.background_runner is runner
    runner.attach.assert_called_once_with(conn, executor.connect_query_monitor)


def test_set_background_runner_none_detaches_previous() -> None:
    executor = make_executor_for_run_tests(DummyConnection('5.7.0'))
    previous = Mock()
    executor.background_runner = previous

    executor.set_background_runner(None)

    previous.detach.assert_called_once_with()
    assert executor.background_runner is None


def test_set_background_runner_without_connection_defers_attachment() -> None:
    executor = make_executor_for_run_tests()
    runner = Mock()

    executor.set_background_runner(runner)

    assert executor.background_runner is runner
    runner.attach.assert_not_called()


def test_connect_updates_connection_state_and_merges_overrides(monkeypatch) -> None:
    executor = make_executor_for_connect_tests()
    previous_conn = DummyConnection(
        server_version='5.7.0',
        close_error=pymysql.err.Error(),
    )
    executor.conn = previous_conn
    executor.display_dsn = 'mysql://display@example.com/db'

    new_conn = DummyConnection(server_version='8.0.36-0ubuntu0.22.04.1')
    connect_kwargs = {}
    reset_calls = []
    ssl_context = object()
    ssl_params = {'ca': '/override/ca.pem'}

    def fake_connect(**kwargs):
        connect_kwargs.update(kwargs)
        return new_conn

    def fake_create_ssl_ctx(self, sslp):
        assert self is executor
        assert sslp == ssl_params
        return ssl_context

    def fake_reset_connection_id(self) -> None:
        assert self is executor
        reset_calls.append(True)
        self.connection_id = 42

    monkeypatch.setattr(sql_execute.pymysql, 'connect', fake_connect)
    monkeypatch.setattr(SQLExecute, '_create_ssl_ctx', fake_create_ssl_ctx)
    monkeypatch.setattr(SQLExecute, 'reset_connection_id', fake_reset_connection_id)

    executor.connect(
        database='override_db',
        user='override_user',
        password='override_password',
        host='override_host',
        port=3307,
        character_set='latin1',
        local_infile=False,
        ssl=ssl_params,
        init_command='select 1; select 2',
        unbuffered=True,
    )

    assert connect_kwargs['database'] == 'override_db'
    assert connect_kwargs['user'] == 'override_user'
    assert connect_kwargs['password'] == 'override_password'
    assert connect_kwargs['host'] == 'override_host'
    assert connect_kwargs['port'] == 3307
    assert connect_kwargs['unix_socket'] == '/tmp/mysql.sock'
    assert connect_kwargs['charset'] == 'latin1'
    assert connect_kwargs['local_infile'] is False
    assert connect_kwargs['ssl'] is ssl_context
    assert connect_kwargs['defer_connect'] is False
    assert connect_kwargs['init_command'] == 'select 1; select 2'
    assert connect_kwargs['cursorclass'] is sql_execute.pymysql.cursors.SSCursor
    assert connect_kwargs['client_flag'] & sql_execute.pymysql.constants.CLIENT.INTERACTIVE
    assert connect_kwargs['client_flag'] & sql_execute.pymysql.constants.CLIENT.MULTI_STATEMENTS
    assert connect_kwargs['program_name'] == 'mycli'
    assert previous_conn.close_calls == 1
    assert executor.conn is new_conn
    assert new_conn._mycli_display_dsn == 'mysql://display@example.com/db'
    assert executor.dbname == 'override_db'
    assert executor.user == 'override_user'
    assert executor.password == 'override_password'
    assert executor.host == 'override_host'
    assert executor.port == 3307
    assert executor.socket == '/tmp/mysql.sock'
    assert executor.character_set == 'latin1'
    assert executor.ssl == ssl_params
    assert executor.init_command == 'select 1; select 2'
    assert executor.unbuffered is True
    assert executor.connection_id == 42
    assert reset_calls == [True]
    assert executor.server_info is not None
    assert executor.server_info.version_str == '8.0.36'
    assert executor.server_info.version == 80036


@pytest.mark.parametrize('requested_user', [None, ''])
@pytest.mark.parametrize('resolved_user', ['andr\u00e9', b'andr\xe9'])
def test_connect_records_default_username(monkeypatch: pytest.MonkeyPatch, requested_user: str | None, resolved_user: str | bytes) -> None:
    executor = make_executor_for_connect_tests()
    executor.user = requested_user
    executor.ssl = None
    conn = Mock(user=resolved_user, encoding='latin1', server_version='5.7.0')
    monkeypatch.setattr(sql_execute.pymysql, 'connect', Mock(return_value=conn))
    monkeypatch.setattr(SQLExecute, 'reset_connection_id', Mock())
    monkeypatch.setattr(SQLExecute, '_probe_doris_version', Mock(return_value=None))

    executor.connect()

    assert executor.user == 'andr\u00e9'


def test_connect_sets_expired_password_flag(monkeypatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None

    new_conn = DummyConnection(server_version='8.0.36-0ubuntu0.22.04.1')
    connect_kwargs = {}

    def fake_connect(**kwargs):
        connect_kwargs.update(kwargs)
        return new_conn

    monkeypatch.setattr(sql_execute.pymysql, 'connect', fake_connect)
    monkeypatch.setattr(SQLExecute, 'reset_connection_id', lambda self: None)

    executor.connect()

    assert connect_kwargs['client_flag'] & sql_execute.pymysql.constants.CLIENT.HANDLE_EXPIRED_PASSWORDS
    assert executor.sandbox_mode is False


def test_connect_replaces_mysql_server_info_when_doris_probe_succeeds(monkeypatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None
    new_conn = DummyConnection(server_version='8.0.36')

    monkeypatch.setattr(sql_execute.pymysql, 'connect', lambda **_kwargs: new_conn)
    monkeypatch.setattr(SQLExecute, 'reset_connection_id', lambda self: None)
    monkeypatch.setattr(SQLExecute, '_probe_doris_version', lambda self: '2.1.7')

    executor.connect()

    assert executor.server_info is not None
    assert executor.server_info.species == ServerSpecies.Doris
    assert executor.server_info.version_str == '2.1.7'


def test_connect_falls_back_to_sandbox_on_1820(monkeypatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None

    new_conn = DummyConnection(server_version='8.0.36-0ubuntu0.22.04.1')
    call_count = 0
    sandbox_calls = []

    def fake_connect(**kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise pymysql.OperationalError(1820, 'must change password')
        return new_conn

    def fake_connect_sandbox(self, conn):
        sandbox_calls.append(conn)

    monkeypatch.setattr(sql_execute.pymysql, 'connect', fake_connect)
    monkeypatch.setattr(SQLExecute, '_connect_sandbox', fake_connect_sandbox)

    executor.connect()

    assert call_count == 2
    assert len(sandbox_calls) == 1
    assert executor.sandbox_mode is True
    assert executor.server_info is None
    assert executor.connection_id is None


def test_connect_enters_sandbox_after_ssl_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = {'mode': 'auto'}
    new_conn = DummyConnection(server_version='8.0.36')
    connect = Mock(
        side_effect=[
            pymysql.OperationalError(sql_execute.CR_SSL_CONNECTION_ERROR, 'SSL unsupported'),
            pymysql.OperationalError(sql_execute.MUST_CHANGE_PASSWORD, 'must change password'),
            new_conn,
        ]
    )
    sandbox = Mock()
    monkeypatch.setattr(sql_execute.pymysql, 'connect', connect)
    monkeypatch.setattr(executor, '_connect_sandbox', sandbox)

    executor.connect()

    assert connect.call_count == 3
    initial, plaintext, raw_handshake = [call.kwargs for call in connect.call_args_list]
    assert 'ssl' in initial
    for kwargs in (plaintext, raw_handshake):
        assert 'ssl' not in kwargs
        assert kwargs['ssl_disabled'] is True
    assert plaintext['defer_connect'] is False
    assert raw_handshake['defer_connect'] is True
    assert raw_handshake['autocommit'] is None
    assert raw_handshake['init_command'] is None
    sandbox.assert_called_once_with(new_conn)
    assert executor.conn is new_conn
    assert executor.sandbox_mode is True
    assert executor.server_info is None
    assert executor.connection_id is None


def test_connect_ssl_fallback_succeeds_without_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = {'mode': 'auto'}
    new_conn = DummyConnection(server_version='8.0.36')
    connect = Mock(
        side_effect=[
            pymysql.OperationalError(sql_execute.CR_SSL_CONNECTION_ERROR, 'SSL unsupported'),
            new_conn,
        ]
    )
    monkeypatch.setattr(sql_execute.pymysql, 'connect', connect)
    monkeypatch.setattr(executor, 'reset_connection_id', lambda: None)
    monkeypatch.setattr(executor, '_probe_doris_version', lambda: None)

    executor.connect()

    assert connect.call_count == 2
    assert connect.call_args.kwargs['ssl_disabled'] is True
    assert 'ssl' not in connect.call_args.kwargs
    assert executor.conn is new_conn
    assert executor.sandbox_mode is False


@pytest.mark.parametrize('error_code', [1045, sql_execute.CR_SSL_CONNECTION_ERROR])
def test_connect_ssl_fallback_propagates_other_errors(monkeypatch: pytest.MonkeyPatch, error_code: int) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = {'mode': 'auto'}
    retry_error = pymysql.OperationalError(error_code, 'retry failed')
    connect = Mock(
        side_effect=[
            pymysql.OperationalError(sql_execute.CR_SSL_CONNECTION_ERROR, 'SSL unsupported'),
            retry_error,
        ]
    )
    monkeypatch.setattr(sql_execute.pymysql, 'connect', connect)

    with pytest.raises(pymysql.OperationalError) as exc_info:
        executor.connect()

    assert exc_info.value is retry_error
    assert connect.call_count == 2
    assert executor.conn is None


@pytest.mark.parametrize('ssl', [{'mode': 'on'}, {'mode': 'auto', 'check_hostname': True}])
def test_connect_required_or_verified_ssl_does_not_fall_back(monkeypatch: pytest.MonkeyPatch, ssl: dict[str, Any]) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = ssl
    error = pymysql.OperationalError(sql_execute.CR_SSL_CONNECTION_ERROR, 'SSL unsupported')
    connect = Mock(side_effect=error)
    monkeypatch.setattr(sql_execute.pymysql, 'connect', connect)

    with pytest.raises(pymysql.OperationalError) as exc_info:
        executor.connect()

    assert exc_info.value is error
    assert connect.call_count == 1


def test_connect_reraises_non_sandbox_operational_error(monkeypatch) -> None:
    executor = make_executor_for_connect_tests()
    executor.ssl = None

    def fake_connect(**_kwargs):
        raise pymysql.OperationalError(1045, 'access denied')

    monkeypatch.setattr(sql_execute.pymysql, 'connect', fake_connect)

    with pytest.raises(pymysql.OperationalError) as exc_info:
        executor.connect()

    assert exc_info.value.args == (1045, 'access denied')


def test_connect_sandbox_temporarily_disables_set_character_set() -> None:
    original_calls = []
    connect_observed_stub = []

    class FakeSandboxConnection:
        def set_character_set(self, *args, **kwargs) -> None:
            original_calls.append((args, kwargs))

        def connect(self) -> None:
            self.set_character_set('utf8mb4')
            connect_observed_stub.append(original_calls == [])

    conn = FakeSandboxConnection()
    original_set_character_set = conn.set_character_set

    SQLExecute._connect_sandbox(conn)

    assert connect_observed_stub == [True]
    assert conn.set_character_set == original_set_character_set
    conn.set_character_set('latin1')
    assert original_calls == [(('latin1',), {})]


def test_probe_doris_version_returns_none_without_connection() -> None:
    executor = make_executor_for_run_tests()
    executor.sandbox_mode = False
    executor.conn = None

    assert executor._probe_doris_version() is None


def test_probe_doris_version_returns_none_in_sandbox_mode() -> None:
    executor = make_executor_for_run_tests(FakeMetadataConnection(FakeMetadataCursor([])))
    executor.sandbox_mode = True

    assert executor._probe_doris_version() is None


def test_probe_doris_version_returns_none_when_query_has_no_rows() -> None:
    executor = make_executor_for_run_tests(FakeMetadataConnection(FakeMetadataCursor([])))
    executor.sandbox_mode = False

    assert executor._probe_doris_version() is None


def test_probe_doris_version_returns_none_when_server_is_not_doris() -> None:
    cursor = FakeMetadataCursor([('MySQL Community Server - GPL', '8.0.36')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.sandbox_mode = False

    assert executor._probe_doris_version() is None


def test_probe_doris_version_extracts_version_from_comment() -> None:
    cursor = FakeMetadataCursor([('doris-2.1.7-rc01', '8.0.0')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.sandbox_mode = False

    assert executor._probe_doris_version() == '2.1.7'


def test_probe_doris_version_falls_back_to_server_version() -> None:
    cursor = FakeMetadataCursor([('Apache Doris', 'doris-3.0.1')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.sandbox_mode = False

    assert executor._probe_doris_version() == '3.0.1'


def test_probe_doris_version_returns_empty_string_when_doris_version_cannot_be_parsed() -> None:
    cursor = FakeMetadataCursor([('Apache Doris', 'not parseable')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.sandbox_mode = False

    assert executor._probe_doris_version() == ''


def test_run_returns_empty_result_for_blank_statement(monkeypatch) -> None:
    split_inputs: list[str] = []

    def fake_split_queries(statement: str):
        split_inputs.append(statement)
        return iter(())

    monkeypatch.setattr(sql_execute.io_commands, 'split_queries', fake_split_queries)

    executor = make_executor_for_run_tests()

    assert list(executor.run('   \n\t  ')) == [SQLResult()]
    assert split_inputs == ['']


@pytest.mark.parametrize(
    'favorite_sql',
    [
        '\\fs test-name select 1; select 2',
        '/fs test-name select 1; select 2',
        '\\favorite save test-name select 1; select 2',
        '/favorite save test-name select 1; select 2',
        r'/fs test-name select 1\G; -- one',
    ],
)
def test_run_does_not_split_favorite_query(monkeypatch, favorite_sql: str) -> None:
    favorite_results = [SQLResult(status='Saved.')]
    cursor = FakeQueryCursor()
    execute_calls: list[str] = []

    def fake_execute(cur: FakeQueryCursor, sql: str) -> list[SQLResult]:
        assert cur is cursor
        execute_calls.append(sql)
        return favorite_results

    def fail_split_queries(_statement: str):
        raise AssertionError('split_queries() should not be called for favorite queries')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(sql_execute.io_commands, 'split_queries', fail_split_queries)

    executor = make_executor_for_run_tests(FakeQueryConnection([cursor]))

    assert list(executor.run(favorite_sql)) == favorite_results
    assert execute_calls == [favorite_sql]
    assert cursor.executed == []


def test_run_uses_special_command_results_without_regular_execution(monkeypatch) -> None:
    cursor = FakeQueryCursor()
    special_results = [SQLResult(status='special command')]

    def fake_execute(cur: FakeQueryCursor, sql: str) -> list[SQLResult]:
        assert cur is cursor
        assert sql == '\\dt'
        return special_results

    def fail_get_result(_self: SQLExecute, _cursor: object) -> SQLResult:
        raise AssertionError('get_result() should not be called for handled special commands')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(sql_execute.io_commands, 'split_queries', lambda statement: iter([statement]))
    monkeypatch.setattr(SQLExecute, 'get_result', fail_get_result)

    executor = make_executor_for_run_tests(FakeQueryConnection([cursor]))

    assert list(executor.run('\\dt')) == special_results
    assert cursor.executed == []


@pytest.mark.parametrize(
    ('sql', 'special_sql'),
    [
        ('/* c */ USE foo', 'use foo'),
        ('USE foo -- c', 'use foo'),
        ('/* c */ SELECT 1', '/* c */ SELECT 1'),
    ],
)
def test_run_recognizes_use_after_comment(monkeypatch: pytest.MonkeyPatch, sql: str, special_sql: str) -> None:
    cursor = FakeQueryCursor()
    execute_calls: list[str] = []

    def fake_execute(_cur: FakeQueryCursor, sql: str) -> list[SQLResult]:
        execute_calls.append(sql)
        if sql.startswith('use '):
            return [SQLResult(status='changed')]
        raise sql_execute.CommandNotFound('not a special command')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    executor = make_executor_for_run_tests(FakeQueryConnection([cursor]))

    results = list(executor.run(sql))

    assert execute_calls == [special_sql]
    assert results[0].query == sql
    assert cursor.executed == ([] if special_sql.startswith('use ') else [sql])


def test_run_falls_back_to_regular_sql_and_handles_output_flags(monkeypatch) -> None:
    cursors = [FakeQueryCursor(), FakeQueryCursor(), FakeQueryCursor(), FakeQueryCursor()]
    expanded_values: list[bool] = []
    explorer_values: list[bool] = []
    forced_horizontal_values: list[bool] = []
    get_result_calls: list[list[str]] = []

    def fake_execute(_cur: FakeQueryCursor, _sql: str) -> list[SQLResult]:
        raise sql_execute.CommandNotFound('not a special command')

    def fake_get_result(_self: SQLExecute, cursor: FakeQueryCursor) -> SQLResult:
        get_result_calls.append(list(cursor.executed))
        return SQLResult(status=f'ran {cursor.executed[-1]}')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(
        sql_execute.io_commands,
        'split_queries',
        lambda _statement: iter(['select 1\\G', 'select 2\\g', 'select 3\\x', 'select 4\\G\\x']),
    )
    monkeypatch.setattr(
        sql_execute.io_commands,
        'set_expanded_output',
        lambda value: expanded_values.append(value),
    )
    monkeypatch.setattr(
        sql_execute.io_commands,
        'set_forced_horizontal_output',
        lambda value: forced_horizontal_values.append(value),
    )
    monkeypatch.setattr(
        sql_execute.io_commands,
        'set_explorer_output',
        lambda value: explorer_values.append(value),
    )
    monkeypatch.setattr(SQLExecute, 'get_result', fake_get_result)

    executor = make_executor_for_run_tests(FakeQueryConnection(cursors))

    results = list(executor.run('select 1; select 2'))

    assert [result.status for result in results] == ['ran select 1', 'ran select 2', 'ran select 3', 'ran select 4\\G']
    # each query applies its own suffix only, and only one
    assert expanded_values == [True, False, False, False]
    assert explorer_values == [False, False, True, True]
    assert forced_horizontal_values == [False, True, False, False]
    assert [cursor.executed for cursor in cursors] == [['select 1'], ['select 2'], ['select 3'], ['select 4\\G']]
    assert get_result_calls == [['select 1'], ['select 2'], ['select 3'], ['select 4\\G']]


def test_run_applies_terminator_before_comment(monkeypatch: pytest.MonkeyPatch) -> None:
    cursors = [FakeQueryCursor(), FakeQueryCursor()]
    expanded_values: list[bool] = []
    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute.io_commands, 'set_expanded_output', expanded_values.append)

    executor = make_executor_for_run_tests(FakeQueryConnection(cursors))
    list(executor.run('select 1\\G; -- one\nselect 2'))

    assert [cursor.executed for cursor in cursors] == [['select 1; -- one'], ['select 2']]
    assert expanded_values == [True, False]


def test_run_yields_each_non_empty_result_set_until_nextset_is_false(monkeypatch) -> None:
    cursor = FakeQueryCursor(
        nextset_steps=[
            (True, 1, [('column',)]),
            (False, 1, [('column',)]),
        ]
    )
    get_result_calls: list[int] = []

    def fake_execute(_cur: FakeQueryCursor, _sql: str) -> list[SQLResult]:
        raise sql_execute.CommandNotFound('not a special command')

    def fake_get_result(_self: SQLExecute, _cursor: FakeQueryCursor) -> SQLResult:
        get_result_calls.append(len(get_result_calls) + 1)
        return SQLResult(status=f'result {len(get_result_calls)}')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(sql_execute.io_commands, 'split_queries', lambda statement: iter([statement]))
    monkeypatch.setattr(SQLExecute, 'get_result', fake_get_result)

    executor = make_executor_for_run_tests(FakeQueryConnection([cursor]))

    results = list(executor.run('call demo()'))

    assert [result.status for result in results] == ['result 1', 'result 2']
    assert cursor.executed == ['call demo()']
    assert get_result_calls == [1, 2]


def test_run_skips_trailing_empty_result_set_from_nextset(monkeypatch) -> None:
    cursor = FakeQueryCursor(nextset_steps=[(True, 0, None)])
    get_result_calls: list[int] = []

    def fake_execute(_cur: FakeQueryCursor, _sql: str) -> list[SQLResult]:
        raise sql_execute.CommandNotFound('not a special command')

    def fake_get_result(_self: SQLExecute, _cursor: FakeQueryCursor) -> SQLResult:
        get_result_calls.append(1)
        return SQLResult(status='result 1')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(sql_execute.io_commands, 'split_queries', lambda statement: iter([statement]))
    monkeypatch.setattr(SQLExecute, 'get_result', fake_get_result)

    executor = make_executor_for_run_tests(FakeQueryConnection([cursor]))

    results = list(executor.run('call demo()'))

    assert [result.status for result in results] == ['result 1']
    assert cursor.executed == ['call demo()']
    assert get_result_calls == [1]


def test_get_result_returns_header_and_row_status_for_result_sets() -> None:
    cursor = FakeQueryCursor()
    cursor.rowcount = 2
    cursor.description = [('name',), ('age',)]
    cursor.warning_count = 0

    executor = make_executor_for_run_tests()

    result = executor.get_result(cursor)

    assert result.preamble is None
    assert result.header == ['name', 'age']
    assert result.rows is cursor
    assert result.postamble is None
    assert result.status_plain == '2 rows in set'


def test_get_result_returns_query_ok_status_when_no_result_set() -> None:
    cursor = FakeQueryCursor()
    cursor.rowcount = 1
    cursor.description = None
    cursor.warning_count = 0

    executor = make_executor_for_run_tests()

    result = executor.get_result(cursor)

    assert result.header is None
    assert result.rows is cursor
    assert result.status_plain == 'Query OK, 1 row affected'


def test_get_result_appends_warning_count_to_status() -> None:
    cursor = FakeQueryCursor()
    cursor.rowcount = 3
    cursor.description = [('name',)]
    cursor.warning_count = 2

    executor = make_executor_for_run_tests()

    result = executor.get_result(cursor)

    assert result.header == ['name']
    assert result.rows is cursor
    assert result.status_plain == '3 rows in set, 2 warnings'


@pytest.mark.parametrize('count', [0, 1, 3])
@pytest.mark.parametrize('cursor_class', [pymysql.cursors.SSCursor, BackgroundSSCursor])
def test_streaming_row_count_is_finalized_after_consumption(count: int, cursor_class: type[pymysql.cursors.SSCursor]) -> None:
    rows = [(index,) for index in range(count)]
    cursor = make_streaming_cursor(rows, cursor_class=cursor_class)
    result = make_executor_for_run_tests().get_result(cursor)
    assert result.status_plain is None
    assert cursor.rownumber == 0

    assert list(result.rows) == rows
    result.finalize_status()

    assert result.status_plain == f'{count} row{"" if count == 1 else "s"} in set'


@pytest.mark.parametrize('warnings', [1, 2])
def test_streaming_status_uses_final_warning_count(warnings: int) -> None:
    cursor = make_streaming_cursor([(1,)], warning_count=warnings)
    result = make_executor_for_run_tests().get_result(cursor)
    assert cursor.warning_count == 0
    list(result.rows)
    result.finalize_status()
    assert result.status == FormattedText([
        ('', '1 row in set'),
        ('', ', '),
        ('class:output.status.warning-count', f'{warnings} warning{"" if warnings == 1 else "s"}'),
    ])


def test_streaming_statement_without_result_set_retains_affected_row_count() -> None:
    cursor = make_streaming_cursor([])
    cursor.description = None
    cursor.rowcount = 2
    result = make_executor_for_run_tests().get_result(cursor)
    assert result.status_plain == 'Query OK, 2 rows affected'


def test_tables_executes_show_tables_query_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('users',), ('orders',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.tables())

    assert result == [('users',), ('orders',)]
    assert cursor.executed == [(SQLExecute.tables_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_tables_returns_empty_generator_when_no_tables_exist(monkeypatch) -> None:
    cursor = FakeMetadataCursor([])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.tables())

    assert result == []
    assert cursor.executed == [(SQLExecute.tables_query, None)]


def test_table_columns_executes_query_with_dbname_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('users', 'id'), ('users', 'email'), ('orders', 'id')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.table_columns())

    assert result == [('users', 'id'), ('users', 'email'), ('orders', 'id')]
    assert cursor.executed == [(SQLExecute.table_columns_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True


def test_table_columns_returns_empty_generator_when_schema_has_no_tables(monkeypatch) -> None:
    cursor = FakeMetadataCursor([])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'empty_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.table_columns())

    assert result == []
    assert cursor.executed == [(SQLExecute.table_columns_query, ('empty_db',))]


@pytest.mark.parametrize(
    ('schema', 'expected_schema'),
    [
        (None, 'app_db'),
        ('analytics', 'analytics'),
    ],
)
def test_indexed_columns_executes_query_and_yields_rows(monkeypatch, schema, expected_schema) -> None:
    cursor = FakeMetadataCursor([('users', 'id'), ('orders', 'customer_id')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.indexed_columns(schema=schema))

    assert result == [('users', 'id'), ('orders', 'customer_id')]
    assert cursor.executed == [(SQLExecute.indexed_columns_query, (expected_schema,))]
    assert cursor.entered is True
    assert cursor.exited is True
    assert 'SEQ_IN_INDEX = 1' in SQLExecute.indexed_columns_query
    assert 'COLUMN_NAME IS NOT NULL' in SQLExecute.indexed_columns_query


def test_indexed_columns_returns_empty_generator_and_logs_execute_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=RuntimeError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.indexed_columns())

    assert result == []
    assert cursor.executed == [(SQLExecute.indexed_columns_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No indexed-column metadata due to RuntimeError('boom')" in caplog.text


def test_enum_values_executes_query_and_skips_non_enum_columns(monkeypatch) -> None:
    cursor = FakeMetadataCursor([
        ('orders', 'status', "enum('new','paid')"),
        ('orders', 'notes', 'varchar(255)'),
    ])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.enum_values())

    assert result == [('orders', 'status', ['new', 'paid'])]
    assert cursor.executed == [(SQLExecute.enum_values_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True


def test_enum_values_returns_empty_generator_when_no_enum_values_are_found(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('orders', 'notes', 'varchar(255)')])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'empty_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.enum_values())

    assert result == []
    assert cursor.executed == [(SQLExecute.enum_values_query, ('empty_db',))]


def test_foreign_keys_executes_query_with_dbname_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([
        ('orders', 'customer_id', 'customers', 'id'),
        ('order_items', 'order_id', 'orders', 'id'),
    ])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.foreign_keys())

    assert result == [
        ('orders', 'customer_id', 'customers', 'id'),
        ('order_items', 'order_id', 'orders', 'id'),
    ]
    assert cursor.executed == [(SQLExecute.foreign_keys_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True


def test_foreign_keys_returns_empty_generator_and_logs_execute_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=RuntimeError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.foreign_keys())

    assert result == []
    assert cursor.executed == [(SQLExecute.foreign_keys_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No foreign key completions due to RuntimeError('boom')" in caplog.text


def test_databases_executes_show_databases_and_flattens_names(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('mysql',), ('information_schema',), ('app_db',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = executor.databases()

    assert result == ['mysql', 'information_schema', 'app_db']
    assert cursor.executed == [(SQLExecute.databases_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_databases_returns_empty_list_when_no_databases_are_found(monkeypatch) -> None:
    cursor = FakeMetadataCursor([])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = executor.databases()

    assert result == []
    assert cursor.executed == [(SQLExecute.databases_query, None)]


def test_functions_executes_query_with_dbname_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('calculate_total',), ('format_order',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.functions())

    assert result == [('calculate_total',), ('format_order',)]
    assert cursor.executed == [(SQLExecute.functions_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True


def test_functions_returns_empty_generator_when_schema_has_no_functions(monkeypatch) -> None:
    cursor = FakeMetadataCursor([])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'empty_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.functions())

    assert result == []
    assert cursor.executed == [(SQLExecute.functions_query, ('empty_db',))]


def test_procedures_executes_query_with_dbname_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('refresh_orders',), ('archive_orders',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.procedures())

    assert result == [('refresh_orders',), ('archive_orders',)]
    assert cursor.executed == [(SQLExecute.procedures_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True


def test_procedures_yields_empty_tuple_and_logs_database_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=pymysql.DatabaseError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    executor.dbname = 'app_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.procedures())

    assert result == [()]
    assert cursor.executed == [(SQLExecute.procedures_query, ('app_db',))]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No procedure completions due to DatabaseError('boom')" in caplog.text


def test_character_sets_executes_query_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('utf8mb4',), ('latin1',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.character_sets())

    assert result == [('utf8mb4',), ('latin1',)]
    assert cursor.executed == [(SQLExecute.character_sets_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_character_sets_yields_empty_tuple_and_logs_database_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=pymysql.DatabaseError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.character_sets())

    assert result == [()]
    assert cursor.executed == [(SQLExecute.character_sets_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No character_set completions due to DatabaseError('boom')" in caplog.text


def test_collations_executes_query_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('utf8mb4_general_ci',), ('latin1_swedish_ci',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.collations())

    assert result == [('utf8mb4_general_ci',), ('latin1_swedish_ci',)]
    assert cursor.executed == [(SQLExecute.collations_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_collations_yields_empty_tuple_and_logs_database_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=pymysql.DatabaseError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.collations())

    assert result == [()]
    assert cursor.executed == [(SQLExecute.collations_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No collations completions due to DatabaseError('boom')" in caplog.text


def test_show_candidates_executes_query_and_strips_show_prefix(monkeypatch) -> None:
    cursor = FakeMetadataCursor([('SHOW DATABASES',), ('SHOW FULL TABLES',)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.show_candidates())

    assert result == [('DATABASES',), ('FULL TABLES',)]
    assert cursor.executed == [(SQLExecute.show_candidates_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_show_candidates_yields_empty_tuple_and_logs_database_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=pymysql.DatabaseError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.show_candidates())

    assert result == [()]
    assert cursor.executed == [(SQLExecute.show_candidates_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No show completions due to DatabaseError('boom')" in caplog.text


def test_users_executes_query_and_yields_rows(monkeypatch) -> None:
    cursor = FakeMetadataCursor([("'alice'@'localhost'",), ("'bob'@'%'",)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = list(executor.users())

    assert result == [("'alice'@'localhost'",), ("'bob'@'%'",)]
    assert cursor.executed == [(SQLExecute.users_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_users_yields_empty_tuple_and_logs_database_errors(monkeypatch, caplog) -> None:
    cursor = FakeMetadataCursor([], execute_error=pymysql.DatabaseError('boom'))
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = list(executor.users())

    assert result == [()]
    assert cursor.executed == [(SQLExecute.users_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True
    assert "No user completions due to DatabaseError('boom')" in caplog.text


def test_now_returns_database_timestamp_from_first_row(monkeypatch) -> None:
    timestamp = sql_execute.datetime.datetime(2024, 1, 2, 3, 4, 5)
    cursor = FakeMetadataCursor([(timestamp,)])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))
    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)

    result = executor.now()

    assert result == timestamp
    assert cursor.executed == [(SQLExecute.now_query, None)]
    assert cursor.entered is True
    assert cursor.exited is True


def test_now_falls_back_to_local_datetime_when_query_returns_no_rows(monkeypatch) -> None:
    fallback = sql_execute.datetime.datetime(2024, 6, 7, 8, 9, 10)
    cursor = FakeMetadataCursor([])
    executor = make_executor_for_run_tests(FakeMetadataConnection(cursor))

    class FakeDateTime:
        @classmethod
        def now(cls) -> sql_execute.datetime.datetime:
            return fallback

    monkeypatch.setattr(sql_execute, 'Connection', FakeMetadataConnection)
    monkeypatch.setattr(sql_execute.datetime, 'datetime', FakeDateTime)

    result = executor.now()

    assert result == fallback
    assert cursor.executed == [(SQLExecute.now_query, None)]


def test_get_connection_id_returns_cached_value_without_reset(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    executor.connection_id = 123

    def fail_reset_connection_id(self) -> None:
        raise AssertionError('reset_connection_id() should not be called')

    monkeypatch.setattr(SQLExecute, 'reset_connection_id', fail_reset_connection_id)

    assert executor.get_connection_id() == 123


def test_get_connection_id_resets_when_connection_id_is_missing(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    executor.connection_id = None
    reset_calls: list[bool] = []

    def fake_reset_connection_id(self) -> None:
        reset_calls.append(True)
        self.connection_id = 456

    monkeypatch.setattr(SQLExecute, 'reset_connection_id', fake_reset_connection_id)

    assert executor.get_connection_id() == 456
    assert reset_calls == [True]


def test_reset_connection_id_sets_connection_id_from_query_result(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    executor.connection_id = None
    run_calls: list[str] = []

    def fake_run(sql: str):
        run_calls.append(sql)
        return [SimpleNamespace(rows=FakeConnectionIdCursor((789,)))]

    monkeypatch.setattr(sql_execute, 'Cursor', FakeConnectionIdCursor)
    monkeypatch.setattr(executor, 'run', fake_run)

    executor.reset_connection_id()

    assert executor.connection_id == 789
    assert run_calls == ['select connection_id()']


def test_reset_connection_id_sets_minus_one_when_query_returns_no_row(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    executor.connection_id = None

    monkeypatch.setattr(sql_execute, 'Cursor', FakeConnectionIdCursor)
    monkeypatch.setattr(
        executor,
        'run',
        lambda _sql: [SimpleNamespace(rows=FakeConnectionIdCursor(None))],
    )

    executor.reset_connection_id()

    assert executor.connection_id == -1


def test_reset_connection_id_leaves_connection_id_unset_when_query_returns_no_results(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    executor.connection_id = None

    monkeypatch.setattr(executor, 'run', lambda _sql: iter(()))

    executor.reset_connection_id()

    assert executor.connection_id is None


def test_reset_connection_id_sets_minus_one_and_logs_errors_for_invalid_results(monkeypatch, caplog) -> None:
    executor = make_executor_for_run_tests()
    executor.connection_id = None

    monkeypatch.setattr(sql_execute, 'Cursor', FakeConnectionIdCursor)
    monkeypatch.setattr(executor, 'run', lambda _sql: [SimpleNamespace(rows=object())])

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        executor.reset_connection_id()

    assert executor.connection_id == -1
    assert 'Failed to get connection id:' in caplog.text


def test_change_db_selects_database_and_updates_dbname(monkeypatch) -> None:
    conn = FakeSelectableConnection()
    executor = make_executor_for_run_tests(conn)
    executor.dbname = 'old_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeSelectableConnection)

    executor.change_db('new_db')

    assert conn.selected_databases == ['new_db']
    assert executor.dbname == 'new_db'


def test_change_db_runs_selection_through_background_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = FakeSelectableConnection()
    executor = make_executor_for_run_tests(conn)
    executor.dbname = 'old_db'
    monkeypatch.setattr(sql_execute, 'Connection', FakeSelectableConnection)

    def call(operation: Callable[[], None]) -> None:
        assert conn.selected_databases == []
        assert executor.dbname == 'old_db'
        operation()
        assert executor.dbname == 'old_db'

    executor.background_runner = Mock(call=Mock(side_effect=call))

    executor.change_db('new_db')

    executor.background_runner.call.assert_called_once()
    assert conn.selected_databases == ['new_db']
    assert executor.dbname == 'new_db'


@pytest.mark.parametrize('background', [False, True])
def test_change_db_preserves_database_on_selection_error(background: bool) -> None:
    conn = Mock(spec=sql_execute.Connection)
    error = pymysql.err.OperationalError(1049, 'Unknown database')
    conn.select_db.side_effect = error
    executor = make_executor_for_run_tests(conn)
    executor.dbname = 'old_db'

    def call(operation: Callable[[], None]) -> None:
        operation()

    executor.background_runner = Mock(call=Mock(side_effect=call)) if background else None

    with pytest.raises(pymysql.err.OperationalError) as exc_info:
        executor.change_db('missing_db')

    assert exc_info.value is error
    conn.select_db.assert_called_once_with('missing_db')
    assert executor.dbname == 'old_db'


def test_create_ssl_ctx_without_ca_disables_hostname_check_and_verification(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    ctx = FakeSSLContext()
    create_default_context_calls: list[tuple[str | None, str | None]] = []

    def fake_create_default_context(cafile: str | None = None, capath: str | None = None) -> FakeSSLContext:
        create_default_context_calls.append((cafile, capath))
        return ctx

    monkeypatch.setattr(sql_execute.ssllib, 'create_default_context', fake_create_default_context)

    result = executor._create_ssl_ctx({})

    assert result is ctx
    assert create_default_context_calls == [(None, None)]
    assert ctx.check_hostname is False
    assert ctx.verify_mode == sql_execute.ssllib.CERT_NONE
    assert ctx.minimum_version == sql_execute.ssllib.TLSVersion.TLSv1_2
    assert ctx.maximum_version is None
    assert ctx.loaded_cert_chain is None
    assert ctx.cipher_string is None


def test_create_ssl_ctx_without_ca_verifies_with_system_cas_when_requested(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = make_executor_for_run_tests()
    load_default_certs = Mock()
    monkeypatch.setattr(sql_execute.ssllib.SSLContext, 'load_default_certs', load_default_certs)

    ctx = executor._create_ssl_ctx({'mode': 'on', 'check_hostname': True})

    load_default_certs.assert_called_once()
    assert ctx.check_hostname is True
    assert ctx.verify_mode == sql_execute.ssllib.CERT_REQUIRED


@pytest.mark.parametrize('ssl', [{'mode': 'on'}, {'mode': 'auto', 'check_hostname': False}])
def test_create_ssl_ctx_without_ca_does_not_verify_unless_requested(ssl: dict[str, Any]) -> None:
    ctx = make_executor_for_run_tests()._create_ssl_ctx(ssl)

    assert ctx.check_hostname is False
    assert ctx.verify_mode == sql_execute.ssllib.CERT_NONE


def test_create_ssl_ctx_applies_cert_cipher_and_tls_version(monkeypatch) -> None:
    executor = make_executor_for_run_tests()
    ctx = FakeSSLContext()
    create_default_context_calls: list[tuple[str | None, str | None]] = []

    def fake_create_default_context(cafile: str | None = None, capath: str | None = None) -> FakeSSLContext:
        create_default_context_calls.append((cafile, capath))
        return ctx

    monkeypatch.setattr(
        sql_execute.ssllib,
        'create_default_context',
        fake_create_default_context,
    )

    result = executor._create_ssl_ctx({
        'ca': '/tmp/ca.pem',
        'check_hostname': False,
        'cert': '/tmp/client-cert.pem',
        'key': '/tmp/client-key.pem',
        'cipher': 'ECDHE-RSA-AES256-GCM-SHA384',
        'tls_version': 'TLSv1.3',
    })

    assert result is ctx
    assert create_default_context_calls == [('/tmp/ca.pem', None)]
    assert ctx.check_hostname is False
    assert ctx.verify_mode == sql_execute.ssllib.CERT_REQUIRED
    assert ctx.loaded_cert_chain == ('/tmp/client-cert.pem', '/tmp/client-key.pem')
    assert ctx.cipher_string == 'ECDHE-RSA-AES256-GCM-SHA384'
    assert ctx.minimum_version == sql_execute.ssllib.TLSVersion.TLSv1_3
    assert ctx.maximum_version == sql_execute.ssllib.TLSVersion.TLSv1_3


@pytest.mark.parametrize(
    ('tls_version', 'expected_version'),
    (
        ('TLSv1', sql_execute.ssllib.TLSVersion.TLSv1),
        ('TLSv1.1', sql_execute.ssllib.TLSVersion.TLSv1_1),
        ('TLSv1.2', sql_execute.ssllib.TLSVersion.TLSv1_2),
    ),
)
def test_create_ssl_ctx_supports_legacy_tls_version_overrides(monkeypatch, tls_version: str, expected_version) -> None:
    executor = make_executor_for_run_tests()
    ctx = FakeSSLContext()

    monkeypatch.setattr(sql_execute.ssllib, 'create_default_context', lambda **_kwargs: ctx)

    result = executor._create_ssl_ctx({'tls_version': tls_version})

    assert result is ctx
    assert ctx.minimum_version == expected_version
    assert ctx.maximum_version == expected_version


def test_create_ssl_ctx_logs_invalid_tls_version_and_keeps_default_minimum(monkeypatch, caplog) -> None:
    executor = make_executor_for_run_tests()
    ctx = FakeSSLContext()

    monkeypatch.setattr(sql_execute.ssllib, 'create_default_context', lambda **_kwargs: ctx)

    with caplog.at_level('ERROR', logger='mycli.packages.execution.sql_execute'):
        result = executor._create_ssl_ctx({'tls_version': 'SSLv3'})

    assert result is ctx
    assert ctx.minimum_version == sql_execute.ssllib.TLSVersion.TLSv1_2
    assert ctx.maximum_version is None
    assert 'Invalid tls version: SSLv3' in caplog.text


def test_close_calls_connection_close_when_present() -> None:
    conn = DummyConnection(server_version='8.0.0')
    executor = make_executor_for_run_tests(conn)

    executor.close()

    assert conn.close_calls == 1


def test_close_swallows_pymysql_errors() -> None:
    conn = DummyConnection(server_version='8.0.0', close_error=pymysql.err.Error())
    executor = make_executor_for_run_tests(conn)

    executor.close()

    assert conn.close_calls == 1


def test_close_does_nothing_when_connection_is_none() -> None:
    executor = make_executor_for_run_tests()

    executor.close()


def test_run_records_the_statement_of_each_result(monkeypatch) -> None:
    def fake_execute(_cur: FakeQueryCursor, _sql: str) -> list[SQLResult]:
        raise sql_execute.CommandNotFound('not a special command')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(sql_execute.io_commands, 'set_forced_horizontal_output', lambda value: None)
    monkeypatch.setattr(SQLExecute, 'get_result', lambda _self, _cursor: SQLResult())

    executor = make_executor_for_run_tests(FakeQueryConnection([FakeQueryCursor(), FakeQueryCursor()]))

    assert [result.query for result in executor.run('select 1; select 2\\g')] == ['select 1', 'select 2']


def test_run_records_the_command_of_a_special_command_result(monkeypatch) -> None:
    def fake_execute(_cur: FakeQueryCursor, sql: str) -> list[SQLResult]:
        if sql == '\\dt':
            return [SQLResult(header=['Tables_in_db'])]
        raise sql_execute.CommandNotFound('not a special command')

    monkeypatch.setattr(sql_execute, 'Connection', FakeQueryConnection)
    monkeypatch.setattr(sql_execute, 'execute', fake_execute)
    monkeypatch.setattr(sql_execute.io_commands, 'set_forced_horizontal_output', lambda value: None)
    monkeypatch.setattr(SQLExecute, 'get_result', lambda _self, _cursor: SQLResult())

    executor = make_executor_for_run_tests(FakeQueryConnection([FakeQueryCursor(), FakeQueryCursor()]))

    assert [result.query for result in executor.run('select * from a; \\dt')] == ['select * from a', '\\dt']
