# type: ignore

import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from mycli.packages.completion import completion_refresher


@pytest.fixture
def refresher():
    return completion_refresher.CompletionRefresher()


class FakeThread:
    def __init__(self, target, args, name) -> None:
        self.target = target
        self.args = args
        self.name = name
        self.daemon = False
        self.started = False
        self.alive = False

    def start(self) -> None:
        self.started = True
        self.alive = True

    def run_target(self) -> None:
        try:
            self.target(*self.args)
        finally:
            self.alive = False

    def is_alive(self) -> bool:
        return self.alive


def make_sql_execute() -> SimpleNamespace:
    return SimpleNamespace(
        dbname='db',
        user='user',
        password='pw',
        host='host',
        port=3306,
        socket='/tmp/mysql.sock',
        character_set='utf8mb4',
        local_infile=False,
        ssl={'ca': 'ca.pem'},
        init_command='SET NAMES utf8mb4',
    )


def test_ctor(refresher) -> None:
    assert len(refresher.refreshers) > 0
    assert list(refresher.refreshers.keys()) == [
        "databases",
        "schemata",
        "tables",
        "indexed_columns",
        "foreign_keys",
        "enum_values",
        "users",
        "functions",
        "procedures",
        'character_sets',
        'collations',
        "special_commands",
        "show_commands",
        "keywords",
    ]


def test_refresh_called_once(refresher):
    """

    :param refresher:
    :return:
    """
    callbacks = Mock()
    sql_execute = Mock()

    with patch.object(refresher, "_bg_refresh") as bg_refresh:
        actual = refresher.refresh(sql_execute, callbacks)
        time.sleep(1)  # Wait for the thread to work.
        assert actual[0].preamble is None
        assert actual[0].header is None
        assert actual[0].rows is None
        assert actual[0].status == "Auto-completion refresh started in the background."
        bg_refresh.assert_called_with(sql_execute, callbacks, {})


def test_refresh_called_twice(refresher):
    """If refresh is called a second time, it should be restarted.

    :param refresher:
    :return:

    """
    callbacks = Mock()

    sql_execute = Mock()

    def dummy_bg_refresh(*args):
        time.sleep(3)  # seconds

    refresher._bg_refresh = dummy_bg_refresh

    actual1 = refresher.refresh(sql_execute, callbacks)
    time.sleep(1)  # Wait for the thread to work.
    assert actual1[0].preamble is None
    assert actual1[0].header is None
    assert actual1[0].rows is None
    assert actual1[0].status == "Auto-completion refresh started in the background."

    actual2 = refresher.refresh(sql_execute, callbacks)
    time.sleep(1)  # Wait for the thread to work.
    assert actual2[0].preamble is None
    assert actual2[0].header is None
    assert actual2[0].rows is None
    assert actual2[0].status == "Auto-completion refresh restarted."
    assert refresher._completer_thread is not None
    refresher._completer_thread.join()


def test_refresh_with_callbacks(refresher):
    """Callbacks must be called.

    :param refresher:

    """
    callbacks = [Mock()]
    sql_execute_class = Mock()
    sql_execute = Mock()

    with patch("mycli.packages.completion.completion_refresher.SQLExecute", sql_execute_class):
        # Set refreshers to 0: we're not testing refresh logic here
        refresher.refreshers = {}
        refresher.refresh(sql_execute, callbacks)
        time.sleep(1)  # Wait for the thread to work.
        assert callbacks[0].call_count == 1


def test_refresh_starts_background_thread(monkeypatch, refresher) -> None:
    calls: list[tuple[object, object, dict]] = []

    def fake_bg_refresh(executor, callbacks, options) -> None:
        calls.append((executor, callbacks, options))

    monkeypatch.setattr(completion_refresher.threading, 'Thread', FakeThread)
    monkeypatch.setattr(refresher, '_bg_refresh', fake_bg_refresh)

    sql_execute = Mock()
    callbacks = Mock()

    actual = refresher.refresh(sql_execute, callbacks)

    assert actual[0].status == "Auto-completion refresh started in the background."
    assert refresher._completer_thread is not None
    assert refresher._completer_thread.name == "completion_refresh"
    assert refresher._completer_thread.daemon is True
    assert refresher._completer_thread.started is True
    assert refresher.is_refreshing() is True
    assert calls == []

    refresher._completer_thread.run_target()
    assert calls == [(sql_execute, callbacks, {})]
    assert refresher._thread_is_alive() is False
    assert refresher.is_refreshing() is True


