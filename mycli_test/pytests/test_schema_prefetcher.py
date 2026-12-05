# type: ignore

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from mycli.packages.completion import schema_prefetcher as schema_prefetcher_module
from mycli.packages.completion.schema_prefetcher import SchemaPrefetcher, parse_prefetch_config
from mycli.packages.completion.sql_completer import SQLCompleter


def test_parse_prefetch_config_never() -> None:
    assert parse_prefetch_config('never', []) == []
    assert parse_prefetch_config('NEVER', ['ignored', 'values']) == []
    assert parse_prefetch_config('  never  ', []) == []


def test_parse_prefetch_config_always() -> None:
    assert parse_prefetch_config('always', []) is None
    assert parse_prefetch_config('ALWAYS', []) is None
    assert parse_prefetch_config('  always  ', ['ignored']) is None


def test_parse_prefetch_config_listed() -> None:
    assert parse_prefetch_config('listed', ['foo', 'bar', 'baz']) == ['foo', 'bar', 'baz']
    assert parse_prefetch_config('LISTED', ['solo']) == ['solo']
    assert parse_prefetch_config('listed', []) == []


def test_parse_prefetch_config_unknown_mode_falls_back_to_always() -> None:
    assert parse_prefetch_config('unknown', ['ignored']) is None


def make_mycli(
    prefetch_mode: str = 'listed',
    prefetch_list: list[str] | None = None,
    dbname: str = 'current',
    databases=None,
):
    if prefetch_list is None:
        prefetch_list = []
    if databases is None:
        databases = ['current', 'other1', 'other2']
    completer = SQLCompleter(smart_completion=True)
    completer.set_dbname(dbname)
    sql_execute = SimpleNamespace(
        dbname=dbname,
        user='u',
        password='p',
        host='h',
        port=3306,
        socket=None,
        character_set='utf8mb4',
        local_infile=False,
        ssl=None,
        init_command='SET NAMES utf8mb4',
        databases=MagicMock(return_value=list(databases)),
    )
    return SimpleNamespace(
        completer=completer,
        sql_execute=sql_execute,
        prefetch_schemas_mode=prefetch_mode,
        prefetch_schemas_list=prefetch_list,
        _completer_lock=threading.Lock(),
        prompt_session=None,
    )


def _fake_executor_factory(per_schema_tables, databases=None):
    """Build an executor stub whose schema-aware methods yield prebuilt rows."""

    def make(*_args, **_kwargs):
        executor = MagicMock()
        executor.databases.return_value = list(databases) if databases is not None else []
        executor.table_columns.side_effect = lambda schema=None: iter(per_schema_tables.get(schema, []))
        executor.indexed_columns.side_effect = lambda schema=None: iter([])
        executor.foreign_keys.side_effect = lambda schema=None: iter([])
        executor.enum_values.side_effect = lambda schema=None: iter([])
        executor.functions.side_effect = lambda schema=None: iter([])
        executor.procedures.side_effect = lambda schema=None: iter([])
        executor.close = MagicMock()
        return executor

    return make


def test_start_configured_skips_current_and_prefetches_others(monkeypatch):
    mycli = make_mycli(prefetch_mode='listed', prefetch_list=['other1', 'current', 'other2'])
    tables = {
        'other1': [('users', 'id'), ('users', 'email')],
        'other2': [('orders', 'id')],
    }
    monkeypatch.setattr(schema_prefetcher_module, 'SQLExecute', _fake_executor_factory(tables))

    prefetcher = SchemaPrefetcher(mycli)
    prefetcher.start_configured()
    assert prefetcher._thread is not None
    prefetcher._thread.join(timeout=5)

    tables_meta = mycli.completer.dbmetadata['tables']
    assert 'other1' in tables_meta
    assert 'other2' in tables_meta
    # Current schema must be untouched by the prefetcher.
    assert 'current' not in tables_meta
    assert set(tables_meta['other1'].keys()) == {'users'}
    # Column list starts with '*' marker and contains escaped column names.
    assert tables_meta['other1']['users'][0] == '*'
    assert 'id' in tables_meta['other1']['users']


