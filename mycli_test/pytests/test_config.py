# type: ignore

"""Unit tests for the mycli.config module."""

from io import BytesIO, StringIO, TextIOWrapper
import logging
import os
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

from configobj import ConfigObjError
import pytest

from mycli import config as config_module
from mycli.config import (
    LimitedQuotePreservingConfigObj,
    TripleQuotedConfigValue,
    _remove_pad,
    create_default_config,
    get_mylogin_cnf_path,
    log,
    open_mylogin_cnf,
    read_and_decrypt_mylogin_cnf,
    read_config_file,
    read_config_files,
    str_to_bool,
    strip_matching_quotes,
    write_default_config,
)
from mycli_test.utils import TEMPFILE_PREFIX

LOGIN_PATH_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), "../mylogin.cnf"))


def open_bmylogin_cnf(name):
    """Open contents of *name* in a BytesIO buffer."""
    with open(name, "rb") as f:
        buf = BytesIO()
        buf.write(f.read())
    return buf


def test_read_mylogin_cnf():
    """Tests that a login path file can be read and decrypted."""
    mylogin_cnf = open_mylogin_cnf(LOGIN_PATH_FILE)

    assert isinstance(mylogin_cnf, TextIOWrapper)

    contents = mylogin_cnf.read()
    for word in ("[test]", "user", "password", "host", "port"):
        assert word in contents


def test_decrypt_blank_mylogin_cnf():
    """Test that a blank login path file is handled correctly."""
    mylogin_cnf = read_and_decrypt_mylogin_cnf(BytesIO())
    assert mylogin_cnf is None


def test_corrupted_login_key():
    """Test that a corrupted login path key is handled correctly."""
    buf = open_bmylogin_cnf(LOGIN_PATH_FILE)

    # Skip past the unused bytes
    buf.seek(4)

    # Write null bytes over half the login key
    buf.write(b"\0\0\0\0\0\0\0\0\0\0")

    buf.seek(0)
    mylogin_cnf = read_and_decrypt_mylogin_cnf(buf)

    assert mylogin_cnf is None


def test_corrupted_pad():
    """Tests that a login path file with a corrupted pad is partially read."""
    buf = open_bmylogin_cnf(LOGIN_PATH_FILE)

    # Skip past the login key
    buf.seek(24)

    # Skip option group
    len_buf = buf.read(4)
    (cipher_len,) = struct.unpack("<i", len_buf)
    buf.read(cipher_len)

    # Corrupt the pad for the user line
    len_buf = buf.read(4)
    (cipher_len,) = struct.unpack("<i", len_buf)
    buf.read(cipher_len - 1)
    buf.write(b"\0")

    buf.seek(0)
    mylogin_cnf = TextIOWrapper(read_and_decrypt_mylogin_cnf(buf))
    contents = mylogin_cnf.read()
    for word in ("[test]", "password", "host", "port"):
        assert word in contents
    assert "user" not in contents


def test_get_mylogin_cnf_path(monkeypatch):
    """Tests that the path for .mylogin.cnf is detected."""
    monkeypatch.delenv('MYSQL_TEST_LOGIN_FILE', raising=False)
    is_windows = sys.platform == "win32"

    login_cnf_path = get_mylogin_cnf_path()

    if login_cnf_path is not None:
        assert login_cnf_path.endswith(".mylogin.cnf")

        if is_windows is True:
            assert "MySQL" in login_cnf_path
        else:
            home_dir = os.path.expanduser("~")
            assert login_cnf_path.startswith(home_dir)


def test_alternate_get_mylogin_cnf_path(monkeypatch):
    """Tests that the alternate path for .mylogin.cnf is detected."""

    with NamedTemporaryFile(prefix=TEMPFILE_PREFIX, mode='w', delete=False) as login_file:
        monkeypatch.setenv('MYSQL_TEST_LOGIN_FILE', login_file.name)
        login_cnf_path = get_mylogin_cnf_path()

    try:
        assert login_file.name == login_cnf_path
    except AssertionError as e:
        assert AssertionError(e)
    finally:
        if os.path.exists(login_file.name):
            os.remove(login_file.name)


def test_str_to_bool():
    """Tests that str_to_bool function converts values correctly."""

    assert str_to_bool(False) is False
    assert str_to_bool(True) is True
    assert str_to_bool("False") is False
    assert str_to_bool("True") is True
    assert str_to_bool("TRUE") is True
    assert str_to_bool("1") is True
    assert str_to_bool("0") is False
    assert str_to_bool("on") is True
    assert str_to_bool("off") is False
    assert str_to_bool("off") is False

    with pytest.raises(ValueError):
        str_to_bool("foo")

    with pytest.raises(TypeError):
        str_to_bool(None)


