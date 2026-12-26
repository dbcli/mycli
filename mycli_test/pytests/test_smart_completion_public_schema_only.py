# type: ignore

import os.path
from types import SimpleNamespace
from unittest.mock import patch

from prompt_toolkit.completion import Completion
from prompt_toolkit.document import Document
import pytest

from mycli.packages.special_commands import main as special_commands_main
from mycli_test.utils import pygments_below

metadata = {
    "users": ["id", "email", "first_name", "last_name"],
    "orders": ["id", "ordered_date", "status"],
    "select": ["id", "insert", "ABC"],
    "réveillé": ["id", "insert", "ABC"],
    "time_zone": ["Time_zone_id"],
    "time_zone_leap_second": ["Time_zone_id"],
    "time_zone_name": ["Time_zone_id"],
    "time_zone_transition": ["Time_zone_id"],
    "time_zone_transition_type": ["Time_zone_id"],
}


def special_command_snippets() -> dict[str, str]:
    return {name: command.completion_snippet or command.description for name, command in special_commands_main.COMMANDS.items()}


@pytest.fixture
def completer():
    from mycli.packages.completion import sql_completer

    comp = sql_completer.SQLCompleter(smart_completion=True)

    tables, columns = [], []

    for table, cols in metadata.items():
        tables.append((table,))
        columns.extend([(table, col) for col in cols])

    databases = ["test", "test 2"]

    for db in databases:
        comp.extend_schemata(db)
    comp.extend_database_names(databases)
    comp.set_dbname("test")
    comp.extend_relations(tables, kind="tables")
    comp.extend_columns(columns, kind="tables")
    comp.extend_enum_values([("orders", "status", ["pending", "shipped"])])
    comp.extend_special_commands(special_command_snippets())

    return comp


@pytest.fixture
def empty_completer():
    from mycli.packages.completion import sql_completer

    comp = sql_completer.SQLCompleter(smart_completion=True)

    tables, columns = [], []

    for table, cols in metadata.items():
        tables.append((table,))
        columns.extend([(table, col) for col in cols])

    db = 'empty'

    comp.extend_schemata(db)
    comp.extend_database_names([db])
    comp.set_dbname(db)
    comp.extend_special_commands(special_command_snippets())

    return comp


@pytest.fixture
def complete_event():
    from unittest.mock import Mock

    return Mock()


def test_use_database_completion(completer, complete_event):
    text = "USE "
    position = len(text)
    special_commands_main.register_special_command(
        ...,
        'use',
        '/use [database]',
        'Change to a new database.',
        aliases=[special_commands_main.SpecialCommandAlias('/use', case_sensitive=False)],
    )
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text="test", start_position=0),
        Completion(text="`test 2`", start_position=0),
    ]


def test_special_commands_main_name_completion(completer, complete_event):
    text = "/d"
    position = len("/d")
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text="/dt", start_position=-2, display_meta='list or describe tables'),
        Completion(text="/dsn", start_position=-2, display_meta='manage saved DSNs'),
        Completion(text="/delimiter", start_position=-2, display_meta='set end-of-statement delimiter'),
    ]


def test_dsn_subcommand_completion(completer, complete_event):
    text = '/dsn '
    result = completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)

    assert {completion.text for completion in result} == {'help', 'list', 'show', 'save', 'edit', 'delete'}


@pytest.mark.parametrize('command', ['edit', 'delete'])
def test_dsn_alias_completion(completer, complete_event, monkeypatch, command):
    from mycli.packages.completion import sql_completer

    monkeypatch.setattr(
        sql_completer.DsnAliases,
        'instance',
        SimpleNamespace(list=lambda: ['prod', 'staging']),
        raising=False,
    )
    text = f'/dsn {command} pro'
    result = completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)

    assert list(result) == [Completion(text='prod', start_position=-3)]


@pytest.mark.parametrize(
    'text',
    [
        '/dsn show',
        '/dsn show --more',
        '/dsn show --more ',
        '/dsn list',
        '/dsn list ',
        '/dsn list --m',
        '/dsn list --more',
        '/dsn list --more ',
        '/dsn save --more',
        '/dsn save --more ',
        '/dsn save --more prod',
        '/dsn save prod',
        '/dsn save prod ',
        '/dsn help',
        '/dsn help ',
        '/dsn delete prod ',
    ],
)
def test_completed_dsn_commands_do_not_offer_completions(completer, complete_event, text):
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))

    assert result == []


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('/dsn show ', Completion(text='--more', start_position=0)),
        ('/dsn show --m', Completion(text='--more', start_position=-3)),
        ('/dsn save ', Completion(text='--more', start_position=0)),
        ('/dsn save --m', Completion(text='--more', start_position=-3)),
    ],
)
def test_dsn_commands_offer_more_option(completer, complete_event, text, expected):
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))

    assert result == [expected]


def test_empty_string_completion(completer, complete_event):
    text = ""
    position = 0
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    expected_special = [
        Completion(command, display_meta=completer.special_command_snippets[command]) for command in completer.special_commands
    ]
    assert expected_special + list(map(Completion, completer.keywords)) == result


@pytest.mark.parametrize(
    ('text', 'column'),
    [
        ('SELECT * FROM users WHERE first', 'first_name'),
        ('SELECT * FROM users WHERE id = 1 AND (last', 'last_name'),
    ],
)
def test_column_completion_while_word_is_a_keyword(completer, complete_event, text, column):
    completions = completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)
    assert column in [completion.text for completion in completions]


def test_select_keyword_completion(completer, complete_event):
    text = "SEL"
    position = len("SEL")
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text='SELECT', start_position=-3),
        Completion(text='SERIAL', start_position=-3),
        Completion(text='MASTER_LOG_FILE', start_position=-3),
        Completion(text='MASTER_LOG_POS', start_position=-3),
        Completion(text='MASTER_TLS_CIPHERSUITES', start_position=-3),
        Completion(text='MASTER_TLS_VERSION', start_position=-3),
        Completion(text='SCHEDULE', start_position=-3),
        Completion(text='SERIALIZABLE', start_position=-3),
    ]


def test_select_star(completer, complete_event):
    text = "SELECT * "
    position = len(text)
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == list(map(Completion, completer.keywords))


def test_introducer_completion(completer, complete_event):
    completer.extend_character_sets([('latin1',), ('utf8mb4',)])
    text = 'SELECT _'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert '_latin1' in result_text
    assert '_utf8mb4' in result_text


def test_collation_completion(completer, complete_event):
    completer.extend_collations([('utf16le_bin',), ('utf8mb4_unicode_ci',)])
    text = 'SELECT "text" COLLATE '
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'utf16le_bin' in result_text
    assert 'utf8mb4_unicode_ci' in result_text


def test_transcoding_completion_1(completer, complete_event):
    completer.extend_character_sets([('latin1',), ('utf8mb4',)])
    text = 'SELECT CONVERT("text" USING '
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'latin1' in result_text
    assert 'utf8mb4' in result_text


def test_transcoding_completion_2(completer, complete_event):
    completer.extend_character_sets([('utf8mb3',), ('utf8mb4',)])
    text = 'SELECT CONVERT("text" USING u'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'utf8mb3' in result_text
    assert 'utf8mb4' in result_text


