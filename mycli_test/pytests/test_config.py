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


def test_escaped_triple_double_quotes_and_inline_comment() -> None:
    content = (
        '[favorite_queries]\n'
        'single = """SELECT \'\'\'a\'\'\', \\"""b\\"""""" # keep comment\n'
        'multi = """SELECT\n'
        '  \'\'\'a\'\'\',\n'
        '  \\"""b\\"""""" # trailing comment\n'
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
        read_config_file(StringIO('[favorite_queries]\nq = """unterminated \\""" still open\n'), raise_errors=True)


def test_preserve_quotes_keeps_existing_escaped_double_triple_quotes_and_comments(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text(
        '[favorite_queries]\n'
        'single = """SELECT \'\'\'a\'\'\', \\"""b\\"""""" # keep comment\n'
        'multi = """SELECT\n'
        '  \'\'\'a\'\'\',\n'
        '  \\"""b\\"""""" # trailing comment\n',
        encoding='utf-8',
    )

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['added'] = TripleQuotedConfigValue('SELECT 1')
    writer.write()

    raw = config_file.read_text(encoding='utf-8')
    assert 'single = """SELECT \'\'\'a\'\'\', \\"""b\\""""""# keep comment' in raw
    assert '  \\"""b\\""""""# trailing comment' in raw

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
    # In '''...''' values, \''' is a literal backslash followed by the closing delimiter.
    cfg = read_config_file(StringIO("[favorite_queries]\nq = '''a \\'''\n"), raise_errors=True)
    assert cfg is not None
    assert cfg['favorite_queries']['q'] == 'a \\'
    with pytest.raises(ConfigObjError):
        read_config_file(StringIO("[favorite_queries]\nq = '''a \\''' trailing\n"), raise_errors=True)


def test_legacy_triple_quoted_favorites_preserve_backslashes(tmp_path) -> None:
    content = (
        '[favorite_queries]\n'
        "esc = '''SELECT * FROM t WHERE p LIKE '%\\\\''''\n"
        "one = '''SELECT 1 \\'''\n"
        "next_single = '''SELECT 2'''\n"
        "ml_one = '''SELECT\n"
        "1 \\'''\n"
        "next_multi = '''\n"
        'SELECT 3\n'
        "'''\n"
    )
    config_file = tmp_path / 'myclirc'
    config_file.write_text(content, encoding='utf-8')

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert reader['favorite_queries']['esc'] == "SELECT * FROM t WHERE p LIKE '%\\\\'"
    assert reader['favorite_queries']['one'] == 'SELECT 1 \\'
    assert reader['favorite_queries']['next_single'] == 'SELECT 2'
    assert reader['favorite_queries']['ml_one'] == 'SELECT\n1 \\'
    assert reader['favorite_queries']['next_multi'] == '\nSELECT 3\n'

    # Saving an unrelated favorite must keep existing legacy entries unchanged on disk.
    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['added'] = TripleQuotedConfigValue('SELECT 4')
    writer.write()

    raw = config_file.read_text(encoding='utf-8')
    assert "esc = '''SELECT * FROM t WHERE p LIKE '%\\\\''''" in raw
    assert "one = '''SELECT 1 \\'''" in raw

    reader2 = read_config_file(str(config_file), raise_errors=True)
    assert reader2 is not None
    assert reader2['favorite_queries']['esc'] == "SELECT * FROM t WHERE p LIKE '%\\\\'"
    assert reader2['favorite_queries']['one'] == 'SELECT 1 \\'
    assert reader2['favorite_queries']['added'] == 'SELECT 4'


def test_legacy_unescaped_interior_triple_quotes_load() -> None:
    content = "[favorite_queries]\nq = '''SELECT '''a''' FROM t'''\n"
    reader = read_config_file(StringIO(content), raise_errors=True)
    assert reader is not None
    assert reader['favorite_queries']['q'] == "SELECT '''a''' FROM t"


def test_multiline_triple_quoted_value_with_keyword_like_line_roundtrips(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    value = 'SELECT \'\'\'a\'\'\' """\nb = 1'

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['q'] = TripleQuotedConfigValue(value)
    writer.write()

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert list(reader['favorite_queries'].keys()) == ['q']
    assert reader['favorite_queries']['q'] == value

    # Also verify a closing line looking like a triple-quote opener followed by another triple-quoted key.
    config_file2 = tmp_path / 'myclirc2'
    config_file2.write_text('[favorite_queries]\n', encoding='utf-8')
    val_opener_like = 'SELECT \'\'\'a\'\'\' """\nx = '
    writer2 = read_config_file(str(config_file2), preserve_quotes=True)
    assert writer2 is not None
    writer2['favorite_queries']['q'] = TripleQuotedConfigValue(val_opener_like, '"""')
    writer2['favorite_queries']['y'] = TripleQuotedConfigValue('other', '"""')
    writer2.write()

    reader2 = read_config_file(str(config_file2), raise_errors=True)
    assert reader2 is not None
    assert list(reader2['favorite_queries'].keys()) == ['q', 'y']
    assert reader2['favorite_queries']['q'] == val_opener_like
    assert reader2['favorite_queries']['y'] == 'other'


def test_escaped_triple_quote_with_comment_extra_quotes_and_idempotency(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    cases = {
        'hash_after': 'a"""# comment',
        'extra_quotes_ml': 'a"""""\nb = 1',
        'trailing_bs': '\n\\',
        'next_hash': '# comment',
    }
    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    for k, v in cases.items():
        writer['favorite_queries'][k] = TripleQuotedConfigValue(v, '"""' if k in ('hash_after', 'extra_quotes_ml') else None)
    writer.write()

    reader1 = read_config_file(str(config_file), raise_errors=True)
    assert reader1 is not None
    assert list(reader1['favorite_queries'].keys()) == list(cases.keys())
    for k, v in cases.items():
        assert reader1['favorite_queries'][k] == v

    # Second write + reload must remain idempotent (no leaked inline comments).
    writer2 = read_config_file(str(config_file), preserve_quotes=True)
    assert writer2 is not None
    writer2.write()
    reader2 = read_config_file(str(config_file), raise_errors=True)
    assert reader2 is not None
    assert list(reader2['favorite_queries'].keys()) == list(cases.keys())
    for k, v in cases.items():
        assert reader2['favorite_queries'][k] == v


def test_single_triple_quoted_trailing_backslash_does_not_swallow_following_entry(tmp_path) -> None:
    content = (
        '[favorite_queries]\n'
        "one = '''select \\'''\n"
        'two = """select 1\n'
        "where a = '''\n"
        'and id = 2"""\n'
        "three = 'SELECT 3'\n"
        "four = '''SELECT 4'''\n"
    )
    config_file = tmp_path / 'myclirc'
    config_file.write_text(content, encoding='utf-8')

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert list(reader['favorite_queries'].keys()) == ['one', 'two', 'three', 'four']
    assert reader['favorite_queries']['one'] == 'select \\'
    assert reader['favorite_queries']['two'] == "select 1\nwhere a = '''\nand id = 2"
    assert reader['favorite_queries']['three'] == 'SELECT 3'
    assert reader['favorite_queries']['four'] == 'SELECT 4'

    # Also verify a legacy single-line ''' entry with literal \''' keeps the backslash intact.
    legacy = read_config_file(StringIO("[favorite_queries]\nq = '''SELECT \\'''a\\'''x'''\n"), raise_errors=True)
    assert legacy is not None
    assert legacy['favorite_queries']['q'] == "SELECT \\'''a\\'''x"

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['five'] = TripleQuotedConfigValue('SELECT 5')
    writer.write()

    reader2 = read_config_file(str(config_file), raise_errors=True)
    assert reader2 is not None
    assert list(reader2['favorite_queries'].keys()) == ['one', 'two', 'three', 'four', 'five']
    assert reader2['favorite_queries']['one'] == 'select \\'
    assert reader2['favorite_queries']['two'] == "select 1\nwhere a = '''\nand id = 2"
    assert reader2['favorite_queries']['five'] == 'SELECT 5'


def test_single_triple_quote_hint_switches_only_when_value_contains_single_triple_quotes(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    both_quotes = 'SELECT \'\'\'a\'\'\', """b"""'

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['both'] = TripleQuotedConfigValue(both_quotes, "'''")
    writer['favorite_queries']['plain'] = TripleQuotedConfigValue('SELECT 1', "'''")
    writer.write()

    raw = config_file.read_text(encoding='utf-8')
    assert 'both = """' in raw
    assert "plain = '''SELECT 1'''" in raw

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert reader['favorite_queries']['both'] == both_quotes
    assert reader['favorite_queries']['plain'] == 'SELECT 1'


def test_escape_triple_quoted_only_escapes_double_triple_quotes() -> None:
    assert config_module._escape_triple_quoted("a'''b", "'''") == "'''a'''b'''"
    assert config_module._escape_triple_quoted('a"""b', '"""') == '"""a\\"""b"""'


def test_multi_entry_escaped_double_quotes_with_single_triple_quote_lines_roundtrip(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    one_val = 'foo """\nbar = \'\'\'baz\nqux'
    two_val = "\n'''\n"

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['one'] = TripleQuotedConfigValue(one_val)
    writer['favorite_queries']['two'] = TripleQuotedConfigValue(two_val)
    writer.write()

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert list(reader['favorite_queries'].keys()) == ['one', 'two']
    assert reader['favorite_queries']['one'] == one_val
    assert reader['favorite_queries']['two'] == two_val


def test_double_triple_quoted_trailing_backslash_before_single_quoted_entry_with_double_quotes(tmp_path) -> None:
    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    three_val = 'k = """\nk = \'\'\' # c\'\'\'#=#'

    writer = read_config_file(str(config_file), preserve_quotes=True)
    assert writer is not None
    writer['favorite_queries']['one'] = TripleQuotedConfigValue("'''\\")
    writer['favorite_queries']['two'] = TripleQuotedConfigValue('b """ # comment')
    writer['favorite_queries']['three'] = TripleQuotedConfigValue(three_val)
    writer.write()

    reader = read_config_file(str(config_file), raise_errors=True)
    assert reader is not None
    assert list(reader['favorite_queries'].keys()) == ['one', 'two', 'three']
    assert reader['favorite_queries']['one'] == "'''\\"
    assert reader['favorite_queries']['two'] == 'b """ # comment'
    assert reader['favorite_queries']['three'] == three_val


def test_double_triple_quoted_trailing_backslash_multiline_single_quoted_boundaries() -> None:
    # A """ entry ending in \ before a multiline ''' entry containing """ must stay separate.
    separate = '[favorite_queries]\none = """\'\'\'\\"""\ntwo = \'\'\'line1\nline2 """\nline3\'\'\'\n'
    cfg1 = read_config_file(StringIO(separate), raise_errors=True)
    assert cfg1 is not None
    assert list(cfg1['favorite_queries'].keys()) == ['one', 'two']
    assert cfg1['favorite_queries']['one'] == "'''\\"
    assert cfg1['favorite_queries']['two'] == 'line1\nline2 """\nline3'

    # An escaped """ multiline value containing a self-contained multiline ''' span before its close stays intact.
    embedded = '[favorite_queries]\none = """a \\"""\ntwo = \'\'\'line1\nline2\'\'\'\nstill_one\nend_one"""\n'
    cfg2 = read_config_file(StringIO(embedded), raise_errors=True)
    assert cfg2 is not None
    assert list(cfg2['favorite_queries'].keys()) == ['one']
    assert cfg2['favorite_queries']['one'] == 'a """\ntwo = \'\'\'line1\nline2\'\'\'\nstill_one\nend_one'


def test_double_triple_quoted_comment_and_boundary_cases() -> None:
    # A valid """ value containing \""" + bar = ''' + closing '''#=#""" must stay one entry.
    embedded_comment = '[favorite_queries]\nk0 = """\\\\\\"""\nbar = \'\'\'\nbar = \\"""x\\"""\'\'\'\\\'\'\'\\"""x\'\'\'#=#"""\n'
    cfg1 = read_config_file(StringIO(embedded_comment), raise_errors=True)
    assert cfg1 is not None
    assert list(cfg1['favorite_queries'].keys()) == ['k0']

    # A legacy """ entry ending in \ before a multiline """ entry stays separate.
    double_after_double = '[favorite_queries]\none = """select \\"""\ntwo = """select 1\nwhere a = \'\'\'\nand id = 2"""\n'
    cfg2 = read_config_file(StringIO(double_after_double), raise_errors=True)
    assert cfg2 is not None
    assert list(cfg2['favorite_queries'].keys()) == ['one', 'two']
    assert cfg2['favorite_queries']['one'] == 'select \\'
    assert cfg2['favorite_queries']['two'] == "select 1\nwhere a = '''\nand id = 2"


def test_favorite_queries_save_trailing_backslash_before_later_triple_quoted_entries(tmp_path) -> None:
    from mycli.packages.special_commands.favorite_queries import FavoriteQueries

    config_file = tmp_path / 'myclirc'
    config_file.write_text('[favorite_queries]\n', encoding='utf-8')
    queries = {
        'a': "SELECT '''x'''\\",
        'b': 'SELECT 1',
        'c': 'SELECT\n"""\nFROM t',
        'trail_one_quote': "SELECT '''x'''\\\"",
        'trail_two_quotes': "SELECT '''x'''\\\"\"",
        'trail_three_bs': "SELECT '''x'''\\\\\\",
        'trail_even_bs': "SELECT '''x'''\\\\",
        'trail_even_one_quote': "SELECT '''x'''\\\\\"",
        'trail_even_two_quotes': "SELECT '''x'''\\\\\"\"",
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
    reloaded_favorites.save('after_reload', 'SELECT 2')
    final = read_config_file(str(config_file), raise_errors=True)
    assert final is not None
    assert final['favorite_queries']['after_reload'] == 'SELECT 2'


def test_legacy_trailing_backslash_double_quoted_before_intervening_entries_and_comments() -> None:
    # Legacy hand-written """...\""" followed by a shorter ''' entry and a multiline ''' entry containing """.
    shorter_between = (
        '[favorite_queries]\na = """SELECT \'\'\'x\'\'\'\\"""\nb = \'\'\'SELECT 1\'\'\'\nc = \'\'\'SELECT\n"""\nFROM t\'\'\'\n'
    )
    cfg1 = read_config_file(StringIO(shorter_between), raise_errors=True)
    assert cfg1 is not None
    assert list(cfg1['favorite_queries'].keys()) == ['a', 'b', 'c']
    assert cfg1['favorite_queries']['a'] == "SELECT '''x'''\\"
    assert cfg1['favorite_queries']['b'] == 'SELECT 1'
    assert cfg1['favorite_queries']['c'] == 'SELECT\n"""\nFROM t'

    # Legacy """...\""" followed by a ''' entry whose inline comment contains """.
    inline_comment = '[favorite_queries]\na = """SELECT \'\'\'x\'\'\'\\"""\nb = \'\'\'SELECT 1\'\'\' # note about """\n'
    cfg2 = read_config_file(StringIO(inline_comment), raise_errors=True)
    assert cfg2 is not None
    assert list(cfg2['favorite_queries'].keys()) == ['a', 'b']
    assert cfg2['favorite_queries']['a'] == "SELECT '''x'''\\"
    assert cfg2['favorite_queries']['b'] == 'SELECT 1'

    # Legacy """...\""" followed by blank lines, comments, and a new section before a multiline ''' entry.
    with_section = (
        '[favorite_queries]\na = """SELECT \'\'\'x\'\'\'\\"""\n\n# comment between entries\n[other]\nc = \'\'\'SELECT\n"""\nFROM t\'\'\'\n'
    )
    cfg3 = read_config_file(StringIO(with_section), raise_errors=True)
    assert cfg3 is not None
    assert cfg3['favorite_queries']['a'] == "SELECT '''x'''\\"
    assert cfg3['other']['c'] == 'SELECT\n"""\nFROM t'


def test_legacy_trailing_backslash_additional_boundary_cases() -> None:
    # ''' entry containing literal \""" AND inline # comment with """ stays separate.
    escaped_in_single_with_comment = '[favorite_queries]\na = """SELECT \'\'\'x\'\'\'\\"""\nb = \'\'\'SELECT \\"""\'\'\' # note """\n'
    cfg1 = read_config_file(StringIO(escaped_in_single_with_comment), raise_errors=True)
    assert cfg1 is not None
    assert list(cfg1['favorite_queries'].keys()) == ['a', 'b']
    assert cfg1['favorite_queries']['a'] == "SELECT '''x'''\\"
    assert cfg1['favorite_queries']['b'] == 'SELECT \\"""'

    # Single- and double-quoted entries with inline # comment containing """ stay separate.
    quoted_with_comment = (
        '[favorite_queries]\n'
        'a = """SELECT \'\'\'x\'\'\'\\"""\n'
        'b = "SELECT 1" # note """\n'
        'c = """SELECT \'\'\'y\'\'\'\\"""\n'
        "d = 'SELECT 2' # \"\"\"\n"
    )
    cfg2 = read_config_file(StringIO(quoted_with_comment), raise_errors=True)
    assert cfg2 is not None
    assert list(cfg2['favorite_queries'].keys()) == ['a', 'b', 'c', 'd']
    assert cfg2['favorite_queries']['b'] == 'SELECT 1'
    assert cfg2['favorite_queries']['d'] == 'SELECT 2'

    # Intervening unquoted entry and intervening escaped """ entry before a multiline ''' entry stay separate.
    intervening_entries = (
        '[favorite_queries]\n'
        'a = """SELECT \'\'\'x\'\'\'\\"""\n'
        'b = SELECT 1\n'
        'c = """has \\""" inside"""\n'
        "d = '''SELECT\n"
        '"""\n'
        "FROM t'''\n"
    )
    cfg3 = read_config_file(StringIO(intervening_entries), raise_errors=True)
    assert cfg3 is not None
    assert list(cfg3['favorite_queries'].keys()) == ['a', 'b', 'c', 'd']
    assert cfg3['favorite_queries']['a'] == "SELECT '''x'''\\"
    assert cfg3['favorite_queries']['b'] == 'SELECT 1'
    assert cfg3['favorite_queries']['c'] == 'has """ inside'
    assert cfg3['favorite_queries']['d'] == 'SELECT\n"""\nFROM t'

    # An escaped """ multiline value containing an unquoted key=value ending in """ stays one entry.
    unquoted_close = '[favorite_queries]\na = """foo \\"""\nbar = baz"""\n'
    cfg4 = read_config_file(StringIO(unquoted_close), raise_errors=True)
    assert cfg4 is not None
    assert list(cfg4['favorite_queries'].keys()) == ['a']
    assert cfg4['favorite_queries']['a'] == 'foo """\nbar = baz'

    # An escaped """ multiline value containing an unterminated ''' or """ line before closing stays one entry.
    unterminated_single = '[favorite_queries]\na = """foo \\"""\nb = \'\'\'unterminated\nend"""\n'
    cfg5 = read_config_file(StringIO(unterminated_single), raise_errors=True)
    assert cfg5 is not None
    assert list(cfg5['favorite_queries'].keys()) == ['a']

    # Intervening escaped multiline """ entry (opening line b = """ + escaped \""" on continuation) stays separate.
    escaped_multiline_double = '[favorite_queries]\na = """SELECT \'\'\'x\'\'\'\\"""\nb = """\nfoo \\""" bar\nbaz"""\n'
    cfg6 = read_config_file(StringIO(escaped_multiline_double), raise_errors=True)
    assert cfg6 is not None
    assert list(cfg6['favorite_queries'].keys()) == ['a', 'b']
    assert cfg6['favorite_queries']['a'] == "SELECT '''x'''\\"
    assert cfg6['favorite_queries']['b'] == '\nfoo """ bar\nbaz'

    # An escaped """ multiline value ending at a line that looks like an unterminated b = """ stays one entry.
    unterminated_double = '[favorite_queries]\na = """foo \\"""\nb = """\n'
    cfg6b = read_config_file(StringIO(unterminated_double), raise_errors=True)
    assert cfg6b is not None
    assert list(cfg6b['favorite_queries'].keys()) == ['a']

    # Isolated no-whitespace #""" after ''' inside an escaped multiline """ value stays one entry.
    no_space_comment = '[favorite_queries]\na = """foo \\"""\nb = \'\'\'SELECT 1\'\'\'#"""\n'
    cfg7 = read_config_file(StringIO(no_space_comment), raise_errors=True)
    assert cfg7 is not None
    assert list(cfg7['favorite_queries'].keys()) == ['a']