def test_read_config_file_list_values_default():
    """Test that reading a config file uses list_values by default."""

    f = StringIO("[main]\nweather='cloudy with a chance of meatballs'\n")
    config = read_config_file(f)

    assert config["main"]["weather"] == "cloudy with a chance of meatballs"


def test_read_config_file_list_values_off():
    """Test that you can disable list_values when reading a config file."""

    f = StringIO("[main]\nweather='cloudy with a chance of meatballs'\n")
    config = read_config_file(f, list_values=False)

    assert config["main"]["weather"] == "'cloudy with a chance of meatballs'"


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
@pytest.mark.parametrize(
    'query',
    [
        'SET @first = 1,  @second = 2',
        "SET @message = CONCAT('hello', ', world')",
        '''SET @first = 'a,b', @second = "c,d"''',
    ],
)
def test_init_commands_preserve_unquoted_sql(section: str, query: str) -> None:
    config = read_config_file(StringIO(f'[{section}]\nstartup = {query}\n'), raise_errors=True)

    assert config is not None
    assert config[section]['startup'] == query


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
@pytest.mark.parametrize('quote', ['"', "'", '"""', "'''"])
def test_init_commands_preserve_config_quote_semantics(section: str, quote: str) -> None:
    query = 'SET @first = 1, @second = 2'
    config = read_config_file(StringIO(f'[{section}]\nstartup = {quote}{query}{quote}\n'), raise_errors=True)

    assert config is not None
    assert config[section]['startup'] == query


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
def test_init_commands_preserve_multiline_sql(section: str) -> None:
    query = "SET @first = 1,\n    @second = 'a,b'"
    config = read_config_file(StringIO(f'[{section}]\nstartup = """{query}"""\n'), raise_errors=True)

    assert config is not None
    assert config[section]['startup'] == query


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
def test_init_commands_strip_trailing_config_comment(section: str) -> None:
    query = 'SET @first = 1, @second = 2'
    config = read_config_file(StringIO(f'[{section}]\nstartup = {query} # Startup settings.\n'), raise_errors=True)

    assert config is not None
    assert config[section]['startup'] == query


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
def test_init_commands_accept_spaced_quoted_section_name(section: str) -> None:
    query = 'SET @first = 1, @second = 2'
    config = read_config_file(StringIO(f'[ "{section}" ]\nstartup = {query}\n'), raise_errors=True)

    assert config is not None
    assert config[section]['startup'] == query


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
def test_init_commands_do_not_change_following_section_lists(section: str) -> None:
    config = read_config_file(
        StringIO(f'[{section}]\nstartup = SET @first = 1, @second = 2\n[main]\nitems = a, b\n'),
        raise_errors=True,
    )

    assert config is not None
    assert config['main']['items'] == ['a', 'b']


@pytest.mark.parametrize(
    'dsn',
    [
        'mysql://user:pass,word@localhost:3306/db',
        'mysql://user@localhost/db?ssl_cipher=AES128-SHA,AES256-SHA',
    ],
)
@pytest.mark.parametrize('line', ['prod = {}', 'prod = {} # A comment.', 'prod = "{}"'])
def test_dsn_aliases_preserve_commas(dsn: str, line: str) -> None:
    config = read_config_file(
        StringIO(f'[alias_dsn]\n{line.format(dsn)}\n[main]\nitems = a, b\n'),
        raise_errors=True,
    )

    assert config is not None
    assert config['alias_dsn']['prod'] == dsn
    assert config['main']['items'] == ['a', 'b']


@pytest.mark.parametrize('section', ['init-commands', 'alias_dsn.init-commands'])
def test_nested_init_command_section_keeps_list_parsing(section: str) -> None:
    config = read_config_file(StringIO(f'[main]\n[[{section}]]\nitems = a, b\n'), raise_errors=True)

    assert config is not None
    assert config['main'][section]['items'] == ['a', 'b']


def test_quote_preserving_config_retains_quotes_and_quotes_multiline_values() -> None:
    config = read_config_file(StringIO('[main]\nquoted = "value"\n'), preserve_quotes=True)

    assert isinstance(config, LimitedQuotePreservingConfigObj)
    assert config['main']['quoted'] == '"value"'
    assert config._quote('one line') == 'one line'
    assert config._quote('first line\nsecond line') == "'''first line\nsecond line'''"