def test_transcoding_completion_3(completer, complete_event):
    completer.extend_character_sets([('latin1',), ('utf8mb4',)])
    text = 'SELECT CAST("text" AS CHAR CHARACTER SET '
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'latin1' in result_text
    assert 'utf8mb4' in result_text


def test_transcoding_completion_4(completer, complete_event):
    completer.extend_character_sets([('utf8mb3',), ('utf8mb4',)])
    text = 'SELECT CAST("text" AS CHAR CHARACTER SET u'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'utf8mb3' in result_text
    assert 'utf8mb4' in result_text


def test_where_transcoding_completion_1(completer, complete_event):
    completer.extend_character_sets([('latin1',), ('utf8mb4',)])
    text = 'SELECT * FROM users WHERE CONVERT(email USING '
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'latin1' in result_text
    assert 'utf8mb4' in result_text


def test_where_transcoding_completion_2(completer, complete_event):
    completer.extend_character_sets([('latin1',), ('utf8mb4',)])
    text = 'SELECT * FROM users WHERE CAST(email AS CHAR CHARACTER SET '
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    result_text = [item.text for item in result]
    assert 'latin1' in result_text
    assert 'utf8mb4' in result_text


def test_table_completion(completer, complete_event):
    text = "SELECT * FROM "
    position = len(text)
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text="users", start_position=0),
        Completion(text="orders", start_position=0),
        Completion(text="`select`", start_position=0),
        Completion(text="`réveillé`", start_position=0),
        Completion(text="time_zone", start_position=0),
        Completion(text="time_zone_leap_second", start_position=0),
        Completion(text="time_zone_name", start_position=0),
        Completion(text="time_zone_transition", start_position=0),
        Completion(text="time_zone_transition_type", start_position=0),
        Completion(text="test", start_position=0),
        Completion(text="`test 2`", start_position=0),
    ]


def test_select_filtered_table_completion(completer, complete_event):
    text = "SELECT ABC FROM "
    position = len(text)
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text="`select`", start_position=0),
        Completion(text="`réveillé`", start_position=0),
        Completion(text="users", start_position=0),
        Completion(text="orders", start_position=0),
        Completion(text="time_zone", start_position=0),
        Completion(text="time_zone_leap_second", start_position=0),
        Completion(text="time_zone_name", start_position=0),
        Completion(text="time_zone_transition", start_position=0),
        Completion(text="time_zone_transition_type", start_position=0),
        Completion(text="test", start_position=0),
        Completion(text="`test 2`", start_position=0),
    ]


def test_sub_select_filtered_table_completion(completer, complete_event):
    text = "SELECT * FROM (SELECT ordered_date FROM "
    position = len(text)
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text="orders", start_position=0),
        Completion(text="users", start_position=0),
        Completion(text="`select`", start_position=0),
        Completion(text="`réveillé`", start_position=0),
        Completion(text="time_zone", start_position=0),
        Completion(text="time_zone_leap_second", start_position=0),
        Completion(text="time_zone_name", start_position=0),
        Completion(text="time_zone_transition", start_position=0),
        Completion(text="time_zone_transition_type", start_position=0),
        Completion(text="test", start_position=0),
        Completion(text="`test 2`", start_position=0),
    ]


def test_enum_value_completion(completer, complete_event):
    text = "SELECT * FROM orders WHERE status = "
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="'pending'", start_position=0),
        Completion(text="'shipped'", start_position=0),
    ]


@pytest.mark.parametrize('quote', ["'", '"'])
@pytest.mark.parametrize('prefix', ['', 'pen'])
def test_quoted_enum_completion(completer, complete_event, quote: str, prefix: str) -> None:
    completer.completion_match_order = ('perfect',)
    text = 'SELECT * FROM orders WHERE status = ' + quote + prefix
    result = list(completer.get_completions(Document(text), complete_event))
    expected = ['pending', 'shipped'] if not prefix else ['pending']
    assert [(item.text, item.start_position) for item in result] == [(quote + value + quote, -len(prefix) - 1) for value in expected]


@pytest.mark.parametrize('quote', ["'", '"'])
@pytest.mark.parametrize('clause', ['WHERE', 'HAVING'])
def test_quoted_enum_completion_preserves_closing_quote(completer, complete_event, quote: str, clause: str) -> None:
    text = f'SELECT * FROM orders o {clause} `o`.`status` = {quote}pen'
    document = Document(text + quote + ';', cursor_position=len(text))
    result = list(completer.get_completions(document, complete_event))
    pending = next(item for item in result if item.text == quote + 'pending')
    updated = text[: len(text) + pending.start_position] + pending.text + document.text_after_cursor
    assert updated == f'SELECT * FROM orders o {clause} `o`.`status` = {quote}pending{quote};'


@pytest.mark.parametrize('clause', ['WHERE', 'HAVING'])
@pytest.mark.parametrize('quote', ["'", '"'])
@pytest.mark.parametrize('prefix', ['On ', 'On h'])
def test_quoted_enum_completion_after_space(completer, complete_event, clause: str, quote: str, prefix: str) -> None:
    completer.extend_enum_values([('orders', 'status', ['On hold', 'pending'])])
    text = f'SELECT * FROM orders {clause} status = {quote}{prefix}'
    document = Document(text + quote + ';', cursor_position=len(text))

    result = list(completer.get_completions(document, complete_event))
    assert result == [Completion(text=quote + 'On hold', start_position=-len(prefix) - 1)]


@pytest.mark.parametrize(
    ('prefix', 'value'),
    [('in pro', 'in progress'), ('a.b', 'a.b-c'), ("O''B", "O'Brien"), (r"O\'B", "O'Brien"), (r'a\\b', r'a\bc')],
)
def test_quoted_enum_completion_replaces_entire_prefix(completer, complete_event, prefix: str, value: str) -> None:
    completer.extend_enum_values([('orders', 'status', [value])])
    text = "SELECT * FROM orders WHERE status = '" + prefix
    result = list(completer.get_completions(Document(text), complete_event))
    assert len(result) == 1
    completion = result[0]
    updated = text[: len(text) + completion.start_position] + completion.text
    assert updated == "SELECT * FROM orders WHERE status = '" + value.replace('\\', '\\\\').replace("'", "''") + "'"


@pytest.mark.parametrize(
    'text',
    [
        'SELECT * FROM orders WHERE status = pen',
        "SELECT * FROM orders WHERE status = 'zzzzzzzzzz",
        "SELECT * FROM orders WHERE ordered_date = 'pen",
        "SELECT 'status = pen",
        "SELECT * FROM orders WHERE status = 'pending'",
        "SELECT * FROM orders -- status = 'pen",
        "SELECT * FROM orders /* status = 'pen",
    ],
)
def test_quoted_enum_completion_does_not_leak_values(completer, complete_event, text: str) -> None:
    result = list(completer.get_completions(Document(text), complete_event))
    assert not any(item.text in ("'pending'", "'shipped'") for item in result)


@pytest.mark.parametrize('suffix', ["ding'", " ding'"])
def test_quoted_enum_completion_skips_existing_value_suffix(completer, complete_event, suffix: str) -> None:
    text = "SELECT * FROM orders WHERE status = 'pen"
    document = Document(text + suffix, cursor_position=len(text))
    assert list(completer.get_completions(document, complete_event)) == []