def test_refresh_passes_explicit_completer_options(monkeypatch, refresher) -> None:
    calls: list[tuple[object, object, dict]] = []

    def fake_bg_refresh(executor, callbacks, options) -> None:
        calls.append((executor, callbacks, options))

    monkeypatch.setattr(completion_refresher.threading, 'Thread', FakeThread)
    monkeypatch.setattr(refresher, '_bg_refresh', fake_bg_refresh)

    sql_execute = Mock()
    callbacks = Mock()
    options = {'smart_completion': True}

    refresher.refresh(sql_execute, callbacks, options)
    refresher._completer_thread.run_target()

    assert calls == [(sql_execute, callbacks, options)]


def test_refresh_while_refreshing_restarts(monkeypatch, refresher) -> None:
    thread_calls: list[tuple[object, object, str]] = []

    def fail_thread(*, target, args, name):
        thread_calls.append((target, args, name))
        return FakeThread(target, args, name)

    monkeypatch.setattr(completion_refresher.threading, 'Thread', fail_thread)
    existing_thread = SimpleNamespace(is_alive=lambda: True)
    refresher._completer_thread = existing_thread

    actual = refresher.refresh(Mock(), Mock())

    assert actual[0].status == "Auto-completion refresh restarted."
    assert refresher._restart_refresh.is_set() is True
    assert refresher._completer_thread is existing_thread
    assert thread_calls == []


def test_refresh_starts_new_thread_during_visibility_window(monkeypatch, refresher) -> None:
    thread_calls: list[tuple[object, object, str]] = []
    monkeypatch.setattr(completion_refresher, 'monotonic', lambda: 10.5)

    def make_thread(*, target, args, name):
        thread_calls.append((target, args, name))
        return FakeThread(target, args, name)

    monkeypatch.setattr(completion_refresher.threading, 'Thread', make_thread)
    refresher._refresh_visible_until = 11.0

    actual = refresher.refresh(Mock(), Mock())

    assert actual[0].status == "Auto-completion refresh started in the background."
    assert len(thread_calls) == 1


def test_refresh_sets_one_second_visibility_deadline(monkeypatch, refresher) -> None:
    monkeypatch.setattr(completion_refresher, 'monotonic', lambda: 10.0)
    monkeypatch.setattr(completion_refresher.threading, 'Thread', FakeThread)

    refresher.refresh(Mock(), Mock())

    assert refresher._refresh_visible_until == 11.0


def test_is_refreshing_remains_true_until_visibility_deadline(monkeypatch, refresher) -> None:
    now = 10.0
    monkeypatch.setattr(completion_refresher, 'monotonic', lambda: now)
    refresher._refresh_visible_until = 11.0

    assert refresher.is_refreshing() is True

    now = 11.0

    assert refresher.is_refreshing() is False


def test_refresh_cancels_pending_visibility_timer(monkeypatch, refresher) -> None:
    timer = Mock()
    refresher._visibility_timer = timer
    monkeypatch.setattr(completion_refresher.threading, 'Thread', FakeThread)

    refresher.refresh(Mock(), Mock())

    timer.cancel.assert_called_once_with()
    assert refresher._visibility_timer is None


def test_stop_interrupts_and_joins_active_refresh(monkeypatch, refresher) -> None:
    refresh_started = completion_refresher.threading.Event()
    executor_closed = completion_refresher.threading.Event()
    callback = Mock()
    timer = Mock()

    class FakeCompleter:
        def __init__(self, **options) -> None:
            pass

    class FakeExecutor:
        def __init__(self, *args) -> None:
            pass

        def close(self) -> None:
            executor_closed.set()

    def blocking_refresh(completer, executor) -> None:
        refresh_started.set()
        assert executor_closed.wait(timeout=1)
        raise completion_refresher.pymysql.err.OperationalError(2013, 'connection closed')

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', FakeCompleter)
    monkeypatch.setattr(completion_refresher, 'SQLExecute', FakeExecutor)
    refresher.refreshers = {'blocking': blocking_refresh}

    refresher.refresh(make_sql_execute(), callback)
    assert refresh_started.wait(timeout=1)
    refresher._visibility_timer = timer

    refresher.stop()

    assert executor_closed.is_set()
    assert refresher._completer_thread is None
    assert refresher._active_executor is None
    assert refresher._restart_refresh.is_set() is False
    assert refresher.is_refreshing() is False
    timer.cancel.assert_called_once_with()
    callback.assert_not_called()


