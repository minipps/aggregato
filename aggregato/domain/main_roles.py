"""Which credited role names the maker of a work.

A film is introduced by its director and an album by its performer, whatever else is credited. A
list has room for one line of names, so it needs one answer per work.
"""

from __future__ import annotations

from typing import Final

from .enums import MediaFamily, MediaType, Role
from .families import family_of

#: Best first. A role that is missing here never stands for the work: a film with only its cast
#: credited is shown without names rather than as if an actor had made it.
_MAIN_ROLES: Final[dict[MediaFamily, tuple[Role, ...]]] = {
    MediaFamily.SCREEN: (Role.DIRECTOR, Role.WRITER, Role.STUDIO),
    MediaFamily.PRINT: (Role.AUTHOR, Role.WRITER, Role.ILLUSTRATOR),
    MediaFamily.AUDIO: (Role.PERFORMER, Role.COMPOSER),
    MediaFamily.INTERACTIVE: (Role.DEVELOPER, Role.STUDIO, Role.PUBLISHER),
    MediaFamily.OTHER: (Role.AUTHOR, Role.DIRECTOR, Role.PERFORMER, Role.DEVELOPER),
}


def main_roles(media_type: MediaType) -> tuple[Role, ...]:
    """The roles that can stand for a work of this type, best first."""
    return _MAIN_ROLES[family_of(media_type)]