@pytest.mark.parametrize('method, expected', [('perfect', []), ('regex', ["'pending'"])])
def test_quoted_enum_completion_uses_configured_matching(completer, complete_event, method: str, expected: list[str]) -> None:
    completer.completion_match_order = (method,)
    text = "SELECT * FROM orders WHERE status = 'pnd"
    assert [item.text for item in completer.get_completions(Document(text), complete_event)] == expected


@pytest.mark.parametrize('column, prefix', [('ordered_date', 'pen'), ('status', 'zzzzzzzzzz')])
def test_quoted_enum_completion_has_no_sql_fallback(completer, complete_event, column: str, prefix: str) -> None:
    text = f"SELECT * FROM orders WHERE {column} = '{prefix}"
    assert list(completer.get_completions(Document(text), complete_event)) == []


def test_quoted_enum_completion_after_previous_statement_and_literal(completer, complete_event) -> None:
    text = "SELECT 'other'; SELECT * FROM orders WHERE status = 'shipped' OR status='pen"
    result = list(completer.get_completions(Document(text), complete_event))
    assert [(item.text, item.start_position) for item in result] == [("'pending'", -4)]


def test_double_quoted_enum_completion_escapes_embedded_quotes(completer, complete_event) -> None:
    completer.extend_enum_values([('orders', 'status', ['say "hello"'])])
    text = 'SELECT * FROM orders WHERE status = "say ""he'
    result = list(completer.get_completions(Document(text), complete_event))
    assert [(item.text, item.start_position) for item in result] == [('"say ""hello"""', -9)]


def test_function_name_completion(completer, complete_event):
    text = "SELECT MA"
    position = len("SELECT MA")
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text='MAX', start_position=-2),
        Completion(text='MATCH', start_position=-2),
        Completion(text='MAKEDATE', start_position=-2),
        Completion(text='MAKETIME', start_position=-2),
        Completion(text='MAKE_SET', start_position=-2),
        Completion(text='MASTER_POS_WAIT', start_position=-2),
        Completion(text='email', start_position=-2),
    ]


def test_suggested_column_names(completer, complete_event):
    """Suggest column and function names when selecting from table.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT  from users"
    position = len("SELECT ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == list(
        [
            Completion(text="*", start_position=0),
            Completion(text="id", start_position=0),
            Completion(text="email", start_position=0),
            Completion(text="first_name", start_position=0),
            Completion(text="last_name", start_position=0),
        ]
        + list(map(Completion, completer.functions))
        + [Completion(text="users", start_position=0)]
    )


def test_suggested_column_names_empty_db(empty_completer, complete_event):
    """Suggest * and function when selecting from no-table db.

    :param empty_completer:
    :param complete_event:
    :return:

    """
    text = "SELECT "
    position = len("SELECT ")
    result = list(empty_completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == list(
        [
            Completion(text="*", start_position=0),
        ]
        + list(map(Completion, empty_completer.functions))
    )


def test_suggested_column_names_in_function(completer, complete_event):
    """Suggest column and function names when selecting multiple columns from
    table.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT MAX( from users"
    position = len("SELECT MAX(")
    result = completer.get_completions(Document(text=text, cursor_position=position), complete_event)
    assert list(result) == [
        Completion(text="*", start_position=0),
        Completion(text="id", start_position=0),
        Completion(text="email", start_position=0),
        Completion(text="first_name", start_position=0),
        Completion(text="last_name", start_position=0),
    ]


def test_suggested_column_names_with_table_dot(completer, complete_event):
    """Suggest column names on table name and dot.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT users. from users"
    position = len("SELECT users.")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="*", start_position=0),
        Completion(text="id", start_position=0),
        Completion(text="email", start_position=0),
        Completion(text="first_name", start_position=0),
        Completion(text="last_name", start_position=0),
    ]


def test_suggested_column_names_with_alias(completer, complete_event):
    """Suggest column names on table alias and dot.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT u. from users u"
    position = len("SELECT u.")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="*", start_position=0),
        Completion(text="id", start_position=0),
        Completion(text="email", start_position=0),
        Completion(text="first_name", start_position=0),
        Completion(text="last_name", start_position=0),
    ]


def test_suggested_multiple_column_names(completer, complete_event):
    """Suggest column and function names when selecting multiple columns from
    table.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT id,  from users u"
    position = len("SELECT id, ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == list(
        [
            Completion(text="*", start_position=0),
            Completion(text="id", start_position=0),
            Completion(text="email", start_position=0),
            Completion(text="first_name", start_position=0),
            Completion(text="last_name", start_position=0),
        ]
        + list(map(Completion, completer.functions))
        + [Completion(text="u", start_position=0)]
    )


def test_suggested_multiple_column_names_with_alias(completer, complete_event):
    """Suggest column names on table alias and dot when selecting multiple
    columns from table.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT u.id, u. from users u"
    position = len("SELECT u.id, u.")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="*", start_position=0),
        Completion(text="id", start_position=0),
        Completion(text="email", start_position=0),
        Completion(text="first_name", start_position=0),
        Completion(text="last_name", start_position=0),
    ]


def test_suggested_multiple_column_names_with_dot(completer, complete_event):
    """Suggest column names on table names and dot when selecting multiple
    columns from table.

    :param completer:
    :param complete_event:
    :return:

    """
    text = "SELECT users.id, users. from users u"
    position = len("SELECT users.id, users.")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="*", start_position=0),
        Completion(text="id", start_position=0),
        Completion(text="email", start_position=0),
        Completion(text="first_name", start_position=0),
        Completion(text="last_name", start_position=0),
    ]


def test_suggested_aliases_after_on(completer, complete_event):
    text = "SELECT u.name, o.id FROM users u JOIN orders o ON "
    position = len("SELECT u.name, o.id FROM users u JOIN orders o ON ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="u", start_position=0),
        Completion(text="o", start_position=0),
    ]


def test_suggested_aliases_after_on_right_side(completer, complete_event):
    text = "SELECT u.name, o.id FROM users u JOIN orders o ON o.user_id = "
    position = len("SELECT u.name, o.id FROM users u JOIN orders o ON o.user_id = ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="u", start_position=0),
        Completion(text="o", start_position=0),
    ]


def test_suggested_tables_after_on(completer, complete_event):
    text = "SELECT users.name, orders.id FROM users JOIN orders ON "
    position = len("SELECT users.name, orders.id FROM users JOIN orders ON ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="users", start_position=0),
        Completion(text="orders", start_position=0),
    ]


def test_suggested_tables_after_on_right_side(completer, complete_event):
    text = "SELECT users.name, orders.id FROM users JOIN orders ON orders.user_id = "
    position = len("SELECT users.name, orders.id FROM users JOIN orders ON orders.user_id = ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="users", start_position=0),
        Completion(text="orders", start_position=0),
    ]


def test_table_names_after_from(completer, complete_event):
    text = "SELECT * FROM "
    position = len("SELECT * FROM ")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="users", start_position=0),
        Completion(text="orders", start_position=0),
        Completion(text="`select`", start_position=0),
        Completion(text="`réveillé`", start_position=0),
        Completion(text="time_zone", start_position=0),
        Completion(text="time_zone_leap_second", start_position=0),
        Completion(text="time_zone_name", start_position=0),
        Completion(text="time_zone_transition", start_position=0),
        Completion(text="time_zone_transition_type", start_position=0),
        Completion(text="test", start_position=0),
        Completion(text="`test 2`", start_position=0),
    ]


