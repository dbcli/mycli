__lazy_modules__ = ['cryptography.hazmat.primitives.ciphers']

from copy import copy
from importlib import resources
from io import BytesIO, TextIOWrapper
import logging
import os
from os.path import exists
import shutil
import struct
import sys
import tempfile
from typing import IO, Any, BinaryIO, Literal

from configobj import ConfigObj, ConfigObjError
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

logger = logging.getLogger(__name__)
SYSTEM_CONFIG_FILES: list[str | IO[str]] = ['/etc/myclirc']


def get_xdg_config_file() -> str:
    return os.path.join(os.path.expanduser(os.environ.get('XDG_CONFIG_HOME', '~/.config')), 'mycli', 'myclirc')


def resolve_user_config_path(myclirc: str | None, *, xdg_config_file: str | None = None) -> str:
    if myclirc is not None:
        return myclirc
    xdg_config_file = get_xdg_config_file() if xdg_config_file is None else xdg_config_file
    return xdg_config_file if os.path.exists(xdg_config_file) else '~/.myclirc'


def read_user_config(myclirc: str | None) -> ConfigObj:
    return read_config_files(SYSTEM_CONFIG_FILES + [resolve_user_config_path(myclirc)])


def _can_store_unquoted_sql(value: str) -> bool:
    return bool(value) and value == value.strip() and not value.startswith(('"', "'")) and len(value.splitlines()) == 1 and '#' not in value


class SQLValuePreservingConfigObj(ConfigObj):
    """When reading, quote SQL text and DSNs on the fly which ConfigObj would otherwise interpret as a list."""

    # Single-line unquoted values containing both triple-quote delimiters are
    # restored after parsing without calling _get_triple_quote().
    def _parse(self, infile: list[str]) -> None:
        if not self.list_values or self.unrepr:
            super()._parse(infile)
            return

        lines = infile.copy()
        in_sql_stanza = False
        current_section: str | None = None
        seen_keys: set[tuple[str, str]] = set()
        raw_values: dict[tuple[str, str], str] = {}
        index = 0
        while index < len(lines):
            line = lines[index]
            if not line.strip() or line.lstrip().startswith('#'):
                index += 1
                continue
            section = self._sectionmarker.match(line)
            if section is not None:
                _, opening, name, closing, _ = section.groups()
                unquoted_name = self._unquote(name)
                in_sql_stanza = opening.count('[') == closing.count(']') == 1 and (
                    unquoted_name in ('favorite_queries', 'alias_dsn') or 'init-commands' in name
                )
                current_section = unquoted_name if in_sql_stanza else None
            else:
                entry = self._keyword.match(line)
                if entry is not None:
                    indent, key, value = entry.groups()
                    if value.startswith(('"""', "'''")):
                        if in_sql_stanza and current_section is not None:
                            seen_keys.add((current_section, self._unquote(key)))
                        # Skip complete multiline values, including section-like SQL.
                        try:
                            _, _, index = self._multiline(value, lines, index, len(lines) - 1)
                        except SyntaxError:
                            break
                    elif in_sql_stanza and current_section is not None:
                        key_pair = (current_section, self._unquote(key))
                        is_first_occurrence = key_pair not in seen_keys
                        seen_keys.add(key_pair)
                        if not value.startswith(('"', "'")):
                            match = self._nolistvalue.match(value)
                            if match is not None:
                                sql, comment = match.groups()
                                if "'''" in sql and '"""' in sql:
                                    lines[index] = f'{indent}{key} = "" {comment or ""}'
                                    if is_first_occurrence:
                                        raw_values[key_pair] = sql
                                else:
                                    lines[index] = f'{indent}{key} = {self._get_triple_quote(sql) % sql} {comment or ""}'
            index += 1

        try:
            super()._parse(lines)
        finally:
            for (section_name, key_name), sql in raw_values.items():
                target_section = self.get(section_name)
                if isinstance(target_section, dict) and key_name in target_section:
                    target_section[key_name] = sql