@pytest.mark.parametrize('quote', ['"""', "'''"])
@pytest.mark.parametrize('value', ["SELECT 1, '#tag', 2", "SELECT 1,\n'#tag'"])
def test_quote_preserving_config_retains_triple_quoted_values(quote: str, value: str) -> None:
    text = f'[favorite_queries]\nq = {quote}{value}{quote}\n'
    config = read_config_file(StringIO(text), preserve_quotes=True)
    assert isinstance(config, LimitedQuotePreservingConfigObj)
    output = BytesIO()
    config.write(output)
    assert output.getvalue().decode('utf-8') == text


@pytest.mark.parametrize('value', ['"a", b', '"a", b # comment', '"a" b', '"a'])
def test_quote_preserving_config_retains_values_which_need_list_parsing(value: str) -> None:
    text = f'[main]\nitems = {value}\nlast = yes\n'
    config = read_config_file(StringIO(text), preserve_quotes=True)
    assert config is not None
    output = BytesIO()
    config.write(output)
    assert output.getvalue().decode('utf-8') == text


def test_quote_preserving_config_retains_quoted_names() -> None:
    text = '["alias_dsn"]\n"prod" = mysql://prod/db\n\'a=b\' = mysql://a/db\n[x] = mysql://x/db\n'
    config = read_config_file(StringIO(text), preserve_quotes=True)
    assert config is not None
    assert list(config['alias_dsn']) == ['prod', 'a=b', '[x]']

    config['alias_dsn']['prod'] = 'mysql://new/db'
    output = BytesIO()
    config.write(output)
    assert output.getvalue().decode('utf-8') == text.replace('mysql://prod/db', 'mysql://new/db')


@pytest.mark.parametrize(
    'name',
    ['a=b', '=', '#1', '[x]', "'q'", '"q"', "'half", '"half', 'a"=b', "a'=b", 'top 10', ' padded ', '', 'a#b', "it's", 'é'],
)
def test_quote_preserving_config_quotes_new_names_if_needed(name: str) -> None:
    config = read_config_file(StringIO('[alias_dsn]\n'), preserve_quotes=True)
    assert config is not None
    config['alias_dsn'][name] = 'mysql://[::1]'
    output = BytesIO()

    config.write(output)

    reloaded = read_config_file(StringIO(output.getvalue().decode('utf-8')), raise_errors=True)
    assert reloaded is not None
    assert dict(reloaded['alias_dsn']) == {name: 'mysql://[::1]'}


@pytest.mark.parametrize('name', ['two\nlines', '\'="='])
def test_quote_preserving_config_refuses_names_which_cannot_be_read_back(name: str) -> None:
    config = read_config_file(StringIO('[alias_dsn]\n'), preserve_quotes=True)
    assert config is not None
    config['alias_dsn'][name] = 'mysql://prod/db'

    with pytest.raises(OSError, match='cannot be saved'):
        config.write(BytesIO())


def test_quote_preserving_config_quotes_new_marked_value() -> None:
    config = read_config_file(StringIO('[favorite_queries]\n'), preserve_quotes=True)
    assert config is not None
    query = "SELECT 1, '#tag', 2"
    config['favorite_queries']['q'] = TripleQuotedConfigValue(query)
    output = BytesIO()

    config.write(output)

    text = output.getvalue().decode('utf-8')
    assert text == f"[favorite_queries]\nq = '''{query}'''\n"
    reloaded = read_config_file(StringIO(text), raise_errors=True)
    assert reloaded is not None
    assert reloaded['favorite_queries']['q'] == query


@pytest.mark.parametrize('section', ['favorite_queries', 'alias_dsn', 'init-commands'])
def test_read_config_file_preserves_unquoted_sql_with_both_triple_quotes(section: str) -> None:
    query = 'SELECT \'\'\'a\'\'\', """b"""'
    config = read_config_file(StringIO(f'[{section}]\nq = {query}\n'), raise_errors=True)

    assert config is not None
    assert config[section]['q'] == query