def test_stop_before_executor_is_ready_prevents_refresh_and_callback(monkeypatch, refresher) -> None:
    constructor_started = completion_refresher.threading.Event()
    release_constructor = completion_refresher.threading.Event()
    stop_finished = completion_refresher.threading.Event()
    refresh = Mock()
    callback = Mock()

    class FakeCompleter:
        def __init__(self, **options) -> None:
            pass

    class FakeExecutor:
        def __init__(self, *args) -> None:
            constructor_started.set()
            assert release_constructor.wait(timeout=1)

        def close(self) -> None:
            pass

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', FakeCompleter)
    monkeypatch.setattr(completion_refresher, 'SQLExecute', FakeExecutor)
    refresher.refreshers = {'refresh': refresh}

    refresher.refresh(make_sql_execute(), callback)
    assert constructor_started.wait(timeout=1)
    stop_thread = completion_refresher.threading.Thread(target=lambda: (refresher.stop(), stop_finished.set()))
    stop_thread.start()
    assert refresher._stop_refresh.wait(timeout=1)
    assert stop_finished.is_set() is False
    release_constructor.set()
    stop_thread.join(timeout=1)

    assert stop_finished.is_set()
    refresh.assert_not_called()
    callback.assert_not_called()
    assert refresher._completer_thread is None


def test_stop_tolerates_executor_close_error_without_worker(refresher) -> None:
    executor = Mock()
    executor.close.side_effect = RuntimeError('close failed')
    refresher._active_executor = executor

    refresher.stop()

    executor.close.assert_called_once_with()
    assert refresher._completer_thread is None


def test_stop_does_not_join_current_worker(monkeypatch, refresher) -> None:
    thread = Mock()
    thread.is_alive.return_value = True
    refresher._completer_thread = thread
    monkeypatch.setattr(completion_refresher.threading, 'current_thread', lambda: thread)

    refresher.stop()

    thread.join.assert_not_called()
    assert refresher._completer_thread is thread


def test_finish_refreshing_schedules_delayed_invalidation_before_deadline(monkeypatch, refresher) -> None:
    now = 10.0
    monkeypatch.setattr(completion_refresher, 'monotonic', lambda: now)
    invalidate = Mock()
    refresher._invalidate_app = invalidate
    refresher._refresh_visible_until = 11.0
    timers: list = []

    class FakeTimer:
        def __init__(self, delay: float, callback) -> None:
            self.delay = delay
            self.callback = callback
            self.daemon = False
            self.started = False
            timers.append(self)

        def start(self) -> None:
            self.started = True

        def cancel(self) -> None:
            pass

    monkeypatch.setattr(completion_refresher.threading, 'Timer', FakeTimer)

    refresher._finish_refreshing()

    invalidate.assert_called_once_with()
    assert len(timers) == 1
    assert timers[0].delay == 1.0
    assert timers[0].daemon is True
    assert timers[0].started is True

    timers[0].callback()

    assert refresher._visibility_timer is None
    assert invalidate.call_count == 2


def test_finish_refreshing_cancels_existing_visibility_timer(monkeypatch, refresher) -> None:
    monkeypatch.setattr(completion_refresher, 'monotonic', lambda: 10.0)
    old_timer = Mock()
    new_timers: list = []
    refresher._visibility_timer = old_timer
    refresher._refresh_visible_until = 11.0

    class FakeTimer:
        def __init__(self, delay: float, callback) -> None:
            self.delay = delay
            self.callback = callback
            self.daemon = False
            self.started = False
            new_timers.append(self)

        def start(self) -> None:
            self.started = True

        def cancel(self) -> None:
            pass

    monkeypatch.setattr(completion_refresher.threading, 'Timer', FakeTimer)

    refresher._finish_refreshing()

    old_timer.cancel.assert_called_once_with()
    assert len(new_timers) == 1
    assert refresher._visibility_timer is new_timers[0]


def test_finish_refreshing_does_not_schedule_after_deadline(monkeypatch, refresher) -> None:
    monkeypatch.setattr(completion_refresher, 'monotonic', lambda: 11.0)
    invalidate = Mock()
    make_timer = Mock()
    refresher._invalidate_app = invalidate
    refresher._refresh_visible_until = 10.0
    monkeypatch.setattr(completion_refresher.threading, 'Timer', make_timer)

    refresher._finish_refreshing()

    invalidate.assert_called_once_with()
    make_timer.assert_not_called()


