"""Which creators are named beside a title."""

from __future__ import annotations

import pytest

from aggregato.domain.enums import MediaType, Role
from aggregato.domain.main_roles import main_roles


@pytest.mark.parametrize("media_type", list(MediaType))
def test_every_media_type_has_someone_to_name(media_type: MediaType) -> None:
    roles = main_roles(media_type)
    assert roles
    assert len(set(roles)) == len(roles)


def test_the_maker_comes_before_other_credits() -> None:
    assert main_roles(MediaType.FILM)[0] is Role.DIRECTOR
    assert main_roles(MediaType.BOOK)[0] is Role.AUTHOR
    assert main_roles(MediaType.TRACK)[0] is Role.PERFORMER
    assert Role.PERFORMER not in main_roles(MediaType.FILM)
