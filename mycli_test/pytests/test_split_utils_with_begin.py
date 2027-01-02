import io

import pytest

from mycli.packages.utils.batch_utils import statements_from_filehandle
from mycli.packages.utils.split_utils import split_statements
from mycli.packages.utils.sql_utils import is_destructive


@pytest.mark.parametrize(
    'query',
    [
        'SELECT begin FROM t;',
        'SELECT id, begin FROM t WHERE id = 1;',
        'SELECT id FROM t WHERE begin < 3;',
        'SELECT id FROM t ORDER BY begin DESC;',
        'INSERT INTO t (begin) VALUES (1);',
        'UPDATE t SET begin = 1 WHERE id = 1;',
        '/* note */ SELECT begin FROM t;',
        'CREATE TABLE t (id INT, begin DATETIME);',
        'CREATE TABLE event (begin DATETIME);',
        'CREATE INDEX event ON t (begin);',
        'ALTER TABLE t ADD begin DATETIME;',
        'CREATE DEFINER=event@localhost VIEW v AS SELECT begin FROM t;',
        'XA BEGIN "x";',
    ],
)
def test_statement_ends_after_a_name_begin(query: str) -> None:
    sql = f'{query} DELETE FROM t;'

    assert split_statements(sql) == [query, 'DELETE FROM t;']
    assert [statement for statement, _ in statements_from_filehandle(io.StringIO(sql))] == [query, 'DELETE FROM t;']
    assert is_destructive(['delete'], query) is False
    assert is_destructive(['delete'], sql) is True


@pytest.mark.parametrize(
    'query',
    [
        'CREATE PROCEDURE p() BEGIN SELECT 1; DELETE FROM t; END;',
        'CREATE OR REPLACE PROCEDURE p() BEGIN BEGIN SELECT 1; END; DELETE FROM t; END;',
        'CREATE DEFINER=`a`@`b` PROCEDURE p() l: BEGIN SELECT 1; DELETE FROM t; END;',
        'CREATE PROCEDURE p() BEGIN DECLARE a INT; SELECT 1; DELETE FROM t; END;',
        'CREATE DEFINER=current_user() FUNCTION f() RETURNS INT BEGIN DELETE FROM t; RETURN 1; END;',
        'CREATE DEFINER=role PROCEDURE p() BEGIN SELECT 1; DELETE FROM t; END;',
        'CREATE DEFINER = server@localhost TRIGGER x BEFORE INSERT ON t FOR EACH ROW BEGIN SET @a = 1; DELETE FROM t; END;',
        'CREATE TRIGGER x BEFORE INSERT ON t FOR EACH ROW BEGIN SET @a = 1; DELETE FROM t; END;',
        'CREATE EVENT e ON SCHEDULE EVERY 1 DAY DO BEGIN SELECT 1; DELETE FROM t; END;',
        'ALTER EVENT e DO BEGIN SELECT 1; DELETE FROM t; END;',
        'BEGIN NOT ATOMIC SELECT 1; DELETE FROM t; END;',
        'l: BEGIN NOT ATOMIC SELECT 1; DELETE FROM t; END;',
    ],
)
def test_begin_block_is_one_statement(query: str) -> None:
    assert split_statements(f'{query} SELECT 2;') == [query, 'SELECT 2;']


def test_begin_transaction_is_a_statement() -> None:
    assert split_statements('BEGIN; SELECT begin FROM t; COMMIT;') == ['BEGIN;', 'SELECT begin FROM t;', 'COMMIT;']