def test_bg_refresh_restarts_wraps_callbacks_and_closes(monkeypatch, refresher) -> None:
    completers: list[SimpleNamespace] = []
    executor_inits: list[tuple[object, ...]] = []
    executors: list[object] = []
    refresher_calls: list[str] = []
    callback_calls: list[tuple[str, SimpleNamespace]] = []
    event_order: list[str] = []

    class FakeCompleter:
        tidb_functions = ['tidb-func']
        tidb_keywords = ['tidb-keyword']

        def __init__(self, **options) -> None:
            self.options = options
            completers.append(self)

    class FakeExecutor:
        def __init__(self, *args) -> None:
            executor_inits.append(args)
            self.closed = False
            executors.append(self)

        def close(self) -> None:
            self.closed = True
            event_order.append('close')

    def first_refresher(completer, executor) -> None:
        refresher_calls.append('first')
        event_order.append('refresher:first')
        if refresher_calls == ['first']:
            refresher._restart_refresh.set()

    def second_refresher(completer, executor) -> None:
        refresher_calls.append('second')
        event_order.append('refresher:second')

    def first_callback(completer) -> None:
        callback_calls.append(('first', completer))
        event_order.append('callback:first')

    def second_callback(completer) -> None:
        callback_calls.append(('second', completer))
        event_order.append('callback:second')

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', FakeCompleter)
    monkeypatch.setattr(completion_refresher, 'SQLExecute', FakeExecutor)
    refresher.refreshers = {
        'first': first_refresher,
        'second': second_refresher,
    }

    sql_execute = make_sql_execute()
    refresher._bg_refresh(sql_execute, [first_callback, second_callback], {'smart_completion': True})

    assert len(completers) == 1
    assert completers[0].options == {'smart_completion': True}
    assert executor_inits == [
        (
            'db',
            'user',
            'pw',
            'host',
            3306,
            '/tmp/mysql.sock',
            'utf8mb4',
            False,
            {'ca': 'ca.pem'},
            'SET NAMES utf8mb4',
        )
    ]
    assert len(executors) == 1
    assert executors[0].closed is True
    assert refresher_calls == ['first', 'first', 'second']
    assert refresher._restart_refresh.is_set() is False
    assert callback_calls == [('first', completers[0]), ('second', completers[0])]
    assert event_order == [
        'refresher:first',
        'refresher:first',
        'refresher:second',
        'callback:first',
        'callback:second',
        'close',
    ]


def test_bg_refresh_wraps_single_callback_callable(monkeypatch, refresher) -> None:
    completers: list[SimpleNamespace] = []

    class FakeCompleter:
        tidb_functions = []
        tidb_keywords = []

        def __init__(self, **options) -> None:
            completers.append(self)

    class FakeExecutor:
        def __init__(self, *args) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    callback = Mock()

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', FakeCompleter)
    monkeypatch.setattr(completion_refresher, 'SQLExecute', FakeExecutor)
    refresher.refreshers = {}

    refresher._bg_refresh(make_sql_execute(), callback, {})

    callback.assert_called_once_with(completers[0])


def test_bg_refresh_returns_when_executor_connection_fails(monkeypatch, refresher) -> None:
    completers: list[object] = []
    callback = Mock()
    refresh = Mock()

    class FakeCompleter:
        def __init__(self, **options) -> None:
            completers.append(self)

    class FailingExecutor:
        def __init__(self, *args) -> None:
            raise completion_refresher.pymysql.err.OperationalError(2003, 'cannot connect')

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', FakeCompleter)
    monkeypatch.setattr(completion_refresher, 'SQLExecute', FailingExecutor)
    refresher.refreshers = {'refresh': refresh}

    refresher._bg_refresh(make_sql_execute(), callback, {})

    assert len(completers) == 1
    refresh.assert_not_called()
    callback.assert_not_called()


def test_bg_refresh_stops_after_current_refresher(monkeypatch, refresher) -> None:
    callback = Mock()
    executor = Mock()

    def stop_refresh(completer, active_executor) -> None:
        refresher._stop_refresh.set()

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', Mock())
    monkeypatch.setattr(completion_refresher, 'SQLExecute', Mock(return_value=executor))
    refresher.refreshers = {'stop': stop_refresh}

    refresher._bg_refresh(make_sql_execute(), callback, {})

    callback.assert_not_called()
    executor.close.assert_called_once_with()