def test_read_config_file_preserves_both_triple_quotes_with_comments_equals_and_quoted_key() -> None:
    query = 'SELECT \'\'\'a\'\'\' = """b"""'
    text = f'[favorite_queries]\n# before\n"my=key" = {query} # note\n# after\n'
    config = read_config_file(StringIO(text), raise_errors=True)

    assert config is not None
    assert config['favorite_queries']['my=key'] == query

    preserved = read_config_file(StringIO(text), preserve_quotes=True)
    assert preserved is not None
    assert preserved['favorite_queries']['my=key'] == query
    assert preserved['favorite_queries'].inline_comments['my=key'] == '# note'


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('favorite_queries = myquery\n[favorite_queries]\nq = SELECT \'\'\'x\'\'\', """y"""\n', 'myquery'),
        ('favorite_queries = a, b\n[favorite_queries]\na = SELECT \'\'\'x\'\'\', """y"""\n', ['a', 'b']),
    ],
)
def test_read_config_file_ignores_colliding_top_level_key_with_both_triple_quotes(text: str, expected: str | list[str]) -> None:
    config = read_config_file(StringIO(text))

    assert config is not None
    assert config['favorite_queries'] == expected


def test_read_config_file_preserves_both_triple_quotes_on_partial_recovery() -> None:
    query = 'SELECT \'\'\'a\'\'\', """b"""'
    text = f'[favorite_queries]\nvalid = {query}\nbroken = """unterminated\n'
    config = read_config_file(StringIO(text))

    assert config is not None
    assert config['favorite_queries'] == {'valid': query}


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('[favorite_queries]\nq = SELECT 1\nq = SELECT \'\'\'c\'\'\', """d"""\n', 'SELECT 1'),
        ('[favorite_queries]\nq = "SELECT 1"\nq = SELECT \'\'\'c\'\'\', """d"""\n', 'SELECT 1'),
        ('[favorite_queries]\nq = \'\'\'SELECT 1\'\'\'\nq = SELECT \'\'\'c\'\'\', """d"""\n', 'SELECT 1'),
        ('[favorite_queries]\nq = SELECT \'\'\'a\'\'\', """b"""\nq = SELECT \'\'\'c\'\'\', """d"""\n', 'SELECT \'\'\'a\'\'\', """b"""'),
        ('[favorite_queries]\nq = SELECT 1\n[favorite_queries]\nq = SELECT \'\'\'c\'\'\', """d"""\n', 'SELECT 1'),
    ],
)
def test_read_config_file_duplicate_keeps_first_value_with_both_triple_quotes(text: str, expected: str) -> None:
    config = read_config_file(StringIO(text))

    assert config is not None
    assert config['favorite_queries']['q'] == expected


def test_nested_init_commands_section_not_treated_as_sql_stanza_with_both_triple_quotes() -> None:
    text = '[main]\n[[init-commands]]\nitems = a, b\n'
    config = read_config_file(StringIO(text), raise_errors=True)
    assert config is not None
    assert config['main']['init-commands']['items'] == ['a', 'b']

    quoted_nested = '[main]\n[[init-commands]]\nq = SELECT \'\'\'a\'\'\', """b"""\n'
    config2 = read_config_file(StringIO(quoted_nested), raise_errors=True)
    assert config2 is not None
    assert isinstance(config2['main']['init-commands']['q'], list)


def test_quote_preserving_config_round_trips_single_line_sql_with_both_triple_quotes() -> None:
    query = 'SELECT \'\'\'a\'\'\' = """b"""'
    config = read_config_file(StringIO('[favorite_queries]\n'), preserve_quotes=True)
    assert config is not None
    config['favorite_queries']['q'] = TripleQuotedConfigValue(query)
    output = BytesIO()

    config.write(output)

    text = output.getvalue().decode('utf-8')
    assert text == f'[favorite_queries]\nq = {query}\n'

    reloaded = read_config_file(StringIO(text), raise_errors=True)
    assert reloaded is not None
    assert reloaded['favorite_queries']['q'] == query

    preserved = read_config_file(StringIO(text), preserve_quotes=True)
    assert preserved is not None
    assert preserved['favorite_queries']['q'] == query


def test_favorite_queries_save_get_reload_with_both_triple_quotes(tmp_path) -> None:
    from mycli.packages.special_commands.favorite_queries import FavoriteQueries

    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    query = 'SELECT \'\'\'a\'\'\', """b"""'

    in_memory = read_config_file(str(config_file), raise_errors=True)
    assert in_memory is not None
    favorites = FavoriteQueries(in_memory, str(config_file))
    favorites.save('both', f'  {query};  ')

    assert favorites.get('both') == query
    favorites.reload()
    assert favorites.get('both') == query