def test_table_names_leading_partial(completer, complete_event):
    text = "SELECT * FROM time_zone"
    position = len("SELECT * FROM time_zone")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="time_zone", start_position=-9),
        Completion(text="time_zone_name", start_position=-9),
        Completion(text="time_zone_transition", start_position=-9),
        Completion(text="time_zone_leap_second", start_position=-9),
        Completion(text="time_zone_transition_type", start_position=-9),
    ]


def test_table_names_inter_partial(completer, complete_event):
    text = "SELECT * FROM time_leap"
    position = len("SELECT * FROM time_leap")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="time_zone_leap_second", start_position=-9),
        Completion(text='time_zone_name', start_position=-9),
        Completion(text='time_zone_transition', start_position=-9),
        Completion(text='time_zone_transition_type', start_position=-9),
    ]


def test_table_names_fuzzy(completer, complete_event):
    text = "SELECT * FROM tim_leap"
    position = len("SELECT * FROM tim_leap")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="time_zone_leap_second", start_position=-8),
    ]


def test_auto_escaped_col_names(completer, complete_event):
    text = "SELECT  from `select`"
    position = len("SELECT ")
    result = [x.text for x in completer.get_completions(Document(text=text, cursor_position=position), complete_event)]
    expected = (
        [
            "*",
            "id",
            "`insert`",
            "ABC",
        ]
        + completer.functions
        + ["select"]
    )
    assert result == expected


def test_un_escaped_table_names(completer, complete_event):
    text = "SELECT  from réveillé"
    position = len("SELECT ")
    result = [x.text for x in completer.get_completions(Document(text=text, cursor_position=position), complete_event)]
    assert result == [
        "*",
        "id",
        "`insert`",
        "ABC",
    ] + completer.functions + ["réveillé"]


# todo: the fixtures are insufficient; the database name should also appear in the result
def test_grant_on_suggets_tables_and_schemata(completer, complete_event):
    text = "GRANT ALL ON "
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="test", start_position=0),
        Completion(text="`test 2`", start_position=0),
        Completion(text='users', start_position=0),
        Completion(text='orders', start_position=0),
        Completion(text='`select`', start_position=0),
        Completion(text='`réveillé`', start_position=0),
        Completion(text='time_zone', start_position=0),
        Completion(text='time_zone_leap_second', start_position=0),
        Completion(text='time_zone_name', start_position=0),
        Completion(text='time_zone_transition', start_position=0),
        Completion(text='time_zone_transition_type', start_position=0),
    ]


# todo: this test belongs more logically in test_naive_completion.py, but it didn't work there:
#       multiple completion candidates were not suggested.
def test_deleted_keyword_completion(completer, complete_event):
    text = "exi"
    position = len("exi")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text="exit", start_position=-3, display_meta='exit'),
        Completion(text='exists', start_position=-3),
        Completion(text='explain', start_position=-3),
        Completion(text='expire', start_position=-3),
    ]


def test_numbers_no_completion(completer, complete_event):
    text = "SELECT COUNT(1) FROM time_zone WHERE Time_zone_id = 1"
    position = len("SELECT COUNT(1) FROM time_zone WHERE Time_zone_id = 1")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []  # ie not INT1


def dummy_list_path(dir_name, *, sql_only=True):
    dirs = {
        "/": [
            "dir1/",
            "file1.sql",
            "file2.sql",
        ],
        "/dir1": [
            "subdir1/",
            "subfile1.sql",
            "subfile2.sql",
        ],
        "/dir1/subdir1": [
            "lastfile.sql",
        ],
    }
    return dirs.get(dir_name, [])


@patch("mycli.packages.utils.path_utils.list_path", new=dummy_list_path)
@pytest.mark.parametrize(
    "text,expected",
    [
        (
            'source ',
            [
                ('--special', 0),
                ('--show', 0),
                ('--page', 0),
                ('--throttle', 0),
                ('--help', 0),
                ('/', 0),
                ('~', 0),
                ('.', 0),
                ('..', 0),
            ],
        ),
        ('source --s', [('--show', -3), ('--special', -3)]),
        ('source --h', [('--help', -3)]),
        ('source --help ', []),
        (
            'source --special ',
            [('--show', 0), ('--page', 0), ('--throttle', 0), ('--help', 0), ('/', 0), ('~', 0), ('.', 0), ('..', 0)],
        ),
        (
            'source --show ',
            [('--special', 0), ('--page', 0), ('--throttle', 0), ('--help', 0), ('/', 0), ('~', 0), ('.', 0), ('..', 0)],
        ),
        (
            'source --special --show ',
            [('--page', 0), ('--throttle', 0), ('--help', 0), ('/', 0), ('~', 0), ('.', 0), ('..', 0)],
        ),
        (
            'source --special --show --page ',
            [('--throttle', 0), ('--help', 0), ('/', 0), ('~', 0), ('.', 0), ('..', 0)],
        ),
        ('source --throttle ', []),
        (
            'source --throttle 0.25 ',
            [('--special', 0), ('--show', 0), ('--page', 0), ('--help', 0), ('/', 0), ('~', 0), ('.', 0), ('..', 0)],
        ),
        (
            'source --throttle=0.25 ',
            [('--special', 0), ('--show', 0), ('--page', 0), ('--help', 0), ('/', 0), ('~', 0), ('.', 0), ('..', 0)],
        ),
        ("source /", [("/file1.sql", -1), ("/file2.sql", -1), ("/dir1/", -1)]),
        ('source --special /', [('/file1.sql', -1), ('/file2.sql', -1), ('/dir1/', -1)]),
        ('source --show /', [('/file1.sql', -1), ('/file2.sql', -1), ('/dir1/', -1)]),
        (
            'source file.sql ',
            [('--special', 0), ('--show', 0), ('--page', 0), ('--throttle', 0), ('--help', 0)],
        ),
        (
            'source file.sql --show ',
            [('--special', 0), ('--page', 0), ('--throttle', 0), ('--help', 0)],
        ),
        ('source -- ', [('/', 0), ('~', 0), ('.', 0), ('..', 0)]),
        (
            "source /dir1/",
            [("/dir1/subfile1.sql", -6), ("/dir1/subfile2.sql", -6), ("/dir1/subdir1/", -6)],
        ),
        ("source /dir1/subdir1/", [("/dir1/subdir1/lastfile.sql", -14)]),
    ],
)
@pytest.mark.skipif(os.name == 'nt', reason='todo: unknown')
def test_file_name_completion(completer, complete_event, text, expected):
    position = len(text)
    special_commands_main.register_special_command(
        ...,
        'source',
        '/. <file>',
        'Execute commands from file.',
        aliases=[special_commands_main.SpecialCommandAlias('/.', case_sensitive=False)],
    )
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    expected = [Completion(txt, pos) for txt, pos in expected]
    assert result == expected


def test_auto_case_heuristic(completer, complete_event):
    text = "select json_v"
    position = len("select json_v")
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert [x.text for x in result] == [
        'json_value',
        'json_valid',
    ]


def test_create_table_like_completion(completer, complete_event):
    text = "CREATE TABLE foo LIKE ti"
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert [x.text for x in result] == [
        'time_zone',
        'time_zone_name',
        'time_zone_transition',
        'time_zone_leap_second',
        'time_zone_transition_type',
    ]


