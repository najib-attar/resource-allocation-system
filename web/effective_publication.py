"""Read the single effective academic publication and expand its frozen dates."""
from datetime import date

from sqlalchemy import BigInteger, Boolean, Integer, column, or_, select, table, text
from sqlalchemy.dialects.postgresql import JSONB

from .calendar_service import expand_weekly
from .persistence.models import Base


active_items = table("active_academic_item", column("publication_id", BigInteger),
                     column("request_id", Integer), column("item", JSONB), column("reserved", Boolean))
retirements = Base.metadata.tables["academic_retirement"]


def dated_conflict_message(error):
    diagnostic = getattr(error.orig, "diag", None)
    if getattr(diagnostic, "constraint_name", None) == "ck_effective_dated_occupancy":
        return diagnostic.message_primary
    return None


def personal_scope(actor):
    value = active_items.c.item["request"]
    return or_(value["requesterId"].as_integer() == actor,
               value["participants"].contains([{"userId": actor}]))


def items(session, *criteria):
    return session.scalars(select(active_items.c.item).where(active_items.c.reserved, *criteria))


def for_people(session, people):
    return items(session, or_(*(personal_scope(actor) for actor in people)))


def fragments_in(rooms):
    return or_(*(active_items.c.item["fragments"].contains([{"spaceId": room}]) for room in rooms))


def applicable(item, fragment, start, end):
    slot = fragment["slot"]
    for binding in item["bindings"]:
        yield from expand_weekly(slot["day"], slot["startMinutes"], slot["endMinutes"],
            date.fromisoformat(binding["startDate"]), date.fromisoformat(binding["endDate"]),
            binding["timezone"], start, end, binding["excludedDates"],
            date.fromisoformat(binding["weekStart"]) if binding["weekStart"] else None)


def title(item):
    declaration = item["request"]
    return declaration.get("title") or declaration.get("purpose") or "University commitment"


def current(session):
    return session.execute(text("""
        SELECT p.id, p.ordinary_run_id, p.items, p.cause
        FROM application_state s JOIN effective_publication p ON p.id=s.active_publication_id
    """)).mappings().one_or_none()