@pytest.mark.parametrize(
    'query',
    [
        'SELECT \'\'\'a\'\'\'\nWHERE x = """b"""',
        'SELECT \'\'\'a\'\'\'\rWHERE x = """b"""',
        'SELECT \'\'\'a\'\'\'\x0b"""b"""',
        'SELECT \'\'\'a\'\'\'\x0c"""b"""',
        'SELECT \'\'\'a\'\'\'\x1c"""b"""',
        'SELECT \'\'\'a\'\'\'\x1d"""b"""',
        'SELECT \'\'\'a\'\'\'\x1e"""b"""',
        'SELECT \'\'\'a\'\'\'\x85"""b"""',
        'SELECT \'\'\'a\'\'\'\u2028"""b"""',
        'SELECT \'\'\'a\'\'\'\u2029"""b"""',
        'SELECT \'\'\'a\'\'\', """b""" # hash',
        'SELECT \'\'\'a\'\'\', # """b"""',
        '\'a\' \'\'\'b\'\'\' """c"""',
        '\'\'\'a\'\'\' """b"""',
        '"""a""" \'\'\'b\'\'\'',
        ' SELECT \'\'\'a\'\'\', """b"""',
        'SELECT \'\'\'a\'\'\', """b""" ',
    ],
)
def test_quote_preserving_config_rejects_unsafe_values_with_both_triple_quotes(query: str) -> None:
    config = read_config_file(StringIO('[favorite_queries]\n'), preserve_quotes=True)
    assert config is not None
    config['favorite_queries']['q'] = TripleQuotedConfigValue(query)

    with pytest.raises(ConfigObjError, match='cannot be safely quoted'):
        config.write(BytesIO())


def test_read_config_files_merges_files_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = config_module.ConfigObj({'main': {'default': 'yes', 'color': 'default'}})
    first = config_module.ConfigObj({'main': {'color': 'blue'}})
    first.filename = '/tmp/first.cnf'
    second = config_module.ConfigObj({'main': {'color': 'green'}})
    second.filename = '/tmp/second.cnf'
    files = ['first.cnf', 'missing.cnf', 'second.cnf']
    create_calls: list[bool] = []
    read_calls: list[tuple[str, bool]] = []

    def create_default_config(list_values: bool = True) -> config_module.ConfigObj:
        create_calls.append(list_values)
        return defaults

    def read_config_file(path: str, list_values: bool = True) -> config_module.ConfigObj | None:
        read_calls.append((path, list_values))
        return {'first.cnf': first, 'missing.cnf': None, 'second.cnf': second}[path]

    monkeypatch.setattr(config_module, 'create_default_config', create_default_config)
    monkeypatch.setattr(config_module, 'read_config_file', read_config_file)

    config = read_config_files(files, list_values=False)

    assert files == ['first.cnf', 'missing.cnf', 'second.cnf']
    assert create_calls == [False]
    assert read_calls == [('first.cnf', False), ('missing.cnf', False), ('second.cnf', False)]
    assert config['main'] == {'default': 'yes', 'color': 'green'}
    assert config.filename == '/tmp/second.cnf'


def test_read_config_files_can_ignore_package_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_module,
        'create_default_config',
        lambda **_kwargs: pytest.fail('package defaults should not be read'),
    )

    config = read_config_files([], ignore_package_defaults=True)

    assert config == {}


