import pytest

from mycli.packages.utils.terminator import (
    EXPANDED,
    EXPLORER,
    HORIZONTAL,
    Terminator,
    find_terminator,
    split_all_terminators,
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


def test_find_terminator_among_some_terminators() -> None:
    assert find_terminator(r'select 1\g', (EXPANDED, HORIZONTAL)) is HORIZONTAL
    assert find_terminator(r'select 1\x', (EXPANDED, HORIZONTAL)) is None


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        (r'select 1 \G', ('select 1', EXPANDED)),
        (r'select 1\G\x', (r'select 1\G', EXPLORER)),
        ('select 1 ', ('select 1 ', None)),
    ],
)
def test_split_terminator(statement: str, expected: tuple[str, Terminator | None]) -> None:
    assert split_terminator(statement) == expected


@pytest.mark.parametrize(
    ('statement', 'expected'),
    [
        ('select 1', ('select 1', [])),
        (r'select 1 \g', ('select 1', [HORIZONTAL])),
        (r'select 1\G \x', ('select 1', [EXPLORER, EXPANDED])),
        (r'select 1\x\G', (r'select 1\x', [EXPANDED])),
        (r'select 1\G\g', (r'select 1\G', [HORIZONTAL])),
    ],
)
def test_split_all_terminators(statement: str, expected: tuple[str, list[Terminator]]) -> None:
    assert split_all_terminators(statement) == expected
