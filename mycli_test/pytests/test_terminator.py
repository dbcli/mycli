import pytest

from mycli.packages.utils.terminator import (
    EXPANDED,
    EXPLORER,
    HORIZONTAL,
    Terminator,
    find_terminator,
    split_terminator,
)


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        (r'select 1\G', EXPANDED),
        (r'select 1 \g', HORIZONTAL),
        (r'select 1\x', EXPLORER),
        (r'\G', EXPANDED),
        ('select 1', None),
        (r'select 1\G;', None),
        (r"select '\G'", None),
        ('', None),
    ],
)
def test_find_terminator(statement: str, expected: Terminator | None) -> None:
    assert find_terminator(statement) is expected


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        (r'select 1 \G', ('select 1', EXPANDED)),
        (r'select 1\G\x', (r'select 1\G', EXPLORER)),
        (r'select 1\x\G', (r'select 1\x', EXPANDED)),
        ('select 1 ', ('select 1 ', None)),
    ],
)
def test_split_terminator(statement: str, expected: tuple[str, Terminator | None]) -> None:
    assert split_terminator(statement) == expected


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        (r'select 1 \G; -- one', ('select 1; -- one', EXPANDED)),
        (r'select 1\g; # one', ('select 1; # one', HORIZONTAL)),
        (r'select 1\x; /* one */', ('select 1; /* one */', EXPLORER)),
        ('select 1\\G; -- one;\n-- two', ('select 1; -- one;\n-- two', EXPANDED)),
        (r'select 1\G; -- not \x', (r'select 1; -- not \x', EXPANDED)),
        (r"select '\G;' \x", (r"select '\G;'", EXPLORER)),
        # These are not terminators.
        ('select 1; -- one', ('select 1; -- one', None)),
        (r"select '\G; -- one'", (r"select '\G; -- one'", None)),
        (r"select '\G;'; -- one", (r"select '\G;'; -- one", None)),
        (r'select 1 -- \G; -- one', (r'select 1 -- \G; -- one', None)),
        (r"select 1\G; '", (r"select 1\G; '", None)),
    ],
)
def test_split_terminator_before_comment(statement: str, expected: tuple[str, Terminator | None]) -> None:
    assert split_terminator(statement, before_comment=True) == expected