def test_start_configured_all_resolves_from_databases(monkeypatch):
    mycli = make_mycli(prefetch_mode='always', databases=['current', 'alpha', 'beta'])
    tables = {
        'alpha': [('t_a', 'c')],
        'beta': [('t_b', 'c')],
    }
    monkeypatch.setattr(
        schema_prefetcher_module,
        'SQLExecute',
        _fake_executor_factory(tables, databases=['current', 'alpha', 'beta']),
    )

    prefetcher = SchemaPrefetcher(mycli)
    prefetcher.start_configured()
    assert prefetcher._thread is not None
    prefetcher._thread.join(timeout=5)

    tables_meta = mycli.completer.dbmetadata['tables']
    assert 'alpha' in tables_meta
    assert 'beta' in tables_meta
    assert 'current' not in tables_meta


def test_start_configured_noop_when_disabled(monkeypatch):
    mycli = make_mycli(prefetch_mode='never')
    make_executor = MagicMock()
    monkeypatch.setattr(schema_prefetcher_module, 'SQLExecute', make_executor)

    prefetcher = SchemaPrefetcher(mycli)
    prefetcher.start_configured()

    assert prefetcher._thread is None
    make_executor.assert_not_called()


def test_prefetch_schema_now_loads_single_schema(monkeypatch):
    mycli = make_mycli(prefetch_mode='never')
    tables = {'target': [('t1', 'c1')]}
    monkeypatch.setattr(schema_prefetcher_module, 'SQLExecute', _fake_executor_factory(tables))

    prefetcher = SchemaPrefetcher(mycli)
    prefetcher.prefetch_schema_now('target')
    assert prefetcher._thread is not None
    prefetcher._thread.join(timeout=5)

    assert 'target' in mycli.completer.dbmetadata['tables']


def test_stop_interrupts_running_prefetch(monkeypatch):
    mycli = make_mycli(prefetch_mode='listed', prefetch_list=['a', 'b'])
    monkeypatch.setattr(
        schema_prefetcher_module,
        'SQLExecute',
        _fake_executor_factory({'a': [], 'b': []}),
    )

    prefetcher = SchemaPrefetcher(mycli)
    # Immediately cancel before any work runs.
    prefetcher._cancel.set()
    prefetcher._start(['a', 'b'])
    if prefetcher._thread is not None:
        prefetcher._thread.join(timeout=5)
    # stop() must be idempotent and leave the prefetcher ready to run again.
    prefetcher.stop()
    assert prefetcher._thread is None


def test_start_skips_schemas_already_in_completer(monkeypatch):
    """Previously-loaded schemas must not be re-fetched on refresh."""
    mycli = make_mycli(prefetch_mode='listed', prefetch_list=['keep', 'fresh'])
    # Simulate a schema that was already loaded (e.g., preserved via
    # copy_other_schemas_from after a completion refresh).
    mycli.completer.dbmetadata['tables']['keep'] = {'cached_table': ['*', 'c1']}

    executor_calls: list[str] = []

    def make(*_args, **_kwargs):
        executor = MagicMock()

        def _track(schema=None):
            executor_calls.append(schema)
            return iter([])

        executor.table_columns.side_effect = _track
        executor.indexed_columns.side_effect = lambda schema=None: iter([])
        executor.foreign_keys.side_effect = lambda schema=None: iter([])
        executor.enum_values.side_effect = lambda schema=None: iter([])
        executor.functions.side_effect = lambda schema=None: iter([])
        executor.procedures.side_effect = lambda schema=None: iter([])
        executor.close = MagicMock()
        return executor

    monkeypatch.setattr(schema_prefetcher_module, 'SQLExecute', make)

    prefetcher = SchemaPrefetcher(mycli)
    prefetcher.start_configured()
    if prefetcher._thread is not None:
        prefetcher._thread.join(timeout=5)

    # Only 'fresh' is queried; 'keep' and 'current' are skipped.
    assert executor_calls == ['fresh']
    # Cached data for 'keep' is untouched.
    assert mycli.completer.dbmetadata['tables']['keep'] == {'cached_table': ['*', 'c1']}


def test_make_executor_passes_init_command(monkeypatch):
    mycli = make_mycli()
    make_executor = MagicMock()
    monkeypatch.setattr(schema_prefetcher_module, 'SQLExecute', make_executor)

    SchemaPrefetcher(mycli)._make_executor()

    assert make_executor.call_args.args[-1] == 'SET NAMES utf8mb4'


def test_is_prefetching_and_clear_loaded() -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)

    assert prefetcher.is_prefetching() is False

    prefetcher._loaded.update({'alpha', 'beta'})
    prefetcher.clear_loaded()

    class FakeThread:
        def is_alive(self) -> bool:
            return True

    prefetcher._thread = FakeThread()
    assert prefetcher.is_prefetching() is True
    assert prefetcher._loaded == set()


