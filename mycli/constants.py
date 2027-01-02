import enum

HOME_URL = 'https://mycli.net'
REPO_URL = 'https://github.com/dbcli/mycli'
DOCS_URL = f'{HOME_URL}/docs'
ISSUES_URL = f'{REPO_URL}/issues'

DEFAULT_CHARSET = 'utf8mb4'
VALID_TLS_VERSIONS = ('TLSv1', 'TLSv1.1', 'TLSv1.2', 'TLSv1.3')
KNOWN_DSN_QUERY_PARAMS = {
    'boundary_id',
    'character_set',
    'keepalive_ticks',
    'kubectl_resource',
    'prompt',
    'socket',
    'ssh_jump',
    'ssl_ca',
    'ssl_capath',
    'ssl_cert',
    'ssl_cipher',
    'ssl_key',
    'ssl_mode',
    'ssl_verify_server_cert',
    'tls_version',
    'vault_address',
    'vault_mount',
    'vault_password_field',
    'vault_secret',
    'vault_username_field',
}
DEFAULT_DATABASE = 'mysql'
DEFAULT_HOST = 'localhost'
DEFAULT_PORT = 3306
DEFAULT_USER = 'root'

TEST_DATABASE = 'mycli_test_db'

# Drops a leading byte order mark, as the vendor client does.
SQL_FILE_ENCODING = 'utf-8-sig'

DEFAULT_WIDTH = 80
DEFAULT_HEIGHT = 25

EMPTY_PASSWORD_FLAG_SENTINEL = -1
DEFAULT_PROMPT = "\\t \\u@\\h:\\d> "

MYSQL_ESCAPES = {
    '0': '\0',
    'b': '\b',
    'n': '\n',
    'r': '\r',
    't': '\t',
    'Z': '\x1a',
}

TTY_ERASE_LINE = '\r\x1b[2K'


class QueryState(enum.StrEnum):
    REDIRECTING = 'redirecting'
    RENDERING = 'rendering'
    STREAMING = 'streaming'
    TRANSFORMING = 'transforming'
    UNKNOWN = 'unknown'
    INITIAL = 'finding state'