def test_bg_refresh_suppresses_non_operational_error_during_stop(monkeypatch, refresher) -> None:
    executor = Mock()

    def stop_with_error(completer, active_executor) -> None:
        refresher._stop_refresh.set()
        raise RuntimeError('cancelled refresh')

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', Mock())
    monkeypatch.setattr(completion_refresher, 'SQLExecute', Mock(return_value=executor))
    refresher.refreshers = {'stop': stop_with_error}

    refresher._bg_refresh(make_sql_execute(), Mock(), {})

    executor.close.assert_called_once_with()


def test_bg_refresh_skips_callbacks_when_stopped_after_refresh(monkeypatch, refresher) -> None:
    callback = Mock()
    executor = Mock()
    is_stopped = Mock(side_effect=[False, True])
    monkeypatch.setattr(refresher._stop_refresh, 'is_set', is_stopped)
    monkeypatch.setattr(completion_refresher, 'SQLCompleter', Mock())
    monkeypatch.setattr(completion_refresher, 'SQLExecute', Mock(return_value=executor))
    refresher.refreshers = {}

    refresher._bg_refresh(make_sql_execute(), callback, {})

    callback.assert_not_called()
    assert is_stopped.call_count == 2


def test_bg_refresh_propagates_unexpected_refresher_error(monkeypatch, refresher) -> None:
    executor = Mock()

    def fail_refresh(completer, active_executor) -> None:
        refresher._active_executor = None
        raise RuntimeError('refresh failed')

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', Mock())
    monkeypatch.setattr(completion_refresher, 'SQLExecute', Mock(return_value=executor))
    refresher.refreshers = {'fail': fail_refresh}

    with pytest.raises(RuntimeError, match='refresh failed'):
        refresher._bg_refresh(make_sql_execute(), Mock(), {})

    executor.close.assert_called_once_with()


@pytest.mark.parametrize('error_code', [completion_refresher.BAD_DB_ERROR, 2003])
def test_bg_refresh_only_suppresses_stale_database_error(monkeypatch, refresher, error_code) -> None:
    executor = Mock()
    callback = Mock()

    def fail_refresh(completer, active_executor) -> None:
        raise completion_refresher.pymysql.err.OperationalError(error_code, 'metadata failed')

    monkeypatch.setattr(completion_refresher, 'SQLCompleter', Mock())
    monkeypatch.setattr(completion_refresher, 'SQLExecute', Mock(return_value=executor))
    refresher.refreshers = {'fail': fail_refresh}

    if error_code == completion_refresher.BAD_DB_ERROR:
        refresher._bg_refresh(make_sql_execute(), callback, {})
    else:
        with pytest.raises(completion_refresher.pymysql.err.OperationalError, match='metadata failed'):
            refresher._bg_refresh(make_sql_execute(), callback, {})

    callback.assert_not_called()
    executor.close.assert_called_once_with()


@pytest.mark.parametrize('stopping', [False, True])
def test_bg_refresh_only_suppresses_executor_close_error_when_stopping(monkeypatch, refresher, stopping) -> None:
    executor = Mock()
    executor.close.side_effect = RuntimeError('close failed')
    monkeypatch.setattr(completion_refresher, 'SQLCompleter', Mock())
    monkeypatch.setattr(completion_refresher, 'SQLExecute', Mock(return_value=executor))
    refresher.refreshers = {}
    if stopping:
        refresher._stop_refresh.set()

    if stopping:
        refresher._bg_refresh(make_sql_execute(), Mock(), {})
    else:
        with pytest.raises(RuntimeError, match='close failed'):
            refresher._bg_refresh(make_sql_execute(), Mock(), {})


def test_refresher_decorator_registers_function() -> None:
    refreshers: dict[str, object] = {}

    @completion_refresher.refresher('demo', refreshers=refreshers)
    def demo(completer, executor) -> None:
        return None

    assert refreshers == {'demo': demo}