def test_is_prefetching_remains_true_until_visibility_deadline(monkeypatch) -> None:
    now = 10.0
    monkeypatch.setattr(schema_prefetcher_module, 'monotonic', lambda: now)
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    prefetcher._prefetch_visible_until = 11.0

    assert prefetcher.is_prefetching() is True

    now = 11.0

    assert prefetcher.is_prefetching() is False


def test_stop_joins_alive_thread_and_resets_state() -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    old_cancel = prefetcher._cancel

    class FakeThread:
        def __init__(self) -> None:
            self.join_timeout: float | None = None

        def is_alive(self) -> bool:
            return True

        def join(self, timeout: float) -> None:
            self.join_timeout = timeout

    fake_thread = FakeThread()
    prefetcher._thread = fake_thread

    prefetcher.stop(timeout=1.5)

    assert old_cancel.is_set()
    assert fake_thread.join_timeout == 1.5
    assert prefetcher._thread is None
    assert prefetcher._cancel is not old_cancel


def test_stop_clears_visibility_deadline_and_cancels_timer() -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    timer = MagicMock()
    prefetcher._prefetch_visible_until = 10.0
    prefetcher._visibility_timer = timer

    prefetcher.stop()

    assert prefetcher._prefetch_visible_until == 0.0
    assert prefetcher._visibility_timer is None
    timer.cancel.assert_called_once_with()


def test_prefetch_schema_now_ignores_empty_schema(monkeypatch) -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    stop = MagicMock()
    start = MagicMock()
    monkeypatch.setattr(prefetcher, 'stop', stop)
    monkeypatch.setattr(prefetcher, '_start', start)

    prefetcher.prefetch_schema_now('')

    stop.assert_not_called()
    start.assert_not_called()


def test_start_sets_one_second_visibility_deadline(monkeypatch) -> None:
    monkeypatch.setattr(schema_prefetcher_module, 'monotonic', lambda: 10.0)
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)

    class FakeThread:
        def __init__(self, **_kwargs) -> None:
            self.daemon = False

        def start(self) -> None:
            pass

        def is_alive(self) -> bool:
            return False

    monkeypatch.setattr(schema_prefetcher_module.threading, 'Thread', FakeThread)

    prefetcher._start(['schema1'])

    assert prefetcher._prefetch_visible_until == 11.0


def test_finish_prefetching_schedules_delayed_invalidation_before_deadline(monkeypatch) -> None:
    now = 10.0
    monkeypatch.setattr(schema_prefetcher_module, 'monotonic', lambda: now)
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    invalidate = MagicMock()
    monkeypatch.setattr(prefetcher, '_invalidate_app', invalidate)
    prefetcher._prefetch_visible_until = 11.0
    timers: list = []

    class FakeTimer:
        def __init__(self, delay: float, callback) -> None:
            self.delay = delay
            self.callback = callback
            self.daemon = False
            self.started = False
            self.cancelled = False
            timers.append(self)

        def start(self) -> None:
            self.started = True

        def cancel(self) -> None:
            self.cancelled = True

    monkeypatch.setattr(schema_prefetcher_module.threading, 'Timer', FakeTimer)

    prefetcher._finish_prefetching()

    invalidate.assert_called_once_with()
    assert len(timers) == 1
    assert timers[0].delay == 1.0
    assert timers[0].daemon is True
    assert timers[0].started is True

    timers[0].callback()

    assert prefetcher._visibility_timer is None
    assert invalidate.call_count == 2


def test_finish_prefetching_cancels_existing_visibility_timer(monkeypatch) -> None:
    monkeypatch.setattr(schema_prefetcher_module, 'monotonic', lambda: 10.0)
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    old_timer = MagicMock()
    new_timers: list = []
    prefetcher._visibility_timer = old_timer
    prefetcher._prefetch_visible_until = 11.0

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

    monkeypatch.setattr(schema_prefetcher_module.threading, 'Timer', FakeTimer)

    prefetcher._finish_prefetching()

    old_timer.cancel.assert_called_once_with()
    assert len(new_timers) == 1
    assert prefetcher._visibility_timer is new_timers[0]


def test_finish_prefetching_does_not_schedule_after_deadline(monkeypatch) -> None:
    now = 11.0
    monkeypatch.setattr(schema_prefetcher_module, 'monotonic', lambda: now)
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    invalidate = MagicMock()
    monkeypatch.setattr(prefetcher, '_invalidate_app', invalidate)
    make_timer = MagicMock()
    monkeypatch.setattr(schema_prefetcher_module.threading, 'Timer', make_timer)
    prefetcher._prefetch_visible_until = 10.0

    prefetcher._finish_prefetching()

    invalidate.assert_called_once_with()
    make_timer.assert_not_called()


