"""Room purpose policy shared by inventory and booking projections."""

from sqlalchemy import and_, or_

from .persistence.models import ROOM_CATEGORIES, Resource, RoomPolicy


def physical_meeting_policy():
    # Broad legacy defaults cannot authorize physical use of an ordinary room.
    legacy = and_(RoomPolicy.physical_meetings.is_(None), RoomPolicy.categories.contains(["meeting"]),
                  or_(Resource.type == "MeetingRoom", ~RoomPolicy.categories.contains(list(ROOM_CATEGORIES))))
    return or_(RoomPolicy.physical_meetings.is_(True), legacy)


def independent_categories(room, policy):
    if policy is None:
        return []
    if (policy.physical_meetings is None and room.type == "MeetingRoom"
            and set(policy.categories) == set(ROOM_CATEGORIES)):
        return ["meeting"]
    return policy.categories