def test_source_eager_completion(completer, complete_event, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    os.mkdir('doc')
    text = "source do"
    position = len(text)
    script_filename = 'do_these_statements.sql'
    f = open(script_filename, 'w')
    f.close()
    special_commands_main.register_special_command(
        ...,
        'source',
        '/. <file>',
        'Execute commands from file.',
        aliases=[special_commands_main.SpecialCommandAlias('/.', case_sensitive=False)],
    )
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    success = True
    error = 'unknown'
    try:
        assert [x.text for x in result] == [
            script_filename,
            'doc/',
        ]
    except AssertionError as e:
        success = False
        error = e
    if os.path.exists(script_filename):
        os.remove(script_filename)
    if not success:
        raise AssertionError(error)


def test_source_completion_advances_into_nested_directories(completer, complete_event, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    nested = tmp_path / 'doc' / 'nested'
    nested.mkdir(parents=True)
    (nested / 'query.sql').touch()
    special_commands_main.register_special_command(
        ...,
        'source',
        '/. <file>',
        'Execute commands from file.',
        aliases=[special_commands_main.SpecialCommandAlias('/.', case_sensitive=False)],
    )

    text = 'source doc/'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [Completion(text='doc/nested/', start_position=-4)]

    text = 'source doc/nested/'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [Completion(text='doc/nested/query.sql', start_position=-11)]


@pytest.mark.parametrize(
    ('command', 'expected'),
    [
        ('source', ['./directory/subdirectory/example.sql']),
        ('/edit', ['./directory/subdirectory/example.sql']),
        ('/tee', ['./directory/subdirectory/example.csv', './directory/subdirectory/example.sql']),
        ('/once', ['./directory/subdirectory/example.csv', './directory/subdirectory/example.sql']),
        ('/o', ['./directory/subdirectory/example.csv', './directory/subdirectory/example.sql']),
    ],
)
def test_file_commands_complete_slash_separated_prefixes(
    completer,
    complete_event,
    tmp_path,
    monkeypatch,
    command,
    expected,
):
    monkeypatch.chdir(tmp_path)
    nested = tmp_path / 'directory' / 'subdirectory'
    nested.mkdir(parents=True)
    (nested / 'example.sql').touch()
    (nested / 'example.csv').touch()
    if command == 'source':
        special_commands_main.register_special_command(
            ...,
            'source',
            '/. <file>',
            'Execute commands from file.',
            aliases=[special_commands_main.SpecialCommandAlias('/.', case_sensitive=False)],
        )

    path_prefix = './dir/sub/exa'
    text = f'{command} {path_prefix}'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))

    assert result == [Completion(text=candidate, start_position=-len(path_prefix)) for candidate in expected]


@pytest.mark.skipif(os.name == 'nt', reason='POSIX quoting expectations')
def test_source_completion_quotes_paths_with_spaces(completer, complete_event, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'spaced query.sql').touch()
    (tmp_path / 'spaced dir').mkdir()
    (tmp_path / 'spaced dir' / 'file.sql').touch()
    special_commands_main.register_special_command(
        ...,
        'source',
        '/. <file>',
        'Execute commands from file.',
        aliases=[special_commands_main.SpecialCommandAlias('/.', case_sensitive=False)],
    )

    text = 'source spaced'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [
        Completion(text="'spaced query.sql'", start_position=-6),
        Completion(text="'./spaced dir/", start_position=-6),
    ]

    text = 'source "spaced'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [
        Completion(text='"spaced query.sql"', start_position=-7),
        Completion(text='"./spaced dir/', start_position=-7),
    ]

    text = 'source "spaced query.sql"'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [Completion(text='"spaced query.sql"', start_position=-18)]

    text = "source './spaced dir/fi"
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [Completion(text="'./spaced dir/file.sql'", start_position=-16)]


@pytest.mark.skipif(os.name == 'nt', reason='POSIX quoting expectations')
def test_editor_completion_quotes_paths_with_spaces(completer, complete_event, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'spaced dir').mkdir()
    (tmp_path / 'spaced dir' / 'file.sql').touch()

    text = r'\e spaced'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [Completion(text="'./spaced dir/", start_position=-6)]

    text = '/edit "spaced dir/fi'
    result = list(completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event))
    assert result == [Completion(text='"spaced dir/file.sql"', start_position=-14)]


def test_non_source_file_completion_uses_current_path_token(completer, complete_event, monkeypatch):
    from mycli.packages.completion import sql_completer

    monkeypatch.setattr(sql_completer, 'suggest_type', lambda *_args: [{'type': 'file_name'}])
    monkeypatch.setattr(completer, 'find_files', lambda _path: [('file.sql', 0)])

    result = list(completer.get_completions(Document('fi'), complete_event))

    assert result == [Completion(text='file.sql', start_position=-2)]


def test_source_path_completion_uses_windows_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    from mycli.packages.completion import sql_completer

    monkeypatch.setattr(sql_completer, 'WIN', True)

    assert sql_completer.SQLCompleter._quote_source_path(r'C:\my queries\query.sql', None) == r'"C:\my queries\query.sql"'
    assert sql_completer.SQLCompleter._quote_source_path('my directory/', None) == '"./my directory/'