class TripleQuotedConfigValue(str):
    """A value that must retain triple quoting when written."""

    quote: str | None

    def __new__(cls, value: str, quote: str | None = None) -> 'TripleQuotedConfigValue':
        instance = super().__new__(cls, value)
        instance.quote = quote
        return instance


class ParsedConfigName(str):
    """A section or option name, with the quotes it has in the config file."""

    quote: str

    def __new__(cls, name: str, quote: str) -> 'ParsedConfigName':
        instance = super().__new__(cls, name)
        instance.quote = quote
        return instance


class LimitedQuotePreservingConfigObj(ConfigObj):
    """Useful for saving individual items without modifying the whole file.

    Preserve existing quoting and add triple quotes for new multiline values.
    """

    # Values containing both triple-quote delimiters can only be saved unquoted
    # on a single line without '#', leading quotes, or leading/trailing whitespace.
    def __init__(self, *args, **kwargs):
        ConfigObj.__init__(self, *args, **kwargs)

    # Only names get here, since values are left as they are without list_values.
    def _unquote(self, value: str) -> ParsedConfigName:
        name = super()._unquote(value)
        return ParsedConfigName(name, '' if name == value else value[0])

    def _quote_name(self, name: str) -> str:
        if isinstance(name, ParsedConfigName):
            return f'{name.quote}{name}{name.quote}'
        for quote in ('', '"', "'"):
            quoted = f'{quote}{name}{quote}'
            entry = self._keyword.match(f'{quoted} = ')
            if entry is not None and super()._unquote(entry[2]) == name and not quoted.startswith(('#', '[')):
                return quoted
        raise OSError(f'The name {name!r} cannot be saved in a config file.')

    def _multiline(self, value: str, infile: list[str], cur_index: int, maxline: int) -> tuple[str, str | None, int]:
        parsed, comment, end_index = super()._multiline(value, infile, cur_index, maxline)
        return TripleQuotedConfigValue(parsed, value[:3]), comment, end_index

    def _handle_value(self, value: str) -> tuple[str, str | None]:
        try:
            return super()._handle_value(value)
        except SyntaxError:
            # Keep the text of values which need list parsing, such as `"a", b`.
            return value, None

    # ConfigObj uses ''' unless the value contains """, so a value could end
    # early at a ''' of its own.  In SQL, '''' is a string with one quote.
    def _get_triple_quote(self, value: str) -> str:
        if "'''" in value and '"""' not in value:
            return '"""%s"""'
        return super()._get_triple_quote(value)

    def _quote(self, value: str, multiline: bool = True) -> str:
        if not multiline:
            return self._quote_name(value)
        if isinstance(value, TripleQuotedConfigValue):
            if value.quote is not None:
                return f'{value.quote}{value}{value.quote}'
            if "'''" in value and '"""' in value and _can_store_unquoted_sql(value):
                return value
            return self._get_triple_quote(value) % value
        if '\n' in value:
            return self._get_triple_quote(value) % value
        return value

    def write(self, outfile: IO[bytes] | None = None, section: Any = None) -> Any:
        if outfile is not None or section is not None or self.filename is None:
            return super().write(outfile, section)

        # Write to a temporary file first, so a failed write does not truncate the existing file.
        path = os.path.realpath(self.filename)
        with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as temp_directory:
            temp_path = os.path.join(temp_directory, os.path.basename(path))
            with open(temp_path, 'wb') as f:
                super().write(f)
            if exists(path):
                shutil.copymode(path, temp_path)
            os.replace(temp_path, path)
        return None


def log(logger: logging.Logger, level: int, message: str) -> None:
    """Logs message to stderr if logging isn't initialized."""

    if logger.parent and logger.parent.name == "root":
        print(message, file=sys.stderr)

    logger.log(level, message)