def test_run_returns_when_database_listing_fails(monkeypatch) -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    executor = MagicMock()
    executor.databases.side_effect = RuntimeError('boom')
    executor.close = MagicMock()
    invalidate = MagicMock()
    monkeypatch.setattr(prefetcher, '_make_executor', lambda: executor)
    monkeypatch.setattr(prefetcher, '_invalidate_app', invalidate)

    prefetcher._run(None)

    executor.databases.assert_called_once_with()
    executor.close.assert_called_once_with()
    invalidate.assert_called_once_with()


def test_run_returns_when_cancelled_before_prefetch(monkeypatch) -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    executor = MagicMock()
    executor.close = MagicMock()
    prefetch = MagicMock()
    invalidate = MagicMock()
    prefetcher._cancel.set()
    monkeypatch.setattr(prefetcher, '_make_executor', lambda: executor)
    monkeypatch.setattr(prefetcher, '_prefetch_one', prefetch)
    monkeypatch.setattr(prefetcher, '_invalidate_app', invalidate)

    prefetcher._run(['schema1'])

    prefetch.assert_not_called()
    assert prefetcher._loaded == set()
    executor.close.assert_called_once_with()
    invalidate.assert_called_once_with()


def test_run_logs_prefetch_error_and_continues(monkeypatch) -> None:
    mycli = make_mycli()
    prefetcher = SchemaPrefetcher(mycli)
    executor = MagicMock()
    executor.close = MagicMock()
    invalidate = MagicMock()
    calls: list[str] = []

    def fake_prefetch(_executor, schema: str) -> None:
        calls.append(schema)
        if schema == 'bad':
            raise RuntimeError('boom')

    monkeypatch.setattr(prefetcher, '_make_executor', lambda: executor)
    monkeypatch.setattr(prefetcher, '_prefetch_one', fake_prefetch)
    monkeypatch.setattr(prefetcher, '_invalidate_app', invalidate)

    prefetcher._run(['bad', 'good'])

    assert calls == ['bad', 'good']
    assert prefetcher._loaded == {'good'}
    executor.close.assert_called_once_with()
    invalidate.assert_called_once_with()


def test_prefetch_one_loads_foreign_keys_enums_functions_and_procedures(monkeypatch) -> None:
    mycli = make_mycli()
    load_schema_metadata = MagicMock()
    mycli.completer.load_schema_metadata = load_schema_metadata
    prefetcher = SchemaPrefetcher(mycli)
    invalidate = MagicMock()
    monkeypatch.setattr(prefetcher, '_invalidate_app', invalidate)

    executor = MagicMock()
    executor.table_columns.return_value = iter([('orders', 'id')])
    executor.indexed_columns.return_value = iter([
        ('orders', 'id'),
        ('orders', 'id'),
        ('order details', 'created at'),
    ])
    executor.foreign_keys.return_value = iter([('orders', 'user_id', 'users', 'id')])
    executor.enum_values.return_value = iter([('orders', 'status', ['pending', 'shipped'])])
    executor.functions.return_value = iter([(), ('calc_tax',), (None,)])
    executor.procedures.return_value = iter([None, ('rebuild_cache',), ('',)])

    prefetcher._prefetch_one(executor, 'analytics')

    load_schema_metadata.assert_called_once_with(
        schema='analytics',
        table_columns={'orders': ['*', 'id']},
        indexed_columns={
            'orders': {'id'},
            '`order details`': {'`created at`'},
        },
        foreign_keys={
            'tables': {'orders': {'users'}, 'users': {'orders'}},
            'relations': [('orders', 'user_id', 'users', 'id')],
        },
        enum_values={'orders': {'status': ['pending', 'shipped']}},
        functions={'calc_tax': None},
        procedures={'rebuild_cache': None},
    )
    invalidate.assert_called_once_with()


def test_invalidate_app_calls_prompt_session_app() -> None:
    mycli = make_mycli()
    mycli.prompt_session = SimpleNamespace(app=SimpleNamespace(invalidate=MagicMock()))
    prefetcher = SchemaPrefetcher(mycli)

    prefetcher._invalidate_app()

    mycli.prompt_session.app.invalidate.assert_called_once_with()
