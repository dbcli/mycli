import datetime
import logging
import os
from typing import Any
from urllib.parse import quote as urlquote
from urllib.parse import urlencode, urlsplit, urlunsplit

import click
import pymysql
from pymysql.cursors import Cursor

from mycli.packages.utils.string_utils import bracket_ipv6_literal

logger = logging.getLogger(__name__)

CACHED_SSL_VERSION: dict[tuple, str | None] = {}


def handle_cd_command(command: list[str]) -> tuple[bool, str | None]:
    """Handles a `cd` shell command by calling python's os.chdir."""
    if not command[0].lower() == 'cd':
        return False, 'Not a cd command.'
    if len(command) != 2:
        return False, 'Exactly one directory name must be provided.'
    directory = command[1]
    try:
        os.chdir(os.path.expanduser(directory))
        click.echo(os.getcwd(), err=True)
        return True, None
    except OSError as e:
        return False, e.strerror


def format_uptime(uptime_in_seconds: str) -> str:
    """Format number of seconds into human-readable string.

    :param uptime_in_seconds: The server uptime in seconds.
    :returns: A human-readable string representing the uptime.

    >>> uptime = format_uptime('56892')
    >>> print(uptime)
    15 hours 48 min 12 sec
    """

    m, s = divmod(int(uptime_in_seconds), 60)
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)

    uptime_values: list[str] = []

    for value, unit in ((d, "days"), (h, "hours"), (m, "min"), (s, "sec")):
        if value == 0 and not uptime_values:
            # Don't include a value/unit if the unit isn't applicable to
            # the uptime. E.g. don't do 0 days 0 hours 1 min 30 sec.
            continue
        if value == 1 and unit.endswith("s"):
            # Remove the "s" if the unit is singular.
            unit = unit[:-1]
        uptime_values.append(f'{value} {unit}')

    uptime = " ".join(uptime_values)
    return uptime


def get_uptime(cur: Cursor) -> int:
    query = 'SHOW STATUS LIKE "Uptime"'
    logger.debug(query)

    uptime = 0

    try:
        cur.execute(query)
        if one := cur.fetchone():
            uptime = int(one[1] or 0)
    except pymysql.err.OperationalError:
        pass

    return uptime


def get_warning_count(cur: Cursor) -> int:
    query = 'SHOW COUNT(*) WARNINGS'
    logger.debug(query)

    warning_count = 0

    try:
        cur.execute(query)
        if one := cur.fetchone():
            warning_count = int(one[0] or 0)
    except pymysql.err.OperationalError:
        pass

    return warning_count


def get_ssl_version(cur: Cursor) -> str | None:
    cache_key = (id(cur.connection), cur.connection.thread_id())

    if cache_key in CACHED_SSL_VERSION:
        return CACHED_SSL_VERSION[cache_key] or None

    query = 'SHOW STATUS LIKE "Ssl_version"'
    logger.debug(query)

    ssl_version = None

    try:
        cur.execute(query)
        if one := cur.fetchone():
            CACHED_SSL_VERSION[cache_key] = one[1]
            ssl_version = one[1] or None
        else:
            CACHED_SSL_VERSION[cache_key] = ''
    except pymysql.err.OperationalError:
        pass

    return ssl_version


def get_ssl_cipher(cur: Cursor) -> str | None:
    query = 'SHOW STATUS LIKE "Ssl_cipher"'
    logger.debug(query)

    ssl_cipher = None

    try:
        cur.execute(query)
        if one := cur.fetchone():
            ssl_cipher = one[1] or None
    except pymysql.err.OperationalError:
        pass

    return ssl_cipher


def get_server_timezone(variables: dict[str, Any]) -> str:
    try:
        if variables['time_zone'] == 'SYSTEM':
            server_tz = variables['system_time_zone']
        else:
            server_tz = variables['time_zone']
        return server_tz
    except KeyError:
        return ''


def get_local_timezone() -> str:
    return datetime.datetime.now().astimezone().tzname() or ''


def format_connection_dsn(
    *,
    user: str | None,
    host: str | None,
    port: int | None,
    database: str | None,
    socket: str | None,
    character_set: str | None,
    boundary_id: str | None = None,
    kubectl_resource: str | None = None,
    ssh_jump: str | None = None,
    vault_address: str | None = None,
    vault_mount: str | None = None,
    vault_secret: str | None = None,
    vault_password_field: str | None = None,
    vault_username_field: str | None = None,
) -> str:
    if user_part := urlquote(user or '', safe=''):
        user_part = f'{user_part}@'
    host_part = bracket_ipv6_literal(host or 'localhost')
    port_part = f':{port}' if port is not None else ''
    if db_part := urlquote(database or ''):
        db_part = f'/{db_part}'
    query_part = {}
    if socket:
        query_part['socket'] = socket
        port_part = ''
    if character_set and character_set != 'utf8mb4':
        query_part['character_set'] = character_set
    if boundary_id:
        query_part['boundary_id'] = boundary_id
    if kubectl_resource:
        query_part['kubectl_resource'] = kubectl_resource
    if ssh_jump:
        query_part['ssh_jump'] = ssh_jump
    if vault_address:
        query_part['vault_address'] = vault_address
    if vault_mount:
        query_part['vault_mount'] = vault_mount
    if vault_secret:
        query_part['vault_secret'] = vault_secret
    if vault_password_field:
        query_part['vault_password_field'] = vault_password_field
    if vault_username_field:
        query_part['vault_username_field'] = vault_username_field
    dsn = f'mysql://{user_part}{host_part}{port_part}{db_part}'
    if query_part:
        dsn += '?' + urlencode(query_part)
    return dsn


def get_current_database(cur: Cursor) -> str | None:
    query = 'SELECT DATABASE()'
    logger.debug(query)
    cur.execute(query)
    return cur.fetchall()[0][0]


def compute_current_dsn(cur: Cursor) -> str:
    conn = cur.connection
    # The connection only knows the database it started with, not one selected by USE.
    database = get_current_database(cur)
    if display_dsn := getattr(conn, '_mycli_display_dsn', None):
        path = f'/{urlquote(database)}' if database else ''
        return urlunsplit(urlsplit(display_dsn)._replace(path=path))
    return format_connection_dsn(
        user=conn.user.decode() if isinstance(conn.user, bytes) else conn.user,
        host=conn.host,
        port=conn.port,
        database=database,
        socket=getattr(conn, 'unix_socket', None),
        character_set=getattr(conn, 'charset', None),
    )