def test_refresh_helpers_delegate_to_completer_and_executor(monkeypatch) -> None:
    completer = Mock()
    executor = Mock()
    executor.dbname = 'current_db'
    executor.databases.return_value = ['db1', 'db2']
    executor.table_columns.return_value = iter([('tbl', 'col')])
    executor.indexed_columns.return_value = iter([('tbl', 'col')])
    executor.foreign_keys.return_value = iter([('tbl', 'col', 'other', 'id')])
    executor.enum_values.return_value = iter([('tbl', 'status', ['open'])])
    executor.users.return_value = iter([('app',)])
    executor.procedures.return_value = iter([('proc',)])
    executor.character_sets.return_value = iter([('utf8mb4',)])
    executor.collations.return_value = iter([('utf8mb4_unicode_ci',)])
    executor.show_candidates.return_value = iter([('FULL TABLES',)])

    commands = {
        '\\x': SimpleNamespace(description='Expanded output.', completion_snippet=None),
        'help': SimpleNamespace(description='Show help.', completion_snippet='Find help.'),
    }
    monkeypatch.setattr(completion_refresher, 'COMMANDS', commands)

    completion_refresher.refresh_databases(completer, executor)
    completion_refresher.refresh_schemata(completer, executor)
    completion_refresher.refresh_tables(completer, executor)
    completion_refresher.refresh_indexed_columns(completer, executor)
    completion_refresher.refresh_foreign_keys(completer, executor)
    completion_refresher.refresh_enum_values(completer, executor)
    completion_refresher.refresh_users(completer, executor)
    completion_refresher.refresh_procedures(completer, executor)
    completion_refresher.refresh_character_sets(completer, executor)
    completion_refresher.refresh_collations(completer, executor)
    completion_refresher.refresh_special(completer, executor)
    completion_refresher.refresh_show_commands(completer, executor)

    completer.extend_database_names.assert_called_once_with(['db1', 'db2'])
    completer.extend_schemata.assert_called_once_with('current_db')
    completer.set_dbname.assert_called_once_with('current_db')
    completer.extend_relations.assert_called_once_with([('tbl', 'col')], kind='tables')
    completer.extend_columns.assert_called_once_with([('tbl', 'col')], kind='tables')
    completer.extend_indexed_columns.assert_called_once_with(executor.indexed_columns.return_value)
    completer.extend_foreign_keys.assert_called_once_with(executor.foreign_keys.return_value)
    completer.extend_enum_values.assert_called_once_with(executor.enum_values.return_value)
    completer.extend_users.assert_called_once_with(executor.users.return_value)
    completer.extend_procedures.assert_called_once_with(executor.procedures.return_value)
    completer.extend_character_sets.assert_called_once_with(executor.character_sets.return_value)
    completer.extend_collations.assert_called_once_with(executor.collations.return_value)
    completer.extend_special_commands.assert_called_once_with({'\\x': 'Expanded output.', 'help': 'Find help.'})
    completer.extend_show_items.assert_called_once_with(executor.show_candidates.return_value)


def test_refresh_functions_extends_tidb_builtins_only_for_tidb() -> None:
    completer = Mock()
    completer.tidb_functions = ['tidb_func']

    executor = Mock()
    executor.functions.return_value = iter([('func',)])
    executor.server_info = SimpleNamespace(species=completion_refresher.ServerSpecies.TiDB)

    completion_refresher.refresh_functions(completer, executor)

    assert completer.extend_functions.call_args_list == [
        ((executor.functions.return_value,), {}),
        ((['tidb_func'],), {'builtin': True}),
    ]

    completer.reset_mock()
    executor.server_info = SimpleNamespace(species=completion_refresher.ServerSpecies.MySQL)

    completion_refresher.refresh_functions(completer, executor)

    assert completer.extend_functions.call_args_list == [
        ((executor.functions.return_value,), {}),
    ]

    completer.reset_mock()
    executor.server_info = None

    completion_refresher.refresh_functions(completer, executor)

    assert completer.extend_functions.call_args_list == [
        ((executor.functions.return_value,), {}),
    ]


def test_refresh_keywords_extends_tidb_keywords_only_for_tidb() -> None:
    completer = Mock()
    completer.tidb_keywords = ['FLASHBACK']

    executor = Mock()
    executor.server_info = SimpleNamespace(species=completion_refresher.ServerSpecies.TiDB)

    completion_refresher.refresh_keywords(completer, executor)

    completer.extend_keywords.assert_called_once_with(['FLASHBACK'], replace=True)

    completer.reset_mock()
    executor.server_info = SimpleNamespace(species=completion_refresher.ServerSpecies.MySQL)

    completion_refresher.refresh_keywords(completer, executor)

    completer.extend_keywords.assert_not_called()

    completer.reset_mock()
    executor.server_info = None

    completion_refresher.refresh_keywords(completer, executor)

    completer.extend_keywords.assert_not_called()