def read_config_file(
    f: str | IO[str],
    list_values: bool = True,
    preserve_quotes: bool = False,
    raise_errors: bool = False,
) -> ConfigObj | LimitedQuotePreservingConfigObj | None:
    """Read a config file.

    *list_values* set to `True` is the default behavior of ConfigObj.
    Disabling it causes values to not be parsed for lists,
    (e.g. 'a,b,c' -> ['a', 'b', 'c']. Additionally, the config values are
    not unquoted. We are disabling list_values when reading MySQL config files
    so we can correctly interpret commas in passwords.

    Set *preserve_quotes* to read a config which will be written back. As a
    partial config would delete lines from the file, parsing errors are raised
    as ``OSError``.

    Set *raise_errors* to propagate parsing and I/O errors instead of logging
    them and returning a partial config or ``None``.

    """

    if isinstance(f, str):
        f = os.path.expanduser(f)

    try:
        if preserve_quotes:
            config = LimitedQuotePreservingConfigObj(f, interpolation=False, encoding="utf8", list_values=False)
        else:
            config = SQLValuePreservingConfigObj(f, interpolation=False, encoding="utf8", list_values=list_values)
    except ConfigObjError as e:
        if raise_errors:
            raise
        if preserve_quotes:
            raise OSError(f"Unable to parse line {e.errors[0].line_number} of config file '{f}', so it was not changed.") from e
        log(logger, logging.WARNING, "Unable to parse line {0} of config file '{1}'.".format(e.errors[0].line_number, f))
        log(logger, logging.WARNING, "Using successfully parsed config values.")
        return e.config
    except (IOError, OSError) as e:
        if raise_errors:
            raise
        log(logger, logging.WARNING, "You don't have permission to read config file '{0}'.".format(e.filename))
        return None

    return config


def read_config_files(
    files: list[str | IO[str]],
    list_values: bool = True,
    ignore_package_defaults: bool = False,
    ignore_user_options: bool = False,
) -> ConfigObj:
    """Read and merge a list of config files."""

    if ignore_package_defaults:
        config = ConfigObj()
    else:
        config = create_default_config(list_values=list_values)

    if ignore_user_options:
        return config

    _files = copy(files)
    while _files:
        _file = _files.pop(0)
        _config = read_config_file(_file, list_values=list_values)

        if _config is not None:
            config.merge(_config)
            config.filename = _config.filename

    return config


def create_default_config(list_values: bool = True) -> ConfigObj:
    import mycli

    default_config_file = resources.files(mycli).joinpath("myclirc").open('r', encoding='utf8')
    return read_config_file(default_config_file, list_values=list_values)


def write_default_config(destination: str, overwrite: bool = False) -> None:
    import mycli

    with resources.files(mycli).joinpath("myclirc").open('r', encoding='utf8') as f:
        default_config = f.read()
    destination = os.path.expanduser(destination)
    if not overwrite and exists(destination):
        return

    with open(destination, "w", encoding='utf8') as f:
        f.write(default_config)


def get_mylogin_cnf_path() -> str | None:
    """Return the path to the login path file or None if it doesn't exist."""
    mylogin_cnf_path = os.getenv("MYSQL_TEST_LOGIN_FILE")

    if mylogin_cnf_path is None:
        app_data = os.getenv("APPDATA")
        default_dir = os.path.join(app_data, "MySQL") if app_data else "~"
        mylogin_cnf_path = os.path.join(default_dir, ".mylogin.cnf")

    mylogin_cnf_path = os.path.expanduser(mylogin_cnf_path)

    if exists(mylogin_cnf_path):
        logger.debug("Found login path file at '{0}'".format(mylogin_cnf_path))
        return mylogin_cnf_path
    return None