def test_source_leading_dot_suggestions_completion(completer, complete_event, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    os.mkdir('doc')
    text = "source ./do"
    position = len(text)
    script_filename = 'do_these_statements.sql'
    f = open(script_filename, 'w')
    f.close()
    special_commands_main.register_special_command(
        ...,
        'source',
        '/. <file>',
        'Execute commands from file.',
        aliases=[special_commands_main.SpecialCommandAlias('/.', case_sensitive=False)],
    )
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    success = True
    error = 'unknown'
    try:
        assert [x.text for x in result] == [
            f'./{script_filename}',
            './doc/',
        ]
    except AssertionError as e:
        success = False
        error = e
    if os.path.exists(script_filename):
        os.remove(script_filename)
    if not success:
        raise AssertionError(error)


def test_string_no_completion(completer, complete_event):
    text = 'select "json'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


def test_string_no_completion_single_quote(completer, complete_event):
    text = "select 'json"
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


def test_string_no_completion_spaces(completer, complete_event):
    text = 'select "nocomplete json'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


def test_string_no_completion_spaces_inner_1(completer, complete_event):
    text = 'select "json nocomplete'
    position = len('select "json')
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


def test_string_no_completion_spaces_inner_2(completer, complete_event):
    text = 'select "json nocomplete'
    position = len('select "json ')
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


def test_indexed_column_completion_is_styled(completer, complete_event):
    completer.extend_indexed_columns([('users', 'email')])
    text = 'SELECT  FROM users'
    position = len('SELECT ')
    result = {
        completion.text: completion
        for completion in completer.get_completions(
            Document(text=text, cursor_position=position),
            complete_event,
        )
    }

    assert result['email'] == Completion(
        text='email',
        start_position=0,
        display='email*',
        style='class:completion-menu.completion.indexed',
    )
    assert result['email'].style == 'class:completion-menu.completion.indexed'
    assert result['first_name'] == Completion(text='first_name', start_position=0)
    assert result['first_name'].style == ''


@pytest.mark.parametrize(
    ('marker', 'display'),
    [
        (' [indexed]', 'email [indexed]'),
        ('', 'email'),
    ],
)
def test_indexed_column_completion_uses_configured_marker(
    completer,
    complete_event,
    marker: str,
    display: str,
) -> None:
    completer.indexed_column_suffix = marker
    completer.extend_indexed_columns([('users', 'email')])
    text = 'SELECT  FROM users'
    position = len('SELECT ')
    result = {
        completion.text: completion
        for completion in completer.get_completions(
            Document(text=text, cursor_position=position),
            complete_event,
        )
    }

    assert result['email'] == Completion(
        text='email',
        start_position=0,
        display=display,
    )
    assert result['email'].style == 'class:completion-menu.completion.indexed'


def test_indexed_column_completion_uses_all_scoped_tables(completer, complete_event):
    completer.extend_indexed_columns([('orders', 'id')])
    text = 'SELECT  FROM users, orders'
    position = len('SELECT ')
    result = {
        completion.text: completion
        for completion in completer.get_completions(
            Document(text=text, cursor_position=position),
            complete_event,
        )
    }

    assert result['id'] == Completion(
        text='id',
        start_position=0,
        display='id*',
        style='class:completion-menu.completion.indexed',
    )
    assert result['id'].style == 'class:completion-menu.completion.indexed'


def test_indexed_column_completion_ignores_out_of_scope_tables(completer, complete_event):
    completer.extend_indexed_columns([('orders', 'id')])
    text = 'SELECT  FROM users'
    position = len('SELECT ')
    result = {
        completion.text: completion
        for completion in completer.get_completions(
            Document(text=text, cursor_position=position),
            complete_event,
        )
    }

    assert result['id'] == Completion(text='id', start_position=0)
    assert result['id'].style == ''


def test_backticked_indexed_column_completion_is_styled(completer, complete_event):
    completer.extend_indexed_columns([('select', 'insert')])
    text = 'SELECT `ins FROM `select`'
    position = len('SELECT `ins')
    result = list(
        completer.get_completions(
            Document(text=text, cursor_position=position),
            complete_event,
        )
    )
    indexed_completion = next(completion for completion in result if completion.text == '`insert`')

    assert indexed_completion == Completion(
        text='`insert`',
        start_position=-4,
        display='`insert`*',
    )
    assert indexed_completion.style == 'class:completion-menu.completion.indexed'


def test_backticked_column_completion(completer, complete_event):
    text = 'select `Tim'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        # todo it would be nicer if the column names sorted to the top
        Completion(text='`time`', start_position=-4),
        Completion(text='`timediff`', start_position=-4),
        Completion(text='`timestamp`', start_position=-4),
        Completion(text='`time_format`', start_position=-4),
        Completion(text='`time_to_sec`', start_position=-4),
        Completion(text='`Time_zone_id`', start_position=-4),
        Completion(text='`timestampadd`', start_position=-4),
        Completion(text='`timestampdiff`', start_position=-4),
        Completion(text='`datetime`', start_position=-4),
        Completion(text='`optimize`', start_position=-4),
        Completion(text='`optimizer_costs`', start_position=-4),
        Completion(text='`utc_time`', start_position=-4),
        Completion(text='`utc_timestamp`', start_position=-4),
        Completion(text='`current_time`', start_position=-4),
        Completion(text='`current_timestamp`', start_position=-4),
        Completion(text='`localtime`', start_position=-4),
        Completion(text='`localtimestamp`', start_position=-4),
        Completion(text='`password_lock_time`', start_position=-4),
    ]


def test_backticked_column_completion_component(completer, complete_event):
    text = 'select `com'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        # todo it would be nicer if "comment" sorted to the top because it is a column name,
        #      and because it is a reserved word
        Completion(text='`commit`', start_position=-4),
        Completion(text='`comment`', start_position=-4),
        Completion(text='`compact`', start_position=-4),
        Completion(text='`compress`', start_position=-4),
        Completion(text='`committed`', start_position=-4),
        Completion(text='`component`', start_position=-4),
        Completion(text='`completion`', start_position=-4),
        Completion(text='`compressed`', start_position=-4),
        Completion(text='`compression`', start_position=-4),
        Completion(text='`column`', start_position=-4),
        Completion(text='`column_format`', start_position=-4),
        Completion(text='`column_name`', start_position=-4),
        Completion(text='`columns`', start_position=-4),
        Completion(text='`second_microsecond`', start_position=-4),
        Completion(text='`uncommitted`', start_position=-4),
    ]


def test_backticked_column_completion_two_character(completer, complete_event):
    text = 'select `f'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    expected = [
        # todo it would be nicer if the column name "first_name" sorted to the top
        Completion(text='`for`', start_position=-2),
        Completion(text='`from`', start_position=-2),
        Completion(text='`fast`', start_position=-2),
        Completion(text='`file`', start_position=-2),
        Completion(text='`full`', start_position=-2),
        Completion(text='`floor`', start_position=-2),
        Completion(text='`false`', start_position=-2),
        Completion(text='`field`', start_position=-2),
        Completion(text='`fixed`', start_position=-2),
        Completion(text='`float`', start_position=-2),
        Completion(text='`fetch`', start_position=-2),
        Completion(text='`files`', start_position=-2),
        Completion(text='`first`', start_position=-2),
        Completion(text='`flush`', start_position=-2),
        Completion(text='`force`', start_position=-2),
        Completion(text='`found`', start_position=-2),
        Completion(text='`format`', start_position=-2),
        Completion(text='`float4`', start_position=-2),
        Completion(text='`float8`', start_position=-2),
        Completion(text='`factor`', start_position=-2),
        Completion(text='`faults`', start_position=-2),
        Completion(text='`fields`', start_position=-2),
        Completion(text='`filter`', start_position=-2),
        Completion(text='`finish`', start_position=-2),
        Completion(text='`follows`', start_position=-2),
        Completion(text='`foreign`', start_position=-2),
        Completion(text='`fulltext`', start_position=-2),
        Completion(text='`function`', start_position=-2),
        Completion(text='`from_days`', start_position=-2),
        Completion(text='`file_name`', start_position=-2),
        Completion(text='`following`', start_position=-2),
        Completion(text='`first_name`', start_position=-2),
        Completion(text='`found_rows`', start_position=-2),
        Completion(text='`find_in_set`', start_position=-2),
        Completion(text='`first_value`', start_position=-2),
        Completion(text='`from_base64`', start_position=-2),
        Completion(text='`from_vector`', start_position=-2),
        Completion(text='`file_format`', start_position=-2),
        Completion(text='`file_prefix`', start_position=-2),
        Completion(text='`foreign key`', start_position=-2),
        Completion(text='`format_bytes`', start_position=-2),
        Completion(text='`file_pattern`', start_position=-2),
        Completion(text='`from_unixtime`', start_position=-2),
        Completion(text='`file_block_size`', start_position=-2),
        Completion(text='`format_pico_time`', start_position=-2),
        Completion(text='`failed_login_attempts`', start_position=-2),
        Completion(text='`left join`', start_position=-2),
        Completion(text='`after`', start_position=-2),
        Completion(text='`before`', start_position=-2),
        Completion(text='`default`', start_position=-2),
        Completion(text='`default_auth`', start_position=-2),
        Completion(text='`definer`', start_position=-2),
        Completion(text='`definition`', start_position=-2),
        Completion(text='`enforced`', start_position=-2),
        Completion(text='`if`', start_position=-2),
        Completion(text='`infile`', start_position=-2),
        Completion(text='`left`', start_position=-2),
        Completion(text='`logfile`', start_position=-2),
        Completion(text='`of`', start_position=-2),
        Completion(text='`off`', start_position=-2),
        Completion(text='`offset`', start_position=-2),
        Completion(text='`outfile`', start_position=-2),
        Completion(text='`profile`', start_position=-2),
        Completion(text='`profiles`', start_position=-2),
        Completion(text='`reference`', start_position=-2),
        Completion(text='`references`', start_position=-2),
    ]

    if pygments_below("2.20"):
        for newer in [
            Completion(text='`file_format`', start_position=-2),
            Completion(text='`file_name`', start_position=-2),
            Completion(text='`file_pattern`', start_position=-2),
            Completion(text='`file_prefix`', start_position=-2),
            Completion(text='`files`', start_position=-2),
            Completion(text='`from_vector`', start_position=-2),
        ]:
            expected.remove(newer)

    assert result == expected


