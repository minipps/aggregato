"""ISBN canonicalization: every label for one book must produce one lookup key."""

from __future__ import annotations

import pytest

from aggregato.domain.identifiers import IdentifierError, canonicalize_identifier


@pytest.mark.parametrize(
    ("namespace", "value", "expected"),
    [
        ("isbn10", "0-306-40615-2", "9780306406157"),
        ("isbn", "0306406152", "9780306406157"),
        ("isbn", "9780306406157", "9780306406157"),
        ("isbn13", "978-0-306-40615-7", "9780306406157"),
        # An X check digit on the ISBN-10 side: the ISBN-13 check digit is recomputed, not copied.
        ("isbn10", "080442957x", "9780804429573"),
        # 979 ISBNs have no ISBN-10 form and pass through untouched.
        ("isbn", "9791034304103", "9791034304103"),
    ],
)
def test_every_isbn_label_folds_into_isbn13(namespace: str, value: str, expected: str) -> None:
    assert canonicalize_identifier(namespace, value) == ("isbn13", expected)


def test_a_checksum_invalid_isbn_is_still_rejected() -> None:
    with pytest.raises(IdentifierError):
        canonicalize_identifier("isbn", "0306406153")