def test_read_config_files_can_ignore_user_options(monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = config_module.ConfigObj({'main': {'default': 'yes'}})
    monkeypatch.setattr(config_module, 'create_default_config', lambda **_kwargs: defaults)
    monkeypatch.setattr(
        config_module,
        'read_config_file',
        lambda *_args, **_kwargs: pytest.fail('user options should not be read'),
    )

    config = read_config_files(['user.cnf'], ignore_user_options=True)

    assert config is defaults


def test_log_prints_to_stderr_when_root_logger(capsys) -> None:
    fake_logger = SimpleNamespace(parent=SimpleNamespace(name='root'), log=lambda level, message: None)

    log(fake_logger, logging.WARNING, 'root warning')

    assert capsys.readouterr().err == 'root warning\n'


def test_read_config_file_from_path_and_parse_error(tmp_path, caplog) -> None:
    valid_path = tmp_path / 'valid.cnf'
    valid_path.write_text('[main]\ncolor = blue\n', encoding='utf8')

    config = read_config_file(str(valid_path))
    assert config['main']['color'] == 'blue'

    invalid_path = tmp_path / 'invalid.cnf'
    invalid_path.write_text('[main\nfoo=bar\n', encoding='utf8')

    with caplog.at_level(logging.WARNING, logger='mycli.config'):
        parsed = read_config_file(str(invalid_path))
        assert parsed['foo'] == 'bar'
        assert "Unable to parse line 1 of config file" in caplog.text
        assert 'Using successfully parsed config values.' in caplog.text


def test_read_config_file_permission_error(monkeypatch, caplog) -> None:
    def raise_oserror(*_args, **_kwargs):
        raise OSError(13, 'denied', '/tmp/test.cnf')

    monkeypatch.setattr(config_module, 'SQLValuePreservingConfigObj', raise_oserror)

    with caplog.at_level(logging.WARNING, logger='mycli.config'):
        assert read_config_file('/tmp/test.cnf') is None
        assert "You don't have permission to read config file '/tmp/test.cnf'." in caplog.text


def test_read_config_file_can_raise_parse_errors(tmp_path) -> None:
    invalid_path = tmp_path / 'invalid.cnf'
    invalid_path.write_text('[main\nfoo=bar\n', encoding='utf8')

    with pytest.raises(ConfigObjError):
        read_config_file(str(invalid_path), raise_errors=True)


@pytest.mark.parametrize('value', ['"""unterminated', "'''closed''' trailing"])
def test_read_config_file_raises_for_invalid_multiline_value(value: str) -> None:
    contents = f'[favorite_queries]\nvalid = SELECT 1\nbroken = {value}\n'

    with pytest.raises(ConfigObjError) as exc_info:
        read_config_file(StringIO(contents), raise_errors=True)

    assert exc_info.value.line_number == 3
    assert exc_info.value.config['favorite_queries']['valid'] == 'SELECT 1'


def test_read_config_file_recovers_from_invalid_multiline_value(caplog: pytest.LogCaptureFixture) -> None:
    contents = '[favorite_queries]\nvalid = SELECT 1\nbroken = """unterminated\n'

    with caplog.at_level(logging.WARNING, logger='mycli.config'):
        config = read_config_file(StringIO(contents))

    assert config is not None
    assert config['favorite_queries'] == {'valid': 'SELECT 1'}
    assert 'Unable to parse line 3' in caplog.text
    assert 'Using successfully parsed config values.' in caplog.text


def test_read_config_file_names_the_first_of_several_invalid_lines(caplog: pytest.LogCaptureFixture) -> None:
    contents = '[main]\nfirst\nsecond\nthird = yes\n'

    with caplog.at_level(logging.WARNING, logger='mycli.config'):
        config = read_config_file(StringIO(contents))

    assert config is not None
    assert config['main'] == {'third': 'yes'}
    assert 'Unable to parse line 2 of config file' in caplog.text


def test_read_config_file_never_returns_a_partial_config_for_writing(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[main]\nfirst\nsecond\nthird = yes\n', encoding='utf-8')

    with pytest.raises(OSError, match=r"Unable to parse line 2 of config file '.*myclirc', so it was not changed\."):
        read_config_file(str(config_file), preserve_quotes=True)


def test_read_config_file_can_raise_io_errors(monkeypatch) -> None:
    error = OSError(13, 'denied', '/tmp/test.cnf')

    def raise_oserror(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(config_module, 'SQLValuePreservingConfigObj', raise_oserror)

    with pytest.raises(OSError) as exc_info:
        read_config_file('/tmp/test.cnf', raise_errors=True)

    assert exc_info.value is error


def test_create_and_write_default_config(tmp_path) -> None:
    default_config = create_default_config()
    assert 'main' in default_config

    destination = tmp_path / 'myclirc'
    write_default_config(str(destination))
    written = destination.read_text(encoding='utf8')
    assert '[main]' in written

    destination.write_text('custom', encoding='utf8')
    write_default_config(str(destination))
    assert destination.read_text(encoding='utf8') == 'custom'

    write_default_config(str(destination), overwrite=True)
    assert '[main]' in destination.read_text(encoding='utf8')


def test_default_config_does_not_use_locale_encoding(tmp_path) -> None:
    # The packaged myclirc is UTF-8 with non-ASCII text, so opening it with the
    # locale encoding fails on non-UTF-8 locales such as cp932 (Japanese Windows).
    script = '\n'.join((
        'import sys',
        'from mycli.config import create_default_config, write_default_config',
        'create_default_config()',
        'write_default_config(sys.argv[1])',
    ))
    result = subprocess.run(
        [
            sys.executable,
            '-X',
            'warn_default_encoding',
            '-W',
            'error::EncodingWarning:mycli.config',
            '-c',
            script,
            str(tmp_path / 'myclirc'),
        ],
        capture_output=True,
        encoding='utf8',
        errors='replace',
    )
    assert result.returncode == 0, result.stderr
    assert '[main]' in (tmp_path / 'myclirc').read_text(encoding='utf8')


def test_get_mylogin_cnf_path_returns_none_for_missing_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv('MYSQL_TEST_LOGIN_FILE', str(tmp_path / 'missing.mylogin.cnf'))

    assert get_mylogin_cnf_path() is None


def test_open_mylogin_cnf_error_paths(monkeypatch, tmp_path, caplog) -> None:
    with caplog.at_level(logging.ERROR, logger='mycli.config'):
        assert open_mylogin_cnf(str(tmp_path / 'missing.mylogin.cnf')) is None
    assert 'Unable to open login path file.' in caplog.text

    caplog.clear()
    existing = tmp_path / 'present.mylogin.cnf'
    existing.write_bytes(b'not-used')
    monkeypatch.setattr(config_module, 'read_and_decrypt_mylogin_cnf', lambda f: None)

    with caplog.at_level(logging.ERROR, logger='mycli.config'):
        assert open_mylogin_cnf(str(existing)) is None
    assert 'Unable to read login path file.' in caplog.text


def test_read_and_decrypt_mylogin_cnf_error_branches(caplog) -> None:
    incomplete_key = BytesIO(struct.pack('i', 0) + b'a')
    with caplog.at_level(logging.ERROR, logger='mycli.config'):
        assert read_and_decrypt_mylogin_cnf(incomplete_key) is None
    assert 'Unable to generate login path AES key.' in caplog.text

    caplog.clear()
    no_payload = BytesIO(struct.pack('i', 0) + b'0123456789abcdefghij')
    with caplog.at_level(logging.ERROR, logger='mycli.config'):
        assert read_and_decrypt_mylogin_cnf(no_payload) is None
    assert 'No data successfully decrypted from login path file.' in caplog.text


def test_remove_pad_valid_and_invalid_cases(caplog) -> None:
    assert _remove_pad(b'hello\x03\x03\x03') == b'hello'

    with caplog.at_level(logging.WARNING, logger='mycli.config'):
        assert _remove_pad(b'') is False
        assert 'Unable to remove pad.' in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger='mycli.config'):
        assert _remove_pad(b'hello\x02\x03') is False
        assert 'Invalid pad found in login path file.' in caplog.text


def test_strip_quotes_with_matching_quotes():
    """Test that a string with matching quotes is unquoted."""

    s = "May the force be with you."
    assert s == strip_matching_quotes(f'"{s}"')
    assert s == strip_matching_quotes(f"'{s}'")


def test_strip_quotes_with_unmatching_quotes():
    """Test that a string with unmatching quotes is not unquoted."""

    s = "May the force be with you."
    assert '"' + s == strip_matching_quotes(f'"{s}')
    assert s + "'" == strip_matching_quotes(f"{s}'")


def test_strip_quotes_with_empty_string():
    """Test that an empty string is handled during unquoting."""

    assert "" == strip_matching_quotes("")


def test_strip_quotes_with_none():
    """Test that None is handled during unquoting."""

    assert None is strip_matching_quotes(None)


def test_strip_quotes_with_quotes():
    """Test that strings with quotes in them are handled during unquoting."""

    s1 = 'Darth Vader said, "Luke, I am your father."'
    assert s1 == strip_matching_quotes(s1)

    s2 = '"Darth Vader said, "Luke, I am your father.""'
    assert s2[1:-1] == strip_matching_quotes(s2)


@pytest.mark.parametrize(
    'query',
    [
        'SELECT \'\'\'a\'\'\', """b"""',
        'SELECT \'\'\'a\'\'\',\n    """b"""\nFROM t',
        'SELECT \'\'\'a\'\'\', """b""" -- # not a comment',
        '  SELECT \'\'\'a\'\'\', """b"""  ',
        'SELECT \'\'\'a\'\'\', \\"""b"""',
        'SELECT \'\'\'a\'\'\', """b"""\\',
        'SELECT \'\'\'a\'\'\', "b\\"',
        'SELECT \'\'\'a\'\'\', """"b""""\n"""c"""',
        'SELECT \'\'\'a\'\'\'\n[other_section]\n"""b"""',
    ],
)
def test_triple_quoted_values_with_both_delimiters_roundtrip(tmp_path, query: str) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['q'] = TripleQuotedConfigValue(query)
    writer.write()

    raw = config_file.read_text(encoding='utf-8')
    assert 'q = """' in raw
    assert '\\"""' in raw or '"""' not in query

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert reader['favorite_queries']['q'] == query

    # Re-reading with preserve_quotes and writing another key must preserve the escaped query.
    writer2 = read_config_file(str(config_file), preserve_quotes=True)
    assert writer2 is not None
    writer2['favorite_queries']['other'] = TripleQuotedConfigValue('SELECT 1')
    writer2.write()

    reader2 = read_config_file(str(config_file), raise_errors=True)
    assert reader2 is not None
    assert reader2['favorite_queries']['q'] == query
    assert reader2['favorite_queries']['other'] == 'SELECT 1'


def test_escaped_triple_single_quotes_and_inline_comment() -> None:
    content = (
        "[favorite_queries]\n"
        "single = '''SELECT \\'''a\\''', \"\"\"b\"\"\"''' # keep comment\n"
        "multi = '''SELECT\n"
        "  \\'''a\\''',\n"
        "  \"\"\"b\"\"\"''' # trailing comment\n"
    )
    config = read_config_file(StringIO(content), raise_errors=True)
    assert config is not None
    assert config['favorite_queries']['single'] == 'SELECT \'\'\'a\'\'\', """b"""'
    assert config['favorite_queries']['multi'] == 'SELECT\n  \'\'\'a\'\'\',\n  """b"""'


@pytest.mark.parametrize('section', ['favorite_queries', 'alias_dsn', 'init-commands'])
def test_unquoted_sql_with_both_triple_quotes_is_read(section: str) -> None:
    query = 'SELECT \'\'\'a\'\'\', """b"""'
    config = read_config_file(StringIO(f'[{section}]\nq = {query} # comment\n'), raise_errors=True)
    assert config is not None
    assert config[section]['q'] == query


def test_malformed_unescaped_triple_quote_raises() -> None:
    with pytest.raises(ConfigObjError):
        read_config_file(StringIO('[favorite_queries]\nq = """a""" trailing\n'), raise_errors=True)
    with pytest.raises(ConfigObjError):
        read_config_file(StringIO('[favorite_queries]\nq = """unterminated \\"""\n'), raise_errors=True)


def test_preserve_quotes_keeps_existing_escaped_single_triple_quotes_and_comments(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text(
        "[favorite_queries]\n"
        "single = '''SELECT \\'''a\\''', \"\"\"b\"\"\"''' # keep comment\n"
        "multi = '''SELECT\n"
        "  \\'''a\\''',\n"
        "  \"\"\"b\"\"\"''' # trailing comment\n",
        encoding='utf-8',
    )

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['added'] = TripleQuotedConfigValue('SELECT 1')
    writer.write()

    raw = config_file.read_text(encoding='utf-8')
    assert "single = '''SELECT \\'''a\\''', \"\"\"b\"\"\"'''# keep comment" in raw
    assert "  \"\"\"b\"\"\"'''# trailing comment" in raw

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert reader['favorite_queries']['single'] == 'SELECT \'\'\'a\'\'\', """b"""'
    assert reader['favorite_queries']['multi'] == 'SELECT\n  \'\'\'a\'\'\',\n  """b"""'
    assert reader['favorite_queries']['added'] == 'SELECT 1'


def test_preserve_quotes_saves_plain_multiline_value_with_both_delimiters(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[main]\n', encoding='utf-8')
    value = 'line1 \'\'\'a\'\'\'\nline2 """b"""'

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['main']['note'] = value
    writer.write()

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert reader['main']['note'] == value


def test_favorite_queries_save_roundtrip_with_both_delimiters(tmp_path) -> None:
    from mycli.packages.special_commands.favorite_queries import FavoriteQueries

    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    queries = {
        'one_line': 'SELECT \'\'\'a\'\'\', """b"""',
        'multi_line': 'SELECT \'\'\'a\'\'\',\n  """b"""\nFROM t',
    }
    config = read_config_file(str(config_file), raise_errors=True)
    assert config is not None
    favorites = FavoriteQueries(config, str(config_file))
    for name, query in queries.items():
        favorites.save(name, query)

    reloaded = read_config_file(str(config_file), raise_errors=True)
    assert reloaded is not None
    reloaded_favorites = FavoriteQueries(reloaded, str(config_file))
    for name, query in queries.items():
        assert reloaded_favorites.get(name) == query


def test_malformed_unescaped_single_triple_quote_raises() -> None:
    with pytest.raises(ConfigObjError):
        read_config_file(StringIO("[favorite_queries]\nq = '''a''' trailing\n"), raise_errors=True)
    with pytest.raises(ConfigObjError):
        read_config_file(StringIO("[favorite_queries]\nq = '''unterminated \\'''\n"), raise_errors=True)