def test_backticked_column_completion_three_character(completer, complete_event):
    text = 'select `fi'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    expected = [
        # todo it would be nicer if the column name "first_name" sorted to the top
        Completion(text='`file`', start_position=-3),
        Completion(text='`field`', start_position=-3),
        Completion(text='`fixed`', start_position=-3),
        Completion(text='`files`', start_position=-3),
        Completion(text='`first`', start_position=-3),
        Completion(text='`fields`', start_position=-3),
        Completion(text='`filter`', start_position=-3),
        Completion(text='`finish`', start_position=-3),
        Completion(text='`file_name`', start_position=-3),
        Completion(text='`first_name`', start_position=-3),
        Completion(text='`find_in_set`', start_position=-3),
        Completion(text='`first_value`', start_position=-3),
        Completion(text='`file_format`', start_position=-3),
        Completion(text='`file_prefix`', start_position=-3),
        Completion(text='`file_pattern`', start_position=-3),
        Completion(text='`file_block_size`', start_position=-3),
        Completion(text='`definer`', start_position=-3),
        Completion(text='`definition`', start_position=-3),
        Completion(text='`failed_login_attempts`', start_position=-3),
        Completion(text='`foreign`', start_position=-3),
        Completion(text='`infile`', start_position=-3),
        Completion(text='`logfile`', start_position=-3),
        Completion(text='`outfile`', start_position=-3),
        Completion(text='`profile`', start_position=-3),
        Completion(text='`profiles`', start_position=-3),
        Completion(text='`foreign key`', start_position=-3),
    ]

    if pygments_below("2.20"):
        for newer in [
            Completion(text='`files`', start_position=-3),
            Completion(text='`file_name`', start_position=-3),
            Completion(text='`file_format`', start_position=-3),
            Completion(text='`file_pattern`', start_position=-3),
            Completion(text='`file_prefix`', start_position=-3),
        ]:
            expected.remove(newer)

    assert result == expected


def test_backticked_column_completion_four_character(completer, complete_event):
    text = 'select `fir'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        # todo it would be nicer if the column name "first_name" sorted to the top
        Completion(text='`first`', start_position=-4),
        Completion(text='`first_name`', start_position=-4),
        Completion(text='`first_value`', start_position=-4),
        Completion(text='`definer`', start_position=-4),
        Completion(text='`filter`', start_position=-4),
    ]


def test_backticked_table_completion_required(completer, complete_event):
    text = 'select ABC from `rév'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text='`réveillé`', start_position=-4),
    ]


def test_backticked_table_completion_not_required(completer, complete_event):
    text = 'select * from `t'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == [
        Completion(text='`test`', start_position=-2),
        Completion(text='`test 2`', start_position=-2),
        Completion(text='`time_zone`', start_position=-2),
        Completion(text='`time_zone_name`', start_position=-2),
        Completion(text='`time_zone_transition`', start_position=-2),
        Completion(text='`time_zone_leap_second`', start_position=-2),
        Completion(text='`time_zone_transition_type`', start_position=-2),
    ]


def test_string_no_completion_backtick(completer, complete_event):
    text = 'select * from "`t'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


def test_backticked_no_completion_spaces(completer, complete_event):
    text = 'select * from `nocomplete bar'
    position = len(text)
    result = list(completer.get_completions(Document(text=text, cursor_position=position), complete_event))
    assert result == []


@pytest.fixture
def spaced_completer(completer):
    tables = ['order details', 'order dates', 'a`b c', '`lead name', 'İl kodu']
    columns = ['unit price', 'unit package', 'from date', 'cost (usd), net']
    completer.extend_relations([(table,) for table in tables], kind='tables')
    completer.extend_columns([('orders', column) for column in columns] + [('users', 'unit plan')], kind='tables')
    completer.load_schema_metadata(
        schema='test 2',
        table_columns={'`order drafts`': ['*']},
        indexed_columns={},
        foreign_keys={},
        enum_values={},
        functions={},
        procedures={},
    )
    return completer


@pytest.mark.parametrize(
    ('before', 'name', 'after', 'expected'),
    [
        ('SELECT * FROM ', '`order d', '', ['`order dates`', '`order details`']),
        ('SELECT * FROM ', '`order ', '', ['`order dates`', '`order details`']),
        ('SELECT * FROM ', '`test ', '', ['`test 2`']),
        ('SELECT * FROM test.', '`order d', '', ['`order dates`', '`order details`']),
        ('SELECT * FROM test.', '`İl k', '', ['`İl kodu`']),
        ('SELECT * FROM `test 2`.', '`order d', '', ['`order drafts`']),
        ('select * from `test`. ', '`order d', '', ['`order dates`', '`order details`']),
        ('SELECT * FROM `test 2` \t.\t ', '`order d', '', ['`order drafts`']),
        ('SELECT o . ', '`unit p', ' FROM orders o', ['`unit price`', '`unit package`']),
        ('SELECT * FROM ', '`a``b ', '', ['`a``b c`']),
        ('SELECT * FROM ', '```lead n', '', ['```lead name`']),
        ('SELECT ', '`unit p', ' FROM `orders`', ['`unit price`', '`unit package`']),
        ('SELECT ', '`unit p', '` FROM orders', ['`unit price', '`unit package']),
        ('SELECT o.', '`unit p', ' FROM orders o', ['`unit price`', '`unit package`']),
        ('SELECT `o`.', '`unit pr', ' FROM orders o', ['`unit price`']),
        ("SELECT '`', ", '`unit pr', ' FROM orders', ['`unit price`']),
        ('SELECT 1; SELECT ', '`unit pr', ' FROM orders', ['`unit price`']),
        ('SELECT * FROM orders WHERE ', '`from d', '', ['`from date`']),
        ('SELECT ', '`cost (usd), n', ' FROM orders', ['`cost (usd), net`']),
    ],
)
def test_backticked_completion_with_spaces(
    spaced_completer,
    complete_event,
    before: str,
    name: str,
    after: str,
    expected: list[str],
) -> None:
    spaced_completer.completion_match_order = ('perfect',)
    text = before + name
    document = Document(text + after, cursor_position=len(text))
    result = list(spaced_completer.get_completions(document, complete_event))
    assert [(item.text, item.start_position) for item in result] == [(value, -len(name)) for value in expected]


@pytest.mark.parametrize('name', ['`order d', '`ORDER D'])
def test_backticked_completion_with_spaces_default_matching(spaced_completer, complete_event, name: str) -> None:
    result = list(spaced_completer.get_completions(Document(f'SELECT * FROM {name}'), complete_event))
    assert [item.text for item in result[:2]] == ['`order dates`', '`order details`']
    assert {item.start_position for item in result} == {-len(name)}