def open_mylogin_cnf(name: str) -> TextIOWrapper | None:
    """Open a readable version of .mylogin.cnf.

    Returns the file contents as a TextIOWrapper object.

    :param str name: The pathname of the file to be opened.
    :return: the login path file or None
    """

    try:
        with open(name, "rb") as f:
            plaintext = read_and_decrypt_mylogin_cnf(f)
    except (OSError, IOError, ValueError):
        logger.error("Unable to open login path file.")
        return None

    if not isinstance(plaintext, BytesIO):
        logger.error("Unable to read login path file.")
        return None

    return TextIOWrapper(plaintext)


def read_and_decrypt_mylogin_cnf(f: BinaryIO) -> BytesIO | None:
    """Read and decrypt the contents of .mylogin.cnf.

    This decryption algorithm mimics the code in MySQL's
    mysql_config_editor.cc.

    The login key is 20-bytes of random non-printable ASCII.
    It is written to the actual login path file. It is used
    to generate the real key used in the AES cipher.

    :param f: an I/O object opened in binary mode
    :return: the decrypted login path file
    :rtype: io.BytesIO or None
    """

    # Number of bytes used to store the length of ciphertext.
    MAX_CIPHER_STORE_LEN = 4

    LOGIN_KEY_LEN = 20

    # Move past the unused buffer.
    buf = f.read(4)

    if not buf or len(buf) != 4:
        logger.error("Login path file is blank or incomplete.")
        return None

    # Read the login key.
    key = f.read(LOGIN_KEY_LEN)

    # Generate the real key.
    rkey = [0] * 16
    for i in range(LOGIN_KEY_LEN):
        try:
            rkey[i % 16] ^= ord(key[i : i + 1])
        except TypeError:
            # ord() was unable to get the value of the byte.
            logger.error("Unable to generate login path AES key.")
            return None
    rkey_b = struct.pack("16B", *rkey)

    # Create a bytes buffer to hold the plaintext.
    plaintext = BytesIO()
    aes = Cipher(algorithms.AES(rkey_b), modes.ECB()).decryptor()

    while True:
        # Read the length of the ciphertext.
        len_buf = f.read(MAX_CIPHER_STORE_LEN)
        if len(len_buf) < MAX_CIPHER_STORE_LEN:
            break
        (cipher_len,) = struct.unpack("<i", len_buf)

        # Read cipher_len bytes from the file and decrypt.
        cipher = f.read(cipher_len)
        plain = _remove_pad(b"".join([aes.update(cipher[i : i + 16]) for i in range(0, cipher_len, 16)]))
        if plain is False:
            continue
        plaintext.write(plain)

    if plaintext.tell() == 0:
        logger.error("No data successfully decrypted from login path file.")
        return None

    plaintext.seek(0)
    return plaintext


def str_to_bool(s: str | bool) -> bool:
    """Convert a string value to its corresponding boolean value."""
    if isinstance(s, bool):
        return s
    elif not isinstance(s, str):
        raise TypeError("argument must be a string")

    true_values = ("true", "on", "1")
    false_values = ("false", "off", "0")

    if s.lower() in true_values:
        return True
    elif s.lower() in false_values:
        return False
    else:
        raise ValueError(f'not a recognized boolean value: {s}')


def strip_matching_quotes(s: str) -> str:
    """Remove matching, surrounding quotes from a string.

    This is the same logic that ConfigObj uses when parsing config
    values.

    """
    if isinstance(s, str) and len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1]
    return s


def _remove_pad(line: bytes) -> bytes | Literal[False]:
    """Remove the pad from the *line*."""
    try:
        # Determine pad length.
        pad_length = ord(line[-1:])
    except TypeError:
        # ord() was unable to get the value of the byte.
        logger.warning("Unable to remove pad.")
        return False

    if pad_length > len(line) or len(set(line[-pad_length:])) != 1:
        # Pad length should be less than or equal to the length of the
        # plaintext. The pad should have a single unique byte.
        logger.warning("Invalid pad found in login path file.")
        return False

    return line[:-pad_length]