def test_backticked_completion_with_spaces_without_smart_completion(spaced_completer, complete_event) -> None:
    document = Document('SELECT * FROM `order d')
    result = list(spaced_completer.get_completions(document, complete_event, smart_completion=False))
    # Without smart completion, the names of all schemas match.
    expected = ['`order dates`', '`order details`', '`order drafts`']
    assert sorted((item.text, item.start_position) for item in result) == [(value, -8) for value in expected]


def test_backtick_in_string_with_spaces_no_completion(spaced_completer, complete_event) -> None:
    assert list(spaced_completer.get_completions(Document('SELECT * FROM "`order d'), complete_event)) == []


def test_backtick_in_path_keeps_last_word(completer, complete_event, monkeypatch) -> None:
    monkeypatch.setattr(completer, 'find_files', lambda word, *, sql_only=True: [(word + '.sql', 0)])
    result = list(completer.get_completions(Document(r'\o `my d'), complete_event))
    assert [(item.text, item.start_position) for item in result] == [('d.sql', -1)]


def test_unclosed_backtick_on_earlier_line_keeps_last_word(completer, complete_event) -> None:
    result = list(completer.get_completions(Document('-- `note\nSELECT first'), complete_event))
    assert ('first_name', -5) in [(item.text.strip('`'), item.start_position) for item in result]


# Foreign key completion tests
@pytest.fixture
def fk_completer():
    """SQLCompleter with tables and a FK relationship.

    Schema:
        orders (id, user_id, ordered_date, status)  FK: user_id -> users.id
        users  (id, email, first_name)
        tags   (id, name)                           no FK
    """
    from mycli.packages.completion import sql_completer

    comp = sql_completer.SQLCompleter(smart_completion=True)

    tables = [("orders",), ("users",), ("tags",)]
    columns = [
        ("orders", "id"),
        ("orders", "user_id"),
        ("orders", "ordered_date"),
        ("orders", "status"),
        ("users", "id"),
        ("users", "email"),
        ("users", "first_name"),
        ("tags", "id"),
        ("tags", "name"),
    ]
    fk_data = [("orders", "user_id", "users", "id")]

    comp.extend_schemata("test")
    comp.extend_database_names(["test"])
    comp.set_dbname("test")
    comp.extend_relations(tables, kind="tables")
    comp.extend_columns(columns, kind="tables")
    comp.extend_foreign_keys(fk_data)
    comp.extend_special_commands(special_command_snippets())

    return comp


def test_extend_foreign_keys_stores_relation(fk_completer):
    relations = fk_completer.dbmetadata["foreign_keys"]["test"]["relations"]
    assert ("orders", "user_id", "users", "id") in relations


def test_extend_foreign_keys_stores_bidirectional_table_map(fk_completer):
    tables_map = fk_completer.dbmetadata["foreign_keys"]["test"]["tables"]
    assert "users" in tables_map["orders"]
    assert "orders" in tables_map["users"]


def test_extend_foreign_keys_unrelated_table_absent_from_map(fk_completer):
    tables_map = fk_completer.dbmetadata["foreign_keys"]["test"]["tables"]
    assert "tags" not in tables_map


def test_fk_join_conditions_with_aliases(fk_completer):
    conditions = fk_completer._fk_join_conditions([(None, "orders", "o"), (None, "users", "u")])
    assert conditions == ["o.user_id = u.id"]


def test_fk_join_conditions_without_aliases(fk_completer):
    conditions = fk_completer._fk_join_conditions([(None, "orders", None), (None, "users", None)])
    assert conditions == ["orders.user_id = users.id"]


def test_fk_join_conditions_single_table_yields_nothing(fk_completer):
    conditions = fk_completer._fk_join_conditions([(None, "orders", "o")])
    assert conditions == []


def test_fk_join_conditions_unrelated_tables_yields_nothing(fk_completer):
    conditions = fk_completer._fk_join_conditions([(None, "orders", "o"), (None, "tags", "t")])
    assert conditions == []


def test_join_suggests_fk_table_before_unrelated(fk_completer, complete_event):
    text = "SELECT * FROM orders JOIN "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert "users" in result
    assert "tags" in result
    assert result.index("users") < result.index("tags")


def test_join_fk_lookup_is_bidirectional(fk_completer, complete_event):
    text = "SELECT * FROM users JOIN "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert "orders" in result
    assert "tags" in result
    assert result.index("orders") < result.index("tags")


def test_join_unrelated_table_still_suggests_all_tables(fk_completer, complete_event):
    text = "SELECT * FROM tags JOIN "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert "orders" in result
    assert "users" in result


def test_on_suggests_fk_condition_with_aliases(fk_completer, complete_event):
    text = "SELECT * FROM orders o JOIN users u ON "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert "o.user_id = u.id" in result


def test_on_suggests_fk_condition_without_aliases(fk_completer, complete_event):
    text = "SELECT * FROM orders JOIN users ON "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert "orders.user_id = users.id" in result


def test_on_fk_condition_appears_before_aliases(fk_completer, complete_event):
    text = "SELECT * FROM orders o JOIN users u ON "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert result.index("o.user_id = u.id") < result.index("o")


def test_on_no_fk_condition_for_unrelated_join(fk_completer, complete_event):
    text = "SELECT * FROM orders o JOIN tags t ON "
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert not any("=" in r for r in result)
    assert "o" in result
    assert "t" in result


def test_on_partial_text_filters_fk_condition(fk_completer, complete_event):
    text = "SELECT * FROM orders JOIN users ON ord"
    result = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    assert "orders.user_id = users.id" in result


def test_fk_reserved_column_names_are_escaped():
    """FK columns that are reserved words or need quoting must be backtick-escaped."""
    from mycli.packages.completion import sql_completer

    comp = sql_completer.SQLCompleter(smart_completion=True)
    comp.extend_schemata("test")
    comp.set_dbname("test")
    comp.extend_foreign_keys([("orders", "order", "users", "select")])

    relations = comp.dbmetadata["foreign_keys"]["test"]["relations"]
    assert ("orders", "`order`", "users", "`select`") in relations

    conditions = comp._fk_join_conditions([(None, "orders", "o"), (None, "users", "u")])
    assert conditions == ["o.`order` = u.`select`"]


def test_fk_conditions_ignore_cross_schema_tables(fk_completer):
    """Tables qualified with a foreign schema are excluded from FK condition generation."""
    tables = [("other_db", "orders", "o"), (None, "users", "u")]
    conditions = fk_completer._fk_join_conditions(tables)
    assert conditions == []


def test_join_priority_ignores_cross_schema_table(fk_completer, complete_event):
    """Schema-qualified tables in FROM do not trigger FK priority using current-db metadata."""
    text = "SELECT * FROM other_db.orders JOIN "
    result_cross_schema = [c.text for c in fk_completer.get_completions(Document(text=text, cursor_position=len(text)), complete_event)]
    # A table with no FK relationships at all should give the same ordering,
    # confirming that no FK priority was applied for the cross-schema table.
    text_no_fk = "SELECT * FROM tags JOIN "
    result_no_fk = [
        c.text for c in fk_completer.get_completions(Document(text=text_no_fk, cursor_position=len(text_no_fk)), complete_event)
    ]
    assert result_cross_schema == result_no_fk
